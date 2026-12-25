---
name: disk_space
description: "Disk or filesystem alerts: low free space, filesystem almost full, inodes exhausted, fast growing volume, read-only filesystem, on Linux or Windows. Finds what grows and how fast. Strictly read-only."
---

# Disk space and filesystems (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a disk/filesystem alert, find which filesystem, how fast it fills, when it will be full and what is growing.
- **Scope:** Linux filesystems (`vfs.fs.*`, inodes) and Windows volumes via Zabbix agent; VM datastores via the inventory.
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
1. Which filesystem/volume, how full now (space and inodes)?
2. How fast is it growing, and when will it be full at that rate?
3. What grows (logs, database, backups, temp, a dump)?
4. Is the filesystem read-only or erroring (not just full)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix and compute the time to full
- **Action:** `item.get` with `search.key_` = `vfs.fs` (Linux: `vfs.fs.size`/`vfs.fs.dependent.size` pused, pfree,
  free, total; `vfs.fs.inode` pfree) or the Windows volume items; `trend.get` for 7 days and `history.get` for the last 6 h.
- **Look at:** used % now, growth per hour (last 6 h) and per day (7 days).
- **Interpretation:** compute hours to full = free bytes / growth per hour. IF < 24 h → urgent. IF a sudden jump
  (GBs in minutes) → a dump, backup or runaway log. IF inodes < 10 % free while space is fine → many small files.

### Step 2 — Logs (ClickHouse)
- **Action:** `hydra.logs` for the host, last 2 h: `No space left on device`, `Read-only file system`, `EXT4-fs error`,
  `XFS … error`, `I/O error`, `remounting filesystem read-only`, Windows Event 2013 (disk nearly full), 55/98 (NTFS).
- **Interpretation:** IF `remounting … read-only` or FS errors → not just space: filesystem/disk errors (urgent, data risk).
  IF `No space left` lines from one application → that application is affected now.

### Step 3 — Where it lives
- **Action:** Inventory section: VM, datastore fullness, snapshots.
- **Interpretation:** IF the VM's datastore is > 90 % or snapshots are old/large → the guest may be fine but the
  datastore is the real risk (use `vmware`).

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** match the growth curve with log lines and scheduled jobs (backup, log rotation, DB maintenance).

| Signal | Likely cause |
|---|---|
| steady growth over days | normal data growth — capacity planning |
| sudden jump of GBs in minutes | core/memory dump, backup to local disk, export |
| growth stops at 00:00 then restarts | log rotation missing or not compressing |
| inodes exhausted, space free | millions of small files (sessions, mail queue, cache) |
| `Read-only file system`, FS errors | filesystem/disk errors — not a space problem |
| database host, data/WAL directory grows | DB growth, WAL/transaction log not archived (use `postgresql`/`mssql`) |
| space freed but still full (Linux) | deleted files still held open by a process |

- **Prioritization:** read-only/FS errors and < 24 h to full first; then fast growth; slow growth is planning.
- **Evidence required:** used % with the growth rate from history/trend, and the time-to-full estimate; for errors, the log line.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** /var on app-srv-04: 86 % used, +1.9 GB/h since 06:00 (was +50 MB/day) → full in about 7 h; logs show `java` writing a debug log since the 05:58 deploy → debug logging left on.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only: `df -h`, `df -i`, `du -xh --max-depth=1 <fs> | sort -h | tail`, `lsof +L1` (deleted but open), Windows: `Get-PSDrive`, TreeSize.
  - Identify the top directories/files before anyone deletes anything.
- **Permanent solution:**
  - Fix log rotation/compression; turn off debug logging; move dumps/backups off the system volume.
  - Grow the volume (LVM/vSphere) if the growth is real.
  - FS errors: schedule fsck/chkdsk with the owner; check the disk (`hardware_oob`/`storage`).
- **Verification:**
  - Used % back under the threshold; growth rate back to normal for 24 h.
- **Escalation:**
  - < 4 h to full on a production database or read-only FS → system owner and on-call L3 at once.
- **Post-remediation monitoring:**
  - Keep a trend-based trigger (time to full) in addition to the % threshold.
- **References:** Zabbix 'Linux by Zabbix agent' filesystem discovery; vendor docs for LVM/NTFS.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
