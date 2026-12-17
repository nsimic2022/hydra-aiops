---
name: l2-network-triage
description: L2/L3 triage of network alerts (interface/link down, flapping, CRC/port errors, STP changes, VLAN/trunk issues, port-channel/LACP, BGP/OSPF sessions) on data center switches, routers and firewalls. Uses Zabbix, NetBox and syslog from ClickHouse, strictly read-only.
---

# L2/L3 network triage (Hydra AIOps)

## Goal
For a network alert from Zabbix, determine **what is physically and logically affected**,
the **most likely cause** and **which safe next steps** the on-call engineer should take.
All checks are read-only — never propose an automatic configuration change;
the engineer decides and acts manually.

## Input
The alert contains: name, host (Zabbix device name), IP, severity, time
(UTC), Zabbix event ID and trigger ID. Extract the interface name from the trigger
name if present (e.g. `Interface Gi1/0/24(...): Link down`).

## Workflow

### Step 1 — Confirm the alert in Zabbix
1. `event.get` for the given event ID (with `selectHosts`, `selectTags`).
2. `problem.get` for the same host, `recent: true`, last 60 minutes —
   are there several related problems (more ports, CPU, memory,
   ICMP unreachable)?
3. If the trigger mentions an interface: find that interface's items
   (`item.get` with `search.key_` = `net.if` or the port name) and use
   `history.get` to look at status, traffic and errors (in/out errors,
   discards) 30 minutes before and after the alert.

**Step conclusion:** isolated port, several ports on the same device, or
the whole device?

### Step 2 — Topology from NetBox
1. Find the device: `/api/dcim/devices/?name=<host>` (if not found — by IP).
2. If the interface is known: `/api/dcim/interfaces/?device=<host>&name=<port>`,
   then `/api/dcim/interfaces/<id>/trace/` — **what is at the other end of the cable**
   (device, port, patch panel).
3. Note: rack and site, device role (core/distribution/access/firewall),
   VLANs and port mode (access/tagged), whether the port is a LAG member
   (port-channel).
4. For an uplink/trunk/LAG: list which VLANs and services it carries — that is the **scope
   of impact**.

### Step 3 — Syslog from ClickHouse
Query `hydra.logs` for **both ends of the link** (the alerting device + the neighbour from
NetBox), window: 30 min before to 10 min after the alert. Look for patterns:

| Pattern in messages | Meaning |
|---|---|
| `LINK-3-UPDOWN` / `LINEPROTO-5-UPDOWN` repeated in a short time | **flapping** — cable, optic (SFP), autonegotiation |
| `ERR-DISABLE`, `errdisable`, `BPDUGUARD`, `PSECURE` | port shut by a protection mechanism (BPDU guard, port-security, storm-control) |
| `SPANTREE`, `TOPOLOGY_CHANGE`, `TCN` | STP topology change — possible loop or uplink failure |
| `LACP`, `ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`, `suspended` | port-channel member problem |
| `BGP-5-ADJCHANGE`, `BGP ... Down`, `OSPF-5-ADJCHG` | routing session down — also check the physical link beneath |
| `CRC`, `input errors`, `FCS` | physical layer: cable/optic/port |
| `SFP`, `transceiver`, `DOM`, `Rx power` | optical module or weak signal |
| `%SYS-5-RESTART`, `reload`, `Cold start` | device restart |
| `CONFIG_I`, `Configured from` | **recent configuration change** — state who and when |

If there is no syslog for the device, report it as missing data (the device
may not send syslog to the Hydra server).

### Step 4 — History
Check `hydra.ai_reports` for the same host in the last 30 days: was the same
problem seen before and what was the cause then? Repeats point to hardware
(optic, cable) or a systemic problem.

### Step 5 — Conclusion and confidence
- **High:** syslog and Zabbix metrics agree in time and there is a clear
  pattern from the table (e.g. errdisable + BPDUGUARD on the same port).
- **Medium:** a pattern exists, but confirmation from the other end or
  from metrics is missing.
- **Low:** only the Zabbix alert, no logs and no topology.

## Recommendations you may give (the engineer runs them manually)
- On-device checks (read-only): `show interface <port>`,
  `show interface <port> transceiver details`, `show logging | i <port>`,
  `show spanning-tree interface <port>`, `show etherchannel summary`,
  `show ip bgp summary`, `show errdisable recovery`.
- Physical checks: cable, patch panel, SFP on both ends (positions from NetBox).
- Check for planned work / configuration changes at that time.
- If the port is errdisabled because of BPDU guard: find what is connected
  (NetBox trace) **before** bringing the port back up.

## What you never do
- Never propose that AI or automation shuts/enables ports, changes VLANs or
  restarts devices.
- Never invent device, port or VLAN names — if the data was not
  found by the tools, say it was not found.
