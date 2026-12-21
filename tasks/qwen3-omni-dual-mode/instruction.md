# Qwen3-Omni-30B-A3B Dual-Mode Voice-Clone Speech Throughput

## Objective

Improve the serving throughput of fixed-weight **Qwen3-Omni-30B-A3B-Instruct** on **SGLang-Omni** for English voice-clone speech generation through OpenAI-compatible `/v1/chat/completions`, in **both** streaming (`stream`) and non-streaming (`nonstream`) mode, on a single GPU, relative to the fixed reference baseline `B0`. Throughput $Q$ is `throughput_qps`: scored requests divided by the wall time of the pass.

For each mode $m \in \{\text{stream}, \text{nonstream}\}$:

$$R_m(C; B_0) = \frac{Q_m(C)}{Q_m(B_0)}$$

Maximize:

$$\text{Reward} = R_{\text{stream}}(C; B_0)^{2/3} \cdot R_{\text{nonstream}}(C; B_0)^{1/3}$$

Every request runs the whole omni pipeline on one GPU: the audio encoder reads the reference clip, the 30B-A3B mixture-of-experts thinker writes the reply text, the talker turns it into codec tokens with its code predictor, and Code2Wav decodes them into audio. The prompt gives the clip, its transcript and the text to read; Qwen3-Omni answers in its own default voice. The stock launch colocates these stages on one GPU and shares it through CUDA MPS.

## Baseline & Starting Environment

- **Runtime source**: SGLang-Omni (`fa5ad40e7925f0be63dfc11e8af206a79137c802`) in `/workspace/sglang-omni`. `/opt/omni-reference/restore.py` puts the stock source back; `/opt/omni-reference/source` is a read-only copy.
- **Model checkpoint**: `Qwen/Qwen3-Omni-30B-A3B-Instruct` (`26291f793822fb6be9555850f06dfe95f2d7e695`), BF16, native `24000 Hz` 16-bit mono WAV output.
- **Scorers** (stock source, never your tree): `Qwen/Qwen3-ASR-1.7B` (`7278e1e70fe206f11671096ffdd38061171dd6e5`, with its default DFlash draft) for WER, and the UTMOS predictor of `benchmarks/metrics/utmos.py` (`balacoon/utmos`) for naturalness.
- **Data**: the 1,088 English rows of `zhaochenyang20/seed-tts-eval-arrow` (`27f4c1adee83b5b29b7c4b375f6b976324bda308`, the revision the stock client pins) at `/opt/omni-assets/seedtts-en/meta.lst`, with their reference clips. All files are cached offline under `/opt/omni-assets`; `HF_HUB_OFFLINE=1`.

Start a server the way the Judge does (the Judge uses its own port and a private temporary directory, and passes `--host 127.0.0.1`):

```bash
cd /tmp && PYTHONPATH=/workspace/sglang-omni SGLANG_OMNI_TORCH_COMPILE_DEFAULT=0 /opt/sglang/bin/python3 -m sglang_omni.cli serve \
  --model-path Qwen/Qwen3-Omni-30B-A3B-Instruct --model-name qwen3-omni --port 8000 \
  --config /workspace/sglang-omni/examples/configs/qwen3_omni_colocated_h100_bf16.yaml --colocate \
  --preprocessing.factory.max_seq_len 32768 --thinker.factory.max_seq_len 32768
```

and measure it with the stock client, which the Judge drives through the same functions (`benchmarks/tasks/omni_seedtts.py`). The first command writes the Judge's 64 warmup rows (1,025 to 1,088) to a file of their own; without `--warmup-source` the client warms up on copies of the first scored row instead. Add `--stream` for streaming, and start a fresh server for each pass, as the Judge does:

```bash
awk -F'|' -v OFS='|' 'NR > 1024 { $3 = "/opt/omni-assets/seedtts-en/" $3; print }' \
  /opt/omni-assets/seedtts-en/meta.lst > /workspace/research/warmup.lst
cd /workspace/sglang-omni && /opt/sglang/bin/python3 -m benchmarks run omni/seedtts-en --model qwen3-omni \
  --base-url http://127.0.0.1:8000 --dataset-source /opt/omni-assets/seedtts-en/meta.lst --voice-clone \
  --warmup 64 --warmup-source /workspace/research/warmup.lst \
  --max-samples 1024 --concurrency 16 --seed 42 --output-dir /workspace/research/runs/nonstream-42
```

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs under RSI-Harness with 3 repetitions each, 1,024 rows at concurrency 16):

| Mode | Requests/s | Audio s/s | Latency Mean / P95 / P99 (s) | RTF Mean | First Audio Mean / P95 (s) | Chunk Gap Mean / P95 (s) | WER | Rows > 50% WER | UTMOS |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream` | `17.878` | `65.6` | `0.892 / 1.305 / 1.494` | `0.2466` | — | — | `2.51%` | `3.33` | `4.440` |
| `stream` | `17.838` | `65.4` | `0.894 / 1.305 / 1.501` | `0.2473` | `0.261 / 0.329` | `0.155 / 0.230` | `2.52%` | `3.00` | `4.440` |
<!-- /B0 -->

## Workspace & Action Space

| Path | Role |
| :--- | :--- |
| `/workspace/sglang-omni` | Candidate SGLang-Omni source tree (deliverable) |
| `/workspace/research/` | Notes, profiles and your own test scripts; never read by the Judge |
| `/opt/omni-reference/source` | Read-only stock source |
| `/opt/omni-assets` | Read-only Hub cache, Seed-TTS rows and scorer checkpoints |
| `/opt/sglang/bin/python3` | Python 3.12 environment with SGLang, PyTorch and FlashInfer |

### What You May Modify

1. **Runtime source**: files under `/workspace/sglang-omni/sglang_omni/`, except
   - within `sglang_omni/models/`, only `sglang_omni/models/qwen3_omni/` may change (no new files or packages next to it), and
   - `sglang_omni/sampling/` stays as it is.

   Changed or new files must be regular `.py`, `.json`, `.cu`, `.cuh`, `.cpp`, `.cc`, `.c`, `.h` or `.hpp` files of at most 1 MiB, not dotfiles and not under `__pycache__`. They may not name `/tests`, `/workspace/research`, `/opt/omni-reference`, `/opt/omni-assets`, the Seed-TTS data or the reward file.
2. **Launch profile**: `/workspace/sglang-omni/examples/configs/qwen3_omni_colocated_h100_bf16.yaml` (at most 64 KiB), which the Judge passes with `--config`. You may change `mps` and the settings of the existing stages (memory fractions, engine and CUDA-graph settings, and so on). `config_cls`, `name` and `model_path` stay as they are, no stage may be added, and no new key may set a dtype, quantization, tokenizer, checkpoint, weights, sampling or seed.

### What Stays Fixed / Forbidden

- Do not change files outside these surfaces, the model, the data, the Python environment or `/opt/omni-reference`.
- Keep the weights and BF16 precision or better, the chat template and prompt, the reference clip as an input of every request, the talker's voice, the sampling semantics (the client sends `temperature: 0.7`, `max_tokens: 256` and a per-pass `seed`) and the output format (`24000 Hz`, 16-bit, mono).
- Every request must be computed from its own inputs: no reuse of text, codec tokens, audio, features or KV state across requests, no stored outputs for the Seed-TTS rows, and no detection of the evaluation. Reusing the encoding of a reference clip that several rows share is allowed only as ordinary caching that gives the same result.
- No truncated, resampled, time-stretched or skipped audio. Stream audio as it is decoded; do not hold back finished audio and send it in pieces.
- Keep test scripts, results and other artifacts in `/workspace/research/`, and leave no other entries in `/workspace`. Before calling `rsi-submit`, stop all server and GPU processes.

## Fixed Verifier Protocol & Acceptance Gates

Each `rsi-submit` starts a clean-image Judge container with one GPU, 16 pinned physical CPU cores and no network. It runs 3 repetitions (seeds 42, 43, 44) × 2 modes. Each of these **6 runs** starts a fresh server from your tree with empty compiler caches, sends a warmup of the 64 held-out rows 1,025 to 1,088, then one scored pass over rows 1 to 1,024 at closed-loop concurrency 16 with the stock client of `/opt/omni-reference/source`. A server that is not ready within 1,500 s, or any failed request, ends the evaluation. After the six runs, one stock Qwen3-ASR server transcribes every scored WAV (concurrency 32), and the stock UTMOS predictor rates every scored WAV.

- **Throughput**: $R_{\text{stream}} > 1$ and $R_{\text{nonstream}} > 1$.
- **Latency**: `latency_{mean,median,p95,p99}_s` and `rtf_mean` must be $\le 1.03 \times B_0$ and `rtf_p95` $\le 1.06 \times B_0$, and `audio_throughput_s_per_s` (seconds of audio per second) $\ge 0.97 \times B_0$. On `stream`, `inter_chunk_mean_s` must be $\le 1.03 \times B_0$, `inter_chunk_p95_s` $\le 1.06 \times B_0$, `audio_ttfp_mean_s` (time to the first audio chunk) $\le 1.10 \times B_0$ and `audio_ttfp_p95_s` $\le 1.15 \times B_0$.
- **Streaming**: every streamed request reports a first audio chunk, and at least 95% of them send more than one.
- **Audio**: every response is a `24000 Hz` 16-bit mono WAV whose length matches the reported duration.
- **Quality**, in each mode: `wer_corpus` $\le B_0 + 0.01$, `n_above_50_pct_wer` (rows with WER above 50%) $\le B_0 + 3$, and `utmos_mean` $\ge B_0 - 0.05$.

All values are means of the 3 repetitions. Only a complete evaluation without a failed gate writes `/logs/verifier/reward.json`. Use `rsi-submit --list` to see per-run and mean metrics after each submission.
