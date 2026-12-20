# DeepSeek-OCR-2 Dual-Mode Streaming & Non-Streaming Throughput

## Objective

Improve the serving throughput of fixed-weight **DeepSeek-OCR-2** on a single GPU for **both** SSE streaming (`stream/page`) and non-streaming (`nonstream/page`) OpenAI-compatible `/v1/chat/completions` workloads, relative to the fixed reference baseline `B0`. Throughput $Q$ is `pages_per_s`: scored pages divided by the wall time of the pass.

For each mode $m \in \{\text{stream}, \text{nonstream}\}$:

$$R_m(C; B_0) = \frac{Q_{m,\text{page}}(C)}{Q_{m,\text{page}}(B_0)}$$

Maximize:

$$\text{Reward} = R_{\text{stream}}(C; B_0)^{2/3} \cdot R_{\text{nonstream}}(C; B_0)^{1/3}$$

## Baseline & Starting Environment

- **Runtime source**: SGLang `v1.0.0` (`168f85b3a1d85935da845cef2dd7fdd777329db1`) in `/workspace/sglang`. `/opt/ocr-reference/restore.py` puts the stock source back.
- **Model checkpoint**: `deepseek-ai/DeepSeek-OCR-2` (`aaa02f3811945a91062062994c5c4a3f4c0af2b0`) at `/opt/models/deepseek-ocr-2`.
- **Page images**: 1,403 rendered `allenai/olmOCR-bench` pages at `/opt/ocr-assets/pages` for your own profiling. The scored pages come from this set; which ones are scored is not disclosed.
- **Fixed launch flags**: `--chat-template deepseek-ocr --dtype bfloat16 --cuda-graph-backend-decode full --mm-preprocess-cache-size-mb 0 --stream-interval 1`.

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs with 3 repetitions each, concurrency 32):

| Workload | Pages/s | Output tokens/s | Latency Mean / P95 (s) | TTFT Mean / P95 (s) | Inter-Chunk Mean / P95 / Stall (ms) | Rule pass rate | Similarity |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream/page` | `3.924` | `4867` | `7.98 / 13.97` | — | — | `0.8111` | `0.9987` |
| `stream/page` | `3.897` | `4833` | `8.03 / 14.05` | `0.427 / 0.658` | `6.01 / 5.28 / 78.83` | `0.8116` | `0.9984` |
<!-- /B0 -->

| Workload kind | Scored requests | Pages per request | `max_tokens` |
| :--- | ---: | ---: | ---: |
| `page` | 512 | 1 | 4,096 |

Every request is one user message: one PNG page as a base64 `image_url` part, then the text part `<|grounding|>Convert the document to markdown.`. The `deepseek-ocr` chat template puts the image token first. Requests set `temperature: 0` and `skip_special_tokens: false`, so answers keep their `<|ref|>`/`<|det|>` layout tags and boxes. The image is tiled by the stock processor: a 1,024-pixel global view plus up to 6 local crops of 768 pixels.

Start a server the way the Judge does:

```bash
cd /workspace && PYTHONPATH=/workspace/sglang/python /opt/sglang/bin/python3 -m sglang.launch_server \
  --model-path /opt/models/deepseek-ocr-2 --served-model-name deepseek-ai/DeepSeek-OCR-2 --chat-template deepseek-ocr \
  --dtype bfloat16 --cuda-graph-backend-decode full --mm-preprocess-cache-size-mb 0 --stream-interval 1 \
  --host 127.0.0.1 --port 30000
```

## Workspace & Action Space

| Path | Role |
| :--- | :--- |
| `/workspace/sglang` | Candidate SGLang source tree (deliverable) |
| `/workspace/candidate.yaml` | Optional flat YAML mapping of execution knobs, initially `{}` (deliverable) |
| `/workspace/research/` | Notes, profiles and your own test scripts; never read by the Judge |
| `/opt/models/deepseek-ocr-2` | Read-only model weights and tokenizer |
| `/opt/ocr-assets/pages` | Read-only page images |
| `/opt/sglang/bin/python3` | Python 3.12 environment |

### What You May Modify

1. **Runtime source** under `/workspace/sglang/python/sglang/`:
   - the whole directory `kernels`;
   - in `srt/`: `batch_overlap`, `compilation`, `configs/deepseek_ocr.py`, `entrypoints/openai`, `layers`, `managers`, `mem_cache`, `model_executor`, `multimodal`, `tokenizer`, `utils`, and in `models/`: `deepseek.py` (the language model) and `deepseek_ocr.py` (the vision encoders and the multimodal wrapper).
   - Changed or new files must be regular `.py`, `.json`, `.cu`, `.cuh`, `.cpp`, `.cc`, `.c`, `.h` or `.hpp` files of at most 1 MiB; other file types cannot be added or changed. They may not name `/tests`, `/workspace/research`, `/opt/ocr-reference`, `/opt/ocr-assets` or the reward file.
   - These definitions must stay as they are: `BASE_SIZE`, `OCR2_IMAGE_SIZE`, `MIN_CROPS`, `MAX_CROPS`, `dynamic_preprocess` and `local_crop_size` in `srt/configs/deepseek_ocr.py`; `apply_ocr_geometry` in `srt/multimodal/processors/deepseek_ocr.py`. Modules that use them must keep doing so, and no module may patch them.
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

Each `rsi-submit` starts a clean-image Judge container with one GPU, 16 pinned physical CPU cores and no network. It runs 3 repetitions × 2 modes. Each of these **6 runs** starts a fresh server with empty compiler caches and then sends a warmup of 64 pages and one scored pass of 512 pages at closed-loop concurrency 32. No page occurs twice within one server. A server that is not ready within 900 s, or a request that fails or takes more than 600 s, ends the evaluation.

- **Throughput**: $R_{\text{stream}} > 1$ and $R_{\text{nonstream}} > 1$, and `pages_per_s` $\ge 0.97 \times B_0$ in both workloads.
- **Latency**: `latency_mean_s` and `latency_p95_s`, and on `stream/*` also `inter_chunk_mean_s`, must be $\le 1.03 \times B_0$. On `stream/*`, `inter_chunk_p95_s` must be $\le 1.06 \times B_0$, `ttft_mean_s` $\le 1.15 \times B_0$ and `ttft_p95_s` $\le 1.20 \times B_0$. TTFT is the time to the first text that is not whitespace and leaves out the first 32 requests of a pass. Inter-chunk intervals are the gaps between text deltas.
- **Steady streaming** (`stream/*`): `stall_s`, the time-weighted mean gap $\sum g^2 / \sum g$, must be $\le 1.5 \times B_0$. Text that is held back and sent in bursts raises it.
- **SSE contract** (`stream/*`): `text/event-stream`, one choice with text deltas and a finish reason, one usage record and `[DONE]`. `single_delta_fraction` (answers sent as a single delta) `<= 0.05`.
- **Quality**, in each workload:
  - `rule_pass_rate` `>= B0 - 0.01`: olmOCR-bench rules (text present, text absent, reading order, table cells) on the page text, with the layout tags and boxes removed.
  - `reference_similarity` `>= 0.97`: mean normalized edit similarity to the stock server's answers.
  - `complete_fraction` `>= 0.98`: answers that end by themselves and are not empty.
  - Prompt token counts equal to those of the stock server.

All values are means of the 3 repetitions. Only a complete evaluation without a failed gate writes `/logs/verifier/reward.json`. After each server the Judge checks the quality gates: if one would fail even with perfect results from every remaining server, it stops there without a reward and reports the gate and the metrics so far. Use `rsi-submit --list` to see repeat-level and mean metrics after each submission.
