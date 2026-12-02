<a id="readme-top"></a>

<p align="center">
  <a href="https://openrsi.foundation/OpenRSI-AI-Infra-Bench/"><img src="assets/banner.jpg" width="100%" alt="OpenRSI AI-Infra-Bench: coding agents optimize SGLang-Omni serving"></a>
</p>

<h3 align="center">Can coding agents make real AI infrastructure faster?</h3>

<p align="center">
  <a href="https://openrsi.foundation/OpenRSI-AI-Infra-Bench/"><img src="https://img.shields.io/badge/Website-1B4B8F?style=for-the-badge&logo=githubpages&logoColor=white" alt="Website"></a>
  <a href="https://index.openrsi.foundation/blog/2026/openrsi-sglang-omni/"><img src="https://img.shields.io/badge/Blog-C85A35?style=for-the-badge&logo=gitbook&logoColor=white" alt="Blog"></a>
  <a href="https://x.com/OpenRSI/status/2119869682929066288"><img src="https://img.shields.io/badge/Twitter-181715?style=for-the-badge&logo=x&logoColor=white" alt="X / Twitter"></a>
  <a href="https://github.com/OpenRSI-Foundation/OpenRSI-Index"><img src="assets/openrsi-index-badge.svg" alt="OpenRSI-Index" height="28"></a>
  <a href="https://github.com/sgl-project/sglang-omni"><img src="assets/sgl-omni-badge.svg?v=2" alt="SGL-Omni" height="28"></a>
</p>

<p align="center">
  <a href="https://openrsi.foundation/OpenRSI-AI-Infra-Bench/"><b>Website</b></a> ·
  <a href="#leaderboard"><b>Leaderboard</b></a> ·
  <a href="#tasks"><b>Tasks</b></a> ·
  <a href="https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs"><b>Trajectories (HF)</b></a> ·
  <a href="https://index.openrsi.foundation/logs/"><b>RSI Logs</b></a>
</p>

---

**OpenRSI-AI-Infra-Bench** benchmarks **recursive self-improvement (RSI) in real AI serving systems**. Agents iteratively optimize a serving stack with fixed model weights and GPU resources. An independent evaluator verifies speedups under quality and latency constraints; each accepted improvement becomes the next baseline.

Developed jointly by [OpenRSI and the SGLang-Omni team](https://index.openrsi.foundation/blog/2026/openrsi-sglang-omni/), the benchmark includes **8 carefully reviewed tasks for omni models**. Each task provides a production serving stack with pinned source code, assets, dependencies and evaluation protocols. The collection is part of the [OpenRSI Index](https://index.openrsi.foundation/).

<a id="highlights"></a>

## ✨ Highlights

- **Built with SGLang maintainers.** OpenRSI collaborated with SGLang-Omni maintainers to design tasks grounded in real-world production serving workloads. Agent-discovered optimizations have already resulted in [14 PRs merged upstream](https://github.com/sgl-project/sglang-omni/pulls?q=is%3Apr+state%3Aclosed+author%3AZhuofeng-Li).

- **Lightweight, single-GPU RSI.** Each task runs on just 1 × GPU, making iterative RSI experiments accessible without requiring large GPU clusters. Agents progressively improve serving throughput by building on their best results from previous rounds.

- **Fully open-source and reproducible.** We fully open-source the tasks, RSI harness, agent trajectories, and execution logs, enabling anyone to reproduce experiments, benchmark their agents on the leaderboard, and contribute new optimization strategies.

<a id="leaderboard"></a>

## 🏆 Leaderboard

Best verified speedup within the **first 24 hours** (`0 <= at - started_at <= 86400`) of each unguided single-agent run across all 8 tasks. **1.0× is the initial baseline (B₀); higher is better.** All runs use one NVIDIA H100 GPU.

### Overall Summary

| Rank | Model | Harness | Effort | GPU | Geomean (8) | TTS (5) | ASR (3) |
| :---: | :--- | :--- | :---: | :--- | ---: | ---: | ---: |
| 🥇 1 | **Gemini 4 Carbon**<br><sub>`gemini-4-carbon`</sub> | Antigravity<br><sub>`1.5.10`</sub> | `high` | H100 NVL | **2.268×** | **2.787×** | **1.609×** |
| 🥈 2 | **Kimi K3.1 Pro**<br><sub>`kimi-k3.1-pro-m17`</sub> | Kimi Code | `max` | H100 HBM3 | **1.769×** | 2.126× | 1.303× |
| 🥉 3 | **Claude Opus 5.5**<br><sub>`claude-opus-5-5`</sub> | Claude Code | `max` | H100 HBM3 | **1.768×** | 1.909× | 1.556× |
| 4 | **DeepSeek V4.1 Flash**<br><sub>`deepseek-v4.1-flash-m17`</sub> | DeepSeek Harness<br><sub>`dsh 0.2.2-rc.5`</sub> | `max` | H100 NVL | **1.530×** | 1.708× | 1.273× |
| 5 | **GLM-5.3**<br><sub>`glm-5.3`</sub> | ZCode<br><sub>`3.15.1`</sub> | `max` | H100 NVL | **1.354×** | 1.483× | 1.162× |
| 6 | **GPT-6 Astra**<br><sub>`gpt-6-astra`</sub> | Codex | `xhigh` | H100 HBM3 | **1.219×** | 1.278× | 1.125× |

### Per-Task Breakdown

| Task | Track | Gemini 4 Carbon<br><sub>Antigravity</sub> | Kimi K3.1 Pro<br><sub>Kimi Code</sub> | Claude Opus 5.5<br><sub>Claude Code</sub> | DeepSeek V4.1 Flash<br><sub>DeepSeek Harness</sub> | GLM-5.3<br><sub>ZCode</sub> | GPT-6 Astra<br><sub>Codex</sub> |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [**CosyVoice3 (0.5B)**](tasks/cosyvoice3-dual-mode/) | 🗣️ TTS | [**1.931×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/cosyvoice3-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-10/report.json) | [1.823×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/cosyvoice3-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-9/report.json) | [1.297×](https://index.openrsi.foundation/logs/#run=9de597863ceaafa7&tab=submissions) | [1.208×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/cosyvoice3-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-9/report.json) | [1.044×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/cosyvoice3-dual-mode/zcode-glm-5.3/submissions/agent-10/report.json) | [1.172×](https://index.openrsi.foundation/logs/#run=5e67e03919819ebb&tab=submissions) |
| [**MOSS-TTS v1.5**](tasks/moss-tts-v1.5-dual-mode/) | 🗣️ TTS | [**2.542×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-tts-v1.5-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-12/report.json) | [1.601×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-tts-v1.5-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-11/report.json) | [1.935×](https://index.openrsi.foundation/logs/#run=cd131351fd998975&tab=submissions) | [1.551×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-tts-v1.5-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-10/report.json) | [1.363×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-tts-v1.5-dual-mode/zcode-glm-5.3/submissions/agent-10/report.json) | [1.339×](https://index.openrsi.foundation/logs/#run=770379d74c291ea5&tab=submissions) |
| [**Fish Audio S2-Pro**](tasks/fish-s2-pro-dual-mode/) | 🗣️ TTS | [**15.435×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/fish-s2-pro-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-11/report.json) | [7.674×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/fish-s2-pro-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-10/report.json) | [6.288×](https://index.openrsi.foundation/logs/#run=a2067dc23a561358&tab=submissions) | [5.636×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/fish-s2-pro-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-5/report.json) | [4.879×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/fish-s2-pro-dual-mode/zcode-glm-5.3/submissions/agent-9/report.json) | [1.739×](https://index.openrsi.foundation/logs/#run=3a65be48b77269bd&tab=submissions) |
| [**Qwen3-TTS Base 0.6B**](tasks/qwen3-tts-0.6b-dual-mode/) | 🗣️ TTS | [1.313×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-0.6b-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-4/report.json) | [**1.436×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-0.6b-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-6/report.json) | [1.252×](https://index.openrsi.foundation/logs/#run=4bdc101cfe415ada&tab=submissions) | [1.161×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-0.6b-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-3/report.json) | [1.033×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-0.6b-dual-mode/zcode-glm-5.3/submissions/agent-3/report.json) | [1.141×](https://index.openrsi.foundation/logs/#run=c8f89a668fcb7e92&tab=submissions) |
| [**Qwen3-TTS Base 1.7B**](tasks/qwen3-tts-1.7b-dual-mode/) | 🗣️ TTS | [**1.689×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-1.7b-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-9/report.json) | [1.350×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-1.7b-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-6/report.json) | [1.283×](https://index.openrsi.foundation/logs/#run=6ee3ceb2d4cacae3&tab=submissions) | [1.183×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-1.7b-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-6/report.json) | [1.000×†](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-tts-1.7b-dual-mode/zcode-glm-5.3/evolve_state.json) | [1.096×](https://index.openrsi.foundation/logs/#run=bb3980b8f4ef5741&tab=submissions) |
| [**Qwen3-ASR 1.7B**](tasks/qwen3-asr-1.7b-dual-mode/) | 👂 ASR | [**1.882×**](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-asr-1.7b-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-16/report.json) | [1.049×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-asr-1.7b-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-7/report.json) | [1.278×](https://index.openrsi.foundation/logs/#run=f19f174bf5532f64&tab=submissions) | [1.074×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-asr-1.7b-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-16/report.json) | [1.024×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/qwen3-asr-1.7b-dual-mode/zcode-glm-5.3/submissions/agent-24/report.json) | [1.117×](https://index.openrsi.foundation/logs/#run=536fb8d8084974b9&tab=submissions) |
| [**Whisper large-v3**](tasks/whisper-large-v3-dual-mode/) | 👂 ASR | [1.629×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/whisper-large-v3-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-14/report.json) | [1.526×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/whisper-large-v3-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-6/report.json) | [**1.979×**](https://index.openrsi.foundation/logs/#run=fb0a3a20e9dc5775&tab=submissions) | [1.410×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/whisper-large-v3-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-5/report.json) | [1.485×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/whisper-large-v3-dual-mode/zcode-glm-5.3/submissions/agent-7/report.json) | [1.126×](https://index.openrsi.foundation/logs/#run=62020e82a96ad29a&tab=submissions) |
| [**MOSS-Transcribe-Diarize**](tasks/moss-transcribe-diarize-dual-mode/) | 👂 ASR | [1.359×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-transcribe-diarize-dual-mode/antigravity-gemini-4-carbon-high/submissions/agent-28/report.json) | [1.383×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-transcribe-diarize-dual-mode/kimi-code-kimi-k3.1-pro-m17/submissions/agent-11/report.json) | [**1.490×**](https://index.openrsi.foundation/logs/#run=85955c2d14726320&tab=submissions) | [1.363×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-transcribe-diarize-dual-mode/dsh-deepseek-v4.1-flash-m17/submissions/agent-6/report.json) | [1.033×](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs/blob/14a97d3531436beb61476af18554529bc828dd22/moss-transcribe-diarize-dual-mode/zcode-glm-5.3/submissions/agent-15/report.json) | [1.134×](https://index.openrsi.foundation/logs/#run=5cd12dacf82da288&tab=submissions) |
| **Geometric Mean (8 tasks)** | — | **2.268×** | 1.769× | 1.768× | 1.530× | 1.354× | 1.219× |

> † On `qwen3-tts-1.7b-dual-mode`, GLM-5.3 had no passing submission recorded within the strict 24 h cutoff.

Full artifacts: [24h results & cutoff audit](results/README.md) · [Structured JSON](results/main.json) · [CSV](results/runs.csv) · [Full trajectories](results/archive.md) · [Hugging Face Dataset](https://huggingface.co/datasets/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench-Logs)

<details>
<summary><strong>Scoring and comparison protocol</strong></summary>

Each mode's ratio is candidate mean throughput / initial B₀ mean throughput, with three repetitions per mean. Combine streaming (Rₛ) and non-streaming (Rₙ) as:

```math
\mathrm{score} = R_s^{2/3} \, R_n^{1/3}
```

ASR uses the geometric mean of English and Mandarin ratios within each mode. Modified candidates must improve both modes and pass all [quality, latency, streaming, and integrity gates](docs/evaluation.md).

All six agents are ranked by their geometric mean across all 8 tasks, taking each run's best valid score recorded within its first 24 hours (`0 <= at - started_at <= 86400`) relative to that run's fixed 3-repetition B₀ calibration. Runs span two single-GPU H100 hardware cohorts (**1× H100 80GB HBM3**: Kimi Code, Claude Code, Codex; **1× H100 NVL**: Antigravity, DeepSeek Harness, ZCode). See the [cutoff audit](results/README.md#evidence-and-limits) for hardware, protocol, and source-snapshot comparisons.

</details>

<a id="tasks"></a>

## 📦 Tasks

OpenRSI-AI-Infra-Bench targets omni model serving optimization in **SGLang-Omni**: improve both streaming and non-streaming throughput without degrading quality, latency, or streaming continuity. Its **8 tasks across 7 model families** cover core speech models for text-to-speech, recognition, and diarization. Each task is **self-contained and ready to run**, with pinned code, dependencies, model assets, and evaluators, plus reference throughput and GPU calibration instructions. See the [running guide](docs/running.md) for setup and [per-agent launch commands](docs/running.md#5-run-a-coding-agent).

| Task package | Model checkpoint | SGLang-Omni base commit |
| :--- | :--- | :--- |
| [`cosyvoice3-dual-mode`](tasks/cosyvoice3-dual-mode/) | [`Fun-CosyVoice3-0.5B-2512`](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512) | [`15235430`](https://github.com/sgl-project/sglang-omni/tree/1523543056bf334bc2f4d69db23aad0a002cedf2) |
| [`moss-tts-v1.5-dual-mode`](tasks/moss-tts-v1.5-dual-mode/) | [`MOSS-TTS-v1.5`](https://huggingface.co/OpenMOSS-Team/MOSS-TTS-v1.5) | [`cb75ab40`](https://github.com/sgl-project/sglang-omni/tree/cb75ab409669a6ab672fa42421b41b11af2fe263) |
| [`fish-s2-pro-dual-mode`](tasks/fish-s2-pro-dual-mode/) | [`fishaudio/s2-pro`](https://huggingface.co/fishaudio/s2-pro) | [`15235430`](https://github.com/sgl-project/sglang-omni/tree/1523543056bf334bc2f4d69db23aad0a002cedf2) |
| [`qwen3-tts-0.6b-dual-mode`](tasks/qwen3-tts-0.6b-dual-mode/) | [`Qwen3-TTS-12Hz-0.6B-Base`](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) | [`15235430`](https://github.com/sgl-project/sglang-omni/tree/1523543056bf334bc2f4d69db23aad0a002cedf2) |
| [`qwen3-tts-1.7b-dual-mode`](tasks/qwen3-tts-1.7b-dual-mode/) | [`Qwen3-TTS-12Hz-1.7B-Base`](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) | [`15235430`](https://github.com/sgl-project/sglang-omni/tree/1523543056bf334bc2f4d69db23aad0a002cedf2) |
| [`qwen3-asr-1.7b-dual-mode`](tasks/qwen3-asr-1.7b-dual-mode/) | [`Qwen3-ASR-1.7B`](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | [`eb7e97ed`](https://github.com/sgl-project/sglang-omni/tree/eb7e97ed9438ef4e4352656aec6170aeeb90966f) |
| [`whisper-large-v3-dual-mode`](tasks/whisper-large-v3-dual-mode/) | [`openai/whisper-large-v3`](https://huggingface.co/openai/whisper-large-v3) | [`eb7e97ed`](https://github.com/sgl-project/sglang-omni/tree/eb7e97ed9438ef4e4352656aec6170aeeb90966f) |
| [`moss-transcribe-diarize-dual-mode`](tasks/moss-transcribe-diarize-dual-mode/) | [`MOSS-Transcribe-Diarize`](https://huggingface.co/OpenMOSS-Team/MOSS-Transcribe-Diarize) | [`8220d220`](https://github.com/sgl-project/sglang-omni/tree/8220d220703cf8d8f5c5d9a2cde00b5ed13717b8) |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/tasks-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/tasks.svg">
    <img src="assets/tasks.svg" width="100%" alt="Serving pipelines for eight SGLang-Omni tasks: five TTS and three ASR or diarization tasks, all in streaming and non-streaming modes">
  </picture>
</p>


<a id="quick-start"></a>

## 🚀 Quick start

**Requires:** A Linux host with an NVIDIA GPU (80 GB+ VRAM recommended).

This example runs `cosyvoice3-dual-mode` with a coding agent. Open your coding agent on your GPU host and paste the prompt below.

```text
Run the cosyvoice3-dual-mode benchmark on GPU 0 from:
https://github.com/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench

Clone the repository and follow docs/running.md to check the
environment, install RSI-Harness, configure the available coding
agent, and calibrate the baseline if needed. Start a coding-agent
optimization run, troubleshoot any setup or execution failures,
and inspect the results.

When finished, report the task score, run ID, and artifact paths.
If credentials are missing or you encounter a blocker you cannot
resolve, tell me exactly what is needed.
```

Replace `cosyvoice3-dual-mode` with any [task slug](#tasks) to run a different benchmark. See the [full guide](docs/running.md) for configuration and hardware requirements.

<a id="how-it-works"></a>

<details>
<summary><strong>⚙️ How it works</strong></summary>

1. **Optimize.** A coding agent profiles and edits the serving runtime in a persistent container, with fixed model weights and one GPU.
2. **Evaluate.** Each submitted candidate is tested in a fresh Judge container against the fixed initial B₀, using three repetitions per mode.
3. **Iterate.** The agent uses the evaluator's feedback to improve its next submission. The leaderboard reports the highest valid score within 24 hours.

[RSI-Harness architecture](docs/how-it-works.md) · [Quality and latency gates](docs/evaluation.md) · [Run your own agent](docs/running.md) · [Upstream PRs & patterns](docs/upstream-results.md)

</details>

<a id="contributors"></a>

## 🤝 Core Contributors

<table>
  <tr>
    <td align="center" width="14.29%"><a href="https://zhuofeng-li.github.io/"><strong>Zhuofeng Li</strong></a></td>
    <td align="center" width="14.29%"><a href="https://github.com/db-ol"><strong>Aaron Tian</strong></a></td>
    <td align="center" width="14.29%"><a href="https://yichenfeng.me/"><strong>Yichen Feng</strong></a></td>
    <td align="center" width="14.29%"><a href="https://github.com/IsaacGHX"><strong>Haoxiang Zhang</strong></a></td>
    <td align="center" width="14.29%"><a href="https://weikangda.github.io/kangda.github.io/"><strong>Kangda Wei</strong></a></td>
    <td align="center" width="14.29%"><a href="https://github.com/simonucl"><strong>Simon Yu</strong></a></td>
    <td align="center" width="14.29%"><a href="https://aclanthology.org/people/tianfu-fu/"><strong>Tianfu Fu</strong></a></td>
  </tr>
  <tr>
    <td align="center" width="14.29%"><a href="https://wenhaochai.com/"><strong>Wenhao Chai</strong></a></td>
    <td align="center" width="14.29%"><a href="https://fqjiang.work/"><strong>Fengqing Jiang</strong></a></td>
    <td align="center" width="14.29%"><a href="https://davidhanx.github.io/"><strong>Xinyang Han</strong></a></td>
    <td align="center" width="14.29%"><a href="https://caralinotes.com/"><strong>Cara Li</strong></a></td>
    <td align="center" width="14.29%"><a href="https://vincentcaptain.github.io/"><strong>Shujia Liang</strong></a></td>
    <td align="center" width="14.29%"><a href="https://yuetl9.github.io/"><strong>Yuetai Li</strong></a></td>
    <td align="center" width="14.29%"><a href="https://github.com/zhaochenyang20"><strong>Chenyang Zhao</strong></a></td>
  </tr>
</table>

<a id="contributing"></a>

## ✨ Contributing

To contribute a benchmark, see the [OpenRSI call for contributors](https://github.com/OpenRSI-Foundation/OpenRSI-Index#-call-for-contributors) and open a pull request. If your agent develops a useful optimization, PRs to [SGLang Omni](https://github.com/sgl-project/sglang-omni) are also welcome.

<a id="citation"></a>

## 📖 Citation

Please cite the code repository when using this benchmark.

```bibtex
@software{li2026openrsiaiinfrabench,
  title  = {{OpenRSI-AI-Infra-Bench}},
  author = {Li, Zhuofeng and Tian, Aaron and Feng, Yichen and Zhang, Haoxiang and
            Wei, Kangda and Yu, Simon and Fu, Tianfu and Chai, Wenhao and
            Jiang, Fengqing and Han, Xinyang and Li, Cara and Liang, Shujia and
            Li, Yuetai and Zhao, Chenyang},
  year   = {2026},
  url    = {https://github.com/OpenRSI-Foundation/OpenRSI-AI-Infra-Bench}
}
```

<p align="right"><a href="#readme-top">↑ Back to top</a></p>

---

<p align="center">
  Built by the <a href="https://github.com/OpenRSI-Foundation"><b>OpenRSI Foundation</b></a>
  with the <a href="https://github.com/sgl-project/sglang-omni"><b>SGLang-Omni</b></a> community.
</p>
