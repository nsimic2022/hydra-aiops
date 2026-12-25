---
name: storage
description: "Storage system alerts: NetApp, Pure Storage, Dell EMC, HPE, Ceph, SAN/FC switches (Brocade, Cisco MDS): high latency, low IOPS, volume/aggregate/pool almost full, disk failed or rebuilding, controller or node down, Ceph health warn/err, OSD down, PG degraded, FC port errors or link down. Uses Zabbix storage templates, NetBox and logs, strictly read-only."
---

# Storage and SAN (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a storage alert, find whether it is capacity, performance, a failed component or the SAN path, which hosts/datastores depend on it and how urgent it is.
- **Scope:** storage arrays (NetApp ONTAP, Pure, Dell EMC, HPE), Ceph clusters and FC switches monitored by Zabbix templates; datastores and VMs from the inventory.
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
1. Capacity, latency/performance, failed component (disk/controller/node/OSD) or SAN path?
2. Which volume/aggregate/pool/LUN, and which datastores or hosts use it?
3. Is redundancy intact (controller pair, RAID/erasure coding, multipath)?
4. Since when; a growth spike, a rebuild or a change?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Zabbix values
- **Action:** `item.get` on the array/cluster/switch with `search.name` for `latency`, `IOPS`, `throughput`, `used`,
  `free`, `capacity`, `disk`, `controller`, `node`, `health`, `OSD`, `PG`, `port`, `CRC`, `link`; `history.get` 2 h
  and `trend.get` 7 days for capacity.
- **Interpretation:** IF capacity > 90 % (85 % for thin pools) → compute days to full from the 7-day trend.
  IF latency > 20 ms on disk-based or > 2–5 ms on all-flash, sustained → performance problem (who generates load?).
  IF a controller/node is down → the pair carries everything (performance and redundancy risk).
  IF Ceph HEALTH_WARN/ERR → which checks (OSD down, PG degraded/undersized, nearfull).
  IF FC port errors (CRC, link resets) → SAN path (cable, SFP).

### Step 2 — Dependants
- **Action:** Inventory: datastores with that name and the VMs on them (`hydra.inventory`, `kind = 'datastore'`, VMs
  `has(datastores, …)`); NetBox for hosts zoned/cabled to the array if documented.
- **Interpretation:** IF a busy datastore with many VMs → name the top VMs; IF ESXi logs APD/PDL → path problem (`vmware`).

### Step 3 — Logs
- **Action:** `hydra.logs` for the array/switch: `disk failed`, `reconstruct`, `rebuild`, `takeover`, `giveback`,
  `failover`, `OSD down`, `slow ops`, `degraded`, `nearfull`, `CRC`, `link reset`, `loss of sync`, ESXi `APD`/`PDL`.

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** match latency/capacity curves with rebuilds, takeovers, snapshots/backups and VM activity at the same time.

| Signal | Likely cause |
|---|---|
| capacity > 90 %, steady growth | capacity planning; thin pool risk of running out |
| capacity jumps, snapshots/backups | snapshot growth or backup to the array |
| latency up during a rebuild/reconstruct | rebuild load after a disk failure |
| latency up, one host/VM with high IOPS | noisy neighbour workload |
| controller/node takeover | controller failure or upgrade; the partner carries all load |
| Ceph OSD down, PG degraded/undersized | disk/host of the cluster down; recovery running |
| Ceph `slow ops` | overloaded or failing OSD, network between Ceph nodes |
| FC CRC/link resets on one port | cable/SFP on that SAN path |
| ESXi APD/PDL on many hosts | array/SAN path outage for that LUN |

- **Prioritization:** data unavailable (APD/PDL, pool full, controller pair down) first; then lost redundancy (degraded, one controller); then latency; then capacity forecasts.
- **Evidence required:** the array/cluster value with time, plus the log line (rebuild, takeover, OSD) and the affected datastores/hosts.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** netapp-01 aggr1 latency 35 ms since 10:05; disk 1.12 failed 10:01 and reconstruct running; datastores DS-07/DS-08 (41 VMs) on aggr1 → latency is rebuild load; it should drop when reconstruct finishes.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Array UI/CLI read-only: health, events, rebuild progress, top volumes/hosts by latency; Ceph: `ceph health detail`, `ceph osd tree`.
  - SAN switch: port error counters, `porterrshow` (Brocade) / `show interface counters` (MDS).
- **Permanent solution:**
  - Replace the failed disk/part (vendor case); add capacity or clean snapshots (owner decision).
  - Move noisy workloads; QoS policies; fix SAN cabling/SFP.
- **Verification:**
  - Health OK, rebuild finished, latency back to baseline, capacity below threshold.
- **Escalation:**
  - Data unavailable or a second failure during rebuild → storage team and vendor at once.
- **Post-remediation monitoring:**
  - Latency and capacity trend for 48 h; rebuild completion.
- **References:** NetApp ONTAP / Pure / Dell EMC event references; Ceph health checks documentation; Brocade / Cisco MDS port error guides.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
