# Superset (reports)

[← Modules](../modules.md)

## What it does

Apache Superset shows dashboards over Hydra's data in ClickHouse:

- MTTR and the alert history (`hydra.alert_events`);
- the archive of AI reports (`hydra.ai_reports`) and the engineers' ratings;
- logs per device and severity.

Engineers sign in through Authelia and only read.

## Where it lives

| | |
|---|---|
| Containers | `superset` (port 8088), `superset-init` (one-time: schema, admin, roles, the data source "Hydra ClickHouse"; safe to run again) |
| Image | built by `install.sh` from `config/superset/Dockerfile` (Superset 6.1 + `clickhouse-connect` + `psycopg2`), because `pip install` is not possible offline; it goes into the offline bundle |
| Networks | `hydra_edge`, `hydra_internal`, `hydra_data` |
| Files | `config/superset/superset_config.py`, `config/superset/superset-init.sh` |
| Data | PostgreSQL database `superset`; Redis cache |
| Secrets | `superset_secret_key`, `pg_superset_password`, `redis_password`, `ch_ro_password` |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | browsers | through Traefik, `superset.<domain>` | Authelia headers (the admin is `HYDRA_ADMIN_USER`) |
| out | ClickHouse | `clickhousedb://` SELECT | `hydra_ro` |
| out | postgres, redis | TCP | its passwords |

## Rules

* **Read-only data source** ([R6](../modules.md#2-rules-that-hold-for-every-module)): `hydra_ro` cannot write or
  change the schema, even from SQL Lab.
* **No password sign-in.** Superset requires a password for the admin, so a random one is set and never stored.
  Sign-in is through Authelia.

## Configuration

`HYDRA_ADMIN_USER`, `SUPERSET_IMAGE`, `CLICKHOUSE_*` ([configuration.md](../configuration.md)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; `hydra logs superset` |
| Error 500 | TROUBLESHOOTING 16 |
| `superset-init` reports an error | TROUBLESHOOTING 7 |
| Backup | PostgreSQL `superset` (dashboards) is in `hydra backup` |

## Tests

* **security:** the read-only ClickHouse account; no password values in the environment.
