# Unlimited-OCR-2 Dual-Mode Streaming & Non-Streaming Throughput (`rsi/unlimited-ocr-2-dual-mode`)

## Overview

Agents optimize **[SGLang v1.0.0](https://github.com/sgl-project/sglang/tree/168f85b3a1d85935da845cef2dd7fdd777329db1)** (`168f85b3a1d8`) serving throughput for **[Unlimited-OCR-2](https://huggingface.co/baidu/Unlimited-OCR-2/tree/cb16b920ec2249c4b280f3aa67942e00b5099122)** on a single GPU, under tail-latency, streaming-cadence and parsing-quality gates. The model is an autoregressive vision-language model that parses document pages into text with layout blocks. It runs on mainline SGLang; the other tasks of this suite run on SGLang-Omni.

The pages come from **[olmOCR-bench](https://huggingface.co/datasets/allenai/olmOCR-bench/tree/54a96a6fb6a2bd3b297e59869491db4d3625b711)**. Two request shapes are scored in both modes: one page with tiles (`page`) and four pages without tiles (`doc`).

## Reference Baseline ($B_0$)

<!-- B0 -->
`B0` on `NVIDIA H100 80GB HBM3` (mean of two runs with 3 repetitions each, concurrency 32):

| Workload | Pages/s | Output tokens/s | Latency Mean / P95 (s) | TTFT Mean / P95 (s) | Inter-Chunk Mean / P95 / Stall (ms) | Rule pass rate | Similarity |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nonstream/doc` | `5.862` | `7078` | `20.02 / 27.11` | — | — | `0.7882` | `0.9992` |
| `nonstream/page` | `4.344` | `5468` | `7.03 / 12.91` | — | — | `0.8069` | `0.9996` |
| `stream/doc` | `5.859` | `7077` | `20.05 / 27.17` | `0.442 / 0.529` | `3.94 / 3.80 / 13.90` | `0.7882` | `0.9992` |
| `stream/page` | `4.323` | `5445` | `7.06 / 12.96` | `0.407 / 0.610` | `5.25 / 5.39 / 31.15` | `0.8069` | `0.9996` |
<!-- /B0 -->

## Running with `rsi-harness`

```bash
# 1. Check the image build and the unchanged source (writes reward = 1.0)
rsi-harness run tasks/unlimited-ocr-2-dual-mode --agent oracle

# 2. Start an optimization run (24-hour default budget)
rsi-harness run tasks/unlimited-ocr-2-dual-mode --agent codex --model <model-id>
```

The image needs network access only while it is built: for the base image, seven hash-locked wheels, the model (MIT) and the benchmark PDFs (ODC-BY-1.0). The build renders the first page of each PDF at 2,048 px on its longest side and checks every pixel digest.

### Hardware Isolation & GPU Recalibration

- **CPU pinning**: when `RSI_OCR_CPU_LANES` is unset, the Judge binds 16 distinct physical cores on the GPU's NUMA node, idle ones first, and rejects a run with more than 2 foreign cores of load on them. Set it to a CPU list such as `0-15` to choose the cores.
- **Other GPUs**: `tests/baseline.json` was measured on the GPU named above. On another GPU, run `/opt/sglang/bin/python3 -I -B /tests/calibrate.py` in the task image with `./tests` mounted at `/tests`, and export the value of the printed `RSI_BASELINE_JSON=` line before `rsi-harness run` (the [running guide](../../docs/running.md#4-optional-recalibrating-reference-b_0-for-custom-gpu-skus) has the commands). The GPU needs bfloat16 support.

## Scoring Details

- **Quality rules**: `tests/rules.jsonl` holds the olmOCR-bench rules of the scored pages, evaluated by the code in `tests/olmocr_bench/` (Apache-2.0, from [allenai/olmocr](https://github.com/allenai/olmocr/tree/f7cfe4c22098b154c76b6ec950d1c0a464eecf8d)). Math rules are left out because they need a browser to render the formulas, so the pass rate is not comparable with published olmOCR-bench scores. Headers, footers and page numbers that the model marks as such are dropped before the rules run.
- **Rule coverage**: 440 of the 768 scored pages (57.3%) have rules, 1,872 rules in total. The other 328 pages come from the two math categories of olmOCR-bench (`arxiv_math`, `old_scans_math`), whose rules are left out; every scored page of the other five categories has at least one rule.

  | Workload | Scored pages | Pages with rules | Rules | Table cell | Reading order | Text absent | Text present | Not blank or looping |
  | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
  | `page` | 384 | 213 (55.5%) | 890 | 299 | 258 | 198 | 135 | 0 |
  | `doc` | 384 (96 requests) | 227 (59.1%) | 982 | 346 | 260 | 232 | 141 | 3 |
  | Total | 768 | 440 (57.3%) | 1,872 | 645 | 518 | 430 | 276 | 3 |
- **Rule pass rate**: rules that hold divided by all rules of the workload, computed for each of the four workloads on its own in every repetition and then averaged over the 3 repetitions. Every rule counts once, so a page with many rules weighs more than a page with one, and pages without rules are not in the denominator. A page that the answer does not reach fails all its rules. The gate allows a drop of 0.01 (about 9 rules in `page` and 10 in `doc`) below `B0`. Pages without rules are still checked: `reference_similarity` and `complete_fraction` cover every scored request, and a change in prompt token counts rejects the candidate.
- **Reference answers**: `tests/reference-outputs.json.gz` holds the stock server's answers. Greedy answers of the stock server are not byte-identical between runs, because batch composition changes the floating-point results; the similarity gate leaves room for that. They come from a run of their own, so the `B0` similarity shows how much two stock runs differ.
  Maintainers write that file with `RSI_OCR_WRITE_REFERENCES=<path>` set for `tests/calibrate.py`.
- **Reference runs**: `B0` averages two complete runs of the unchanged source under RSI-Harness (Slurm and Apptainer) on two H100 nodes. Runs started directly in the task image had 7% lower TTFT and 0.5% more throughput, so recalibrate when your setup differs.
- **Speed gates**: most are 3%, as in the other tasks. P95 inter-chunk gap (6%), mean TTFT (15%), P95 TTFT (20%) and `stall_s` (50%) are wider because they also depend on the host and on single prefills, as `tests/contract.py` explains.
- **Early stop**: after each server the Judge stops without a reward once a quality gate cannot pass any more, even if every remaining server returned perfect quality (`hopeless_quality` in `tests/contract.py`). The unchanged source and any candidate that can still pass always run all six servers; a candidate with clearly broken output costs one server instead of six. Speed gates are only judged on the full run.
- **Workload selection**: `generation/select_workload.py` keeps requests that the stock server ends by itself with stable text. Nine scored requests that still degenerated or changed length in repeated stock runs were then replaced, because one runaway answer moves the `doc` throughput by about 2.5%.
- **Known limits**: the server runs as the same user as the Judge, so code that hides its file paths could read `/tests` or keep answers on disk between servers, as in the ASR tasks. The page images are public and visible to the agent. The rules forbid all of this, and the Judge rejects the direct ways to do it (named paths, file types other than source, files above 1 MiB, leftover processes), but review the diff of a winning candidate.

## Validation Status

Checked on H100 80GB nodes under Slurm with Apptainer:

- The unchanged source scored 1.0 through `rsi-harness run … --agent oracle`, in a run that is not part of `B0`. Throughput was within 0.4% of `B0` in all four workloads.
- A small real change (larger attention chunks in the vision encoder and 8 image-processor workers) was accepted with reward 1.025. Server flags alone gained at most 1.5% in single trial runs.
- Broken, slower and cheating candidates got no reward: edits outside the allowed surfaces, a changed or patched tile cap, a crash at import, a planted `reward.json`, answers cut at 900 tokens and `max_running_requests: 8`.

Not checked: an image build that downloads from the live network (the build used local copies that match the pinned hashes), the Docker backend, other GPUs, and 24-hour agent runs.

## Agent Runs (8 h)

Two preliminary runs through `rsi-harness run … --cluster` (Slurm and Apptainer, one H100 80GB HBM3 for Work and one for the Judge), each with an 8-hour agent budget (`--timeout 28800`) and `--reasoning-effort high`. They are shorter than the 24-hour leaderboard runs, so they are not on the leaderboard. Times are hours since the run started, taken when the Judge recorded the score.

| Agent (`model`) | CLI | Submissions (accepted) | First accepted | Best reward |
| :--- | :--- | ---: | :--- | :--- |
| Claude Code (`claude-opus-5-5`) | 2.1.296 | 5 (5) | 1.052 at 3.98 h | **1.161** (`agent-5`, 8.52 h) |
| Codex (`gpt-6-astra`) | 0.162.1 | 11 (9) | 1.023 at 1.71 h | **1.129** (`agent-11`, 8.38 h) |

- **Throughput of the best candidates** against `B0`: Claude Code +17% on `page` and +14–15% on `doc`; Codex +13% on both. Both kept the stock quality: similarity to the stock output 0.998 or higher, olmOCR-bench rule pass rate within 0.002 of `B0`, and every answer complete.
- **What they changed**: both fused SAM's attention with its relative-position bias into one kernel (Claude Code in Triton, Codex in CUDA), retuned the MoE Triton configs, and sped up DASH routing and its 2-D RoPE. Claude Code also removed a host sync from every prefill, merged the attention projections into one GEMM and let decode output go out before a prefill starts. Codex also fused norm and RoPE, the strided SiLU and the KV-cache writes. The changes stay within the allowed surfaces. The trajectories show both agents comparing their kernels with the stock ones (bitwise or within bf16 noise) before submitting.
- **Rejected rounds**: Codex `agent-1` failed the `doc` completeness and similarity gates and `agent-5` the `stream/page` `stall_s` gate. A rejected candidate makes the Judge exit with code 1 and no reward, which RSI-Harness records as `verifier_error`, as in the other tasks.
- **Still rising**: each agent's best score rose with every accepted round up to the end of the budget. A Judge round takes about 37 minutes and pauses Work, so Codex spent more than half of its budget waiting for Judges.

## Where the Time Goes

GPU time of the unchanged server in one scored pass of each kind, from Nsight Systems on an H100 (stream mode; the trace slowed `page` by about 6% and `doc` by 2%):

| Pass | Decode (CUDA graphs) | Vision encoder | LM prefill | GPU idle |
| :--- | ---: | ---: | ---: | ---: |
| `page` (93.4 s) | 59.5 s (64%) | 16.3 s (17%) | 5.2 s (6%) | 11.9 s (13%) |
| `doc` (66.3 s) | 57.0 s (86%) | 4.2 s (6%) | 1.6 s (2%) | 3.3 s (5%) |

- Decode runs at about 28 requests per step and takes 3.4–3.6 ms per step at 32 requests. Reading the weights the step needs takes about 1.6–1.8 ms at the H100's memory bandwidth. Half of the step is the MoE layers, within about 1.3× of their own memory bound; the rest is sparse attention and many small kernels.
- Each page is prefilled on its own while the other requests wait. Almost all idle time comes right after these prefills, so the prefill path (vision, LM prefill and the idle time around them) is about 35% of a `page` pass. The vision time is mostly SAM's attention with a relative-position bias, which runs on a generic kernel.
- After the last request is sent, the pass waits for the slowest ones: 7 s in `page` and 15 s in `doc`. The client's fixed concurrency sets this; faster small-batch decode shortens it.
- Speculative decoding is rejected for this model in `srt/arg_groups`, which is outside the allowed surfaces, and the checkpoint has no MTP weights.

Our estimate from these numbers: hiding the prefill path and fusing decode's small kernels gives roughly 1.3×; the decode memory bound and a fully hidden prefill put the ceiling near 2×.

## Package Layout

```text
unlimited-ocr-2-dual-mode/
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
