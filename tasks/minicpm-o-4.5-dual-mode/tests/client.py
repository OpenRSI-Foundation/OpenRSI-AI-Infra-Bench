"""Runs one step of the stock Seed-TTS omni benchmark from the original source: a pass, ASR, UTMOS or similarity.

Started by the Judge as `python3 -I -B /tests/client.py <job.json>`. The job names the original
source tree; only that tree is put on sys.path, so no candidate module is imported here.
"""
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

# The English split of zhaochenyang20/seed-tts-eval-arrow at the revision the stock client pins, in its
# row order, written by the image build as the stock loader's local format.
META = '/opt/omni-assets/seedtts-en/meta.lst'


def generate(job: dict[str, Any]) -> None:
    from benchmarks.dataset.seedtts import load_seedtts_samples
    from benchmarks.tasks import omni_seedtts

    rows, warmup = job['rows'], job['warmup']
    pool = load_seedtts_samples(META, rows + warmup, split='en')
    if len(pool) != rows + warmup:
        raise RuntimeError(f'expected {rows + warmup} Seed-TTS rows, found {len(pool)}')
    held_out = pool[rows:]

    def warmup_samples(config: Any, count: int) -> list[Any]:
        # Rows after the scored ones warm the server, so no scored input is seen before it is timed.
        if count != len(held_out):
            raise RuntimeError(f'warmup asks for {count} rows, {len(held_out)} reserved')
        return held_out

    omni_seedtts.load_warmup_samples = warmup_samples
    config = omni_seedtts.OmniSeedttsBenchmarkConfig(
        model=job['model_name'], port=job['port'], host='127.0.0.1', meta=META,
        output_dir=job['output_dir'], max_samples=rows, max_concurrency=job['concurrency'],
        voice_clone=True, reference_audio_field=job['reference_audio_field'], stream=job['stream'],
        seed=job['seed'], warmup=warmup, warmup_meta='held-out-rows', disable_tqdm=True)
    asyncio.run(omni_seedtts.run_omni_seedtts_benchmark(config))


def transcribe(job: dict[str, Any]) -> None:
    from benchmarks.tasks import omni_seedtts

    config = omni_seedtts.OmniSeedttsBenchmarkConfig(
        model=job['model_name'], port=job['port'], host='127.0.0.1', meta=META,
        output_dir=job['output_dir'], max_samples=job['rows'], lang='en',
        asr_model_path=job['asr_model'], asr_concurrency=job['asr_concurrency'], voice_clone=True)
    omni_seedtts.evaluate_generated_audio(config)


def similarity(job: dict[str, Any]) -> None:
    from benchmarks.tasks import omni_seedtts
    from benchmarks.tasks.tts import run_seedtts_similarity

    config = omni_seedtts.OmniSeedttsBenchmarkConfig(
        model=job['model_name'], meta=META, output_dir=job['output_dir'], max_samples=job['rows'],
        lang='en', device='cuda:0', voice_clone=True)
    run_seedtts_similarity(config)


def utmos(job: dict[str, Any]) -> None:
    from benchmarks.tasks import omni_seedtts
    from benchmarks.tasks.tts import run_seedtts_utmos

    config = omni_seedtts.OmniSeedttsBenchmarkConfig(
        model=job['model_name'], meta=META, output_dir=job['output_dir'], max_samples=job['rows'], device='cuda:0')
    run_seedtts_utmos(config)


def main() -> None:
    job = json.loads(Path(sys.argv[1]).read_text())
    sys.path.insert(0, job['original'])
    {'generate': generate, 'transcribe': transcribe, 'similarity': similarity, 'utmos': utmos}[job['action']](job)


if __name__ == '__main__':
    main()
