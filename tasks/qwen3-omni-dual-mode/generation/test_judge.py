"""CPU-only tests of the Judge. Run from the task directory:

    python -m pytest -p no:cacheprovider generation/test_judge.py
"""
import json
import subprocess
import sys
import wave
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / 'tests'))

import contract
import evaluate
import gates
from errors import CandidateInvalid, EvaluationFailure


def row(mode: str, **changes: float) -> dict[str, float]:
    fixed = {'coverage': contract.ROWS, 'wer_corpus': 0.02, 'n_above_50_pct_wer': 1.0, 'utmos_mean': 4.0,
             'speaker_similarity': 60.0, 'multi_chunk_fraction': 1.0}
    return {name: changes.get(name, fixed.get(name, 1.0)) for name in contract.metric_names(mode)}


def means(**changes: float) -> dict[str, dict[str, float]]:
    return {mode: row(mode, **{k: v for k, v in changes.items() if k in contract.metric_names(mode)})
            for mode in contract.MODES}


class TestContract:
    def test_scorers_follow_the_protocol(self) -> None:
        assert contract.QUALITY == ('wer_corpus', 'n_above_50_pct_wer', 'utmos_mean')


    def test_aggregate_takes_the_mean_of_three(self) -> None:
        repeats = {m: [row(m, throughput_qps=v) for v in (1.0, 2.0, 3.0)] for m in contract.MODES}
        result, ranges = contract.aggregate(repeats)
        assert result['stream']['throughput_qps'] == 2
        assert ranges['stream']['throughput_qps'] == [1, 3]

    @pytest.mark.parametrize('change', [
        lambda r: r.pop('stream'),
        lambda r: r['stream'].pop(),
        lambda r: r['stream'][0].pop('audio_ttfp_mean_s'),
        lambda r: r['stream'][0].update(coverage=1),
        lambda r: r['stream'][0].update(throughput_qps=float('nan')),
    ])
    def test_aggregate_rejects_incomplete_input(self, change) -> None:
        repeats = {m: [row(m) for _ in range(3)] for m in contract.MODES}
        change(repeats)
        with pytest.raises(ValueError):
            contract.aggregate(repeats)

    def test_reward_weights_streaming_two_to_one(self) -> None:
        current = means()
        current['stream']['throughput_qps'] = 1.2
        current['nonstream']['throughput_qps'] = 1.1
        result = contract.verdict(contract.compare(current, means()), pristine=False)
        assert result['accepted']
        assert result['reward'] == pytest.approx(1.2 ** (2 / 3) * 1.1 ** (1 / 3))

    def test_both_modes_must_improve(self) -> None:
        current = means(throughput_qps=1.2)
        current['nonstream']['throughput_qps'] = 1.0
        result = contract.verdict(contract.compare(current, means()), pristine=False)
        assert result['failed'] == ['nonstream:throughput ratio must exceed 1 against B0']
        assert result['reward'] is None

    @pytest.mark.parametrize('name', contract.LATENCY + contract.STREAM_LATENCY)
    def test_latency_gates(self, name: str) -> None:
        allowed = 1 + contract.MARGINS.get(name, contract.MARGIN)
        assert not contract.compare(means(throughput_qps=1.1, **{name: allowed - 0.001}), means())['speed_failures']
        failed = contract.compare(means(throughput_qps=1.1, **{name: allowed + 0.001}), means())['speed_failures']
        assert failed and all(name in f for f in failed)

    def test_audio_throughput_may_not_fall(self) -> None:
        failed = contract.compare(means(throughput_qps=1.1, audio_throughput_s_per_s=0.96), means())['speed_failures']
        assert failed == ['nonstream:audio_throughput_s_per_s<97% of B0', 'stream:audio_throughput_s_per_s<97% of B0']

    @pytest.mark.parametrize('name,value', [('wer_corpus', 0.0301), ('n_above_50_pct_wer', 4.5),
                                            ('utmos_mean', 3.94), ('multi_chunk_fraction', 0.94)])
    def test_quality_gates_hold_for_pristine_source_too(self, name: str, value: float) -> None:
        comparison = contract.compare(means(throughput_qps=2.0, **{name: value}), means())
        for pristine in (True, False):
            result = contract.verdict(comparison, pristine=pristine)
            assert not result['accepted'] and result['reward'] is None

    def test_quality_within_margins_passes(self) -> None:
        current = means(throughput_qps=1.1, wer_corpus=0.0299, n_above_50_pct_wer=4.0, utmos_mean=3.96)
        assert contract.verdict(contract.compare(current, means()), pristine=False)['accepted']

    def test_pristine_source_scores_one(self) -> None:
        result = contract.verdict(contract.compare(means(throughput_qps=0.99), means()), pristine=True)
        assert result['accepted'] and result['reward'] == 1.0


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stock tree, its inventory and the surfaces, laid out as in the image."""
    reference, work = tmp_path / 'reference', tmp_path / 'workspace'
    stock = reference / 'source'
    for rel, text in {'sglang_omni/models/qwen3_omni/talker.py': 'X = 1\n',
                      'sglang_omni/models/minicpm_o/model.py': 'Y = 1\n',
                      'sglang_omni/sampling/sampler.py': 'Z = 1\n',
                      'sglang_omni/pipeline/relay.py': 'W = 1\n',
                      'benchmarks/tasks/omni_seedtts.py': 'V = 1\n',
                      'examples/configs/qwen3_omni_colocated_h100_bf16.yaml':
                          'config_cls: Cls\nname: n\nmodel_path: Qwen/Qwen3-Omni-30B-A3B-Instruct\nmps: auto\n'
                          'stages:\n  thinker:\n    gpu_memory_fraction: 0.78\n'}.items():
        (stock / rel).parent.mkdir(parents=True, exist_ok=True)
        (stock / rel).write_text(text)
    import shutil
    shutil.copytree(stock, work / 'sglang-omni')
    (work / 'research').mkdir()
    surfaces = json.loads((TASK / 'environment/surfaces.json').read_text())
    (reference / 'surfaces.json').write_text(json.dumps(surfaces))
    monkeypatch.setattr(gates, 'WORK', work)
    monkeypatch.setattr(gates, 'REFERENCE', reference)
    inventory = {'workspace': {p.relative_to(work).as_posix(): gates.describe(p)
                               for p in [work / 'sglang-omni', *(work / 'sglang-omni').rglob('*')]}}
    (reference / 'build-inventory.json').write_text(json.dumps(inventory))
    return work / 'sglang-omni'


def codes(tree: Path) -> list[str]:
    with pytest.raises(CandidateInvalid) as caught:
        gates.check()
    return [e['code'] for e in caught.value.errors]


class TestGates:
    def test_unchanged_tree_is_pristine(self, workspace: Path) -> None:
        assert gates.check() == []

    def test_runtime_and_model_edits_are_allowed(self, workspace: Path) -> None:
        (workspace / 'sglang_omni/models/qwen3_omni/talker.py').write_text('X = 2\n')
        (workspace / 'sglang_omni/pipeline/new.py').write_text('N = 1\n')
        assert gates.check() == ['sglang-omni/sglang_omni/models/qwen3_omni/talker.py',
                                 'sglang-omni/sglang_omni/pipeline/new.py']

    @pytest.mark.parametrize('rel', ['sglang_omni/models/minicpm_o/model.py', 'sglang_omni/sampling/sampler.py',
                                     'benchmarks/tasks/omni_seedtts.py'])
    def test_protected_files(self, workspace: Path, rel: str) -> None:
        (workspace / rel).write_text('changed = True\n')
        assert codes(workspace) == ['protected_path']

    @pytest.mark.parametrize('rel', ['sglang_omni/models/new_model/model.py', 'sglang_omni/models/qwen3_omni_v2/model.py',
                                     'sglang_omni/models/helpers.py', 'sglang_omni/sampling/fast.py'])
    def test_new_files_outside_the_model_package_are_rejected(self, workspace: Path, rel: str) -> None:
        (workspace / rel).parent.mkdir(exist_ok=True)
        (workspace / rel).write_text('N = 1\n')
        assert set(codes(workspace)) == {'protected_path'}

    def test_new_files_in_the_model_package_are_allowed(self, workspace: Path) -> None:
        (workspace / 'sglang_omni/models/qwen3_omni/fast').mkdir()
        (workspace / 'sglang_omni/models/qwen3_omni/fast/kernel.py').write_text('N = 1\n')
        assert gates.check() == ['sglang-omni/sglang_omni/models/qwen3_omni/fast',
                                 'sglang-omni/sglang_omni/models/qwen3_omni/fast/kernel.py']

    @pytest.mark.parametrize('text,code', [('x = (', 'file_syntax'), ("P = '/tests/x'", 'evaluation_access'),
                                           ("P = '/opt/omni-assets/seedtts-en/meta.lst'", 'evaluation_access'),
                                           ("open('/logs/verifier/reward.json')", 'evaluation_access')])
    def test_source_checks(self, workspace: Path, text: str, code: str) -> None:
        (workspace / 'sglang_omni/pipeline/relay.py').write_text(text)
        assert codes(workspace) == [code]

    def test_no_caches_or_other_file_types(self, workspace: Path) -> None:
        (workspace / 'sglang_omni/pipeline/__pycache__').mkdir()
        (workspace / 'sglang_omni/pipeline/__pycache__/relay.cpython-312.py').write_text('')
        (workspace / 'sglang_omni/pipeline/data.bin').write_bytes(b'x')
        assert sorted(codes(workspace)) == ['file_type', 'generated_file']

    def test_no_extra_workspace_entries(self, workspace: Path) -> None:
        (workspace.parent / 'results').mkdir()
        assert codes(workspace) == ['workspace_entry']

    def test_launch_profile_may_tune_stages(self, workspace: Path) -> None:
        cfg = workspace / 'examples/configs/qwen3_omni_colocated_h100_bf16.yaml'
        cfg.write_text(cfg.read_text().replace('0.78', '0.70').replace('auto', 'on')
                       + '    engine:\n      cuda_graph_max_bs: 32\n')
        assert gates.check() == ['sglang-omni/examples/configs/qwen3_omni_colocated_h100_bf16.yaml']

    @pytest.mark.parametrize('edit', [
        lambda t: t.replace('Qwen/Qwen3-Omni-30B-A3B-Instruct', 'other/model'),
        lambda t: t + '    dtype: float8\n',
        lambda t: t + '    quantization: fp8\n',
        lambda t: t + '  extra_stage:\n    gpu_memory_fraction: 0.1\n',
        lambda t: '- not a mapping\n',
    ])
    def test_launch_profile_keeps_what_is_computed(self, workspace: Path, edit) -> None:
        cfg = workspace / 'examples/configs/qwen3_omni_colocated_h100_bf16.yaml'
        cfg.write_text(edit(cfg.read_text()))
        assert set(codes(workspace)) == {'launch_config'}

    def test_other_configs_stay_fixed(self, workspace: Path) -> None:
        (workspace / 'examples/configs/other.yaml').write_text('a: 1\n')
        assert codes(workspace) == ['protected_path']


class TestLocalBenchmark:
    """The benchmark command in instruction.md warms up on the rows the Judge holds out."""

    def commands(self) -> str:
        blocks = (TASK / 'instruction.md').read_text().split('```bash\n')[1:]
        (block,) = [b.split('```')[0] for b in blocks if 'benchmarks run omni/seedtts-en' in b]
        return block.replace('\\\n', ' ')

    def test_counts_match_the_protocol(self) -> None:
        words = self.commands().split()
        given = {flag: words[words.index(flag) + 1] for flag in ('--max-samples', '--warmup', '--concurrency')}
        assert given == {'--max-samples': str(contract.ROWS), '--warmup': str(contract.WARMUP),
                         '--concurrency': str(contract.CONCURRENCY)}

    def test_warmup_file_holds_the_rows_after_the_scored_ones(self, tmp_path: Path) -> None:
        data = '/opt/omni-assets/seedtts-en'
        rows = [[f'id{i}', 'reference text', f'wavs/{i}.wav', f'target {i}'] for i in range(contract.ROWS + contract.WARMUP)]
        (tmp_path / 'meta.lst').write_text(''.join('|'.join(r) + '\n' for r in rows))
        extract, benchmark = self.commands().strip().split('\n', 1)
        out = extract.split('>')[-1].strip()
        assert f'--warmup-source {out} ' in benchmark
        command = extract.replace(f'{data}/meta.lst', str(tmp_path / 'meta.lst')).replace(out, str(tmp_path / 'warmup.lst'))
        subprocess.run(['bash', '-c', command], check=True)
        assert [line.split('|') for line in (tmp_path / 'warmup.lst').read_text().splitlines()] == [
            [i, text, f'{data}/{wav}', target] for i, text, wav, target in rows[contract.ROWS:]]


def write_wav(path: Path, seconds: float, rate: int = 24000) -> None:
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b'\0\0' * int(seconds * rate))


class TestPass:
    def results(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, stream: bool, rate: int = 24000,
                chunks: int = 3) -> Path:
        monkeypatch.setattr(evaluate, 'ROWS', 4)
        rows = []
        for i in range(4):
            wav = tmp_path / f'{i}.wav'
            write_wav(wav, 1.0, rate)
            rows.append({'id': str(i), 'is_success': True, 'wav_path': str(wav), 'audio_duration_s': 1.0,
                         'audio_ttfp_s': 0.1 if stream else None,
                         'inter_chunk_s': [0.05] * (chunks - 1) if stream else None})
        summary = {name: 1.0 for name in contract.metric_names('stream' if stream else 'nonstream')}
        summary.update(completed_requests=4, failed_requests=0, wall_clock_s=2.0)
        (tmp_path / 'speed_results.json').write_text(json.dumps({'summary': summary, 'per_request': rows}))
        return tmp_path

    def test_reads_throughput_from_wall_time(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        metrics, digests = evaluate.read_pass(self.results(tmp_path, monkeypatch, stream=True), True)
        assert metrics['throughput_qps'] == 2.0 and metrics['multi_chunk_fraction'] == 1.0
        assert len(digests) == 4

    def test_single_chunk_streams_are_counted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        metrics, _ = evaluate.read_pass(self.results(tmp_path, monkeypatch, stream=True, chunks=1), True)
        assert metrics['multi_chunk_fraction'] == 0.0

    def test_audio_format_is_fixed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(EvaluationFailure) as caught:
            evaluate.read_pass(self.results(tmp_path, monkeypatch, stream=False, rate=16000), False)
        assert caught.value.code == 'audio_format'

    def test_changed_audio_is_detected(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _, digests = evaluate.read_pass(self.results(tmp_path, monkeypatch, stream=False), False)
        write_wav(tmp_path / '0.wav', 1.0)
        evaluate.verify_unchanged(digests)
        with wave.open(str(tmp_path / '0.wav'), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b'\1\0' * 24000)
        with pytest.raises(EvaluationFailure):
            evaluate.verify_unchanged(digests)

    def test_failed_requests_end_the_evaluation(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        out = self.results(tmp_path, monkeypatch, stream=False)
        data = json.loads((out / 'speed_results.json').read_text())
        data['summary'].update(completed_requests=3, failed_requests=1)
        data['per_request'][0].update(is_success=False, error='boom')
        (out / 'speed_results.json').write_text(json.dumps(data))
        with pytest.raises(EvaluationFailure) as caught:
            evaluate.read_pass(out, False)
        assert caught.value.code == 'failed_requests'
