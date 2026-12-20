"""Judge entry point: six fresh servers, twelve scored passes, comparison with the fixed B0."""
import asyncio
import gzip
import json
import os
import signal
import statistics
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TESTS = Path('/tests')
REFERENCE = Path('/opt/ocr-reference')
sys.path[:0] = [str(TESTS), str(REFERENCE / 'judge-site')]

from client import CONCURRENCY, Output, load_bodies, run_pass
from contract import (KINDS, MODES, PAGES_PER_REQUEST, REPETITIONS, REQUESTS, WARMUP_REQUESTS, WORKLOADS,
                      aggregate, check_means, compare, hopeless_quality, verdict)
from errors import CandidateInvalid, EvaluationFailure, authority_json, emit
from gates import check
from hardware import ContentionSampler, bind_hardware, wait_gpu_idle
from quality import build_rules, complete_fraction, reference_similarity, rule_pass_rate
from service import service

PAGES = Path('/opt/ocr-assets/pages')
REWARD = Path('/logs/verifier/reward.json')
MIN_PROTECTED_CHARS = 12
TASK = 'rsi/unlimited-ocr-2-dual-mode'


@dataclass(frozen=True)
class Workload:
    requests: dict[str, list[list[str]]]
    references: dict[str, list[dict[str, Any]]] | None
    rules: dict[str, list[Any]]
    protected: frozenset[str] = frozenset()


def load_references() -> dict[str, list[dict[str, Any]]]:
    """Stock outputs in workload order: {kind: [{"prompt_tokens": int, "text": str}]}."""
    references = json.loads(gzip.decompress((TESTS / 'reference-outputs.json.gz').read_bytes()))
    if {k: len(v) for k, v in references.items()} != REQUESTS:
        raise ValueError('reference outputs do not match the workload')
    return references


def protected_text(requests: dict[str, list[list[str]]], rows: list[dict[str, Any]],
                   references: dict[str, list[dict[str, Any]]] | None) -> frozenset[str]:
    """Page names, rule texts and answer lines, which no output of the Judge may show."""
    names = {Path(p).stem for group in requests.values() for request in group for p in request}
    texts = {v for row in rows for k, v in row.items() if isinstance(v, str) and k not in ('type', 'pdf')}
    lines = {line.strip() for rs in (references or {}).values() for r in rs for line in r['text'].splitlines()}
    return frozenset(t for t in names | texts | lines if len(t) >= MIN_PROTECTED_CHARS)


def load_workload(*, with_references: bool = True) -> Workload:
    try:
        requests = json.loads((TESTS / 'workload.json').read_text())
        sizes = {**REQUESTS, **{f'warmup_{k}': n for k, n in WARMUP_REQUESTS.items()}}
        if {k: len(v) for k, v in requests.items()} != sizes:
            raise ValueError('request counts differ from the contract')
        pages = [p for group in requests.values() for request in group for p in request]
        if len(set(pages)) != len(pages):
            raise ValueError('a page is used twice')
        rows = [json.loads(line) for line in (TESTS / 'rules.jsonl').read_text().splitlines()]
        references = load_references() if with_references else None
        return Workload(requests, references, build_rules(rows), protected_text(requests, rows, references))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationFailure('infrastructure', 'workload', 'Restore tests/ from the clean task package.',
                                condition=f'{type(exc).__name__}: {exc}'[:300]) from None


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


def percentile95(values: list[float]) -> float:
    import numpy
    return float(numpy.percentile(values, 95))


def stall(intervals: list[float]) -> float:
    """Time-weighted mean gap. Text sent in bursts raises it, although most gaps are then near zero."""
    return sum(v * v for v in intervals) / sum(intervals)


def stream_metrics(outputs: list[Output]) -> dict[str, float]:
    """TTFT leaves out the opening burst, when all workers send at once and wait for each other."""
    intervals = [v for o in outputs for v in o.intervals]
    ttft = [o.ttft for o in outputs[CONCURRENCY:] or outputs if o.ttft is not None]
    if any(o.ttft is None for o in outputs) or not sum(intervals):
        raise EvaluationFailure('candidate_invalid', 'no_stream', 'Send the text in increments as it is decoded.',
                                condition='a stream has no text, or no stream has two increments')
    return {'ttft_mean_s': statistics.mean(ttft), 'ttft_p95_s': percentile95(ttft),
            'inter_chunk_mean_s': statistics.mean(intervals), 'inter_chunk_p95_s': percentile95(intervals),
            'stall_s': stall(intervals),
            'single_delta_fraction': statistics.mean(float(o.deltas < 2) for o in outputs)}


def measure(work: Workload, kind: str, outputs: list[Output], wall: float, stream: bool) -> dict[str, float]:
    requests, texts = work.requests[kind], [o.text for o in outputs]
    latencies = [o.latency for o in outputs]
    similarity = 1.0
    if work.references is not None:
        references = work.references[kind]
        if [o.prompt_tokens for o in outputs] != [r['prompt_tokens'] for r in references]:
            raise EvaluationFailure('candidate_invalid', 'prompt_tokens',
                                    'Keep the image tiling and the prompt layout of the stock server.',
                                    condition='prompt token counts differ from the stock server')
        similarity = reference_similarity(texts, [r['text'] for r in references])
    return {'pages_per_s': len(requests) * PAGES_PER_REQUEST[kind] / wall,
            'output_tokens_per_s': sum(o.completion_tokens for o in outputs) / wall,
            'latency_mean_s': statistics.mean(latencies), 'latency_p95_s': percentile95(latencies),
            'rule_pass_rate': rule_pass_rate(requests, texts, work.rules), 'reference_similarity': similarity,
            'complete_fraction': complete_fraction(requests, texts, [o.finish for o in outputs]),
            'coverage': len(outputs), **(stream_metrics(outputs) if stream else {})}


def run_service(work: Workload, config: dict[str, Any], mode: str, sampler: ContentionSampler
                ) -> dict[str, tuple[dict[str, float], list[Output]]]:
    """One fresh server: for each kind, warm up on other pages, then one timed pass."""
    stream, results = mode == 'stream', {}
    wait_gpu_idle()
    with service(config, work.protected) as url:
        for kind in KINDS:
            warmup = load_bodies(PAGES, work.requests[f'warmup_{kind}'], kind, stream)
            bodies = load_bodies(PAGES, work.requests[kind], kind, stream)
            asyncio.run(run_pass(url, warmup, stream))
            with sampler:
                outputs, wall = asyncio.run(run_pass(url, bodies, stream))
            results[kind] = measure(work, kind, outputs, wall, stream), outputs
    return results


def run_all(work: Workload, config: dict[str, Any], sampler: ContentionSampler,
            b0: dict[str, dict[str, float]] | None = None
            ) -> tuple[dict[str, list[dict[str, float]]], dict[str, list[Output]], list[str]]:
    """All repetitions; also return one output per request, the first that ended by itself.

    With `b0`, stop after any server once a quality gate fails whatever the remaining servers
    return, and also return those gates; otherwise the list is empty.
    """
    repeats: dict[str, list[dict[str, float]]] = {key: [] for key in WORKLOADS}
    kept: dict[str, list[Output]] = {}
    for repetition in range(1, REPETITIONS + 1):
        for mode in MODES:
            started = time.monotonic()
            for kind, (row, outputs) in run_service(work, config, mode, sampler).items():
                key = f'{mode}/{kind}'
                repeats[key].append(row)
                kept[key] = [old if old.finish == 'stop' else new
                             for old, new in zip(kept.get(key, outputs), outputs, strict=True)]
                emit({'status': 'repeat_complete', 'workload': key, 'repetition': repetition, 'metrics': row})
            emit({'status': 'server_complete', 'mode': mode, 'repetition': repetition,
                  'seconds': round(time.monotonic() - started, 1), 'contention': sampler.summary()})
            sampler.check()
            if b0 is not None and (hopeless := hopeless_quality(repeats, b0)):
                return repeats, kept, hopeless
    return repeats, kept, []


def check_cuda() -> None:
    import torch
    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise EvaluationFailure('infrastructure', 'cuda', 'Check the CUDA runtime and single-GPU visibility.')
    if not torch.cuda.is_bf16_supported():
        raise EvaluationFailure('infrastructure', 'cuda', 'The GPU must support bfloat16.')


def judge() -> int:
    if REWARD.exists():
        raise EvaluationFailure('infrastructure', 'stale_reward', 'Start with an empty /logs/verifier.')
    hardware = bind_hardware()
    config, changed = check()
    b0, work = load_baseline(), load_workload()
    check_cuda()
    sampler = ContentionSampler(hardware['cpu_affinity'])
    repeats, _, hopeless = run_all(work, config, sampler, b0)
    if hopeless:
        partial = {key: {name: statistics.mean(row[name] for row in rows) for name in rows[0]}
                   for key, rows in repeats.items() if rows}
        emit({'status': 'result', 'hardware': hardware, 'contention': sampler.summary(),
              'changed_paths': changed[:200], 'early_stop': True,
              'repetitions_done': {key: len(rows) for key, rows in repeats.items()}, 'partial_means': partial,
              'failed': hopeless, 'accepted': False, 'reward': None})
        return 1
    means, ranges = aggregate(repeats)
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
    config, changed = check()
    if changed:
        raise EvaluationFailure('infrastructure', 'calibration_dirty_workspace', 'Calibrate the unchanged image.')
    make_references = os.environ.get('RSI_OCR_WRITE_REFERENCES', '').strip()
    work = load_workload(with_references=not make_references)
    check_cuda()
    sampler = ContentionSampler(hardware['cpu_affinity'])
    repeats, kept, _ = run_all(work, config, sampler)
    means, ranges = aggregate(repeats)
    if make_references:
        rows = {kind: [{'prompt_tokens': o.prompt_tokens, 'text': o.text} for o in kept[f'nonstream/{kind}']]
                for kind in KINDS}
        Path(make_references).write_bytes(gzip.compress(json.dumps(rows).encode(), mtime=0))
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
        REWARD.unlink(missing_ok=True)
    return 1


if __name__ == '__main__':
    sys.exit(run_cli())
