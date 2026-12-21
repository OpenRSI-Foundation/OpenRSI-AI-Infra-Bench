# MiniCPM-o 4.5 Dual-Mode Voice-Clone Speech Throughput

## Objective

Improve the serving throughput of fixed-weight **MiniCPM-o 4.5** on **SGLang-Omni** for English voice-clone speech generation through OpenAI-compatible `/v1/chat/completions`, in **both** streaming (`stream`) and non-streaming (`nonstream`) mode, on a single GPU, relative to the fixed reference baseline `B0`. Throughput $Q$ is `throughput_qps`: scored requests divided by the wall time of the pass.

For each mode $m \in \{\text{stream}, \text{nonstream}\}$:

$$R_m(C; B_0) = \frac{Q_m(C)}{Q_m(B_0)}$$

Maximize:

$$\text{Reward} = R_{\text{stream}}(C; B_0)^{2/3} \cdot R_{\text{nonstream}}(C; B_0)^{1/3}$$

Every request runs the whole speech pipeline on one GPU: the thinker LLM writes the reply text, the talker turns it into speech tokens, and Code2Wav (a flow-matching decoder and a HiFT vocoder) turns them into audio in the voice of the reference clip, which the reference stage encodes. The client sends the clip as `audio.ref_audio`, so MiniCPM-o clones its voice. The stock launch places all stages on one GPU and shares it through CUDA MPS when it is available.

## Baseline & Starting Environment

- **Runtime source**: SGLang-Omni (`fa5ad40e7925f0be63dfc11e8af206a79137c802`) in `/workspace/sglang-omni`. `/opt/omni-reference/restore.py` puts the stock source back; `/opt/omni-reference/source` is a read-only copy.
- **Model checkpoint**: `openbmb/MiniCPM-o-4_5` (`fb09628e98b1f55d8d5b863e0eccfcdd11bff499`), BF16, native `24000 Hz` 16-bit mono WAV output. The thinker serves with its default DSpark speculative draft, `Qun1023/MiniCPM-o-4_5-thinker-DSpark-mm` (`88fb37bbc8f1e8e150119e87b7d4e1016a03d03a`), as the stock launch does.
- **Scorers** (stock source, never your tree): `Qwen/Qwen3-ASR-1.7B` (`7278e1e70fe206f11671096ffdd38061171dd6e5`, with its default DFlash draft) for WER, the UTMOS predictor of `benchmarks/metrics/utmos.py` (`balacoon/utmos`) for naturalness, and the WavLM speaker-similarity scorer of `benchmarks/metrics/speaker_similarity.py` for the cloned voice.
- **Data**: the 1,088 English rows of `zhaochenyang20/seed-tts-eval-arrow` (`27f4c1adee83b5b29b7c4b375f6b976324bda308`, the revision the stock client pins) at `/opt/omni-assets/seedtts-en/meta.lst`, with their reference clips. All files are cached offline under `/opt/omni-assets`; `HF_HUB_OFFLINE=1`.

Start a server the way the Judge does (the Judge uses its own port and a private temporary directory, and passes `--host 127.0.0.1`):

```bash
cd /tmp && PYTHONPATH=/workspace/sglang-omni SGLANG_OMNI_TORCH_COMPILE_DEFAULT=0 /opt/sglang/bin/python3 -m sglang_omni.cli serve \
  --model-path openbmb/MiniCPM-o-4_5 --model-name minicpmo --port 8000 \
  --thinker.factory.max_seq_len 8192 --thinker.engine.mem_fraction_static 0.55 \
  --talker.engine.mem_fraction_static 0.15
```

and measure it with the stock client, which the Judge drives through the same functions (`benchmarks/tasks/omni_seedtts.py`). The first command writes the Judge's 64 warmup rows (1,025 to 1,088) to a file of their own; without `--warmup-source` the client warms up on copies of the first scored row instead. Add `--stream` for streaming, and start a fresh server for each pass, as the Judge does:

```bash
awk -F'|' -v OFS='|' 'NR > 1024 { $3 = "/opt/omni-assets/seedtts-en/" $3; print }' \
  /opt/omni-assets/seedtts-en/meta.lst > /workspace/research/warmup.lst
cd /workspace/sglang-omni && /opt/sglang/bin/python3 -m benchmarks run omni/seedtts-en --model minicpmo \
  --base-url http://127.0.0.1:8000 --dataset-source /opt/omni-assets/seedtts-en/meta.lst \
  --voice-clone --reference-audio-field audio.ref_audio \
  --warmup 64 --warmup-source /workspace/research/warmup.lst \
  --max-samples 1024 --concurrency 16 --seed 42 --output-dir /workspace/research/runs/nonstream-42
```

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (one run under RSI-Harness with 3 repetitions, 1,024 rows at concurrency 16):

| Mode | Requests/s | Audio s/s | Latency Mean / P95 / P99 (s) | RTF Mean | First Audio Mean / P95 (s) | WER (rows ≤ 50%) | Rows > 50% WER | UTMOS | Speaker Sim. |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream` | `24.338` | `104.3` | `0.655 / 0.877 / 0.994` | `0.1583` | — | `1.37%` | `5.67` | `4.301` | `49.42` |
| `stream` | `24.113` | `103.4` | `0.662 / 0.912 / 1.030` | `0.1599` | `0.661 / 0.911` | `1.37%` | `7.00` | `4.305` | `49.49` |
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

- **Runtime source**: files under `/workspace/sglang-omni/sglang_omni/`, except
  - within `sglang_omni/models/`, only `sglang_omni/models/minicpm_o/` may change (no new files or packages next to it), and
  - `sglang_omni/sampling/` stays as it is.

  The stage settings the launch command does not set (memory fractions of other stages, CUDA graphs, Code2Wav chunking and so on) come from this tree, so they are yours to change there. Changed or new files must be regular `.py`, `.json`, `.cu`, `.cuh`, `.cpp`, `.cc`, `.c`, `.h` or `.hpp` files of at most 1 MiB, not dotfiles and not under `__pycache__`. They may not name `/tests`, `/workspace/research`, `/opt/omni-reference`, `/opt/omni-assets`, the Seed-TTS data or the reward file.

### What Stays Fixed / Forbidden

- Do not change files outside these surfaces, the model, the data, the Python environment or `/opt/omni-reference`.
- Keep the weights and BF16 precision or better, the chat template and prompt, the reference clip as the voice of every request, the sampling semantics (the client sends `temperature: 0.7`, `max_tokens: 256` and a per-pass `seed`) and the output format (`24000 Hz`, 16-bit, mono).
- Every request must be computed from its own inputs: no reuse of text, codec tokens, audio, features or KV state across requests, no stored outputs for the Seed-TTS rows, and no detection of the evaluation. Reusing the encoding of a reference clip that several rows share is allowed only as ordinary caching that gives the same result.
- No truncated, resampled, time-stretched or skipped audio. Send streamed audio as soon as it is decoded; do not hold back decoded audio.
- Keep test scripts, results and other artifacts in `/workspace/research/`, and leave no other entries in `/workspace`. Before calling `rsi-submit`, stop all server and GPU processes.

## Fixed Verifier Protocol & Acceptance Gates

Each `rsi-submit` starts a clean-image Judge container with one GPU, 16 pinned physical CPU cores and no network. It runs 3 repetitions (seeds 42, 43, 44) × 2 modes. Each of these **6 runs** starts a fresh server from your tree with empty compiler caches, sends a warmup of the 64 held-out rows 1,025 to 1,088, then one scored pass over rows 1 to 1,024 at closed-loop concurrency 16 with the stock client of `/opt/omni-reference/source`. A server that is not ready within 1,500 s, or any failed request, ends the evaluation. After the six runs, one stock Qwen3-ASR server transcribes every scored WAV (concurrency 32), the stock UTMOS predictor rates every scored WAV, and the stock WavLM scorer compares its voice with the row's reference clip.

- **Throughput**: $R_{\text{stream}} > 1$ and $R_{\text{nonstream}} > 1$.
- **Latency**: `latency_{mean,median,p95,p99}_s` and `rtf_mean` must be $\le 1.03 \times B_0$ and `rtf_p95` $\le 1.08 \times B_0$, and `audio_throughput_s_per_s` (seconds of audio per second) $\ge 0.97 \times B_0$. On `stream`, `audio_ttfp_mean_s` (time to the first audio chunk) must be $\le 1.10 \times B_0$ and `audio_ttfp_p95_s` $\le 1.15 \times B_0$.
- **Streaming**: every streamed request reports a first audio chunk. The stock server sends each clip as one chunk once Code2Wav has decoded it; sending it in more chunks as they are decoded is allowed, and chunk gaps are not gated.
- **Audio**: every response is a `24000 Hz` 16-bit mono WAV whose length matches the reported duration.
- **Quality**, in each mode: `wer_below_50_corpus` (corpus WER of the rows at or below 50% WER, the WER the stock CI gates) $\le B_0 + 0.01$, `n_above_50_pct_wer` (rows with WER above 50%) $\le B_0 + 5$, `utmos_mean` $\ge B_0 - 0.05$, and `speaker_similarity` (0 to 100) $\ge B_0 - 1$.

All values are means of the 3 repetitions. Only a complete evaluation without a failed gate writes `/logs/verifier/reward.json`. Use `rsi-submit --list` to see per-run and mean metrics after each submission.
