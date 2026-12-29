# ClickHouse (data)

[← Modules](../MODULES.md)

## What it does

ClickHouse holds everything Hydra remembers:

- logs;
- the alert history;
- AI reports;
- engineers' ratings;
- the inventory;
- the vectors of the semantic memory;
- the Drain3 log kinds;
- dismissals.

Superset and the portal read it, and HolmesGPT queries it during an investigation.

It runs on a separate **Storage server** (production) or as the local container `clickhouse` (profile `localch`)
on the isolated network `hydra_data`.

## Where it lives

| | |
|---|---|
| Schema | `config/clickhouse/init_schema.sql`, applied by `install.sh` as the admin user (idempotent: `IF NOT EXISTS`) |
| Local server | container `clickhouse` (image `CLICKHOUSE_IMAGE`), `config/clickhouse/local-server.xml`, volumes `clickhouse_data`, `clickhouse_logs`, secret `ch_admin_password` |
| External server | `CLICKHOUSE_HOST`, `CLICKHOUSE_HTTP_PORT` (8123 / 8443), `CLICKHOUSE_SECURE` |

### Tables (database `hydra`)

| Table | Kept | Written by | Read by | What |
|---|---|---|---|---|
| `logs` | 90 days | Vector (`hydra_writer`) | portal, HolmesGPT, Superset | syslog / JSON logs, sorted by `(host, timestamp)` |
| `alert_events` | 2 years | Vector (from Keep) | portal (INCIDENTS, search, MTTR), Superset | every state of every Zabbix event |
| `ai_reports` | 2 years | Vector (from Keep, portal Re-analyze) | portal, HolmesGPT, Superset | AI analyses |
| `log_sources` | 30 days | Vector | portal | events per sender and minute → silent sources, LOGS |
| `log_patterns_hourly` | 30 days | view `mv_log_patterns_hourly` (from `logs`) | portal | log kinds per device and hour (numbers masked) → Drain3 |
| `ai_ratings` | 2 years | portal (`hydra_rating`) | portal, Superset | stars and notes |
| `case_vectors` | 2 years | portal (`hydra_rating`) | portal (`cosineDistance`) | semantic memory |
| `inventory`, `inventory_imports` | 1 year | portal (`hydra_rating`) | portal, HolmesGPT | RVTools / CSV |
| `incident_dismissals` | 2 years | portal (`hydra_rating`) | portal | Dismiss in INCIDENTS (Hydra only) |

### Accounts

| Account | Rights | Used by |
|---|---|---|
| `hydra_ro` | `SELECT ON hydra.*`, profile `readonly = 2 CONST` (no writes, no DDL) | portal, HolmesGPT, Superset |
| `hydra_writer` | `INSERT` into `logs`, `ai_reports`, `alert_events`, `log_sources` | Vector |
| `hydra_rating` | `INSERT` into `ai_ratings`, `incident_dismissals`, `inventory`, `inventory_imports`, `case_vectors` | portal |
| admin | everything | `install.sh` (schema), `hydra backup` / `restore`, `hydra loadtest clean` (local only) |

## How it talks to the rest

ClickHouse only receives connections; it never opens one. On the Storage server it accepts the Hydra server's
IP and the admin workstation. The local container is reachable only on `hydra_data`.

## Rules

* **One account per role, the least rights** ([R6](../MODULES.md#2-rules-that-hold-for-every-module)).
  `GRANT ALL` or `ALTER` grants are forbidden, and a security test checks the grants.
* **Typed text only as parameters** ([R7](../MODULES.md#2-rules-that-hold-for-every-module)).
* **The pattern view runs as its definer** (`DEFINER = CURRENT_USER`, `SQL SECURITY DEFINER`), so `hydra_writer`
  stays INSERT-only although its inserts fill `log_patterns_hourly`.
* **Queries filter by host and time.** The tables are sorted that way, and the HolmesGPT tool instructions say so.
* **Schema changes are additive and idempotent.** `CREATE … IF NOT EXISTS` and `ADD COLUMN IF NOT EXISTS`, so
  `hydra update` can apply the schema every time.

## Configuration

`CLICKHOUSE_MODE` (`external` / `local`), `CLICKHOUSE_HOST`, `CLICKHOUSE_HTTP_PORT`, `CLICKHOUSE_SECURE`,
`BACKUP_CLICKHOUSE_LOGS` ([CONFIGURATION.md](../CONFIGURATION.md)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status` (map: ClickHouse) |
| Query by hand (local) | `docker compose exec clickhouse clickhouse-client` (admin password in `secrets/ch_admin_password`) |
| Backup | local ClickHouse: `hydra backup` saves `ai_reports`, `alert_events`, `ai_ratings`, `log_sources` (`BACKUP_CLICKHOUSE_LOGS=true` adds `logs`). **Not saved yet:** `inventory`, `inventory_imports`, `case_vectors`, `incident_dismissals` (re-import the inventory; vectors are rebuilt from the ratings). On a Storage server ClickHouse is backed up there |
| Disk | logs are the big table (90 days TTL); TROUBLESHOOTING 42 for growing the disk |
| Speed | `tests/bench_queries.py` measures the portal's heavy queries on 20 M rows ([TESTING.md](../TESTING.md)) |

## Tests

* **security:** the grants of every account; the pattern view runs as its definer; no dangerous grants.
* **integration** (with a test ClickHouse): the schema is idempotent, each account has only its rights, and the
  view counts the logs.
* **golden:** every portal route against a real ClickHouse.
