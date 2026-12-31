# Hydra AIOps 2.0

**AI-assisted incident investigation for data centers strictly air-gapped for maximum security.**

Hydra receives alerts from Zabbix and investigates each one with a local LLM. The LLM has read-only
access to metrics, logs, inventory and the network map. For every alert the on-call engineer gets a
written analysis: the most likely cause, the evidence behind it, and what to check next. Everything
runs on your own servers, and nothing on the infrastructure is changed by Hydra.

| | |
|---|---|
| **Input** | Zabbix 7.x alerts · syslog and JSON logs · NetBox, RVTools or CSV inventory |
| **Output** | An analysis per incident in the portal and by email, archived in ClickHouse, reported in Superset |
| **AI** | Any OpenAI-compatible server: vLLM on GPU or Ollama on GPU or CPU (Qwen models tested) |
| **Access** | Read-only by design: every account the AI uses can only read |
| **Network** | Runs fully offline; installs from an offline bundle |
| **License** | Apache 2.0; every component is open source and self-hosted |

<p align="center">
  <img src="docs/img/tour.gif" width="100%"
       alt="A short tour of the portal: system map, incidents, an AI analysis, the AI chat, unusual logs, settings (demo data)">
</p>
<p align="center"><sub>A 20-second tour of the portal (demo data). Every page is shown below.</sub></p>

## A look around

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/img/pipeline.png"><img src="docs/img/pipeline.png" alt="PIPELINE: the system map"></a>
<b>PIPELINE</b>: every component with its live state, and the packets moving along the links.
</td>
<td width="50%" valign="top">
<a href="docs/img/incidents.png"><img src="docs/img/incidents.png" alt="INCIDENTS: the open problems"></a>
<b>INCIDENTS</b>: every open Zabbix problem with its AI state. Counts per level are on top.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/incident-open.png"><img src="docs/img/incident-open.png" alt="An incident with its AI analysis"></a>
<b>One incident</b>: what Hydra and the AI did, in one line (sources, each step with its time), then the cause, the evidence and what to check, with earlier similar cases, stars and the skills used.
</td>
<td valign="top">
<a href="docs/img/investigation.png"><img src="docs/img/investigation.png" alt="INVESTIGATION: the AI chat"></a>
<b>INVESTIGATION</b>: ask the AI about any alert, host or log. A live pill says what it does now; every step it took is shown, with its time.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/incidents-table.png"><img src="docs/img/incidents-table.png" alt="INCIDENTS as a table"></a>
<b>INCIDENTS · TABLE</b>: the same incidents as compact rows; a row opens the same actions, AI timeline and chat as a card.
</td>
<td valign="top"></td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/logs.png"><img src="docs/img/logs.png" alt="LOGS: one row per machine"></a>
<b>LOGS</b>: one row per machine with unusual logs. It shows what is unusual, since when and how many.
</td>
<td valign="top">
<a href="docs/img/logs-open.png"><img src="docs/img/logs-open.png" alt="LOGS: one machine opened"></a>
<b>One machine</b>: its most frequent records and what changed against its own last days, with a chat to dig in.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/settings.png"><img src="docs/img/settings.png" alt="SETTINGS: users, inventory, skills"></a>
<b>SETTINGS</b> (admins): users and roles, the inventory, skills, backups, the Zabbix media type.
</td>
<td valign="top">
<a href="docs/img/skills.png"><img src="docs/img/skills.png" alt="Skills editor"></a>
<b>Skills</b>: the AI's procedure for each kind of alert. Edit, version and turn them on or off, with no restart.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/inventory.png"><img src="docs/img/inventory.png" alt="Inventory import"></a>
<b>Inventory</b>: import an RVTools export or a CSV. Every card and every AI question then knows where the host is.
</td>
<td valign="top">
<a href="docs/img/drain3.png"><img src="docs/img/drain3.png" alt="Unusual logs settings with a dry run"></a>
<b>Unusual logs</b>: tune Drain3 and try it on any device before you save.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/img/integrations.png"><img src="docs/img/integrations.png" alt="INTEGRATIONS: email rules, webhooks, delivery log, export"></a>
<b>INTEGRATIONS</b>: who gets the email of an alert (by level, host group, days and hours), webhooks to other tools, what was sent, CSV export.
</td>
<td valign="top">
</td>
</tr>
</table>

<a href="docs/img/themes.png"><img src="docs/img/themes.png" width="100%" alt="Six more themes: Graphite, Steel, Ink, Deep ocean, Wallboard and Day"></a>
<p align="center"><sub>Six more themes besides the default, from a dark NOC to a video wall and a bright room. Readability is checked in all seven.</sub></p>

---

## The problem it addresses

When an alert fires, an L2/L3 engineer opens Zabbix for the metrics, searches syslog for that host,
looks up the cabling or the VM placement, and checks whether the same thing happened before. Most of
that time goes to collecting context, not to deciding what to do.

Hydra does the collecting. By the time the engineer opens the incident, the context has been gathered
and summarized: the logs, the metrics, the inventory and earlier similar cases. The engineer still
makes every decision.

---

## What Hydra does

### Investigates every alert
- Zabbix problems are deduplicated, grouped per host and queued. During an alert storm one
  investigation runs per host, not one per alert.
- [HolmesGPT](https://github.com/robusta-dev/holmesgpt) (CNCF Sandbox) drives the investigation.
  It queries Zabbix, the logs in ClickHouse, NetBox, the inventory and optionally Kubernetes,
  in 5–30 steps that the model chooses itself.
- 16 skills cover network, hardware, power and cooling, storage, Linux, Windows,
  PostgreSQL, MSSQL, web services, VMware, Kubernetes, unusual metrics and cross-host correlation.
  Rules choose the skill from Zabbix host groups, templates, tags and the inventory. Skills are edited
  and versioned in the portal, without a restart.
- If the AI server is down, the engineer still gets the alert by email.

### Remembers earlier cases
- Engineers rate each analysis with 1–5 stars and can add a note on what actually fixed it.
- For a new alert of the same kind, Hydra adds up to 3 well-rated analyses to the AI question as
  hints and 2 badly rated ones as warnings. Earlier cases on the same host come first.
- Optional semantic search uses a small local embedding model, so it also finds cases by meaning
  across different alert names.
- Nothing is trained or sent anywhere. The memory is a lookup in your own ClickHouse.

### Finds unusual logs without AI
- Vector receives syslog and JSON logs, drops the noise and writes batches to ClickHouse. A sender
  allowlist and a per-sender rate limit are optional.
- Every 10 minutes each device is compared with its own last 7 days. Three things are reported:
  a new kind of record, a surge, or a regular record that stopped. Drain3 merges records that differ
  only in a disk, port or user name.
- Devices that stop sending logs are reported as well.
- All of these appear as incidents without calling the AI. Tuning is in the portal, with a dry run
  on any device.

### Gives the team one place to work
- **Portal**: incidents with the analysis and an AI chat per incident, free investigation, logs per
  device, inventory, the system map, and settings for administrators.
- **Sign-in** with Active Directory through Authelia, one password for every tool, optional TOTP 2FA.
  Roles come from AD groups.
- **Superset** dashboards: alert trends, MTTR, noisy devices, the archive of AI analyses and how
  engineers rated them.
- **Every AI analysis is traceable**: Hydra stores which read-only tools were called, with which
  queries, and by which model.
- **Notifications**: email rules by level, Zabbix host group, host, days and hours (`hydra notify`), webhooks
  to chat or ticket tools, and a log of every delivery.
- **A second server (optional)**: a standby Hydra keeps a checked copy every 15 minutes and is started by hand
  when the primary is lost (`hydra standby`).

---

## How it works

```
Zabbix ──webhook──► intake ──► portal queue ──► HolmesGPT ◄──► LLM (vLLM / Ollama)
                     │                           │ read-only: Zabbix · ClickHouse · NetBox · inventory · K8s
                     │                           ▼
                     └──────────────► email to L2/L3 · archive in ClickHouse · Superset

devices ──syslog :514──► Vector ──► ClickHouse ──► unusual logs (Drain3) ──► INCIDENTS
```

| Layer | Components |
|---|---|
| Entry and sign-in | Traefik 3.8 (the only HTTPS entry), Authelia 4.39 (Active Directory, 2FA) |
| Alerts | hydra-intake (Hydra's own: keeps every alert on disk, drops repeats, archives, hands Warning and up to the AI) |
| Investigation | HolmesGPT 0.49 + an OpenAI-compatible LLM |
| Data | ClickHouse 26.8 (logs, alerts, reports, ratings), PostgreSQL 16, Redis 7.2 |
| Logs | Vector 0.63, Drain3 (inside the portal) |
| Context | NetBox 4.7 (local or existing), RVTools / CSV inventory |
| Reports | Superset 6.1 |
| Optional | a SIEM copy of all logs |

The complete flows, ports and per-component details are in [docs/architecture.md](docs/architecture.md)
and [docs/reference.md](docs/reference.md).

---

## Security by design

| Area | Measure |
|---|---|
| AI access | Read-only accounts everywhere: a Zabbix API role limited to `*.get`, a NetBox view-only token, a ClickHouse `SELECT`-only account, a Kubernetes `view` role. HTTP tools are limited to listed hosts, paths and methods; shell, internet and connectivity-probe tools are off. |
| Secrets | No password in the code or in `.env`. Secrets are generated at install time (32 random bytes each) and passed as Docker Secrets. |
| Network | Databases sit on `internal: true` Docker networks with no way out. Only Traefik (443; 80 only redirects) and Vector (514, 8687) publish ports, plus 2222 when the optional AI tunnel is on. Traefik does not use the Docker socket. |
| Updates | `hydra signing trust` pins the release key on the server (outside the repository); after that `hydra update` installs and `hydra paste` runs only commits signed with it. |
| Identity | Every route goes through Authelia; identity headers from clients are removed. Admin pages require the admin group, checked by Authelia and again by the portal. |
| Logs | Vector writes with an `INSERT`-only account, so stored logs cannot be changed or deleted through it. |
| Web | Strict CSP (no inline code, nothing loaded from outside), a read-only container file system for the portal, no privileged containers. |
| Proof | `hydra selftest` checks these rules automatically: compose networks, routes, grants, SQL parameters, API methods. It also starts the portal and tries forbidden requests ([docs/testing.md](docs/testing.md)). |

**Prompt injection:** log messages are text an attacker may control, and they reach the LLM.
Read-only access prevents damage to the infrastructure, but an analysis is a suggestion to check,
not a fact.

---

## What Hydra does not do

- **It does not change anything** on servers, network devices, Kubernetes or Zabbix. Remediation stays
  with the engineer. Hydra collects alerts, analyses them and tells the responsible people; it has no
  automation tool.
- **It does not replace monitoring.** Zabbix stays the source of alerts and metrics. Unusual metrics come
  from Zabbix's own baseline and anomaly functions ([recipes](docs/zabbix-anomaly-triggers.md)).
- **It does not send data out.** There is no telemetry and no external model. The one exception is the optional
  test-phase cloud AI (`hydra ai cloud`), which is off by default and shown as CLOUD AI · TEST ONLY while it is on.
- **It is not high-availability yet.** It runs on a single Hydra server, with nightly backups and restore.
- The quality of an analysis depends on the model and on the data Hydra can read. Known limits
  are listed in the [CHANGELOG](CHANGELOG.md#known-limits).

---

## Requirements

| | |
|---|---|
| Hydra server | 8 vCPU, 32 GB RAM, 200 GB SSD; Ubuntu 24.04 or RHEL 9; Docker Engine 24+ and Compose v2.24+ |
| LLM | An OpenAI-compatible server with tool calling. For production, vLLM with Qwen3.6-35B-A3B on one H200. For a trial, Ollama with a small Qwen model on CPU. It can also run on the Hydra server. |
| ClickHouse | A separate storage server (recommended) or a container on the Hydra server |
| Existing | Zabbix 7.x, Active Directory, SMTP; NetBox and Kubernetes optional |

## Getting started

```bash
sudo git clone https://github.com/nsimic2022/hydra-aiops.git /opt/hydra
cd /opt/hydra
sudo ./install.sh        # guided installer: settings, secrets, certificates, images, start
```

After installation, the `hydra` command handles everything else, from any folder:

```bash
hydra status             # health of every component
hydra test links --ai    # every link between the tools, with a real call
hydra selftest           # Hydra's own tests (changes nothing)
hydra update             # update; passwords and settings are kept, a backup is made first
```

The full guide is [docs/install.md](docs/install.md). It covers preparing the AI and storage servers,
Active Directory, the Zabbix read-only account and webhook, the offline bundle, and isolation.

## Documentation

| Document | Contents |
|---|---|
| [install.md](docs/install.md) | Step-by-step installation, every installer question, end-to-end test, isolation, backup |
| [configuration.md](docs/configuration.md) | Every setting: `.env`, secrets, components, the portal, what needs a restart |
| [zabbix-integration.md](docs/zabbix-integration.md) | Zabbix ↔ Hydra: read-only account, media type, actions, sync |
| [zabbix-anomaly-triggers.md](docs/zabbix-anomaly-triggers.md) | Unusual metrics in Zabbix: ready trigger recipes |
| [architecture.md](docs/architecture.md) | Diagrams, flows, port tables, read-only guarantees |
| [modules.md](docs/modules.md) | Every module on its own page (what it does, how it is maintained, how it talks to the rest), the rules between modules, who talks to whom |
| [code-map.md](docs/code-map.md) | What every file, function and route of the code does and where it is used (generated from the code) |
| [reference.md](docs/reference.md) | Servers, components, the `hydra` command, security measures, daily operation, repository layout |
| [troubleshooting.md](docs/troubleshooting.md) | Common problems with exact steps to fix them |
| [testing.md](docs/testing.md) | `hydra selftest`: what is checked and how |
| [loadtest.md](docs/loadtest.md) | `hydra loadtest`: hundreds of test incidents and syslog from a test Zabbix, with safety checks and a report |
| [CHANGELOG.md](CHANGELOG.md) | Contents of version 2.0 and known limits |

## License

The code of this repository is licensed under [Apache 2.0](LICENSE) ([NOTICE](NOTICE)). Every component
runs as its own unmodified Docker image under its own open-source license. A full table is in
[reference.md](docs/reference.md#12-licenses).

*Screenshots are from the portal's demo mode (`?demo=1`).*
