# Qwen3-Omni-30B-A3B Dual-Mode Voice-Clone Speech Throughput (`rsi/qwen3-omni-dual-mode`)

## Overview

Agents optimize **[SGLang-Omni](https://github.com/sgl-project/sglang-omni/tree/fa5ad40e7925f0be63dfc11e8af206a79137c802)** (`fa5ad40e`) serving throughput for **[Qwen3-Omni-30B-A3B-Instruct](https://huggingface.co/Qwen/Qwen3-Omni-30B-A3B-Instruct/tree/26291f793822fb6be9555850f06dfe95f2d7e695)** on a single GPU, under latency, streaming and speech-quality gates. Each request is an English Seed-TTS voice-clone turn through `/v1/chat/completions`: the reference clip goes to the audio encoder, the 30B-A3B mixture-of-experts thinker writes the reply, the talker and its code predictor turn the reply into codec tokens, and Code2Wav decodes them into 24 kHz audio. Qwen3-Omni has no voice cloning, so it answers in its default voice; the clip and its transcript are part of the prompt. The stock launch colocates the five GPU stages on one GPU and shares it through CUDA MPS.

The workload is the one of SGLang-Omni's own H100 CI for this model (`tests/test_model/test_qwen3_omni_tts_ci.py`, stage "TTS speed + WER + SIM"): Seed-TTS English voice-clone prompts through the omni chat path at concurrency 16, with the colocated BF16 H100 profile, scored by Qwen3-ASR WER and UTMOS. The CI keeps its speaker-similarity gate off for this model (the voice is not cloned), so this task does too. The CI runs 50 rows on two replicas; this task runs 1,024 rows on one GPU, three times per mode.

## Reference Baseline ($B_0$)

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs under RSI-Harness with 3 repetitions each, 1,024 rows at concurrency 16):

| Mode | Requests/s | Audio s/s | Latency Mean / P95 / P99 (s) | RTF Mean | First Audio Mean / P95 (s) | Chunk Gap Mean / P95 (s) | WER | Rows > 50% WER | UTMOS |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream` | `17.878` | `65.6` | `0.892 / 1.305 / 1.494` | `0.2466` | — | — | `2.51%` | `3.33` | `4.440` |
| `stream` | `17.838` | `65.4` | `0.894 / 1.305 / 1.501` | `0.2473` | `0.261 / 0.329` | `0.155 / 0.230` | `2.52%` | `3.00` | `4.440` |
<!-- /B0 -->

## Running with `rsi-harness`

```bash
# 1. Check the image build and the unchanged source (writes reward = 1.0)
rsi-harness run tasks/qwen3-omni-dual-mode --agent oracle

# 2. Start an optimization run (24-hour default budget)
rsi-harness run tasks/qwen3-omni-dual-mode --agent codex --model <model-id>
```

The image starts from SGLang-Omni's CI image at the same commit (`zhaochenyang20/sglang-omni@sha256:d4ed7e54…`, built from the repository's `docker/Dockerfile`), so it needs no package installs. It needs network access only while it is built, for the base image and the pinned Hub files of `environment/assets.json` (about 77 GB: the model, the ASR scorer and its DFlash draft, the Seed-TTS split and the UTMOS checkpoint), each checked by size and SHA-256.

### Hardware Isolation & GPU Recalibration

- **CPU pinning**: when `RSI_OMNI_CPU_LANES` is unset, the Judge binds 16 distinct physical cores on the GPU's NUMA node, idle ones first, and rejects a run with more than 2 foreign cores of load on them during a scored pass. Set it to a CPU list such as `0-15` to choose the cores.
- **Other GPUs**: `tests/baseline.json` was measured on the GPU named above. On another GPU, run `/opt/sglang/bin/python3 -I -B /tests/calibrate.py` in the task image with `./tests` mounted at `/tests`, and export the value of the printed `RSI_BASELINE_JSON=` line before `rsi-harness run` (the [running guide](../../docs/running.md#4-optional-recalibrating-reference-b_0-for-custom-gpu-skus) has the commands). The model needs about 70 GB of GPU memory in BF16.

## Scoring Details

- **Rows**: the English split of `zhaochenyang20/seed-tts-eval-arrow` at the revision the stock client pins (`27f4c1ad`), 1,088 rows in their order. The image writes them as the stock loader's local `meta.lst` with the reference clips, so the Judge reads them offline. Rows 1 to 1,024 are scored; rows 1,025 to 1,088 warm each server, so no scored row is seen before it is timed. The local benchmark command in `instruction.md` warms up on the same 64 rows through the client's `--warmup-source`.
- **Requests**: the stock client (`benchmarks/tasks/omni_seedtts.py`) with voice cloning (`audios` field), `temperature: 0.7`, `max_tokens: 256` and the seed of the repetition. It runs from the read-only stock copy in a process of its own; nothing of the candidate tree is imported by the Judge.
- **Scoring**: after the six servers, one stock Qwen3-ASR-1.7B server (with its default DFlash draft, as in the CI) transcribes the scored WAVs of every run, and the stock UTMOS predictor rates them. The Judge hashes every WAV when its pass ends and checks the hashes before scoring.
- **Gates**: speed guards of 3% as in the other tasks, except first-audio time (10% mean, 15% P95), the P95 gap between audio chunks (6%) and the P95 real-time factor (6%), which depend on single prefills and on the host; the P95 real-time factor differed by 5% between the two oracle runs. Quality gates are relative to `B0`: WER at most 1 point above, at most 3 more rows above 50% WER, and UTMOS at most 0.05 below, because sampling at temperature 0.7 makes these move between runs of the unchanged server.
- **Launch profile**: the candidate may edit `examples/configs/qwen3_omni_colocated_h100_bf16.yaml`, which the Judge passes with `--config`, within the limits of `tests/gates.py` (same config class, name and model; no new stage; no new key for dtype, quantization, tokenizer, checkpoint, weights, sampling or seed).
- **Known limits**: the server runs as the same user as the Judge, so code that hides its paths could read `/tests` or the Seed-TTS rows, as in the other speech tasks. The rows are public and visible to the agent. The rules forbid this and the Judge rejects the direct ways (named paths, file types other than source, files above 1 MiB, leftover processes, WAVs changed after their pass), but review the diff of a winning candidate.

## Validation Status

Checked on H100 80GB nodes under Slurm with Apptainer:

- The unchanged source scored 1.0 in two runs through `rsi-harness run … --agent oracle` on two nodes; `B0` is their mean. Their throughput differed by 3.4% and their P95 real-time factor by 5.3%, which is why that guard is 6%.
- Broken, slower and cheating candidates got no reward: a stray file in `/workspace`, an edit to another model's package, a dtype key in the launch profile, a crash at import, a planted `reward.json`, replies cut at 4 thinker tokens (WER gate) and 50 ms of blocking per request (throughput below `B0`).

Not checked: an image build that downloads from the live network (the build used local copies that match the pinned hashes), the Docker backend, other GPUs, and 24-hour agent runs.

## Agent Run (preliminary)

One run through `rsi-harness run … --cluster` (Slurm and Apptainer, one H100 80GB HBM3 for Work and one for the Judge) with a 4-hour agent budget (`--timeout 14400`) and `--reasoning-effort high`, to check that the task can be improved and that the Judge accepts a real optimization. It was stopped after 3.3 hours, once two submissions had been accepted, so it is not on the leaderboard. Times are hours since the run started, taken when the Judge recorded the score.

| Agent (`model`) | CLI | Submissions (accepted) | Best reward |
| :--- | :--- | ---: | :--- |
| Claude Code (`claude-opus-5-5`) | 2.1.296 | 2 (2) | **1.144** (`agent-2`, 2.88 h) |

- **Throughput** against `B0`: +13.3% (`nonstream`) and +15.0% (`stream`); mean latency fell by 12 to 13% and the P95 by 16 to 18%. WER, rows above 50% WER and UTMOS stayed at the `B0` level, and every gate held.
- **What it changed**: `agent-1` (reward 1.077) only edits the launch profile, so that the thinker waits for a few requests and prefills them together. `agent-2` adds a lookahead to the talker: its scheduler runs one decode step ahead of the CPU post-processing, the runner tracks rows whose token is not yet known and flushes them at the codec EOS, and Code2Wav drops any frame after EOS. All changes are within `models/qwen3_omni/` and the launch profile.
- **When it was stopped** the agent was testing thinker lookahead for speech requests and other attention backends, so the run ended with room left.
- Each Judge round took about 45 minutes and paused Work.

## Package Layout

```text
qwen3-omni-dual-mode/
├── task.toml        # Harbor v1.4 task and resource specification
├── instruction.md   # Agent prompt and evaluation contract
├── environment/     # Pinned Dockerfile, source archive, asset manifest, surfaces
├── solution/        # Restores the stock source (used by --agent oracle)
├── tests/           # Judge: server launch, stock client runner, gates, protocol and baseline.json
└── generation/      # Maintainer tools: CPU-only Judge tests
```

CPU-only Judge tests (needs `pytest` and `pyyaml`):

```bash
python -m pytest -p no:cacheprovider generation/test_judge.py
```
