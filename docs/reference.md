# Hydra AIOps — reference

Servers, components, flows, ports, the installer and the `hydra` command, security measures, daily
operation and the repository layout, in one place. Start with the [README](../README.md); the
step-by-step installation is in [install.md](install.md).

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
| **Hydra server** | Hydra AIOps (this repository) | Docker Compose: Traefik, Authelia, portal, hydra-intake, HolmesGPT, NetBox, Superset, Vector, PostgreSQL, Redis |
| **Storage server** | Archive and analytics | ClickHouse (`:8123` HTTP / `:8443` HTTPS, `:9000` native) on a large HDD |
| **DB server** (optional) | PostgreSQL | Only if you do not want the database in a container on the Hydra server |
| **NetBox server** (optional, existing) | Source of Truth | If you already have NetBox, Hydra uses it instead of its own container (read-only via the API) |
| Zabbix 7.x (existing) | Monitoring | Sends alerts to hydra-intake; HolmesGPT only reads it |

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
| 2 | **Vector 0.63** | Hydra server | **Receives syslog**, drops noise (below `LOG_MIN_SEVERITY`, default DEBUG only), writes to ClickHouse in batches |
| 3 | **ClickHouse 26.8** | Storage server | **Archive** of logs, AI reports and alert history; old data is deleted automatically (TTL) |
| 4 | **hydra-intake** | Hydra server | **Alert intake** (Hydra's own): keeps every alert on disk, drops repeats, archives, hands Warning and up to the AI |
| 5 | **HolmesGPT 0.49** | Hydra server | **AI detective**: only reads Zabbix, NetBox, ClickHouse and K8s and looks for the cause |
| 6 | **vLLM + Qwen3.6-35B-A3B** | AI server | **The brain** behind HolmesGPT |
| 7 | **NetBox 4.7** | Hydra server **or an existing NetBox** | **Network map**: ports, cables, VLANs, IP addresses, racks |
| 8 | **Superset 6.1** | Hydra server | **Reports**: failure trends, MTTR, archive of AI analyses |
| 9 | **PostgreSQL 16** | Hydra server or DB server | Databases for NetBox, Superset and Authelia |
| 10 | **Redis 7** | Hydra server | Cache, queues, sessions |
| 11 | **Traefik 3.8** | Hydra server | **The only way in** (HTTPS :443) |
| 12 | **Authelia 4.39** | Hydra server | **Sign-in** with one AD password for all tools (optional 2FA) |
| 13 | **Hydra portal** | Hydra server | **Home page**: interactive system map with live state, incidents, AI chat, logs, inventory, Settings; unusual-log detection (Drain3) and memory of earlier rated cases |
| 14 | SMTP, Active Directory | existing | Email and user sign-in |

## 3. Order of communication

**Flow 1: alert → AI report**

1. **Zabbix** detects a problem (e.g. a port down).
2. **Zabbix → Traefik → hydra-intake:** webhook with an API key. Allowed only from the Zabbix server IP.
3. **hydra-intake:** keeps the alert on disk, drops repeats, archives it and checks that the level is
   `AI_MIN_SEVERITY` or above (default Warning: Warning, Average, High, Disaster).
4. **hydra-intake → portal → HolmesGPT:** the alert context goes through the portal queue (the same
   queue as the chat; one investigation per host during alert storms).
5. **HolmesGPT ↔ LLM:** 5–30 rounds in which the AI chooses what to check.
6. **HolmesGPT only reads:** Zabbix (history, metrics), NetBox (cables, VLANs), ClickHouse (syslog) and K8s.
7. **HolmesGPT → portal:** the finished analysis (cause, evidence, recommendations).
8. **Portal → SMTP → L2/L3:** email with the alert and the AI analysis.
9. **Portal → Vector → ClickHouse:** the report is archived in `hydra.ai_reports`.
10. **Superset** shows reports, trends and MTTR.

If the AI fails (e.g. the AI server is unavailable), engineers **still get an email** with the alert.

**Flow 2: logs.** Devices send syslog to `:514` → Vector checks the sender (optional
allowlist and rate limit), drops what is below `LOG_MIN_SEVERITY` (default: DEBUG) → a batch every 10 s or 5000 messages →
ClickHouse `hydra.logs`.

**Flow 3: sign-in.** Browser → Traefik → Authelia → AD → the application gets the user
name in a header, so there is no second sign-in.

## 4. Network ports and firewall rules

Everything not listed: **DENY**. Direction = who opens the connection.

| # | Source | Destination | Port | Purpose |
|---|---|---|---|---|
| 1 | Engineers' network | Hydra server | 443/tcp (80 → redirect) | Web portal |
| 2 | Zabbix server (and proxies) | Hydra server | 443/tcp | Webhook to hydra-intake |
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

**DNS (internal):** `portal`, `auth`, `superset` (and `netbox` if it is local) +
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

**No automation:** Hydra collects alerts, analyses them and tells the responsible people; people fix.
Nothing in Hydra changes the infrastructure (`hydra selftest` checks that no automation tool is part of it).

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
> the other systems is in **[docs/install.md](install.md)**, and the meaning of each
> setting in **[docs/configuration.md](configuration.md)**.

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

After installation everything goes through the **`hydra`** command (works from any folder). `hydra help` shows
the most used commands and the topics on one screen; `hydra help <topic>` (install, check, manage, ai, zabbix,
loadtest, backup) shows one topic; `hydra help all | less` shows everything.

| Command | What it does |
|---|---|
| `hydra update` | git pull + apply changes, no questions (passwords, tokens, `.env`, certificates are kept; a backup is made first) |
| `hydra status` | health check (option 3) |
| `hydra diag [quick\|logs]` | full diagnostics with a report in `diag/` |
| `hydra test` | end-to-end proof: coded log → database → HolmesGPT |
| `hydra selftest` | Hydra's own tests: scripts, configs, docs links, security rules, logic (changes nothing; see [docs/testing.md](testing.md)) |
| `hydra test zabbix` | Zabbix: URL, token, hosts, read-only |
| `hydra test email [address]` | one test email with Hydra's SMTP settings, sent from the portal (the container that sends the real emails); says whether the sign-in, TLS or the network is the problem |
| `hydra test links [--ai]` | every link between tools with a real call (HolmesGPT → Zabbix/NetBox through its tool, hydra-intake, portal, Vector, LLM, SMTP, webhook route); `--ai`: does the AI answer correctly |
| `hydra fix zabbix [user]` | on the Zabbix server (SSH): let Apache pass the API token through |
| `hydra paste [show]` | run commands prepared on git (shows a description, asks first) |
| `hydra errors [service]` | errors only, last 30 min |
| `hydra logs <service> [-f]` | log of one service |
| `hydra restart <service\|all>`, `hydra ps`, `hydra urls` | manage and view |
| `hydra ai`, `hydra ai status` | model, mode (full / light), active or paused, and what the AI is doing now |
| `hydra ai stop` | stop every analysis now and free the model |
| `hydra ai pause`, `hydra ai start` | pause: new alerts are stored and shown but not analysed (running ones finish); start: resume, and start HolmesGPT and the model if they are down |
| `hydra ai full [on\|off]` | full analyses (= `hydra ai light off`); `off` = light mode |
| `hydra ai report`, `hydra ai report 6`, `hydra ai report loadtest` | what the AI did, as a text file `logs/ai-report-<…>.txt`: summary (analyses, verdicts, failures, time, tools), then every analysis with the tools it called and its answer; default the last 24 hours, `loadtest` = the last load test (test hosts only) |
| `hydra ai light`, `hydra ai light on` / `off` | light AI mode for tests: short analyses on a small model (only Zabbix and ClickHouse, 3 model calls); off = full |
| chat: `inc 180`, `an 180`, `stop 180`, `help` | in any HolmesGPT chat in the portal: incident details, re-analyze, stop (no AI model needed) |
| `hydra zabbix sync` | catch up with Zabbix now: missed, resolved, acknowledged, suppressed problems |
| `hydra install` / `hydra setup` / `hydra bundle` | options 1 / 4 / 2 |
| `hydra move /opt/hydra` | move the installation to another folder (data is kept) |
| `hydra backup` / `hydra backup list` / `hydra restore <file>` | backup (automatic before every update and every night), list, restore |
| `hydra backup verify [file] [--key <private key>]` | check a backup without changing anything (runs by itself after every backup); an encrypted one fully only with `--key` |
| `hydra backup key [status\|new\|set <public key>\|off]` | the recovery key every backup and standby copy is encrypted to ([install.md §17](install.md#17-moving-reinstalling-upgrading-backup)) |
| `hydra restore <file> [--key <private key>]` | restore; an encrypted backup (`.gpg`) needs the private recovery key |
| `hydra standby [status\|setup <primary>\|allow <ip> '<key>'\|pull\|promote [--force]\|off]` | the optional second (standby) server ([install.md §17](install.md#17-moving-reinstalling-upgrading-backup)) |
| `hydra notify [check\|edit\|plan <level> <host> [group]\|test <webhook>\|webhook list\|add <name> [text\|json]\|remove <name>]` | who is told about an analysed alert, webhooks ([configuration.md §15a](configuration.md#15a-integrations-who-is-told-webhooks-export)) |
| `hydra signing [status\|trust ['<ssh-ed25519 key>' <name>]\|off]` | signed updates: once a key is trusted, `hydra update` installs and `hydra paste` runs only commits signed with it ([install.md §17](install.md#17-moving-reinstalling-upgrading-backup)) |
| `hydra start` / `stop` / `restart` (`up` / `down`) | start, stop or restart the whole stack; `hydra version`, `hydra url`, `hydra menu` (the interactive menu) are shortcuts |
| `hydra 2fa code` / `hydra 2fa reset <user>` | two-factor sign-in: phone registration code, lost phone |
| `hydra admin-reset` | the installation admin forgot the password set in the portal → back to the one in `secrets/` |
| `hydra tunnel` | tunnel to the AI server at another site: settings, fingerprint, connected or not, model test ([llm-tunnel.md](modules/llm-tunnel.md)) |
| `hydra tunnel client` | the script to run once as root on the AI server (holds the tunnel password: copy it only there) |
| `hydra tunnel client --save` | the same script into `~/hydra-tunnel.sh` (owner only), to copy to the AI server as a file (`scp`) |
| `hydra loadtest …` | test Zabbix only: test hosts, random incidents and syslog, report, clean ([loadtest.md](loadtest.md)) |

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
   PostgreSQL, NetBox and Kubernetes. At the end it shows a **table with all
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
- Asks about the local components (ClickHouse, vLLM, Ollama).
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

**B) Zabbix → Hydra webhook.** In the portal: **Settings → Zabbix → Hydra alerts → DOWNLOAD**
(administrators only). The file already contains this Hydra's URL and API key, so nothing
has to be typed in Zabbix:
1. **Alerts → Media types → Import** → the file → Import, then **Test** on "Hydra".
2. **Users → Users** → the user who receives alerts → **Media** → type "Hydra".
3. **Alerts → Actions → Trigger actions:** an action that sends *problem* and *recovery*
   to that user through "Hydra" (severity ≥ Warning; start with one test host).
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
see [docs/zabbix-anomaly-triggers.md](zabbix-anomaly-triggers.md).

**F) Self-test.** `hydra selftest` after every update: Hydra's own tests, changes nothing
([docs/testing.md](testing.md)).

## 8. Security

| Requirement | How it is solved |
|---|---|
| Read-only AI | All HolmesGPT accounts are read-only (table in architecture.md §8). HTTP tools allow only the listed hosts, paths and methods. The `bash` and `internet` tools are off. |
| No hard-coded passwords | All secrets are in `secrets/` (`.gitignore`) and are passed as **Docker Secrets**. The `secrets/` folder is `chmod 700` (root only); files are `644` because Docker Compose mounts them with the same permissions, and some containers (PostgreSQL, NetBox, Superset, portal) do not run as root. For images without `*_FILE` support a small wrapper reads the secret at start. |
| Network isolation | `hydra_internal` (`internal: true`): PostgreSQL and Redis have no way out. `hydra_data` (`internal: true`): optional local ClickHouse and LLM, no published ports. `hydra_edge`: Traefik and outgoing traffic. Nothing in Hydra runs commands on the infrastructure. |
| One way in | Only 80/443 (Traefik) and 514, 8687 (logs) are exposed on the host. HolmesGPT and the internal Vector ports have no route; the internal Vector ports require a password. |
| Portal | Reads only: checks components and reads numbers from ClickHouse with the `hydra_ro` account. Strict CSP (no external resources, no inline scripts), runs as an unprivileged user on a read-only file system. Settings, Users, inventory import and downloads are for super admins only, checked by Authelia and by the portal itself. |
| Two-factor sign-in | Optional TOTP (`HYDRA_2FA=admin` or `all`); works offline. |
| No automation | Hydra has no tool that changes the infrastructure (no Rundeck, StackStorm or similar); a security test keeps it that way. |
| Identity spoofing | Traefik removes `Remote-*` headers from client requests; only Authelia sets them. The load test (test Zabbix only) cannot reach the services that trust those headers. |
| Webhook | Allowed only from the Zabbix IP, only `POST /alerts/event/zabbix`, with an API key and a rate limit. |
| Docker socket | Traefik does **not** use the Docker socket (routes are in a file). |
| Alert storms | hydra-intake drops repeats; the portal queue runs one investigation per host (`ALERT_DEDUP_MINUTES`). |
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
hydra restart intake         # restart a service
hydra backup list            # backups
```

- **Changing the alert question or rule:** the question is `config/intake/alert_question.txt`, the level
  `AI_MIN_SEVERITY` in `.env`; then `hydra update` (restarts hydra-intake and the portal).
- **New or changed AI skill:** Settings → Skills (edit, rules, versions, test on an incident — no restart).
- **Inventory without NetBox:** Settings → Inventory → upload an RVTools export (`.xlsx`) or a device list (Excel/CSV). The AI then knows where every host lives (see CONFIGURATION §13a).
- **Backup:** automatic (before every update and every night at 02:17, `BACKUP_*` in `.env`).
  The archive contains passwords — copy it to a second place regularly.
- **Upgrade:** change a version in `versions.env` → `hydra update` (online, pulls new images) → option 2 (new bundle).

## 10. Troubleshooting

> First run **`hydra diag`** (diagnostics of the whole system, report in `diag/`).
> The complete guide with steps for the most common errors: **[docs/troubleshooting.md](troubleshooting.md)**.

| Symptom | Cause / fix |
|---|---|
| Email "AI analysis FAILED" | AI server unavailable, vLLM without `--enable-auto-tool-choice`, or the queue was busy too long during an alert storm. Check option 3 and `hydra errors holmes`. |
| Sign-in loops | DNS for `auth.<domain>` or the certificate. Check that `HYDRA_DOMAIN` is the same everywhere. |
| Authelia: "LDAP Result Code 49" | Wrong password or DN of the service account (`secrets/ldap_bind_password`, `LDAP_BIND_USER`). |
| Authelia: x509 error to AD | The AD CA certificate is missing in `certs/trusted/`. |
| Zabbix webhook: HTTP 403 | The Zabbix IP is not in `ZABBIX_SOURCE_CIDRS`. |
| Zabbix webhook: HTTP 401 | `hydraKey` in Zabbix does not match `secrets/zabbix_webhook_key` (download the media type again from Settings). |
| No logs in ClickHouse | Vector logs (`hydra logs vector`); do devices send to `:514`; are they in `LOG_SOURCE_CIDRS`; the `hydra_writer` account on the Storage server. Messages that are not valid syslog are dropped by Vector (see its log). |
| HolmesGPT does not see NetBox | Token not entered (option 4). With an external NetBox: firewall (rule 12a), `NETBOX_URL` in `.env`, or a CA certificate missing in `certs/trusted/`. |
| Superset without the ClickHouse database | The Storage server was not reachable during initialization: `docker compose up superset-init`. |

## 11. Repository layout

```
hydra/                      (default /opt/hydra)
├── README.md                     ← product overview
├── CHANGELOG.md                  ← version 2.0: contents and known limits
├── VERSION                       ← 2.0.0
├── install.sh                    ← installer: gum TUI, options 1–5
├── hydra                         ← daily command (hydra help)
├── diag.sh                       ← diagnostics of the whole system (hydra diag [quick|logs])
├── testlinks.sh                  ← every link between tools (hydra test links)
├── backup.sh                     ← backup and restore (hydra backup / hydra restore)
├── lib/common.sh                 ← helpers shared by the scripts
├── lib/smtp_test.py              ← hydra test email (runs inside the portal)
├── loadtest/                     ← hydra loadtest: test hosts + incidents + syslog for a TEST Zabbix, report
├── docker-compose.yml            ← all services of the Hydra server
├── versions.env                  ← fixed Docker image versions
├── .env.example                  ← example settings (the real .env is written by install.sh)
├── docs/
│   ├── install.md                ← step-by-step installation
│   ├── configuration.md          ← reference of all settings
│   ├── zabbix-integration.md     ← Zabbix ↔ Hydra setup guide
│   ├── zabbix-anomaly-triggers.md ← unusual metrics: baseline/anomaly trigger recipes
│   ├── troubleshooting.md        ← common errors and how to fix them
│   ├── architecture.md           ← diagrams, flows, ports, read-only guarantees
│   ├── testing.md                ← Hydra's own tests (hydra selftest)
│   ├── code-map.md               ← what every file, function and route does (generated by tests/code_map.py)
│   ├── reference.md              ← servers, components, ports, commands, security, layout
│   ├── modules.md                ← every module, the rules between modules, who talks to whom
│   ├── modules/                  ← one page per module: what it does, maintenance, communication, tests
│   ├── loadtest.md               ← hydra loadtest user guide
│   └── img/                      ← portal screenshots and the tour GIF (demo mode; tests/screenshots.py)
├── config/
│   ├── traefik/traefik.yml       ← static configuration (entry :443)
│   ├── traefik/dynamic.yml       ← routes, SSO, security headers, TLS
│   ├── authelia/configuration.yml← SSO with Active Directory, access rules, 2FA
│   ├── portal/                   ← home page server (Python stdlib): server.py starts it; one file per area
│   │                               (core, checks, incidents, ai_queue, holmes, zabbix_sync, memory, logs_api,
│   │                               users, settings_api, http_app …), vendor/drain3, static/ui (built UI)
│   ├── intake/                   ← hydra-intake: intake.py (receives Zabbix alerts), alert_question.txt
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
│   └── zabbix/hydra-webhook-mediatype.js
├── ui/                           ← portal UI source (Svelte 5 + Vite) → builds to config/portal/static/ui/
├── tests/                        ← Hydra's own tests (tests/run.sh = hydra selftest)
├── paste/cmd.sh                  ← commands for "hydra paste"
├── secrets/                      ← (generated by install.sh, NEVER in git)
├── certs/                        ← (generated by install.sh, NEVER in git)
├── runtime/  out/                ← (generated by install.sh, NEVER in git); runtime/portal = portal settings (Drain3), runtime/skills = edited skills, runtime/loadtest = load test journal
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
| HolmesGPT | MIT |
| Vector | MPL 2.0 |
| PostgreSQL | PostgreSQL License |
| Redis 7.2 (pinned version; 7.4+ is no longer open source) | BSD-3 |
| Zabbix 7 (existing, not part of this repository) | AGPL 3.0 |
| Qwen3.6 model | Apache 2.0 |
| gum (TUI for install.sh) | MIT |

**The code of this repository** (install.sh, hydra, diag.sh, portal, configurations, templates,
documentation) is published under the **Apache 2.0** license — see [`LICENSE`](../LICENSE) and
[`NOTICE`](../NOTICE). Free use, modification and distribution, also in commercial
(enterprise) environments, keeping the copyright and license notices.
The components in the table above are not modified or distributed as part of this code: they
run as separate Docker images under their own licenses.
