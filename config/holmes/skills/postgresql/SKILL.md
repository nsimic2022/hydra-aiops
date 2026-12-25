---
name: postgresql
description: "PostgreSQL database alerts: too many connections, replication lag or broken replication, slow queries, locks and deadlocks, database down, cache hit ratio, WAL or disk growth, checkpoints. Uses Zabbix PostgreSQL template items and logs, strictly read-only."
---

# PostgreSQL (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a PostgreSQL alert, find what is wrong with the instance (availability, connections, locks, replication, WAL/disk, performance), since when, and the safe next checks for the DBA.
- **Scope:** PostgreSQL 12–17 monitored with 'PostgreSQL by Zabbix agent 2' (or agent) template; server logs in `hydra.logs` when forwarded.
- **Agent mandate:** follow the workflow steps **in order**, Step 0 first, and answer every
  checklist point before the conclusion. Use only the read-only tools: Zabbix (`zabbix_request`,
  `*.get` methods), NetBox (`netbox_request`, GET), ClickHouse (`hydra-clickhouse`, SELECT).
  Never change anything and never propose an automatic change — the engineer decides and acts.
  If a source is not available or returns nothing, say so; never invent names, values or times.
- **Expected outcome:** the most likely root cause (or ranked candidates), the scope of impact,
  the evidence (times in UTC, values, log lines), the safe next checks, whether to escalate and
  to whom, and the Verdict line.

## Input
The question gives: alert name, host (Zabbix name), IP, severity, start time (UTC), Zabbix event ID
and trigger ID; often also an **Inventory** section (where the host lives) and **Skills for this
alert** (rules from the skill editor). Use them before calling tools.

## Checklist — answer every point before the conclusion
1. Is the database up and accepting connections?
2. Which area: connections, locks/deadlocks, replication lag, WAL/disk, slow queries, checkpoints?
3. Primary or replica — and is the other node healthy?
4. Since when, and did anything change (deploy, vacuum, backup, failover)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix
- **Action:** `item.get` with `search.key_` = `pgsql` for the host; `history.get` 2 h before to 30 min after for:
  ping/uptime, connections (total, active, idle in transaction, waiting), `max_connections`, locks, deadlocks,
  replication lag (seconds/bytes), WAL count/size, cache hit, transactions/s, long-running queries.
- **Interpretation:** IF ping fails → database down (Step 2 logs decide why). IF connections > 80 % of
  `max_connections` → connection pressure: idle vs active vs idle-in-transaction tells the cause. IF replication
  lag grows steadily → replica cannot keep up or WAL shipping stopped. IF WAL count/size grows with disk → archiving
  or a replication slot is holding WAL.

### Step 2 — Server logs (ClickHouse)
- **Action:** `hydra.logs` for the host (app `postgres`/`postgresql`), 30 min before to 10 min after:
  `FATAL`, `PANIC`, `too many connections`, `remaining connection slots`, `deadlock detected`, `canceling statement due to lock timeout`,
  `could not write`, `No space left`, `archive command failed`, `requested WAL segment … has already been removed`,
  `checkpoints are occurring too frequently`, `terminating connection`, `database system is shut down`, `starting PostgreSQL`.
- **Interpretation:** IF `archive command failed` repeated → WAL piles up (disk risk). IF `has already been removed` on
  a replica → replication broken; it needs re-sync. IF `deadlock detected` → quote the two statements if logged.

### Step 3 — The other node and the disk
- **Action:** `problem.get`/items for the replica or primary (same group or naming); `vfs.fs` items of the data/WAL
  filesystem; Inventory section (VM, datastore).
- **Interpretation:** IF the data/WAL filesystem is > 90 % → disk is the main risk (`disk_space`). IF the replica is
  down or far behind → failover would lose data; say so.

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** put connections, locks, lag and WAL curves next to the first FATAL/ERROR lines and to deploy/backup/vacuum times.

| Signal | Likely cause |
|---|---|
| connections near max, many `idle in transaction` | application leaks transactions / pool misconfigured |
| connections near max, many active + waiting | lock contention or slow queries |
| `deadlock detected` | two transactions lock rows in opposite order — application logic |
| lag grows on replica, replica CPU/IO high | replica too slow (hardware, heavy reads on replica) |
| `archive command failed`, WAL grows | WAL archiving broken (target full/unreachable) |
| WAL grows, inactive replication slot | stale replication slot holding WAL |
| `requested WAL segment … removed` | replica fell too far behind; needs re-sync |
| `checkpoints are occurring too frequently` | heavy writes; max_wal_size too small |
| `No space left` / `could not write` | disk full on data or WAL volume |
| `database system is shut down` / restart lines | instance restarted (planned, crash, OOM) |

- **Prioritization:** database down and disk-full first, then broken replication (data-loss risk), then connections/locks, then performance.
- **Evidence required:** the Zabbix value at the alert time plus a matching log line; for replication, lag numbers on both nodes.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** pg-01 (primary): connections 196/200 at 14:05, 150 of them `idle in transaction`, rising since the 13:40 release; no locks/deadlocks → application not committing/closing transactions.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - DBA, read-only: `SELECT state, count(*) FROM pg_stat_activity GROUP BY 1;`, `SELECT * FROM pg_stat_replication;`, `SELECT slot_name, active, restart_lsn FROM pg_replication_slots;`, `SELECT * FROM pg_locks WHERE NOT granted;`.
  - Find the oldest transactions: `SELECT pid, now()-xact_start, state, query FROM pg_stat_activity ORDER BY 2 DESC LIMIT 10;`.
- **Permanent solution:**
  - Connection pooling (PgBouncer) and idle-in-transaction timeouts, agreed with the application team.
  - Fix WAL archiving target; drop stale slots (DBA decision); size `max_wal_size`.
  - Replica re-sync (pg_basebackup) if WAL was removed.
- **Verification:**
  - Connections/lag/WAL back to the normal range for 30 min; no new FATAL lines.
- **Escalation:**
  - Database down, replication broken or disk < 5 % → DBA on call at once.
  - Application-caused → application owner.
- **Post-remediation monitoring:**
  - Lag and WAL size for 24 h; idle-in-transaction count after the application fix.
- **References:** PostgreSQL documentation: monitoring stats, WAL, replication; Zabbix 'PostgreSQL by Zabbix agent 2' template.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never propose terminating backends, dropping slots or failover yourself — the DBA decides.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
