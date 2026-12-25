---
name: metric_anomaly
description: "Zabbix baseline and anomaly triggers (name starts with 'Unusual:', tag hydra=anomaly): a metric behaves differently from its own history — CPU, traffic, connections, response time far from the usual value for this hour or weekday, or an unusual trendstl anomaly rate. Finds whether it is a real problem, planned work or a normal change. Strictly read-only."
---

# Unusual metric behaviour — baseline and anomaly triggers (Hydra AIOps)

## 1. Goal
- **Primary objective:** a Zabbix trigger fired because a metric is far from **its own usual value**
  (`baselinedev`, `baselinewma`, `trendstl`), not because it crossed a fixed limit. Decide whether it is
  a real problem, planned or expected work, or a normal change of load — and if it is a problem, what caused it.
- **Scope:** any host and any metric; the trigger name starts with `Unusual:` and has the tag `hydra=anomaly`
  (Hydra's convention, docs/ZABBIX_ANOMALY_TRIGGERS.md).
- **Agent mandate:** follow the workflow steps **in order**, Step 0 first, and answer every
  checklist point before the conclusion. Use only the read-only tools: Zabbix (`zabbix_request`,
  `*.get` methods), NetBox (`netbox_request`, GET), ClickHouse (`hydra-clickhouse`, SELECT).
  Never change anything and never propose an automatic change — the engineer decides and acts.
  If a source is not available or returns nothing, say so; never invent names, values or times.
- **Expected outcome:** what is unusual (value now vs the usual value for this hour/weekday, in numbers),
  since when, whether it is planned or explained, the most likely cause, the safe next checks, whether to
  escalate, and the Verdict line.

## Input
The question gives: alert name, host (Zabbix name), IP, severity, start time (UTC), Zabbix event ID
and trigger ID; often also an **Inventory** section, **Skills for this alert** and **Earlier similar cases**.
Use them before calling tools. Anomaly triggers are evaluated once per hour on hourly trend averages,
so the problem may have started up to an hour before the alert time.

## Checklist — answer every point before the conclusion
1. Which metric (item key), the value now, the usual value for this hour/weekday, and how far apart (× or %)?
2. Higher or lower than usual, since when (first unusual hour)?
3. Is there planned work, a maintenance window or a known change (deploy, backup, patching, migration)?
4. Does anything else on the host or its neighbours move at the same time (other metrics, logs, alerts)?
5. Real problem, expected change, or a weak baseline (too little history, holiday, new service)?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  unusual value is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Read the trigger and the metric
- **Action:** `trigger.get` (`triggerids`, `expandExpression: true`, `output: ["description","expression","priority"]`,
  `selectItems: ["itemid","key_","name","units"]`) to see which item and which function (baselinedev, baselinewma, trendstl).
  Then `trend.get` for that item: the last 48 h and the same hours 1 and 2 weeks before
  (`time_from`/`time_till`), and `history.get` for the last 2 h.
- **Look at:** value_avg now vs the same hour on earlier days/weeks; value_min/value_max spread.
- **Interpretation:** IF now is > 3× (or < 1/3 of) the usual value → clearly unusual. IF it is only slightly
  outside a very narrow usual range (flat metric) → probably a weak baseline: say so. IF the usual
  hours are empty (no trends) → the host or item is new, the baseline cannot be trusted.

### Step 2 — What else changed at the same time (Zabbix)
- **Action:** `problem.get` for the host and for its group (`groupids`), `recent: true`, from 1 h before the
  first unusual hour; `event.get` for the host, last 24 h.
- **Interpretation:** IF other problems on the same host started together → one cause behind several
  symptoms (report the earliest). IF many hosts of the same group are unusual at once → a shared cause
  (network, storage, a central service, a scheduled job) — use `cross_correlation` thinking.

### Step 3 — Logs (ClickHouse)
- **Action:** `hydra.logs` for the host, from 1 h before the first unusual hour, problems first (severity ≤ 4),
  and `hydra.log_patterns_hourly` to see whether some record became much more frequent at the same time:
  `SELECT hour, pattern, sum(n) AS times FROM hydra.log_patterns_hourly WHERE host = '<host>' AND hour > now() - INTERVAL 1 DAY GROUP BY hour, pattern ORDER BY times DESC LIMIT 30`.
- **Interpretation:** IF a new or surging record matches the start (errors, retries, logins, cron/backup start)
  → it is the most likely explanation. IF the logs are quiet → the cause is probably outside the host
  (clients, network, upstream).

### Step 4 — Where it lives and its neighbours
- **Action:** the Inventory section (ESXi host, datastore, role); for network metrics NetBox (`dcim/interfaces`,
  the cable and the far end).
- **Interpretation:** IF VMs on the same ESXi host or datastore are unusual too → a shared resource (use `vmware`/`storage`).
  IF a traffic drop on an uplink with the far end down → a link problem (use `l2_network`).

### Step 5 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same unusual trigger fires on the same weekday/hour every week → a regular job
  the baseline does not catch (a too-short history or a monthly job): say so — the trigger needs tuning, not a fix.

## 3. Synthesize Findings
- **Data correlation:** line up the first unusual hour with other problems, log records and planned work.

| Signal | Likely cause |
|---|---|
| CPU/disk I/O far higher at night, logs show backup/cron start | scheduled job moved or longer than usual |
| traffic far lower than usual, interface errors or far end down | link, upstream or client side problem |
| traffic or connections far higher, many logins/requests in logs | load spike, scan or abuse (check sources) |
| response time far higher, CPU normal | dependency slow (DB, storage, DNS) |
| unusual on many hosts of one group at once | shared cause: network, storage, central service |
| unusual right after a deploy/patch (logs, change) | the change itself — confirm with the owner |
| same weekday and hour every week | regular job; the trigger needs a longer season or a maintenance window |
| very flat metric, tiny absolute change | weak baseline — not a real problem |

- **Prioritization:** unusual values with service impact (errors, timeouts, users) first; drops on links and
  production services before rises; a weak baseline last.
- **Evidence required:** the value now and the usual value (with the hours compared), plus at least one
  supporting source (another metric, a log record, a problem, planned work).
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source is missing.
  - **Low** — only the anomaly itself; no logs, no other metric, no history. Say what data would decide it.
- **Example summary:** db-01 CPU 78 % at 03:00, usually 12 % at this hour (6.5×), since 02:10; logs show the
  nightly VACUUM starting 02:05 and running 3× longer than usual after the table grew → expected job, slower; capacity check advised.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only: compare the graph of the item with the last 2 weeks (Zabbix → Latest data → Graph), check
    who/what generates the load (`top`, `ss -s`, Windows Resource Monitor), check the far end of a link.
- **Permanent solution:**
  - Real fault: fix the cause (link, dependency, runaway process) with the owner.
  - Expected job: put it into a maintenance window, or extend the trigger's season/number of seasons.
  - Weak baseline: raise the deviation limit (e.g. 3 → 4) or add an absolute floor (`and trendavg(...) > N`).
- **Verification:**
  - The trigger resolves at the next hourly evaluation; the value is back near its usual value.
- **Escalation:**
  - Unusual drop of traffic or transactions on a production service with user impact → service owner and on-call L3.
- **Post-remediation monitoring:**
  - Watch the same hour on the next days; one week of normal values confirms the fix.
- **References:** Zabbix trend functions (baselinedev, baselinewma, trendstl); docs/ZABBIX_ANOMALY_TRIGGERS.md.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never call an anomaly a fault without a second source; "unusual" alone is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
