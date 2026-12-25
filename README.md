# Hydra AIOps 2.0

A local, open-source AIOps platform for an **air-gapped data center**.
It is built for L2/L3 teams.

```
Zabbix alert ─► Keep (deduplicates, groups) ─► HolmesGPT (AI investigation, READ-ONLY)
             ─► email to L2/L3  +  archive in ClickHouse ─► reports in Superset
```

**The AI never changes anything on the infrastructure.** Every account it uses is
read-only. The engineer reads the report and decides what to do next.

> **Documentation:**
> - **[docs/INSTALL.md](docs/INSTALL.md)**: step-by-step installation (server preparation, AD, Zabbix, vLLM, ClickHouse, every installer question, Zabbix webhook, tests, isolation, backup)
> - **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**: reference for every setting (`.env`, secrets, profiles, each component, portal, Rundeck, StackStorm, what needs a restart)
> - **[docs/ZABBIX_INTEGRATION.md](docs/ZABBIX_INTEGRATION.md)**: Zabbix ↔ Keep ↔ Hydra step by step: read-only API account, "Hydra Keep" media type, action, sync, testing, moving to another Zabbix
> - **[docs/ZABBIX_ANOMALY_TRIGGERS.md](docs/ZABBIX_ANOMALY_TRIGGERS.md)**: unusual metrics in Zabbix (baselinewma, baselinedev, trendstl): ready trigger recipes and how Hydra and the AI handle them
> - **[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)**: the most common problems with installation, access and sign-in, with exact steps to fix them
> - **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**: diagrams, flows and all port tables
> - **[docs/TESTING.md](docs/TESTING.md)**: Hydra's own tests (`hydra selftest`): what is checked, levels, how to run them
> - **[CHANGELOG.md](CHANGELOG.md)**: what version 2.0 contains and its known limits

![Hydra portal — incidents with HolmesGPT analysis (demo data)](docs/img/06-portal.png)

*The home page (`https://portal.<domain>`): components are tiles, links are data
flows. Dots move only when something really happens (a new alert, a new AI
analysis, new logs). Clicking a tile opens the tool; tiles without a web UI show
details. The picture is from demo mode (`?demo=1`).*

---

## Contents

1. [Servers](#1-servers)
2. [Tools and what each one does](#2-tools-and-what-each-one-does)
3. [Order of communication](#3-order-of-communication)
4. [Network ports and firewall rules](#4-network-ports-and-firewall-rules)
5. [Before installation](#5-before-installation-checklist)
6. [Installation (online → offline)](#6-installation-online--offline)
7. [After installation](#7-after-installation)
8. [Security](#8-security)
9. [Daily operation and maintenance](#9-daily-operation-and-maintenance)
10. [Troubleshooting](#10-troubleshooting)
11. [Repository layout](#11-repository-layout)
12. [Licenses](#12-licenses)

---

## 1. Servers

| Server | Role | What runs on it |
|---|---|---|
| **AI server** (existing) | AI inference | vLLM + **Qwen3.6-35B-A3B** on NVIDIA H200, OpenAI-compatible API on `:8000/v1`; **Ollama** (`:11434/v1`) also works |
| **Hydra server** | Hydra AIOps (this repository) | Docker Compose: Traefik, Authelia, portal, Keep, HolmesGPT, NetBox, Superset, Vector, PostgreSQL, Redis; optionally Rundeck and StackStorm |
| **Storage server** | Archive and analytics | ClickHouse (`:8123` HTTP / `:8443` HTTPS, `:9000` native) on a large HDD |
| **DB server** (optional) | PostgreSQL | Only if you do not want the database in a container on the Hydra server |
| **NetBox server** (optional, existing) | Source of Truth | If you already have NetBox, Hydra uses it instead of its own container (read-only via the API) |
| Zabbix 7.x (existing) | Monitoring | Sends alerts to Keep; HolmesGPT only reads it |

> **Everything on one server (optional):** ClickHouse and the LLM are meant for separate
> servers, but the installer can also run them as containers on the Hydra server:
> ClickHouse, vLLM (NVIDIA GPU) or Ollama (GPU or CPU). They run on the isolated network
> `hydra_data`, with no published ports. A separate AI server can run vLLM or Ollama.

**Recommended Hydra server:** 8 vCPU, 32 GB RAM, 200 GB SSD, Ubuntu 24.04 / RHEL 9,
Docker Engine 24+ and Docker Compose v2.24+.

## 2. Tools and what each one does

| # | Tool | Where | Role |
|---|---|---|---|
| 1 | **Zabbix 7.x** | separate server | Monitors the network, servers and Kubernetes; **raises alerts** |
| 2 | **Vector 0.63** | Hydra server | **Receives syslog**, drops noise (INFO/DEBUG), writes to ClickHouse in batches |
| 3 | **ClickHouse 26.8** | Storage server | **Archive** of logs, AI reports and alert history; old data is deleted automatically (TTL) |
| 4 | **Keep 0.55** | Hydra server | **Alert hub**: deduplicates, groups into incidents, runs workflows |
| 5 | **HolmesGPT 0.49** | Hydra server | **AI detective**: only reads Zabbix, NetBox, ClickHouse and K8s and looks for the cause |
| 6 | **vLLM + Qwen3.6-35B-A3B** | AI server | **The brain** behind HolmesGPT |
| 7 | **NetBox 4.7** | Hydra server **or an existing NetBox** | **Network map**: ports, cables, VLANs, IP addresses, racks |
| 8 | **Superset 6.1** | Hydra server | **Reports**: failure trends, MTTR, archive of AI analyses |
| 9 | **PostgreSQL 16** | Hydra server or DB server | Databases for Keep, NetBox, Superset and Authelia |
| 10 | **Redis 7** | Hydra server | Cache, queues, sessions |
| 11 | **Traefik 3.8** | Hydra server | **The only way in** (HTTPS :443) |
| 12 | **Authelia 4.39** | Hydra server | **Sign-in** with one AD password for all tools (optional 2FA) |
| 13 | **Hydra portal** | Hydra server | **Home page**: interactive system map with live state, incidents, AI chat, logs, inventory, Settings; unusual-log detection (Drain3) and memory of earlier rated cases |
| 14 | **Rundeck 5.20** *(optional)* | Hydra server | **Push-button runbooks**: an admin creates a job, L2/L3 run it on purpose, everything is logged |
| 15 | **StackStorm 3.9** *(optional)* | Hydra server | **Event-driven automation**, actions only with human approval |
| 16 | SMTP, Active Directory | existing | Email and user sign-in |

## 3. Order of communication

**Flow 1: alert → AI report**

1. **Zabbix** detects a problem (e.g. a port down).
2. **Zabbix → Traefik → Keep:** webhook with an API key. Allowed only from the Zabbix server IP.
3. **Keep:** deduplicates, groups related alerts and checks that the severity is High or Disaster.
4. **Keep → portal → HolmesGPT:** the alert context goes through the portal queue (the same
   queue as the chat; one investigation per host during alert storms).
5. **HolmesGPT ↔ LLM:** 5–30 rounds in which the AI chooses what to check.
6. **HolmesGPT only reads:** Zabbix (history, metrics), NetBox (cables, VLANs), ClickHouse (syslog) and K8s.
7. **HolmesGPT → Keep:** the finished analysis (cause, evidence, recommendations).
8. **Keep → SMTP → L2/L3:** email with the alert and the AI analysis.
9. **Keep → Vector → ClickHouse:** the report is archived in `hydra.ai_reports`.
10. **Superset** shows reports, trends and MTTR.

If the AI fails (e.g. the AI server is unavailable), engineers **still get an email** with the alert.

**Flow 2: logs.** Devices send syslog to `:514` → Vector checks the sender (optional
allowlist and rate limit), drops INFO/DEBUG → a batch every 10 s or 5000 messages →
ClickHouse `hydra.logs`.

**Flow 3: sign-in.** Browser → Traefik → Authelia → AD → the application gets the user
name in a header, so there is no second sign-in.

## 4. Network ports and firewall rules

Everything not listed: **DENY**. Direction = who opens the connection.

| # | Source | Destination | Port | Purpose |
|---|---|---|---|---|
| 1 | Engineers' network | Hydra server | 443/tcp (80 → redirect) | Web portal |
| 2 | Zabbix server (and proxies) | Hydra server | 443/tcp | Webhook to Keep |
| 3 | Network devices, servers | Hydra server | 514/udp, 514/tcp | Syslog to Vector |
| 4 | Applications (optional) | Hydra server | 8687/tcp | JSON logs to Vector |
| 5 | Hydra server | AI server | 8000/tcp | HolmesGPT → vLLM |
| 6 | Hydra server | Storage server | 8123/tcp (8443 with HTTPS) | Vector writes; HolmesGPT and Superset read |
| 7 | Admin workstation | Storage server | 9000/tcp | `clickhouse-client` (optional) |
| 8 | Hydra server | Zabbix server | 443/tcp | HolmesGPT read-only API |
| 9 | Hydra server | Kubernetes API | 6443/tcp | HolmesGPT read-only (optional) |
| 10 | Hydra server | AD domain controller | 636/tcp | Authelia LDAPS |
| 11 | Hydra server | SMTP | 587/tcp (or 25/465) | Email |
| 12 | Hydra server | DB server | 5432/tcp | Only if PostgreSQL is external |
| 12a | Hydra server | NetBox server | 443/tcp | Only if an existing (external) NetBox is used |
| 13 | Admin workstation | Hydra server | 22/tcp | SSH |

The AI server and the Storage server **never open a connection** to the Hydra server.

**DNS (internal):** `portal`, `auth`, `keep`, `keep-api`, `superset` (and `netbox` if it is local,
`rundeck` and `st2` if those modules are enabled) +
`.<HYDRA_DOMAIN>` → the Hydra server IP. The easiest is a wildcard record
`*.hydra.example.lan`.

## 5. Before installation (checklist)

### AI server (vLLM)
vLLM must run with tool calling enabled, otherwise HolmesGPT cannot work:

```bash
vllm serve Qwen/Qwen3.6-35B-A3B \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 262144 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
```

`hydra status` (option 3) checks it ("Tool calling works").

### Storage server (ClickHouse)
- ClickHouse 24.x or newer (26.8 LTS recommended), listening on an IP the Hydra server can reach.
- An admin account with `access_management = 1`, needed to create the accounts.
- The schema, tables and accounts are created by `out/clickhouse_init.sql`, which `install.sh` generates.
- For production: HTTPS (`CLICKHOUSE_SECURE=true`, CA certificate in `certs/trusted/`).

### Active Directory
- A service account (e.g. `svc-hydra`) with **read** access to users and groups.
- Two groups: `Hydra-Users` (L2/L3) and `Hydra-Admins`. Only their members can sign in.
- If AD uses an internal CA: put its certificate into `certs/trusted/` (e.g. `ad-ca.crt`).

### Zabbix account for HolmesGPT (read-only)
1. **Users → User roles → Create:** `Hydra Read-only`, type **User**.
   - *API access:* enabled; *API methods:* **Allow list** → `*.get` and `apiinfo.version`.
   - *Access to actions:* everything off. UI elements are not needed.
2. **Users → User groups:** group `Hydra-RO` with **Read** permission on the host groups Hydra should see.
3. **Users → Users:** user `hydra-ro` (role `Hydra Read-only`, group `Hydra-RO`).
4. **Users → API tokens → Create** for `hydra-ro`. The installer asks for the token.

Check: `hydra test zabbix` (URL, token, visible hosts, read-only).

### Existing NetBox (optional)
If you already have NetBox, the installer (option 1) asks **"Which NetBox does Hydra use?"**. Choose *existing*:
- The NetBox container is then **not started** on the Hydra server (profile `localnetbox` is off).
- HolmesGPT reads your NetBox via the API, **`GET` only**, with a read-only token.
- v2 tokens (NetBox 4.5+, `nbt_...`) and old v1 tokens (40 hex characters) are supported.
- If NetBox uses an internal CA, put its certificate into `certs/trusted/`
  (the same folder as for AD). HolmesGPT trusts it automatically.
- The portal links directly to your NetBox.
- Switching local ↔ existing: run option 1 again and choose the other option.

### Automation: Rundeck and StackStorm (optional)
Options 1 and 2 ask whether to add them. Both modules are **off until you choose them**
and can always be added later (option 1; without internet the images must be in the offline bundle).

| | Rundeck | StackStorm |
|---|---|---|
| Purpose | push-button runbooks (collect diagnostics, restart a service…) | event-driven automation (rules, workflows, packs) |
| Sign-in | **Authelia SSO** (AD), no second sign-in | Authelia SSO **admins only** + StackStorm account `st2admin` |
| Who may do what | admins create jobs; L2/L3 only run them (no ad-hoc commands) | admins only |
| Database | the existing PostgreSQL (database `rundeck`) | its own MongoDB, RabbitMQ and Redis on the isolated network `hydra_automation`, all with generated passwords |
| Size | 1 container, ~1–2 GB RAM | ~16 containers, ~4 GB RAM, **x86_64 only** |
| Audit | every run: who, when, with which parameters | execution history (90 days) |
| Network | `hydra_jobs` — no shared network with the portal, Keep, NetBox or Superset | runners on `hydra_jobs` |

**Important:** Hydra **never calls them automatically**. The AI still only reads, and an
action on the infrastructure is always started by an engineer: in Rundeck with a button,
in StackStorm through a workflow with approval (*Inquiry*). `hydra setup` (option 4)
shows the `st2admin` password.

### Kubernetes (optional)
A read-only kubeconfig for HolmesGPT:

```bash
kubectl create serviceaccount hydra-holmes -n kube-system
kubectl create clusterrolebinding hydra-holmes-view --clusterrole=view --serviceaccount=kube-system:hydra-holmes
kubectl create token hydra-holmes -n kube-system --duration=8760h   # token for the kubeconfig
```

Create a kubeconfig with that token. `install.sh` copies it to `secrets/kubeconfig`.

## 6. Installation (online → offline)

> This is a short overview. The complete guide with every question and the settings of
> the other systems is in **[docs/INSTALL.md](docs/INSTALL.md)**, and the meaning of each
> setting in **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**.

The Hydra server is **online only until everything is up**, then it is isolated.

The installation is **guided by a TUI** ([gum](https://github.com/charmbracelet/gum)): a menu
that suggests the next step, fields with proposed values, arrow-key choices, spinners
for long steps, a table with all settings before they are written, and boxes with the
next steps. The script downloads gum (sha256 checked) into `tools/` and packs it into the
offline bundle. Without gum it works the same in plain text mode (`HYDRA_NO_GUM=1`).

| Key | Action |
|---|---|
| ↑ ↓ | choose an option |
| Enter | confirm / accept the proposed value |
| ← → or y / n | Yes / No |
| Esc or Ctrl+C | cancel the step and return to the menu |

```bash
sudo ./install.sh        # menu
sudo ./install.sh 3      # one step directly, without the menu
sudo ./install.sh update # update: git pull + apply, no questions (passwords are kept)
```

```bash
sudo git clone https://github.com/nsimic2022/hydra-aiops.git /opt/hydra
cd /opt/hydra
sudo ./install.sh          # after installation there is also the command: hydra help
```

After installation everything goes through the **`hydra`** command (works from any folder):

| Command | What it does |
|---|---|
| `hydra update` | git pull + apply changes, no questions (passwords, tokens, `.env`, certificates are kept; a backup is made first) |
| `hydra status` | health check (option 3) |
| `hydra diag [quick\|logs]` | full diagnostics with a report in `diag/` |
| `hydra test` | end-to-end proof: coded log → database → HolmesGPT |
| `hydra selftest` | Hydra's own tests: scripts, configs, docs links, security rules, logic (changes nothing; see [docs/TESTING.md](docs/TESTING.md)) |
| `hydra test zabbix` | Zabbix: URL, token, hosts, read-only |
| `hydra test links [--ai]` | every link between tools with a real call (HolmesGPT → Zabbix/NetBox through its tool, Keep, portal, Vector, LLM, SMTP, webhook route); `--ai`: does the AI answer correctly |
| `hydra fix zabbix [user]` | on the Zabbix server (SSH): let Apache pass the API token through |
| `hydra paste [show]` | run commands prepared on git (shows a description, asks first) |
| `hydra errors [service]` | errors only, last 30 min |
| `hydra logs <service> [-f]` | log of one service |
| `hydra restart <service\|all>`, `hydra ps`, `hydra urls` | manage and view |
| `hydra ai`, `hydra ai stop` | what the AI is doing now; stop all questions and free the model |
| chat: `inc 180`, `an 180`, `stop 180`, `help` | in any HolmesGPT chat in the portal: incident details, re-analyze, stop (no AI model needed) |
| `hydra zabbix sync` | catch up with Zabbix now: missed, resolved, acknowledged, suppressed problems |
| `hydra install` / `hydra setup` / `hydra bundle` | options 1 / 4 / 2 |
| `hydra move /opt/hydra` | move the installation to another folder (data is kept) |
| `hydra backup` / `hydra backup list` / `hydra restore <file>` | backup (automatic before every update and every night), list, restore |
| `hydra 2fa code` / `hydra 2fa reset <user>` | two-factor sign-in: phone registration code, lost phone |

### Menu

| # | Step |
|---|---|
| **1** | **Installation**: guided settings, Docker images, start |
| **2** | **Offline bundle**: images and models for working without internet or for another machine |
| 3 | Health check |
| 4 | After installation: NetBox token, Zabbix webhook |

Every image being downloaded has its own line with a progress bar:

```
  ✔ [ 3/14] docker.io/library/traefik:v3.8.1        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100%
  ↓ [ 4/14] docker.io/authelia/authelia:4.39.28     ━━━━━━━━━━━━━━━━━━────────────  61%
```

### Step 1: installation
```bash
sudo ./install.sh 1
```
The script, in order:
1. **Generates secrets** in `secrets/`: 32 bytes of entropy (`openssl rand -hex 32`), folder
   `chmod 700`. Existing secrets are never overwritten.
2. Asks about the Hydra server, the **LLM** (AI server with vLLM or Ollama, or a local container),
   **ClickHouse** (Storage server or local container), Zabbix, log senders, SMTP, AD and 2FA,
   PostgreSQL, NetBox, optional modules and Kubernetes. At the end it shows a **table with all
   settings** (Save / Edit / Cancel), then writes `.env`. There are **no passwords** in `.env`.
3. Asks for passwords and tokens (Zabbix token, AD service account, SMTP), which go only into `secrets/`.
4. Creates a TLS certificate (its own Hydra CA) unless you provide one.
5. Docker images: from the offline bundle (sha256 checked); without a bundle it downloads
   only the missing ones from the internet.
6. Local LLM: checks that the model is in `models/` (downloads it while online).
7. ClickHouse: a local container is started and gets its schema and accounts; for a Storage
   server it writes `out/clickhouse_init.sql` and checks the accounts.
8. Runs `docker compose up -d --pull never`.

### Step 2: offline bundle (before isolating the server)
```bash
sudo ./install.sh 2
```
- Asks about optional modules (Rundeck, StackStorm) and local components (ClickHouse, vLLM, Ollama).
- Downloads the images from `versions.env` (fixed versions) and builds the Superset image with the ClickHouse driver.
- For a local LLM downloads the model into `models/` (vLLM from Hugging Face, Ollama from its registry).
- Packs the images into `offline-bundle/hydra-aiops-images.tar.gz` (+ `.sha256`).
- Downloads the gum TUI for x86_64 and arm64 into `tools/`, so the offline installation has the TUI too.

Keep the bundle: it allows reinstallation or recovery without internet.
To move to another machine copy the **whole** folder `/opt/hydra/` (including
`offline-bundle/`, `tools/` and `models/`).

**On the Storage server** (when the script asks for it; not needed with a local ClickHouse):
```bash
clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql
shred -u /tmp/clickhouse_init.sql
```

### Step 3: isolation
When option 3 passes without errors, the Hydra server can move to the offline zone.
Nothing in the system needs the internet: telemetry is off in all tools.

## 7. After installation

```bash
sudo ./install.sh 4      # or: hydra setup
```

**A) NetBox token for HolmesGPT** (local or existing NetBox). In NetBox create the user
`hydra-holmes` with **"Can view" only** and an API token with "Write enabled" off.
The script saves it and restarts HolmesGPT.

**B) Zabbix → Keep webhook.** In the portal: **Settings → Zabbix → Hydra alerts → DOWNLOAD**
(administrators only). The file already contains this Hydra's URL and API key, so nothing
has to be typed in Zabbix:
1. **Alerts → Media types → Import** → the file → Import, then **Test** on "Hydra Keep".
2. **Users → Users** → the user who receives alerts → **Media** → type "Hydra Keep".
3. **Alerts → Actions → Trigger actions:** an action that sends *problem* and *recovery*
   to that user through "Hydra Keep" (start with one test host).
4. The Zabbix server must trust the Hydra CA (`certs/ca/hydra-ca.crt`) or your internal CA.

Delete the downloaded file after the import (it contains the API key).

**C) Superset.** The database `Hydra ClickHouse` is already registered. Useful sources for dashboards:
`hydra.v_incident_mttr` (MTTR), `hydra.v_daily_alerts` (alert trends),
`hydra.v_daily_log_volume` ("noisy" devices), `hydra.ai_reports` (archive of AI analyses)
and `hydra.v_ai_ratings` (engineers' star ratings of AI analyses).
The first administrator is the AD account in `HYDRA_ADMIN_USER`. Other users get the role
*Gamma* (view), and an admin grants bigger roles.

**D) Rating AI reports.** Engineers rate each AI analysis with 1–5 stars in the portal
(`hydra.ai_ratings`, latest rating per incident in `hydra.v_ai_ratings`), so you can measure
how much the AI really helps. Rated cases are also **memory**: for a new alert of the same kind
(same name, numbers ignored, same host first) up to 3 good analyses are given to the AI as hints and
2 bad ones as warnings, and the card shows them as *HYDRA · MEMORY*. With `AI_MEMORY_SEMANTIC` on, similar
cases are also found by meaning (`hydra.case_vectors`, local embedding model `nomic-embed-text`).

**E) Unusual logs (Drain3).** Nothing to set up: per device, ClickHouse counts kinds of records per hour
(`hydra.log_patterns_hourly`) and every 10 minutes the portal looks for a new kind, a surge or a record that
stopped. Findings appear as *Log Pattern Alert* in INCIDENTS. Tune it in **Settings → Unusual logs (Drain3)**
(admins), or click the **Drain3** block on the system map. Unusual metrics come from Zabbix itself:
see [docs/ZABBIX_ANOMALY_TRIGGERS.md](docs/ZABBIX_ANOMALY_TRIGGERS.md).

**F) Self-test.** `hydra selftest` after every update: Hydra's own tests, changes nothing
([docs/TESTING.md](docs/TESTING.md)).

## 8. Security

| Requirement | How it is solved |
|---|---|
| Read-only AI | All HolmesGPT accounts are read-only (table in ARCHITECTURE.md §8). HTTP tools allow only the listed hosts, paths and methods. The `bash` and `internet` tools are off. |
| No hard-coded passwords | All secrets are in `secrets/` (`.gitignore`) and are passed as **Docker Secrets**. The `secrets/` folder is `chmod 700` (root only); files are `644` because Docker Compose mounts them with the same permissions, and some containers (PostgreSQL, NetBox, Superset, portal) do not run as root. For images without `*_FILE` support a small wrapper reads the secret at start. |
| Network isolation | `hydra_internal` (`internal: true`): PostgreSQL and Redis have no way out. `hydra_data` (`internal: true`): optional local ClickHouse and LLM, no published ports. `hydra_edge`: Traefik and outgoing traffic. `hydra_jobs`: Rundeck and StackStorm runners — no shared network with services that trust the `Remote-User` header. |
| One way in | Only 80/443 (Traefik) and 514, 8687 (logs) are exposed on the host. HolmesGPT and the internal Vector ports have no route; the internal Vector ports require a password. |
| Portal | Reads only: checks components and reads numbers from ClickHouse with the `hydra_ro` account. Strict CSP (no external resources, no inline scripts), runs as an unprivileged user on a read-only file system. Settings, Users, inventory import and downloads are for super admins only, checked by Authelia and by the portal itself. |
| Two-factor sign-in | Optional TOTP (`HYDRA_2FA=admin` or `all`); works offline. |
| Optional automation | StackStorm has its own isolated network for MongoDB/RabbitMQ/Redis (all with passwords) and is admin-only. Rundeck uses SSO and ACLs (L2/L3 without ad-hoc commands). |
| Identity spoofing | Traefik removes `Remote-*` headers from client requests; only Authelia sets them. Containers that run commands cannot reach the services that trust those headers. |
| Webhook | Allowed only from the Zabbix IP, only `POST /alerts/event/zabbix`, with an API key and a rate limit. |
| Docker socket | Traefik does **not** use the Docker socket (routes are in a file). |
| Alert storms | Keep deduplication; the portal queue runs one investigation per host (`ALERT_DEDUP_MINUTES`). |
| Log senders | Optional allowlist (`LOG_SOURCE_CIDRS`) and a per-sender rate limit (`LOG_MAX_PER_MIN_PER_SOURCE`). |
| Memory | Every service has a memory limit (`MEM_<SERVICE>`), so one service cannot take the whole server down. |
| Backups | Automatic before every update and every night (`hydra backup`, `hydra restore`). |
| Immutable logs | Vector writes with the `hydra_writer` account that has **INSERT only** (cannot delete or change); the portal, Superset and the AI read with `hydra_ro` (SELECT only). `diag.sh` checks that the permissions were not widened. |
| Silent log sources | Vector records which device sent logs and when (`hydra.log_sources`, before the noise filter). A device that used to send logs and is silent longer than `SILENT_LOG_MINUTES` shows up as a *Log Source Alert* in INCIDENTS and in `diag.sh`. |
| Memory of earlier cases | Star ratings and the engineer's note ("what fixed it") of earlier analyses of the same kind of alert go into the next AI question: correct ones as hints, wrong ones as a warning (no training, a lookup in ClickHouse; also by meaning with a small local embedding model and vectors in ClickHouse). |
| Unusual logs | Per device, compared with its own last 7 days: a new kind of record, a surge, or a regular record that stopped → *Log Pattern Alert* in INCIDENTS (ClickHouse counts, Drain3 merges variants; no AI needed). |
| Trail of AI decisions | With every AI analysis, `hydra.ai_reports.ai_tool_calls` stores which read-only tools and queries HolmesGPT called, and the model (`ai_model`) — for explainability to an auditor. |
| Correct time | `diag.sh` checks NTP sync of the Hydra server and devices whose log time differs by more than 60 s. |
| Encrypted links | `diag.sh` warns about every unencrypted (`http://`) link to another server. |
| SIEM copy (optional) | `SIEM_ENABLED=true`: Vector sends a copy of all logs (one JSON per line, TCP/TLS) to the security team's SIEM, with its own buffer; nothing in Hydra depends on the SIEM. |

**Note on prompt injection:** syslog messages are text that an attacker may control, and
they go to the LLM. Read-only access prevents damage to the infrastructure, but always treat
an AI report as a suggestion, not as a fact.

## 9. Daily operation and maintenance

```bash
hydra status                 # health
hydra selftest               # Hydra's own tests (after an update)
hydra logs holmes -f         # logs of one service
hydra diag quick             # full check
hydra restart keep-api       # restart a service
hydra backup list            # backups
```

- **Changing a workflow:** edit `config/keep/workflows/*.yaml`, then `hydra update`
  (renders `runtime/` and restarts Keep).
- **New or changed AI skill:** Settings → Skills (edit, rules, versions, test on an incident — no restart).
- **Inventory without NetBox:** Settings → Inventory → upload an RVTools export (`.xlsx`) or a device list (Excel/CSV). The AI then knows where every host lives (see CONFIGURATION §13a).
- **Backup:** automatic (before every update and every night at 02:17, `BACKUP_*` in `.env`).
  The archive contains passwords — copy it to a second place regularly.
- **Upgrade:** change a version in `versions.env` → `hydra update` (online, pulls new images) → option 2 (new bundle).

## 10. Troubleshooting

> First run **`hydra diag`** (diagnostics of the whole system, report in `diag/`).
> The complete guide with steps for the most common errors: **[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)**.

| Symptom | Cause / fix |
|---|---|
| Email "AI analysis FAILED" | AI server unavailable, vLLM without `--enable-auto-tool-choice`, or the queue was busy too long during an alert storm. Check option 3 and `hydra errors holmes`. |
| Sign-in loops | DNS for `auth.<domain>` or the certificate. Check that `HYDRA_DOMAIN` is the same everywhere. |
| Authelia: "LDAP Result Code 49" | Wrong password or DN of the service account (`secrets/ldap_bind_password`, `LDAP_BIND_USER`). |
| Authelia: x509 error to AD | The AD CA certificate is missing in `certs/trusted/`. |
| Zabbix webhook: HTTP 403 | The Zabbix IP is not in `ZABBIX_SOURCE_CIDRS`. |
| Zabbix webhook: HTTP 401 | `keepApiKey` in Zabbix does not match `secrets/keep_zabbix_api_key` (download the media type again from Settings). |
| No logs in ClickHouse | Vector logs (`hydra logs vector`); do devices send to `:514`; are they in `LOG_SOURCE_CIDRS`; the `hydra_writer` account on the Storage server. Messages that are not valid syslog are dropped by Vector (see its log). |
| HolmesGPT does not see NetBox | Token not entered (option 4). With an external NetBox: firewall (rule 12a), `NETBOX_URL` in `.env`, or a CA certificate missing in `certs/trusted/`. |
| Superset without the ClickHouse database | The Storage server was not reachable during initialization: `docker compose up superset-init`. |

## 11. Repository layout

```
hydra/                      (default /opt/hydra)
├── README.md                     ← this file
├── CHANGELOG.md                  ← version 2.0: contents and known limits
├── VERSION                       ← 2.0.0
├── install.sh                    ← installer: gum TUI, options 1–5
├── hydra                         ← daily command (hydra help)
├── diag.sh                       ← diagnostics of the whole system (hydra diag [quick|logs])
├── testlinks.sh                  ← every link between tools (hydra test links)
├── backup.sh                     ← backup and restore (hydra backup / hydra restore)
├── lib/common.sh                 ← helpers shared by the scripts
├── docker-compose.yml            ← all services of the Hydra server
├── versions.env                  ← fixed Docker image versions
├── .env.example                  ← example settings (the real .env is written by install.sh)
├── docs/
│   ├── INSTALL.md                ← step-by-step installation
│   ├── CONFIGURATION.md          ← reference of all settings
│   ├── ZABBIX_INTEGRATION.md     ← Zabbix ↔ Keep ↔ Hydra setup guide
│   ├── ZABBIX_ANOMALY_TRIGGERS.md ← unusual metrics: baseline/anomaly trigger recipes
│   ├── TROUBLESHOOTING.md        ← common errors and how to fix them
│   ├── ARCHITECTURE.md           ← diagrams, flows, ports, read-only guarantees
│   ├── TESTING.md                ← Hydra's own tests (hydra selftest)
│   └── img/                      ← portal screenshot
├── config/
│   ├── traefik/traefik.yml       ← static configuration (entry :443)
│   ├── traefik/dynamic.yml       ← routes, SSO, security headers, TLS
│   ├── authelia/configuration.yml← SSO with Active Directory, access rules, 2FA
│   ├── portal/                   ← home page server (Python stdlib): server.py, log_anomaly.py (Drain3),
│   │                               semantic.py (memory), skills_store.py, inventory.py, vendor/drain3, static/ui (built UI)
│   ├── rundeck/                  ← (optional) ACL: who may create and who may run jobs
│   ├── stackstorm/               ← (optional) StackStorm configuration
│   ├── keep/
│   │   ├── keep-api-entrypoint.sh
│   │   └── workflows/
│   │       ├── ai_incident_triage.yaml        ← Zabbix → HolmesGPT → email → ClickHouse
│   │       └── alert_events_to_clickhouse.yaml← alert history (MTTR)
│   ├── holmes/
│   │   ├── config.yaml           ← model, disabled tools
│   │   ├── custom_toolsets.yaml  ← Zabbix, NetBox, ClickHouse (read-only)
│   │   ├── holmes-entrypoint.sh
│   │   └── skills/               ← investigation procedures (16): network, hardware, power/cooling, storage, Linux, Windows, databases, web, VMware, Kubernetes, correlation …
│   ├── vector/vector.toml        ← syslog/HTTP → guard → filter → batch → ClickHouse
│   ├── clickhouse/init_schema.sql← tables, TTL, views, accounts (Storage server or local)
│   ├── clickhouse/local-server.xml← (optional) local ClickHouse container
│   ├── llm/vllm-entrypoint.sh    ← (optional) local vLLM: parameters and tool calling
│   ├── netbox/extra.py           ← only for the local NetBox container
│   ├── superset/                 ← Dockerfile (ClickHouse driver), config, init
│   ├── postgres/init/            ← databases and accounts on first start
│   └── zabbix/keep-webhook-mediatype.js
├── ui/                           ← portal UI source (Svelte 5 + Vite) → builds to config/portal/static/ui/
├── tests/                        ← Hydra's own tests (tests/run.sh = hydra selftest)
├── paste/cmd.sh                  ← commands for "hydra paste"
├── secrets/                      ← (generated by install.sh, NEVER in git)
├── certs/                        ← (generated by install.sh, NEVER in git)
├── runtime/  out/                ← (generated by install.sh, NEVER in git); runtime/portal = portal settings (Drain3), runtime/skills = edited skills
├── offline-bundle/               ← Docker images for offline installation
├── models/                       ← (optional) local LLM models (not in git)
└── tools/                        ← gum TUI (downloaded by install.sh; not in git)
```

> **Runbooks** are HolmesGPT skills (`<name>/SKILL.md`); the L2 network runbook is
> `config/holmes/skills/l2_network/SKILL.md`.

## 12. Licenses

All components are free for self-hosting, with no commercial licenses:

| Component | License |
|---|---|
| Traefik, Authelia, NetBox, Superset, ClickHouse, vLLM | Apache 2.0 |
| Ollama | MIT |
| Keep (without the `ee/` directory, which is not used), HolmesGPT | MIT |
| Vector | MPL 2.0 |
| PostgreSQL | PostgreSQL License |
| Redis 7.2 (pinned version; 7.4+ is no longer open source) | BSD-3 |
| Zabbix 7 (existing, not part of this repository) | AGPL 3.0 |
| Qwen3.6 model | Apache 2.0 |
| gum (TUI for install.sh) | MIT |
| Rundeck Community, StackStorm *(optional)* | Apache 2.0 |
| MongoDB 7 *(only with StackStorm)* | SSPL — free for internal self-hosting |
| RabbitMQ *(only with StackStorm)* | MPL 2.0 |

**The code of this repository** (install.sh, hydra, diag.sh, portal, configurations, templates,
documentation) is published under the **Apache 2.0** license — see [`LICENSE`](LICENSE) and
[`NOTICE`](NOTICE). Free use, modification and distribution, also in commercial
(enterprise) environments, keeping the copyright and license notices.
The components in the table above are not modified or distributed as part of this code: they
run as separate Docker images under their own licenses.

> Enterprise note: MongoDB (SSPL) is used only with the optional StackStorm and only
> internally; if SSPL is a problem for your organization, do not enable the StackStorm module.
