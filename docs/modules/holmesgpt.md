# HolmesGPT (AI investigation)

[← Modules](../modules.md)

## What it does

HolmesGPT is the AI agent that investigates an alert. It gets a question from the portal's AI queue (an alert
from hydra-intake, a chat question, a Re-analyze or a test). It thinks with the LLM and calls read-only tools for facts:

* **Zabbix:** problems, events, history, triggers, maintenance.
* **NetBox:** devices, interfaces, IPs, cabling.
* **ClickHouse:** logs and earlier reports.
* **Kubernetes:** pods and logs.

It returns a report: what happened, the likely root cause, evidence and a recommendation. It never changes
anything. The engineer reads the report and decides.

## Where it lives

| | |
|---|---|
| Container | `holmes` (image `HOLMES_IMAGE`, HolmesGPT 0.49), memory `MEM_HOLMES` (2 GB), `/tmp` 512 MB, no capabilities |
| Port | 5050 inside Docker only. **No Traefik route**, never reachable from a browser |
| Networks | `hydra_edge` (Zabbix, NetBox, AI server, Storage server), `hydra_data` (local ClickHouse, local model) |
| Files | `config/holmes/config.yaml` (main), `config/holmes/custom_toolsets.yaml` (Hydra tools), `config/holmes/holmes-entrypoint.sh` (secrets → environment, CA trust, cloud AI switch) |
| Skills | `runtime/skills/active`, mounted read-only at `/etc/holmes/skills` and kept up to date by the portal ([skills.md](skills.md)) |
| Secrets | `holmes_api_key`, `zabbix_api_token`, `netbox_ro_token`, `ch_ro_password`, `llm_api_key`, `kubeconfig` |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | portal (AI queue) | `POST /api/chat`, SSE stream | `X-API-Key` = `holmes_api_key` (only the portal and `hydra` commands know it) |
| out | LLM | OpenAI API `/v1` (`MODEL=openai/<AI_LLM_MODEL>`, `OPENAI_API_BASE=AI_LLM_BASE_URL`) | `llm_api_key`; with cloud AI on: the portal relay with `holmes_api_key` ([cloud-ai.md](cloud-ai.md)) |
| out | Zabbix | HTTP tool `zabbix`, JSON-RPC POST to `ZABBIX_API_URL` | bearer `zabbix_api_token` (user with `*.get` only) |
| out | NetBox | HTTP tool `netbox`, `GET` only on `/api/*` | `netbox_ro_token` |
| out | ClickHouse | database tool `hydra-clickhouse`, `read_only: true` | `hydra_ro` |
| out | Kubernetes | built-in `kubernetes/core`, `kubernetes/logs` | `kubeconfig` with the `view` role (only when `K8S_ENABLED=true`) |

hydra-intake never talks to HolmesGPT directly. Every question goes through the portal's queue, so storms, stops and
limits are handled in one place.

## Rules

| Rule | How it is made true |
|---|---|
| Read-only Zabbix | JSON-RPC is always POST, so the method cannot guarantee it. The token belongs to a user whose role allows only `*.get`, and the tool forces its own `Authorization` header, so the model cannot send another token |
| Read-only NetBox | NetBox token with "Write enabled" off and "Can view" only; the tool allows only `GET` |
| Read-only ClickHouse | `hydra_ro` has the profile `readonly = 2 CONST`, and the tool is `read_only: true` |
| Read-only Kubernetes | ServiceAccount with the `view` ClusterRole (cannot see Secrets) |
| No shell, no internet | `bash`, `internet`, `robusta` toolsets off; only `kubernetes/core,kubernetes/logs` on by default |
| Bounded | `AI_MAX_STEPS` steps (`max_steps`), `LLM_REQUEST_TIMEOUT` 3600 s per model call; the portal stops the whole investigation after `AI_MAX_RUN_MINUTES` |
| Not exposed | no Traefik route; the API key is checked on every request |

## Configuration

| Key | Effect |
|---|---|
| `AI_LLM_BASE_URL`, `AI_LLM_MODEL` | which model ([llm.md](llm.md)) |
| `AI_MAX_CONTEXT`, `AI_MAX_OUTPUT` | `OVERRIDE_MAX_CONTENT_SIZE`, `OVERRIDE_MAX_OUTPUT_TOKEN`: HolmesGPT trims tool output to fit |
| `AI_MAX_STEPS` | steps per investigation (CPU 15, GPU 30) |
| `ZABBIX_API_URL`, `ZABBIX_VERIFY_SSL` | Zabbix tool; the entrypoint splits it into `ZABBIX_ORIGIN` / `ZABBIX_API_PATH` |
| `NETBOX_URL`, `NETBOX_VERIFY_SSL` | NetBox tool |
| `CLICKHOUSE_*` | ClickHouse tool (the entrypoint builds `HYDRA_CH_RO_URL`) |
| `K8S_ENABLED` | Kubernetes tools |
| `AI_CLOUD*` | cloud AI relay (test phase) |

The entrypoint reads the secrets from `/run/secrets` into the environment at start, so they are not in
`docker inspect`. It also adds `certs/trusted` to the trust store.

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status` (map: HolmesGPT); healthcheck `/healthz` |
| Try it | `hydra test links --ai` (one real question end to end) |
| Logs | `hydra logs holmes` |
| What runs now | `hydra ai`; stop all: `hydra ai stop` |
| New HolmesGPT version | change `HOLMES_IMAGE` in `versions.env`, read the changelog for toolset changes, `hydra update`, `hydra test links --ai` |
| Change a tool | edit `custom_toolsets.yaml`; keep `methods`, `extra_headers` and `read_only` as they are; `hydra update` |

The usual problems are in [troubleshooting.md](../troubleshooting.md):

- 32 (0 hosts);
- 33 (error 500);
- 35 (slow on CPU);
- 52 and 53 (FAILED, flight recorder).

## Tests

* **security:** the tools are read-only (`bash`/`internet` off, NetBox `GET` only, ClickHouse `read_only`); no
  Traefik route; config files mounted read-only.
* **golden:** the portal's conversation with a fake HolmesGPT (stream, steps, answer, failure).
* **integration:** `hydra test links --ai` on a real installation.
