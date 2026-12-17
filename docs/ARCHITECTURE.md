# Hydra AIOps — Arhitektura, tokovi podataka i portovi

> Ovaj dokument je „slika“ celog sistema. Mermaid dijagrami se automatski
> prikazuju kao grafika u GitLab/GitHub/Gitea, VS Code (Markdown Preview
> Mermaid), Obsidian-u i sl. Za mesta gde Mermaid ne radi, na dnu je ASCII verzija.

---

## 0. Legenda

| Oznaka | Značenje |
|---|---|
| 🖥️ **Server** | Fizička ili virtuelna mašina |
| 🐳 **Kontejner** | Docker kontejner (pokreće ga `docker compose` na Hydra serveru) |
| 🗄️ **Baza** | Servis koji čuva podatke (PostgreSQL, Redis, ClickHouse) |
| 🌐 **Spoljni servis** | Već postoji u vašoj mreži, Hydra ga samo koristi (Zabbix, AD, SMTP, K8s) |
| 🔒 `hydra_internal` | Docker mreža **bez izlaza** van hosta (`internal: true`) — samo baze i aplikacije koje ih koriste |
| 🔒 `hydra_data` | Docker mreža **bez izlaza** — opcioni lokalni ClickHouse i lokalni LLM |
| 🔓 `hydra_edge` | Docker mreža za Traefik i odlazni saobraćaj ka AI serveru, Storage serveru, Zabbix-u, AD-u, K8s-u |
| ➡️ **R/O** | Samo čitanje (read-only) — nijedna AI komponenta ne menja infrastrukturu |

---

## 1. Celokupna slika (ko je gde)

```mermaid
flowchart LR
    %% ======================= KORISNICI =======================
    ENG(["👷 L2/L3 inženjeri<br/>(web browser)"])

    %% ======================= POSTOJEĆI SISTEMI =======================
    subgraph EXT["🌐 POSTOJEĆI SISTEMI U DATA CENTRU (ne instaliramo ih)"]
        direction TB
        ZBX["🌐 Zabbix 7.0.2<br/>(zaseban server)<br/>Web/API :443"]
        AD["🌐 Active Directory / LDAP<br/>LDAPS :636"]
        SMTP["🌐 Interni SMTP<br/>:25 / :587"]
        K8S["🌐 Kubernetes API<br/>:6443"]
        DEV["🌐 Mrežna oprema i serveri<br/>(syslog izvori)"]
    end

    %% ======================= AI SERVER =======================
    subgraph S1["🖥️ AI SERVER — vLLM (postoji)"]
        LLM["🐳 vLLM<br/>Qwen3.6-35B-A3B<br/>OpenAI API :8000 /v1<br/>NVIDIA H200"]
    end

    %% ======================= HYDRA SERVER =======================
    subgraph S2["🖥️ HYDRA SERVER (Docker Compose)"]
        direction TB

        subgraph EDGE["🔓 mreža hydra_edge"]
            direction TB
            TRAEFIK["🐳 Traefik v3<br/>:443 HTTPS (jedini ulaz za web)<br/>:80 → redirect na 443"]
            AUTHELIA["🐳 Authelia (SSO)<br/>:9091"]
            HOMER["🐳 Hydra portal<br/>:8080<br/>(mapa sistema, status uživo)"]
            KEEPUI["🐳 Keep UI<br/>:3000"]
            KEEPAPI["🐳 Keep API<br/>:8080<br/>dedup · korelacija · workflow"]
            HOLMES["🐳 HolmesGPT server<br/>:5050<br/>(NIJE izložen kroz Traefik)"]
            NETBOX["🐳 NetBox (+ worker)<br/>:8080"]
            SUPERSET["🐳 Superset<br/>:8088"]
            VECTOR["🐳 Vector<br/>syslog :514 udp/tcp<br/>HTTP logovi :8687<br/>Keep izveštaji :8688/:8689 (interno)"]
        end

        subgraph INT["🔒 mreža hydra_internal (bez izlaza)"]
            direction TB
            PG[("🗄️ PostgreSQL 16<br/>:5432<br/>baze: netbox, keep,<br/>superset, authelia")]
            REDIS[("🗄️ Redis 7<br/>:6379<br/>NetBox queue/cache,<br/>Superset cache,<br/>Authelia sesije")]
        end
    end

    %% ======================= STORAGE SERVER =======================
    subgraph S3["🖥️ STORAGE SERVER — ClickHouse"]
        CH[("🗄️ ClickHouse<br/>HTTP :8123<br/>Native :9000<br/>hydra.logs<br/>hydra.ai_reports")]
    end

    %% ======================= TOKOVI =======================
    ENG -- "HTTPS :443" --> TRAEFIK
    TRAEFIK -- "forward-auth" --> AUTHELIA
    AUTHELIA -- "LDAPS :636" --> AD
    TRAEFIK --> HOMER & KEEPUI & NETBOX & SUPERSET
    KEEPUI --> KEEPAPI

    ZBX -- "① webhook HTTPS :443<br/>(X-API-KEY)" --> TRAEFIK
    TRAEFIK -- "/alerts/event/zabbix" --> KEEPAPI
    KEEPAPI -- "② POST /api/chat" --> HOLMES
    HOLMES -- "③ LLM :8000" --> LLM
    HOLMES -. "R/O Zabbix API" .-> ZBX
    HOLMES -. "R/O GET" .-> NETBOX
    HOLMES -. "R/O SELECT :8123" .-> CH
    HOLMES -. "R/O view RBAC :6443" .-> K8S
    KEEPAPI -- "④ email :587" --> SMTP
    KEEPAPI -- "⑤ izveštaj :8688 (interno)" --> VECTOR

    DEV -- "syslog :514" --> VECTOR
    VECTOR -- "batch INSERT :8123<br/>10 s / 5000 dog." --> CH
    SUPERSET -- "SELECT :8123" --> CH

    KEEPAPI --- PG
    NETBOX --- PG & REDIS
    SUPERSET --- PG & REDIS
    AUTHELIA --- PG & REDIS

    %% ======================= STILOVI =======================
    classDef server fill:#eef3fb,stroke:#3b6fb6,stroke-width:2px,color:#1b2a41
    classDef ext fill:#f4f4f4,stroke:#888,stroke-dasharray:4 3,color:#333
    classDef container fill:#ffffff,stroke:#3b6fb6,color:#1b2a41
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px,color:#4a3200
    classDef ai fill:#f1ecfb,stroke:#7a4fc4,stroke-width:2px,color:#2d1a4f
    class ZBX,AD,SMTP,K8S,DEV ext
    class TRAEFIK,AUTHELIA,HOMER,KEEPUI,KEEPAPI,NETBOX,SUPERSET,VECTOR container
    class PG,REDIS,CH db
    class HOLMES,LLM ai
```

---

## 2. Tok A — Incident: od Zabbix alarma do AI izveštaja u inboxu

```mermaid
sequenceDiagram
    autonumber
    participant Z as 🌐 Zabbix 7.0.2
    participant T as 🐳 Traefik
    participant K as 🐳 Keep API
    participant H as 🐳 HolmesGPT
    participant L as 🖥️ AI server (vLLM)
    participant N as 🐳 NetBox
    participant C as 🗄️ ClickHouse (Storage server)
    participant S as 🌐 SMTP
    actor E as 👷 L2/L3

    Z->>T: Webhook (Zabbix media type) HTTPS :443
    T->>K: POST /alerts/event/zabbix (X-API-KEY)
    Note over K: Deduplikacija (fingerprint)<br/>Korelacija u incident<br/>Filter: samo severity ≥ High<br/>Rate-limit: max N istraga / 10 min
    K->>H: POST /api/chat {"ask": kontekst alarma}
    loop Agentska petlja (5–30 koraka)
        H->>L: Prompt + rezultati alata
        L-->>H: Sledeći poziv alata
        H->>Z: R/O JSON-RPC (problem.get, event.get, history.get)
        H->>N: R/O GET /api/dcim/interfaces/, /api/ipam/...
        H->>C: R/O SELECT iz hydra.logs
    end
    H-->>K: {"analysis": "Root cause ... preporuka ..."}
    K->>S: Email: alarm + AI analiza
    S-->>E: 📧 Izveštaj u inboxu
    K->>C: izveštaj → Vector :8688 → INSERT hydra.ai_reports
    Note over C: Superset prikazuje trendove,<br/>MTTR i arhivu AI izveštaja
```

**Šta se NE dešava:** ni Keep ni HolmesGPT nikada ne šalju komandu ka mrežnoj opremi,
serverima ili Kubernetesu. Inženjer čita izveštaj i sam odlučuje šta radi.

---

## 3. Tok B — Logovi: od uređaja do ClickHouse-a

```mermaid
flowchart LR
    DEV["🌐 Switch / Router / FW<br/>Linux serveri"] -- "syslog UDP/TCP :514" --> SRC
    APP["🌐 Aplikacije<br/>(JSON preko HTTP)"] -- "HTTP POST :8687" --> SRC

    subgraph V["🐳 Vector (Hydra server)"]
        direction LR
        SRC["Sources<br/>syslog + http_server"] --> VRL["VRL transform<br/>normalizacija polja<br/>severity → broj"]
        VRL --> FLT{"Filter<br/>severity ≤ 5 (NOTICE)?"}
        FLT -- "DA (emerg…notice)" --> BUF["Disk buffer<br/>(preživi pad Storage servera)"]
        FLT -- "NE (info, debug)" --> DROP["🗑️ odbačeno"]
    end

    BUF -- "batch: 10 s ili 5000 događaja<br/>gzip · HTTP :8123" --> CH[("🗄️ ClickHouse<br/>hydra.logs<br/>TTL 90 dana")]

    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class CH db
```

> **Zašto NOTICE ostaje:** na mrežnoj opremi su `LINEPROTO-5-UPDOWN`, BGP neighbor
> promene i slični bitni događaji često severity 5. Odbacuju se samo INFO (6) i DEBUG (7).

---

## 4. Tok C — Prijava korisnika (SSO)

```mermaid
sequenceDiagram
    autonumber
    actor E as 👷 Inženjer
    participant T as 🐳 Traefik :443
    participant A as 🐳 Authelia :9091
    participant AD as 🌐 Active Directory :636
    participant APP as 🐳 NetBox / Keep / Superset

    E->>T: https://netbox.hydra.local
    T->>A: forward-auth: da li je prijavljen?
    A-->>E: Nije → login strana (auth.hydra.local)
    E->>A: korisničko ime + AD lozinka (+ 2FA opciono)
    A->>AD: LDAP bind + provera grupe
    AD-->>A: OK, grupa "Hydra-L2"
    A-->>T: OK + header Remote-User / Remote-Groups
    T->>APP: zahtev + Remote-User header
    Note over APP: Aplikacija veruje headeru<br/>(dostupna je SAMO preko Traefika)<br/>→ nema drugog logovanja
```

---

## 5. Opcija: PostgreSQL na zasebnom serveru

Podrazumevano PostgreSQL i Redis rade kao kontejneri na Hydra serveru, u izolovanoj
mreži `hydra_internal`. Ako želite bazu odvojeno (backup politika, DBA tim, više RAM-a):

```mermaid
flowchart LR
    subgraph S2["🖥️ HYDRA SERVER"]
        APPS["🐳 Keep · NetBox · Superset · Authelia"]
        REDIS[("🗄️ Redis 7 :6379<br/>(ostaje lokalno,<br/>samo keš/sesije)")]
    end
    subgraph S4["🖥️ DB SERVER (opciono) — PostgreSQL"]
        PG[("🗄️ PostgreSQL 16 :5432<br/>netbox · keep · superset · authelia")]
    end
    APPS -- "TCP :5432 (TLS)" --> PG
    APPS --- REDIS
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class PG,REDIS db
```

| | PostgreSQL u kontejneru (Hydra server) | PostgreSQL na DB serveru |
|---|---|---|
| Jednostavnost | ✅ sve u jednom `docker compose up` | ➖ zasebna instalacija i održavanje |
| Izolacija | ✅ mreža bez izlaza, nema otvorenog porta | ➖ port 5432 mora kroz firewall (samo od Hydra servera) |
| Backup / HA | ➖ `pg_dump` iz kontejnera | ✅ standardni DBA alati, replika, PITR |
| Pad Hydra servera | ➖ gube se i aplikacije i baza | ✅ podaci netaknuti |
| **Preporuka** | Za start i manji tim | Kad sistem postane kritičan |

Redis uvek ostaje lokalno na Hydra serveru: drži samo keš, red čekanja i sesije,
pa nema potrebe da ide preko mreže. `install.sh` će pitati: *„Gde radi PostgreSQL?“*.

### 5A. Opcija: ClickHouse i LLM na Hydra serveru

Predviđeno je da ClickHouse (Storage server) i LLM (AI server) rade na zasebnim
serverima. Za test, manju lokaciju ili server sa GPU karticom, Opcija 1 nudi da se
podignu kao kontejneri na Hydra serveru:

```mermaid
flowchart LR
    subgraph S2["🖥️ HYDRA SERVER"]
        APPS["🐳 HolmesGPT · Vector · Superset · portal"]
        subgraph DATA["🔒 mreža hydra_data (bez izlaza, bez objavljenih portova)"]
            CH[("🗄️ ClickHouse :8123<br/>profil localch")]
            LLM["🐳 llm<br/>vLLM :8000 (GPU) ili<br/>Ollama :11434 (GPU/CPU)"]
        end
    end
    APPS -- "SQL (hydra_ro / hydra_writer)" --> CH
    APPS -- "OpenAI API /v1" --> LLM
    classDef db fill:#fff6e5,stroke:#d08a00,stroke-width:2px
    class CH db
```

| | Zaseban server | Kontejner na Hydra serveru |
|---|---|---|
| Bezbednost | ✅ odvojeni podaci i GPU; pad jednog ne ruši drugi | ➖ sve na jednom hostu (ali mreža `hydra_data` je izolovana) |
| Resursi | ✅ ClickHouse i LLM ne otimaju CPU/RAM Hydri | ➖ Hydra server mora imati GPU (vLLM) i veliki disk (ClickHouse) |
| Jednostavnost | ➖ zasebna instalacija | ✅ sve priprema `install.sh` (šema, nalozi, model) |
| **Preporuka** | Produkcija | Test, manja lokacija, server sa GPU-om |

---

## 6. Šta je šta — inventar komponenti

| Komponenta | Tip | Gde radi | Port (interno) | Izložen spolja? | Čuva podatke? |
|---|---|---|---|---|---|
| vLLM ili Ollama + Qwen3.6-35B-A3B | 🐳 servis (postoji) **ili kontejner `llm`** | AI server, ili Hydra server (profil `localvllm` / `localollama` / `localollamacpu`) | 8000 / 11434 (`/v1`) | AI server: samo ka Hydra serveru; lokalno: ❌ nikad | model (`models/` kod lokalnog) |
| Traefik | 🐳 kontejner | Hydra server | 80, 443 | ✅ **jedini web ulaz** | sertifikati (volume) |
| Authelia | 🐳 kontejner | Hydra server | 9091 | preko Traefika (`auth.`) | u PostgreSQL |
| Hydra portal | 🐳 kontejner | Hydra server | 8080 | preko Traefika (`portal.`) | ne (samo čita: provere + ClickHouse `hydra_ro`) |
| Rundeck *(opciono)* | 🐳 kontejner | Hydra server (profil `rundeck`) | 4440 | preko Traefika (`rundeck.`) | u PostgreSQL (baza `rundeck`) |
| StackStorm *(opciono)* | 🐳 ~16 kontejnera | Hydra server (profil `stackstorm`) | 80 (st2web) | preko Traefika (`st2.`), samo admini | MongoDB/RabbitMQ/Redis na mreži `hydra_automation` |
| Keep UI | 🐳 kontejner | Hydra server | 3000 | preko Traefika (`keep.`) | ne |
| Keep API | 🐳 kontejner | Hydra server | 8080 | preko Traefika (`keep-api.`, samo webhook) | u PostgreSQL |
| HolmesGPT | 🐳 kontejner | Hydra server | 5050 | ❌ **nikad** (samo interno, uz API ključ `holmes_api_key`) | ne |
| NetBox + worker | 🐳 2 kontejnera **ili postojeći NetBox** | Hydra server (profil `localnetbox`) ili NetBox server | 8080 / 443 | lokalno preko Traefika (`netbox.`); spoljni ima svoju adresu | u PostgreSQL + media volume |
| Superset + init | 🐳 2 kontejnera | Hydra server | 8088 | preko Traefika (`superset.`) | u PostgreSQL |
| Vector | 🐳 kontejner | Hydra server | 514, 8687, 8686 (API) | ✅ 514 i 8687 na hostu (za logove) | disk buffer (volume) |
| PostgreSQL 16 | 🗄️ baza | Hydra server **ili** DB server | 5432 | ❌ (ili samo ka Hydra serveru) | ✅ |
| Redis 7 | 🗄️ baza (keš) | Hydra server | 6379 | ❌ | privremeno |
| ClickHouse | 🗄️ baza | Storage server, ili Hydra server (profil `localch`) | 8123, 9000 | Storage: samo ka Hydra serveru (+ admin); lokalno: ❌ nikad | ✅ logovi + AI izveštaji |
| Zabbix 7.0.2 | 🌐 postojeći | zaseban server | 443 (web/API) | — | — |
| Active Directory | 🌐 postojeći | DC | 636 (LDAPS) | — | — |
| SMTP | 🌐 postojeći | mail server | 25 / 587 | — | — |
| Kubernetes API | 🌐 postojeći | K8s klaster | 6443 | — | — |

### Web adrese (primer domena `hydra.local`)

| Adresa | Šta otvara | Zaštita |
|---|---|---|
| `https://portal.hydra.local` | Hydra portal: interaktivna mapa sistema | Authelia SSO |
| `https://rundeck.hydra.local` | Rundeck *(opciono)* | Authelia SSO (L2/L3 + admini) |
| `https://st2.hydra.local` | StackStorm *(opciono)* | Authelia SSO (samo admini) + `st2admin` |
| `https://auth.hydra.local` | Authelia login | — |
| `https://keep.hydra.local` | Keep UI (alarmi, incidenti, workflow-i) | Authelia SSO |
| `https://keep-api.hydra.local/alerts/event/zabbix` | Prijem Zabbix webhook-a | Keep API ključ (bez SSO) |
| `https://netbox.hydra.local` | NetBox (samo lokalni; spoljni ima svoju adresu) | Authelia SSO |
| `https://superset.hydra.local` | Superset dashboardi | Authelia SSO |
| `https://<vaš-zabbix>` | Zabbix (spoljni link iz portala) | Zabbix login |

---

## 7. Firewall pravila između servera

> Sve ostalo: **DENY**. Smer je uvek „ko inicira konekciju“.

| # | Izvor | Odredište | Port / protokol | Svrha |
|---|---|---|---|---|
| 1 | Mreža inženjera | Hydra server | 443/tcp (80/tcp → redirect) | Web pristup portalu |
| 2 | Zabbix server | Hydra server | 443/tcp | Webhook alarmi ka Keep-u |
| 3 | Mrežna oprema, serveri | Hydra server | 514/udp, 514/tcp | Syslog ka Vector-u |
| 4 | Aplikacije (opciono) | Hydra server | 8687/tcp | JSON logovi ka Vector-u |
| 5 | Hydra server | AI server | 8000/tcp | HolmesGPT → vLLM |
| 6 | Hydra server | Storage server | 8123/tcp | Vector upis, Keep upis, Holmes i Superset čitanje |
| 7 | Admin stanica | Storage server | 9000/tcp, 8123/tcp | `clickhouse-client` administracija (opciono) |
| 8 | Hydra server | Zabbix server | 443/tcp | HolmesGPT R/O API upiti |
| 9 | Hydra server | Kubernetes API | 6443/tcp | HolmesGPT R/O (`view` RBAC) |
| 10 | Hydra server | AD domain controller | 636/tcp | Authelia LDAPS |
| 11 | Hydra server | SMTP | 587/tcp (ili 25) | Email notifikacije |
| 12 | Hydra server | DB server *(samo ako je PG odvojen)* | 5432/tcp | Aplikacije → PostgreSQL |
| 12a | Hydra server | NetBox server *(samo ako se koristi postojeći NetBox)* | 443/tcp | HolmesGPT R/O API (`GET`) |
| 13 | Admin stanica | Hydra server | 22/tcp | SSH administracija |

**AI server i Storage server ne otvaraju nikakve konekcije ka Hydra serveru** — samo primaju.

---

## 8. Read-only garancije (ko sme šta)

| Ko | Ka čemu | Kredencijal | Šta tehnički sprečava pisanje |
|---|---|---|---|
| HolmesGPT | Zabbix API | API token korisnika `hydra-ro` | Zabbix User role sa dozvoljenim API metodama samo `*.get` |
| HolmesGPT | NetBox API | v2 token korisnika `hydra-holmes` | NetBox „Write enabled = off“ + dozvola samo „Can view“ + Holmes HTTP alat dozvoljava samo `GET` |
| HolmesGPT | ClickHouse | korisnik `hydra_ro` | profil `readonly = 2 CONST` (bez upisa i DDL-a) + Holmes database alat `read_only: true` |
| HolmesGPT | Kubernetes | ServiceAccount `hydra-holmes` | ClusterRole `view` (ne vidi ni Secrets) |
| HolmesGPT | bash / internet | — | alati `bash` i `internet` **isključeni** |
| Superset | ClickHouse | korisnik `hydra_ro` | isti read-only profil |
| Vector | ClickHouse | korisnik `hydra_writer` | samo `INSERT` u `hydra.logs`, `hydra.ai_reports`, `hydra.alert_events`; samo sa IP-a Hydra servera (lokalno: samo sa izolovane mreže `hydra_data`) |
| Keep | ClickHouse | — | Keep **nema** ClickHouse nalog: izveštaje šalje Vector-u (interni port 8688/8689) |
| Keep | Zabbix | — | Keep samo **prima** webhook; Zabbix provider koji bi menjao Zabbix se ne koristi |

---

## 9. ASCII verzija (za terminal / mesta bez Mermaid-a)

```text
                          👷 L2/L3 inženjeri
                                  │ HTTPS :443
                                  ▼
┌─────────────────────── 🖥️ HYDRA SERVER (Docker Compose) ───────────────────────┐
│  ── mreža hydra_edge ──────────────────────────────────────────────────────    │
│                                                                                │
│   Traefik :80/:443 ──forward-auth──► Authelia :9091 ──LDAPS :636──► 🌐 AD       │
│     │                                                                          │
│     ├──► Portal :8080         (mapa sistema)                                   │
│     ├──► Keep UI :3000 ──► Keep API :8080 ◄── ① webhook :443 ── 🌐 Zabbix 7.0  │
│     ├──► NetBox :8080                │                                         │
│     └──► Superset :8088              │ ② POST /api/chat                        │
│              │                       ▼                                         │
│              │               HolmesGPT :5050 (bez rute u Traefik-u)            │
│              │                 │  ├─ R/O JSON-RPC ──────────► 🌐 Zabbix        │
│              │                 │  ├─ R/O GET ───────────────► NetBox           │
│              │                 │  ├─ R/O view :6443 ────────► 🌐 Kubernetes    │
│              │                 │  └─ R/O SELECT :8123 ──────────────┐          │
│              │                 └─ ③ :8000 ──────────────┐           │          │
│                                                         │           │          │
│   Keep API ── ④ email :587 ──► 🌐 SMTP ──► 📧 L2/L3      │           │          │
│   Keep API ── ⑤ izveštaj :8688 ──┐                       │           │          │
│                                  ▼                       │           │          │
│   🌐 oprema ── syslog :514 ──► Vector ── batch :8123 ────┼───────┐   │          │
│   🌐 aplikacije ── :8687 ───►  (filter, disk bafer)      │       │   │          │
│                                                         │       │   │          │
│  ── mreža hydra_internal (internal: true) ──────────    │       │   │          │
│   PostgreSQL 16 :5432 (keep, netbox, superset, authelia) │       │   │          │
│   Redis 7 :6379 (keš, redovi, sesije)                   │       │   │          │
│   (opciono: PostgreSQL na 🖥️ DB SERVERU :5432)            │       │   │          │
└─────────────────────────────────────────────────────────┼───────┼───┼──────────┘
                                                          ▼       ▼   ▼
                         ┌────────────────────────┐   ┌─────────────────────────────┐
                         │ 🖥️ AI SERVER            │   │ 🖥️ STORAGE SERVER            │
                         │ vLLM :8000 /v1          │   │ ClickHouse :8123 / :9000     │
                         │ Qwen3.6-35B-A3B         │   │  hydra.logs       (90 dana)  │
                         │ NVIDIA H200             │   │  hydra.ai_reports (2 god.)   │
                         └────────────────────────┘   │  hydra.alert_events (2 god.) │
                                                      └─────────────────────────────┘
```

---

## 10. Napomene vezane za verzije (provereno decembar 2026)

- **HolmesGPT (v0.49):** stari endpoint `/api/investigate` više ne postoji.
  Keep poziva **`POST /api/chat`** sa poljem `ask`, a odgovor stiže u polju `analysis`.
- **HolmesGPT runbook-ovi** su zamenjeni **„skills“** formatom
  (`skills/<ime>/SKILL.md`). Zato L2 trijaža ide u
  `config/holmes/skills/l2-network-triage/SKILL.md` umesto u `runbooks/`.
- **HolmesGPT** već ima ugrađene konektore za **Zabbix** (HTTP JSON-RPC) i **ClickHouse**
  (database toolset sa `read_only: true`), pa se za njih ne piše poseban kod.
  Za NetBox se koristi generički HTTP konektor sa dozvoljenim samo `GET` metodom.
- **Keep → ClickHouse:** Keep workflow ne može bezbedno da ubaci lozinku u HTTP
  zaglavlje, pa AI izveštaje i stanja alarma šalje **Vector-u** na interne portove
  8688/8689 (nisu objavljeni na hostu). Vector ih upisuje svojim jedinim
  nalogom za upis (`hydra_writer`), uz disk bafer.
- **Vector 0.63:** zamena `${PROMENLJIVIH}` u konfiguraciji je podrazumevano
  isključena, pa se adresa i lozinka čitaju preko „directory“ secret backend-a.
- **NetBox 4.7:** koristi se v2 API token (`Bearer nbt_<key>.<token>`); v1 tokeni
  su zastareli i biće uklonjeni u NetBox 5.0.
- **NetBox lokalno ili spoljno:** NetBox može biti kontejner na Hydra serveru
  (profil `localnetbox`) ili postojeći NetBox van Docker-a (`NETBOX_MODE=external`,
  `NETBOX_URL`). U spoljnom režimu HolmesGPT ga čita samo preko API-ja (`GET`),
  a Traefik ne pravi rutu `netbox.<domen>`.
- **Portal:** Homer je zamenjen sopstvenim portalom (`config/portal/`): statična
  stranica bez CDN-a + mali Python servis koji na 10 s proverava komponente i čita
  brojke iz ClickHouse-a nalogom `hydra_ro`. Animacija prikazuje samo stvarne događaje.
- **Automatizacija (opciono):** Rundeck (profil `rundeck`) i StackStorm (profil
  `stackstorm`). Hydra ih ne poziva automatski; radnje pokreće inženjer.
