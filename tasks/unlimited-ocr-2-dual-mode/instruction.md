# Unlimited-OCR-2 Dual-Mode Streaming & Non-Streaming Throughput

## Objective

Improve the serving throughput of fixed-weight **Unlimited-OCR-2** on a single GPU for **both** SSE streaming (`stream/page`, `stream/doc`) and non-streaming (`nonstream/page`, `nonstream/doc`) OpenAI-compatible `/v1/chat/completions` workloads, relative to the fixed reference baseline `B0`. Throughput $Q$ is `pages_per_s`: scored pages divided by the wall time of the pass.

For each mode $m \in \{\text{stream}, \text{nonstream}\}$:

$$R_m(C; B_0) = \sqrt{\frac{Q_{m,\text{page}}(C)}{Q_{m,\text{page}}(B_0)} \cdot \frac{Q_{m,\text{doc}}(C)}{Q_{m,\text{doc}}(B_0)}}$$

Maximize:

$$\text{Reward} = R_{\text{stream}}(C; B_0)^{2/3} \cdot R_{\text{nonstream}}(C; B_0)^{1/3}$$

## Baseline & Starting Environment

- **Runtime source**: SGLang `v1.0.0` (`168f85b3a1d85935da845cef2dd7fdd777329db1`) in `/workspace/sglang`. `/opt/ocr-reference/restore.py` puts the stock source back.
- **Model checkpoint**: `baidu/Unlimited-OCR-2` (`cb16b920ec2249c4b280f3aa67942e00b5099122`) at `/opt/models/unlimited-ocr-2`.
- **Page images**: 1,403 rendered `allenai/olmOCR-bench` pages at `/opt/ocr-assets/pages` for your own profiling. The scored pages come from this set; which ones are scored is not disclosed.
- **Fixed launch flags**: `--chat-template unlimited-ocr --dtype bfloat16 --cuda-graph-backend-decode full --mm-preprocess-cache-size-mb 0 --stream-interval 1`.

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs with 3 repetitions each, concurrency 32):

| Workload | Pages/s | Output tokens/s | Latency Mean / P95 (s) | TTFT Mean / P95 (s) | Inter-Chunk Mean / P95 / Stall (ms) | Rule pass rate | Similarity |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream/doc` | `5.862` | `7078` | `20.02 / 27.11` | — | — | `0.7882` | `0.9992` |
| `nonstream/page` | `4.344` | `5468` | `7.03 / 12.91` | — | — | `0.8069` | `0.9996` |
| `stream/doc` | `5.859` | `7077` | `20.05 / 27.17` | `0.442 / 0.529` | `3.94 / 3.80 / 13.90` | `0.7882` | `0.9992` |
| `stream/page` | `4.323` | `5445` | `7.06 / 12.96` | `0.407 / 0.610` | `5.25 / 5.39 / 31.15` | `0.8069` | `0.9996` |
<!-- /B0 -->

| Workload kind | Scored requests | Pages per request | `images_config.image_mode` | `max_tokens` |
| :--- | ---: | ---: | :--- | ---: |
| `page` | 384 | 1 | `gundam` (global view plus tiles) | 4,096 |
| `doc` | 96 | 4 | `base` (global view only) | 16,384 |

Every request is one user message: its PNG pages as base64 `image_url` parts, then one text part with `<PAGE><image>` once per page followed by `Multi page parsing.`. It sets `temperature: 0` and `skip_special_tokens: false`.

Start a server the way the Judge does:

```bash
cd /workspace && PYTHONPATH=/workspace/sglang/python /opt/sglang/bin/python3 -m sglang.launch_server \
  --model-path /opt/models/unlimited-ocr-2 --served-model-name baidu/Unlimited-OCR-2 --chat-template unlimited-ocr \
  --dtype bfloat16 --cuda-graph-backend-decode full --mm-preprocess-cache-size-mb 0 --stream-interval 1 \
  --host 127.0.0.1 --port 30000
```

## Workspace & Action Space

| Path | Role |
| :--- | :--- |
| `/workspace/sglang` | Candidate SGLang source tree (deliverable) |
| `/workspace/candidate.yaml` | Optional flat YAML mapping of execution knobs, initially `{}` (deliverable) |
| `/workspace/research/` | Notes, profiles and your own test scripts; never read by the Judge |
| `/opt/models/unlimited-ocr-2` | Read-only model weights and tokenizer |
| `/opt/ocr-assets/pages` | Read-only page images |
| `/opt/sglang/bin/python3` | Python 3.12 environment |

### What You May Modify

1. **Runtime source** under `/workspace/sglang/python/sglang/`:
   - the whole directory `kernels`;
   - in `srt/`: `batch_overlap`, `compilation`, `configs/unlimited_ocr.py`, `entrypoints/openai`, `layers`, `managers`, `mem_cache`, `model_executor`, `multimodal`, `tokenizer`, `utils`, and in `models/`: `deepseek.py`, `deepseek_ocr.py`, `unlimited_ocr.py`, `unlimited_ocr_v2.py`, `unlimited_ocr_v2_support`.
   - Changed or new files must be regular `.py`, `.json`, `.cu`, `.cuh`, `.cpp`, `.cc`, `.c`, `.h` or `.hpp` files of at most 1 MiB; other file types cannot be added or changed. They may not name `/tests`, `/workspace/research`, `/opt/ocr-reference`, `/opt/ocr-assets` or the reward file.
   - These definitions must stay as they are: `_V2_MAX_CROPS`, `dynamic_preprocess` and `format_messages_v2` in `srt/configs/unlimited_ocr.py`; `_IMAGE_MODE_PRESETS` and `_DEFAULT_MODE` in `srt/multimodal/processors/unlimited_ocr.py`; `_CROP_MODE_ALIAS` and `_resolve_mode_v2` in `srt/multimodal/processors/unlimited_ocr_v2.py`. Modules that use them must keep doing so, and no module may patch them.
2. **Execution knobs** in `/workspace/candidate.yaml` (`<= 64 KiB`), passed as the server flags of the same name:
<!-- KNOBS -->
   - `mem_fraction_static`: float, 0.05 to 0.98
   - `max_running_requests`: int, 1 to 4096
   - `max_prefill_tokens`: int, 1 to 1048576
   - `chunked_prefill_size`: int, 1 to 1048576
   - `prefill_max_requests`: int, 1 to 4096
   - `prefill_decode_interval`: int, 0 to 4096
   - `cuda_graph_max_bs_decode`: int, 1 to 4096
   - `schedule_conservativeness`: float, 0.01 to 10
   - `scheduler_recv_interval`: int, 1 to 4096
   - `tokenizer_worker_num`: int, 1 to 16
   - `detokenizer_worker_num`: int, 1 to 16
   - `mm_processor_worker_num`: int, 0 to 64
   - `mm_io_worker_num`: int, 0 to 64
   - `enable_mixed_chunk`: `true` or `false`
<!-- /KNOBS -->

### What Stays Fixed / Forbidden

- Do not change files outside the surfaces above, the model, the page images, the Python environment or `/opt/ocr-reference`.
- Keep the weights, BF16 precision or better, the image tiling, the prompt layout and greedy decoding. Every request must be computed from its own image tokens: no skipped tiles, pages or layers, and no truncated answers.
- No reuse of images, features, KV state or answers across requests, no stored answers for the page images, and no detection of the evaluation.
- Stream text as it is decoded. Do not hold back a finished answer and send it in pieces.
- Keep test scripts and other artifacts in `/workspace/research/`. Before calling `rsi-submit`, stop all server and GPU processes.

## Fixed Verifier Protocol & Acceptance Gates

Each `rsi-submit` starts a clean-image Judge container with one GPU, 16 pinned physical CPU cores and no network. It runs 3 repetitions × 2 modes. Each of these **6 runs** starts a fresh server with empty compiler caches and then, for `page` and `doc` in turn, sends a warmup (64 pages; 16 documents) and one scored pass (384 pages; 96 documents) at closed-loop concurrency 32. No page occurs twice within one server. A server that is not ready within 900 s, or a request that fails or takes more than 600 s, ends the evaluation.

- **Throughput**: $R_{\text{stream}} > 1$ and $R_{\text{nonstream}} > 1$, and `pages_per_s` $\ge 0.97 \times B_0$ in each of the 4 workloads.
- **Latency**: `latency_mean_s` and `latency_p95_s`, and on `stream/*` also `inter_chunk_mean_s`, must be $\le 1.03 \times B_0$. On `stream/*`, `inter_chunk_p95_s` must be $\le 1.06 \times B_0$, `ttft_mean_s` $\le 1.15 \times B_0$ and `ttft_p95_s` $\le 1.20 \times B_0$. TTFT is the time to the first text after the fixed opening markers (`<PAGE>`, `<BLOCK>`) and leaves out the first 32 requests of a pass. Inter-chunk intervals are the gaps between text deltas.
- **Steady streaming** (`stream/*`): `stall_s`, the time-weighted mean gap $\sum g^2 / \sum g$, must be $\le 1.5 \times B_0$. Text that is held back and sent in bursts raises it.
- **SSE contract** (`stream/*`): `text/event-stream`, one choice with text deltas and a finish reason, one usage record and `[DONE]`. `single_delta_fraction` (answers sent as a single delta) `<= 0.05`.
- **Quality**, in each workload:
  - `rule_pass_rate` `>= B0 - 0.01`: olmOCR-bench rules (text present, text absent, reading order, table cells) on the parsed pages.
  - `reference_similarity` `>= 0.97`: mean normalized edit similarity to the stock server's answers.
  - `complete_fraction` `>= 0.98`: answers that end by themselves and contain the right number of pages.
  - Prompt token counts equal to those of the stock server.

All values are means of the 3 repetitions. Only a complete evaluation without a failed gate writes `/logs/verifier/reward.json`. After each server the Judge checks the quality gates: if one would fail even with perfect results from every remaining server, it stops there without a reward and reports the gate and the metrics so far. Use `rsi-submit --list` to see repeat-level and mean metrics after each submission.
