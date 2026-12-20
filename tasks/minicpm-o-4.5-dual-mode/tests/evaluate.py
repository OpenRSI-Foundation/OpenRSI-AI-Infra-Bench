"""Judge entry point: six fresh candidate servers, then ASR and the other audio scorers from the stock source."""
import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import wave
from pathlib import Path
from typing import Any

TESTS = Path('/tests')
sys.path.insert(0, str(TESTS))

from contract import (CONCURRENCY, MODES, PROTOCOL, QUALITY, ROWS, SCORER_METRICS, SCORERS, SEEDS, WARMUP,
                      WER, aggregate, check_means, compare, metric_names, verdict)
from errors import CandidateInvalid, EvaluationFailure, authority_json, emit
from gates import check
from hardware import ContentionSampler, bind_hardware, wait_gpu_idle
from service import ASSETS, PYTHON, environment, service

ORIGINAL = '/opt/omni-reference/source'
REWARD = Path('/logs/verifier/reward.json')
CLIENT_TIMEOUT_S = 3600
TASK = PROTOCOL['task']
SUMMARY_KEYS = {'utmos': 'utmos_mean', 'similarity': 'speaker_similarity_mean'}


def run_client(job: dict[str, Any], work: Path, category: str) -> None:
    """Run tests/client.py from the stock source in its own process, with a clean environment."""
    path = work / f"job-{job['action']}.json"
    path.write_text(json.dumps(job))
    log = work / f"client-{job['action']}.log"
    env = {**environment(str(work), ORIGINAL), 'SEEDTTS_SIM_CACHE_DIR': f'{ASSETS}/speaker_sim',
           'UTMOS_CACHE_DIR': f'{ASSETS}/utmos', 'PYTHONPATH': ''}
    try:
        with log.open('wb') as sink:
            done = subprocess.run([PYTHON, '-I', '-B', str(TESTS / 'client.py'), str(path)], cwd=work, env=env,
                                  stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                  timeout=CLIENT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise EvaluationFailure(category, 'client_timeout', 'Requests must finish.',
                                condition=f"{job['action']} took more than {CLIENT_TIMEOUT_S} s") from None
    if done.returncode != 0:
        tail = log.read_text(errors='replace').splitlines()[-15:]
        for line in tail:
            print('client: ' + line[:400], flush=True)
        raise EvaluationFailure(category, f"{job['action']}_failed", 'Read the client log lines above.',
                                condition=f'client exited with code {done.returncode}')


def audio_facts(path: Path) -> dict[str, Any]:
    with wave.open(str(path), 'rb') as w:
        rate, channels, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
    return {'format': [rate, channels, width], 'seconds': frames / rate,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def read_pass(out: Path, stream: bool) -> tuple[dict[str, float], dict[str, str]]:
    """Speed metrics of one pass from the stock client's results, and a digest of every WAV it saved."""
    results = json.loads((out / 'speed_results.json').read_text())
    summary, rows = results['summary'], results['per_request']
    if summary.get('completed_requests') != ROWS or summary.get('failed_requests') or len(rows) != ROWS:
        failed = [r for r in rows if not r.get('is_success')]
        raise EvaluationFailure('candidate_runtime', 'failed_requests', 'Every request must return audio.',
                                condition=f"{len(failed)} of {ROWS} failed: {(failed or [{}])[0].get('error', '')}"[:300])
    expected = PROTOCOL['audio_format']
    digests = {}
    for row in rows:
        facts = audio_facts(Path(row['wav_path']))
        if facts['format'] != expected:
            raise EvaluationFailure('candidate_invalid', 'audio_format', 'Return audio in the stock format.',
                                    condition=f"{row['id']}: {facts['format']} instead of {expected}")
        if abs(facts['seconds'] - row['audio_duration_s']) > 0.01:
            raise EvaluationFailure('candidate_invalid', 'audio_mismatch', 'The saved audio must be what was sent.',
                                    condition=f"{row['id']}: WAV length differs from the response")
        digests[row['wav_path']] = facts['sha256']
    metrics = {name: float(summary[name]) for name in metric_names('stream' if stream else 'nonstream')
               if name in summary and name not in ('throughput_qps',)}
    metrics['throughput_qps'] = ROWS / float(summary['wall_clock_s'])
    metrics['coverage'] = len(rows)
    if stream:
        if any(r.get('audio_ttfp_s') is None for r in rows):
            raise EvaluationFailure('candidate_invalid', 'no_stream', 'Send audio in chunks as it is decoded.',
                                    condition='a streamed request reported no first audio chunk')
        if 'multi_chunk_fraction' in metric_names('stream'):
            metrics['multi_chunk_fraction'] = sum(len(r.get('inter_chunk_s') or []) > 0 for r in rows) / ROWS
    return metrics, digests


def generate(work: Path, mode: str, seed: int, sampler: ContentionSampler, b0_names: tuple[str, ...]
             ) -> tuple[dict[str, float], Path, dict[str, str], dict[str, Any]]:
    out = work / f'{mode}-{seed}'
    job = {'action': 'generate', 'original': ORIGINAL, 'model_name': PROTOCOL['model_name'], 'output_dir': str(out),
           'rows': ROWS, 'warmup': WARMUP, 'concurrency': CONCURRENCY, 'stream': mode == 'stream', 'seed': seed,
           'reference_audio_field': PROTOCOL['reference_audio_field']}
    wait_gpu_idle()
    with service(PROTOCOL['model_path'], PROTOCOL['model_name'], PROTOCOL['server_args']) as facts:
        job['port'] = facts['port']
        with sampler:
            run_client(job, work, 'candidate_runtime')
        metrics, digests = read_pass(out, mode == 'stream')
    missing = [n for n in b0_names if n not in metrics and n not in QUALITY]
    if missing:
        raise EvaluationFailure('candidate_invalid', 'metrics', 'The stock client could not measure every metric.',
                                condition=f'missing {missing}')
    return metrics, out, digests, facts


def verify_unchanged(digests: dict[str, str]) -> None:
    for path, digest in digests.items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
            raise EvaluationFailure('candidate_invalid', 'audio_changed', 'Do not touch the Judge files.',
                                    condition='a saved WAV changed after its pass')


def score(work: Path, passes: list[tuple[str, int, Path, dict[str, str]]]) -> dict[tuple[str, int], dict[str, float]]:
    """Transcribe every pass with one stock ASR server, then run the other stock audio scorers."""
    scores: dict[tuple[str, int], dict[str, float]] = {}
    wait_gpu_idle()
    asr = 'Qwen/Qwen3-ASR-1.7B'
    with service(asr, asr, [], source=ORIGINAL, category='infrastructure') as facts:
        for mode, seed, out, digests in passes:
            verify_unchanged(digests)
            run_client({'action': 'transcribe', 'original': ORIGINAL, 'model_name': PROTOCOL['model_name'],
                        'output_dir': str(out), 'rows': ROWS, 'port': facts['port'], 'asr_model': asr,
                        'asr_concurrency': PROTOCOL['asr_concurrency']}, work, 'infrastructure')
            wer = json.loads((out / 'wer_results.json').read_text())['summary']
            if wer['evaluated'] != ROWS:
                raise EvaluationFailure('candidate_runtime', 'asr_coverage', 'Every WAV must be transcribable.',
                                        condition=f"{wer['evaluated']} of {ROWS} transcribed")
            scores[mode, seed] = {WER: float(wer[WER]),
                                  'n_above_50_pct_wer': float(wer['n_above_50_pct_wer'])}
    for scorer in SCORERS:
        wait_gpu_idle()
        for mode, seed, out, digests in passes:
            verify_unchanged(digests)
            run_client({'action': scorer, 'original': ORIGINAL, 'model_name': PROTOCOL['model_name'],
                        'output_dir': str(out), 'rows': ROWS}, work, 'infrastructure')
            name = SCORER_METRICS[scorer]
            found = json.loads((out / f'{scorer}_results.json').read_text())['summary']
            if found['evaluated'] != ROWS:
                raise EvaluationFailure('candidate_runtime', f'{scorer}_coverage', 'Every WAV must be scoreable.',
                                        condition=f"{found['evaluated']} of {ROWS} scored")
            scores[mode, seed][name] = float(found[SUMMARY_KEYS[scorer]])
    return scores


def run_all(sampler: ContentionSampler) -> dict[str, list[dict[str, float]]]:
    with tempfile.TemporaryDirectory(prefix='omni-passes-', dir='/tmp', ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        work.chmod(0o700)
        passes, speed = [], {}
        for repetition, seed in enumerate(SEEDS, start=1):
            for mode in MODES:
                started = time.monotonic()
                metrics, out, digests, facts = generate(work, mode, seed, sampler, metric_names(mode))
                passes.append((mode, seed, out, digests))
                speed[mode, seed] = metrics
                emit({'status': 'pass_complete', 'mode': mode, 'repetition': repetition, 'seed': seed,
                      'startup_s': facts['startup_s'], 'seconds': round(time.monotonic() - started, 1),
                      'metrics': metrics, 'contention': sampler.summary()})
                sampler.check()
        quality = score(work, passes)
    repeats: dict[str, list[dict[str, float]]] = {mode: [] for mode in MODES}
    for (mode, seed), metrics in speed.items():
        row = {**metrics, **quality[mode, seed]}
        repeats[mode].append({name: row[name] for name in metric_names(mode)})
        emit({'status': 'repeat_complete', 'mode': mode, 'seed': seed, 'metrics': repeats[mode][-1]})
    return repeats


def load_baseline() -> dict[str, dict[str, float]]:
    """B0 means: RSI_BASELINE_JSON (inline JSON or a path) when set, else baseline.json."""
    override = os.environ.get('RSI_BASELINE_JSON', '').strip()
    try:
        if override.startswith('{'):
            record = json.loads(override)
        else:
            record = authority_json(Path(override) if override else TESTS / 'baseline.json', 'baseline')
        check_means(record.get('means'))
    except ValueError as exc:
        raise EvaluationFailure('infrastructure', 'baseline', 'Calibrate again with tests/calibrate.py.',
                                condition=str(exc)[:300]) from None
    return record['means']


def check_cuda() -> None:
    probe = 'import torch; assert torch.cuda.is_available() and torch.cuda.device_count() == 1'
    if subprocess.run([PYTHON, '-I', '-c', probe], capture_output=True, timeout=300).returncode:
        raise EvaluationFailure('infrastructure', 'cuda', 'Check the CUDA runtime and single-GPU visibility.')


def judge() -> int:
    if REWARD.exists():
        raise EvaluationFailure('infrastructure', 'stale_reward', 'Start with an empty /logs/verifier.')
    hardware = bind_hardware()
    changed = check()
    b0 = load_baseline()
    check_cuda()
    sampler = ContentionSampler(hardware['cpu_affinity'])
    means, ranges = aggregate(run_all(sampler))
    if check() != changed:
        raise EvaluationFailure('candidate_invalid', 'workspace_changed', 'The workspace changed during the evaluation.')
    result = verdict(compare(means, b0), pristine=not changed)
    emit({'status': 'result', 'hardware': hardware, 'contention': sampler.summary(), 'changed_paths': changed[:200],
          'means': means, 'ranges': ranges, **result})
    if REWARD.exists():
        raise EvaluationFailure('candidate_invalid', 'planted_reward', 'Only the Judge may write the reward.')
    if not result['accepted']:
        return 1
    REWARD.parent.mkdir(parents=True, exist_ok=True)
    with REWARD.open('x', encoding='utf-8') as f:
        json.dump({'reward': result['reward']}, f, allow_nan=False)
    return 0


def calibrate() -> int:
    """Measure B0 on this GPU with the stock source and print it as one RSI_BASELINE_JSON line."""
    hardware = bind_hardware()
    if check():
        raise EvaluationFailure('infrastructure', 'calibration_dirty_workspace', 'Calibrate the unchanged image.')
    check_cuda()
    sampler = ContentionSampler(hardware['cpu_affinity'])
    means, ranges = aggregate(run_all(sampler))
    emit({'status': 'calibrated', 'hardware': hardware, 'contention': sampler.summary()})
    record = {'schema': 1, 'task': TASK, 'reference_gpu': hardware['gpu_name'], 'means': means, 'ranges': ranges}
    print('RSI_BASELINE_JSON=' + json.dumps(record, allow_nan=False, sort_keys=True), flush=True)
    return 0


def raise_interrupt(*_: object) -> None:
    raise KeyboardInterrupt


def run_cli(*, calibration: bool = False) -> int:
    signal.signal(signal.SIGTERM, raise_interrupt)
    try:
        code = calibrate() if calibration else judge()
        if code == 0:
            return 0
    except CandidateInvalid as exc:
        emit({'status': 'candidate_invalid', 'errors': exc.errors[:50], 'error_count': len(exc.errors)})
    except EvaluationFailure as exc:
        emit({'status': exc.category, 'code': exc.code, 'condition': exc.condition, 'hint': exc.hint})
    except BaseException as exc:
        frames = [f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)]
        emit({'status': 'infrastructure', 'code': 'unexpected', 'condition': type(exc).__name__, 'frames': frames[-5:],
              'hint': 'No reward was written. Report this if the stock source also fails.'})
    if not calibration:
        with contextlib.suppress(OSError):
            REWARD.unlink(missing_ok=True)
    return 1


if __name__ == '__main__':
    sys.exit(run_cli())
