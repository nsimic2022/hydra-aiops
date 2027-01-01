# Hydra AIOps — configuration reference

This document describes **where everything is configured** after installation: all variables,
secrets, profiles and the settings of each component. For the step-by-step installation see
**[install.md](install.md)**.

> **Golden rule:** change everything that options 1 and 4 ask about **by running those options
> again** (or `hydra update` after editing `.env`), not by editing generated files. The script
> then renders the templates again (`runtime/`, `out/`) and restarts only the containers that
> need it. Edit by hand only what is marked here as **manual**.

---

## Contents

1. [File layout](#1-file-layout)
2. [`.env` — all variables](#2-env--all-variables)
3. [`versions.env` — image versions](#3-versionsenv--image-versions)
4. [`secrets/` — all secrets](#4-secrets--all-secrets)
5. [Compose profiles](#5-compose-profiles)
6. [Networks and ports](#6-networks-and-ports)
7. [Traefik (entry, TLS)](#7-traefik-entry-tls)
8. [Authelia (SSO, AD, 2FA)](#8-authelia-sso-ad-2fa)
9. [hydra-intake (alerts, AI rule, email)](#9-hydra-intake-alerts-ai-rule-email)
10. [HolmesGPT (AI investigation)](#10-holmesgpt-ai-investigation)
11. [Vector (logs)](#11-vector-logs)
12. [ClickHouse (archive)](#12-clickhouse-archive)
13. [NetBox](#13-netbox)
14. [Superset (reports)](#14-superset-reports)
15. [Portal](#15-portal) · 15a. [INTEGRATIONS](#15a-integrations-who-is-told-webhooks-export)
16. [PostgreSQL and Redis](#16-postgresql-and-redis)
17. [Backups](#17-backups)
18. [What needs a restart](#18-what-needs-a-restart)
19. [Troubleshooting](#19-troubleshooting)

---

## 1. File layout

```
hydra/                      (default /opt/hydra)
├── install.sh              # TUI: options 1–5
├── hydra                   # daily command (hydra help)
├── diag.sh  testlinks.sh  backup.sh  standby.sh  lib/common.sh
├── docker-compose.yml      # all services, networks, secrets, profiles
├── versions.env            # fixed image versions (manual, then hydra update and option 2)
├── .env                    # settings (written by option 1; no passwords)
├── .env.example            # example with explanations
├── secrets/                # secrets (chmod 700 / files 644) — NEVER in git
├── certs/
│   ├── hydra.crt, hydra.key  # wildcard certificate for *.HYDRA_DOMAIN
│   ├── ca/                   # Hydra CA (if the script created it)
│   └── trusted/              # CAs Hydra trusts (AD, Zabbix, NetBox, ClickHouse)
├── config/                 # source settings and templates (in git)
│   ├── traefik/  authelia/  portal/  keep/  holmes/  vector/
│   ├── clickhouse/  netbox/  superset/  postgres/  zabbix/
│   ├── llm/
├── runtime/                # rendered from templates — do not edit by hand
│   ├── keep/workflows/  authelia/  backup/status.json
│   ├── portal/             # portal-written settings: log_anomaly.json (Settings → Unusual logs)
│   ├── skills/             # skills edited in Settings → Skills (versions kept)
├── out/                    # SQL for other servers (contains passwords!)
│   ├── clickhouse_init.sql  postgres_external_init.sql
├── offline-bundle/         # Docker images (option 2)
├── models/                 # local LLM models: hf/ (vLLM), ollama/ (Ollama)
├── logs/                   # hydra ai report: ai-report-<…>.txt (alert data and AI answers; owner only)
├── tools/                  # gum TUI binaries
├── ui/                     # portal UI source (Svelte); built files are in config/portal/static/ui/
├── tests/                  # Hydra's own tests: hydra selftest (docs/testing.md)
└── docs/                   # documentation and diagrams
```

`.gitignore` excludes `.env`, the contents of `secrets/` and `certs/`, `runtime/`, `out/`,
the bundles in `offline-bundle/`, `tools/`, `models/`, `diag/` and `logs/`.

---

## 2. `.env` — all variables

Written by option 1; when run again it offers the existing values. There are **no passwords**
in `.env`: they are in `secrets/`. Lines you add by hand (e.g. `MEM_CLICKHOUSE=8g`) are kept
when option 1 rewrites the file. After editing `.env` by hand: `hydra update`.

### General
| Variable | Example | Used by | Description |
|---|---|---|---|
| `COMPOSE_PROJECT_NAME` | `hydra-aiops` | Compose | prefix of containers and volumes (do not change: it does not depend on the folder name, so `hydra move` keeps the data) |
| `TZ` | `Europe/Belgrade` | all | time zone |
| `HYDRA_DOMAIN` | `hydra.example.lan` | Traefik, Authelia, portal, hydra-intake | base domain; subdomains below it |
| `HYDRA_SERVER_IP` | `10.10.20.12` | ClickHouse SQL | the `hydra_ro`/`hydra_writer`/`hydra_rating` accounts are allowed only from this IP |

### LLM (AI server or local container)
| Variable | Example | Description |
|---|---|---|
| `AI_MODE` | `external` / `local` | separate AI server or a container on the Hydra server |
| `AI_ENGINE` | `vllm` / `ollama` | which model server |
| `AI_LLM_BASE_URL` | `http://10.10.20.11:8000/v1` | OpenAI-compatible API. Local: `http://llm:8000/v1` (vLLM) or `http://llm:11434/v1` (Ollama). Use `https://` in production |
| `AI_LLM_MODEL` | `Qwen/Qwen3.6-35B-A3B` | exact `id` from `/v1/models`; with a separate server it is picked from the list the server returns |
| `AI_MAX_CONTEXT` | `131072` | max context tokens (vLLM: ≤ `--max-model-len`; local Ollama: `OLLAMA_CONTEXT_LENGTH`) |
| `AI_MAX_OUTPUT` | `16384` | max answer tokens |
| `AI_MEMORY` | `on` | earlier analyses of the same kind of alert, rated by engineers, go into the AI question (see "Memory of earlier cases"); `off` = not used |
| `AI_MEMORY_SEMANTIC` | `on` | the memory also finds earlier cases that **mean** the same (vectors); needs an embedding model — without it, only by alert name |
| `EMBED_MODEL` | `nomic-embed-text` | embedding model (~270 MB, CPU is enough); `hydra update` downloads it into the local Ollama when there is internet; the offline bundle (Option 2) brings it |
| `EMBED_URL` | — | another embedding server: `http://host:11434` (Ollama) or `http://host:8000/v1` (OpenAI-compatible); empty = the local Ollama (only when `AI_MODE=local` with Ollama) |
| `AI_MEMORY_MIN_SIMILARITY` | `0.72` | how similar (0–1, cosine) a case must be to count; lower = more cases, more noise |
| `AI_MAX_STEPS` | `30` (CPU: `15`) | max steps of one HolmesGPT investigation; fewer = faster answers |
| `VLLM_HF_REPO` | `Qwen/Qwen3.6-35B-A3B` | local vLLM: Hugging Face model name |
| `VLLM_MODEL_DIR` | `Qwen3.6-35B-A3B` | local vLLM: folder in `models/hf/` |
| `VLLM_TOOL_PARSER` / `VLLM_REASONING_PARSER` | `qwen3_coder` / `qwen3` | local vLLM: change only for another model family |
| `VLLM_EXTRA_ARGS` | `--gpu-memory-utilization 0.90` | local vLLM: extra parameters (e.g. `--tensor-parallel-size 2`) |
| `OLLAMA_MODEL` | `qwen3.5:4b` | local Ollama: small model (~3.4 GB, with tool calling) in `models/ollama/` |
| `OLLAMA_GPU` | `true` / `false` | local Ollama: GPU or CPU only |
| `OLLAMA_NUM_PARALLEL` | `1` (CPU) / `4` (GPU) | parallel requests; each one reserves the whole context in RAM |
| `OLLAMA_FLASH_ATTENTION` / `OLLAMA_KV_CACHE_TYPE` | `1` / `q8_0` | less memory per request, faster on CPU; Ollama falls back by itself if a model cannot use them |
| `HOLMES_PORTAL_PARALLEL` | 1 (CPU) / 2 | how many AI analyses run at once, 1–8 (install asks; later `hydra ai parallel <n>`); the others wait in the AI queue — Disaster first, a person (chat, Re-analyze) next, then High, Average, Warning, load test last |
| `ZABBIX_SYNC_MINUTES` | `1` | Hydra reads the open problems from Zabbix (read-only token) and catches up on missed problems, resolutions, ACK and suppress; `0` = only the SYNC button / `hydra zabbix sync` |
| `ZABBIX_SYNC_SEVERITY` | `warning` | lowest Zabbix level that is synced — keep it the same as the condition of the "Hydra AI triage" action; change with `hydra zabbix level <level>` |
| `AI_ALERT_MODE` | *(empty)* | automatic and manual alert analyses: `fast` (no planning phase — fewer, shorter steps) or `deep`; empty = `fast` on a local CPU model, `deep` otherwise |
| `AI_MAX_RUN_MINUTES` | `30` | one AI investigation (chat, alert or test) is stopped after this many minutes, so a stuck question never keeps the model busy; `hydra ai` shows what is running |
| `ALERT_DEDUP_MINUTES` | `15` | during alert storms the same host is investigated at most once in this many minutes (the same analysis is reused) |
| `RESOLVED_SHOW_MINUTES` | `60` | problems Zabbix resolved stay visible this long in INCIDENTS, greyed under the open ones, with their AI report (0 = hide at once) |
| `HOST_HISTORY` | `on` | before every analysis (full and light) the portal adds the host's history from ClickHouse: repeats, flapping, the earlier conclusion, other hosts with alerts within 5 minutes; no ratings needed |
| `HOST_HISTORY_HOURS` | `24` | how far back the host's history looks (1–168) |
| `AI_LIGHT` | `off` | light AI mode for tests: `on` = short question with the light skill, only Zabbix and ClickHouse tools, the limits below; `hydra ai light on\|off` |
| `AI_LIGHT_STEPS` | `3` | light mode: model calls per analysis (1–10; 3 = two lookups + the answer) |
| `AI_LIGHT_CONTEXT` | `6144` | light mode: context tokens of HolmesGPT |
| `AI_LIGHT_OUTPUT` | `2048` | light mode: tokens of the answer (a small model first thinks inside this room) |
| `AI_LIGHT_TOOL_TOKENS` | `700` | light mode: largest tool answer; longer ones are cut |
| `LLM_TUNNEL` | `off` | `on` = the AI server is at another site and connects out to Hydra through the tunnel; `AI_LLM_BASE_URL` is then `http://llm-tunnel:18000/v1` ([llm-tunnel.md](modules/llm-tunnel.md)) |
| `LLM_TUNNEL_PUBLIC_HOST` | *(empty)* | tunnel: address the AI server reaches Hydra at (public IP or name of Hydra's site) |
| `LLM_TUNNEL_PORT` | `2222` | tunnel: TCP port on that address, forwarded to this server (published here with the same number) |
| `LLM_TUNNEL_TARGET` | `127.0.0.1:8000` | tunnel: the model on the AI server, as the AI server sees it |

### Cloud AI (test phase only)
Set with `hydra ai cloud` and switched back with `hydra ai local`. HolmesGPT then calls the portal at
`/internal/llm/v1` with its own API key, and the portal (`llm_relay.py`) forwards each model call to the
cloud with the cloud key and a request brake. **The alert, Zabbix data and logs the AI reads leave the data
center** (a free plan may use them for training). The page shows **CLOUD AI · TEST ONLY**. The local model
and the embedding model keep running unchanged.

| Variable | Example | Description |
|---|---|---|
| `AI_CLOUD` | `off` / `on` | on = HolmesGPT uses the cloud model through the portal |
| `AI_CLOUD_URL` | `https://generativelanguage.googleapis.com/v1beta/openai` | any OpenAI-compatible `https://` API (Google Gemini by default) |
| `AI_CLOUD_MODEL` | `gemini-…-flash` | chosen from the list the cloud returns |
| `AI_CLOUD_RPM` / `AI_CLOUD_RPD` | `10` / `1000` | the brake: model calls a minute / a day; a call waits for a free slot (up to 10 min), a "429 too many requests" answer is retried after the wait the cloud asks for |
| `AI_CLOUD_CONTEXT` | `32768` | max context tokens for the cloud model (the answer gets 4096) |

### Load test (test Zabbix only)
`LOADTEST_EMAIL`, `LOADTEST_HOSTS`, `LOADTEST_MINUTES`, `LOADTEST_START_OPEN`, `LOADTEST_PEAK_OPEN`,
`LOADTEST_RAMP_MINUTES`, `LOADTEST_NEW_PER_MIN`, `LOADTEST_LOGS_PER_SEC`, `LOADTEST_SEED`, `LOADTEST_AI_PER_KIND`,
`LOADTEST_AI_MAX`, `LOADTEST_GROUP`, `LOADTEST_ZABBIX_URL` — see [loadtest.md](loadtest.md#5-settings).

### ClickHouse (Storage server or local container)
| Variable | Example | Description |
|---|---|---|
| `CLICKHOUSE_MODE` | `external` / `local` | Storage server or a container on the Hydra server |
| `CLICKHOUSE_HOST` | `10.10.20.13` | Storage server; locally always `clickhouse` |
| `CLICKHOUSE_HTTP_PORT` | `8123` / `8443` | HTTP(S) interface |
| `CLICKHOUSE_SECURE` | `false` | `true` = HTTPS to the Storage server (its CA in `certs/trusted/`) |
| `CLICKHOUSE_DATA_DIR` | empty or `/data/clickhouse` | local: data folder (empty = Docker volume `clickhouse_data`) |
| `HYDRA_LOCAL` | `clickhouse,vllm` | what runs locally instead of on a separate server (filled in by option 1) |

### Zabbix

> The complete, step-by-step Zabbix ↔ Hydra setup (API account, media type, action, sync, tests, moving to another Zabbix) is in **[zabbix-integration.md](zabbix-integration.md)**.
> Unusual metrics (value far from its own usual for this hour/weekday): **[zabbix-anomaly-triggers.md](zabbix-anomaly-triggers.md)**.
| Variable | Example | Description |
|---|---|---|
| `ZABBIX_WEB_URL` | `https://zabbix.example.lan/zabbix` | link in the portal and email (derived from the API URL) |
| `ZABBIX_API_URL` | `https://zabbix.example.lan/zabbix/api_jsonrpc.php` | full API endpoint |
| `ZABBIX_ORIGIN` | `https://zabbix.example.lan` | scheme+host (HolmesGPT HTTP whitelist) |
| `ZABBIX_API_PATH` | `/zabbix/api_jsonrpc.php` | path (HolmesGPT HTTP whitelist) |
| `ZABBIX_VERIFY_SSL` | `true` | verify Zabbix's TLS certificate |
| `ZABBIX_SOURCE_CIDRS` | `10.10.20.5/32,10.10.30.0/28` | only these addresses may send the webhook |

### Email
| Variable | Example | Description |
|---|---|---|
| `SMTP_HOST` / `SMTP_PORT` | `smtp.example.lan` / `587` | SMTP relay |
| `SMTP_ENCRYPTION` | `TLS` / `SSL` / `None` | TLS = STARTTLS |
| `SMTP_USER` | empty | empty = relay without sign-in |
| `MAIL_FROM` | `hydra-aiops@example.lan` | sender |
| `MAIL_TO` | `noc-l2@example.lan,noc-l3@example.lan` | AI report recipients (comma separated) when no rule in `runtime/notify/notify.conf` matches ([§15a](#15a-integrations-who-is-told-webhooks-export)) |

Gmail (test phase): `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_ENCRYPTION=TLS`, `SMTP_USER` = the Gmail
address, sender (`MAIL_FROM`) = the same address. The password (`secrets/smtp_password`) is the 16-letter **App
Password** (myaccount.google.com/apppasswords, needs 2-Step Verification), not the normal Gmail password.
Check with `hydra test email`.

### Active Directory and sign-in
| Variable | Example | Description |
|---|---|---|
| `LDAP_URL` | `ldaps://dc01.example.lan:636` | domain controller |
| `LDAP_TLS_SERVER_NAME` | `dc01.example.lan` | name for certificate verification |
| `LDAP_TLS_SKIP_VERIFY` | `false` | `true` only temporarily, for a test |
| `LDAP_START_TLS` | `false` | `true` for `ldap://` (set automatically): passwords are never sent unencrypted |
| `LDAP_BASE_DN` | `DC=example,DC=lan` | |
| `LDAP_BIND_USER` | `CN=svc-hydra,OU=…` | service account |
| `LDAP_USERS_GROUP` | `Hydra-Users` | access to Hydra |
| `LDAP_ADMINS_GROUP` | `Hydra-Admins` | administrators (portal Settings, NetBox superuser) |
| `HYDRA_ADMIN_USER` | `john.smith` | first Superset admin; local admin name without AD |
| `HYDRA_2FA` | `off` | two-factor sign-in (TOTP app, works offline): `off`, `admin` (Settings), `all` (everything) |

### NetBox
| Variable | Example | Description |
|---|---|---|
| `NETBOX_MODE` | `local` / `external` | local container or an existing NetBox |
| `NETBOX_URL` | `http://netbox-api:8083` (local) or `https://netbox.example.lan` | API URL used by HolmesGPT. A local NetBox is read through Traefik (GET `/api/` only, identity headers removed); NetBox itself is reachable only from Traefik and the portal (`hydra_web`) |
| `NETBOX_WEB_URL` | `https://netbox.example.lan` | link in the portal (external) |
| `NETBOX_VERIFY_SSL` | `true` | verify the TLS of an external NetBox |

### Profiles, databases, Kubernetes
| Variable | Example | Description |
|---|---|---|
| `COMPOSE_PROFILES` | `localdb,localnetbox` | which Compose profiles run (see §5) |
| `PG_HOST` / `PG_PORT` | `postgres` / `5432` | `postgres` = container; otherwise the DB server address |
| `K8S_ENABLED` | `true` / `false` | HolmesGPT Kubernetes tools (needs `secrets/kubeconfig`) |

### Logs, SIEM
| Variable | Default | Description |
|---|---|---|
| `LOG_SOURCE_CIDRS` | — | who may send syslog/JSON logs (IPs or networks, comma separated; e.g. `10.10.0.0/16,10.20.0.10`). Empty = everyone. Others are dropped before the database and the AI. Hydra's own test logs (Docker network) are always allowed |
| `LOG_MIN_SEVERITY` | `info` | lowest syslog level kept in `hydra.logs`: `emerg alert crit err warning notice info debug` (or 0–7). `info` keeps systemd start/stop and reboot messages the AI uses; `notice` = less disk; applied with `hydra update` |
| `LOG_MAX_PER_MIN_PER_SOURCE` | `30000` | max messages per minute from ONE sender (flood protection); `0` = no limit |
| `LOG_ANOMALY` | `on` | unusual logs per device → *Log Pattern Alert* in INCIDENTS (see "Unusual logs" below); `off` = no check |
| `LOG_ANOMALY_IGNORE` | — | words (comma separated): a record containing one of them is never reported as unusual (e.g. `CRON,session opened`) |
| `LOG_ANOMALY_DAYS` | `7` | compared with this many days before (2–28) |
| `LOG_ANOMALY_NEW_SEVERITY` | `4` | a *new* record is reported only at this level or worse (4 = warning, 3 = err) |
| `LOG_ANOMALY_SURGE_RATIO`, `LOG_ANOMALY_SURGE_MIN` | `10`, `50` | a *surge* = at least this many times the usual rate and at least this many lines in the window |
| `LOG_ANOMALY_STOP_HOURS`, `LOG_ANOMALY_STOP_MIN` | `48`, `5` | a *stopped* record came in at least this many hours, at least this many per hour |
| `LOG_ANOMALY_EVERY_MIN` | `10` | how often the check runs (minutes) |
| `LOG_ANOMALY_MAX_PER_HOST`, `LOG_ANOMALY_MAX` | `5`, `50` | at most this many cards per device and in total (the most severe first) |
| `LOG_ANOMALY_DRAIN_SIMILARITY` | `0.5` | Drain3: how alike two records must be to be one template (0.2 merges a lot, 0.95 almost never) |
| `SILENT_LOG_MINUTES` | `60` | a device that used to send logs (at least 6 of 24 h) and is silent this many minutes → *Log Source Alert* in INCIDENTS; `0` = off |
| `SIEM_ENABLED` | `false` | `true` = Vector sends a copy of **all** logs (before the noise filter) to an external SIEM |
| `SIEM_ENDPOINT` | — | `host:port` of the SIEM receiver (e.g. `siem.example.lan:6514`); wrong format → SIEM is skipped, Vector keeps running |
| `SIEM_PROTOCOL` | `tls` | `tls` (recommended) or `tcp` (only in a closed network) |
| `SIEM_CA_FILE` | — | name of the CA file in `certs/trusted/` (empty = system CA) |

Format sent to the SIEM: one JSON object per line (`timestamp`, `host`, `source_ip`, `app`,
`facility`, `severity`, `severity_name`, `message`, `source_type`). Splunk (TCP/TLS input,
`_json`), Wazuh/OpenSearch, QRadar (JSON DSM) and Graylog (Raw/JSON TCP) accept it without
extra tools. The SIEM output has its own disk buffer (512 MB); when it is full, the newest
copies are dropped — the main flow (ClickHouse) never waits for the SIEM.

### Backups and memory
| Variable | Default | Description |
|---|---|---|
| `BACKUP_DIR` | `/var/backups/hydra` | backup folder (root only) |
| `BACKUP_KEEP` | `7` | how many newest backups are kept |
| `BACKUP_DAILY` | `true` | nightly backup at 02:17 (`/etc/cron.d/hydra-backup`) |
| `BACKUP_ON_UPDATE` | `true` | backup before every `hydra update` |
| `BACKUP_CLICKHOUSE_LOGS` | `false` | also the `hydra.logs` table (can be several GB) |
| `HYDRA_ROLE` | `single` | `single`, `primary` or `standby` — set by `hydra standby setup` / `allow` / `promote` / `off` ([install.md §17](install.md#17-moving-reinstalling-upgrading-backup)) |
| `STANDBY_PEER` | — | the other Hydra server (on a standby: the primary; on a primary: the standby's IP) |
| `STANDBY_SYNC_MINUTES` | `15` | minutes between copies to the standby (5–60); an email when none came for twice as long |
| `AI_MIN_SEVERITY` | `warning` | lowest Zabbix level the AI analyses: `warning` = Warning, Average, High and Disaster (`information` … `disaster`); the Zabbix action must send at least this level |
| `EMAIL_RETRY_MINUTES` | `1,5,15` | after an SMTP failure the email (report or FAILED) is tried again after these waits; every try is in the INTEGRATIONS delivery log; `""` = no retry. The retries live in memory: a portal restart in between drops them (the analysis itself is kept by hydra-intake) |
| `AI_GROUP_SECONDS` | `180` | alert storm: the same alert (numbers ignored) on other hosts within this many seconds gets the first host's analysis with a note naming the hosts, instead of a new one; Re-analyze on a card still analyses that host alone; `0` = off; not for load test hosts |
| `INTAKE_RESULT_WAIT_MINUTES` | `90` | hydra-intake keeps an alert the portal took until the portal reports it finished; no result this long after = the FAILED email (longer than the portal's queue + run limits) |
| `INTAKE_ASK_GIVE_UP_MINUTES` | `15` | hydra-intake: after this long without the portal taking an alert's AI question, the "AI analysis FAILED" email goes out |
| `MEM_<SERVICE>` | see `docker-compose.yml` | memory limit per service, e.g. `MEM_CLICKHOUSE=8g`, `MEM_HOLMES=3g` (name: service in capitals, `-` → `_`) |

### Docker networks
| Variable | Default | Description |
|---|---|---|
| `HYDRA_DOCKER_NET` | `192.168.252` | first three octets of one **free /24** in your company. From it: `.0/27` hydra_edge, `.64/27` hydra_internal, `.96/27` hydra_web, `.128/27` hydra_data (`.32`–`.63` is free), `.160/27` docker0, `.192/26` other Docker networks (`/etc/docker/daemon.json`). Without it Docker takes 172.17–172.31 and hosts in those ranges become unreachable from Hydra. Change → `hydra update` (short stop, data is kept). |

---

## 3. `versions.env` — image versions

All versions are fixed (no `latest`). Changed **manually**, followed by `hydra update`
(pulls the new images while online) and option 2 (new offline bundle).

| Variable | Value | Note |
|---|---|---|
| `TRAEFIK_IMAGE` | `traefik:v3.8.1` | |
| `AUTHELIA_IMAGE` | `authelia/authelia:4.39.28` | |
| `PORTAL_IMAGE` | `python:3.13-alpine` | the portal uses only the standard library; also used by `backup.sh` |
| `HOLMES_IMAGE` | `robustadev/holmes:0.49.0` | |
| `NETBOX_IMAGE` | `netboxcommunity/netbox:v4.7-5.1.2` | |
| `SUPERSET_BASE_IMAGE` / `SUPERSET_IMAGE` | `apache/superset:6.1.0` / `hydra-aiops/superset:6.1.0-clickhouse` | the second is built locally |
| `VECTOR_IMAGE` | `timberio/vector:0.63.0-debian` | |
| `POSTGRES_IMAGE` | `postgres:16-alpine` | |
| `REDIS_IMAGE` | `redis:7.2-alpine` | 7.2 on purpose: BSD license |
| `CLICKHOUSE_IMAGE` | `clickhouse/clickhouse-server:26.8` | local ClickHouse only |
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.32.0` | local vLLM only (~10 GB, x86_64 + NVIDIA) |
| `OLLAMA_IMAGE` | `ollama/ollama:0.40.19` | local Ollama only |
| `LLM_TUNNEL_IMAGE` | `docker.io/jpillora/chisel:1.12.0` | tunnel to an AI server at another site only; upgrade together with `CHISEL_VERSION` / `CHISEL_SHA256` in `lib/tunnel_client.py` |

> Read the release notes before upgrading. HolmesGPT and Vector are the most sensitive:
> API names and configuration formats change.

---

## 4. `secrets/` — all secrets

- The `secrets/` folder has permissions `700` (root only on the host), files `644`. The only
  way in is through the locked folder, and containers with a non-root user can read the
  secret assigned to them.
- A container sees **only** the secrets listed for it, as `/run/secrets/<name>`.
- No secret is in `.env`, in images or in logs.
- **A password is lost?** Which command helps for which tool, and which passwords must never be
  deleted: [troubleshooting.md §65](troubleshooting.md#65-a-password-is-lost-which-command-helps).

### Generated by the script (option 1 / `hydra update`, if they do not exist)
| Secret | Used by | Note |
|---|---|---|
| `pg_superuser_password` | postgres | local PostgreSQL only |
| `pg_netbox_password`, `pg_superset_password`, `pg_authelia_password` | the matching application | one DB account per application |
| `redis_password` | redis, netbox, superset, authelia | |
| `netbox_secret_key`, `netbox_api_token_pepper` | netbox | do not change: the pepper invalidates all existing v2 tokens |
| `superset_secret_key` | superset | do not change: it encrypts data source passwords |
| `zabbix_webhook_key` | intake, portal, Zabbix media type | the key in the `hydraKey` parameter (the first update copies the old `keep_zabbix_api_key`) |
| `holmes_api_key` | holmes, portal, intake, diag | HolmesGPT answers only with this key (`X-API-Key`); the portal's `/internal/ask` requires it too |
| `vector_ingest_password` | vector, portal, intake | password of Vector's internal inputs 8688/8689 |
| `authelia_jwt_secret`, `authelia_session_secret`, `authelia_storage_encryption_key` | authelia | changing the storage key deletes the TOTP registrations |
| `ch_ro_password` | holmes, superset, portal | ClickHouse `hydra_ro` |
| `ch_writer_password` | vector | ClickHouse `hydra_writer` |
| `ch_rating_password` | portal | ClickHouse `hydra_rating` (INSERT only into `hydra.ai_ratings`) |
| `authelia_local_admin_password` | authelia (hash only in `runtime/authelia/users.yml`) | local admin until AD is connected |
| `llm_tunnel_key` | llm-tunnel | the tunnel server's key (EC P-256); its fingerprint is pinned in the AI server's service — a new key needs a new `hydra tunnel client` script |
| `llm_tunnel_users` | llm-tunnel | the tunnel's one account (`llm:<password>`, may open only `0.0.0.0:18000`); copied to the AI server by the `hydra tunnel client` script |
| `ch_admin_password` | clickhouse (local) | administrator `default` of the local ClickHouse; used only by install.sh and backup.sh |

### Entered by the user
| Secret | Where it is entered | Used by |
|---|---|---|
| `zabbix_api_token` | option 1 (or `hydra test zabbix`) | holmes, portal |
| `ldap_bind_password` | option 1 | authelia |
| `smtp_password` | option 1 (if there is an SMTP user) | portal, intake |
| `proxy_key` | generated | Traefik (through `runtime/traefik/proxy-key.yml`, root-only) and the portal: the header that proves a request came through Traefik |
| `notify_webhooks` | `hydra notify webhook add <name>` (empty until then) | portal: webhook addresses, one per line `name url format` (they often carry a token) |
| `llm_api_key` | option 1 (may be empty) | holmes, portal |
| `kubeconfig` | option 1 (path to the file) | holmes |
| `netbox_ro_token` | option 4 | holmes, portal |
| `ai_cloud_key` | `hydra ai cloud` (test phase only) | portal (cloud AI relay) |
| `loadtest_zabbix_token` | `hydra loadtest token` (test Zabbix only) | loadtest |

### Rotating a password
- **Entered secret** (token, AD password): run option 1 or 4 again. By hand:
  `printf '%s' 'NEW' | sudo tee secrets/<name> >/dev/null`, then
  `sudo docker compose up -d --force-recreate <service>`.
- **Generated DB password:** delete the file, run option 1 (creates a new one and new
  SQL scripts), then change the password in the database too:
  - local PostgreSQL: `ALTER ROLE … PASSWORD …` through `docker compose exec postgres psql -U postgres`;
  - ClickHouse: run `out/clickhouse_init.sql` again (it contains `ALTER USER`).

---

## 5. Compose profiles

| Profile | Includes | When |
|---|---|---|
| *(no profile)* | traefik, authelia, portal, intake, holmes, superset(-init), vector, redis | always |
| `localdb` | postgres | PostgreSQL in a container |
| `localnetbox` | netbox, netbox-worker | NetBox in a container |
| `localch` | clickhouse | ClickHouse on the Hydra server |
| `localvllm` | vllm | LLM on the Hydra server, vLLM + NVIDIA GPU |
| `localollama` | ollama | LLM on the Hydra server, Ollama + NVIDIA GPU |
| `localollamacpu` | ollama-cpu | LLM on the Hydra server, Ollama without a GPU |
| `llmtunnel` | llm-tunnel | AI server at another site, through the tunnel (`LLM_TUNNEL=on`) |

At most one of the three LLM profiles is enabled. All of them are on the `hydra_data` network
under the same name `llm`, so HolmesGPT and the portal do not depend on the choice.

`COMPOSE_PROFILES` in `.env` decides which profiles run, so plain
`docker compose up -d/ps/logs` commands work without `--profile`.

**Enabling or disabling modules or local components:** run option 1 and change the choice.
While online, missing images are downloaded automatically. Without internet the images must be
in the offline bundle (check `offline-bundle/modules.txt` and `local.txt`); make the bundle on
a machine with internet (option 2). A disabled module is stopped
(`docker compose up -d --remove-orphans`), and its volumes stay until you delete them.

---

## 6. Networks and ports

| Network | Type | Who is in it |
|---|---|---|
| `hydra_edge` | bridge (outbound allowed) | Traefik and services that talk to other servers (portal, hydra-intake, HolmesGPT, Vector, Authelia) |
| `hydra_web` | bridge (outbound allowed) | Traefik, the portal, Superset and a local NetBox only — they believe `Remote-User`, so no other container may reach them; HolmesGPT reads NetBox through Traefik (`http://netbox-api:8083`, GET `/api/` only) |
| `hydra_internal` | **internal** (no way out) | PostgreSQL, Redis and the applications that use them |
| `hydra_data` | **internal** | local ClickHouse and local LLM (`llm`) + Vector, HolmesGPT, Superset, portal |

Ports open on the Hydra server:

| Port | Service | Who connects |
|---|---|---|
| 80/tcp | Traefik | redirect to 443 only |
| 443/tcp | Traefik | users, Zabbix (webhook) |
| 514/udp, 514/tcp | Vector | network devices, servers (syslog) — optional allowlist `LOG_SOURCE_CIDRS` |
| 8687/tcp | Vector | applications (JSON logs over HTTP) — same allowlist |
| `LLM_TUNNEL_PORT`/tcp (2222) | llm-tunnel *(only with `LLM_TUNNEL=on`)* | the AI server at another site (allow only its address on the firewall) |

Ports 8688/8689 (Vector) are reachable only inside Docker (portal and hydra-intake → Vector) and
require a password (`secrets/vector_ingest_password`).
The local ClickHouse (8123) and the local LLM (8000 / 11434) have **no published port**:
only containers on `hydra_data`, which has no way out of the host, can reach them.

---

## 7. Traefik (entry, TLS)

Files: `config/traefik/traefik.yml` (static) and `config/traefik/dynamic.yml`
(routes, Go template). Traefik has **no access to the Docker socket**: routes are in a file.
It runs without Linux capabilities except binding the low ports.

| Route | Service | Protection |
|---|---|---|
| `portal.HYDRA_DOMAIN` | portal:8080 | Authelia |
| `auth.HYDRA_DOMAIN` | authelia | — (sign-in page) |
| `portal.HYDRA_DOMAIN` + `POST /alerts/zabbix` (also `/webhook/zabbix`, and `keep-api.HYDRA_DOMAIN` + `POST /alerts/event/zabbix` for media types made before 2.0) | intake | **ipAllowList** `ZABBIX_SOURCE_CIDRS` + webhook key + rate limit |
| `superset.HYDRA_DOMAIN` | superset | Authelia |
| `netbox.HYDRA_DOMAIN` | netbox (only `NETBOX_MODE=local`) | Authelia |

Shared middleware:
- `strip-identity-headers` removes `Remote-User`/`Remote-Groups` sent by the client,
  so only Authelia sets these headers;
- security headers (HSTS, nosniff, CSP `frame-ancestors` only for its own domain and the portal).

**New certificate:** replace `certs/hydra.crt` / `certs/hydra.key`, then
`hydra restart traefik`.

---

## 8. Authelia (SSO, AD, 2FA)

File: `config/authelia/configuration.yml` (a template: values from the environment through
`{{ env "…" }}`, secrets through `AUTHELIA_*_FILE`).

- **Backend:** LDAP with `implementation: activedirectory`. Users sign in with their
  sAMAccountName, groups are read from `memberOf`. The service account password is read at
  start from `/run/secrets/ldap_bind_password` (`{{ secret … }}` in the template).
  `ldap://` always uses StartTLS (`LDAP_START_TLS`).
- **Without AD:** if `LDAP_URL` is empty or the AD password was not entered, Authelia uses
  the file `runtime/authelia/users.yml` with one local administrator
  (`HYDRA_ADMIN_USER`, default `admin`; member of both groups). The password is in
  `secrets/authelia_local_admin_password` (option 4 shows it); the file holds only its
  SHA-512 crypt hash. Once you enter AD (option 1), only AD is used.
- **Access rules** (`access_control`, default `deny`, checked in order):
  - `portal.` `/internal/*` → denied for everyone (only hydra-intake inside Docker uses it);
  - `portal.` `/settings*`, `/api/settings*`, `/downloads/*` → `Hydra-Admins` only;
  - all Hydra domains → `Hydra-Users` and `Hydra-Admins`;
- **Session:** a cookie for `HYDRA_DOMAIN`, so one sign-in works for all tools.
- **Identity:** after sign-in Authelia passes `Remote-User`, `Remote-Groups`, `Remote-Email`
  to the applications. NetBox, Superset and the portal sign the user in
  from them without a second password.

### Two-factor sign-in (TOTP)
`HYDRA_2FA` in `.env` (`off` | `admin` | `all`), then `hydra update`. TOTP works without
internet: the phone and the server compute the same code from the time (the server clock must
be correct — `hydra diag` checks it).

Registering a phone: the user signs in and chooses *Register device*; Authelia sends a
one-time code. Without SMTP the code is written to a file on the server:
```bash
hydra 2fa code             # shows the registration code
hydra 2fa reset <user>     # lost phone: the user registers the app again
```

---

## 9. hydra-intake (alerts, AI rule, email)

Everything about it: [modules/intake.md](modules/intake.md).

| What | Where |
|---|---|
| Code | `config/intake/intake.py` (Python standard library) |
| The alert question to the AI | `config/intake/alert_question.txt` (the alert fields are filled in; Re-analyze uses the same file) |
| Store | `runtime/intake/intake.db` (last state per event, jobs not done yet) |
| Settings | `AI_MIN_SEVERITY`, `INTAKE_ASK_GIVE_UP_MINUTES`, `MAIL_TO`, `LOADTEST_EMAIL`, `SMTP_*` |

### What it does with an alert
| Alert | What happens |
|---|---|
| every message (problem, update, recovery) | kept on disk, exact repeats dropped, the state into `hydra.alert_events` (Vector 8689), the basis for INCIDENTS and MTTR |
| a new problem at `AI_MIN_SEVERITY` or above (default Warning: Warning, Average, High, Disaster) | portal `POST /internal/ask` (answered "accepted" at once) → HolmesGPT in the portal's queue (one investigation per host) → the portal emails L2/L3 and archives the report (Vector 8688). A failed analysis → the portal's "AI analysis FAILED" email; portal unreachable for 15 min → the same email from hydra-intake |
| a load test host (Zabbix tag `environment=loadtest`) | the same; the portal limits the AI to a few alerts of each kind; email only to `LOADTEST_EMAIL` (none when empty) |

### Common changes
- **Recipients, sender:** `MAIL_TO`, `MAIL_FROM` through option 1.
- **Which alerts go to the AI:** `AI_MIN_SEVERITY` in `.env` (`information` … `disaster`), then `hydra update`.
  The Zabbix action must send at least that level.
- **The question to the AI:** `config/intake/alert_question.txt`, then `hydra update`.
- **Alert storms:** `ALERT_DEDUP_MINUTES` (default 15) in `.env`.

> Neither the portal nor hydra-intake holds a ClickHouse write account: reports and alert states go to
> ClickHouse through Vector, the only one that knows the `hydra_writer` password.

---

## 10. HolmesGPT (AI investigation)

| File | Contents |
|---|---|
| `config/holmes/config.yaml` | `max_steps` (overridden by `AI_MAX_STEPS`), paths to tools and skills, enabled/disabled built-in tools |
| `config/holmes/custom_toolsets.yaml` | Hydra tools: `zabbix`, `netbox`, `hydra-clickhouse` |
| `config/holmes/skills/<name>/SKILL.md` | standard procedures the AI follows; your own and edited ones: Settings → Skills (`runtime/skills/`) |
| `config/holmes/holmes-entrypoint.sh` | reads secrets from `/run/secrets` into variables for the tools |

Model and limits come from `.env`: `MODEL=openai/${AI_LLM_MODEL}`,
`OPENAI_API_BASE=${AI_LLM_BASE_URL}`, `OVERRIDE_MAX_CONTENT_SIZE=${AI_MAX_CONTEXT}`,
`OVERRIDE_MAX_OUTPUT_TOKEN=${AI_MAX_OUTPUT}`.

### Read-only guarantees
| Tool | Restriction |
|---|---|
| Zabbix | HTTP whitelist: only `POST` to `ZABBIX_API_PATH`. The Zabbix role allows only `*.get`. The real token is forced with `extra_headers`, so a header sent by the model is ignored |
| NetBox | HTTP whitelist: only `GET` on `/api/…`. Token without write rights |
| ClickHouse | `hydra_ro` with `readonly = 2 CONST`, time and memory limits locked |
| Kubernetes | ClusterRole `view` (no Secrets) |
| `bash`, `internet` | off in `config.yaml` |

### Skills (investigation procedures)
Standard pack in `config/holmes/skills/`: `l2_network`, `host_unreachable`,
`disk_space`, `linux_server`, `windows_server`, `postgresql`,
`mssql`, `web_service`, `vmware`, `kubernetes`, `hardware_oob` (PSU, fans, temperature, RAID,
ECC — from the iDRAC/iLO/IPMI data Zabbix already collects), `power_cooling` (UPS, PDU, cooling,
room sensors, with the racks they feed from NetBox), `storage` (NetApp, Pure, Ceph, SAN/FC),
`cross_correlation` (meta-skill: everything in the same rack/row/site and time window — finds a
shared cause; always used for Disaster), `metric_anomaly` (Zabbix baseline/anomaly triggers named
`Unusual:` with the tag `hydra=anomaly` — see zabbix-anomaly-triggers.md), `hydra_reports`.
Every incident skill follows the HolmesGPT skill structure: **1. Goal** (objective, scope,
mandate, expected outcome), a **checklist**, **2. Workflow** (Step 0 = planned maintenance in
Zabbix, then steps with Action / Look at / IF–ELSE interpretation and thresholds, last step =
30-day history), **3. Synthesize Findings** (signal → likely cause table, prioritization,
evidence required, confidence), **4. Recommended Remediation** (immediate, permanent,
verification, escalation, monitoring — the engineer acts) and the Verdict line.
A skill is about 2,000 tokens. With a small local model (`AI_MAX_CONTEXT=16384`) two skills plus
tool results fill the context quickly ("Compacting…" in the chat); with a bigger model set
`AI_MAX_CONTEXT` to 32768 or more. Your own edited copies (Settings → Skills, "standard · edited")
are not replaced by an update — use **Restore standard** to get the new text.
The AI picks a skill by its `description`; the alert question also names the matching skill
for each kind of alert. In the portal the right-hand SKILLS list shows the names (5 at a time,
scroll for more, the description as a tooltip); a click in an open incident sends
"Use the <skill> skill to investigate this incident.", in INVESTIGATION it is written into the box.

#### Skill editor (Settings → Skills, super admins)

| Action | What happens |
|---|---|
| **● On / ○ Off** | turned off = the AI does not see the skill at all |
| **Edit** | description (the AI chooses by it), rules, steps (Markdown). Editing a standard skill keeps your copy |
| **+ New skill** | starts from a template (checklist, planned work, steps, verdict). Name: `oracle_db` style |
| **Versions** | every save, with who and when; **View** and **Restore** (saved as a new version) |
| **Delete** / **Restore standard** | your skill is deleted / your edit of a standard one is thrown away — both stay in Versions |
| **Check rules** | instant, no AI: what Hydra knows about an incident (Zabbix groups, templates, tags, alert name, inventory) and which skills match |
| **▶ Run AI with this skill** | a new analysis of that incident, told to use this skill; the result appears on the incident card |

**Rules** (any one is enough; comma-separated; whole words, case-insensitive; `*` = any text): Zabbix host
group, Zabbix template, Zabbix tag (`service:postgres` or just `service`), alert name, inventory
kind (`vm`, `esxi`, `device`), inventory role, operating system (Zabbix host inventory or RVTools).
Before every alert analysis Hydra reads these facts (read-only Zabbix API, cached 5 min) and names
the matching skills in the question ("Skills for this alert"); without a matching rule the AI
picks by the descriptions as before. The standard skills come with **default rules**
(`config/holmes/skills/rules.default.json`: standard Zabbix 7 template names such as `Linux*`,
`PostgreSQL*`, `*iDRAC*`, `APC*`, and alert words such as "Link down", "on battery", "disk space");
they show "· default" in the list. Saving rules in the editor replaces them for that skill
(an empty set = no rules); **Restore standard** brings the defaults back. NetBox role/platform will be added as a rule once NetBox is
connected.

**Where it is stored** — `hydra update` never overwrites your work, and it is in every backup:

```
config/holmes/skills/          standard skills (git; updated by hydra update)
runtime/skills/user/           your skills and your copies of standard ones
runtime/skills/versions/       every saved version (last 50 per skill)
runtime/skills/state.json      which skills are off, rules
runtime/skills/active/         what HolmesGPT reads (rebuilt by the portal — do not edit by hand)
```

Changes work from the next question, without a restart (HolmesGPT reads the skill list at every
question). A new standard skill from an update appears within a minute.

### LLM: AI server or local container
HolmesGPT always uses an OpenAI-compatible API (`/v1`), so it does not matter whether vLLM or
Ollama is behind it, on an AI server or locally.

| Variant | Where the model is | Notes |
|---|---|---|
| AI server, vLLM | on the AI server | vLLM must have `--enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3` |
| AI server, Ollama | on the AI server | `OLLAMA_CONTEXT_LENGTH` ≥ `AI_MAX_CONTEXT`, `OLLAMA_HOST=0.0.0.0`; a model with the "tools" tag |
| Local vLLM | `models/hf/<VLLM_MODEL_DIR>/` (read-only) | `config/llm/vllm-entrypoint.sh` builds the parameters; `HF_HUB_OFFLINE=1`; API key from `secrets/llm_api_key` if present |
| Local Ollama | `models/ollama/` | default `qwen3.5:4b` (~3.4 GB); context 16384 on CPU / 32768 on GPU, `AI_MAX_OUTPUT=4096`; `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_NUM_PARALLEL` 1 on CPU / 4 on GPU |

**Changing the local LLM model:** while online run option 1 and enter the new name (the model
is downloaded before the start), or download it with option 2. For a model of another family
(not Qwen) with vLLM also set `VLLM_TOOL_PARSER` / `VLLM_REASONING_PARSER` in `.env` (see the
vLLM documentation for that model).

**Several GPUs (local vLLM):** `VLLM_EXTRA_ARGS=--tensor-parallel-size 2` in `.env`, then `hydra update`.

### Common changes
- **Length of an investigation:** `AI_MAX_STEPS` in `.env` (CPU 15, GPU 30).
- **Bigger context:** `AI_MAX_CONTEXT` (option 1), at most what the model and server support.
- **Kubernetes:** `K8S_ENABLED` + `secrets/kubeconfig` (option 1).

---

## 11. Vector (logs)

Files: `config/vector/vector.toml` and `config/vector/vector-entrypoint.sh`.

| Source | Address | Format |
|---|---|---|
| `syslog_udp` / `syslog_tcp` | `0.0.0.0:514` | RFC3164/RFC5424 |
| `http_logs` | `0.0.0.0:8687` | JSON (`host`, `severity`, `message`, …) |
| `ai_reports_in` | `:8688` (internal, password) | AI reports from the portal |
| `alert_events_in` | `:8689` (internal, password) | alert states from hydra-intake and the sync |

- **Guard** (`log_allow`, `log_guard`, generated at start from `.env`): drops senders outside
  `LOG_SOURCE_CIDRS` and limits each sender to `LOG_MAX_PER_MIN_PER_SOURCE` messages per minute.
- **Noise filter** (`drop_noise`, written at start from `LOG_MIN_SEVERITY`): default `info` keeps
  emerg … info and drops debug. Change in `.env`, then `hydra update`. `hydra.log_sources`
  (silent-source detection) counts every message before this filter.
- **Batched writes:** logs every 10 s or 5000 events; AI reports every 2 s. The buffer keeps
  data while ClickHouse is temporarily unavailable.
- **Secrets:** the `[secret.hydra]` backend reads from `/run/hydra-vector` (tmpfs), which
  `vector-entrypoint.sh` fills. Environment variables are not used in the configuration.

### Sending logs from devices

| Device | Setting |
|---|---|
| Linux (rsyslog) | `/etc/rsyslog.d/90-hydra.conf`: `*.* @@<hydra-ip>:514;RSYSLOG_SyslogProtocol23Format` → `systemctl restart rsyslog` |
| Windows | no built-in syslog: NXLog CE (`im_msvistalog` → `om_tcp` to `<hydra-ip>:514`, `to_syslog_ietf()`), or Zabbix `eventlog[]` items |
| Cisco IOS/NX-OS | `logging host <hydra-ip>`, `logging trap notifications`, `service timestamps log datetime msec`, `logging origin-id hostname` |
| ESXi / vCenter | `esxcli system syslog config set --loghost='tcp://<hydra-ip>:514'` (+ firewall ruleset) / VAMI → Syslog |
| Firewalls, iDRAC/iLO, UPS/PDU | "Syslog server" in their web UI: `<hydra-ip>`, port 514 |

- **Time zone:** the old syslog format (RFC 3164, rsyslog's default `@@host:514`) has no time zone,
  so a device on local time (e.g. CET) appears one hour off in Hydra. Use RFC 5424 —
  `;RSYSLOG_SyslogProtocol23Format` on rsyslog, `to_syslog_ietf()` on NXLog — or run devices on UTC.
- **Host name:** the name in the syslog header should be the Zabbix host name (the AI looks
  logs up by it); network devices: `logging origin-id hostname`.
- Check: the **LOGS** tab (a card per sending host), or `hydra diag logs`.

Example of sending a JSON log:

```bash
curl -X POST http://hydra.example.lan:8687/ -H 'Content-Type: application/json' \
  -d '{"host":"app01","app":"billing","severity":"err","message":"DB timeout"}'
```

---

## 12. ClickHouse (archive)

Source: `config/clickhouse/init_schema.sql` → rendered `out/clickhouse_init.sql`.

| Table / view | Kept for | Contents |
|---|---|---|
| `hydra.logs` | 90 days | syslog and JSON logs: `timestamp`, `host`, `source_ip`, `app`, `severity`, `message` … |
| `hydra.ai_reports` | 2 years | AI reports: alert, host, `ai_analysis`, model, `ai_tool_calls` (trail: which tools/queries the AI called), recipients |
| `hydra.ai_ratings` | 2 years | engineers' star ratings (1–5) of AI analyses, from the portal |
| `hydra.alert_events` | 2 years | every state change of a Zabbix alert; `severity` (severity class: low … critical) and `zabbix_severity` (the original Zabbix level — the class merges Average and Warning) |
| `hydra.log_sources` | 30 days | activity of log sources per minute (before the noise filter) — for the *Log Source Alert* |
| `hydra.v_incident_mttr` | — | incident duration (problem → recovery) |
| `hydra.v_daily_alerts` | — | number of alerts per day and severity |
| `hydra.v_daily_log_volume` | — | number of logs per day and host |
| `hydra.v_ai_ratings` | — | latest rating per incident (`rating`, `rated_by`, `last_rated_at`, `host`, `alert_name`) |

| Account | Rights | Profile |
|---|---|---|
| `hydra_writer` | INSERT only into the Hydra tables (no DELETE/ALTER), only from `HYDRA_SERVER_IP` | async insert, 4 GB memory |
| `hydra_ro` | SELECT on `hydra.*`, only from `HYDRA_SERVER_IP` | `readonly = 2 CONST`, 120 s / 8 GB / 500 000 rows |
| `hydra_rating` | INSERT only into `hydra.ai_ratings` (portal) | writer profile |

### Local container (`CLICKHOUSE_MODE=local`, profile `localch`)
- The `clickhouse` container is only on `hydra_data` (no way out, no published port).
- The administrator is `default`, with the password from `secrets/ch_admin_password`. Only
  install.sh and backup.sh use it: after the start the schema `out/clickhouse_init.sql` is applied automatically.
- The Hydra accounts have `HOST ANY` instead of an IP address, because they are reached only
  from the isolated network.
- Data: Docker volume `clickhouse_data` or the folder from `CLICKHOUSE_DATA_DIR`
  (recommended: a large disk). Server settings: `config/clickhouse/local-server.xml`.
- Queries from the command line:
  ```bash
  sudo docker compose exec clickhouse clickhouse-client \
    --password "$(sudo cat secrets/ch_admin_password)" --query "SELECT count() FROM hydra.logs"
  ```
- **Moving from local to a Storage server:** prepare the Storage server (INSTALL §3),
  move the data (e.g. `BACKUP`/`RESTORE` or `INSERT … SELECT FROM remote(…)`), then
  option 1 → "Separate Storage server".

**Changing the retention** (on the Storage server or in the local container):

```sql
ALTER TABLE hydra.logs MODIFY TTL toDateTime(timestamp) + INTERVAL 180 DAY DELETE;
```

Change `config/clickhouse/init_schema.sql` too, so a new installation has the same retention.
Partitions are daily (logs) and monthly (reports), and `ttl_only_drop_parts` drops whole
partitions, which is cheap even on an HDD.

---

## 13. NetBox

### Local (`NETBOX_MODE=local`, profile `localnetbox`)
- Sign-in through Authelia headers (`REMOTE_AUTH_*`). The user is created at the first
  sign-in, and the groups are synchronized from AD.
- Members of `LDAP_ADMINS_GROUP` become **superuser and staff**. Others get an account without
  permissions, which an admin grants under *Admin → Permissions*.
- Extra settings: `config/netbox/extra.py` (manual, then `hydra restart netbox`).

### Existing (`NETBOX_MODE=external`)
- Hydra only reads it: HolmesGPT with the token from `secrets/netbox_ro_token`, and the portal
  checks `/api/status/`.
- No `netbox.` route is created. The portal links to `NETBOX_WEB_URL`.

**Switching local ↔ existing:** option 1 → NetBox choice, then option 4 → new token.

---

## 13a. Inventory (RVTools / device lists) — without NetBox

A pipeline stage between the alert and the AI: **Zabbix → hydra-intake → Inventory → AI**. Before every AI
question Hydra adds a short "Inventory" section: what the host is, where it runs (ESXi host, cluster,
datastore and how full it is), snapshots, VMware Tools, and which neighbours on the same ESXi host
also have an open alert. The AI can also query `hydra.inventory` itself. It works without NetBox;
with NetBox both are used.

**Import (Settings → Inventory, super admins):**

| File | Recognised by | What Hydra takes |
|---|---|---|
| RVTools `.xlsx` (File → Export all to xlsx) | sheet `vInfo` | vInfo (VMs), vHost (ESXi), vDatastore, vNetwork (IPs, MACs), vSnapshot, vTools |
| Any other Excel `.xlsx` or CSV | a header row with `name` (or hostname, device…) | name, ip, role, site, rack, vendor, model, serial, os, notes |

- **Device list template**: button in the card (CSV). Serbian column names work too (ime, uloga, lokacija, proizvodjac, napomena…).
- **Replacing**: the same vCenter (RVTools) or the same file name (lists) replaces the previous import. Different file names are added (e.g. `network.xlsx`, `storage.csv`, `ups.xlsx`).
- **Remove**: takes a scope out of the current inventory; the history stays in ClickHouse (1 year).
- **Outdated**: older than `INVENTORY_MAX_AGE_DAYS` (default 14) → the INVENTORY tile turns yellow and the AI is told the data may be old. Upload a fresh export regularly.
- Old `.xls` is not supported — save as `.xlsx` or CSV. Max 80 MB per file.
- Templates in RVTools are skipped. Data is stored in `hydra.inventory` / `hydra.inventory_imports`.

## 14. Superset (reports)

- Image `hydra-aiops/superset:6.1.0-clickhouse` (built in option 1 or option 2) with the drivers
  `clickhouse-connect` and `psycopg2`.
- `superset-init` on every start: migrations, admin (`HYDRA_ADMIN_USER`), roles and the
  database **"Hydra ClickHouse"** (account `hydra_ro`; `?secure=true` with `CLICKHOUSE_SECURE`).
- Sign-in through Authelia headers (`AUTH_REMOTE_USER`). New users get the role **Gamma**
  (view), and an admin grants more under *Settings → List Users*.
- Settings: `config/superset/superset_config.py` (manual, then `hydra restart superset`).

### Example queries for dashboards (SQL Lab → *Save as dataset*)

```sql
-- MTTR per day (minutes)
SELECT toDate(started_at) AS day, round(avg(time_to_resolve_min), 1) AS mttr_min, count() AS incidents
FROM hydra.v_incident_mttr GROUP BY day ORDER BY day;

-- Noisiest hosts in the last 7 days
SELECT host, count() AS logs, countIf(severity <= 3) AS errors
FROM hydra.logs WHERE timestamp > now() - INTERVAL 7 DAY
GROUP BY host ORDER BY errors DESC LIMIT 20;

-- AI reports and average rating per week
SELECT toStartOfWeek(r.created_at) AS week, count() AS reports, round(avgIf(v.rating, v.rating > 0), 2) AS avg_stars
FROM hydra.ai_reports AS r LEFT JOIN hydra.v_ai_ratings AS v ON v.zabbix_event_id = r.zabbix_event_id
GROUP BY week ORDER BY week;
```

> Columns of the `v_incident_mttr` view: `zabbix_event_id`, `alert_name`, `host`, `severity`,
> `started_at`, `resolved_at`, `time_to_resolve_sec`, `time_to_resolve_min`.

---

## 15. Portal

`https://portal.HYDRA_DOMAIN` is the home page: the six severity tiles, and
below them the tabs **INCIDENTS · INVESTIGATION · LOGS · PIPELINE · INTEGRATIONS · SETTINGS** (one sixth each,
like the tiles). One page is open at a time, below the tabs; the browser remembers the last one,
and a link can open one directly (`/#pipeline`). Keyboard: ← → between tabs. A blinking dot on
INVESTIGATION = the AI is working (details in the tooltip). While LOGS is open, the six tiles on top count the
machines by log state instead — **NEW KIND · SURGE · STOPPED · ERRORS · WARN · SILENT · OK**, each machine in one
tile (its most serious state); a click shows only those machines and a second click keeps it; a click on the LOGS
tab (or ✕) shows every machine again. In INCIDENTS the same: every open incident of every level, newest first; a
level tile shows only that level, the INCIDENTS tab shows them all again. **LOGS** is a **table (or CARDS — the switch is remembered in the browser), one entry per machine**
that sent logs in the last 24 h. By default only **suspicious** machines are listed (*ALL* shows every one),
the most serious first: a new kind of record or a surge (from the unusual-log check), a regular record
that stopped, errors, a machine that went silent longer than `SILENT_LOG_MINUTES`, warnings. Each row
says **what** is suspicious (the record, numbers and IPs masked), **when** (since when, or first – last
time in the last hour) and **how many** (times, or per hour against the usual rate), with errors,
warnings, lines and kinds of records in the last hour and the time of the last log. Search by name or
IP; the *Machine*, *Err · warn* and *Last log* headers sort (click again: most suspicious first).
A click on a row opens the details **under that row**: Hydra's own count first (not AI: totals and the
most frequent records, problems first), then **Summarize** asks the AI to merge duplicates,
leave out routine noise and list the real problems; ask anything else below. No raw lines are
shown — the AI reads them from `hydra.logs` when it needs them. When Hydra **cannot read** the alerts (ClickHouse down or not configured, or the query fails), INCIDENTS says so
in a red line at the top (`incidents_error` in `/api/status`): an empty list then does not mean "all quiet" — check
Zabbix directly. When everything works and nothing is open, the list is simply empty. **INCIDENTS** has a search box:
**OPEN** filters the open incidents as you type; **ALL · 90 D** searches the archive (open,
resolved and closed) and shows the saved AI report with a chat. The SYNC text appears only
when a sync fails (the button tooltip has the last result). SETTINGS is shown to super admins
only (`/settings` opens it too). A click on a severity tile opens INCIDENTS filtered by that level.

| File | Role |
|---|---|
| `config/portal/server.py` | starts the portal (background loops + HTTP server); Python standard library only |
| `config/portal/*.py` | the portal by area, one file each: `core` (settings, secrets, ClickHouse helpers, roles), `checks` (component checks, status round), `incidents`, `incident_actions`, `ai_queue` + `holmes` (AI queue, HolmesGPT stream), `zabbix_sync`, `memory`, `inventory_api` (+ `inventory.py` reader), `skills_api` (+ `skills_store.py`), `unusual` (+ `log_anomaly.py`, Drain3), `logs_api`, `users`, `settings_api`, `http_app` (routes and checks of every request); the first lines of each file say what it does |
| `ui/src/` (Svelte) → `config/portal/static/ui/hydra-ui.js`, `hydra-ui.css` | the whole page: tabs, incidents, chat, logs, map (SVG), settings, demo data. Built on a dev computer, see `ui/README.md`; the built files are in git, so the server needs no Node |
| `config/portal/static/index.html`, `app.css` | the empty page that loads the app; the shared look (all tabs) |
| `config/portal/static/theme.js` | themes (loaded first, so the colors do not "flash") |

### Memory of earlier cases
Nothing is trained: Hydra looks up what engineers already said about the same kind of alert.

1. **Rate** an analysis with the stars (INCIDENTS → open the card). A field appears under the stars:
   *what was really wrong* (1–2 stars) or *what fixed it* (optional) — **Save note**. Stars and note
   go to `hydra.ai_ratings` (the latest row per event wins; the account `hydra_rating` may only insert).
2. **The next alert of the same kind** — the same alert name with any numbers (port, disk, %), so
   `Interface Gi1/0/5: Link down` also finds `Gi1/0/24`; the same host first — gets in its AI question a
   section *Earlier similar cases*: up to 3 correct ones (4–5 stars) as hints, up to 2 wrong ones
   (1–2 stars) as a warning not to repeat that conclusion, each with the engineer's note. Last 365 days.
   This is added for Zabbix alerts and for **Re-analyze**.
3. **The incident card** shows the same cases as a *HYDRA · MEMORY* message, and the chat gets them too.

4. **By meaning (semantic memory).** Every rated analysis is also remembered as a **vector**: a small
   embedding model (`EMBED_MODEL`, default `nomic-embed-text` in the local Ollama) turns
   "alert + host + cause found + engineer's note" into numbers, stored in `hydra.case_vectors`
   (ClickHouse; written by the portal in the background, again when the rating or note changes).
   A new alert is turned into a vector too, and the closest earlier cases are found with
   `cosineDistance` — so *"Windows Update service terminated"* can find *"wuauserv stopped after
   patching"*. These fill the places left after the same-name cases and are marked *another alert,
   N % similar meaning*. No model (none in Ollama, external AI without `EMBED_URL`) → by name only.

Log: `hydra logs portal | grep memory` (which earlier events were used, `~81%` = found by meaning;
`semantic memory: N rated case(s) remembered`). `AI_MEMORY=off` turns it all off,
`AI_MEMORY_SEMANTIC=off` only the search by meaning.

### Unusual logs (Log Pattern Alert)
Hydra compares every device with **its own** last days (`LOG_ANOMALY_DAYS`, default 7). No AI and no
training: counting, plus Drain3 to merge records that differ only in a word.

| Finding | When |
|---|---|
| **New kind of log record** | the device sends a record it did not send in the last days, at warning level or worse (often the first sign of a failure: power supply, disk, fan) |
| **Log surge** | a record arrives ≥ 10× more often than usual and at least 50 times (e.g. failed logins, a flapping port) |
| **Regular record stopped** | a record that came every hour (heartbeat, backup OK) stopped, while the device still sends other logs |

How it works:
1. ClickHouse counts every kind of record per device per hour by itself (`hydra.log_patterns_hourly`,
   a materialized view on `hydra.logs`; IPs, ids and numbers replaced — the same rule as LOGS; hour =
   arrival time, so wrong device clocks do not matter). Created by `hydra update`; the first run also
   fills the last 8 days from the logs already stored.
2. Every `LOG_ANOMALY_EVERY_MIN` minutes the portal reads that small table (the window = the previous
   full hour and the current one) and finds candidates.
3. **Drain3** (vendored in `config/portal/vendor/drain3`, MIT) groups the device's records into
   templates: `EXT4-fs error (device sda0)` and `(device sda1)` are one record; a variant of a record the
   device already sends (another port, disk or user) is **not** reported as new.
4. Each finding is a card in INCIDENTS (*Log Pattern Alert*, at most 5 per device and 50 in total) and a
   row at the top of LOGS. Open the card: Hydra's count first, then ask the AI to explain it
   (the AI is not started by itself — CPU time is kept for Zabbix alerts). A card disappears when the
   record is no longer unusual (a new one becomes "known" after about 2 hours).
5. Devices with less than one day of history are not checked (everything would look new). A device
   that is completely quiet is a *Log Source Alert* instead.

**In the portal** (super admins):
- **PIPELINE → block Drain3 (H/16)**, under ClickHouse: how many unusual now, when it last checked; a dot
  travels ClickHouse → Drain3 on every check. Click: devices checked, candidates, how many were only
  variants of known records, templates, duration — and **Settings ⚙**.
- **SETTINGS → Unusual logs (Drain3)**: every value above as a form (on/off, days, levels, surge,
  stopped, limits, the Drain3 similarity slider, words to never report as chips), **Save** (works from
  the next check, no update), **Check now**, **Back to defaults** (the `.env` values). **Try Drain3 on a
  machine**: choose a device and a similarity, see how its records of the last 24 h become templates
  (`<*>` = the word that differs) before you change anything. Values saved here are kept in
  `runtime/portal/log_anomaly.json` (in backups, kept by updates); `.env` stays the default.

Too many cards? Put routine words into `LOG_ANOMALY_IGNORE` (or the chips in Settings), raise `LOG_ANOMALY_SURGE_RATIO`, or set
`LOG_ANOMALY_NEW_SEVERITY=3` (only errors and worse). Log: `hydra logs portal | grep "unusual logs"`.

### How it works
1. Every 10 s the server checks the components inside Hydra (health, latency) and reads numbers
   from ClickHouse as `hydra_ro`. Other servers (Zabbix, SMTP, AD, SIEM, AI server) are checked
   once a minute, so their logs are not flooded.
2. The browser reads `GET /api/status` every 10 s (cached, no load on the sources) and pauses
   while the tab is hidden.
3. Dots on the links move **only when a number changes**: a new alert, a new AI report. The log
   flow follows the number of logs per minute. There are no invented animations.
4. **INCIDENTS**: Zabbix events whose last state is "problem" (last 7 days), sorted by severity,
   with Zabbix colors, and the HolmesGPT analysis of each. Data: `hydra.alert_events` and
   `hydra.ai_reports` (account `hydra_ro`). Ratings (1–5 stars) go to `hydra.ai_ratings` with
   the `hydra_rating` account; host and alert name come from the portal's own incident list.

### `GET /api/status` — fields
| Field | Description |
|---|---|
| `overall` | `ok` / `warn` / `down` |
| `problems` | number of components that are not OK |
| `services.<id>` | `state`, `latency_ms`, `detail` for: zabbix, keep, holmes, vllm, netbox, vector, clickhouse, superset, authelia, email, ad, k8s, devices, siem |
| `metrics` | `logs_per_min`, `logs_total`, `alerts_15m`, `alerts_active`, `alerts_firing_total`, `alerts_high_total`, `ai_reports_today`, `ai_reports_total`, `last_ai_report_ts`, `last_high_alert_ts` |
| `urls` | links for clicking the tiles |
| `modules`, `k8s_enabled`, `netbox_mode` | what is enabled (grey tiles for disabled) |
| `incidents` | current incidents (up to 50): `id` (Zabbix event), `trigger_id`, `name`, `host`, `host_ip`, `environment`, `severity` (Zabbix level), `started_ts`, `last_ts`, `occurrences` and `history` (same trigger in the last 30 days), `ai_analysis` (HolmesGPT, up to 6000 characters), `ai_ts`. Silent log sources are added as `kind: "silent"`. |
| `severity_counts` | number of active problems per Zabbix level (the severity tiles) |
| `holmes_queue` | slots, running and waiting questions (chat + alerts) |
| `is_admin` | whether the user may open Settings |
| `age_s` | age of the data in seconds |

Other portal APIs: `GET /api/skills` (HolmesGPT skills), `POST /api/ask/stream` (chat question,
NDJSON), `POST /api/rating` (star rating), `GET /api/settings` (admins only: values from `.env`,
which contains no passwords, and the backup status), `GET /downloads/zabbix-hydra.yaml`
(admins only: Zabbix media type with this Hydra's URL and key), `POST /internal/ask` (hydra-intake only,
needs the HolmesGPT key; blocked by Authelia for browsers).

### Settings
The portal uses variables from `.env` (as `env_file`, read-only) and the secrets
`ch_ro_password`, `ch_rating_password`, `holmes_api_key`, `zabbix_webhook_key` and
`llm_api_key`. The refresh interval (`REFRESH_SECONDS`) and the probe timeout (`PROBE_TIMEOUT`)
are at the top of `config/portal/core.py`.

### The AI in the portal (INVESTIGATION)
The portal asks HolmesGPT through `POST /api/ask/stream` (NDJSON, one event per line) and shows
the investigation steps live: which tool runs, the exact query and a short result.

| What | How |
|---|---|
| **Queue** | a local CPU model answers one question at a time (`OLLAMA_NUM_PARALLEL`); chat questions and Zabbix alerts wait in one queue, shown in the chat and the header (HOLMESGPT BUSY · N min · K WAITING). More at once (GPU): `hydra ai parallel <n>`. |
| **STOP** | closes the connection; the portal also stops HolmesGPT (after the current model step). |
| **MODE: FAST / DEEP** | `behavior_controls`: fast = no planning phase; deep = HolmesGPT plans first. Remembered in the browser. |
| **Answer display** | Markdown (headings, lists, tables, code) is parsed into data and drawn as text only (no HTML from the AI is ever used); COPY buttons. |
| **Older HolmesGPT** | if it sends no events (no SSE), the portal shows the whole answer at once. |
| **Approving actions** | does not exist: HolmesGPT is read-only; if it ever asked for approval, the investigation is stopped. |

Limits: question up to 4000 characters, request up to 2 MB, answer waits up to 10 minutes of silence.
New skill: **Settings → Skills → + New skill** (no restart).

### Security
- runs as `nobody` (65534), `read_only`, no Linux capabilities, with a memory limit;
- `POST` only from the portal's own page (`Origin`/`Referer` checked against `Host`, CSRF
  protection); `/internal/ask` only with the HolmesGPT key; everything else returns 405;
- Settings and downloads: admins only — checked by Authelia **and** by the portal (`Remote-Groups`);
  the request path is read exactly as Authelia sees it (no `;` tricks);
- strict CSP (no external scripts or fonts, `frame-ancestors 'self'`);
- behind Authelia sign-in: only `Hydra-Users` and `Hydra-Admins` see it.

### Demo mode
`?demo=1` shows invented data marked **DEMO DATA**. Nothing is read from the server, so it is
useful for presentations.

### Adding a new tile — manual
1. `ui/src/pipeline/nodes.js` → the `NODES` array: a new object (`id`, `code`, `name`, `group`,
   `x`, `y`, `role`, `where`, `ports`). Groups/colors: `src` cyan, `alert` pink, `ai` purple,
   `data` blue, `auto` yellow.
2. Same file → the `EDGES` array: links (`from`, `to`, `kind: "flow"` or `"ro"`).
3. `config/portal/checks.py` → a new check in `collect()` and a link in `tool_urls()`.
4. Build the UI (`cd ui && npm ci && npm run build`), commit, then `hydra update` and Ctrl+F5.

**PIPELINE** shows the tools with a web page on top (NetBox, Superset, Zabbix — the cards of the former WEB tab,
unchanged), then a line, then this map. An old link to `/#web` opens PIPELINE.

---

## 15a. INTEGRATIONS (who is told, webhooks, export)

The INTEGRATIONS tab only **shows**; everything is changed on the server, and nothing needs a restart.

**Who gets the email of an analysed alert** — `runtime/notify/notify.conf` (made from
`config/notify/notify.conf.example` at install; kept by `hydra update`, in every backup). Edit: `hydra notify edit`,
check: `hydra notify`, try: `hydra notify plan high web01 "Linux servers"`. One rule per line:

```
email   level=disaster                          to=noc@example.lan,l3@example.lan
email   level=high group="Linux servers"        to=l2-linux@example.lan
email   level=warning days=mon-fri hours=08-16  to=noc-day@example.lan
email   level=warning hours=16-08               to=noc-night@example.lan
webhook level=high name=mattermost
```

| Key | Meaning |
|---|---|
| `level` | lowest Zabbix level: `information`, `warning`, `average`, `high`, `disaster` (default: every level) |
| `group` | Zabbix host group, `*` and `?` allowed, quotes for spaces (read-only API, cached 5 min) |
| `host` | host name, `*` and `?` allowed |
| `days` | `mon-fri`, `sat,sun`, … — `hours` `08-16` = 08:00 to 15:59, `22-06` over midnight (server time zone `TZ`) |
| `to` | addresses of an `email` rule; `name` = the webhook of a `webhook` rule |

Every matching rule counts: the email goes to all their addresses together, every matching webhook is called. When
**no email rule** matches, the email goes to `MAIL_TO`, so an alert is never left without one. A wrong line is
shown in the tab and by `hydra notify`; the other lines still count. Load test alerts go only to `LOADTEST_EMAIL`
(no rules, no webhooks). hydra-intake's own "AI analysis FAILED" email (when the portal never takes an alert) goes
to `MAIL_TO`.

**Webhooks** — `hydra notify webhook add <name> [text|json]` asks for the address without showing it and keeps it in
`secrets/notify_webhooks` (the tab shows only the server name). `text` sends `{"text": "<subject + analysis>"}`
(Mattermost, Slack, Rocket.Chat, Teams incoming webhooks); `json` sends every alert field and the analysis, for a
ticket system or a SIEM. `hydra notify test <name>` sends a test; `hydra notify webhook list | remove <name>`.

**Delivery log** — every email and webhook: time, to whom, the alert, the result (`accepted by the SMTP server`,
`HTTP 200`, or the error). In `runtime/portal/deliveries.jsonl` (about the last 10 000).

**Export** — the incidents of the last 1, 7, 30 or 90 days with their newest AI analysis as CSV (UTF-8, opens in
Excel; read-only, `hydra_ro`). Link: `/api/export/incidents.csv?days=7`.

---

## 16. PostgreSQL and Redis

### PostgreSQL
- **Local** (profile `localdb`): `config/postgres/init/10-create-databases.sh` creates on the
  first start the databases and accounts `netbox`, `keep`, `superset`, `authelia`,
  each with its own password from `secrets/`.
- **External:** `out/postgres_external_init.sql` is run by the DBA. `PG_HOST`/`PG_PORT` in `.env`.
- Network `hydra_internal` only, no published port.

```bash
sudo docker compose exec postgres psql -U postgres -c '\l'
```

### Redis
- Version 7.2 (BSD license), password `redis_password`, only `hydra_internal`.
- Used by NetBox (cache and queues), Superset (cache), Authelia (sessions).

---

## 17. Backups

`backup.sh` (commands `hydra backup`, `hydra backup list`, `hydra restore <file>`). It runs
automatically before every `hydra update` (`BACKUP_ON_UPDATE`) and every night at 02:17
(`BACKUP_DAILY`, `/etc/cron.d/hydra-backup`).

| In the backup | How |
|---|---|
| `.env`, `secrets/`, `certs/`, `runtime/` | files |
| PostgreSQL (local) | `pg_dumpall --clean` |
| `authelia_data`, `netbox_*` | tar of the Docker volumes |
| local ClickHouse | `ai_reports`, `alert_events`, `ai_ratings`, `log_sources` (Native format); `logs` only with `BACKUP_CLICKHOUSE_LOGS=true` |

Not included: an external PostgreSQL or ClickHouse (backed up where they run) and `models/`.
The archive is `chmod 600` in `BACKUP_DIR` (root only); the newest `BACKUP_KEEP` are kept. The
portal shows the status under **Settings → Backups** (from `runtime/backup/status.json`, no
secrets). The portal has no backup button on purpose: it has no access to Docker.

`hydra restore <file>` asks first, makes a backup of the current state, stops Hydra, restores the
files, volumes and databases and starts everything again.

---

## 18a. Users and roles (Settings → Users)

Only **super admins** see Settings (and so the Users page). The installation account `admin` is always a super admin.

| Role | Group | Can |
|---|---|---|
| Super admin | `Hydra-SuperAdmins` | everything, Settings, Users, Zabbix media type download |
| Admin | `Hydra-Admins` | incidents, AI, re-analyze, **Dismiss** |
| User | `Hydra-Users` | incidents and AI, no Dismiss |

**Local accounts** (no Active Directory):

- **Settings → Users → + Add user**: username, name, e-mail, role. Hydra makes a password and shows it **only once** — give it to the person.
- **Password** column: **Change** in your own row (current + new password, min. 10 characters) — the installation `admin` too; **Reset** for the others (a new one shown once). Admins and users without Settings ask a super admin for a Reset.
- Installation `admin` changed in the portal: `hydra update` keeps that password. Forgotten → `hydra admin-reset`, then `hydra update`: the password from `secrets/authelia_local_admin_password` works again.
- **Reset password**, **Disable** (blocks sign-in, keeps the account), **Delete** (second click confirms), role change in the list.
- Accounts live in `runtime/authelia/users.yml`, below the line `# --- USERS ADDED IN THE PORTAL`. Authelia reloads the file by itself (no restart). `hydra update` keeps these accounts; only the installation `admin` is rewritten.
- Several people can be signed in at the same time; each has their own session.

**Active Directory**: the Users page only shows which AD groups give which role. Add people to the groups in AD. The super admin group is `HYDRA_SUPERADMINS_GROUP` in `.env`.

## 18. What needs a restart

| Change | Command |
|---|---|
| `.env` (anything) | `hydra update` (recreates only the affected containers) |
| `versions.env` | `hydra update` (pulls new images), then option 2 (new offline bundle) |
| local / separate server choice (LLM, ClickHouse) | option 1 |
| `VLLM_EXTRA_ARGS`, `OLLAMA_*`, local LLM model | `hydra update` |
| a secret in `secrets/` | `sudo docker compose up -d --force-recreate <service>` |
| `config/traefik/dynamic.yml` | nothing (`watch: true`); if `.env` variables change: `hydra restart traefik` |
| `certs/hydra.*` | `hydra restart traefik` |
| `config/authelia/configuration.yml` | `hydra restart authelia` |
| `config/intake/*` (the alert question), `AI_MIN_SEVERITY` | `hydra update` |
| HolmesGPT config/tools/skills | `hydra restart holmes` |
| `config/vector/*` | `hydra restart vector` |
| portal (`server.py`, `static/`) | `hydra restart portal` (static files: Ctrl+F5 is enough) |
| `config/superset/superset_config.py` | `hydra restart superset` |
| `config/netbox/extra.py` | `hydra restart netbox` and `netbox-worker` |

After `git pull` the simplest is always `hydra update`: it restarts only the services whose files changed.

---

## 19. Troubleshooting

> More detail, step by step: **[troubleshooting.md](troubleshooting.md)**.

| Symptom | Cause / fix |
|---|---|
| Cannot sign in, AD is not set up | sign in with the local admin: user `HYDRA_ADMIN_USER` (default `admin`), password from option 4 |
| "403 Forbidden" after sign-in | the user is not in `Hydra-Users`/`Hydra-Admins` (or Settings for a non-admin) |
| Sign-in fails | `hydra logs authelia`: bind DN/password, LDAPS certificate (`certs/trusted/`), `LDAP_TLS_SERVER_NAME` |
| Zabbix test → 403 | the Zabbix server IP is not in `ZABBIX_SOURCE_CIDRS` |
| Zabbix test → 401 | wrong `hydraKey` (download the media type again from Settings) |
| Zabbix test → SSL error | Zabbix does not trust Hydra's certificate (INSTALL §13B) |
| No email although the alert is in INCIDENTS | below `AI_MIN_SEVERITY`, or SMTP: `hydra logs intake`, `hydra logs portal` |
| Email "AI analysis FAILED" | `hydra errors holmes`; option 3 (LLM, tool calling); during alert storms the queue may wait too long |
| Portal: ClickHouse red | Storage server: `hydra_ro` does not exist or the Hydra server IP ≠ `HYDRA_SERVER_IP`; local: `hydra logs clickhouse`, run option 1 again |
| Local vLLM does not start ("could not select device driver nvidia") | no nvidia-container-toolkit: install it, `sudo nvidia-ctk runtime configure --runtime=docker`, restart Docker |
| Local vLLM: "model not found in /models" | the model is not in `models/hf/<VLLM_MODEL_DIR>/`: option 1 (online) or copy `models/` |
| Local vLLM: "CUDA out of memory" | smaller `AI_MAX_CONTEXT` or `VLLM_EXTRA_ARGS=--gpu-memory-utilization 0.85` |
| Local Ollama: analysis cut off or meaningless | context too small: `AI_MAX_CONTEXT` (= `OLLAMA_CONTEXT_LENGTH`); on CPU choose a smaller model |
| Image download: red line | the reason is printed below; usually a wrong version in `versions.env` or no internet |
| Portal: no dots on the map | no new events (this is correct); `?demo=1` for a demo |
| No logs in ClickHouse | firewall 514; `LOG_SOURCE_CIDRS`; severity > 5 is dropped; `hydra logs vector` |
| A service restarts again and again | `hydra diag` → "stopped for using too much memory" → raise `MEM_<SERVICE>` in `.env` |
| Container "permission denied" on `/run/secrets` | `sudo chmod 700 secrets && sudo chmod 644 secrets/*` |

Useful commands:

```bash
hydra ps
hydra logs <service> -f
hydra diag quick
hydra test links
```
