---
name: vmware
description: "VMware vSphere alerts: ESXi host down or in maintenance, datastore low free space, VM down or snapshot too old, high CPU ready or memory ballooning, vCenter not reachable. Uses Zabbix VMware template items and logs, strictly read-only."
---

# VMware vSphere (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a vSphere alert, find whether the problem is the VM, the ESXi host, the datastore or vCenter, how far it reaches and the safe next checks.
- **Scope:** vCenter/ESXi monitored by the Zabbix VMware templates; RVTools inventory in `hydra.inventory`; ESXi/vCenter syslog in `hydra.logs` when forwarded.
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
1. VM, ESXi host, datastore or vCenter?
2. One VM, all VMs on one host, or all on one datastore?
3. Resource contention (CPU ready, ballooning, latency) or availability (down, disconnected)?
4. Old snapshots or a nearly full datastore involved?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Where it lives (Inventory)
- **Action:** read the Inventory section: ESXi host, cluster, datastore and how full, snapshots, VMware Tools,
  neighbours with open alerts. More: `hydra.inventory` (current import only) for VMs on the same host
  (`esxi_host = '<host>'`) or datastore (`has(datastores, '<ds>')`).
- **Interpretation:** IF several VMs on the same host alert → host level. IF they share a datastore → datastore level.
  IF the inventory import is old → say it may be outdated.

### Step 2 — Zabbix VMware items
- **Action:** `item.get` with `search.key_` = `vmware` on the VM/hypervisor/vCenter hosts; `history.get` 2 h:
  `vmware.hv.status`, `vmware.hv.maintenance`, `vmware.vm.powerstate`, `vmware.vm.cpu.ready`,
  `vmware.vm.memory.size.ballooned`/swapped, `vmware.datastore.size[…,pfree]`, datastore read/write latency.
- **Interpretation:** IF CPU ready > 5 % per vCPU (10 % bad) → host CPU overcommit. IF ballooning/swapping > 0 →
  host memory pressure. IF datastore free < 10 % (or < 5 %) → risk of VM pause; check thin provisioning and snapshots.
  IF datastore latency > 20 ms → storage (`storage`).

### Step 3 — Snapshots and logs
- **Action:** snapshot count/oldest from the inventory; `hydra.logs` for the ESXi host/vCenter: `HA`, `isolation`,
  `APD`, `PDL`, `lost access to volume`, `heartbeat`, `vmkernel` errors, `vpxa`, `hostd`.
- **Interpretation:** IF APD/PDL or `lost access to volume` → storage path problem. IF HA isolation → network of the host.
  IF snapshots older than 3 days → growth and consolidation risk.

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** group alerts by ESXi host and datastore from the inventory, then match with vmkernel/HA log lines in time.

| Signal | Likely cause |
|---|---|
| all VMs of one host down, HA events | ESXi host failure or isolation; HA restarted VMs elsewhere |
| `APD`/`PDL`, `lost access to volume` | storage path lost (SAN/NFS/iSCSI) |
| CPU ready > 10 % on many VMs of one host | CPU overcommit on that host |
| ballooning/swap on a host | host memory overcommit |
| datastore < 5 % free, VMs paused | datastore full (thin disks, snapshots) |
| old/large snapshots | forgotten backup snapshot; datastore growth |
| VMware Tools not running/old | guest heartbeat/monitoring gaps, not a host problem |
| vCenter unreachable, hosts fine | vCenter service/appliance problem — VMs keep running |

- **Prioritization:** host failure/isolation and storage loss first (many VMs), then a full datastore, then contention, then single-VM issues.
- **Evidence required:** inventory placement plus a Zabbix value or vmkernel/HA log line; for contention, the ready/balloon numbers.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** 6 VMs on esx03 alert at 09:14; vmkernel logs `APD timeout` for DS-07 at 09:13; VMs on other datastores of esx03 are fine → storage path to DS-07 lost, not the host.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - vSphere Client (read-only look): host state, Events/Tasks around the time, datastore capacity and latency, VM snapshots.
  - ESXi (read-only): `esxcli storage core path list`, `vmkernel.log` around the time.
- **Permanent solution:**
  - Rebalance VMs (DRS) or add capacity; consolidate/delete old snapshots (owner decision).
  - Storage path: multipathing and the SAN/NFS side with the storage team.
- **Verification:**
  - Ready/balloon back to normal; datastore free > 15 %; host connected; no new APD/HA events.
- **Escalation:**
  - Host or datastore outage → virtualization team at once; storage paths → storage team.
- **Post-remediation monitoring:**
  - Datastore free space and snapshot age daily; ready/balloon for 24 h.
- **References:** VMware KB on CPU ready, ballooning, APD/PDL; Zabbix 'VMware' templates; RVTools export (Settings → Inventory).

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
