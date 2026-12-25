---
name: mssql
description: "Microsoft SQL Server alerts: SQL Server service stopped, too many connections, blocking and deadlocks, long running jobs, log file or tempdb full, availability group not synchronized, backups failed. Uses Zabbix MSSQL template items and Windows logs, strictly read-only."
---

# Microsoft SQL Server (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a SQL Server alert, find what is wrong (service, blocking, log/tempdb, AG, jobs, backups), since when and the safe next checks for the DBA.
- **Scope:** SQL Server 2016–2022 monitored with 'MSSQL by ODBC'/'MSSQL by Zabbix agent 2' templates and the Windows template; SQL/Windows logs if forwarded.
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
1. Is the SQL Server service running and accepting connections?
2. Which area: blocking/deadlocks, log/tempdb full, AG sync, jobs/backups, connections, memory/CPU?
3. Which database(s), and is it a primary or secondary replica?
4. Since when; any deploy, index job or backup at that time?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix
- **Action:** `item.get` with `search.key_` = `mssql` (and `service` for the SQL services) for the host;
  `history.get` 2 h before to 30 min after: service state, user connections, blocked processes, deadlocks/s,
  log file used %, tempdb, AG/replica state and queue sizes, job status, last backup age, page life expectancy, batch requests.
- **Interpretation:** IF the service is stopped → why (Step 2). IF blocked processes > 0 for minutes → blocking chain.
  IF log used % near 100 → log cannot truncate (no log backup, long transaction, AG/replication hold).
  IF AG not synchronized and send/redo queue grows → network or the secondary is slow/offline.

### Step 2 — SQL and Windows logs (ClickHouse, if forwarded)
- **Action:** `hydra.logs` for the host: `Error: 9002` (log full), `1105` (filegroup full), `1205` (deadlock victim),
  `17883`/`17884` (scheduler), `35206`/`35267`/`19406` (AG), `18456` (login failed), `3041` (backup failed),
  `833` (I/O > 15 s), Windows 7031/7034 for `MSSQLSERVER`/`SQLSERVERAGENT`.
- **Interpretation:** IF 833 → storage latency (`storage`). IF 3041 → backup failed; quote the database. IF 18456
  bursts → a service account or password changed.

### Step 3 — The server and the partner replica
- **Action:** Windows items (CPU, memory, disk of data/log volumes); the AG partner's problems; Inventory section.
- **Interpretation:** IF the log/data volume is almost full → `disk_space`. IF the partner replica is down → AG unsynchronized is a consequence.

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** line up blocking/log/AG metrics with the error numbers and with jobs (index rebuild, backup, ETL) in the same window.

| Signal | Likely cause |
|---|---|
| blocked processes > 0, one head blocker | long transaction or missing index holding locks |
| Error 1205, deadlocks/s > 0 | deadlocks — application access order |
| Error 9002, log used ~100 % | log full: no log backup, long open transaction, AG/replication not hardening |
| tempdb full | large sort/hash/version store; a runaway query |
| AG not synchronized, queues grow | secondary slow or unreachable, network between replicas |
| Error 833 | storage I/O slower than 15 s |
| Error 3041, backup age high | backup job failed (target, space, permissions) |
| Error 18456 burst | login failures: changed password / service account |
| service stopped, 7034 | SQL Server crashed (check SQL error log, memory, dumps) |

- **Prioritization:** service down and log full first, then AG unsynchronized (data-loss risk), then blocking/deadlocks, then jobs/backups.
- **Evidence required:** metric value + error number/time; for blocking, the head blocker if visible; name the database.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** sql-02 DB `erp`: log used 99 % at 02:30, `Error: 9002` at 02:31; last log backup 26 h ago (job failed 3041 yesterday) → log cannot truncate because log backups fail.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - DBA, read-only: `sp_whoisactive` or `sys.dm_exec_requests` (blocking_session_id), `DBCC SQLPERF(LOGSPACE)`, `SELECT name, log_reuse_wait_desc FROM sys.databases;`, AG dashboard / `sys.dm_hadr_database_replica_states`.
  - Check the last successful backups (`msdb.dbo.backupset`).
- **Permanent solution:**
  - Fix the backup job/target; size log and tempdb; index/query tuning for blocking.
  - AG: network between replicas, secondary capacity.
- **Verification:**
  - Metric normal for 30 min; log_reuse_wait back to NOTHING/LOG_BACKUP; AG synchronized.
- **Escalation:**
  - Service down, log full on production, AG data-loss risk → DBA on call at once.
- **Post-remediation monitoring:**
  - Backup age and log used % for 24 h; blocking after the fix.
- **References:** Microsoft SQL Server error reference (9002, 1205, 833, 3041); Zabbix MSSQL templates.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never propose KILL, shrink, failover or changing recovery model yourself — the DBA decides.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
