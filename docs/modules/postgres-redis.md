# PostgreSQL and Redis (application databases)

[← Modules](../MODULES.md)

## What it does

**PostgreSQL 16** holds the state of the applications. Each has its own database and user:

| Database | Application | What is in it |
|---|---|---|
| `keep` | keep-api | alerts, incidents, workflow runs |
| `authelia` | authelia | registered 2FA devices (encrypted), sign-in history |
| `netbox` | netbox | devices, IPs, cabling *(local NetBox only)* |
| `superset` | superset | dashboards, charts, users |
| `rundeck` | rundeck | jobs and their history *(optional)* |

**Redis 7** holds only temporary data:

- Authelia sessions;
- the NetBox queue and cache;
- the Superset cache.

StackStorm has its own Redis (`st2-redis`), MongoDB and RabbitMQ on `hydra_automation` ([automation.md](automation.md)).

Hydra's own data (logs, reports, ratings) is **not** here. It is in ClickHouse ([clickhouse.md](clickhouse.md)).

## Where it lives

| | |
|---|---|
| Containers | `postgres` (profile `localdb`, image `POSTGRES_IMAGE`), `redis` (image `REDIS_IMAGE`) |
| Networks | postgres: `hydra_internal`, `hydra_rundeck`; redis: `hydra_internal`. Both have no way out and no published port |
| Files | `config/postgres/init/` (creates the databases and users at the first start) |
| Data | volumes `pg_data`, `redis_data` |
| Secrets | `pg_superuser_password`, `pg_keep_password`, `pg_authelia_password`, `pg_netbox_password`, `pg_superset_password`, `pg_rundeck_password`, `redis_password` |
| Option | PostgreSQL on a separate DB server (`install.sh` asks "Where does PostgreSQL run?"); Redis always stays local ([ARCHITECTURE.md](../ARCHITECTURE.md#5-option-postgresql-on-a-separate-server)) |

## How it talks to the rest

Both databases only receive connections, and only from the applications on `hydra_internal` (Rundeck on
`hydra_rundeck`). Each application has its own password and sees only its own database.

## Rules

* **No way out, no published port** ([R8](../MODULES.md#2-rules-that-hold-for-every-module)).
* **One user per application.** Only `postgres` itself has the superuser password.
* **Redis requires a password** (`redis_password`). Its data may be lost at any time without harm.

## Configuration

`PG_HOST`, `PG_PORT` (external PostgreSQL), memory limits `MEM_*` ([CONFIGURATION.md](../CONFIGURATION.md)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status` |
| Logs | `hydra logs postgres`, `hydra logs redis` |
| Backup | `hydra backup` makes a full `pg_dumpall` of the local PostgreSQL; `hydra restore` loads it back |
| Major version upgrade | dump → new image → restore (never point a new major version at the old `pg_data`) |

## Tests

* **security:** databases only on internal networks; no password values in the environment; secrets are files.
