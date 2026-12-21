"""Fixed workload shape, aggregation over repetitions and comparison with B0."""
import json
import math
import statistics
from pathlib import Path
from typing import Any

PROTOCOL = json.loads((Path(__file__).parent / 'protocol.json').read_text())
REPETITIONS = 3
MODES = ('nonstream', 'stream')
SEEDS = (42, 43, 44)
ROWS = PROTOCOL['rows']
WARMUP = PROTOCOL['warmup']
CONCURRENCY = PROTOCOL['concurrency']
STREAM_WEIGHT = 2 / 3

# Relative margin of every speed guard without an entry in MARGINS.
MARGIN = 0.03
MARGINS: dict[str, float] = PROTOCOL.get('margins', {})
# The corpus WER the gate reads: 'wer_corpus', or 'wer_below_50_corpus' (rows at or below 50% WER, as the
# stock CI gates MiniCPM-o) when a single runaway row would swing the corpus WER. Rows above 50% have their own gate.
WER = PROTOCOL.get('wer_metric', 'wer_corpus')
MAX_WER_RISE = PROTOCOL['max_wer_rise']
# Audio scorers besides ASR, in the order they run: 'utmos' (stock UTMOS MOS) and, for models that
# clone the reference voice, 'similarity' (stock WavLM speaker similarity, 0 to 100).
SCORERS: tuple[str, ...] = tuple(PROTOCOL['scorers'])
MAX_UTMOS_DROP = PROTOCOL.get('max_utmos_drop', 0.0)
MAX_SIMILARITY_DROP = PROTOCOL.get('max_similarity_drop', 0.0)
MAX_ABOVE_50_RISE = PROTOCOL['max_above_50_rise']
MIN_MULTI_CHUNK = 0.95

THROUGHPUT = 'throughput_qps'
HIGHER = ('audio_throughput_s_per_s',)
LATENCY = ('latency_mean_s', 'latency_median_s', 'latency_p95_s', 'latency_p99_s', 'rtf_mean', 'rtf_p95')
# Whether the stock server streams a clip in several chunks. When it sends one chunk per clip, B0 has no
# chunk gaps, so only the first-audio times are gated in streaming mode.
CHUNKED_STREAM = PROTOCOL.get('chunked_stream', True)
STREAM_LATENCY = ('audio_ttfp_mean_s', 'audio_ttfp_p95_s',
                  *(('inter_chunk_mean_s', 'inter_chunk_p95_s') if CHUNKED_STREAM else ()))
SCORER_METRICS = {'utmos': 'utmos_mean', 'similarity': 'speaker_similarity'}
QUALITY = (WER, 'n_above_50_pct_wer', *(SCORER_METRICS[s] for s in SCORERS))
BASE_METRICS = (THROUGHPUT, *HIGHER, *LATENCY, 'audio_duration_mean_s', *QUALITY, 'coverage')
STREAM_METRICS = (*STREAM_LATENCY, *(('multi_chunk_fraction',) if CHUNKED_STREAM else ()))

Metrics = dict[str, float]


def finite(x: Any, *, positive: bool = False) -> bool:
    return type(x) in (int, float) and math.isfinite(x) and (x > 0 if positive else x >= 0)


def metric_names(mode: str) -> tuple[str, ...]:
    return BASE_METRICS + (STREAM_METRICS if mode == 'stream' else ())


def check_means(means: Any) -> None:
    """Raise ValueError unless `means` has every metric of every mode."""
    if not isinstance(means, dict) or set(means) != set(MODES):
        raise ValueError('means must cover both modes')
    for mode, row in means.items():
        if not isinstance(row, dict) or set(row) != set(metric_names(mode)):
            raise ValueError(f'{mode}: metric schema mismatch')
        for name, value in row.items():
            if not finite(value, positive=name not in (WER, 'n_above_50_pct_wer')):
                raise ValueError(f'{mode}: invalid {name}')


def aggregate(repeats: dict[str, list[Metrics]]) -> tuple[dict[str, Metrics], dict[str, dict[str, list[float]]]]:
    """Mean and [min, max] of each metric over exactly three complete repetitions."""
    if set(repeats) != set(MODES):
        raise ValueError('incomplete mode coverage')
    for mode, rows in repeats.items():
        if len(rows) != REPETITIONS:
            raise ValueError(f'{mode}: {REPETITIONS} complete repetitions required')
        if any(set(row) != set(metric_names(mode)) for row in rows):
            raise ValueError(f'{mode}: metric schema mismatch')
        if any(row['coverage'] != ROWS for row in rows):
            raise ValueError(f'{mode}: request coverage mismatch')
    means = {mode: {name: statistics.mean(row[name] for row in rows) for name in metric_names(mode)}
             for mode, rows in repeats.items()}
    ranges = {mode: {name: [min(row[name] for row in rows), max(row[name] for row in rows)]
                     for name in metric_names(mode)} for mode, rows in repeats.items()}
    check_means(means)
    return means, ranges


def quality_failures(mode: str, current: Metrics, b0: Metrics) -> list[str]:
    """Gates on the returned audio. They also hold for the unchanged source."""
    failed = []
    if current[WER] > b0[WER] + MAX_WER_RISE:
        failed.append(f'{mode}:{WER}>B0+{MAX_WER_RISE}')
    if current['n_above_50_pct_wer'] > b0['n_above_50_pct_wer'] + MAX_ABOVE_50_RISE:
        failed.append(f'{mode}:n_above_50_pct_wer>B0+{MAX_ABOVE_50_RISE}')
    if 'utmos_mean' in current and current['utmos_mean'] < b0['utmos_mean'] - MAX_UTMOS_DROP:
        failed.append(f'{mode}:utmos_mean<B0-{MAX_UTMOS_DROP}')
    if 'speaker_similarity' in current and current['speaker_similarity'] < b0['speaker_similarity'] - MAX_SIMILARITY_DROP:
        failed.append(f'{mode}:speaker_similarity<B0-{MAX_SIMILARITY_DROP}')
    if current.get('multi_chunk_fraction', 1.0) < MIN_MULTI_CHUNK:
        failed.append(f'{mode}:multi_chunk_fraction<{MIN_MULTI_CHUNK}')
    return failed


def speed_failures(mode: str, current: Metrics, b0: Metrics) -> list[str]:
    failed = []
    for name in HIGHER:
        allowed = 1 - MARGINS.get(name, MARGIN)
        if current[name] < allowed * b0[name]:
            failed.append(f'{mode}:{name}<{allowed:.0%} of B0')
    for name in LATENCY + (STREAM_LATENCY if mode == 'stream' else ()):
        allowed = 1 + MARGINS.get(name, MARGIN)
        if current[name] > allowed * b0[name]:
            failed.append(f'{mode}:{name}>{allowed:.0%} of B0')
    return failed


def compare(current: dict[str, Metrics], b0: dict[str, Metrics]) -> dict[str, Any]:
    quality = [f for mode in MODES for f in quality_failures(mode, current[mode], b0[mode])]
    speed = [f for mode in MODES for f in speed_failures(mode, current[mode], b0[mode])]
    ratios = {mode: {name: current[mode][name] / b0[mode][name] if b0[mode][name] else None
                     for name in metric_names(mode)} for mode in MODES}
    modes = {mode: ratios[mode][THROUGHPUT] for mode in MODES}
    speed += [f'{mode}:throughput ratio must exceed 1 against B0' for mode, r in modes.items() if r <= 1]
    reward = modes['stream'] ** STREAM_WEIGHT * modes['nonstream'] ** (1 - STREAM_WEIGHT)
    return {'quality_failures': quality, 'speed_failures': speed, 'ratios_b0': ratios,
            'mode_ratios_b0': modes, 'reward': reward}


def verdict(comparison: dict[str, Any], *, pristine: bool) -> dict[str, Any]:
    """Unchanged source scores exactly 1.0 when the quality gates hold; speed gates need a change."""
    failed = comparison['quality_failures'] + ([] if pristine else comparison['speed_failures'])
    accepted = not failed
    reward = (1.0 if pristine else comparison['reward']) if accepted else None
    return {**comparison, 'pristine': pristine, 'failed': failed, 'accepted': accepted, 'reward': reward}
