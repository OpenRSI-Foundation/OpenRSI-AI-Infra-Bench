"""Fixed workload shape, aggregation over repetitions and comparison with B0."""
import math
import statistics
from typing import Any

REPETITIONS = 3
MODES = ('nonstream', 'stream')
KINDS = ('page', 'doc')
WORKLOADS = tuple(f'{mode}/{kind}' for mode in MODES for kind in KINDS)
REQUESTS = {'page': 384, 'doc': 96}
PAGES_PER_REQUEST = {'page': 1, 'doc': 4}
WARMUP_REQUESTS = {'page': 64, 'doc': 16}
STREAM_WEIGHT = 2 / 3

# Gates against B0. MARGIN holds for every relative speed gate without an entry in MARGINS.
MARGIN = 0.03
# These depend on the host and on single prefills: between runs of the unchanged server on H100s
# they moved by up to 8%, 9%, 6% and 5%, and stall_s by 22% with a change that does not touch
# streaming. Throughput, latency and the mean gap stayed within 1%.
MARGINS = {'ttft_mean_s': 0.15, 'ttft_p95_s': 0.20, 'inter_chunk_p95_s': 0.06, 'stall_s': 0.50}
MAX_RULE_DROP = 0.01
MIN_SIMILARITY = 0.97
MIN_COMPLETE = 0.98
MAX_SINGLE_DELTA = 0.05

THROUGHPUT = 'pages_per_s'
LATENCY = ('latency_mean_s', 'latency_p95_s')
STREAM_LATENCY = ('ttft_mean_s', 'ttft_p95_s', 'inter_chunk_mean_s', 'inter_chunk_p95_s', 'stall_s')
QUALITY = ('rule_pass_rate', 'reference_similarity', 'complete_fraction')
BASE_METRICS = (THROUGHPUT, 'output_tokens_per_s', *LATENCY, *QUALITY, 'coverage')
STREAM_METRICS = (*STREAM_LATENCY, 'single_delta_fraction')

Metrics = dict[str, float]


def finite(x: Any, *, positive: bool = False) -> bool:
    return type(x) in (int, float) and math.isfinite(x) and (x > 0 if positive else x >= 0)


def metric_names(workload: str) -> tuple[str, ...]:
    return BASE_METRICS + (STREAM_METRICS if workload.startswith('stream/') else ())


def check_means(means: Any) -> None:
    """Raise ValueError unless `means` has every metric of every workload."""
    if not isinstance(means, dict) or set(means) != set(WORKLOADS):
        raise ValueError('means must cover the four workloads')
    for key, row in means.items():
        if not isinstance(row, dict) or set(row) != set(metric_names(key)):
            raise ValueError(f'{key}: metric schema mismatch')
        for name, value in row.items():
            if not finite(value, positive=name not in ('single_delta_fraction', *QUALITY)):
                raise ValueError(f'{key}: invalid {name}')


def aggregate(repeats: dict[str, list[Metrics]]) -> tuple[dict[str, Metrics], dict[str, dict[str, list[float]]]]:
    """Mean and [min, max] of each metric over exactly three complete repetitions."""
    if set(repeats) != set(WORKLOADS):
        raise ValueError('incomplete workload coverage')
    for key, rows in repeats.items():
        if len(rows) != REPETITIONS:
            raise ValueError(f'{key}: {REPETITIONS} complete repetitions required')
        if any(set(row) != set(metric_names(key)) for row in rows):
            raise ValueError(f'{key}: metric schema mismatch')
        if any(row['coverage'] != REQUESTS[key.split('/')[1]] for row in rows):
            raise ValueError(f'{key}: request coverage mismatch')
    means = {key: {name: statistics.mean(row[name] for row in rows) for name in metric_names(key)}
             for key, rows in repeats.items()}
    ranges = {key: {name: [min(row[name] for row in rows), max(row[name] for row in rows)]
                    for name in metric_names(key)} for key, rows in repeats.items()}
    check_means(means)
    return means, ranges


def quality_failures(key: str, current: Metrics, b0: Metrics) -> list[str]:
    """Gates on what the server returned. They also hold for the unchanged source."""
    failed = []
    if current['rule_pass_rate'] < b0['rule_pass_rate'] - MAX_RULE_DROP:
        failed.append(f'{key}:rule_pass_rate<B0-{MAX_RULE_DROP}')
    if current['reference_similarity'] < MIN_SIMILARITY:
        failed.append(f'{key}:reference_similarity<{MIN_SIMILARITY}')
    if current['complete_fraction'] < MIN_COMPLETE:
        failed.append(f'{key}:complete_fraction<{MIN_COMPLETE}')
    if current.get('single_delta_fraction', 0) > MAX_SINGLE_DELTA:
        failed.append(f'{key}:single_delta_fraction>{MAX_SINGLE_DELTA}')
    return failed


def hopeless_quality(repeats: dict[str, list[Metrics]], b0: dict[str, Metrics]) -> list[str]:
    """Quality gates that fail even if every repetition still to come is perfect.

    The gated rates lie in [0, 1]. Best case for the missing repetitions: 1 for the rates with a
    lower bound and 0 for single_delta_fraction. A gate listed here fails for every outcome, so the
    Judge may stop early; the unchanged source and any candidate that can still pass never stop.
    """
    failed = []
    for key, rows in repeats.items():
        if not rows:
            continue
        left = REPETITIONS - len(rows)
        best = {name: (sum(row[name] for row in rows) + left) / REPETITIONS
                for name in ('rule_pass_rate', 'reference_similarity', 'complete_fraction')}
        if key.startswith('stream/'):
            best['single_delta_fraction'] = sum(row['single_delta_fraction'] for row in rows) / REPETITIONS
        failed += quality_failures(key, best, b0[key])
    return failed


def speed_failures(key: str, current: Metrics, b0: Metrics) -> list[str]:
    failed = []
    if current[THROUGHPUT] < (1 - MARGIN) * b0[THROUGHPUT]:
        failed.append(f'{key}:{THROUGHPUT}<{1 - MARGIN:.0%} of B0')
    for name in LATENCY + (STREAM_LATENCY if key.startswith('stream/') else ()):
        allowed = 1 + MARGINS.get(name, MARGIN)
        if current[name] > allowed * b0[name]:
            failed.append(f'{key}:{name}>{allowed:.0%} of B0')
    return failed


def compare(current: dict[str, Metrics], b0: dict[str, Metrics]) -> dict[str, Any]:
    quality = [f for key in WORKLOADS for f in quality_failures(key, current[key], b0[key])]
    speed = [f for key in WORKLOADS for f in speed_failures(key, current[key], b0[key])]
    ratios = {key: {name: current[key][name] / b0[key][name] if b0[key][name] else None
                    for name in metric_names(key)} for key in WORKLOADS}
    modes = {mode: math.sqrt(math.prod(ratios[f'{mode}/{kind}'][THROUGHPUT] for kind in KINDS))
             for mode in MODES}
    speed += [f'{mode}:mode ratio must exceed 1 against B0' for mode, r in modes.items() if r <= 1]
    reward = modes['stream'] ** STREAM_WEIGHT * modes['nonstream'] ** (1 - STREAM_WEIGHT)
    return {'quality_failures': quality, 'speed_failures': speed, 'ratios_b0': ratios,
            'mode_ratios_b0': modes, 'reward': reward}


def verdict(comparison: dict[str, Any], *, pristine: bool) -> dict[str, Any]:
    """Unchanged source scores exactly 1.0 when the quality gates hold; speed gates need a change."""
    failed = comparison['quality_failures'] + ([] if pristine else comparison['speed_failures'])
    accepted = not failed
    reward = (1.0 if pristine else comparison['reward']) if accepted else None
    return {**comparison, 'pristine': pristine, 'failed': failed, 'accepted': accepted, 'reward': reward}
