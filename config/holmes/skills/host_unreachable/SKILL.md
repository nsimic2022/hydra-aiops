---
name: host_unreachable
description: "A host or agent is unreachable: Zabbix agent not available, no data, unavailable by ICMP ping, SNMP not responding, host down. Decides between host down, network path, agent or Zabbix proxy problem. Strictly read-only."
---

# Host or agent unreachable (Hydra AIOps)

## 1. Goal
- **Primary objective:** decide whether the host itself is down, the network path to it is broken, only the agent/SNMP stopped, or the Zabbix proxy/server lost it.
- **Scope:** any monitored host (server, VM, network device) checked by Zabbix agent, ICMP ping or SNMP, directly or through a Zabbix proxy.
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
1. Which check fails: agent, ICMP, SNMP — or all of them?
2. Do other hosts behind the same switch, ESXi host or proxy fail at the same time?
3. Did the host log a shutdown/reboot before it went silent?
4. Is it a VM, and what does the inventory say (ESXi host, power state)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — What exactly is unreachable (Zabbix)
- **Action:** `host.get` with `selectInterfaces`, `output: ["host","status","proxyid","active_available"]`;
  `item.get` with `search.key_` for `icmpping`, `agent.ping`, `zabbix[host,agent,available]`, `zabbix[host,snmp,available]`;
  `history.get` for those items 60 min back.
- **Look at:** when each check stopped; ICMP loss/latency before the stop.
- **Interpretation:** IF ICMP is up but agent/SNMP is down → the **service/agent** (stopped, firewall, credentials).
  IF ICMP and agent are both down → host down **or** path. IF ICMP latency/loss grew before → network or overload.

### Step 2 — Is it more than one host?
- **Action:** `problem.get` (recent, last 30 min) for all hosts; compare with the same proxy (`proxyid`), the same
  host group, the same ESXi host (Inventory section / `hydra.inventory`) or the same switch (NetBox).
- **Interpretation:** IF many hosts behind one proxy → **proxy** or its network. IF all VMs of one ESXi host →
  hypervisor (use `vmware`). IF all hosts behind one switch → switch/uplink (use `l2_network`). ELSE → this host.

### Step 3 — Inventory / power state
- **Action:** read the Inventory section; for a VM: power state, ESXi host, datastore fullness.
- **Interpretation:** IF the VM is powered off or suspended in the last RVTools import → it was stopped (check if planned).
  IF its datastore is >95% full → the VM may have been paused by vSphere.

### Step 4 — Last logs from the host
- **Action:** `hydra.logs` for the host, the last 60 min before the silence (`ORDER BY timestamp DESC LIMIT 100`).
- **Interpretation:** IF `shutdown`, `reboot`, `systemd … Stopping`, kernel panic, Event 1074/6008 → host went down or rebooted.
  IF logs continue after the alert → the host is alive; the problem is the agent or the path from Zabbix.

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** compare the time each check stopped (ICMP, agent, SNMP) with the last log line of the host and with alerts on its neighbours (same proxy, switch, ESXi host).

| Signal | Likely cause |
|---|---|
| ICMP up, agent down, logs continue | Zabbix agent stopped/crashed, firewall on 10050, or PSK/TLS mismatch |
| ICMP up, SNMP down | SNMP service, community/v3 credentials or ACL changed |
| ICMP and agent down, last log = shutdown/reboot | host shut down or rebooted |
| ICMP and agent down, no shutdown log, kernel/OOM lines | host crash or hang |
| many hosts behind one proxy down at the same time | Zabbix proxy or its network path |
| all VMs on one ESXi host down | hypervisor failure or isolation |
| all hosts behind one switch down | switch or uplink failure |
| rising ICMP latency/loss before the stop | network congestion or host overload |
| VM powered off / datastore full in inventory | VM stopped or paused by vSphere |

- **Prioritization:** a group outage (proxy, switch, hypervisor) before a single host; a host-down before an agent-only problem.
- **Evidence required:** host down needs the last log lines or the ICMP stop time plus no logs after; agent-only needs ICMP up and logs continuing.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** app-srv-04 stopped answering ICMP and agent at 10:12:30; last log 10:12:05 `systemd: Stopping …`/`reboot: Restarting system`; no other host behind proxy-dc1 affected → the host was rebooted; it is not a network problem.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Ping and connect to the host from the Zabbix proxy/server network (engineer, manually).
  - VM: open the console in vCenter; physical: iDRAC/iLO console and power state.
  - Agent-only: check the agent service and port 10050 on the host.
- **Permanent solution:**
  - Recurring agent stops: update the agent, check its log (`/var/log/zabbix/zabbix_agent2.log`, Windows event log).
  - Proxy problem: proxy capacity (queue, pollers), its uplink.
  - Unplanned reboots: find the cause in the OS logs (crash, power, updates).
- **Verification:**
  - All checks green again; data arriving (last value updates); no gap after recovery.
- **Escalation:**
  - Many hosts or a whole proxy → Zabbix admin and network team.
  - Host crash/hang → system owner; hardware suspected → `hardware_oob` and the vendor.
- **Post-remediation monitoring:**
  - Watch the host for 24 h for repeats; add a nodata trigger if only ICMP was monitored.
- **References:** Zabbix 7 documentation: agent and proxy troubleshooting; vendor OOB (iDRAC/iLO) guides.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
