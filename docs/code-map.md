# Hydra AIOps — code map

What every part of the code does and where it is used. **Generated** from the code by `tests/code_map.py`
(docstrings and first-line comments); `hydra selftest` fails when it is out of date, so it never goes stale.
Do not edit it by hand: change the description in the code and run `python3 tests/code_map.py`.

## Contents

1. [How a request goes through the portal](#1-how-a-request-goes-through-the-portal)
2. [Portal files](#2-portal-files)
3. [HTTP routes](#3-http-routes)
4. [Portal functions, file by file](#4-portal-functions-file-by-file)
5. [Portal page (UI)](#5-portal-page-ui)
6. [Scripts](#6-scripts)
7. [Configuration folders](#7-configuration-folders)
8. [Tests](#8-tests)

## 1. How a request goes through the portal

```
browser ──HTTPS──► Traefik ──► Authelia (who, which groups) ──► portal :8080
  server.py          starts the background loops and the HTTP server
  http_app.py        GET_ROUTES / POST_ROUTES: path → method; role and Origin checks; static files
  core.py            settings, secrets, ClickHouse with {name:Type} parameters, roles, snapshot()
  checks.py          every REFRESH_SECONDS: component checks + incidents → snapshot() → /api/status
  ai_queue.py        every AI question waits here for a HolmesGPT slot (chat, Zabbix alert, Re-analyze)
  holmes.py          HolmesGPT stream → steps, progress, answer; one analysis per host for Zabbix alerts
  memory / skills_api / inventory_api   add earlier cases, matching skills and the inventory to an alert question
Zabbix ──webhook──► intake ──/internal/ask (API key)──► portal ──► HolmesGPT ──► LLM;  Zabbix ◄──*.get only── zabbix_sync.py
```

## 2. Portal files

| File | Lines | What it does | Uses | Used by |
|---|---|---|---|---|
| `server.py` | 74 | Hydra AIOps portal: starts the background loops and the HTTP server (the code is in the files next to this one). | checks, core, http_app, inventory_api, memory, skills_api, unusual, zabbix_sync | — |
| `http_app.py` | 1019 | The HTTP handler: the route tables (GET_ROUTES / POST_ROUTES), role checks (super admin, admin), the Origin check on every POST from the page, the API key for /internal/*, static files and the security headers. | ai_queue, alert_notify, core, holmes, host_history, incident_actions, incidents, inventory, inventory_api, light_mode, llm_relay, loadtest_gate, logs_api, memory, notify, semantic, settings_api, skills_api, skills_store, unusual, users, zabbix_sync | server |
| `core.py` | 220 | Shared base of the portal: settings from the environment, Docker secrets, TLS with the internal CAs, HTTP/TCP probes, ClickHouse queries (always with {name:Type} parameters), user roles from Authelia's headers, and the status round (read it through snapshot(), never keep a copy). | — | ai_queue, ai_report, alert_notify, checks, holmes, host_history, http_app, incident_actions, incidents, inventory_api, llm_relay, loadtest_gate, logs_api, memory, notify, server, settings_api, unusual, users, zabbix_events, zabbix_sync |
| `checks.py` | 401 | Component checks and the status round every REFRESH_SECONDS: what /api/status answers (map, tiles, PIPELINE cards, incidents). Checks change nothing; checks of other servers run at most once a minute. | ai_queue, alert_notify, core, incidents, inventory_api, light_mode, llm_relay, unusual, zabbix_sync | server, settings_api |
| `incidents.py` | 356 | Open incidents: the last state of each Zabbix event in hydra.alert_events (however old), with the saved AI analysis, counts per Zabbix level, silent log sources (Log Source Alert), the 90-day search and saved reports. | core, log_anomaly, unusual | checks, http_app, incident_actions, settings_api, zabbix_sync |
| `incident_actions.py` | 318 | Manual actions on an incident: Re-analyze (the same question as hydra-intake's), Stop, Dismiss (Hydra only; Zabbix is not changed), and the details the chat commands inc / an show. | ai_queue, alert_notify, core, holmes, host_history, incidents, inventory_api, light_mode, memory, skills_api | http_app, settings_api |
| `ai_queue.py` | 332 | The AI queue: every HolmesGPT question (chat, Zabbix alert, test, Re-analyze) waits here for one of HOLMES_MAX_PARALLEL slots; it can always be stopped; the outcome per Zabbix event is remembered. | core | ai_report, checks, holmes, http_app, incident_actions, zabbix_sync |
| `holmes.py` | 647 | Talking to HolmesGPT: Zabbix alerts (one analysis per host at a time, reused for ALERT_DEDUP_MINUTES), the SSE stream turned into short JSON lines for the chat, live progress, and plain-words reasons when an analysis fails. | ai_queue, core, light_mode | http_app, incident_actions |
| `light_mode.py` | 94 | Light AI mode for tests (AI_LIGHT=on, "hydra ai light on"): a short alert question with the light skill. | alert_notify | ai_report, checks, holmes, http_app, incident_actions |
| `host_history.py` | 225 | History of a host: what Hydra already saw on it, for every alert question (full and light mode). | core | ai_report, http_app, incident_actions |
| `memory.py` | 293 | Ratings and the memory of earlier cases: stars and notes go to hydra.ai_ratings; for a new alert the earlier analyses of the same kind (and, with vectors, of a similar meaning) become hints for the AI — every analysis, rated or not; a rating only says how far to trust it (correct, wrong, not rated). | core, inventory_api, semantic | http_app, incident_actions, server |
| `semantic.py` | 113 | Hydra AIOps — semantic memory: turns texts into vectors with a small embedding model. | — | http_app, memory |
| `skills_api.py` | 123 | Rule-based skill choice: facts about an alert (Zabbix host groups, templates, tags, alert name, inventory) matched with the skill rules; the editor's files are turned into the active folder HolmesGPT reads. | inventory_api, skills_store, zabbix_sync | http_app, incident_actions, server, settings_api |
| `skills_store.py` | 463 | Hydra AIOps — skill editor storage (Settings → Skills, super admins). | — | http_app, settings_api, skills_api |
| `inventory_api.py` | 198 | Inventory pipeline stage: RVTools exports and device lists (Settings → Inventory) stored in ClickHouse, kept in memory as an index, added to the incident cards and to every AI question about an alert. | core, inventory | checks, http_app, incident_actions, memory, server, skills_api |
| `inventory.py` | 568 | Hydra AIOps — inventory (a pipeline stage between the alert and the AI). | — | http_app, inventory_api |
| `unusual.py` | 97 | Unusual logs in the portal: runs the check of log_anomaly.py (Drain3) every LOG_ANOMALY_EVERY_MIN minutes on hydra.log_patterns_hourly, keeps the findings for INCIDENTS / LOGS / the map, and serves the Settings card. | core, log_anomaly | checks, http_app, incidents, logs_api, server |
| `log_anomaly.py` | 380 | Hydra AIOps — unusual logs (a Hydra check, no AI): per device, compared with its own last days. | — | incidents, logs_api, settings_api, unusual |
| `logs_api.py` | 131 | LOGS tab: one row per machine (what is suspicious, when, how many) and the details of one machine. Read-only (hydra_ro); typed text only as query parameters. | core, log_anomaly, unusual | http_app |
| `zabbix_sync.py` | 283 | Zabbix stays the source of truth: a read-only sync (*.get with the hydra-read token) sends what the webhook missed (new, resolved, ACK / suppress changes), at start, on a timer, by a button or hydra zabbix sync. A new problem goes to hydra-intake (archive + AI rule); every other change straight into hydra.alert_events. | ai_queue, core, incidents, zabbix_events | checks, http_app, server, skills_api |
| `zabbix_events.py` | 90 | one Zabbix webhook message → one hydra.alert_events row, and the write to Vector. | core | zabbix_sync |
| `alert_notify.py` | 289 | the report and the email of a Zabbix alert, once its AI analysis is done. | core, notify | checks, http_app, incident_actions, light_mode, settings_api |
| `notify.py` | 365 | who is told about an analysed alert (runtime/notify/notify.conf: email rules by level, host group, host, days and hours; webhooks to other tools), the delivery log of every email and webhook, and the CSV export of the INTEGRATIONS tab. Read-only in the portal: the rules are edited on the server (hydra notify edit), webhook addresses are a Docker secret (hydra notify webhook add) because they often carry a token. | core | alert_notify, http_app |
| `users.py` | 288 | Local accounts (Settings → Users) in Authelia's users.yml: list, add with a one-time password, reset, disable, delete, roles, your own password. Only the part below the marker is written; every value is quoted. | core | http_app |
| `settings_api.py` | 237 | Settings that are only viewed here (values from .env, no passwords), the backup card, the ready Zabbix media type 'Hydra', and the skill editor card (Settings → Skills). | alert_notify, checks, core, incident_actions, incidents, log_anomaly, skills_api, skills_store | http_app |
| `loadtest_gate.py` | 100 | during a load test only a few alerts of each alarm kind reach the AI. | core | http_app |
| `llm_relay.py` | 148 | Cloud AI relay (TEST phase only): HolmesGPT → portal → a cloud LLM, with a brake on requests. | core | checks, http_app |
| `ai_report.py` | 225 | hydra ai report: a plain-text export of what the AI did — every analysis with its tools and answer. | ai_queue, core, host_history, light_mode | — |

## 3. HTTP routes

Every route of the portal (`http_app.py`). `/internal/*` need the HolmesGPT API key (hydra-intake, `hydra` commands);
Authelia also blocks them from browsers. Super-admin paths are checked by Authelia and again here.

| Method | Path | Answered by | What it does |
|---|---|---|---|
| GET | `/settings` | — | The old Settings address: redirects to the SETTINGS tab (/#settings), so old links still work. |
| GET | `/settings.html` | — | The old Settings address: redirects to the SETTINGS tab (/#settings), so old links still work. |
| GET | `/api/settings/skills` | `skills_admin_view()` | Settings → Skills: every skill with its state and rules (super admins). |
| GET | `/api/settings/anomaly` | `anomaly_admin_view()` | Settings → Unusual logs: current values, defaults, history, devices for the dry run (super admins). |
| GET | `/api/settings/skill` | — | One skill for the editor, its saved versions, or one version (super admins). |
| GET | `/api/settings/skill/versions` | — | One skill for the editor, its saved versions, or one version (super admins). |
| GET | `/api/settings/skill/version` | — | One skill for the editor, its saved versions, or one version (super admins). |
| GET | `/api/users` | `users_list()` | Settings → Users: the accounts and their roles (super admins). |
| GET | `/healthz` | — | Liveness check for Docker and diag: 'ok'. |
| GET | `/internal/ai` | — | The AI questions running and waiting (hydra ai; needs the HolmesGPT API key). |
| GET | `/internal/ask/status` | `_qs()`, `alert_ask_state()`, `read_secret()` | hydra-intake: is the alert it handed over finished? accepted \| done \| unknown (needs the HolmesGPT API key). After a portal restart an event is "unknown" here unless its AI report is already stored (then "done"). |
| GET | `/internal/llm/v1/models` | `read_secret()` | Cloud AI relay (test phase, AI_CLOUD=on): HolmesGPT's model calls go to the cloud through the request brake. |
| GET | `/api/incidents/search` | `_qs()`, `incident_report()`, `incidents_search()`, `logs_host()` | LOGS table and one machine's details, the 90-day incident search, a saved AI report. |
| GET | `/api/incident/report` | `_qs()`, `incident_report()`, `incidents_search()`, `logs_host()` | LOGS table and one machine's details, the 90-day incident search, a saved AI report. |
| GET | `/api/logs/hosts` | `_qs()`, `incident_report()`, `incidents_search()`, `logs_host()` | LOGS table and one machine's details, the 90-day incident search, a saved AI report. |
| GET | `/api/logs/host` | `_qs()`, `incident_report()`, `incidents_search()`, `logs_host()` | LOGS table and one machine's details, the 90-day incident search, a saved AI report. |
| GET | `/api/incident` | `incident_info()` | Details of one incident for the chat command 'inc' (state, times, AI state, inventory). |
| GET | `/api/incident/memory` | `memory_on()`, `similar_cases()`, `snapshot()` | Earlier cases of the same kind for an open incident, rated or not (the HYDRA · MEMORY card; no AI). |
| GET | `/api/incident/ai` | `_qs()`, `incident_ai_work()` | What the AI did for one incident: Hydra's stages, the model's steps and tools with times (AI timeline). |
| GET | `/api/settings` | `settings_view()` | Settings page: values from .env by group, webhook state, skills, backups (super admins). |
| GET | `/api/inventory` | `inventory_summary()` | Settings → Inventory: what is loaded, imports and their history (super admins). |
| GET | `/api/inventory/template.csv` | — | A CSV template for a device list (super admins). |
| GET | `/downloads/zabbix-hydra.yaml` | `zabbix_mediatype_yaml()` | The ready Zabbix media type 'Hydra' with this Hydra's URL and key (super admins). |
| GET | `/api/skills` | `list_skills()` | The skills the AI uses (the SKILLS panel of every chat). |
| GET | `/api/status` | `ask_queue_state()`, `is_admin()`, `is_superadmin()`, `snapshot()` | Everything the page shows: components, numbers, incidents with AI state and inventory, the user's role. |
| GET | `/api/integrations` | — | INTEGRATIONS tab: who is told about an alert (notify.conf), the webhooks (no addresses), the delivery log. |
| GET | `/api/export/incidents.csv` | `_qs()` | INTEGRATIONS → Export: incidents of the last N days with their AI analysis as CSV (read-only, hydra_ro). |
| POST | `/api/ask/stream` | — | A chat question to the AI, answered as a stream of steps and the answer (same Origin). |
| POST | `/api/rating` | — | Stars and a note for an AI analysis (same Origin). |
| POST | `/internal/ask` | — | hydra-intake's alert question to the AI through the shared queue (needs the HolmesGPT API key). |
| POST | `/internal/ai/stop` | — | Stops every AI question (hydra ai stop, restart, update; needs the API key). |
| POST | `/internal/zabbix/sync` | `zabbix_sync()` | A sync with Zabbix now (hydra zabbix sync; needs the API key). |
| POST | `/internal/llm/v1/chat/completions` | `read_secret()` | Cloud AI relay (test phase, AI_CLOUD=on): HolmesGPT's model calls go to the cloud through the request brake. |
| POST | `/api/users` | — | Settings → Users actions (super admins) and changing your own password. |
| POST | `/api/me/password` | — | Settings → Users actions (super admins) and changing your own password. |
| POST | `/api/inventory/upload` | — | Settings → Inventory: upload or remove an import (super admins, same Origin). |
| POST | `/api/inventory/remove` | — | Settings → Inventory: upload or remove an import (super admins, same Origin). |
| POST | `/api/settings/anomaly` | `anomaly_admin_post()`, `is_superadmin()` | Settings → Unusual logs: save, defaults, check now, dry run (super admins, same Origin). |
| POST | `/api/settings/skills` | `is_superadmin()`, `skills_admin_post()` | Settings → Skills actions: save, new, on/off, delete, versions, test (super admins, same Origin). |
| POST | `/api/ai/reanalyze` | — | Incident buttons: Re-analyze, Stop analysis, Dismiss (same Origin; Dismiss for admins). |
| POST | `/api/ai/stop` | — | Incident buttons: Re-analyze, Stop analysis, Dismiss (same Origin; Dismiss for admins). |
| POST | `/api/incident/dismiss` | — | Incident buttons: Re-analyze, Stop analysis, Dismiss (same Origin; Dismiss for admins). |
| POST | `/api/zabbix/sync` | `zabbix_sync()` | The SYNC WITH ZABBIX button (same Origin). |

## 4. Portal functions, file by file

Each table: the function (or class / method), what it does, and which other files use it.

### `server.py`

Hydra AIOps portal: starts the background loops and the HTTP server (the code is in the files next to this one).

| Name | What it does | Used in |
|---|---|---|
| `main` | Starts the background loops (status, Zabbix sync, inventory, skills, unusual logs, vectors) and the HTTP server. | zabbix_sync, notify, ai_report |

### `http_app.py`

The HTTP handler: the route tables (GET_ROUTES / POST_ROUTES), role checks (super admin, admin), the Origin check on every POST from the page, the API key for /internal/*, static files and the security headers.

| Name | What it does | Used in |
|---|---|---|
| `alert_ask_state` | accepted \| done \| unknown for hydra-intake. Not seen since this portal started, but its AI report was stored in the last day = done (the analysis finished before a restart), so intake does not ask a second time. | — |
| `_tracked` | The background work of an accepted alert; whatever happens, the event is "done" for hydra-intake afterwards (the report and the email, or the FAILED email, were sent by fn). | — |
| `Handler` | The portal's HTTP handler: route tables, role and Origin checks, static files, security headers. | server |
| `Handler.log_message` | Access log: only answers with an error (4xx, 5xx). | — |
| `Handler._send` | Sends an answer with the security headers (CSP and others) on every response. | — |
| `Handler.do_HEAD` | HEAD = GET without the body. | — |
| `Handler._path` | Request path exactly as Authelia sees it: urlsplit keeps ';…' in the path (urlparse would cut it off and open a way around the access rules), and '//x' is not treated as a host name. | — |
| `Handler._direct_refused` | Every request except /healthz and /internal/* (those carry their own API key) must come through Traefik (X-Hydra-Proxy): a container that reaches portal:8080 directly gets 403 (audit P1-04). | — |
| `Handler.do_GET` | GET: through Traefik only, the super-admin check, then the route table, then static files, else 404. | — |
| `Handler._get_settings` | The old Settings address: redirects to the SETTINGS tab (/#settings), so old links still work. | — |
| `Handler._get_api_settings_skills` | Settings → Skills: every skill with its state and rules (super admins). | — |
| `Handler._get_api_settings_anomaly` | Settings → Unusual logs: current values, defaults, history, devices for the dry run (super admins). | — |
| `Handler._get_api_settings_skill` | One skill for the editor, its saved versions, or one version (super admins). | — |
| `Handler._get_api_users` | Settings → Users: the accounts and their roles (super admins). | — |
| `Handler._get_healthz` | Liveness check for Docker and diag: 'ok'. | — |
| `Handler._get_internal_ask_status` | hydra-intake: is the alert it handed over finished? accepted \| done \| unknown (needs the HolmesGPT API key). After a portal restart an event is "unknown" here unless its AI report is already stored (then "done"). | — |
| `Handler._get_internal_ai` | The AI questions running and waiting (hydra ai; needs the HolmesGPT API key). | — |
| `Handler._get_api_logs` | LOGS table and one machine's details, the 90-day incident search, a saved AI report. | — |
| `Handler._get_api_incident_ai` | What the AI did for one incident: Hydra's stages, the model's steps and tools with times (AI timeline). | — |
| `Handler._get_api_incident` | Details of one incident for the chat command 'inc' (state, times, AI state, inventory). | — |
| `Handler._get_api_incident_memory` | Earlier cases of the same kind for an open incident, rated or not (the HYDRA · MEMORY card; no AI). | — |
| `Handler._get_api_settings` | Settings page: values from .env by group, webhook state, skills, backups (super admins). | — |
| `Handler._get_api_inventory` | Settings → Inventory: what is loaded, imports and their history (super admins). | — |
| `Handler._get_api_inventory_template_csv` | A CSV template for a device list (super admins). | — |
| `Handler._get_api_integrations` | INTEGRATIONS tab: who is told about an alert (notify.conf), the webhooks (no addresses), the delivery log. | — |
| `Handler._get_api_export_incidents_csv` | INTEGRATIONS → Export: incidents of the last N days with their AI analysis as CSV (read-only, hydra_ro). | — |
| `Handler._get_downloads_zabbix_hydra_yaml` | The ready Zabbix media type 'Hydra' with this Hydra's URL and key (super admins). | — |
| `Handler._get_api_skills` | The skills the AI uses (the SKILLS panel of every chat). | — |
| `Handler._get_api_status` | Everything the page shows: components, numbers, incidents with AI state and inventory, the user's role. | — |
| `Handler._json` | Sends a JSON answer. | — |
| `Handler._same_origin` | CSRF protection: POST only from the portal's own page. | — |
| `Handler._read_ask` | Shared checks for /api/ask/stream; None = the answer was already sent. | — |
| `Handler.do_POST` | POST: through Traefik only, the route table (each route checks its own role and Origin), else 405. | — |
| `Handler._post_api_ask_stream` | A chat question to the AI, answered as a stream of steps and the answer (same Origin). | — |
| `Handler._post_api_rating` | Stars and a note for an AI analysis (same Origin). | — |
| `Handler._post_internal_ask` | hydra-intake's alert question to the AI through the shared queue (needs the HolmesGPT API key). | — |
| `Handler._post_internal_ai_stop` | Stops every AI question (hydra ai stop, restart, update; needs the API key). | — |
| `Handler._post_internal_zabbix_sync` | A sync with Zabbix now (hydra zabbix sync; needs the API key). | — |
| `Handler._post_api_users` | Settings → Users actions (super admins) and changing your own password. | — |
| `Handler._post_api_inventory_upload` | Settings → Inventory: upload or remove an import (super admins, same Origin). | — |
| `Handler._post_api_settings_anomaly` | Settings → Unusual logs: save, defaults, check now, dry run (super admins, same Origin). | — |
| `Handler._post_api_settings_skills` | Settings → Skills actions: save, new, on/off, delete, versions, test (super admins, same Origin). | — |
| `Handler._post_api_ai_reanalyze` | Incident buttons: Re-analyze, Stop analysis, Dismiss (same Origin; Dismiss for admins). | — |
| `Handler._post_api_zabbix_sync` | The SYNC WITH ZABBIX button (same Origin). | — |
| `Handler._read_json` | Body as a JSON object; None = an error answer was already sent. | — |
| `Handler._internal_ask` | hydra-intake -> HolmesGPT (same queue as the chat). Needs the HolmesGPT API key. | — |
| `Handler._inventory_post` | Settings → Inventory upload / remove (super admins, same Origin, size limit). | — |
| `Handler._users_post` | Settings → Users actions (super admins) and changing your own password. | — |
| `Handler._incident_action` | Buttons and chat commands on one incident. Dismiss: administrators only. | — |
| `Handler._internal_llm` | Cloud AI relay (test phase, AI_CLOUD=on): HolmesGPT's model calls go to the cloud through the request brake. | — |
| `Handler._api_key_ok` | Internal calls (hydra-intake, CLI): the HolmesGPT API key; sends 401 itself. | — |
| `Handler._internal_ai` | CLI (hydra ai / restart / update): list the AI investigations, or stop them all. | — |
| `Handler._rating` | Stars and a note for an AI analysis (same Origin; host and alert name from the portal's own list). | — |
| `Handler._ask_stream` | NDJSON: one JSON object per line (queue, tool_start, tool_end, thought, info, done, error). | — |
| `Handler._method_not_allowed` | PUT, DELETE, PATCH: not used by the portal → 405. | — |

### `core.py`

Shared base of the portal: settings from the environment, Docker secrets, TLS with the internal CAs, HTTP/TCP probes, ClickHouse queries (always with {name:Type} parameters), user roles from Authelia's headers, and the status round (read it through snapshot(), never keep a copy).

| Name | What it does | Used in |
|---|---|---|
| `_env_bool` | A true/false setting from the environment; anything but 'false' counts as true. | checks, zabbix_sync |
| `read_secret` | Reads a Docker secret; empty string if it does not exist. | http_app, checks, incident_actions, ai_queue, memory, inventory_api, zabbix_sync, zabbix_events, alert_notify, notify, settings_api, llm_relay, ai_report |
| `build_ssl_context` | TLS context: the system CAs plus the internal CAs from certs/trusted/; verify=False only when a setting asks for it. | notify, llm_relay |
| `http_probe` | Returns (success, http_code, latency_ms, body). ClickHouse answers can be large (up to 50 incidents per level x 6000 characters of AI analysis), so callers pass a bigger max_bytes. | checks, incidents |
| `tcp_probe` | Can a TCP connection to host:port be opened? (reachable, milliseconds). | checks |
| `result` | The state of one component as /api/status reports it: ok \| warn \| down \| disabled, a short detail, the latency. | http_app, checks, holmes, light_mode, host_history, inventory_api, alert_notify |
| `ch_scheme` | http or https to ClickHouse (CLICKHOUSE_SECURE). | checks, incident_actions, memory, inventory_api |
| `snapshot` | The latest status round (components, numbers, open incidents). | http_app, incidents, inventory_api, settings_api |
| `_short` | Any value as text, cut to `limit` characters (for logs and the AI step details). | holmes, inventory |
| `ch_insert_portal` | INSERT rows (JSONEachRow) with the portal's write account hydra_rating (insert only, few tables). | memory |
| `from_proxy` | Did the request come through Traefik? Traefik adds X-Hydra-Proxy (the Docker secret proxy_key) on the portal route, after Authelia; another container that calls portal:8080 directly cannot know it, so it cannot fake Remote-User / Remote-Groups either (audit P1-04). No proxy_key (tests, a manual run) = not checked. | http_app |
| `_groups` | Authelia (through Traefik) sends the user's groups; the client cannot fake them. | — |
| `is_superadmin` | Super admins: Settings and the Users page. | http_app |
| `is_admin` | Administrators (Dismiss …); a super admin is also an administrator. | http_app |
| `_ch_query` | SELECT as hydra_ro. Values typed by people go ONLY through params ({name:Type} in the SQL, sent as param_<name>), never into the SQL text. | http_app, incidents, incident_actions, host_history, memory, inventory_api, unusual, logs_api, zabbix_sync, notify, ai_report |
| `_utc` | lastReceived as the media type sends it (YYYY.MM.DD HH:MM:SS); Hydra stores UTC. | zabbix_sync |

### `checks.py`

Component checks and the status round every REFRESH_SECONDS: what /api/status answers (map, tiles, PIPELINE cards, incidents). Checks change nothing; checks of other servers run at most once a minute.

| Name | What it does | Used in |
|---|---|---|
| `probe_zabbix` | Zabbix API reachable? (apiinfo.version, no token needed). | — |
| `probe_http_service` | A service answers on its HTTP address with one of the expected codes. | — |
| `probe_intake` | hydra-intake answers and its queue: alerts waiting for Vector or for the AI (the portal). | — |
| `probe_vllm` | The AI server answers /v1/models and has the configured model loaded. | — |
| `probe_cloud_ai` | Cloud AI (AI_CLOUD=on, test phase only): the cloud answers /models with the key. Always a warning: alerts, Zabbix data and logs that the AI reads leave the data center. | — |
| `probe_netbox` | NetBox answers: the external one by its API, the local container by its login page. | — |
| `probe_tcp_service` | A service accepts TCP connections (for services without an HTTP health page). | — |
| `probe_siem` | The optional SIEM endpoint accepts connections (Vector keeps the logs in its buffer when not). | — |
| `probe_ldap` | Active Directory reachable on its LDAP / LDAPS port. | — |
| `probe_clickhouse` | ClickHouse answers and hydra_ro can read: the live numbers and the open incidents in one round. | — |
| `tool_urls` | Web addresses of the tools for the PIPELINE cards and the map (only those installed). | — |
| `_every_minute` | Wraps a check of ANOTHER server so it runs at most once a minute while it is ok. | — |
| `incidents_error` | Why Hydra cannot see the incidents now ('' when it can) — shown at the top of INCIDENTS. | — |
| `collect` | One status round: every component check in parallel, numbers, incidents, AI queue, sync and Drain3 state. | — |
| `refresher` | Background loop: a status round every REFRESH_SECONDS, then stop analyses of alerts closed in Zabbix. | server |

### `incidents.py`

Open incidents: the last state of each Zabbix event in hydra.alert_events (however old), with the saved AI analysis, counts per Zabbix level, silent log sources (Log Source Alert), the 90-day search and saved reports.

| Name | What it does | Used in |
|---|---|---|
| `_incident_sql` | The incidents query, with or without the ACK columns and the Dismiss filter (older schemas). | — |
| `_ch_rows` | Runs an incidents query as hydra_ro; on an older schema it retries without the missing columns. None = failed. | — |
| `_silent_minutes` | After how many minutes a regular log source counts as silent (SILENT_LOG_MINUTES, 0 = off). | settings_api |
| `fetch_silent_sources` | Devices that used to send logs and went silent → Log Source Alert cards in INCIDENTS. | — |
| `fetch_incidents` | The open incidents (last state of each Zabbix event, however old) with their analysis, counts per level, silent sources. | checks |
| `incidents_search` | Open, resolved and closed incidents of the last 90 days (hydra.alert_events) + whether an AI report exists. | http_app |
| `_resolved_minutes` | How long a problem Zabbix resolved stays visible in INCIDENTS (RESOLVED_SHOW_MINUTES, 0-1440, default 60). | checks |
| `recently_resolved` | Problems Zabbix resolved in the last RESOLVED_SHOW_MINUTES, newest first, in the archive row format (INCIDENTS shows them under the open ones, greyed, with the saved AI report). [] when off or unreadable. | checks |
| `incident_report` | The saved AI analysis of one event (archive search in INCIDENTS). | http_app |

### `incident_actions.py`

Manual actions on an incident: Re-analyze (the same question as hydra-intake's), Stop, Dismiss (Hydra only; Zabbix is not changed), and the details the chat commands inc / an show.

| Name | What it does | Used in |
|---|---|---|
| `_Blank` | Values for the question; a placeholder with no value becomes empty. | — |
| `alert_prompt` | The SAME question hydra-intake asks (config/intake/alert_question.txt, one source), filled in for this event. | — |
| `incident_details` | The last known state of one Zabbix event from hydra.alert_events (name, host, IP, trigger, level, times). | settings_api |
| `_archive_report` | A manual analysis goes to hydra.ai_reports like every other report (Vector, internal port, password). | — |
| `reanalyze` | Re-analyze: the same question as hydra-intake's, put into the AI queue; the answer is archived. | http_app, settings_api |
| `stop_event` | Stops the running or waiting analysis of one event. | http_app |
| `dismiss` | Hides an incident in Hydra (who, why, when in hydra.incident_dismissals); Zabbix is not changed. | http_app |
| `incident_ai_work` | What the AI did for one event (the AI timeline on the incident card and in the archive): the stages Hydra prepared, every model step and tool with its time, the sources, the model, how long. From the portal's memory when it has this analysis (with times), else from the saved report (tools only). | http_app |
| `incident_info` | Everything Hydra knows about one Zabbix event (chat command "inc"). | http_app |
| `ask_queue_state` | AI queue in short: slots, running, waiting, the oldest running (for /api/status). | http_app |
| `list_skills` | Skills the AI uses (runtime/skills/active; the standard folder until the editor has run). | http_app, settings_api |

### `ai_queue.py`

The AI queue: every HolmesGPT question (chat, Zabbix alert, test, Re-analyze) waits here for one of HOLMES_MAX_PARALLEL slots; it can always be stopped; the outcome per Zabbix event is remembered.

| Name | What it does | Used in |
|---|---|---|
| `_max_run_s` | Hard limit for ONE investigation (AI_MAX_RUN_MINUTES, default 30): after it the portal stops it, so a stuck question never keeps the model busy for hours. | — |
| `alert_behavior` | Automatic / manual alert analyses: AI_ALERT_MODE fast (no planning phase: fewer, shorter steps) or deep. Default: fast on a local CPU model, deep otherwise. | http_app, incident_actions |
| `_holmes_parallel` | How many portal questions may run at once. A local CPU model does one at a time (OLLAMA_NUM_PARALLEL), so the portal keeps the others in a queue and shows it clearly. | — |
| `PrioritySlots` | HolmesGPT slots handed out by priority, then in arrival order (not "whoever wakes first"). | — |
| `PrioritySlots.ticket` | A place in the line for this priority (lower = sooner). | — |
| `PrioritySlots.acquire` | True = this ticket got a slot (it is the first in line and a slot is free). | — |
| `PrioritySlots.cancel` | The caller stopped waiting: it leaves the line. | — |
| `PrioritySlots.release` | Frees a slot; the first in line gets it. | — |
| `priority` | The place of a question in the AI queue (lower = sooner). | http_app, incident_actions |
| `new_ctl` | Control of one AI question: its HTTP response, 'client gone' / 'done' events, stop reason, start time. | http_app, incident_actions |
| `stop_ctl` | Stops one question: closing the stream makes HolmesGPT stop after its current step, and HolmesGPT closing its model request makes Ollama/vLLM stop generating. | http_app, incident_actions, holmes, zabbix_sync |
| `ask_register` | Puts a question into the AI queue (waiting) and returns its number. | http_app, holmes |
| `ask_running` | The question got a HolmesGPT slot: waiting → running. | http_app, holmes |
| `ask_finished` | The question left the queue; a stopped one is written to the portal log with who/why. | http_app, holmes |
| `watchdog` | Stops a question that runs longer than AI_MAX_RUN_MINUTES, or whose caller left. | http_app, incident_actions |
| `socket_closed` | True when the other side closed the connection (the caller timed out, test was stopped). | http_app |
| `_holmes_headers` | Headers for HolmesGPT, with its API key (secrets/holmes_api_key). | holmes |
| `ai_result` | Remembers how the last analysis of a Zabbix event ended (state, reason, AI log, how long, which host); the last 500 are kept. | incident_actions, holmes |
| `_pause_file` | The flag file of "hydra ai pause" (in the portal's data folder: no restart needed to pause or resume). | — |
| `ai_paused` | True while the AI is paused (hydra ai pause): new alerts are stored and shown, but not analysed. | http_app, checks |
| `paused_answer` | The answer for an alert that arrived while the AI was paused (stored, no email). | http_app |
| `ai_work` | How the last analysis of one event went, for the page's AI timeline: state, when, how long, and what Hydra prepared and the AI did (stages, steps). {} when the portal does not remember it. | incident_actions |
| `ai_results` | How the remembered analyses ended, newest first, without the AI logs (hydra ai report). | http_app |
| `verdict_of` | The LAST "Verdict:" line of the answer (the prompt asks for it as the last line). | incident_actions, holmes, ai_report |
| `behavior_for` | Fast = no planning phase (TodoWrite); deep = with planning. | holmes |
| `ClientGone` | The user stopped (STOP button or closed page). | http_app, holmes |
| `_shutdown_resp` | Stops reading the answer from another thread (the user clicked STOP). | http_app |
| `async_mark` | Remember where an accepted alert stands; finished ones are kept 6 h for intake to see. | http_app |
| `async_state` | accepted (in the queue or running) \| done \| unknown (not seen since the portal started). | http_app |

### `holmes.py`

Talking to HolmesGPT: Zabbix alerts (one analysis per host at a time, reused for ALERT_DEDUP_MINUTES), the SSE stream turned into short JSON lines for the chat, live progress, and plain-words reasons when an analysis fails.

| Name | What it does | Used in |
|---|---|---|
| `ai_list` | Every AI question now running or waiting, with its progress (hydra ai, /internal/ai). | http_app |
| `ai_stop_all` | Stops every running and waiting AI question (hydra ai stop, restart, update). | http_app |
| `with_ai_state` | The REAL AI status of each incident, never a guess: analyzing (running) \| queued (#n) \| finished \| nonconclusive \| failed \| stopped \| starting \| none. | http_app, incident_actions |
| `_alert_dedup_s` | How long one analysis per host is reused for the next alert of that host (ALERT_DEDUP_MINUTES). | — |
| `_holmes_collect` | One HolmesGPT investigation over the stream (so it CAN be stopped), answered as one JSON. | — |
| `_stopped_answer` | Closed/suppressed in Zabbix → a normal answer (no "AI analysis FAILED" email). | — |
| `no_answer` | True when HolmesGPT came back without any answer text (a small model that stopped or ran out of room). | http_app |
| `_group_s` | How long after the first alert the same alert on other hosts joins it (AI_GROUP_SECONDS; 0 = off). | — |
| `group_key` | The alert name without its numbers (interface, slot, values), lower case: what is 'the same alert'. | — |
| `group_join` | (joined, led): the leading analysis this alert waits for (another host, same alert, within AI_GROUP_SECONDS), or the new group this alert leads (it is analysed; finish it with group_done(led, …)). (None, None) = no grouping. The leader keeps its own group object, so a group replaced in _GROUPS (window over, a new storm of the same alert) is still finished for the alerts that wait on it. | http_app |
| `group_done` | The leading analysis ended: the alerts waiting on THIS group get its answer. | http_app |
| `group_answer` | Waits for the leading analysis of the group and returns it for this host, with a note. | http_app |
| `forget_alert` | Drops a remembered analysis (an empty one must not be reused for the next alert of the host). | http_app |
| `ask_for_alert` | One Zabbix alert → HolmesGPT through the queue: at most one analysis per host at a time, reused for ALERT_DEDUP_MINUTES. | http_app, incident_actions |
| `_sse_events` | Reads SSE (event:/data:) line by line and returns (name, data). | — |
| `ask_holmes_stream` | Question from the portal chat (history, Fast/Deep mode) → holmes_stream. | http_app |
| `_fmt_k` | 11200 → '11.2K' (context tokens in the progress line). | — |
| `_progress` | Flight recorder of one analysis: model step n, tools running or the model thinking, last activity, context use, and a short journal. One model step = the model answers (thinking), then calls tools. | — |
| `ai_progress` | Progress of a running analysis: model step n of AI_MAX_STEPS, what it does now, context used, last activity. | — |
| `diagnose` | Why an analysis did not finish, in plain words, from the flight recorder. | — |
| `_after_failure` | After a failed analysis: is the model still alive? The answer is added to the explanation. | — |
| `model_health` | Is the model alive? Only when it is free (one request at a time on CPU): a one-word question. | — |
| `holmes_stream` | HolmesGPT with stream=true; turns the events into short JSON lines. Always streaming: when the stream is closed (user, time limit, hydra ai stop) HolmesGPT stops after its current step, instead of finishing a long investigation nobody waits for. | — |

### `light_mode.py`

Light AI mode for tests (AI_LIGHT=on, "hydra ai light on"): a short alert question with the light skill.

| Name | What it does | Used in |
|---|---|---|
| `light_on` | True when the light AI mode is on (AI_LIGHT=on in .env, set by hydra ai light on). | http_app, checks, incident_actions, holmes, ai_report |
| `light_steps` | How many model calls an analysis may make in light mode (AI_LIGHT_STEPS, 1-10, default 3). | checks, holmes, ai_report |
| `_clean` | One line of an alert field: no line breaks (they would let the field change the question), cut. | unusual, log_anomaly |
| `light_skill` | The universal light skill: one Zabbix lookup, logs only if needed, then a short answer. | — |
| `light_question` | The short alert question (instead of the long one): the alert facts, the host's history (host_history.py, compact) and the light skill. | http_app, incident_actions |
| `mark` | Adds the 'light mode' note to the analysis, so a report never looks like a full one. | — |

### `host_history.py`

History of a host: what Hydra already saw on it, for every alert question (full and light mode).

| Name | What it does | Used in |
|---|---|---|
| `history_on` | Host history on? (HOST_HISTORY, default on). | — |
| `_hours` | How far back the history looks (HOST_HISTORY_HOURS, 1-168, default 24). | notify |
| `_ago` | '40 min ago', '6 h ago', '2 days ago'. | — |
| `_conclusion` | The first lines of an analysis as one short line (headings and Hydra notes left out). | memory |
| `facts` | What Hydra knows about this host before the analysis (empty dict when off, unknown or ClickHouse is down). | skills_api, skills_store, settings_api |
| `section` | The history as text for the AI question; compact = the light mode (at most 4 short lines). | — |
| `footer` | One line of facts Hydra adds to the report (repeat, flapping, others at the same time); '' when nothing. | — |
| `_th` | English ordinal suffix: 2nd, 3rd, 4th, 11th. | — |
| `add_footer` | The report with Hydra's history line at the end (once). | — |
| `stages` | What Hydra prepared before the AI started (the first part of the page's AI timeline). | — |

### `memory.py`

Ratings and the memory of earlier cases: stars and notes go to hydra.ai_ratings; for a new alert the earlier analyses of the same kind (and, with vectors, of a similar meaning) become hints for the AI — every analysis, rated or not; a rating only says how far to trust it (correct, wrong, not rated).

| Name | What it does | Used in |
|---|---|---|
| `save_rating` | Writes a rating into hydra.ai_ratings with the hydra_rating account (may ONLY INSERT into that table). | http_app |
| `memory_on` | Memory of earlier cases on? (AI_MEMORY). | http_app |
| `_conclusion` | The first lines of an analysis as one short line (headings and Hydra notes left out). | host_history |
| `_is_test` | A load test host (lt-*): its alerts get only test cases as memory, real alerts never get test cases. | — |
| `semantic_rows` | Earlier rated cases that MEAN the same (vectors), best first; [] when the model is not available. | — |
| `similar_cases` | Up to 3 confirmed, 2 wrong and 2 not rated earlier analyses: first the same kind of alert (same name, numbers ignored; same host first), then cases that mean the same (semantic memory, if the model is there). No rating is needed: a rating only tells the AI how far to trust a case. | http_app |
| `vectors_once` | Embeds up to 32 analyses that have no (current) vector, newest first. → how many were written. | — |
| `vector_loop` | Background loop: turns every saved analysis into a vector (semantic memory), again when it changes. | server |
| `memory_context` | Earlier cases as text for the AI question: confirmed ones as hints, wrong ones as a warning, not rated ones as an earlier conclusion to check. | — |
| `memory_for` | Memory section for one alert (never fails the analysis: an error gives no section). | http_app, incident_actions |

### `semantic.py`

Hydra AIOps — semantic memory: turns texts into vectors with a small embedding model.

| Name | What it does | Used in |
|---|---|---|
| `_env` | A setting from the environment, stripped. | — |
| `enabled` | Semantic memory on? (AI_MEMORY and AI_MEMORY_SEMANTIC on, and an embedding address known). | memory, skills_store |
| `url` | EMBED_URL, else the local Ollama when Hydra runs one, else nothing (semantic memory off). | core, checks, zabbix_sync, notify |
| `model` | The embedding model (EMBED_MODEL, default nomic-embed-text). | checks, memory |
| `min_similarity` | Lowest similarity for a case to count as similar (AI_MEMORY_MIN_SIMILARITY, default 0.72). | memory |
| `_prefix` | The task prefix nomic-embed-text expects (search_document / search_query); none for other models. | — |
| `case_text` | What a rated case is remembered as (the conclusion and the engineer's note carry the meaning). | memory |
| `query_text` | What a new alert looks like before any analysis. | memory |
| `embed` | Vectors for texts, or None (server down, model missing). Never raises. | memory |
| `status` | State of the embedding client for the portal (on, address, model, last result). | http_app, core, holmes, zabbix_sync, zabbix_events, notify, llm_relay |

### `skills_api.py`

Rule-based skill choice: facts about an alert (Zabbix host groups, templates, tags, alert name, inventory) matched with the skill rules; the editor's files are turned into the active folder HolmesGPT reads.

| Name | What it does | Used in |
|---|---|---|
| `_zbx_host_facts` | Host groups, templates and tags of a Zabbix host (read-only API, cached 5 min) for the skill rules. | — |
| `alert_facts` | Everything the skill rules can match on. Never raises: missing data = fewer facts. | http_app, incident_actions, alert_notify, settings_api |
| `skill_hint` | → (text for the AI question, [{name, reasons}] for the editor test). | http_app, incident_actions, settings_api |
| `skills_loop` | Keep runtime/skills/active in step with the standard skills (hydra update) and the editor. | server |

### `skills_store.py`

Hydra AIOps — skill editor storage (Settings → Skills, super admins).

| Name | What it does | Used in |
|---|---|---|
| `SkillError` | Shown to the user as is. | http_app, settings_api |
| `holmes_name` | HolmesGPT normalizes names: lower case, '_' and spaces → '-'. | skills_api |
| `split_skill` | SKILL.md → ({name, description}, body). Tolerant: no YAML library needed. | — |
| `make_skill` | SKILL.md text from a name, a description and the body (the header HolmesGPT reads). | — |
| `_norm_list` | A rule value as a clean list of words (comma-separated text or a list; at most 30). | — |
| `clean_rules` | Rules with only the known fields and clean values. | — |
| `_pattern_hits` | Case-insensitive: '*' and '?' as wildcards over the whole value, otherwise the pattern as WHOLE WORDS anywhere in the value ('UPS' does not hit 'Backups', 'ping' not 'Swapping'). | — |
| `match_rules` | → reasons (empty = no match). A skill matches when ANY pattern of ANY field hits. | settings_api |
| `SkillStore` | Skills: the standard ones (git, read-only) plus edits and new ones (runtime/skills, with versions); builds the active folder HolmesGPT reads. | skills_api |
| `SkillStore.writable` | Can the editor save? (runtime/skills is writable). | — |
| `SkillStore._write` | Writes a file atomically. | — |
| `SkillStore._read` | Reads a file ('' when missing). | — |
| `SkillStore._names` | Skill folders (with a SKILL.md) under a base folder. | — |
| `SkillStore.default_rules` | config/holmes/skills/rules.default.json — rules shipped with the standard skills. | — |
| `SkillStore._raw_state` | The editor state file (on/off, rules, deleted standard skills). | — |
| `SkillStore.state` | state.json with the default rules filled in where you have not set your own (an empty set saved in the editor means 'no rules' and is kept). | — |
| `SkillStore._save_state` | Saves the editor state. | — |
| `SkillStore._edit_state` | The editor state, for a change. | — |
| `SkillStore._source` | Path of the SKILL.md in use: the user copy wins over the standard one. | — |
| `SkillStore.sync_active` | Rebuild runtime/skills/active when something changed. → True if files changed. | — |
| `SkillStore.list` | Every skill with origin (standard / edited / yours), on/off, rules and size. | — |
| `SkillStore.get` | One skill for the editor: description, body, rules, origin. | — |
| `SkillStore.template` | The body of a new skill (HolmesGPT skill structure). | — |
| `SkillStore._check_name` | A skill name is lower case letters, digits and _ (no paths). | — |
| `SkillStore._version` | Keeps a version of a skill before a change (the last KEEP_VERSIONS). | — |
| `SkillStore.save` | Saves an edited or a new skill (checked: name, size, structure). | — |
| `SkillStore.set_enabled` | Turns a skill on or off. | — |
| `SkillStore.delete` | User skill → deleted; edited standard skill → back to the standard text. Versions stay. | — |
| `SkillStore.version_list` | Saved versions of a skill, newest first. | — |
| `SkillStore.version_get` | One saved version of a skill. | — |
| `SkillStore.restore` | Brings a saved version back (the current one is kept as a version too). | — |
| `SkillStore.matching` | Skills that are on and whose rules match the alert → [(name, reasons)]. | — |

### `inventory_api.py`

Inventory pipeline stage: RVTools exports and device lists (Settings → Inventory) stored in ClickHouse, kept in memory as an index, added to the incident cards and to every AI question about an alert.

| Name | What it does | Used in |
|---|---|---|
| `_ch_insert` | INSERT … FORMAT JSONEachRow with the portal's INSERT-only account. '' = OK, else the error. | — |
| `inventory_load` | Latest import per scope from ClickHouse into memory (start, every 10 min, after an import). | — |
| `inventory_loop` | Background loop: reloads the inventory from ClickHouse every INVENTORY_RELOAD_S. | server |
| `inventory_index` | The inventory in memory (an index by host name and IP). | http_app, incident_actions, memory, skills_api |
| `inventory_import` | Imports an uploaded RVTools export or device list into ClickHouse and reloads the index. | http_app |
| `inventory_remove` | Removes one import from the current inventory (its history stays in ClickHouse). | http_app |
| `inventory_summary` | Settings → Inventory: counts, imports, history, limits. | http_app |
| `probe_inventory` | The INVENTORY block on the map: what is loaded and how old the oldest import is. | checks |
| `inventory_context` | The 'Inventory' section added to an AI question: where the host runs, neighbours with open alerts. | http_app, incident_actions |
| `with_inventory` | Adds the inventory line ('Runs on …') to each incident card. | http_app |

### `inventory.py`

Hydra AIOps — inventory (a pipeline stage between the alert and the AI).

| Name | What it does | Used in |
|---|---|---|
| `InventoryError` | A file Hydra cannot use; the message is shown to the user. | inventory_api |
| `_norm` | Header name for matching: lower case, letters and digits only. | — |
| `_local` | XML tag without its namespace. | — |
| `_xml_open` | Opens an XML file inside the .xlsx; refuses DOCTYPE / ENTITY (no entity attacks). | — |
| `_cell_index` | Excel cell reference → column index (B7 → 1). | — |
| `Xlsx` | A minimal .xlsx reader (zip + XML, standard library only): sheet names and rows, streamed, with size limits. | — |
| `Xlsx.names` | Sheet names of the workbook. | — |
| `Xlsx.rows` | Rows of one sheet as lists of text, read row by row (shared strings resolved). | — |
| `_csv_rows` | Rows of a CSV file; the encoding (UTF-8, cp1250, Latin-1) and the separator are detected. | — |
| `Table` | Rows of one sheet with columns found by (normalized) header names. | — |
| `Table.col` | Index of the first column whose header is one of these names (-1 = none). | — |
| `_get` | One cell of a row as stripped text ('' when the column is missing). | — |
| `_int` | A number from a cell ('1,024 MB' → 1024); 0 when there is none. | llm_relay |
| `_split_list` | 'a, b; c' → ['a', 'b', 'c']. | — |
| `_ipv4s` | Only the IPv4 addresses of a list. | — |
| `_date` | A date from a cell (Excel serial number or a common text format) as YYYY-MM-DD. | — |
| `_empty` | An empty inventory record of one kind. | — |
| `_parse_rvtools` | RVTools export → VMs, ESXi hosts and datastores with IPs, snapshots, VMware Tools, where they run. | — |
| `_header_row` | Which of the first rows is the header (the one with a device-name column). | — |
| `_parse_devices` | Any device list (Excel or CSV with a header row) → device records. | — |
| `_stem` | File name without folder and extension (part of the import scope). | — |
| `parse` | → {scope, source, records, warnings}. Raises InventoryError with a readable message. | http_app, core, checks, incidents, incident_actions, memory, inventory_api, logs_api, notify |
| `_short` | Host name without the domain (an IP stays as it is), for matching. | holmes |
| `Index` | The inventory in memory: find a host by name or IP, the card line and the AI context. | inventory_api |
| `Index.counts` | How many VMs, ESXi hosts, datastores and devices are loaded. | — |
| `Index.find` | The record of a host, by name (with or without domain) or by IP. | — |
| `Index._ds_text` | A datastore with its free space, for the AI context. | — |
| `Index.card_line` | One short line for the incident card: what the host is and where it runs. | — |
| `Index.context` | Markdown block added to the AI question. Short: the local model reads every word. | — |

### `unusual.py`

Unusual logs in the portal: runs the check of log_anomaly.py (Drain3) every LOG_ANOMALY_EVERY_MIN minutes on hydra.log_patterns_hourly, keeps the findings for INCIDENTS / LOGS / the map, and serves the Settings card.

| Name | What it does | Used in |
|---|---|---|
| `anomaly_summary` | For /api/status (PIPELINE block Drain3) and Settings. | checks |
| `anomaly_findings` | The findings of the last unusual-log check. | incidents, logs_api |
| `anomaly_loop` | Background loop: the unusual-log check every LOG_ANOMALY_EVERY_MIN minutes (or at once on 'Check now'). | server |
| `anomaly_admin_view` | Settings → Unusual logs: current values, defaults, who changed what, devices for the dry run. | http_app |
| `anomaly_admin_post` | Settings → Unusual logs actions: save, back to defaults, check now, dry run on a device. | http_app |

### `log_anomaly.py`

Hydra AIOps — unusual logs (a Hydra check, no AI): per device, compared with its own last days.

| Name | What it does | Used in |
|---|---|---|
| `_store_path` | Where the Settings card saves its values (runtime/portal/log_anomaly.json). | — |
| `_clean` | A value in its kind and range, or ValueError with a plain reason. | light_mode, unusual |
| `env_defaults` | The values from .env (LOG_ANOMALY_*), checked and limited — the defaults of the Settings card. | unusual |
| `stored` | What the Settings card saved (values, who, when, history); {} when nothing. | unusual |
| `settings` | Defaults from .env, overridden by what was saved in Settings. | unusual, settings_api |
| `_write` | Saves the Settings card values atomically (temp file, then rename). | skills_store |
| `save` | Keeps only the values that differ from the .env defaults (so a later .env change still works). | skills_store, unusual, settings_api |
| `reset` | Back to the defaults from .env (kept in the history). | unusual |
| `_kind_of` | new (never before), surge (far more than usual) or stop (a regular record went missing). | — |
| `_drain` | A Drain3 template miner with the current similarity setting. | logs_api |
| `detect` | One run. Returns {"at", "findings": [...], "error"}; never raises. | unusual |
| `short` | Text cut to n characters with '…'. | checks, unusual |
| `as_incident` | A finding as an INCIDENTS card (kind "logx": a Hydra check, like a silent log source). | incidents |
| `preview_hosts` | Devices with logs in the last day (for the dry run list). | unusual |
| `preview` | Dry run on one device: its last 24 h of records grouped by Drain3 with a chosen similarity. | unusual |

### `logs_api.py`

LOGS tab: one row per machine (what is suspicious, when, how many) and the details of one machine. Read-only (hydra_ro); typed text only as query parameters.

| Name | What it does | Used in |
|---|---|---|
| `_qs` | Query string of a request as a dict (first value of each name). | http_app |
| `logs_hosts` | LOGS tab: one entry per machine — records (kinds), lines, errors, warnings in the last hour; silent ones. | http_app |
| `logs_host` | Quick summary of one machine (no AI): totals and the top records, problems first. | http_app |
| `merge_records` | Drain3: records that differ only in a word (disk sda0/sda1, user, interface) become one record. | — |

### `zabbix_sync.py`

Zabbix stays the source of truth: a read-only sync (*.get with the hydra-read token) sends what the webhook missed (new, resolved, ACK / suppress changes), at start, on a timer, by a button or hydra zabbix sync. A new problem goes to hydra-intake (archive + AI rule); every other change straight into hydra.alert_events.

| Name | What it does | Used in |
|---|---|---|
| `_sync_minutes` | How often the portal syncs with Zabbix (ZABBIX_SYNC_MINUTES, 0 = only by hand). | checks |
| `_sync_min_severity` | Lowest Zabbix level that is synced — keep it the same as the Zabbix action (default Warning). | — |
| `zbx_api` | One read-only Zabbix API call (*.get) with the hydra-read token. | skills_api |
| `hydra_alert_states` | Last known state per Zabbix event in Hydra (8 days): status and ack. | — |
| `_intake_send` | Sends one alert event to hydra-intake, as the Zabbix webhook would have. | — |
| `_deliver` | A NEW problem goes to hydra-intake (it archives it and applies the AI rule); every other state straight into INCIDENTS (Vector). When hydra-intake does not answer, the new problem is still written into INCIDENTS here (only its AI analysis waits for the next message). | — |
| `_event_details` | Name, trigger, host, IP and tags of Zabbix events (read-only). | — |
| `_sync_payload` | The webhook message for a problem found by the sync (new, resolved, ACK or suppress changed). | — |
| `zabbix_sync` | One sync with Zabbix (start, timer, button, hydra zabbix sync); never two at once, the button at most every 30 s. | http_app |
| `_zabbix_sync` | Compares Zabbix's open problems with Hydra's and sends what the webhook missed. | — |
| `_not_visible` | Events whose host the read-only token cannot see (no permission on its host group). | — |
| `sync_loop` | Background loop: a sync at start, then every ZABBIX_SYNC_MINUTES. | server |
| `stop_closed_alerts` | AI analysis of a problem that was resolved, closed or suppressed in Zabbix meanwhile → stop it. | checks |

### `zabbix_events.py`

one Zabbix webhook message → one hydra.alert_events row, and the write to Vector.

| Name | What it does | Used in |
|---|---|---|
| `severity_class` | Zabbix level (number or name) → severity class (low, info, warning, high, critical). | — |
| `_environment` | The value of the Zabbix tag "environment" ({EVENT.TAGSJSON}), "unknown" when there is none. | — |
| `_event_time` | The media type's lastReceived ("2026.12.29 10:15:00", UTC) → "2026-12-29 10:15:00.000"; now when missing. | — |
| `alert_row` | One webhook message (as the Zabbix media type sends it) → its hydra.alert_events row. | zabbix_sync |
| `write_alert_rows` | Sends rows to Vector 8689 (→ hydra.alert_events), one request each (the source takes one JSON object per request); raises OSError when Vector does not take one. | zabbix_sync |

### `alert_notify.py`

the report and the email of a Zabbix alert, once its AI analysis is done.

| Name | What it does | Used in |
|---|---|---|
| `report_info` | Takes the hydra_r_* fields out of the question (they must not reach HolmesGPT). | http_app |
| `recipients` | Who gets the email: MAIL_TO, or LOADTEST_EMAIL only for a load test host (empty = nobody). | — |
| `archive` | The report into hydra.ai_reports. | — |
| `_model` | The model that answered (the cloud model while the test-phase cloud AI is on). | — |
| `plain` | The analysis (Markdown) as plain email text: headings in capitals, no _ * ` marks, bullets kept. | — |
| `message` | Subject and text of the email (result None = the analysis failed). | — |
| `standby_copy` | The last copy the standby server fetched (standby.sh serve writes runtime/backup/standby.json); {} = no standby. "stale": no good copy for twice STANDBY_SYNC_MINUTES (the standby would start with old data). | settings_api |
| `standby_watch` | One email to MAIL_TO when the standby copy goes stale, one when it is current again (called every round). | checks |
| `header_text` | A text safe for a mail header: every control and line-separator character becomes one space. | — |
| `prompt_text` | One alert field as safe data for the AI question. | light_mode |
| `prompt_fields` | Every field the alert question uses, cleaned by prompt_text with its own limit. | incident_actions |
| `send_email` | One email with Hydra's SMTP settings; nothing when SMTP is not set up. | — |
| `retry_minutes` | EMAIL_RETRY_MINUTES (default "1,5,15"): the waits before each new try after an SMTP failure; "" = no retry. | — |
| `send_retrying` | Sends now; when the SMTP server fails, tries again after EMAIL_RETRY_MINUTES in the background (an SMTP outage no longer loses the email; audit P5-07). on_result(ok, detail) is called after every try. A message the mail library refuses (ValueError) is not tried again. True = sent on the first try. | — |
| `finish` | After the analysis: archive + email (or the FAILED email). Never raises: problems go to the portal log. | http_app |
| `host_groups` | The alert host's Zabbix host groups for the group= rules (read-only API, cached); [] when Zabbix is away. | — |

### `notify.py`

who is told about an analysed alert (runtime/notify/notify.conf: email rules by level, host group, host, days and hours; webhooks to other tools), the delivery log of every email and webhook, and the CSV export of the INTEGRATIONS tab. Read-only in the portal: the rules are edited on the server (hydra notify edit), webhook addresses are a Docker secret (hydra notify webhook add) because they often carry a token.

| Name | What it does | Used in |
|---|---|---|
| `conf_path` | The rules file (runtime/notify/notify.conf on the server, mounted read-only). | — |
| `log_path` | The delivery log (JSON lines in the portal's own data folder, newest at the end). | — |
| `level_of` | A Zabbix level name (any case) as a number; unknown = 0. | — |
| `_days` | mon-fri, sat,sun, mon,wed,fri → weekday numbers (Monday = 0); None = not understood. | — |
| `_hours` | 08-16 → (8, 16): from 08:00 up to 15:59; 22-06 runs over midnight. None = not understood. | host_history |
| `parse` | The rules file → rules and plain-words errors (a wrong line is left out, the others still count). | http_app, core, checks, incidents, incident_actions, memory, inventory_api, inventory, logs_api |
| `rules` | The rules, read again only when the file changed (hydra notify edit needs no restart). | skills_store |
| `webhooks` | Webhooks from the secret notify_webhooks: one per line, 'name url [text\|json]'. | — |
| `matches` | Does one rule cover this alert at this time (level, host, host group, day, hour)? | skills_api |
| `plan` | Who is told about one alert: the email addresses (MAIL_TO when no email rule matches) and the webhooks. | alert_notify |
| `log` | One line in the delivery log (no message text, no secrets); the log keeps about the last 10 000 lines. | ai_queue, holmes, alert_notify |
| `deliveries` | The newest deliveries first. | — |
| `chat_safe` | AI text for a chat or ticket tool (audit P3-15): a chat client loads images and link previews by itself, so an injected markdown image or link could carry data out in its address. Images are dropped, markdown links keep their words only, and a bare address stays only when it points to Hydra's own domain. | — |
| `post_webhook` | POST one alert to a webhook: format text = {"text": …} (Mattermost, Slack, Rocket.Chat, Teams incoming webhooks), json = every alert field and the analysis. (ok, short answer); never raises. | alert_notify |
| `_when` | Days and hours of a rule in short words: 'mon,tue,wed,thu,fri 08:00–16:00', or 'always'. | — |
| `view` | The INTEGRATIONS tab: rules with errors, webhooks (name and server only), the default addresses, the log. | http_app |
| `_cell` | A CSV cell that a spreadsheet will not run as a formula. | — |
| `export_csv` | Incidents of the last N days (1-90) with their newest AI analysis, as CSV (Excel opens it: UTF-8 with BOM). | http_app |
| `main` | hydra notify (in the portal container): check \| plan <level> <host> [group…] \| test <webhook>. | server, zabbix_sync, ai_report |

### `users.py`

Local accounts (Settings → Users) in Authelia's users.yml: list, add with a one-time password, reset, disable, delete, roles, your own password. Only the part below the marker is written; every value is quoted.

| Name | What it does | Used in |
|---|---|---|
| `sha512_crypt` | SHA-512 crypt ($6$) — the same as `openssl passwd -6` (install.sh) and Authelia "sha2crypt". | — |
| `sha512_check` | Does the password match its SHA-512 crypt hash (as Authelia stores it)? Constant-time compare. | — |
| `_q` | A YAML single-quoted value (' doubled), so a typed name can never become YAML structure. | — |
| `_unq` | Reads a quoted YAML value back. | — |
| `_parse_users` | The users.yml that install.sh and this portal write (a fixed, simple shape). | — |
| `_user_block` | One user as users.yml lines (every value quoted). | — |
| `users_local` | Local accounts mode (no Active Directory connected)? | http_app |
| `_read_users` | (text above the marker incl. the marker, built-in users, portal users). | — |
| `_write_users` | Writes users.yml in place (Authelia watches that file): the part above the marker unchanged, then the portal users. | — |
| `_role_groups` | The groups of a role: super admin = all three, admin = admins + users, user = users. | — |
| `_role_of` | The role of a user from its groups. | — |
| `users_list` | Settings → Users: built-in and portal accounts with role and state; in AD mode the groups only. | http_app |
| `users_action` | Settings → Users actions: add (one-time password), reset, disable / enable, delete, role (checked input). | http_app |
| `change_own_password` | Changes the signed-in user's own password (old password checked; local accounts). | http_app |

### `settings_api.py`

Settings that are only viewed here (values from .env, no passwords), the backup card, the ready Zabbix media type 'Hydra', and the skill editor card (Settings → Skills).

| Name | What it does | Used in |
|---|---|---|
| `webhook_url` | The address Zabbix sends alerts to (hydra-intake through Traefik; Zabbix IPs only). | — |
| `zabbix_mediatype_yaml` | The ready Zabbix media type 'Hydra' for this Hydra (URL and API key filled in, the webhook script). | http_app |
| `backup_status` | Status written by backup.sh (runtime/backup/status.json, no secrets). | — |
| `settings_view` | Settings page: the values from .env by group (no passwords), webhook state, skills, backups. | http_app |
| `skills_admin_view` | Settings → Skills: every skill with its state and rules, and incidents to test on. | http_app |
| `skills_admin_post` | Settings → Skills actions: save, new, on/off, delete, versions, restore, test rules or run the AI with a skill. | http_app |

### `loadtest_gate.py`

during a load test only a few alerts of each alarm kind reach the AI.

| Name | What it does | Used in |
|---|---|---|
| `_limit` | A whole-number setting from .env (never negative). | — |
| `is_loadtest` | Is this alert from a load test host (Zabbix tag environment=loadtest)? | http_app |
| `alarm_kind` | The kind of an alarm: its name in lower case with every number as # (port 24 and port 7 are one kind). | — |
| `take` | True = analyse this load test alert (and count it, with its event and host); False = skip it. | memory |
| `give_back` | The analysis failed: the kind gets another chance with its next alert. | — |
| `skipped_answer` | The answer for a skipped load test alert (archived, no email: mail = "no"): why, which alerts of this kind the AI did analyse (event, host, when — same host marked), and Hydra's history of this host. | http_app |

### `llm_relay.py`

Cloud AI relay (TEST phase only): HolmesGPT → portal → a cloud LLM, with a brake on requests.

| Name | What it does | Used in |
|---|---|---|
| `cloud_on` | Is the cloud AI switched on (AI_CLOUD=on and a URL)? | http_app, checks |
| `_int` | A whole-number setting (at least 1). | inventory |
| `slot` | Waits for a free request slot. Returns "" when the call may go, or why it may not (daily limit / waited too long). | — |
| `retry_after` | How long the cloud asks to wait after a 429: the Retry-After header or Gemini's "retryDelay": "17s". | — |
| `state` | For /api/status and hydra ai: on/off, model, requests in the last minute / day, counters. | http_app, core, incidents, ai_queue, holmes, skills_store |
| `forward` | Sends one model request to the cloud and passes the answer (also a stream) back unchanged. | http_app |
| `_error` | An OpenAI-style error answer (LiteLLM shows the message). | — |

### `ai_report.py`

hydra ai report: a plain-text export of what the AI did — every analysis with its tools and answer.

| Name | What it does | Used in |
|---|---|---|
| `utc` | A Unix time as 'YYYY-MM-DD HH:MM:SS UTC'. | zabbix_events |
| `loadtest_window` | Start and end of the last load test from its journal (runtime/loadtest), and its name. | — |
| `portal_results` | How the analyses the portal remembers ended (since its last start); None = the portal did not answer. | — |
| `kind_of` | What one saved report is: analysis, skipped (load test limit), closed (problem closed in Zabbix). | — |
| `pct` | p-th percentile of a list (0 when empty). | inventory |
| `fmt_s` | Seconds as '95 s' or '6 min 20 s'. | — |
| `build` | The whole report as text. | — |
| `main` | Prints the report. | server, zabbix_sync, notify |

## 5. Portal page (UI)

Svelte 5 source in `ui/src/`, built into `config/portal/static/ui/hydra-ui.{js,css}` (see `ui/README.md`).

| File | What it does |
|---|---|
| `ui/src/App.svelte` | The whole portal page: top bar, hero, problems per Zabbix level, tabs and their pages. |
| `ui/src/ConfirmButton.svelte` | A button that needs a second click within 5 s (delete, dismiss, restore…) |
| `ui/src/CopyButton.svelte` | A COPY button: puts a text (a query, a result, an answer) on the clipboard and says it did. |
| `ui/src/Icon.svelte` | One icon from lib/icons.js (static SVG paths, never data from the server). |
| `ui/src/InvestigationTab.svelte` | INVESTIGATION: free questions to the AI |
| `ui/src/Pager.svelte` | The page bar under INCIDENTS and LOGS (the same in both): per page 10 · 20 · 50, "1–10 of 37", ‹ Prev / Next ›. |
| `ui/src/WebTab.svelte` | Top of PIPELINE: quick access to the tools that have a web interface (the former WEB tab) |
| `ui/src/chat/AiWork.svelte` | What the AI did, the same everywhere (chat, automatic analysis, re-analysis, archive), in ONE line: |
| `ui/src/chat/Chat.svelte` | HolmesGPT chat: log, example questions, composer (round send ↑ that becomes stop ■), skills on the side. |
| `ui/src/chat/Inline.svelte` | Inline Markdown parts as text nodes (no HTML from the AI is ever parsed) |
| `ui/src/chat/Markdown.svelte` | Draws an AI answer from lib/markdown.js blocks (headings, lists, tables, code) as text nodes — no HTML. |
| `ui/src/chat/Message.svelte` | One chat message: who and when, what the AI did (AiWork: pill, sources, timeline), the text (Markdown), |
| `ui/src/chat/Stars.svelte` | Rate the accuracy of an analysis (1–5): hover highlights, click saves |
| `ui/src/incidents/ArchiveRow.svelte` | One incident from the 90-day archive; a click opens its saved AI report as the start of a chat |
| `ui/src/incidents/IncidentCard.svelte` | One incident: type, title and level · cause and device · IDs and times · AI analysis. Click = details + chat. |
| `ui/src/incidents/IncidentMore.svelte` | The open part of an incident, the same in CARDS and TABLE: actions (Re-analyze, Dismiss, Close in Zabbix), |
| `ui/src/incidents/IncidentTable.svelte` | INCIDENTS as a compact table (the TABLE view): one row per open incident, the same data as the cards. |
| `ui/src/incidents/IncidentsTab.svelte` | INCIDENTS: open Zabbix problems (from /api/status) or, with ALL · 90 D, the archive search. |
| `ui/src/integrations/IntegrationsTab.svelte` | INTEGRATIONS: who is told about an analysed alert (notify.conf on the server), the webhooks to other tools, |
| `ui/src/integrations/demo.js` | Demo data for the INTEGRATIONS tab (?demo=1): example addresses only. |
| `ui/src/lib/aiwork.js` | The AI timeline (AiWork.svelte): friendly names of tools and Hydra stages, and the sources a piece of work used. |
| `ui/src/lib/api.js` | Talking to the portal (same origin, cookies of the Authelia session). Never throws. |
| `ui/src/lib/chat.svelte.js` | One HolmesGPT conversation (main chat, one per incident, per archived incident, per machine in LOGS). |
| `ui/src/lib/demo.js` | Demo data for ?demo=1 (no server needed; clearly marked DEMO DATA in the top bar). |
| `ui/src/lib/format.js` | Formatting helpers (times, durations, numbers) shared by all tabs. |
| `ui/src/lib/icons.js` | Static SVG icons (paths written here, never data from the server). |
| `ui/src/lib/incidents.js` | Incidents: Zabbix levels, device type and cause from the alert text, AI state texts, the skill that fits. |
| `ui/src/lib/logrows.js` | LOGS tab: one row per machine — what is suspicious, when, how many. Pure functions (tested in ui/tests). |
| `ui/src/lib/markdown.js` | Small, safe Markdown for AI answers: parsed into plain data and drawn by Markdown.svelte as text |
| `ui/src/lib/state.svelte.js` | Shared state of the whole portal: last /api/status, chosen tab, severity filter, loaded skills, answer mode. |
| `ui/src/logs/LogsTab.svelte` | LOGS tab: TABLE (default) or CARDS, one entry per machine — what is suspicious, when, how many. Only suspicious |
| `ui/src/main.js` | Hydra UI entry: the whole portal page is one Svelte app (ui/src/App.svelte). |
| `ui/src/pipeline/PipelineTab.svelte` | PIPELINE: interactive map of the Hydra components. States and numbers come from /api/status (every 10 s). |
| `ui/src/pipeline/nodes.js` | The system map: components (boxes), links and the tool cards on top of PIPELINE. |
| `ui/src/settings/AnomalyCard.svelte` | Unusual logs (Drain3): how sensitive the check is, words to skip, check now, and a try on one machine |
| `ui/src/settings/BackupCard.svelte` | Backups: status written by backup.sh (no button: the portal has no access to Docker; backups run on the server). |
| `ui/src/settings/GroupCard.svelte` | One Settings card of values from .env (read-only, no passwords) and how to change them. |
| `ui/src/settings/InventoryCard.svelte` | Inventory (super admins): RVTools export or device lists → ClickHouse → context for every AI question |
| `ui/src/settings/SettingsTab.svelte` | SETTINGS (super admins): what is configured (read-only, no passwords) + users, inventory, skills, theme, backups |
| `ui/src/settings/SkillsCard.svelte` | Skills (super admins): turn on/off, edit, new, rules, versions, test on an incident |
| `ui/src/settings/ThemeCard.svelte` | Theme: look of the portal (this browser only; theme.js in <head> applies it before the page is drawn) |
| `ui/src/settings/UsersCard.svelte` | Users (super admins): local accounts, roles, new and reset passwords (shown ONCE); own password inline |
| `ui/src/settings/WebhookCard.svelte` | Zabbix → Hydra: ready media type to import + steps (no script to paste) |
| `ui/src/settings/demo.js` | Demo data of the Settings tab (?demo=1) |

## 6. Scripts

| File | What it does |
|---|---|
| `install.sh` | HYDRA AIOps — installer for the Hydra server |
| `hydra` | hydra — commands for daily work with Hydra AIOps |
| `lib/common.sh` | Hydra AIOps — helpers shared by install.sh, diag.sh, testlinks.sh, backup.sh, hydra |
| `lib/tunnel_client.py` | Hydra AIOps — the tunnel to an AI server at another site: the key fingerprint and the AI server's script (hydra tunnel) |
| `diag.sh` | Hydra AIOps — diagnostics of the whole system |
| `testlinks.sh` | hydra test links [--ai] |
| `backup.sh` | Hydra AIOps — backup and restore |
| `paste/cmd.sh` | hydra paste — prepared commands from git; the user only runs them |
| `tests/run.sh` | Hydra AIOps — tests            hydra selftest   (or: tests/run.sh) |

`hydra help` lists every command; [reference.md](reference.md) explains them.

## 7. Configuration folders

| Folder | What it holds |
|---|---|
| `config/authelia/` | Sign-in (Active Directory or local accounts, optional 2FA) and the access rules per address |
| `config/clickhouse/` | Schema: logs, alerts, AI reports, ratings, inventory, vectors, the pattern view; accounts and grants |
| `config/holmes/` | HolmesGPT: model settings, the read-only tools (Zabbix, NetBox, ClickHouse, K8s) and the skills |
| `config/intake/` | hydra-intake: receives the Zabbix alerts, keeps them on disk, archives them and asks the portal for the AI analysis |
| `config/llm/` | The optional local AI server (vLLM or Ollama) settings |
| `config/netbox/` | The optional local NetBox settings |
| `config/notify/` | INTEGRATIONS: the example of notify.conf (who gets the emails, webhooks); the real file is runtime/notify/notify.conf |
| `config/portal/` | The Hydra portal (this map, above): Python standard library only, static/ and the built UI |
| `config/postgres/` | PostgreSQL: databases and users for NetBox, Superset, Authelia |
| `config/superset/` | Superset: sign-in through Authelia, the ClickHouse connection and the dashboards |
| `config/traefik/` | Traefik: the only HTTPS entry, routes, Authelia in front of every tool, security headers, TLS |
| `config/vector/` | Vector: syslog / JSON in, noise filter, sender allowlist and rate limit, batches into ClickHouse, SIEM copy |
| `config/zabbix/` | The Zabbix webhook script for the 'Hydra' media type |

## 8. Tests

See [testing.md](testing.md).

| File | What it checks |
|---|---|
| `tests/_clickhouse.py` | Shared test fixture: a real ClickHouse server in a temp folder with Hydra's schema and accounts. Used by test_integration and test_golden; needs HYDRA_TEST_CLICKHOUSE (or `clickhouse` on PATH). |
| `tests/_common.py` | Shared helpers for the Hydra test suite (standard library only; PyYAML is used when present). |
| `tests/bench_queries.py` | Speed of the portal's ClickHouse queries on a realistic hydra.logs (not part of hydra selftest). |
| `tests/code_map.py` | Writes docs/code-map.md from the code itself: every portal file and function with its one-line description (the docstring) and where it is used; the HTTP routes; the UI files; the scripts; the config folders. |
| `tests/screenshots.py` | README pictures: every page of the portal in demo mode, the tour GIF and the themes sheet. |
| `tests/test_browser.py` | The page in a real browser (Chromium via Playwright), demo mode, every tab: what is shown, what the buttons do, and that the browser reports no error (a CSP violation is reported as an error). Skipped when Playwright is not installed (pip install playwright && playwright install chromium). |
| `tests/test_golden.py` | Golden test: what every portal route answers today, and what the portal sends to Zabbix, HolmesGPT and Vector. Recorded once (HYDRA_GOLDEN_UPDATE=1); every later run must give the same answers, so a cleanup or a split of the code cannot silently change or switch off a function. |
| `tests/test_intake.py` | hydra-intake (config/intake/intake.py): the Keep replacement, against a fake portal and a fake Vector. |
| `tests/test_integration.py` | Against a REAL ClickHouse (started here in a temp folder) and a real portal process: schema (twice), account rights, the pattern view filled by Vector's insert-only account, unusual-log detection, memory of earlier cases, semantic vectors (with a small fake embedding server), and the portal APIs on top of it. |
| `tests/test_llm_tunnel.py` | Hydra AIOps — the tunnel to an AI server at another site (service llm-tunnel, lib/tunnel_client.py). |
| `tests/test_loadtest.py` | Load test generator (loadtest/) against a fake Zabbix: the safety gates refuse every unsafe token or group, only lt- hosts are ever touched, setup is repeatable, the scenario covers every alarm kind, starts small and closes everything on stop; plus the portal's per-kind AI limit. |
| `tests/test_portal_units.py` | Portal logic without servers: unusual-log detection and its settings, Drain3 grouping, semantic memory client, memory of earlier cases, skill rules, inventory parsing. Fake ClickHouse answers are given per query; the code under test is the real code. |
| `tests/test_security.py` | Security as agreed: read-only AI, secrets only as Docker secrets, isolated networks, SSO in front of everything, a strict CSP, typed SQL parameters, least-privilege ClickHouse accounts — checked in the files AND against a running portal (a real HTTP server on a free port, no ClickHouse needed). |
| `tests/test_standby.py` | Second Hydra server (standby.sh): two Hydra folders on this machine, a fake ssh between them, no Docker. |
| `tests/test_static.py` | Static checks: syntax of every script/config, no lab-specific values, no committed secrets, links in the docs, files the page loads, API routes the UI calls, skills, documented settings. |
