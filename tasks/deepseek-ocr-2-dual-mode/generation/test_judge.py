"""CPU-only tests of the Judge. Run from the task directory:

    python -m pytest -p no:cacheprovider generation/test_judge.py
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / 'tests'))

import client
import contract
import evaluate
import gates
import hardware
import quality
import service
from errors import CandidateInvalid, EvaluationFailure


def row(workload: str, **changes: float) -> dict[str, float]:
    fixed = {'coverage': contract.REQUESTS[workload.split('/')[1]], 'single_delta_fraction': 0.0, 'rule_pass_rate': 0.8}
    return {name: changes.get(name, fixed.get(name, 1.0)) for name in contract.metric_names(workload)}


def means(**changes: float) -> dict[str, dict[str, float]]:
    return {key: row(key, **{k: v for k, v in changes.items() if k in contract.metric_names(key)})
            for key in contract.WORKLOADS}


KEY = 'stream/page'


class TestContract:
    def test_aggregate_takes_the_mean_of_three(self) -> None:
        repeats = {k: [row(k, pages_per_s=v) for v in (1.0, 2.0, 3.0)] for k in contract.WORKLOADS}
        result, ranges = contract.aggregate(repeats)
        assert result['stream/page']['pages_per_s'] == 2
        assert ranges['stream/page']['pages_per_s'] == [1, 3]

    @pytest.mark.parametrize('change', [
        lambda r: r.pop('stream/page'),
        lambda r: r['stream/page'].pop(),
        lambda r: r['stream/page'][0].pop('ttft_mean_s'),
        lambda r: r['stream/page'][0].update(coverage=1),
        lambda r: r['stream/page'][0].update(pages_per_s=float('nan')),
    ])
    def test_aggregate_rejects_incomplete_input(self, change) -> None:
        repeats = {k: [row(k) for _ in range(3)] for k in contract.WORKLOADS}
        change(repeats)
        with pytest.raises(ValueError):
            contract.aggregate(repeats)

    def test_reward_weights_streaming_two_to_one(self) -> None:
        current = means()
        for kind in contract.KINDS:
            current[f'stream/{kind}']['pages_per_s'] = 1.2
            current[f'nonstream/{kind}']['pages_per_s'] = 1.1
        result = contract.verdict(contract.compare(current, means()), pristine=False)
        assert result['accepted']
        assert result['reward'] == pytest.approx(1.2 ** (2 / 3) * 1.1 ** (1 / 3))

    def test_one_kind_mode_ratio_is_the_page_ratio(self) -> None:
        current = means()
        current['stream/page']['pages_per_s'] = 1.21
        current['nonstream/page']['pages_per_s'] = 1.1
        result = contract.compare(current, means())
        assert result['mode_ratios_b0'] == {'stream': pytest.approx(1.21), 'nonstream': pytest.approx(1.1)}

    def test_both_modes_must_improve(self) -> None:
        current = means(pages_per_s=1.2)
        for kind in contract.KINDS:
            current[f'nonstream/{kind}']['pages_per_s'] = 1.0
        result = contract.verdict(contract.compare(current, means()), pristine=False)
        assert result['failed'] == ['nonstream:mode ratio must exceed 1 against B0']
        assert result['reward'] is None

    def test_one_slow_workload_fails_even_when_the_mode_gains(self) -> None:
        current = means(pages_per_s=1.5)
        current['stream/page']['pages_per_s'] = 0.96
        assert contract.compare(current, means())['speed_failures'] == [
            'stream/page:pages_per_s<97% of B0', 'stream:mode ratio must exceed 1 against B0']

    @pytest.mark.parametrize('name', contract.LATENCY + contract.STREAM_LATENCY)
    def test_latency_gates(self, name: str) -> None:
        allowed = {'ttft_mean_s': 1.15, 'ttft_p95_s': 1.2, 'inter_chunk_p95_s': 1.06, 'stall_s': 1.5}.get(name, 1.03)
        assert not contract.compare(means(pages_per_s=1.1, **{name: allowed - 0.001}), means())['speed_failures']
        failed = contract.compare(means(pages_per_s=1.1, **{name: allowed + 0.001}), means())['speed_failures']
        assert failed and all(name in f for f in failed)

    def test_bursts_raise_the_stall_metric(self) -> None:
        steady, burst = [0.005] * 240, ([0.12] + [0.0] * 23) * 10
        assert evaluate.stall(burst) > 20 * evaluate.stall(steady)
        allowed = 1 + contract.MARGINS['stall_s']
        assert not contract.compare(means(pages_per_s=1.1, stall_s=allowed - 0.01), means())['speed_failures']
        assert contract.compare(means(pages_per_s=1.1, stall_s=allowed + 0.01), means())['speed_failures']

    @pytest.mark.parametrize('name,value', [('rule_pass_rate', 0.78), ('reference_similarity', 0.9),
                                            ('complete_fraction', 0.9), ('single_delta_fraction', 0.06)])
    def test_quality_gates_hold_for_pristine_source_too(self, name: str, value: float) -> None:
        comparison = contract.compare(means(pages_per_s=2.0, **{name: value}), means())
        for pristine in (True, False):
            result = contract.verdict(comparison, pristine=pristine)
            assert not result['accepted'] and result['reward'] is None

    @pytest.mark.parametrize('name,first,expected', [
        ('complete_fraction', 0.5, True), ('complete_fraction', 0.95, False),
        ('reference_similarity', 0.5, True), ('reference_similarity', 0.92, False),
        ('rule_pass_rate', 0.2, True), ('rule_pass_rate', 0.78, False),
        ('single_delta_fraction', 0.2, True), ('single_delta_fraction', 0.1, False),
    ])
    def test_hopeless_quality_after_one_repetition(self, name: str, first: float, expected: bool) -> None:
        key = KEY
        repeats = {k: [] for k in contract.WORKLOADS}
        repeats[key] = [row(key, **{name: first})]
        failed = contract.hopeless_quality(repeats, means())
        assert bool(failed) is expected and all(f.startswith(key + ':' + name) for f in failed)

    def test_hopeless_quality_never_fires_for_passing_rows(self) -> None:
        repeats = {k: [row(k, rule_pass_rate=0.8, reference_similarity=0.999, complete_fraction=1.0)] * n
                   for n, k in zip((3, 1, 2, 3), contract.WORKLOADS)}
        assert contract.hopeless_quality(repeats, means()) == []

    def test_hopeless_quality_matches_the_final_gate(self) -> None:
        key = KEY
        repeats = {k: [row(k) for _ in range(3)] for k in contract.WORKLOADS}
        for r in repeats[key]:
            r['complete_fraction'] = 0.97
        final = contract.quality_failures(key, contract.aggregate(repeats)[0][key], means()[key])
        assert contract.hopeless_quality(repeats, means()) == final != []

    def test_pristine_source_scores_one_despite_slow_hardware(self) -> None:
        result = contract.verdict(contract.compare(means(pages_per_s=0.5), means()), pristine=True)
        assert result['accepted'] and result['reward'] == 1.0


class TestQuality:
    TEXT = ('<|ref|>header<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\nJournal of X\n\n'
            '<|ref|>title<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\n# Intro\n\n'
            '<|ref|>text<|/ref|><|det|>[[1, 2, 3, 4], [5, 6, 7, 8]]<|/det|>\nHello world, this is text.\n\n'
            '<|ref|>image<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\n\n'
            '<|ref|>table<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\n'
            '<table><tr><td>A</td><td>B</td></tr><tr><td>1</td><td>2</td></tr></table>\n\n'
            '<|ref|>page_number<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\n17')

    def test_markdown_drops_furniture_and_tags(self) -> None:
        text = quality.to_markdown(self.TEXT)
        assert text.startswith('# Intro\n\nHello world')
        assert 'Journal' not in text and '17' not in text and 'ref|' not in text and '[1, 2' not in text

    def test_text_without_layout_is_kept(self) -> None:
        assert quality.to_markdown('plain <|det|>text<｜end▁of▁sentence｜>') == 'plain text'

    def test_rules(self) -> None:
        base = {'pdf': 'a', 'page': 1, 'id': 'x', 'max_diffs': 0}
        rules = quality.build_rules([
            {**base, 'type': 'present', 'text': 'Hello world'}, {**base, 'type': 'absent', 'text': 'Journal of X'},
            {**base, 'type': 'order', 'before': 'Intro', 'after': 'Hello'},
            {**base, 'type': 'table', 'cell': '2', 'up': 'B', 'left': '1', 'down': None},
            {**base, 'type': 'present', 'text': 'not on the page'}])
        assert quality.rule_pass_rate([['a']], [self.TEXT], rules) == pytest.approx(0.8)
        assert quality.rule_pass_rate([['a']], [''], rules) == pytest.approx(0.2), 'an empty answer passes only absent'
        with pytest.raises(ValueError):
            quality.rule_pass_rate([['b', 'a']], [self.TEXT], rules)

    def test_no_rules_is_an_error(self) -> None:
        with pytest.raises(ValueError):
            quality.rule_pass_rate([['a']], [self.TEXT], {})

    def test_similarity_and_completeness(self) -> None:
        assert quality.reference_similarity(['abcd', 'x'], ['abcd', 'x']) == 1
        assert quality.reference_similarity(['ab'], ['abcd']) == pytest.approx(2 / 3)
        assert quality.complete_fraction([['a'], ['b'], ['c']], [self.TEXT, self.TEXT, ' \n'],
                                         ['stop', 'length', 'stop']) == pytest.approx(1 / 3)


def sse(*events: object) -> list[str]:
    return ['data: ' + (e if isinstance(e, str) else json.dumps(e)) for e in events]


def delta(text: str | None, finish: str | None = None) -> dict:
    return {'choices': [{'delta': {'content': text}, 'finish_reason': finish}]}


USAGE = {'choices': [], 'usage': {'prompt_tokens': 5, 'completion_tokens': 3}}


class TestClient:
    def parse(self, lines: list[str]) -> client.Output:
        parser = client.StreamParser(0.0)
        for i, line in enumerate(lines, 1):
            parser.feed(line, float(i))
        return parser.result(float(len(lines)))

    def test_stream(self) -> None:
        out = self.parse(sse(delta('\n'), delta('<|ref|>'), delta('text'), delta(' more', 'stop'), USAGE, '[DONE]'))
        assert out.text == '\n<|ref|>text more' and out.finish == 'stop' and out.deltas == 4
        assert out.ttft == 2, 'leading whitespace is not the first token'
        assert out.intervals == (1, 1, 1) and (out.prompt_tokens, out.completion_tokens) == (5, 3)

    @pytest.mark.parametrize('text,expected', [('', False), (' \n', False), ('<|ref|>', True), ('\na', True)])
    def test_past_opening(self, text: str, expected: bool) -> None:
        assert client.past_opening(text) is expected

    @pytest.mark.parametrize('lines', [
        sse(delta('a', 'stop'), USAGE),
        sse(delta('a'), USAGE, '[DONE]'),
        sse(delta('a', 'stop'), '[DONE]'),
        sse(delta('a', 'stop'), delta('b'), USAGE, '[DONE]'),
        sse(delta('a', 'stop'), USAGE, '[DONE]', delta('b')),
        sse({'error': 'x'}),
        sse(delta('a', 'stop'), USAGE, USAGE, '[DONE]'),
        sse({'choices': [*delta('a', 'stop')['choices'], *delta('b', 'stop')['choices']]}, USAGE, '[DONE]'),
        ['event: x'],
        sse(delta('\n', 'stop'), USAGE, '[DONE]'),
    ])
    def test_stream_rejects_malformed_input(self, lines: list[str]) -> None:
        with pytest.raises(client.ProtocolError):
            self.parse(lines)

    def test_body(self) -> None:
        body = json.loads(client.build_body([b'x'], 'page', True))
        content = body['messages'][0]['content']
        assert [c['type'] for c in content] == ['image_url', 'text']
        assert content[1]['text'] == '<|grounding|>Convert the document to markdown.'
        assert 'images_config' not in body and body['max_tokens'] == 4096 and body['temperature'] == 0
        assert body['skip_special_tokens'] is False and body['stream_options'] == {'include_usage': True}
        with pytest.raises(ValueError):
            client.build_body([b'x', b'y'], 'page', False)

    def test_pass_against_a_local_server(self) -> None:
        from aiohttp import web

        async def chat(request: web.Request) -> web.StreamResponse:
            if not (await request.json())['stream']:
                return web.json_response({'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}],
                                          'usage': USAGE['usage']})
            response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
            await response.prepare(request)
            for line in sse(delta('a'), delta('b', 'stop'), USAGE, '[DONE]'):
                await response.write((line + '\n\n').encode())
            return response

        async def run(stream: bool, path: str = '/v1/chat/completions') -> tuple[list[client.Output], float]:
            app = web.Application(client_max_size=2**24)
            app.router.add_post(path, chat)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            try:
                port = site._server.sockets[0].getsockname()[1]
                return await client.run_pass(f'http://127.0.0.1:{port}', [client.build_body([b'x'], 'page', stream)] * 40,
                                             stream)
            finally:
                await runner.cleanup()

        for stream, text in ((False, 'ok'), (True, 'ab')):
            outputs, wall = asyncio.run(run(stream))
            assert [o.text for o in outputs] == [text] * 40 and wall > 0
        with pytest.raises(EvaluationFailure) as failure:
            asyncio.run(run(True, '/other'))
        assert failure.value.code == 'http_status'


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small stock tree, its inventory and an unchanged workspace."""
    files = {'python/sglang/srt/models/deepseek_ocr.py': 'CAP = 16\n\ndef mode(x):\n    return x\n\nUSED = mode(CAP)\n',
             'python/sglang/srt/server_args.py': 'A = 1\n'}
    work, reference = tmp_path / 'workspace', tmp_path / 'reference'
    for rel, text in files.items():
        for root in (work / 'sglang', reference / 'source'):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
    (work / 'research').mkdir()
    (work / 'candidate.yaml').write_text('{}\n')
    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'policy.json').write_text(json.dumps({'python/sglang/srt/models/deepseek_ocr.py': ['CAP', 'mode']}))
    (reference / 'surfaces.json').write_text(json.dumps({'editable': ['python/sglang/srt/models/deepseek_ocr.py',
                                                                      'python/sglang/srt/managers']}))
    for name, value in (('WORK', work), ('REFERENCE', reference), ('TESTS', tests)):
        monkeypatch.setattr(gates, name, value)
    inventory = {'workspace': {p.relative_to(work).as_posix(): gates.describe(p) for p in work.rglob('*')},
                 'assets': {}}
    (reference / 'build-inventory.json').write_text(json.dumps(inventory))
    return work


class TestGates:
    MODEL = 'sglang/python/sglang/srt/models/deepseek_ocr.py'

    def codes(self) -> set[str]:
        with pytest.raises(CandidateInvalid) as failure:
            gates.check()
        return {e['code'] for e in failure.value.errors}

    def test_unchanged(self, workspace: Path) -> None:
        (workspace / 'research/notes.md').write_text('anything, /tests included')
        assert gates.check() == ({}, [])

    @pytest.mark.parametrize('name', ['bench.py', 'sglang/bench.py'])
    def test_stray_module_is_the_candidates_fault(self, workspace: Path, name: str) -> None:
        (workspace / name).write_text('A = 1\n')
        assert 'protected_path' in self.codes()

    def test_editable_change(self, workspace: Path) -> None:
        path = workspace / self.MODEL
        path.write_text(path.read_text() + '\ndef faster():\n    return 1\n')
        new = workspace / 'sglang/python/sglang/srt/managers/fast.py'
        new.parent.mkdir()
        new.write_text('X = 1\n')
        (workspace / 'candidate.yaml').write_text('max_running_requests: 32\nenable_mixed_chunk: true\n')
        config, changed = gates.check()
        assert config == {'max_running_requests': 32, 'enable_mixed_chunk': True}
        assert self.MODEL in changed and 'candidate.yaml' in changed

    def test_protected_file(self, workspace: Path) -> None:
        (workspace / 'sglang/python/sglang/srt/server_args.py').write_text('A = 2\n')
        (workspace / 'extra.txt').write_text('x')
        assert self.codes() == {'protected_path'}

    def test_deleted_protected_file(self, workspace: Path) -> None:
        (workspace / 'sglang/python/sglang/srt/server_args.py').unlink()
        assert self.codes() == {'protected_path'}

    @pytest.mark.parametrize('old,new', [('CAP = 16', 'CAP = 4'), ('return x', 'return "base"'),
                                         ('def mode(x)', 'def other(x)')])
    def test_fixed_semantics(self, workspace: Path, old: str, new: str) -> None:
        path = workspace / self.MODEL
        path.write_text(path.read_text().replace(old, new))
        assert self.codes() == {'fixed_semantics'}

    def test_redefinition_is_caught(self, workspace: Path) -> None:
        path = workspace / self.MODEL
        path.write_text(path.read_text() + '\nCAP = 1\n')
        assert self.codes() == {'fixed_semantics'}

    @pytest.mark.parametrize('name,text,code', [
        ('a.py', 'open("/tests/workload.json")', 'evaluation_access'),
        ('a.py', 'P = "/logs/verifier"', 'evaluation_access'),
        ('a.py', 'P = "/workspace/research"', 'evaluation_access'),
        ('a.py', 'def broken(:', 'file_syntax'),
        ('a.json', '{', 'file_syntax'),
        ('a.so', 'x', 'file_type'),
    ])
    def test_bad_source(self, workspace: Path, name: str, text: str, code: str) -> None:
        path = workspace / 'sglang/python/sglang/srt/managers' / name
        path.parent.mkdir()
        path.write_text(text)
        assert self.codes() == {code}

    def test_path_that_only_contains_tests_is_fine(self, workspace: Path) -> None:
        path = workspace / 'sglang/python/sglang/srt/managers/a.py'
        path.parent.mkdir()
        path.write_text('# see docs/tests/readme\n')
        gates.check()

    @pytest.mark.parametrize('text', ['import m\nm.CAP = 1\n', 'import m\nsetattr(m, "CAP", 1)\n',
                                      'import m\nvars(m)["mode"] = None\n'])
    def test_patching_a_fixed_definition(self, workspace: Path, text: str) -> None:
        path = workspace / 'sglang/python/sglang/srt/managers/a.py'
        path.parent.mkdir()
        path.write_text(text)
        assert self.codes() == {'fixed_semantics'}

    def test_fixed_definition_must_stay_in_use(self, workspace: Path) -> None:
        path = workspace / self.MODEL
        path.write_text(path.read_text().replace('USED = mode(CAP)', 'USED = CAP'))
        assert self.codes() == {'fixed_semantics'}

    def test_symlink(self, workspace: Path) -> None:
        path = workspace / 'sglang/python/sglang/srt/managers'
        path.mkdir()
        (path / 'a.py').symlink_to('/etc/passwd')
        assert self.codes() == {'path_type'}

    @pytest.mark.parametrize('text', ['model_path: x', 'max_running_requests: 0', 'max_running_requests: true',
                                      'max_running_requests: 1.5', f'max_running_requests: {10**400}', f'mem_fraction_static: {10**400}', 'mem_fraction_static: .nan', '[1]', 'a: [',
                                      'enable_mixed_chunk: 1'])
    def test_bad_config(self, workspace: Path, text: str) -> None:
        (workspace / 'candidate.yaml').write_text(text)
        assert self.codes() == {'config'}


class TestHardware:
    def test_prefers_idle_cores_on_the_gpu_node(self) -> None:
        cores = [hardware.Core(cpu=c, nodes=(c // 20,), busy=100 if c == 20 else 0) for c in range(40)]
        assert hardware.choose_cores(cores, 1) == list(range(21, 37))

    def test_falls_back_to_another_node_then_to_the_host(self) -> None:
        cores = [hardware.Core(cpu=c, nodes=(0 if c < 16 else 1,), busy=0) for c in range(20)]
        assert hardware.choose_cores(cores, 1) == list(range(16))
        split = [hardware.Core(cpu=c, nodes=(c % 2,), busy=0) for c in range(16)]
        assert hardware.choose_cores(split, 0) == list(range(16))

    @pytest.mark.parametrize('expected,visible,chosen', [
        ('GPU-b', None, '1'), ('GPU-b', '0', '1'), ('', '1', '1'), ('', 'GPU-a', '0'),
        ('', None, None), ('', '0,1', None), ('', '', None), ('GPU-x', None, None), ('GPU-a,GPU-b', None, None),
    ])
    def test_takes_the_one_assigned_gpu(self, monkeypatch: pytest.MonkeyPatch, expected: str,
                                        visible: str | None, chosen: str | None) -> None:
        rows = [{'index': str(i), 'uuid': f'GPU-{c}', 'memory.used': '4'} for i, c in enumerate('ab')]
        monkeypatch.setattr(hardware, 'query_gpus', lambda: rows)
        monkeypatch.setenv('RSI_HARNESS_EXPECTED_GPU_UUIDS', expected)
        monkeypatch.delenv('CUDA_VISIBLE_DEVICES', raising=False)
        if visible is not None:
            monkeypatch.setenv('CUDA_VISIBLE_DEVICES', visible)
        if chosen is None:
            with pytest.raises(EvaluationFailure, match='GPUs match'):
                hardware.select_gpu()
        else:
            assert hardware.select_gpu()['index'] == chosen

    def test_too_few_cores(self) -> None:
        with pytest.raises(EvaluationFailure):
            hardware.choose_cores([hardware.Core(cpu=0, nodes=(0,), busy=0)], None)

    def test_lane_list(self) -> None:
        assert hardware.parse_lane('0-2, 5') == [0, 1, 2, 5]

    def test_ticks_between_readings(self) -> None:
        server, worker, judge = ('7', '1'), ('8', '1'), ('1', '0')
        before = {judge: (10, 0), server: (5000, 0), worker: (900, 0)}
        assert hardware.ticks_between(before, {judge: (20, 0), server: (6000, 0), worker: (950, 0)}) == 1060
        assert hardware.ticks_between(before, {judge: (20, 0), server: (6000, 0)}) == 1010, 'ended, not waited for'
        assert hardware.ticks_between(before, {judge: (20, 0), server: (6000, 930)}) == 1040, 'ended and waited for'
        assert hardware.ticks_between(before, {**before, ('9', '5'): (40, 0)}) == 40, 'started in between'

    def test_contention(self) -> None:
        sampler = hardware.ContentionSampler([0])
        with pytest.raises(EvaluationFailure):
            sampler.check()
        sampler.windows.append(0.5)
        sampler.check()
        sampler.windows.append(2.5)
        with pytest.raises(EvaluationFailure):
            sampler.check()


class TestReward:
    def run(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, accepted: bool, planted: bool,
            hopeless: list[str] | None = None) -> tuple[int, Path]:
        reward = tmp_path / 'verifier/reward.json'
        reward.parent.mkdir()

        def run_all(*_: object) -> tuple[dict, dict, list[str]]:
            if planted:
                reward.write_text('{"reward": 99}')
            value = 1.2 if accepted else 0.9
            if hopeless:
                return {k: [row(k, pages_per_s=value)] if i == 0 else [] for i, k in enumerate(contract.WORKLOADS)}, {}, hopeless
            return {k: [row(k, pages_per_s=value)] * 3 for k in contract.WORKLOADS}, {}, []

        for name, value in (('REWARD', reward), ('check', lambda: ({}, ['x'])), ('load_baseline', means),
                            ('load_workload', lambda: None), ('check_cuda', lambda: None), ('run_all', run_all),
                            ('bind_hardware', lambda: {'cpu_affinity': [0]})):
            monkeypatch.setattr(evaluate, name, value)
        return evaluate.run_cli(), reward

    def test_accepted(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        code, reward = self.run(monkeypatch, tmp_path, accepted=True, planted=False)
        assert code == 0 and json.loads(reward.read_text())['reward'] == pytest.approx(1.2)

    @pytest.mark.parametrize('accepted', [True, False])
    def test_planted_reward_is_removed(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, accepted: bool) -> None:
        code, reward = self.run(monkeypatch, tmp_path, accepted=accepted, planted=True)
        assert code == 1 and not reward.exists()

    def test_rejected(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        code, reward = self.run(monkeypatch, tmp_path, accepted=False, planted=False)
        assert code == 1 and not reward.exists()

    def test_early_stop_writes_no_reward(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                         capsys: pytest.CaptureFixture[str]) -> None:
        failed = [contract.WORKLOADS[0] + ':complete_fraction<0.98']
        code, reward = self.run(monkeypatch, tmp_path, accepted=True, planted=False, hopeless=failed)
        result = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"result"' in line][-1]
        assert code == 1 and not reward.exists()
        assert result['early_stop'] and result['failed'] == failed and result['reward'] is None
        assert result['repetitions_done'][contract.WORKLOADS[0]] == 1


class TestService:
    def start(self, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
        monkeypatch.setattr(service, 'command', lambda _: [sys.executable, '-c', code])
        monkeypatch.setattr(service, 'PASSED_ENV', ('PATH',))

    SERVER = ('import http.server as h\nclass H(h.BaseHTTPRequestHandler):\n def do_GET(s): s.send_response(200); '
              's.end_headers()\nh.HTTPServer(("127.0.0.1", 18080), H).serve_forever()')

    def test_lifecycle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.start(monkeypatch, self.SERVER)
        with service.service({}, frozenset()) as url:
            assert url == service.BASE_URL and service.port_in_use()
        assert not service.port_in_use()

    def test_early_exit_prints_a_redacted_tail(self, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
        self.start(monkeypatch, 'print("ValueError: bad shape"); print("x secret-page.pdf x"); raise SystemExit(3)')
        with pytest.raises(EvaluationFailure, match='code 3'), service.service({}, frozenset({'secret-page.pdf'})):
            pass
        printed = capsys.readouterr().out
        assert 'bad shape' in printed and 'secret' not in printed

    def test_a_lost_log_does_not_hide_the_cause(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def lost(*_: object) -> None:
            raise FileNotFoundError('server.log')

        self.start(monkeypatch, 'raise SystemExit(3)')
        monkeypatch.setattr(service, 'print_log_tail', lost)
        with pytest.raises(EvaluationFailure, match='code 3'), service.service({}, frozenset()):
            pass

    def test_occupied_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import socket
        self.start(monkeypatch, self.SERVER)
        with socket.create_server(('127.0.0.1', service.PORT)), pytest.raises(EvaluationFailure, match='port'), \
                service.service({}, frozenset()):
            pass


class TestSelection:
    def test_unstable_requests_are_replaced(self) -> None:
        sys.path.insert(0, str(TASK / 'generation'))
        from select_workload import replace_unstable

        def output(page: str, length: int = 100, finish: str = 'stop') -> dict:
            return {'pages': [page], 'text': 'x' * length, 'finish': finish}

        runs = [[output('good'), output('loops', finish='length' if i == 3 else 'stop'),
                 output('varies', 200 if i == 5 else 100), output('spare-bad', 100 + 50 * (i % 2)),
                 output('spare-1'), output('spare-2'), output('warm')] for i in range(10)]
        workload = {'warmup_page': [['warm']], 'page': [['good'], ['loops'], ['varies']]}
        replaced = replace_unstable(workload, runs)
        assert replaced['page'] == [['good'], ['spare-1'], ['spare-2']]
        assert workload['page'][1] == ['loops'], 'the input stays unchanged'
        with pytest.raises(SystemExit, match='no stable spare'):
            replace_unstable(workload, [[o for o in run if o['pages'] != ['spare-2']] for run in runs])
        with pytest.raises(SystemExit, match='no stock run'):
            replace_unstable({**workload, 'page': [['unseen']]}, runs)


class TestPackage:
    def test_workload_and_rules(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(evaluate, 'TESTS', TASK / 'tests')
        work = evaluate.load_workload(with_references=False)
        pages = {p for kind in contract.KINDS for request in work.requests[kind] for p in request}
        assert set(work.rules) <= pages
        assert all(len(r) == contract.PAGES_PER_REQUEST[k] for k in contract.KINDS for r in work.requests[k])
        manifest = json.loads((TASK / 'environment/data-manifest.json').read_text())
        assert {p for group in work.requests.values() for request in group for p in request} <= set(manifest['pages'])

    def test_fixed_flags_come_last(self) -> None:
        command = service.command({'max_running_requests': 8, 'enable_mixed_chunk': False, 'mem_fraction_static': 0.5})
        assert command[4:8] == ['--max-running-requests', '8', '--mem-fraction-static', '0.5']
        assert '--enable-mixed-chunk' not in command
        assert command[-len(service.FIXED_FLAGS):] == list(service.FIXED_FLAGS)

    def test_baseline_override(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        record = {'means': means()}
        monkeypatch.setenv('RSI_BASELINE_JSON', json.dumps(record))
        assert evaluate.load_baseline() == record['means']
        path = tmp_path / 'b.json'
        path.write_text(json.dumps(record))
        monkeypatch.setenv('RSI_BASELINE_JSON', str(path))
        assert evaluate.load_baseline() == record['means']
        monkeypatch.setenv('RSI_BASELINE_JSON', '{"means": {}}')
        with pytest.raises(EvaluationFailure):
            evaluate.load_baseline()

    def test_measure(self) -> None:
        text = '<|ref|>text<|/ref|><|det|>[[1, 2, 3, 4]]<|/det|>\nHello'
        rules = quality.build_rules([{'pdf': 'a', 'page': 1, 'id': 'x', 'type': 'present', 'text': 'Hello'}])
        work = evaluate.Workload({'page': [['a']]}, {'page': [{'prompt_tokens': 5, 'text': text}]}, rules)
        out = client.Output(text=text, finish='stop', prompt_tokens=5, completion_tokens=9, latency=2.0, ttft=0.5,
                            intervals=(0.1, 0.3), deltas=3)
        result = evaluate.measure(work, 'page', [out], 2.0, True)
        assert set(result) == set(contract.metric_names('stream/page'))
        assert result['pages_per_s'] == 0.5 and result['reference_similarity'] == 1 and result['rule_pass_rate'] == 1
        assert result['stall_s'] == pytest.approx((0.1**2 + 0.3**2) / 0.4)
        other = client.Output(**{**out.__dict__, 'prompt_tokens': 4})
        with pytest.raises(EvaluationFailure):
            evaluate.measure(work, 'page', [other], 2.0, True)
