---
name: cross_correlation
description: "Meta-skill for correlation across systems: several alerts at about the same time, or one alert that may be caused by something else in the same rack, row, room or site (power, cooling, network uplink, storage, hypervisor). Use it for Disaster alerts and whenever more than one host has problems. Uses NetBox location and Zabbix problems in a time window, strictly read-only."
---

# Cross-system correlation (Hydra AIOps)

## 1. Goal
- **Primary objective:** when several alerts happen together, or one alert may be a symptom, find the common cause (shared power, cooling, network uplink, storage, hypervisor, a change) and the order of events.
- **Scope:** all alerts in Zabbix in a time window, grouped by shared infrastructure from the inventory (ESXi host, datastore, site/rack) and NetBox (rack, row, site, cables).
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
1. Which other alerts started in the window (10 min before to 10 min after)?
2. What do the affected hosts share: ESXi host, datastore, switch/uplink, rack/PDU, room, a recent change?
3. What happened first?
4. Is the original alert a cause or a symptom?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Place (Inventory, then NetBox)
- **Action:** read the Inventory section (it already names VMs on the same ESXi host that have open alerts). Then
  `hydra.inventory` (current import only): VMs on the same ESXi host, on the same datastore (`has(datastores, '<name>')`),
  devices on the same site/rack (device lists). If NetBox is connected: the device's rack, site, and its uplink cables.
- **Interpretation:** build the list of shared components for the alerting host.

### Step 2 — Problems in the time window (Zabbix)
- **Action:** `problem.get` for all hosts, `time_from` = alert − 10 min, `time_till` = alert + 10 min,
  `selectTags`, `limit` 200; group by host and by shared component from Step 1.
- **Interpretation:** IF alerts cluster on one shared component (same ESXi host, datastore, switch, rack) → that
  component is the prime suspect. IF unrelated hosts across sites → monitoring itself (Zabbix proxy/server), DNS,
  authentication or a global change.

### Step 3 — Order of events
- **Action:** sort all alerts and key log lines (`hydra.logs` for the shared components) by time.
- **Interpretation:** the earliest failure on shared infrastructure is the cause; later alerts are symptoms. A change
  log line (`Configured from`, deploy, maintenance) before the first failure moves the change to the top.

### Step 4 — Follow the cause
- **Action:** apply the matching skill to the suspected cause (`power_cooling`, `l2_network`, `storage`, `vmware`,
  `host_unreachable`) for the details.

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** one timeline of all alerts and key log lines, grouped by shared component; the earliest failure on shared infrastructure explains the rest.

| Signal | Likely cause |
|---|---|
| all VMs on one ESXi host | hypervisor host failure/isolation |
| VMs on one datastore across hosts | storage/datastore problem |
| all devices behind one switch/uplink | switch or uplink failure |
| servers in one rack: PSU/temperature | rack PDU/feed or cooling |
| many hosts across the room/site | site power/cooling or core network |
| unrelated hosts everywhere, only agent/nodata | Zabbix proxy/server, DNS or monitoring network |
| everything after a change window | the change |

- **Prioritization:** the shared component with the most dependants and the earliest failure first.
- **Evidence required:** a time-ordered list showing the shared component failed first and the others followed; the shared attribute for each affected host.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** 09:13 DS-07 APD on esx03/esx04 → 09:14 six VM alerts (all on DS-07) → 09:15 web 5xx (app VMs on DS-07): root cause storage path to DS-07; the VM and web alerts are symptoms.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Focus the team on the root component; tell owners of symptom alerts that they depend on it.
  - Check the redundancy of the root component (second path, B-feed, HA).
- **Permanent solution:**
  - Fix the root component (see its skill); review single points of failure the event exposed.
- **Verification:**
  - Symptom alerts resolve after the root component recovers; if some stay, they have their own cause.
- **Escalation:**
  - Site-wide or Disaster level → incident manager; the owning team of the root component at once.
- **Post-remediation monitoring:**
  - Watch the dependants for 1 h after recovery.
- **References:** Hydra inventory (RVTools) and NetBox topology; Zabbix event correlation.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never mark a symptom as the cause without the time order to prove it.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
