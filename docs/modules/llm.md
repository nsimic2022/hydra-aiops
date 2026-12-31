# Model (LLM and embeddings)

[← Modules](../MODULES.md)

## What it does

The LLM is what HolmesGPT thinks with: it reads the question and the tool results and decides the next step and
the final report. Hydra talks to it only through the **OpenAI-compatible API** (`/v1`), so it can be any of these:

| Variant | `AI_MODE` / `AI_ENGINE` | Where | For |
|---|---|---|---|
| AI server (vLLM, e.g. Qwen3.6-35B-A3B on H200) | `external` / `vllm` | a separate server | production |
| AI server with Ollama | `external` / `ollama` | a separate server | smaller sites |
| Local vLLM | `local` / `vllm` | container `vllm` (profile `localvllm`, NVIDIA GPU) | a Hydra server with a GPU |
| Local Ollama, GPU | `local` / `ollama` | container `ollama` (profile `localollama`) | a Hydra server with a GPU |
| Local Ollama, CPU | `local` / `ollama`, `OLLAMA_GPU=false` | container `ollama-cpu` (profile `localollamacpu`) | test; works, but several times slower |
| AI server at another site, no route | `external` / `vllm`, `LLM_TUNNEL=on` | a separate server; it connects out to Hydra (`llm-tunnel`) | sites that cannot see each other, see [llm-tunnel.md](llm-tunnel.md) |
| Cloud *(test phase only)* | `AI_CLOUD=on` on top of any of the above | through the portal relay | see [cloud-ai.md](cloud-ai.md) |

The **embedding model** (`EMBED_MODEL`, default `nomic-embed-text`, about 270 MB, CPU is enough) turns rated
cases into vectors for the semantic memory ([memory.md](memory.md)). It runs in the local Ollama, or on the
server named in `EMBED_URL`.

## Where it lives

| | |
|---|---|
| Containers | `vllm` / `ollama` / `ollama-cpu`. Only one runs, named `llm` on `hydra_data` (no way out, no published port) |
| Models | `models/hf/<VLLM_MODEL_DIR>` (vLLM, read-only), `models/ollama/` (Ollama) |
| Files | `config/llm/vllm-entrypoint.sh` |
| Secrets | `llm_api_key` (vLLM key; may be empty) |
| Images | `VLLM_IMAGE`, `OLLAMA_IMAGE` in `versions.env` |

## How it talks to the rest

| From | To | How |
|---|---|---|
| holmes | LLM | `OPENAI_API_BASE=AI_LLM_BASE_URL`, `MODEL=openai/<AI_LLM_MODEL>`, key `llm_api_key` |
| portal | LLM | `GET /v1/models` for the status (is the model loaded?) |
| portal | embedding model | Ollama `/api/embed` or OpenAI `/v1/embeddings` |

The LLM never opens a connection to anything. The AI server only receives connections from the Hydra server.

## Rules

* **Tool calling is required.** HolmesGPT works only with a model that supports tools. With Ollama, use a model
  with the "tools" tag.
* **The context must fit.** `AI_MAX_CONTEXT` must not be larger than what the server allows (vLLM
  `--max-model-len`, Ollama `OLLAMA_CONTEXT_LENGTH`). Each parallel Ollama request reserves the whole context
  in RAM.
* **Parallel questions are limited.** The portal sends at most `HOLMES_PORTAL_PARALLEL` questions at once (1–4).
  The default is 2, or `OLLAMA_NUM_PARALLEL` with a local Ollama (1 on CPU).
* **Local means isolated.** The local model is only on `hydra_data`; it cannot reach the internet and nothing
  outside the host can reach it.

## Configuration

`AI_MODE`, `AI_ENGINE`, `AI_LLM_BASE_URL`, `AI_LLM_MODEL`, `AI_MAX_CONTEXT`, `AI_MAX_OUTPUT`, `AI_MAX_STEPS`,
`VLLM_*`, `OLLAMA_*`, `EMBED_MODEL`, `EMBED_URL` ([CONFIGURATION.md](../CONFIGURATION.md), "LLM" and
"HolmesGPT"). Change the variant with `./install.sh`, option 1. The model can be changed in the same place.

### Light AI mode (tests on a small model)

A small model on CPU needs minutes per step, because every step reads the whole question again (about 9000
tokens of HolmesGPT's own guidelines, skill catalog and tool descriptions, before any alert data). For load
tests and demos, `hydra ai light on` keeps the **whole flow** (alert → INCIDENTS → AI → report, email) and makes only the analysis short:

| | Full (default) | Light (`AI_LIGHT=on`) |
|---|---|---|
| Question | the alert question (`config/intake/alert_question.txt`) + inventory + skills + memory + host history | alert facts, one inventory line, host history (a few lines), the **light skill** |
| Fixed part from HolmesGPT | ~9000 tokens | ~1000 tokens (intro only, no skill catalog, no guidelines) |
| Tools | Zabbix, NetBox, ClickHouse, Kubernetes, skills, planning | Zabbix and ClickHouse only |
| Model calls | `AI_MAX_STEPS` (15–30) | `AI_LIGHT_STEPS` (3 = two lookups + the answer) |
| Context / answer | `AI_MAX_CONTEXT` / `AI_MAX_OUTPUT` | `AI_LIGHT_CONTEXT` 6144 / `AI_LIGHT_OUTPUT` 2048 |
| Tool answer | up to 15 % of the context | `AI_LIGHT_TOOL_TOKENS` 700, the rest is cut |

The **light skill** (in `config/portal/light_mode.py`) is one universal procedure: one Zabbix `event.get`, the
last 15 log lines of the host only if needed, then *Summary*, *Most likely cause*, *What to check* and the
*Verdict* line. Every light report ends with "Light AI mode (test)", and the page shows **LIGHT AI · TEST**, so
nobody takes it for a full analysis. `hydra ai light off` gives full analyses again (for the AI server).
Switching restarts HolmesGPT and the portal, and stops analyses that are running.

## Maintenance

| Task | How |
|---|---|
| Is the model loaded? | `hydra status` (map: LLM); `hydra test links --ai` |
| Logs | `hydra logs ollama-cpu` / `hydra logs ollama` / `hydra logs vllm` (local) |
| New model (local Ollama) | `OLLAMA_MODEL` in option 1; `hydra update` downloads it when there is internet; the offline bundle brings it |
| New model (vLLM) | put it in `models/hf/`, set `VLLM_HF_REPO` / `VLLM_MODEL_DIR` |
| Pause the AI (alerts still stored and shown) | `hydra ai pause`; resume: `hydra ai start` (flag `runtime/portal/ai-paused`, no restart; the page shows AI PAUSED) |
| Full or light | `hydra ai full` / `hydra ai light on` (`hydra ai status` shows which) |
| What did the AI do? | `hydra ai report` (`config/portal/ai_report.py`, last 24 h) or `hydra ai report loadtest` → `logs/ai-report-<…>.txt`: every analysis with its tools, answer, verdict and time, and the failed ones with why |
| Slow answers on CPU | `hydra ai light on` for tests; otherwise TROUBLESHOOTING 35 and 52: `AI_MAX_STEPS=15`, `AI_ALERT_MODE=fast`, a smaller context |
| Backup | models are not in the backup; they come from the offline bundle or are downloaded again |

## Tests

* **static and security:** the local model containers are only on `hydra_data` and publish no port.
* **logic:** the embedding client (Ollama and OpenAI formats).
* **on the server:** `hydra test links --ai`.
