# Automation: Rundeck and StackStorm (optional)

[← Modules](../MODULES.md)

## What it does

Two optional tools for **actions that people start on purpose**. Hydra itself never starts them: the AI
recommends, and an engineer decides.

| Tool | Profile | What |
|---|---|---|
| **Rundeck** | `rundeck` | push-button runbooks. An administrator creates a job (collect diagnostics, restart a service), and L2/L3 run it; everything is logged |
| **StackStorm** | `stackstorm` | event-driven automation: rules, workflows, packs. Actions on the infrastructure go through a workflow with human approval (StackStorm "Inquiry") |

They are switched on with `HYDRA_MODULES` (option 1).

## Where it lives

| | Rundeck | StackStorm |
|---|---|---|
| Containers | `rundeck` | `st2api`, `st2auth`, `st2stream`, `st2web`, `st2scheduler`, `st2workflowengine`, `st2actionrunner`, `st2rulesengine`, `st2sensorcontainer`, `st2timersengine`, `st2notifier`, `st2garbagecollector`, `st2makesecrets`, `st2-mongo`, `st2-rabbitmq`, `st2-redis` |
| Page | `rundeck.<domain>` (Authelia; users run, admins create) | `st2.<domain>` (Authelia, admins only, plus the StackStorm sign-in `st2admin`) |
| Networks | `hydra_rundeck` (page, database), `hydra_jobs` (where jobs connect to) | `hydra_automation` (inside), `hydra_jobs` (runners, sensors), `hydra_edge` (st2web only) |
| Files | `config/rundeck/hydra.aclpolicy.tpl` → `runtime/rundeck/hydra.aclpolicy` | `config/stackstorm/*` (configs, entrypoints for MongoDB / RabbitMQ, `makesecrets.sh`) |
| Data | PostgreSQL `rundeck`; volumes `rundeck_*` | volumes `stackstorm_*` (keys, packs, virtualenvs, MongoDB, RabbitMQ, Redis) |
| Secrets | `pg_rundeck_password` | `st2_*` |

## How it talks to the rest

| Direction | Peer | How |
|---|---|---|
| in | browsers | through Traefik with Authelia headers. Rundeck uses pre-authentication (`Remote-User`, `Remote-Groups`); StackStorm has its own sign-in as well |
| out | the infrastructure | from `hydra_jobs` only: SSH, APIs (what the jobs and actions do) |
| out | postgres (Rundeck) | `hydra_rundeck` |

They have no connection to the portal, Keep, HolmesGPT or ClickHouse.

## Rules

* **Hydra never calls them** ([R4](../MODULES.md#2-rules-that-hold-for-every-module)). An action is always started
  by a person.
* **What runs commands is kept apart** ([R3](../MODULES.md#2-rules-that-hold-for-every-module)). Jobs and runners
  connect out through `hydra_jobs`, which has none of the services that trust Authelia's headers (portal, Keep,
  NetBox, Superset).
* **Known limit:** Rundeck trusts the identity headers *and* is on `hydra_jobs` together with the StackStorm runners.
  With both modules on, a StackStorm action could reach Rundeck directly with a forged `Remote-User`. Run only one of
  the two, or only admin-reviewed StackStorm packs, until this is split (see CHANGELOG, known limits).

## Configuration

`HYDRA_MODULES`, `MEM_RUNDECK`, `ST2_*` ([CONFIGURATION.md](../CONFIGURATION.md#5-compose-profiles-and-optional-modules)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status` |
| StackStorm 401 / ECONNREFUSED / passwords | TROUBLESHOOTING 15, 38, 39 |
| Backup | Rundeck: PostgreSQL `rundeck` and its volumes; StackStorm: MongoDB (`mongodump`) and its volumes; all in `hydra backup` |

## Tests

* **security:** internal networks have no way out; no privileged containers, no Docker socket, no host network.
* **static:** the configs parse.
