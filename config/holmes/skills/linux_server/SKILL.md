---
name: linux_server
description: "Linux server alerts: high CPU or load, low memory, swap, OOM killer, a process or systemd service down, many processes, reboot/uptime, time sync. Uses Zabbix items, syslog in ClickHouse and NetBox, strictly read-only."
---

# Linux server (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a Linux performance or service alert, find which resource or service is the problem, since when, what caused it and the safe next checks.
- **Scope:** Linux servers and VMs (RHEL, Ubuntu, Debian, SUSE …) with Zabbix agent/agent2 ('Linux by Zabbix agent' template); syslog/journal forwarded to `hydra.logs`.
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
1. Which resource or service: CPU, load, memory/swap, OOM, a process or systemd unit, time sync, reboot?
2. Since when, and is it rising, stable or a spike?
3. Which process or service is responsible (logs, process counts)?
4. Is it one server or several (same app, same ESXi host)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix
- **Action:** `item.get` for the host with `search.key_` matching the alert: `system.cpu.util`, `system.cpu.load`,
  `vm.memory`, `system.swap`, `proc.num`, `systemd.unit`, `system.uptime`, `system.localtime`; `history.get` 2 h before
  to 30 min after (or `trend.get` for 7 days to see a trend).
- **Look at:** value at the alert, the trend, and the number of CPUs (`system.cpu.num`) for load.
- **Interpretation:** IF CPU > 90 % for 10+ min, or load > 2 × CPUs → real saturation. IF available memory < 10 %
  and swap in use is rising → memory pressure. IF `system.uptime` reset → the server rebooted (see Step 2).
  IF a single short spike → probably a batch job; check if it repeats at the same time daily.

### Step 2 — Syslog / journal (ClickHouse)
- **Action:** `hydra.logs` for the host, 30 min before to 10 min after; search `oom-kill`, `Out of memory`,
  `segfault`, `systemd … Failed`, `Main process exited`, `hung_task`, `blocked for more than`, `I/O error`, `chronyd`, `ntpd`, `reboot`.
- **Interpretation:** IF `Out of memory: Killed process <name>` → name the process killed and whether it is the main service.
  IF `systemd: <unit> failed` → that unit; quote the exit code. IF `blocked for more than 120 seconds` / I/O errors →
  storage/disk latency (see `storage` / `disk_space`). IF time jumps → NTP/chrony.

### Step 3 — Where it runs
- **Action:** Inventory section (VM, ESXi host, datastore, snapshots); NetBox for the role/owner if connected.
- **Interpretation:** IF a VM with old or many snapshots, or its datastore is almost full → I/O wait and slowness
  may come from the storage layer. IF other VMs on the same ESXi host also alert → host contention (`cross_correlation`).

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** line up the metric curve, the first error in the logs and any change (deploy, cron, backup window) on one timeline.

| Signal | Likely cause |
|---|---|
| CPU high + one process dominates (logs/app) | runaway process, loop, or an expected batch/backup |
| load high but CPU low, I/O wait high, `blocked for more than` | slow storage or a hung NFS/iSCSI mount |
| memory falls steadily for hours/days | memory leak in an application |
| `Out of memory: Killed process` | OOM killer: memory exhausted; the named process was killed |
| swap in use rising + high load | memory pressure, swapping |
| `systemd: <unit> failed`, `Main process exited, code=` | service crash or bad config after a change |
| `system.uptime` reset, `reboot` | unplanned reboot (crash, power, updates) |
| time offset / `chronyd` errors | time sync lost (NTP server unreachable) |
| same spike every day at the same time | scheduled job (cron, backup, report) |

- **Prioritization:** service down and OOM kills first (users affected), then saturation that grows, then single spikes.
- **Evidence required:** a metric value at the alert time and a matching log line (OOM, failed unit, I/O) or a clear trend; name the process or unit.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** db-app-02: available memory fell from 40 % to 2 % between 08:00 and 10:40; 10:41 `Out of memory: Killed process 2211 (java)`; trend shows a steady fall since the 09:00 deploy → probable memory leak in the new release.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only on the server: `top -o %CPU`, `ps aux --sort=-%mem | head`, `free -m`, `vmstat 1 5`, `iostat -x 1 5`, `systemctl status <unit>`, `journalctl -u <unit> --since -1h`.
  - Confirm whether the heavy process is expected (backup, batch) before anyone stops it.
- **Permanent solution:**
  - Leak or crash after a release → application owner, rollback decision.
  - Capacity: add CPU/RAM or spread the load; tune the OOM-sensitive service limits.
  - Time sync: fix the NTP source; reboot cause: kernel/hardware logs.
- **Verification:**
  - The metric back under the threshold for 30 min; the service active; no new OOM/failed lines.
- **Escalation:**
  - Production service down or repeated OOM → application owner and L3 Linux.
  - I/O hangs → storage team.
- **Post-remediation monitoring:**
  - Watch the trend 24–48 h (trend.get); a leak shows as a slow decline again.
- **References:** Zabbix 'Linux by Zabbix agent' template; systemd and kernel OOM documentation.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
