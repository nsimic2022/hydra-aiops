# Hydra AIOps — modules and the rules between them

This page is the map for maintainers. It lists every module, the rules that hold between all of them, and who
talks to whom. Each module has its own page in [`docs/modules/`](modules/), written to the same template:

1. **What it does**: its job in Hydra, in a few lines.
2. **Where it lives**: container, image, files, networks, ports, volumes, secrets.
3. **How it talks to the rest**: everything it calls and everything that calls it, with the authentication.
4. **Rules**: what this module must and must not do.
5. **Configuration**: the `.env` keys that change it, with links to [configuration.md](configuration.md).
6. **Maintenance**: health, logs, updates, backup, common problems.
7. **Tests**: what `hydra selftest` checks for it.

For the whole picture as diagrams, see [architecture.md](architecture.md). For every function and route of the
portal, see [code-map.md](code-map.md), which is generated from the code.

## Contents

1. [Modules](#1-modules)
2. [Rules that hold for every module](#2-rules-that-hold-for-every-module)
3. [Who talks to whom](#3-who-talks-to-whom)
4. [Networks](#4-networks)
5. [Secrets: who gets which](#5-secrets-who-gets-which)
6. [Adding or changing a module](#6-adding-or-changing-a-module)

## 1. Modules

| Module | Page | Runs as | In one line |
|---|---|---|---|
| Entry | [traefik.md](modules/traefik.md) | `traefik` | The only web entry (443); TLS, routes, removes forged identity headers, Zabbix-only webhook |
| Sign-in | [authelia.md](modules/authelia.md) | `authelia` (+ `redis`) | SSO with Active Directory and local accounts, optional 2FA, groups → roles |
| Portal | [portal.md](modules/portal.md) | `portal` | The Hydra page and its API: map, INCIDENTS, LOGS, chat, Settings; the AI queue; read-only checks |
| Portal page (UI) | [ui.md](modules/ui.md) | static files in `portal` | Svelte 5 page built to `config/portal/static/ui/`, strict CSP, 7 themes |
| Alert intake | [intake.md](modules/intake.md) | `intake` | Receives the Zabbix alerts (all webhook addresses), keeps them on disk, archives every state change, asks the portal for the AI analysis of new problems (Warning and up, `AI_MIN_SEVERITY`), emails FAILED when it cannot |
| AI investigation | [holmesgpt.md](modules/holmesgpt.md) | `holmes` | Read-only agent: asks Zabbix, NetBox, ClickHouse, Kubernetes; writes a root-cause report |
| Skills | [skills.md](modules/skills.md) | files + portal | Investigation procedures per kind of alert, chosen by rules, edited in Settings |
| Model | [llm.md](modules/llm.md) | AI server, `vllm` / `ollama` / `ollama-cpu`, or cloud relay | The LLM HolmesGPT thinks with, the embedding model for the memory |
| Logs | [vector.md](modules/vector.md) | `vector` | Syslog / JSON in, guard, noise filter, batches into ClickHouse; AI reports and alert states in |
| Data | [clickhouse.md](modules/clickhouse.md) | Storage server or `clickhouse` | Logs, alert history, AI reports, ratings, inventory, vectors; one account per role |
| Application databases | [postgres-redis.md](modules/postgres-redis.md) | `postgres`, `redis` | Authelia, NetBox, Superset state; sessions and caches |
| Zabbix integration | [zabbix.md](modules/zabbix.md) | external + `zabbix_sync.py`, `zabbix_events.py` | Webhook into hydra-intake, read-only token for HolmesGPT and the 1-minute sync, ready media type |
| Unusual logs | [unusual-logs.md](modules/unusual-logs.md) | inside `portal` | Drain3 log kinds per device; new kind, surge, stopped kind, silent source; no AI |
| Memory of earlier cases | [memory.md](modules/memory.md) | inside `portal` | Stars and notes on AI reports become hints for the next alert of the same kind or meaning |
| Inventory | [inventory.md](modules/inventory.md) | inside `portal` | RVTools / CSV device lists: where a host is, what it runs; added to cards and AI questions |
| NetBox | [netbox.md](modules/netbox.md) | `netbox`, `netbox-worker` or external | Source of truth for devices and IPs (optional; read-only for HolmesGPT) |
| Reports | [superset.md](modules/superset.md) | `superset`, `superset-init` | Dashboards over ClickHouse (MTTR, AI reports, logs), read-only |
| LLM tunnel | [llm-tunnel.md](modules/llm-tunnel.md) | `llm-tunnel` (optional) | AI server at another site with no route: it connects out to Hydra (chisel, pinned key, one-port account) |
| Operations | [operations.md](modules/operations.md) | `install.sh`, `hydra`, `backup.sh`, `diag.sh`, `testlinks.sh` | Install, update, status, backup/restore, diagnostics, `hydra paste` |
| Tests | [tests.md](modules/tests.md) | `tests/` | `hydra selftest`: static, security, logic, load test, UI, integration, golden, browser |
| Load test | [loadtest.md](modules/loadtest.md) | `loadtest` (profile, one-shot) | Test Zabbix only: 1200 test hosts, random incidents and syslog, report |
| Cloud AI relay | [cloud-ai.md](modules/cloud-ai.md) | inside `portal` (`llm_relay.py`) | Test phase only: HolmesGPT's model calls go to a cloud LLM with a request brake |

## 2. Rules that hold for every module

These rules are what keeps Hydra safe. A change that breaks one of them is wrong even if it works, and most
of them are checked by `hydra selftest` (see [tests.md](modules/tests.md)).

| # | Rule | How it is enforced |
|---|---|---|
| R1 | **One web entry.** Only Traefik publishes 80/443; only Vector publishes 514 and 8687 (logs); with the optional tunnel, `llm-tunnel` publishes `LLM_TUNNEL_PORT` for the AI server. No other port is published. | compose file; security test |
| R2 | **Identity comes only from Authelia.** Traefik removes `Remote-*` headers sent by a client. The portal believes them only with Traefik's `X-Hydra-Proxy` header (the Docker secret `proxy_key`), so another container that calls `portal:8080` directly cannot fake a user. Superset and a local NetBox are reachable only from Traefik and the portal (`hydra_web`); HolmesGPT reads the NetBox API through Traefik's `netbox-api` door (GET `/api/` only, identity headers removed). | Traefik middlewares `strip-identity-headers`, `hydra-proxy-key`; security tests `OnlyThroughTraefik`, `TraefikProxyKey` |
| R3 | **Nothing that writes elsewhere shares a network with what trusts identity headers.** The only such part is the load test (`hydra_loadtest`, test Zabbix only); it cannot reach the portal or hydra-intake directly. | compose networks; security test |
| R4 | **Hydra does not change the infrastructure.** HolmesGPT and hydra-intake have no write access to devices, servers, Kubernetes or Zabbix. Zabbix is read with a `*.get`-only token. The AI recommends; a person acts. Hydra has no automation tool (no Rundeck, StackStorm or similar). | tokens and roles ([holmesgpt.md](modules/holmesgpt.md#rules)); toolsets `bash`/`internet` off; security test |
| R5 | **Every internal API needs a key.** Portal `/internal/*` and HolmesGPT need `holmes_api_key`. The Zabbix webhook (hydra-intake) needs `zabbix_webhook_key` and the Zabbix IP allowlist. Vector 8688/8689 need `vector_ingest_password`. | code; Authelia also blocks `/internal/*` from browsers; security test |
| R6 | **ClickHouse: one account per role.** `hydra_ro` reads only, `hydra_writer` only INSERTs into 4 tables (Vector), `hydra_rating` only INSERTs into 5 tables (portal), and the admin account is used only by the installer and `hydra`. hydra-intake has no account. | `init_schema.sql`; integration test |
| R7 | **Typed text reaches ClickHouse only as query parameters** (`{name:Type}`), never inside the SQL text. | security test (SQL allowlist) |
| R8 | **Databases have no way out.** `hydra_internal` and `hydra_data` are `internal: true`. | compose; security test |
| R9 | **Secrets are files, never values.** Passwords and keys are generated into `secrets/` and mounted as Docker secrets. Each container gets only the ones it needs (section 5). Nothing secret goes into `.env`, the repository or a log. | `.gitignore`; static test |
| R10 | **The portal only looks.** Checks change nothing, and a check of another server runs at most once a minute. The portal writes only what the page owns: ratings, dismissals, inventory, skills, local users, Drain3 settings. | code; golden test |
| R11 | **One AI queue.** Every question (chat, Zabbix alert, Re-analyze, test) waits in the portal's queue. A host is investigated once at a time. Every investigation stops after `AI_MAX_RUN_MINUTES`. | `ai_queue.py`, `holmes.py`; logic tests |
| R12 | **Air-gapped by default.** No telemetry, no update checks, images pinned in `versions.env`. Anything that leaves the data center must be explicit, visible and test-only: the cloud AI relay shows **CLOUD AI · TEST ONLY**. | configs; static test |
| R13 | **Test tools cannot touch production.** The load test runs only on demand, writes only into the Zabbix group `Hydra loadtest` with its own user, and refuses a Super admin or a token that can write elsewhere. | [loadtest.md](modules/loadtest.md); load test tests |
| R14 | **English everywhere.** Code, comments, UI and docs are in English, and example values only (`10.20.x.x`, `example.lan`). | static test |

## 3. Who talks to whom

Direction = who opens the connection. Everything not in this table does not happen.

| From | To | How | Authentication | Why |
|---|---|---|---|---|
| Browser | Traefik | HTTPS 443 | — | every page |
| Traefik | Authelia | HTTP 9091, forward-auth | — | "is this request signed in, which groups?" |
| Traefik | portal, intake, netbox, superset | HTTP | identity headers from Authelia | the pages |
| Zabbix | Traefik → intake | HTTPS 443 `/alerts/zabbix` | Zabbix IP allowlist + `X-API-KEY` | alert webhook |
| Authelia | Active Directory | LDAPS 636 (or StartTLS) | service account | sign-in, groups |
| Authelia | postgres, redis | TCP | passwords | 2FA phones, sessions |
| intake | portal | HTTP 8080 `POST /internal/ask` | `X-API-Key` = `holmes_api_key` | hands an alert to the AI queue (answered "accepted" at once) |
| portal | vector | HTTP 8688 / 8689 | basic auth `vector_ingest_password` | AI report when the analysis ends / alert states from the sync |
| portal | SMTP server | `SMTP_HOST:SMTP_PORT` | `SMTP_USER` + `smtp_password` | the AI report email to L2/L3 |
| intake | vector | HTTP 8689 | basic auth `vector_ingest_password` | every alert state into ClickHouse |
| intake | SMTP | 587 / 465 / 25 | SMTP user (optional) | the "AI analysis FAILED" email |
| portal | holmes | HTTP 5050 `/api/chat` (SSE) | `X-API-Key` | every AI question (from the queue) |
| portal | ClickHouse | HTTP 8123 / 8443 | `hydra_ro`, `hydra_rating` | page data; ratings, inventory, dismissals |
| portal | Zabbix | HTTPS `api_jsonrpc.php` | `zabbix_api_token` (`*.get` only) | sync of missed problems, skill facts, status |
| portal | intake | HTTP `/alerts/zabbix` | `zabbix_webhook_key` | the sync hands new problems the webhook missed |
| portal | embedding model | HTTP | — | vectors for the memory |
| holmes, portal | llm-tunnel *(optional)* | HTTP 18000 `/v1` | `llm_api_key` (if the AI server wants one) | the model of the AI server at another site |
| AI server (other site) | llm-tunnel *(optional)* | TCP `LLM_TUNNEL_PORT` (in, through Hydra's firewall) | pinned server key + `llm_tunnel_users` | the encrypted tunnel; may open only `0.0.0.0:18000` |
| portal | cloud LLM *(test only)* | HTTPS | `ai_cloud_key` | the cloud AI relay forwards HolmesGPT's calls |
| portal | every component | HTTP / TCP probes | — | the map and the tiles (read-only) |
| holmes | LLM (AI server / `llm` / portal relay) | OpenAI API `/v1` | `llm_api_key` / `holmes_api_key` (relay) | the model |
| holmes | Zabbix | HTTPS JSON-RPC | `zabbix_api_token` (`*.get` only) | facts for the investigation |
| holmes | NetBox | HTTPS `GET` | `netbox_ro_token` | devices, IPs, cabling |
| holmes | ClickHouse | HTTP SELECT | `hydra_ro` | logs, earlier reports |
| holmes | Kubernetes | HTTPS 6443 | `kubeconfig` (`view` role) | cluster state |
| devices, servers | vector | syslog 514 UDP/TCP, JSON 8687 | sender allowlist + rate limit | logs |
| vector | ClickHouse | HTTP INSERT | `hydra_writer` | logs, reports, alert states, log sources |
| superset | ClickHouse | HTTP SELECT | `hydra_ro` | dashboards |
| superset, netbox | postgres, redis | TCP | their own passwords | their state |
| loadtest *(test only)* | test Zabbix | HTTPS JSON-RPC | `loadtest_zabbix_token` (only group `Hydra loadtest`) | test hosts and values |
| loadtest *(test only)* | vector (host port 514) | syslog TCP | sender allowlist | test logs |
| `hydra` commands | portal, holmes, ClickHouse, Zabbix | `docker compose exec`, HTTP | the same keys as above | status, diag, tests, sync |

## 4. Networks

| Network | Way out? | Who is on it | Why |
|---|---|---|---|
| `hydra_edge` | yes | traefik, authelia, portal, intake, holmes, vector | the web services and their outgoing calls (Zabbix, AD, AI server, Storage server, SMTP) |
| `hydra_web` | yes | traefik, portal, superset, netbox, netbox-worker | Superset and NetBox believe `Remote-User`: only Traefik (and the portal's health check) reach them; the way out is for an external ClickHouse and NetBox webhooks |
| `hydra_internal` | **no** | postgres, redis, authelia, netbox, superset | application databases |
| `hydra_data` | **no** | portal, holmes, vector, superset, local `clickhouse`, local `llm` | local ClickHouse and local model, never reachable from outside |
| `hydra_loadtest` | yes | loadtest *(only while it runs)* | the test Zabbix and Hydra's syslog port, nothing else |

All networks are inside `HYDRA_DOCKER_NET.0/24` (default `192.168.252.0/24`), so they never overlap the data
center's own networks (see TROUBLESHOOTING "Hosts in 172.17–172.31 are unreachable").

## 5. Secrets: who gets which

| Secret | Containers |
|---|---|
| `holmes_api_key` | holmes, portal, intake |
| `zabbix_api_token` | holmes, portal |
| `zabbix_webhook_key` | intake, portal |
| `vector_ingest_password` | vector, portal, intake |
| `ch_ro_password` | portal, holmes, superset |
| `ch_writer_password` | vector |
| `ch_rating_password` | portal |
| `ch_admin_password` | clickhouse (local) |
| `llm_api_key` | holmes, portal (status of the AI server), vllm |
| `ai_cloud_key` *(test only)* | portal |
| `loadtest_zabbix_token` *(test only)* | loadtest |
| `netbox_ro_token` | holmes |
| `kubeconfig` | holmes |
| `smtp_password` | portal, intake |
| `llm_tunnel_key`, `llm_tunnel_users` *(optional)* | llm-tunnel |
| `ldap_bind_password`, `authelia_*`, `pg_authelia_password` | authelia |
| `pg_*_password`, `pg_superuser_password` | postgres and the one application each |
| `redis_password` | redis, authelia, netbox, superset |
| `netbox_secret_key`, `netbox_api_token_pepper` | netbox, netbox-worker |
| `superset_secret_key` | superset, superset-init |

Generated secrets are 32 bytes of randomness, created by `install.sh` when they do not exist. The full list is in
[configuration.md](configuration.md#4-secrets--all-secrets).

## 6. Adding or changing a module

1. **Write its page** in `docs/modules/` to the template above, and add it to the table in section 1. `hydra selftest`
   fails when a compose service or a portal file has no page.
2. **Check it against every rule in section 2**, especially R2/R3 (networks), R5 (keys), R6/R7 (ClickHouse) and R9
   (secrets: only the ones it needs).
3. **Add its connections** to section 3, its networks to section 4 and its secrets to section 5.
4. **Portal code:** every function gets a docstring that says what it does. Then run `python3 tests/code_map.py`.
   A new route must appear in the golden walk (`tests/test_golden.py`).
5. **Behaviour:** when a change should not alter what the portal answers, the golden test must stay identical. When
   it should, re-record with `HYDRA_GOLDEN_UPDATE=1` and read the diff ([testing.md](testing.md)).
