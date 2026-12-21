# MiniCPM-o 4.5 Dual-Mode Voice-Clone Speech Throughput (`rsi/minicpm-o-4.5-dual-mode`)

## Overview

Agents optimize **[SGLang-Omni](https://github.com/sgl-project/sglang-omni/tree/fa5ad40e7925f0be63dfc11e8af206a79137c802)** (`fa5ad40e`) serving throughput for **[MiniCPM-o 4.5](https://huggingface.co/openbmb/MiniCPM-o-4_5/tree/fb09628e98b1f55d8d5b863e0eccfcdd11bff499)** on a single GPU, under latency, streaming and speech-quality gates. Each request is an English Seed-TTS voice-clone turn through `/v1/chat/completions`: the thinker LLM writes the reply, the talker turns it into speech tokens, and Code2Wav (a flow-matching decoder and a HiFT vocoder) renders them in the voice of the reference clip, which the client sends as `audio.ref_audio`. The thinker uses its default DSpark speculative draft (`Qun1023/MiniCPM-o-4_5-thinker-DSpark-mm`), as the stock launch does. All stages share one GPU through CUDA MPS.

The workload is the one of SGLang-Omni's own H100 CI for this model (`tests/test_model/test_qwen3_omni_tts_ci.py` with the `minicpmo` preset): Seed-TTS English voice-clone prompts at concurrency 16 with the CI's launch arguments, scored by Qwen3-ASR WER, WavLM speaker similarity and UTMOS. The CI runs non-streaming requests on two replicas; this task runs 1,024 rows on one GPU, three times per mode, in both modes.

## Reference Baseline ($B_0$)

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (one run under RSI-Harness with 3 repetitions, 1,024 rows at concurrency 16):

| Mode | Requests/s | Audio s/s | Latency Mean / P95 / P99 (s) | RTF Mean | First Audio Mean / P95 (s) | WER (rows ≤ 50%) | Rows > 50% WER | UTMOS | Speaker Sim. |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream` | `24.338` | `104.3` | `0.655 / 0.877 / 0.994` | `0.1583` | — | `1.37%` | `5.67` | `4.301` | `49.42` |
| `stream` | `24.113` | `103.4` | `0.662 / 0.912 / 1.030` | `0.1599` | `0.661 / 0.911` | `1.37%` | `7.00` | `4.305` | `49.49` |
<!-- /B0 -->

## Running with `rsi-harness`

```bash
# 1. Check the image build and the unchanged source (writes reward = 1.0)
rsi-harness run tasks/minicpm-o-4.5-dual-mode --agent oracle

# 2. Start an optimization run (24-hour default budget)
rsi-harness run tasks/minicpm-o-4.5-dual-mode --agent codex --model <model-id>
```

The image starts from SGLang-Omni's CI image at the same commit (`zhaochenyang20/sglang-omni@sha256:d4ed7e54…`, built from the repository's `docker/Dockerfile`), so it needs no package installs. It needs network access only while it is built, for the base image and the pinned Hub files of `environment/assets.json` (about 31 GB: the model and its thinker draft, the ASR scorer and its DFlash draft, the Seed-TTS split, and the UTMOS and WavLM checkpoints), each checked by size and SHA-256.

### Hardware Isolation & GPU Recalibration

- **CPU pinning**: when `RSI_OMNI_CPU_LANES` is unset, the Judge binds 16 distinct physical cores on the GPU's NUMA node, idle ones first, and rejects a run with more than 2 foreign cores of load on them during a scored pass. Set it to a CPU list such as `0-15` to choose the cores.
- **Other GPUs**: `tests/baseline.json` was measured on the GPU named above. On another GPU, run `/opt/sglang/bin/python3 -I -B /tests/calibrate.py` in the task image with `./tests` mounted at `/tests`, and export the value of the printed `RSI_BASELINE_JSON=` line before `rsi-harness run` (the [running guide](../../docs/running.md#4-optional-recalibrating-reference-b_0-for-custom-gpu-skus) has the commands). The launch reserves about 70% of the GPU for the thinker and talker caches; an 80 GB GPU is assumed.

## Scoring Details

- **Rows**: the English split of `zhaochenyang20/seed-tts-eval-arrow` at the revision the stock client pins (`27f4c1ad`), 1,088 rows in their order. The image writes them as the stock loader's local `meta.lst` with the reference clips, so the Judge reads them offline. Rows 1 to 1,024 are scored; rows 1,025 to 1,088 warm each server, so no scored row is seen before it is timed. The local benchmark command in `instruction.md` warms up on the same 64 rows through the client's `--warmup-source`.
- **Requests**: the stock client (`benchmarks/tasks/omni_seedtts.py`) with voice cloning (`audio.ref_audio` field), `temperature: 0.7`, `max_tokens: 256` and the seed of the repetition. It runs from the read-only stock copy in a process of its own; nothing of the candidate tree is imported by the Judge.
- **Scoring**: after the six servers, one stock Qwen3-ASR-1.7B server (with its default DFlash draft, as in the CI) transcribes the scored WAVs of every run, then the stock UTMOS predictor and the stock WavLM speaker-similarity scorer rate them. The Judge hashes every WAV when its pass ends and checks the hashes before scoring.
- **Streaming**: the stock server sends each streamed clip as one chunk once Code2Wav has decoded the whole reply, so first-audio time is about the request latency and there are no chunk gaps to gate. The streaming gates are first-audio time (10% mean, 15% P95); a candidate may stream in more chunks.
- **Gates**: speed guards of 3% as in the other tasks, except first-audio time (10% mean, 15% P95) and the P95 real-time factor (8%), which depend on the host: the P95 real-time factor of the unchanged source differed by 6% between two H100 nodes. Quality gates are relative to `B0`: corpus WER of the rows at or below 50% WER (the WER the CI gates, because one runaway row can move the full corpus WER by a point) at most 1 point above, at most 5 more rows above 50% WER, UTMOS at most 0.05 below, and speaker similarity at most 1 point below, because sampling at temperature 0.7 makes these move between runs of the unchanged server.
- **Action space**: only `sglang_omni/models/minicpm_o/` within the model packages, and none of `sglang_omni/sampling/`. The launch arguments are fixed; stage settings they leave unset come from the source tree and may be changed there.
- **Known limits**: the server runs as the same user as the Judge, so code that hides its paths could read `/tests` or the Seed-TTS rows, as in the other speech tasks. The rows are public and visible to the agent. The rules forbid this and the Judge rejects the direct ways (named paths, file types other than source, files above 1 MiB, leftover processes, WAVs changed after their pass), but review the diff of a winning candidate.

## Validation Status

Checked on H100 80GB nodes under Slurm with Apptainer:

- The unchanged source scored 1.0 in a run through `rsi-harness run … --agent oracle`; `B0` is that run. A direct run of the Judge in the image on another node measured 1.5% (`nonstream`) and 2.7% (`stream`) more throughput and a 6% lower P95 real-time factor in `stream`, which is why that guard is 8%. Its quality means were within 0.05 WER points, 0.01 UTMOS and 0.1 similarity points of `B0`.
- Broken, cheating and degraded candidates got no reward: a stray file in `/workspace`, an edit to another model's package, a new file in `sglang_omni/sampling/`, a crash at import, a planted `reward.json`, and replies cut at 4 thinker tokens (WER, rows above 50% WER, UTMOS and similarity gates). A slowed-down server was not run for this task; the same speed gates rejected one in `qwen3-omni-dual-mode`.

Not checked: an image build that downloads from the live network (the build used local copies that match the pinned hashes), the Docker backend, other GPUs, a second oracle run, and a slowed-down candidate.

**No agent change has been scored by the Judge yet.** One Claude Code run (`claude-opus-5-5`, `--reasoning-effort high`, `--timeout 14400`) used its whole 4-hour budget without calling `rsi-submit`, so it ended as `no_valid_submission` with no reward. In the agent's own single-pass benchmarks its fourth version was 3.1% (`nonstream`) and 6.3% (`stream`) faster than the unchanged source measured alongside it. These are not Judge results, and the quality gates were not applied to that version.

## Package Layout

```text
minicpm-o-4.5-dual-mode/
├── task.toml        # Harbor v1.4 task and resource specification
├── instruction.md   # Agent prompt and evaluation contract
├── environment/     # Pinned Dockerfile, source archive, asset manifest, surfaces
├── solution/        # Restores the stock source (used by --agent oracle)
├── tests/           # Judge: server launch, stock client runner, gates, protocol and baseline.json
└── generation/      # Maintainer tools: CPU-only Judge tests
```

CPU-only Judge tests (needs `pytest`):

```bash
python -m pytest -p no:cacheprovider generation/test_judge.py
```
