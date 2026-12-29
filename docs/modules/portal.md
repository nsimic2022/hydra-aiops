# Portal

[← Modules](../MODULES.md)

## What it does

The portal is the Hydra page and the small service behind it. It shows:

- **PIPELINE:** the system map with the live state of every component.
- **INCIDENTS:** open Zabbix problems with their AI analysis, unusual logs and silent log sources.
- **LOGS:** one row per machine that sends unusual logs.
- **AI chat.**
- **Settings:** for admins.

Behind the page it also does the following:

* It runs **the AI queue**. Every question to HolmesGPT waits there: chat, Keep alert, Re-analyze, test.
* It is the **door Keep uses** to hand over an alert for analysis (`POST /internal/ask`). Keep's question is
  asynchronous: the portal answers "accepted" at once, runs the analysis in its AI queue and then archives the report
  and emails it itself (`alert_notify.py`).
* It takes the **direct Zabbix webhook** (`POST /webhook/zabbix`, `zabbix_events.py`): every alert reaches INCIDENTS
  in 1–2 seconds, whatever Keep is doing.
* It adds **earlier cases, skills and the inventory** to every alert question.
* It **checks every component** every 10 seconds, read-only, for the map and the tiles.
* It keeps **Hydra in step with Zabbix**: a read-only sync of problems the webhook missed.
* It runs **unusual logs (Drain3)** and the **semantic memory** in the background.
* It is the **cloud AI relay** in the test phase ([cloud-ai.md](cloud-ai.md)).
* It runs the **load test gate**: during a load test only the first alert of each kind reaches the AI
  ([loadtest.md](loadtest.md)).

## Where it lives

| | |
|---|---|
| Container | `portal` (image `PORTAL_IMAGE`: Python, standard library only) |
| Code | `config/portal/*.py`, mounted read-only at `/app`; the page in `config/portal/static/` ([ui.md](ui.md)) |
| Runs as | user 65534, read-only file system, no capabilities, `/tmp` 16 MB, memory `MEM_PORTAL` (512 MB) |
| Port | 8080 inside Docker only; reached through Traefik (`portal.<domain>`) |
| Networks | `hydra_edge`, `hydra_data` |
| Writes to | `runtime/portal` (Drain3 settings), `runtime/skills` (edited skills), `runtime/authelia/users.yml` (local users, below the marker only) |
| Reads | `runtime/backup` (backup card), `config/zabbix` (media type), `config/keep/workflows`, `config/holmes/skills`, `certs/trusted`, `runtime/loadtest` + `loadtest/` (load test report) |
| Secrets | `ch_ro_password`, `ch_rating_password`, `holmes_api_key`, `zabbix_api_token`, `keep_zabbix_api_key`, `vector_ingest_password`, `llm_api_key`, `ai_cloud_key` |

### Inside: 22 files with one job each

The full list of files, functions and routes is in [CODE_MAP.md](../CODE_MAP.md), generated from the code. The
groups:

| Group | Files | Job |
|---|---|---|
| Start and HTTP | `server.py`, `http_app.py` | start the loops; route tables `GET_ROUTES` / `POST_ROUTES`; roles, Origin check, API keys, static files, security headers |
| Base | `core.py` | settings, secrets, TLS with internal CAs, probes, ClickHouse with `{name:Type}` parameters, roles, `snapshot()` |
| Status | `checks.py` | the status round every `REFRESH_SECONDS` (10): component checks, incidents, counters → `/api/status` |
| Incidents | `incidents.py`, `incident_actions.py` | open incidents from `hydra.alert_events`; Re-analyze, Stop, Dismiss, search, saved reports |
| AI | `ai_queue.py`, `holmes.py` | the queue (`HOLMES_MAX_PARALLEL` slots), one analysis per host, the HolmesGPT stream, plain-word failures |
| Memory | `memory.py`, `semantic.py` | ratings → hints for the next alert; vectors ([memory.md](memory.md)) |
| Skills | `skills_api.py`, `skills_store.py` | rule-based choice, editor storage and versions ([skills.md](skills.md)) |
| Inventory | `inventory_api.py`, `inventory.py` | RVTools / CSV import and the in-memory index ([inventory.md](inventory.md)) |
| Logs | `unusual.py`, `log_anomaly.py`, `logs_api.py` | Drain3 check, findings, LOGS tab ([unusual-logs.md](unusual-logs.md)) |
| Zabbix | `zabbix_sync.py` | read-only sync of missed problems, resolutions, ACK and suppress ([zabbix.md](zabbix.md)) |
| Zabbix | `zabbix_events.py` | the direct webhook: a Zabbix message → one `hydra.alert_events` row, mapped as Keep maps it |
| AI reports | `alert_notify.py` | after an asynchronous analysis: report into `hydra.ai_reports`, the L2/L3 email (or the FAILED email) |
| Admin | `users.py`, `settings_api.py` | local accounts in Authelia's `users.yml`; Settings cards |
| Test phase | `loadtest_gate.py`, `llm_relay.py` | per-kind AI limit in a load test; cloud AI relay |

The files import each other in one direction only: `core` at the bottom, `http_app` and `server` at the top,
with no cycles. `server.py` also offers every name under `server.<name>` for old tools, but tests must patch the
module that owns a name, not the facade (checked by a static test).

### Background loops (threads started by `server.py`)

| Loop | Every | What |
|---|---|---|
| `refresher` | 10 s | the status round (`checks.collect`); another server is checked at most once a minute while it is ok |
| `zabbix-sync` | `ZABBIX_SYNC_MINUTES` (1) | reads open problems with the read-only token; writes what the webhooks missed straight into INCIDENTS, and new problems also to Keep |
| `inventory` | 10 min (and right after an import) | loads the inventory index from ClickHouse |
| `skills` | 1 min | keeps the active skills folder HolmesGPT reads in step with the standard skills and the editor |
| `unusual-logs` | `LOG_ANOMALY_EVERY_MIN` | the Drain3 check on `hydra.log_patterns_hourly` |
| `semantic-memory` | 10 min | vectors for newly rated (or re-rated) cases |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | Browser (through Traefik) | HTTPS → HTTP 8080 | Authelia headers `Remote-User`, `Remote-Groups`; POSTs also need the portal's own Origin |
| in | Keep | `POST /internal/ask` | `X-API-Key` = `holmes_api_key` |
| in | Zabbix (through Traefik) | `POST /webhook/zabbix` | `X-API-KEY` = `keep_zabbix_api_key`, Zabbix IP allowlist |
| out | Vector | HTTP 8688 (reports), 8689 (alert states) | basic auth `keep:<vector_ingest_password>` |
| out | SMTP | `SMTP_HOST:SMTP_PORT` | `SMTP_USER` + `smtp_password` |
| in | HolmesGPT *(cloud AI on)* | `/internal/llm/v1/*` | `Authorization: Bearer <holmes_api_key>` |
| in | `hydra` commands | `/internal/ai`, `/internal/ai/stop`, `/internal/zabbix/sync` | `X-API-Key` |
| out | HolmesGPT | `POST /api/chat` (SSE) | `X-API-Key` |
| out | ClickHouse | HTTP 8123/8443 | `hydra_ro` (read), `hydra_rating` (ratings, dismissals, inventory, vectors) |
| out | Zabbix | JSON-RPC | `zabbix_api_token` (`*.get` only) |
| out | Keep | `POST /alerts/event/zabbix` | `keep_zabbix_api_key` (sync only) |
| out | Vector 8688 | HTTP | `vector_ingest_password` (Re-analyze archives its report like Keep) |
| out | embedding model | HTTP | none |
| out | cloud LLM *(test only)* | HTTPS | `ai_cloud_key` |
| out | every component | HTTP/TCP probes | none (status only) |

## Rules

* **The portal only looks** ([R10](../MODULES.md#2-rules-that-hold-for-every-module)). The only things it writes are
  what the page owns: ratings, dismissals, inventory, skills, local users and Drain3 settings. Zabbix is never
  changed. Dismiss hides an incident in Hydra only.
* **Read the status through `snapshot()`.** The round replaces the whole snapshot every 10 seconds, so never import
  or keep a copy of it.
* **Typed text goes into SQL only as parameters** (`{name:Type}`). The security test has an allowlist of the few
  names that are built into SQL text, and every one of them is a constant.
* **Every route is in the tables** `GET_ROUTES` / `POST_ROUTES` in `http_app.py`. A new route also needs a step in
  the golden walk, and a static test checks this.
* **Roles:**
  * Super admin paths are checked twice, by Authelia and again in `http_app.py`.
  * Admin writes need a super admin and the portal Origin.
  * `/internal/*` need the key and are blocked for browsers by Authelia.
* **Strict CSP.** The page has no inline code and loads nothing from outside.
* **One AI queue** ([R11](../MODULES.md#2-rules-that-hold-for-every-module)). Nothing calls HolmesGPT around the
  queue.

## Configuration

The main keys:

- portal: `REFRESH_SECONDS` (fixed at 10), `HOLMES_PORTAL_PARALLEL`;
- AI: `AI_MAX_RUN_MINUTES`, `ALERT_DEDUP_MINUTES`, `AI_ALERT_MODE`, `AI_MEMORY*`;
- Zabbix sync: `ZABBIX_SYNC_MINUTES`, `ZABBIX_SYNC_SEVERITY`;
- unusual logs: `LOG_ANOMALY_*`;
- load test: `LOADTEST_AI_*`;
- cloud AI: `AI_CLOUD*`.

All keys are in [CONFIGURATION.md](../CONFIGURATION.md). The portal reads the whole `.env` (`env_file`), and
Settings shows the values, without passwords.

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; the container healthcheck calls `/healthz` |
| Logs | `hydra logs portal` (lines start with `[hydra-portal]`) |
| Change the code | edit `config/portal/*.py`, run `python3 tests/code_map.py`, `hydra selftest`, then `hydra update` (restarts the portal) |
| Change the page | [ui.md](ui.md) |
| AI queue stuck | `hydra ai` (what is running), `hydra ai stop` |
| Missed incidents | `hydra zabbix sync` |
| Backup | its data lives in ClickHouse and `runtime/`, both in `hydra backup` |

The usual problems are in [TROUBLESHOOTING.md](../TROUBLESHOOTING.md):

- 19 (changes not visible);
- 34, 47 and 49 (queue);
- 48 (403);
- 50 (Zabbix mismatch);
- 57 (empty page).

## Tests

| Level | What |
|---|---|
| security | unprivileged, read-only container; roles; Origin; keys in constant time; SQL parameters; CSP; every answer has the security headers; bad input is refused without a crash |
| logic | Drain3 settings and detection, semantic vectors, memory, skill rules and versions, inventory parsing, attacks (billion laughs, XXE, zip bomb, `users.yml` injection, ReDoS), the INCIDENTS "cannot read" message, cloud relay, SMTP test script |
| golden | every route on a real ClickHouse with fake Zabbix, HolmesGPT, Keep, Vector and embeddings; the answers must stay identical (`tests/golden/portal_api.json`). This is where the AI queue, the Zabbix sync and the admin routes are covered |
| integration | schema, the accounts' rights, unusual logs, memory and semantic memory, the portal end to end on a real ClickHouse |
| static | code map up to date; every function has a docstring; every route is in the golden walk; tests do not patch the facade |
