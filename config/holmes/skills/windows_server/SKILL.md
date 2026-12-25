---
name: windows_server
description: "Windows server alerts: high CPU, low memory, a Windows service stopped, many processes, unexpected restart, event log errors, Active Directory or DNS role problems. Uses Zabbix items, logs in ClickHouse (if forwarded) and NetBox, strictly read-only."
---

# Windows server (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a Windows performance, service or restart alert, find the resource or service at fault, the cause and the safe next checks.
- **Scope:** Windows Server 2016–2025 and Windows clients with Zabbix agent ('Windows by Zabbix agent' template); event logs if forwarded to `hydra.logs`.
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
1. Which resource or service: CPU, memory, a service, restart, event log, AD/DNS role?
2. Since when, and does it repeat?
3. Which process or service is responsible (event IDs, service state)?
4. Was there an update or a restart window (Windows Update, patching)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix
- **Action:** `item.get` with `search.key_` for the alert: `perf_counter` (processor time, queue length),
  `vm.memory`, `service.info` / `service_state`, `system.uptime`, `proc.num`, `eventlog`; `history.get` 2 h before to 30 min after.
- **Interpretation:** IF CPU > 90 % for 10+ min with processor queue > 2 per core → saturation. IF a service item
  shows stopped → which service and whether its start type is Automatic. IF uptime reset → restart (Step 2).

### Step 2 — Event logs (ClickHouse, if forwarded)
- **Action:** `hydra.logs` for the host 30 min before to 10 min after; look for Event IDs:
  41 (Kernel-Power, unexpected), 6008 (unexpected shutdown), 1074 (planned restart by user/process), 7031/7034
  (service crashed), 7000/7009 (service failed to start/timeout), 1000/1026 (application crash), 2004 (resource
  exhaustion), 19/20/43 (Windows Update), AD/DNS: 1311, 2087, 2088, 4013, 5774.
- **Interpretation:** IF 1074 → a planned restart; name the process/user. IF 41/6008 without 1074 → unexpected
  (power, crash; check BugCheck 1001). IF 7031/7034 → service crash; quote the service and the recovery action.
  IF no event logs are forwarded → say so; ask for Zabbix `eventlog[]` items or log forwarding.

### Step 3 — Where it runs
- **Action:** Inventory section (VM, ESXi host, datastore, snapshots); NetBox role/owner if connected.
- **Interpretation:** IF many VMs on the same host alert → contention (`cross_correlation`). IF a domain controller
  or DNS server → wider impact (logons, name resolution).

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** match the metric/service state with the Event IDs and patching windows on one timeline.

| Signal | Likely cause |
|---|---|
| Event 1074 before the restart | planned restart (user, Windows Update, installer) |
| Event 41 / 6008, no 1074, BugCheck 1001 | unexpected restart: crash (BSOD), power or hardware |
| Event 7031/7034 for a service | service crashed; recovery actions may restart it |
| Event 7000/7009 | service failed to start: dependency, account/password, timeout |
| Event 2004 (resource exhaustion) | memory exhausted; the event names the top consumers |
| CPU high, one process (w3wp, sqlservr, MsMpEng) | workload, antivirus scan or a stuck worker |
| Windows Update events near the alert | patching side-effect |
| AD/DNS events 1311/2087/4013 | replication or DNS role problem — impacts logons and name resolution |

- **Prioritization:** domain controllers/DNS and crashed business services first, then unexpected restarts, then load.
- **Evidence required:** the Event ID with its time, or the service state change, matching the alert; name the process or service.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** file-srv-01 restarted 03:12; Event 1074 at 03:10 by `TrustedInstaller.exe` (Windows Update), no BugCheck → planned patch restart; the alert is expected.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only: Event Viewer (System/Application) around the time, `Get-Service <name>`, Task Manager/Resource Monitor, `Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=…}`.
  - Check whether a patch window or deployment was planned.
- **Permanent solution:**
  - Service crashes: application logs and vendor hotfix; check the service account password expiry.
  - Unexpected restarts: crash dump analysis, drivers/firmware, hardware (`hardware_oob`).
  - Resource exhaustion: capacity or the leaking process.
- **Verification:**
  - Service running and the metric normal for 30 min; no new crash/restart events.
- **Escalation:**
  - DC/DNS problems → AD team at once.
  - Repeated BSOD → Windows L3 / vendor.
- **Post-remediation monitoring:**
  - Watch the service and restart events 24 h; add `eventlog[]` items for the key Event IDs if missing.
- **References:** Microsoft Event ID reference; Zabbix 'Windows by Zabbix agent' template.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
