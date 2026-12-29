# Hydra AIOps — architecture, data flows and ports

> This document is the "picture" of the whole system. Every module on its own page, with the rules between
> modules and who talks to whom, is in [MODULES.md](MODULES.md). Mermaid diagrams render automatically
> as graphics in GitLab/GitHub/Gitea, VS Code (Markdown Preview Mermaid), Obsidian and similar.
> For places where Mermaid does not work, there is an ASCII version at the end.

---

## 0. Legend

| Mark | Meaning |
|---|---|
| 🖥️ **Server** | Physical or virtual machine |
| 🐳 **Container** | Docker container (started by `docker compose` on the Hydra server) |
| 🗄️ **Database** | A service that stores data (PostgreSQL, Redis, ClickHouse) |
| 🌐 **External service** | Already exists in your network, Hydra only uses it (Zabbix, AD, SMTP, K8s) |
| 🔒 `hydra_internal` | Docker network **without a way out** of the host (`internal: true`) — databases and the applications that use them |
| 🔒 `hydra_data` | Docker network **without a way out** — optional local ClickHouse and local LLM |
| 🔒 `hydra_automation` / `hydra_rundeck` | internal networks of StackStorm and Rundeck |
| 🔓 `hydra_edge` | Docker network for Traefik and outgoing traffic to the AI server, Storage server, Zabbix, AD, K8s |
| 🔓 `hydra_jobs` / `hydra_st2jobs` | outgoing networks only for what runs commands (Rundeck / StackStorm runners, kept apart) — no shared network with services that trust identity headers |
| ➡️ **R/O** | Read-only — no AI component changes the infrastructure |

---

## 1. The whole picture (who is where)

```mermaid
flowchart LR
    %% ======================= USERS =======================
    ENG(["👷 L2/L3 engineers<br/>(web browser)"])

    %% ======================= EXISTING SYSTEMS =======================
    subgraph EXT["🌐 EXISTING SYSTEMS IN THE DATA CENTER (not installed by Hydra)"]
        direction TB
        ZBX["🌐 Zabbix 7<br/>(separate server)<br/>Web/API :443"]
        AD["🌐 Active Directory / LDAP<br/>LDAPS :636"]
        SMTP["🌐 Internal SMTP<br/>:25 / :587"]
        K8S["🌐 Kubernetes API<br/>:6443"]
        DEV["🌐 Network devices and servers<br/>(syslog sources)"]
    end

    %% ======================= AI SERVER =======================
    subgraph S1["🖥️ AI SERVER — vLLM (existing)"]
        LLM["🐳 vLLM<br/>Qwen3.6-35B-A3B<br/>OpenAI API :8000 /v1<br/>NVIDIA H200"]
    end

    %% ======================= HYDRA SERVER =======================
    subgraph S2["🖥️ HYDRA SERVER (Docker Compose)"]
        direction TB

        subgraph EDGE["🔓 network hydra_edge"]
            direction TB
            TRAEFIK["🐳 Traefik v3<br/>:443 HTTPS (the only web entry)<br/>:80 → redirect to 443"]
            AUTHELIA["🐳 Authelia (SSO, 2FA)<br/>:9091"]
            PORTAL["🐳 Hydra portal<br/>:8080<br/>(incidents, chat, map, queue)"]
            KEEPUI["🐳 Keep UI<br/>:3000"]
            KEEPAPI["🐳 Keep API<br/>:8080<br/>dedup · correlation · workflows"]
            HOLMES["🐳 HolmesGPT server<br/>:5050<br/>(NOT exposed through Traefik)"]
            NETBOX["🐳 NetBox (+ worker)<br/>:8080"]
            SUPERSET["🐳 Superset<br/>:8088"]
            VECTOR["🐳 Vector<br/>syslog :514 udp/tcp<br/>HTTP logs :8687<br/>Keep reports :8688/:8689 (internal, password)"]
        end

        subgraph INT["🔒 network hydra_internal (no way out)"]
            direction TB
            PG[("🗄️ PostgreSQL 16<br/>:5432<br/>databases: netbox, keep,<br/>superset, authelia, rundeck")]
            REDIS[("🗄️ Redis 7<br/>:6379<br/>NetBox queue/cache,<br/>Superset cache,<br/>Authelia sessions")]
        end
    end

    %% ======================= STORAGE SERVER =======================
    subgraph S3["🖥️ STORAGE SERVER — ClickHouse"]
        CH[("🗄️ ClickHouse<br/>HTTP :8123 / HTTPS :8443<br/>Native :9000<br/>hydra.logs<br/>hydra.ai_reports")]
    end

    %% ======================= FLOWS =======================
    ENG -- "HTTPS :443" --> TRAEFIK
    TRAEFIK -- "forward-auth" --> AUTHELIA
    AUTHELIA -- "LDAPS :636" --> AD
    TRAEFIK --> PORTAL & KEEPUI & NETBOX & SUPERSET
    KEEPUI --> KEEPAPI

    ZBX -- "① webhook HTTPS :443<br/>(X-API-KEY)" --> TRAEFIK
    TRAEFIK -- "/alerts/event/zabbix" --> KEEPAPI
    KEEPAPI -- "② POST /internal/ask" --> PORTAL
    PORTAL -- "queue → /api/chat" --> HOLMES
    HOLMES -- "③ LLM :8000" --> LLM
    HOLMES -. "R/O Zabbix API" .-> ZBX
    HOLMES -. "R/O GET" .-> NETBOX
    HOLMES -. "R/O SELECT :8123" .-> CH
    HOLMES -. "R/O view RBAC :6443" .-> K8S
    KEEPAPI -- "④ email :587" --> SMTP
    KEEPAPI -- "⑤ report :8688 (internal)" --> VECTOR

    DEV -- "syslog :514" --> VECTOR
    VECTOR -- "batch INSERT :8123<br/>10 s / 5000 events" --> CH
    SUPERSET -- "SELECT :8123" --> CH

    KEEPAPI --- PG
    NETBOX --- PG & REDIS
    SUPERSET --- PG & REDIS
    AUTHELIA --- PG & REDIS

    %% ======================= STYLES =======================
    classDef server fill:#eef3fb,stroke:#3b6fb6,stroke-width:2px,color:#1b2a41
    classDef ext fill:#f4f4f4,stroke:#888,stroke-dasharray:4 3,color:#333
    classDef container fill:#ffffff,stroke:#3b6fb6,color:#1b2a41
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px,color:#4a3200
    classDef ai fill:#f1ecfb,stroke:#7a4fc4,stroke-width:2px,color:#2d1a4f
    class ZBX,AD,SMTP,K8S,DEV ext
    class TRAEFIK,AUTHELIA,PORTAL,KEEPUI,KEEPAPI,NETBOX,SUPERSET,VECTOR container
    class PG,REDIS,CH db
    class HOLMES,LLM ai
```

---

## 2. Flow A — Incident: from a Zabbix alert to an AI report in the inbox

```mermaid
sequenceDiagram
    autonumber
    participant Z as 🌐 Zabbix 7
    participant T as 🐳 Traefik
    participant K as 🐳 Keep API
    participant P as 🐳 Portal (queue)
    participant H as 🐳 HolmesGPT
    participant L as 🖥️ AI server (vLLM)
    participant N as 🐳 NetBox
    participant C as 🗄️ ClickHouse (Storage server)
    participant S as 🌐 SMTP
    actor E as 👷 L2/L3

    Z->>T: Webhook (Zabbix media type) HTTPS :443
    T->>K: POST /alerts/event/zabbix (X-API-KEY)
    Note over K: Deduplication (fingerprint)<br/>Correlation into an incident<br/>Filter: only severity ≥ High
    K->>P: POST /internal/ask {"ask": alert context, "hydra_dedup": host}
    Note over P: Shared queue with the chat<br/>One investigation per host<br/>(ALERT_DEDUP_MINUTES)
    P->>H: POST /api/chat
    loop Agent loop (5–30 steps)
        H->>L: Prompt + tool results
        L-->>H: Next tool call
        H->>Z: R/O JSON-RPC (problem.get, event.get, history.get)
        H->>N: R/O GET /api/dcim/interfaces/, /api/ipam/...
        H->>C: R/O SELECT from hydra.logs
    end
    H-->>P: {"analysis": "Root cause ... recommendation ..."}
    P-->>K: the same answer, unchanged
    K->>S: Email: alert + AI analysis
    S-->>E: 📧 Report in the inbox
    K->>C: report → Vector :8688 → INSERT hydra.ai_reports
    Note over C: Superset shows trends,<br/>MTTR and the archive of AI reports
```

**What does NOT happen:** neither Keep nor HolmesGPT ever sends a command to network devices,
servers or Kubernetes. The engineer reads the report and decides what to do.

---

## 3. Flow B — Logs: from a device to ClickHouse

```mermaid
flowchart LR
    DEV["🌐 Switch / Router / FW<br/>Linux servers"] -- "syslog UDP/TCP :514" --> SRC
    APP["🌐 Applications<br/>(JSON over HTTP)"] -- "HTTP POST :8687" --> SRC

    subgraph V["🐳 Vector (Hydra server)"]
        direction LR
        SRC["Sources<br/>syslog + http_server"] --> GRD{"Guard<br/>allowed sender?<br/>under the rate limit?"}
        GRD -- "no" --> DROP0["🗑️ dropped"]
        GRD -- "yes" --> VRL["VRL transform<br/>field normalization<br/>severity → number"]
        VRL --> FLT{"Noise filter<br/>at or above LOG_MIN_SEVERITY?<br/>(default info)"}
        FLT -- "YES (emerg…info)" --> BUF["Disk buffer<br/>(survives a Storage server outage)"]
        FLT -- "NO (debug)" --> DROP["🗑️ dropped"]
    end

    BUF -- "batch: 10 s or 5000 events<br/>gzip · HTTP(S) :8123" --> CH[("🗄️ ClickHouse<br/>hydra.logs<br/>TTL 90 days")]

    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class CH db
```

> **Why INFO stays by default:** systemd start/stop and reboot messages, which the AI uses, are INFO (6), and
> network devices send `LINEPROTO-5-UPDOWN` and BGP changes at NOTICE (5). Only DEBUG (7) is dropped.
> `LOG_MIN_SEVERITY=notice` saves disk; it is applied with `hydra update`.

---

## 4. Flow C — User sign-in (SSO)

```mermaid
sequenceDiagram
    autonumber
    actor E as 👷 Engineer
    participant T as 🐳 Traefik :443
    participant A as 🐳 Authelia :9091
    participant AD as 🌐 Active Directory :636
    participant APP as 🐳 NetBox / Keep / Superset / portal

    E->>T: https://netbox.hydra.local
    T->>A: forward-auth: signed in?
    A-->>E: No → sign-in page (auth.hydra.local)
    E->>A: user name + AD password (+ TOTP code with HYDRA_2FA)
    A->>AD: LDAP bind + group check
    AD-->>A: OK, group "Hydra-Users"
    A-->>T: OK + headers Remote-User / Remote-Groups
    T->>APP: request + Remote-User header
    Note over APP: The application trusts the header<br/>(only Traefik and Authelia set it;<br/>containers that run commands cannot reach it)<br/>→ no second sign-in
```

---

## 5. Option: PostgreSQL on a separate server

By default PostgreSQL and Redis run as containers on the Hydra server, in the isolated network
`hydra_internal`. If you want the database separate (backup policy, DBA team, more RAM):

```mermaid
flowchart LR
    subgraph S2["🖥️ HYDRA SERVER"]
        APPS["🐳 Keep · NetBox · Superset · Authelia · Rundeck"]
        REDIS[("🗄️ Redis 7 :6379<br/>(stays local,<br/>cache/sessions only)")]
    end
    subgraph S4["🖥️ DB SERVER (optional) — PostgreSQL"]
        PG[("🗄️ PostgreSQL 16 :5432<br/>netbox · keep · superset · authelia · rundeck")]
    end
    APPS -- "TCP :5432 (TLS)" --> PG
    APPS --- REDIS
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class PG,REDIS db
```

| | PostgreSQL in a container (Hydra server) | PostgreSQL on a DB server |
|---|---|---|
| Simplicity | ✅ everything in one `docker compose up` | ➖ separate installation and maintenance |
| Isolation | ✅ network without a way out, no open port | ➖ port 5432 must pass the firewall (only from the Hydra server) |
| Backup / HA | ➖ `hydra backup` (`pg_dumpall`) | ✅ standard DBA tools, replica, PITR |
| Hydra server failure | ➖ the applications and the database are lost together (restore from backup) | ✅ data untouched |
| **Recommendation** | To start and for a smaller team | When the system becomes critical |

Redis always stays local on the Hydra server: it holds only cache, queues and sessions, so it
does not need to go over the network. `install.sh` asks: *"Where does PostgreSQL run?"*.

### 5A. Option: ClickHouse and the LLM on the Hydra server

ClickHouse (Storage server) and the LLM (AI server) are meant to run on separate servers. For a
test, a smaller site or a server with a GPU, option 1 can run them as containers on the Hydra server:

```mermaid
flowchart LR
    subgraph S2["🖥️ HYDRA SERVER"]
        APPS["🐳 HolmesGPT · Vector · Superset · portal"]
        subgraph DATA["🔒 network hydra_data (no way out, no published ports)"]
            CH[("🗄️ ClickHouse :8123<br/>profile localch")]
            LLM["🐳 llm<br/>vLLM :8000 (GPU) or<br/>Ollama :11434 (GPU/CPU)"]
        end
    end
    APPS -- "SQL (hydra_ro / hydra_writer)" --> CH
    APPS -- "OpenAI API /v1" --> LLM
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class CH db
```

| | Separate server | Container on the Hydra server |
|---|---|---|
| Security | ✅ separate data and GPU; one failing does not take down the other | ➖ everything on one host (but the `hydra_data` network is isolated) |
| Resources | ✅ ClickHouse and the LLM do not take CPU/RAM from Hydra | ➖ the Hydra server needs a GPU (vLLM) and a large disk (ClickHouse) |
| Simplicity | ➖ separate installation | ✅ `install.sh` prepares everything (schema, accounts, model) |
| **Recommendation** | Production | Test, smaller site, server with a GPU |

---

## 6. What is what — component inventory

| Component | Type | Where it runs | Port (internal) | Exposed outside? | Stores data? |
|---|---|---|---|---|---|
| vLLM or Ollama + Qwen3.6-35B-A3B | 🐳 service (existing) **or container `llm`** | AI server, or Hydra server (profile `localvllm` / `localollama` / `localollamacpu`) | 8000 / 11434 (`/v1`) | AI server: only to the Hydra server; local: ❌ never | model (`models/` when local) |
| Traefik | 🐳 container | Hydra server | 80, 443 | ✅ **the only web entry** | certificates (mounted) |
| Authelia | 🐳 container | Hydra server | 9091 | through Traefik (`auth.`) | in PostgreSQL |
| Hydra portal | 🐳 container | Hydra server | 8080 | through Traefik (`portal.`) | small: `runtime/portal` (Drain3 settings), `runtime/skills` (edited skills); reads ClickHouse as `hydra_ro`, writes ratings, inventory and case vectors as `hydra_rating` |
| Drain3 (in the portal) | 🧩 module | inside the portal container | — | ❌ | no (reads `hydra.log_patterns_hourly`) |
| Embedding model `nomic-embed-text` | 🧠 model in Ollama (or `EMBED_URL`) | where Ollama runs | 11434 | ❌ | vectors in `hydra.case_vectors` |
| Rundeck *(optional)* | 🐳 container | Hydra server (profile `rundeck`) | 4440 | through Traefik (`rundeck.`) | in PostgreSQL (database `rundeck`) |
| StackStorm *(optional)* | 🐳 ~16 containers | Hydra server (profile `stackstorm`) | 80 (st2web) | through Traefik (`st2.`), admins only | MongoDB/RabbitMQ/Redis on `hydra_automation` |
| Keep UI | 🐳 container | Hydra server | 3000 | through Traefik (`keep.`) | no |
| Keep API | 🐳 container | Hydra server | 8080 | through Traefik (`keep-api.`, webhook only) | in PostgreSQL |
| HolmesGPT | 🐳 container | Hydra server | 5050 | ❌ **never** (internal only, with the API key `holmes_api_key`) | no |
| NetBox + worker | 🐳 2 containers **or an existing NetBox** | Hydra server (profile `localnetbox`) or NetBox server | 8080 / 443 | local through Traefik (`netbox.`); external has its own address | in PostgreSQL + media volume |
| Superset + init | 🐳 2 containers | Hydra server | 8088 | through Traefik (`superset.`) | in PostgreSQL |
| Vector | 🐳 container | Hydra server | 514, 8687, 8686 (API) | ✅ 514 and 8687 on the host (for logs) | disk buffer (volume) |
| PostgreSQL 16 | 🗄️ database | Hydra server **or** DB server | 5432 | ❌ (or only to the Hydra server) | ✅ |
| Redis 7 | 🗄️ database (cache) | Hydra server | 6379 | ❌ | temporary |
| ClickHouse | 🗄️ database | Storage server, or Hydra server (profile `localch`) | 8123/8443, 9000 | Storage: only to the Hydra server (+ admin); local: ❌ never | ✅ logs + AI reports |
| Zabbix 7 | 🌐 existing | separate server | 443 (web/API) | — | — |
| Active Directory | 🌐 existing | DC | 636 (LDAPS) | — | — |
| SMTP | 🌐 existing | mail server | 25 / 587 | — | — |
| Kubernetes API | 🌐 existing | K8s cluster | 6443 | — | — |

### Web addresses (example domain `hydra.local`)

| Address | What it opens | Protection |
|---|---|---|
| `https://portal.hydra.local` | Hydra portal: incidents, AI chat, system map | Authelia SSO (Settings: admins only) |
| `https://rundeck.hydra.local` | Rundeck *(optional)* | Authelia SSO (L2/L3 + admins) |
| `https://st2.hydra.local` | StackStorm *(optional)* | Authelia SSO (admins only) + `st2admin` |
| `https://auth.hydra.local` | Authelia sign-in | — |
| `https://keep.hydra.local` | Keep UI (alerts, incidents, workflows) | Authelia SSO |
| `https://keep-api.hydra.local/alerts/event/zabbix` | Receiving the Zabbix webhook | Zabbix IP only + Keep API key (no SSO) |
| `https://netbox.hydra.local` | NetBox (local only; external has its own address) | Authelia SSO |
| `https://superset.hydra.local` | Superset dashboards | Authelia SSO |
| `https://<your-zabbix>` | Zabbix (external link from the portal) | Zabbix sign-in |

---

### ClickHouse tables used by the portal's own features

| Table | Written by | Read by | Purpose |
|---|---|---|---|
| `hydra.log_patterns_hourly` | view `mv_log_patterns_hourly` (runs with its definer, so `hydra_writer` stays INSERT-only) | portal (`hydra_ro`) | kinds of log records per device per hour (numbers masked) → unusual logs |
| `hydra.ai_ratings` | portal (`hydra_rating`) | portal, Superset | stars + note per AI analysis → memory of earlier cases |
| `hydra.case_vectors` | portal (`hydra_rating`) | portal (`hydra_ro`, `cosineDistance`) | meaning of rated cases → semantic memory |
| `hydra.inventory`, `hydra.inventory_imports` | portal (`hydra_rating`) | portal, HolmesGPT | RVTools / device lists |

## 7. Firewall rules between servers

> Everything else: **DENY**. Direction is always "who opens the connection".

| # | Source | Destination | Port / protocol | Purpose |
|---|---|---|---|---|
| 1 | Engineers' network | Hydra server | 443/tcp (80/tcp → redirect) | Web access to the portal |
| 2 | Zabbix server | Hydra server | 443/tcp | Webhook alerts to Keep |
| 3 | Network devices, servers | Hydra server | 514/udp, 514/tcp | Syslog to Vector |
| 4 | Applications (optional) | Hydra server | 8687/tcp | JSON logs to Vector |
| 5 | Hydra server | AI server | 8000/tcp | HolmesGPT → vLLM |
| 6 | Hydra server | Storage server | 8123/tcp (8443 with HTTPS) | Vector writes, HolmesGPT and Superset read |
| 7 | Admin workstation | Storage server | 9000/tcp, 8123/tcp | `clickhouse-client` administration (optional) |
| 8 | Hydra server | Zabbix server | 443/tcp | HolmesGPT R/O API queries |
| 9 | Hydra server | Kubernetes API | 6443/tcp | HolmesGPT R/O (`view` RBAC) |
| 10 | Hydra server | AD domain controller | 636/tcp | Authelia LDAPS |
| 11 | Hydra server | SMTP | 587/tcp (or 25) | Email notifications |
| 12 | Hydra server | DB server *(only if PG is separate)* | 5432/tcp | Applications → PostgreSQL |
| 12a | Hydra server | NetBox server *(only with an existing NetBox)* | 443/tcp | HolmesGPT R/O API (`GET`) |
| 13 | Admin workstation | Hydra server | 22/tcp | SSH administration |

**The AI server and the Storage server never open a connection to the Hydra server** — they only receive.

---

## 8. Read-only guarantees (who may do what)

| Who | To what | Credential | What technically prevents writing |
|---|---|---|---|
| HolmesGPT | Zabbix API | API token of the user `hydra-ro` | Zabbix user role with only `*.get` API methods; the real token is forced with `extra_headers` |
| HolmesGPT | NetBox API | v2 token of the user `hydra-holmes` | NetBox "Write enabled = off" + only "Can view" + the Holmes HTTP tool allows only `GET` |
| HolmesGPT | ClickHouse | user `hydra_ro` | profile `readonly = 2 CONST` (no writes, no DDL) + Holmes database tool `read_only: true` |
| HolmesGPT | Kubernetes | ServiceAccount `hydra-holmes` | ClusterRole `view` (cannot even see Secrets) |
| HolmesGPT | bash / internet | — | the `bash` and `internet` tools are **off** |
| Superset | ClickHouse | user `hydra_ro` | the same read-only profile |
| Portal | ClickHouse | users `hydra_ro`, `hydra_rating` | `hydra_ro` SELECT only; `hydra_rating` may only INSERT into `ai_ratings`, `incident_dismissals`, `inventory`, `inventory_imports`, `case_vectors` |
| Load test *(test only)* | test Zabbix | its own user `hydra-loadtest` | may write ONLY to the host group `Hydra loadtest`; the generator refuses a Super admin or a token that can write elsewhere ([LOADTEST.md](LOADTEST.md)) |
| Vector | ClickHouse | user `hydra_writer` | only `INSERT` into `hydra.logs`, `hydra.ai_reports`, `hydra.alert_events`, `hydra.log_sources`; only from the Hydra server IP (local: only from the isolated `hydra_data` network) |
| Keep | ClickHouse | — | Keep has **no** ClickHouse account: it sends reports to Vector (internal ports 8688/8689, with a password) |
| Keep | Zabbix | — | Keep only **receives** the webhook; a Zabbix provider that could change Zabbix is not used |

---

## 9. ASCII version (for a terminal / places without Mermaid)

```text
                          👷 L2/L3 engineers
                                  │ HTTPS :443
                                  ▼
┌─────────────────────── 🖥️ HYDRA SERVER (Docker Compose) ───────────────────────┐
│  ── network hydra_edge ────────────────────────────────────────────────────    │
│                                                                                │
│   Traefik :80/:443 ──forward-auth──► Authelia :9091 ──LDAPS :636──► 🌐 AD       │
│     │                                                                          │
│     ├──► Portal :8080  (incidents, chat, map, queue) ◄── ② /internal/ask ──┐   │
│     ├──► Keep UI :3000 ──► Keep API :8080 ◄── ① webhook :443 ── 🌐 Zabbix │   │
│     ├──► NetBox :8080                │  └─────────────────────────────────┘   │
│     └──► Superset :8088              │ portal queue → POST /api/chat          │
│              │                       ▼                                         │
│              │               HolmesGPT :5050 (no route in Traefik)             │
│              │                 │  ├─ R/O JSON-RPC ──────────► 🌐 Zabbix        │
│              │                 │  ├─ R/O GET ───────────────► NetBox           │
│              │                 │  ├─ R/O view :6443 ────────► 🌐 Kubernetes    │
│              │                 │  └─ R/O SELECT :8123 ──────────────┐          │
│              │                 └─ ③ :8000 ──────────────┐           │          │
│                                                         │           │          │
│   Keep API ── ④ email :587 ──► 🌐 SMTP ──► 📧 L2/L3      │           │          │
│   Keep API ── ⑤ report :8688 ──┐                         │           │          │
│                                ▼                         │           │          │
│   🌐 devices ── syslog :514 ──► Vector ── batch :8123 ───┼───────┐   │          │
│   🌐 applications ── :8687 ──►  (guard, filter, buffer)  │       │   │          │
│                                                         │       │   │          │
│  ── network hydra_internal (internal: true) ───────     │       │   │          │
│   PostgreSQL 16 :5432 (keep, netbox, superset, authelia, rundeck) │   │          │
│   Redis 7 :6379 (cache, queues, sessions)               │       │   │          │
│  ── networks hydra_jobs (Rundeck), hydra_st2jobs (StackStorm runners) │      │
│   (optional: PostgreSQL on a 🖥️ DB SERVER :5432)         │       │   │          │
└─────────────────────────────────────────────────────────┼───────┼───┼──────────┘
                                                          ▼       ▼   ▼
                         ┌────────────────────────┐   ┌─────────────────────────────┐
                         │ 🖥️ AI SERVER            │   │ 🖥️ STORAGE SERVER            │
                         │ vLLM :8000 /v1          │   │ ClickHouse :8123 / :9000     │
                         │ Qwen3.6-35B-A3B         │   │  hydra.logs       (90 days)  │
                         │ NVIDIA H200             │   │  hydra.ai_reports (2 years)  │
                         └────────────────────────┘   │  hydra.alert_events (2 years)│
                                                      └─────────────────────────────┘
```

---

## 10. Notes about versions (checked December 2026)

- **HolmesGPT (v0.49):** the old endpoint `/api/investigate` no longer exists.
  The portal calls **`POST /api/chat`** with the field `ask`, and the answer comes in the field
  `analysis` (streamed as SSE events for the chat).
- **HolmesGPT runbooks** were replaced by the **"skills"** format
  (`skills/<name>/SKILL.md`). That is why the L2 triage is in
  `config/holmes/skills/l2_network/SKILL.md` instead of `runbooks/`.
- **HolmesGPT** already has built-in connectors for **Zabbix** (HTTP JSON-RPC) and **ClickHouse**
  (database toolset with `read_only: true`), so no custom code is written for them.
  NetBox uses the generic HTTP connector with only the `GET` method allowed.
- **Keep → ClickHouse:** a Keep workflow cannot safely put a database password into an HTTP
  header, so it sends AI reports and alert states to **Vector** on the internal ports 8688/8689
  (not published on the host, with their own password). Vector writes them with its only write
  account (`hydra_writer`), with a disk buffer.
- **Vector 0.63:** replacing `${VARIABLES}` in the configuration is off by default, so the
  address and password are read through the "directory" secret backend; the guard
  (allowed senders, rate limit) is generated at start.
- **NetBox 4.7:** a v2 API token is used (`Bearer nbt_<key>.<token>`); v1 tokens are deprecated
  and will be removed in NetBox 5.0.
- **NetBox local or external:** NetBox can be a container on the Hydra server
  (profile `localnetbox`) or an existing NetBox outside Docker (`NETBOX_MODE=external`,
  `NETBOX_URL`). In external mode HolmesGPT reads it only through the API (`GET`),
  and Traefik does not create the `netbox.<domain>` route.
- **Portal:** Homer was replaced by Hydra's own portal (`config/portal/`): a static page without
  a CDN + a small Python service that checks the components every 10 s and reads numbers from
  ClickHouse with the `hydra_ro` account. The animation shows only real events.
- **Automation (optional):** Rundeck (profile `rundeck`) and StackStorm (profile
  `stackstorm`). Hydra never calls them automatically; an engineer starts every action.
