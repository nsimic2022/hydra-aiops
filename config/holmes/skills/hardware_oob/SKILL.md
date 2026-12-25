---
name: hardware_oob
description: "Server hardware alerts from out-of-band management as collected by Zabbix (iDRAC, iLO, XCC, Supermicro, IPMI, Redfish, SNMP): power supply (PSU) failed, fan failed, temperature too high, memory ECC errors, physical or virtual disk failed, RAID degraded or rebuilding, RAID battery, overall system health. Strictly read-only."
---

# Server hardware (out-of-band) (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a hardware alert, name the failed component, whether redundancy still protects the server, how urgent it is and what to replace.
- **Scope:** physical servers (Dell iDRAC, HPE iLO, Lenovo XCC, Supermicro/IPMI, Redfish) monitored by Zabbix SNMP/Redfish/IPMI templates; ESXi hosts from the inventory.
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
1. Which component (PSU, fan, temperature, memory, disk, RAID controller/battery) and which slot/position?
2. Is redundancy still in place (second PSU, RAID parity, spare fan)?
3. Is it one server or several in the same rack (power/cooling)?
4. Is the server an ESXi host or a database server — what runs on it?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Zabbix: health of the components
- **Action:** `item.get` on the host (or its OOB interface host) with `search.name`/`key_` for `PSU`, `power supply`,
  `fan`, `temperature`, `memory`, `ECC`, `disk`, `virtual disk`, `RAID`, `battery`, `status`; `history.get` 24 h.
- **Look at:** state values (OK/Warning/Critical/Failed), the slot/bay/DIMM name, temperature trends.
- **Interpretation:** IF one PSU failed and the other is OK → redundancy lost, not an outage (urgent but planned
  replacement). IF a physical disk failed and the virtual disk is degraded/rebuilding → data still available, a second
  failure would lose data. IF ECC correctable errors grow → DIMM will fail; uncorrectable → crash risk now.
  IF temperature rises → check fans (Step 1) and the room (Step 3).

### Step 2 — What runs on it
- **Action:** Inventory section (ESXi host: VMs on it; vendor, model, serial) and NetBox device (rack, position, role).
- **Interpretation:** IF an ESXi host → list the VM count/critical VMs and suggest evacuation planning (maintenance mode
  is the engineer's decision). The serial number is needed for the vendor case.

### Step 3 — Neighbours and environment
- **Action:** `problem.get` for hosts in the same rack/site (NetBox) or the same host group, last 60 min;
  power/temperature sensors of that rack.
- **Interpretation:** IF several servers in one rack report PSU or temperature at once → rack power feed or cooling
  (`power_cooling`, `cross_correlation`), not the servers.

### Step 4 — Logs
- **Action:** `hydra.logs` for the host and its OOB name: `PSU`, `Power Supply`, `fan`, `Temperature`, `ECC`,
  `correctable`, `Drive`, `Virtual Disk`, `rebuild`, `predictive failure`, SEL/LC entries, ESXi `ipmi`/`hardware` lines.

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** match the component state change with OOB/SEL log lines and with alerts of other servers in the same rack.

| Signal | Likely cause |
|---|---|
| one PSU failed / input lost, other OK | PSU failure or its power feed (A/B) — redundancy lost |
| PSU input lost on several servers in one rack | PDU or feed problem (`power_cooling`) |
| fan failed + temperature rising | fan failure; overheating risk |
| temperature high on many servers in a row | room/rack cooling problem |
| ECC correctable errors growing on one DIMM | failing DIMM — replace before it becomes uncorrectable |
| uncorrectable ECC / machine check | memory failure — crash risk now |
| disk predictive failure | disk will fail soon — replace proactively |
| disk failed, virtual disk degraded/rebuilding | redundancy reduced; second failure = data loss |
| RAID battery/cache failed | write cache disabled → slower writes; replace battery |

- **Prioritization:** uncorrectable memory, two failed components of the same kind, overheating first; then lost redundancy (PSU, RAID degraded); then predictive warnings.
- **Evidence required:** the component state from Zabbix with its slot/bay and time, plus an OOB/SEL log line if available; the serial number for the case.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** esx07 (Dell R750, serial ABC1234): PSU2 'Failed' since 02:14, PSU1 OK, no other server in rack R12 affected → PSU2 or its B-feed; redundancy lost, 24 VMs still running.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - OOB console (read-only look): iDRAC/iLO health page, System Event Log/IML around the time.
  - For a PSU: check whether the B-feed/PDU outlet is live before replacing.
  - For RAID: confirm the rebuild progresses; avoid extra load on that array if possible (owner decision).
- **Permanent solution:**
  - Open a vendor case with the serial number and the SEL/TSR log; replace the part.
  - Update BIOS/firmware if the vendor advises it for the fault.
- **Verification:**
  - Component back to OK in Zabbix; no new SEL entries; RAID optimal after rebuild.
- **Escalation:**
  - Uncorrectable errors, overheating or a second failure → on-call hardware/virtualization team at once.
  - Parts → vendor support (warranty).
- **Post-remediation monitoring:**
  - Temperatures and ECC counters for 48 h; RAID state until rebuild finishes.
- **References:** Dell iDRAC / HPE iLO / Lenovo XCC event references; Zabbix templates for Dell/HPE/Lenovo/IPMI/Redfish.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
