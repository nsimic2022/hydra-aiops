---
name: l2_network
description: "L2/L3 triage of network alerts (interface/link down, flapping, CRC/port errors, STP changes, VLAN/trunk issues, port-channel/LACP, BGP/OSPF sessions) on data center switches, routers and firewalls. Uses Zabbix, NetBox and syslog from ClickHouse, strictly read-only."
---

# L2/L3 network triage (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a network alert, find what is physically and logically affected (port, link, LAG, routing session), the most likely cause and the safe next checks.
- **Scope:** data center switches, routers and firewalls (Cisco, Juniper, Arista, Fortinet, Palo Alto …) monitored by Zabbix over SNMP; topology in NetBox when connected; syslog in `hydra.logs`.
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
1. One port, several ports, or the whole device?
2. What is on the other end of the link, and does it show the same problem?
3. Do Zabbix values and syslog agree in time; which pattern (flapping, errdisable, STP, LACP, BGP/OSPF, CRC, optic)?
4. A configuration change or planned work at that time?
5. Scope of impact: which VLANs, services or hosts depend on this link?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm the alert in Zabbix
- **Action:** `event.get` for the event ID (`selectHosts`, `selectTags`); `problem.get` for the same host, last 60 min.
  If the trigger names an interface (e.g. `Interface Gi1/0/24(...): Link down`): `item.get` with `search.key_` =
  `net.if` (or the port name), then `history.get` 30 min before to 30 min after the alert for status,
  bits in/out, in/out errors and discards.
- **Look at:** how many interfaces/problems; did errors or discards rise before the link went down?
- **Interpretation:** IF only one port → port/cable/optic/far end. IF several ports at once → LAG, line card,
  uplink or the device itself. IF ICMP/SNMP of the whole device also fails → device down or path to it (use `host_unreachable`).

### Step 2 — Topology (NetBox, if connected)
- **Action:** `/api/dcim/devices/?name=<host>` (or by IP); `/api/dcim/interfaces/?device=<host>&name=<port>`,
  then `/api/dcim/interfaces/<id>/trace/` for the far end; LAG membership, mode (access/tagged), VLANs.
- **Look at:** device role (core/distribution/access/firewall), rack/site, far-end device and port.
- **Interpretation:** IF the port is an uplink/trunk/LAG member → list the VLANs/services it carries (impact).
  IF NetBox is not connected → use the inventory section or say the far end is unknown.

### Step 3 — Syslog of both ends (ClickHouse)
- **Action:** `hydra.logs` for the alerting device **and** the far end, 30 min before to 10 min after:
  `SELECT timestamp, host, severity_name, app, message FROM hydra.logs WHERE host IN ('<host>','<far end>') AND timestamp BETWEEN … ORDER BY timestamp LIMIT 300`.
- **Look at:** UPDOWN sequences (count per 10 min), errdisable, STP, LACP, BGP/OSPF, CRC, SFP/DOM, restart, `Configured from`.
- **Interpretation:** IF the far end logged its port down first → the cause is on the far side. IF there are
  no logs for a device → it does not send syslog to Hydra; report it as missing data.

### Step 4 — Change and timing
- **Action:** in the same logs look for `CONFIG_I`, `Configured from`, commit messages; compare with the alert time.
- **Interpretation:** IF a change on either end happened within 15 min before the alert → the change is the
  first suspect; name who/when if the log shows it.

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** put Zabbix interface values, both ends' syslog and NetBox topology on one timeline; the first event in time on either end is the best candidate for the cause.

| Signal | Likely cause |
|---|---|
| `LINK-3-UPDOWN` / `LINEPROTO-5-UPDOWN` repeated (3+ in 10 min) | flapping: cable, optic (SFP), autonegotiation/speed mismatch |
| `ERR-DISABLE`, `BPDUGUARD`, `PSECURE`, storm-control | port shut by protection: unexpected switch/loop, port-security, broadcast storm |
| `SPANTREE`, `TOPOLOGY_CHANGE`, many TCN | STP topology change: loop or uplink failure |
| `LACP`, port-channel members down/suspended | LAG member problem: one physical link, LACP timeout, config mismatch |
| `BGP-5-ADJCHANGE`, `OSPF-5-ADJCHG` with link up | routing session: neighbour, timers, MTU, auth, CPU — not physical |
| BGP/OSPF down **and** link down at the same second | physical link caused the routing drop |
| rising `CRC`, `input errors`, `FCS` before the drop | physical layer: dirty/broken fibre, bad cable, failing optic or port |
| `SFP`, `transceiver`, `DOM`, low `Rx power` | optic module or weak signal (dirty connector, long fibre) |
| `%SYS-5-RESTART`, `reload`, `Cold start` | device restart (power, crash, planned reload) |
| `CONFIG_I`, `Configured from …` just before | recent configuration change |
| several ports on one line card at once | line card / module failure |

- **Prioritization:** a device restart or core/uplink/LAG loss first (many services), then routing sessions, then a single access port. Among causes: change > physical (CRC/optic) > protection (errdisable) > far end.
- **Evidence required:** for a physical cause: errors or DOM values rising before the drop, or UPDOWN on both ends; for a change: a config log line before the alert; for errdisable: the protection message on that port.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** access-sw-17 Gi1/0/24 (uplink to core-sw-02 Te1/1/7) went down 07:41:12; both ends logged LINK-3-UPDOWN at the same second, CRC errors rose 10 min before, no config change → most likely optic/cable on that link. Redundant uplink Gi1/0/23 is up; traffic is not interrupted.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only on the device: `show interface <port>`, `show interface <port> transceiver details`, `show logging | i <port>`, `show spanning-tree interface <port>`, `show etherchannel summary`, `show ip bgp summary`.
  - Check that the redundant path (second uplink, LAG members) carries the traffic.
  - errdisable by BPDU guard: find what is connected (NetBox trace, MAC table) **before** bringing the port up.
- **Permanent solution:**
  - Clean or replace the fibre/patch cord; replace the optic (position from NetBox).
  - Fix speed/duplex/MTU or LACP mismatch on both ends; review the change that caused it.
  - Recurring flapping: open a vendor TAC case with the logs and DOM history.
- **Verification:**
  - Interface up and stable for 30 min, no new UPDOWN in `hydra.logs`.
  - Error/discard counters flat in Zabbix; routing sessions established.
- **Escalation:**
  - Core/uplink or several devices affected, or a routing session to the outside → L3 network team at once.
  - Hardware suspected (line card, optic under warranty) → vendor TAC with serial number.
- **Post-remediation monitoring:**
  - Watch CRC/input errors and optic Rx power for 24 h; a slow rise means the fix did not hold.
  - Add a trigger on error growth if it is missing.
- **References:** vendor command reference for the platform; NetBox cable trace; Zabbix template 'Network interfaces by SNMP'.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never propose that AI or automation shuts/enables ports, changes VLANs or reloads devices.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
