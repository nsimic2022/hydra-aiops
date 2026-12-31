# Cloud AI relay (test phase only)

[← Modules](../modules.md)

## What it does

While Hydra is in the test phase and has internet, HolmesGPT can think with a free or paid **cloud LLM** (e.g.
Google Gemini) instead of the slow local model on CPU. The switch is `hydra ai cloud`, and `hydra ai local` switches
back.

HolmesGPT then does not call the model itself. It calls the **portal** at `/internal/llm/v1/…`, and the portal
forwards each call to the cloud with two additions:

* **the cloud key**, which only the portal knows;
* **a request brake**:
  * at most `AI_CLOUD_RPM` calls a minute and `AI_CLOUD_RPD` a day;
  * a call waits for a free slot, up to 10 minutes;
  * a "429 too many requests" answer is retried after the wait the cloud asks for (`Retry-After` or Gemini's
    `retryDelay`).

The local model and the embedding model keep running unchanged.

**The alert, the Zabbix data and the logs that HolmesGPT reads leave the data center.** A free plan may use
them for training. The page shows **CLOUD AI · TEST ONLY** while it is on. Never use it in production.

## Where it lives

| | |
|---|---|
| Code | `config/portal/llm_relay.py` (brake, forward, state), routes in `config/portal/http_app.py`, the status probe `probe_cloud_ai` in `config/portal/checks.py` |
| Switch | `config/holmes/holmes-entrypoint.sh`: with `HYDRA_AI_CLOUD=on` it sets `OPENAI_API_BASE=http://portal:8080/internal/llm/v1`, `MODEL=openai/<AI_CLOUD_MODEL>`, `OPENAI_API_KEY=<holmes_api_key>`, context `AI_CLOUD_CONTEXT`, answer 4096 tokens |
| Command | `hydra ai cloud`: warning, URL, hidden key, list of models from the cloud, choice, restart of portal + holmes |
| Secret | `ai_cloud_key` (portal only) |

## How it talks to the rest

```
holmes ──POST /internal/llm/v1/chat/completions (Bearer holmes_api_key)──► portal
          portal: slot() → replace the model name → POST <AI_CLOUD_URL>/chat/completions (Bearer ai_cloud_key)
          ◄── the answer unchanged (also a stream), or an OpenAI-style error
portal status round ──GET <AI_CLOUD_URL>/models──► cloud   (always "warn": data leaves the data center)
```

## Rules

* **Off by default.** It is on only with `AI_CLOUD=on` and a URL. While it is off, the relay answers 503.
* **The key never reaches HolmesGPT.** HolmesGPT authenticates to the portal with its own API key
  (`Authorization: Bearer`, compared in constant time).
* **Explicit and visible** ([R12](../modules.md#2-rules-that-hold-for-every-module)): the command warns first, the
  map shows a warning, the top bar shows **CLOUD AI · TEST ONLY**, and `hydra ai` repeats it.
* **`https://` only** for the cloud URL (`hydra ai cloud` refuses anything else).

## Configuration

`AI_CLOUD`, `AI_CLOUD_URL`, `AI_CLOUD_MODEL`, `AI_CLOUD_RPM`, `AI_CLOUD_RPD`, `AI_CLOUD_CONTEXT`
([configuration.md](../configuration.md), "Cloud AI").

## Maintenance

| Task | How |
|---|---|
| Switch on / off | `hydra ai cloud` / `hydra ai local` |
| Requests now | the tooltip of CLOUD AI · TEST ONLY in the top bar (this minute / today) |
| "daily limit reached" | wait for the next day or raise `AI_CLOUD_RPD` (only if the plan allows it) |
| "model is not offered" | run `hydra ai cloud` again and choose a model from the list |

## Tests

* **logic:** the brake waits for a free minute and stops at the daily limit; `Retry-After` / `retryDelay`; a 429
  is retried and a stream is passed through unchanged with the cloud key and the configured model; off by default.
* **security:** the relay needs the key as a Bearer token.
* **golden:** both relay routes answer 503 while the relay is off.
