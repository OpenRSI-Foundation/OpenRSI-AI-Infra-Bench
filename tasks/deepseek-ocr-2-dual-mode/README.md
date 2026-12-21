# DeepSeek-OCR-2 Dual-Mode Streaming & Non-Streaming Throughput (`rsi/deepseek-ocr-2-dual-mode`)

## Overview

Agents optimize **[SGLang v1.0.0](https://github.com/sgl-project/sglang/tree/168f85b3a1d85935da845cef2dd7fdd777329db1)** (`168f85b3a1d8`) serving throughput for **[DeepSeek-OCR-2](https://huggingface.co/deepseek-ai/DeepSeek-OCR-2/tree/aaa02f3811945a91062062994c5c4a3f4c0af2b0)** on a single GPU, under tail-latency, streaming-cadence and parsing-quality gates. The model turns one document page into markdown with layout tags and boxes. Its vision side has two stages: a SAM encoder, then a Qwen2-0.5B decoder used as an encoder. The language model is a 3B mixture-of-experts. It runs on mainline SGLang, like [Unlimited-OCR-2](../unlimited-ocr-2-dual-mode/README.md); the other tasks of this suite run on SGLang-Omni.

The model and the prompt follow SGLang's own olmOCR-bench check for DeepSeek-OCR-2 (`test/registered/xpu/test_deepseek_ocr_2_olmbench.py` with `benchmark/ocr/bench_sglang.py`). The pages come from **[olmOCR-bench](https://huggingface.co/datasets/allenai/olmOCR-bench/tree/54a96a6fb6a2bd3b297e59869491db4d3625b711)**. The model takes one image per request, so a single request shape (`page`) is scored in both modes.

## Reference Baseline ($B_0$)

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs with 3 repetitions each, concurrency 32):

| Workload | Pages/s | Output tokens/s | Latency Mean / P95 (s) | TTFT Mean / P95 (s) | Inter-Chunk Mean / P95 / Stall (ms) | Rule pass rate | Similarity |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream/page` | `3.924` | `4867` | `7.98 / 13.97` | — | — | `0.8111` | `0.9987` |
| `stream/page` | `3.897` | `4833` | `8.03 / 14.05` | `0.427 / 0.658` | `6.01 / 5.28 / 78.83` | `0.8116` | `0.9984` |
<!-- /B0 -->

## Running with `rsi-harness`

```bash
# 1. Check the image build and the unchanged source (writes reward = 1.0)
rsi-harness run tasks/deepseek-ocr-2-dual-mode --agent oracle

# 2. Start an optimization run (24-hour default budget)
rsi-harness run tasks/deepseek-ocr-2-dual-mode --agent codex --model <model-id>
```

The image needs network access only while it is built: for the base image, seven hash-locked wheels, the model (Apache-2.0) and the benchmark PDFs (ODC-BY-1.0). The build renders the first page of each PDF at 2,048 px on its longest side and checks every pixel digest. The page images and wheels are the same as in the Unlimited-OCR-2 task.

### Hardware Isolation & GPU Recalibration

- **CPU pinning**: when `RSI_OCR_CPU_LANES` is unset, the Judge binds 16 distinct physical cores on the GPU's NUMA node, idle ones first, and rejects a run with more than 2 foreign cores of load on them. Set it to a CPU list such as `0-15` to choose the cores.
- **Other GPUs**: `tests/baseline.json` was measured on the GPU named above. On another GPU, run `/opt/sglang/bin/python3 -I -B /tests/calibrate.py` in the task image with `./tests` mounted at `/tests`, and export the value of the printed `RSI_BASELINE_JSON=` line before `rsi-harness run` (the [running guide](../../docs/running.md#4-optional-recalibrating-reference-b_0-for-custom-gpu-skus) has the commands). The GPU needs bfloat16 support.

## Scoring Details

- **Prompt**: `<|grounding|>Convert the document to markdown.` after the page image, as in SGLang's olmOCR-bench script, with `temperature: 0` and up to 4,096 new tokens.
- **Quality rules**: `tests/rules.jsonl` holds the olmOCR-bench rules of the scored pages, evaluated by the code in `tests/olmocr_bench/` (Apache-2.0, from [allenai/olmocr](https://github.com/allenai/olmocr/tree/f7cfe4c22098b154c76b6ec950d1c0a464eecf8d)). Math rules are left out because they need a browser to render the formulas, so the pass rate is not comparable with published olmOCR-bench scores. The rules run on the answer with its `<|ref|>`/`<|det|>` tags and boxes removed. The stock server labelled no block as a header, footer or page number on the 1,403 pages, so header and footer text it writes stays in and counts against the "absent" rules, for `B0` as for every candidate.
- **Rule coverage**: 291 of the 512 scored pages (56.8%) have rules, 1,190 rules in total: 379 reading order, 335 table cell, 306 text absent, 167 text present and 3 that the output is not blank or looping. The other 221 pages come from the two math categories of olmOCR-bench (`arxiv_math`, `old_scans_math`), whose rules are left out; every scored page of the other five categories has at least one rule. Both modes score the same pages.
- **Rule pass rate**: rules that hold divided by all rules of the workload, computed for each mode on its own in every repetition and then averaged over the 3 repetitions. Every rule counts once, so a page with many rules weighs more than a page with one, and pages without rules are not in the denominator. A page that the answer does not reach fails all its rules. The gate allows a drop of 0.01 (about 12 rules) below `B0`. Pages without rules are still checked: `reference_similarity` and `complete_fraction` cover every scored request, and a change in prompt token counts rejects the candidate.
- **Reference answers**: `tests/reference-outputs.json.gz` holds the stock server's answers, tags and boxes included. Greedy answers of the stock server are not byte-identical between runs, because batch composition changes the floating-point results; the similarity gate leaves room for that. They come from a run of their own, so the `B0` similarity shows how much two stock runs differ.
  Maintainers write that file with `RSI_OCR_WRITE_REFERENCES=<path>` set for `tests/calibrate.py`.
- **Reference runs**: `B0` averages two complete runs of the unchanged source under RSI-Harness (Slurm and Apptainer) on two H100 nodes.
- **Speed gates**: most are 3%, as in the other tasks. P95 inter-chunk gap (6%), mean TTFT (15%), P95 TTFT (20%) and `stall_s` (50%) are wider because they also depend on the host and on single prefills, as `tests/contract.py` explains.
- **Early stop**: after each server the Judge stops without a reward once a quality gate cannot pass any more, even if every remaining server returned perfect quality (`hopeless_quality` in `tests/contract.py`). The unchanged source and any candidate that can still pass always run all six servers; a candidate with clearly broken output costs one server instead of six. Speed gates are only judged on the full run.
- **Workload selection**: `generation/select_workload.py` keeps pages that the stock server ends by itself with stable text in two full runs over the 1,403 pages (1,290 qualified), then draws 64 warmup and 512 scored pages with a fixed seed. Most pages left out ran into the 4,096-token limit in a repetition loop (53 and 55 in the two runs).
- **Known limits**: the server runs as the same user as the Judge, so code that hides its file paths could read `/tests` or keep answers on disk between servers, as in the ASR tasks. The page images are public and visible to the agent. The rules forbid all of this, and the Judge rejects the direct ways to do it (named paths, file types other than source, files above 1 MiB, leftover processes), but review the diff of a winning candidate.

## Validation Status

Checked on H100 80GB nodes under Slurm with Apptainer:

- The unchanged source scored 1.0 in two runs through `rsi-harness run … --agent oracle` on two nodes; `B0` is their mean. Their throughput differed by 0.4% (`nonstream`) and 0.8% (`stream`).
- A small real change (`_REL_POS_BIAS_MAX_BYTES` in the SAM encoder raised to 1 GiB, so its attention runs in fewer chunks) was accepted with reward 1.030, scored against a provisional `B0` from earlier stock runs.
- Broken, slower and cheating candidates got no reward: edits outside the allowed surfaces, a changed or patched tile cap, a crash at import, a planted `reward.json`, answers cut at 900 tokens and `max_running_requests: 8`. The cut answers stopped after the first server (early stop, about 4 minutes instead of about 30).

Not checked: an image build that downloads from the live network (the build used local copies that match the pinned hashes), the Docker backend, other GPUs, and 24-hour agent runs.

## Agent Run (4 h)

One preliminary run through `rsi-harness run … --cluster` (Slurm and Apptainer, one H100 80GB HBM3 for Work and one for the Judge), with a 4-hour agent budget (`--timeout 14400`) and `--reasoning-effort high`, to check that the task can be improved and that the Judge accepts a real optimization. It is shorter than the 24-hour leaderboard runs, so it is not on the leaderboard. Times are hours since the run started, taken when the Judge recorded the score.

| Agent (`model`) | CLI | Submissions (accepted) | Best reward |
| :--- | :--- | ---: | :--- |
| Claude Code (`claude-opus-5-5`) | 2.1.296 | 1 (1) | **1.303** (`agent-1`, 2.87 h) |

- **Throughput** against `B0`: +29.9% (`nonstream`) and +30.5% (`stream`). Mean and P95 latency fell by about 24% and mean TTFT by half. Quality stayed at the stock level: similarity to the stock output 0.998, olmOCR-bench rule pass rate 0.001 above `B0`, every answer complete.
- **What it changed**: the vision encoder (SAM and the Qwen2 encoder) runs as captured CUDA graphs, checked bit-identical to the eager path; the processor sends `uint8` pixels and the model normalizes them on the GPU, checked bitwise equal to the CPU path; the local crops go through shared memory instead of being pickled with the request; and `candidate.yaml` sets 8 tokenizer workers. Code for encoding images ahead of the prefill is in the diff but off by default, so the Judge ran without it. The changes stay within the allowed surfaces.
- **After the submission** the agent tuned the MoE Triton configs (exact output, faster prefill kernels) but ran out of time before submitting them, so the run ends with room left.
- The Judge round took 29 minutes and paused Work.

## Package Layout

```text
deepseek-ocr-2-dual-mode/
├── task.toml        # Harbor v1.4 task and resource specification
├── instruction.md   # Agent prompt and evaluation contract
├── environment/     # Pinned Dockerfile, hash-locked wheels, model and page manifests
├── solution/        # Restores the stock source (used by --agent oracle)
├── tests/           # Judge: server launch, client, gates, rules, references and baseline.json
└── generation/      # Maintainer tools: workload selection and CPU-only Judge tests
```

CPU-only Judge tests (needs `pytest`, `aiohttp`, `numpy`, `psutil`, `pyyaml` and the wheels of `environment/requirements.lock`):

```bash
python -m pytest -p no:cacheprovider generation/test_judge.py
```
