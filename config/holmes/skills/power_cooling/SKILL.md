---
name: power_cooling
description: "Data center power and cooling alerts: UPS on battery, low battery runtime, UPS overload, PDU phase overload or outlet off, input power lost, generator, CRAC/CRAH or chiller fault, high temperature or humidity in a room or rack, hot/cold aisle, water leak sensor. Uses Zabbix (SNMP), NetBox power and racks, strictly read-only."
---

# Data center power and cooling (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a power or cooling alert, find what failed, which racks and devices it feeds or cools, how much time is left and what to do first.
- **Scope:** UPS, PDUs, generators, CRAC/CRAH/chillers and environment sensors (temperature, humidity, leak) monitored over SNMP/Modbus by Zabbix; NetBox racks and power feeds when connected.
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
1. Which device and condition: on battery, runtime, overload, phase, outlet, input lost, cooling unit, temperature/humidity, leak?
2. What does it feed or cool (racks, PDUs, devices)?
3. How much time is left (battery runtime, temperature rise per minute)?
4. Is the redundant path (A/B feed, second cooling unit) healthy?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Zabbix values
- **Action:** `item.get` on the device with `search.name` for `battery`, `runtime`, `on battery`, `input`, `output`,
  `load`, `phase`, `current`, `outlet`, `temperature`, `humidity`, `leak`, `alarm`; `history.get` 2 h.
- **Interpretation:** IF UPS on battery → runtime remaining in minutes is the clock (compare with generator start).
  IF runtime < 10 min → critical. IF PDU phase current > 80 % of the breaker rating → overload risk (trip).
  IF inlet temperature > 27 °C (ASHRAE recommended upper limit) and rising → cooling problem; > 32 °C critical.
  IF humidity outside 20–80 % RH → condensation or static risk.

### Step 2 — What it feeds or cools (NetBox, if connected)
- **Action:** `/api/dcim/power-feeds/`, `/api/dcim/power-panels/`, `/api/dcim/racks/?site=…`,
  `/api/dcim/power-outlets/?device=<pdu>` for connected devices.
- **Interpretation:** list racks/devices on that feed; IF they have a second (B) feed that is healthy → no outage expected.

### Step 3 — Effect so far
- **Action:** `problem.get` for all hosts, last 30 min; server PSU/temperature alerts in the affected racks.
- **Interpretation:** IF servers already report PSU input lost or high temperature → the problem reached IT load.

### Step 4 — Logs
- **Action:** `hydra.logs` for the UPS/PDU/cooling device names: `On battery`, `Utility power`, `Overload`, `Bypass`,
  `Generator`, `Compressor`, `High temperature`, `Water`, `Leak`.

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** order the events: utility loss → UPS on battery → generator start → transfer; or cooling unit fault → temperature rise → server alerts.

| Signal | Likely cause |
|---|---|
| UPS on battery, input voltage 0, generator starting | utility power outage; watch generator transfer |
| UPS on battery, generator does not start | generator failure — runtime is the deadline |
| UPS overload / on bypass | too much load on the UPS or a UPS fault; no protection on bypass |
| PDU phase current near breaker limit | unbalanced/overloaded phase — trip risk |
| PDU outlet off / PSU input lost on servers of one rack | PDU or feed lost |
| CRAC/CRAH fault + inlet temperature rising | cooling unit failure |
| temperature rising in one rack only | airflow: blanking panels, door, hot-aisle leak, blocked tiles |
| leak sensor active | water leak — physical check at once |

- **Prioritization:** UPS on battery without generator, leak, temperature > 32 °C first; then loss of redundancy (A/B feed, one cooling unit); then warnings.
- **Evidence required:** the sensor/UPS values with times, and the list of fed/cooled racks; for cooling, the temperature trend.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** UPS-A1 on battery since 14:02 (utility input 0 V), runtime 18 min, generator G1 not started (no 'Generator running'); 12 racks on feed A, all also on healthy feed B → no outage expected, but generator must be checked now.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Call the facility/site team; physical check of the device and the room.
  - Confirm the B-feed/second cooling unit carries the load.
  - Leak: isolate the area per site procedure.
- **Permanent solution:**
  - Rebalance PDU phases; replace UPS batteries per age/test; service the cooling unit.
  - Fix airflow (blanking panels, containment).
- **Verification:**
  - UPS on utility, battery charging; temperatures back to the normal range; no new alarms for 1 h.
- **Escalation:**
  - Runtime < 15 min, generator failure, temperature > 32 °C or leak → facility team and data center manager at once.
- **Post-remediation monitoring:**
  - Battery recharge and temperature trend for 24 h; generator test log.
- **References:** ASHRAE TC 9.9 thermal guidelines; UPS/PDU vendor (APC, Eaton, Vertiv) alarm references.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never suggest switching UPS to bypass or turning outlets off — facility staff decide.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
