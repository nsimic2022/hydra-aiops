---
name: hydra_reports
description: "Reports from the Hydra archive (ClickHouse) — daily/weekly alert overview, noisiest devices and triggers, repeats, problem duration (MTTR), AI analyses and ratings, logs per device. Returns a table and SQL to paste into Superset SQL Lab for a chart. Read-only."
---

# Reports from the Hydra archive (Superset / ClickHouse)

## 1. Goal
- **Primary objective:** on an engineer's request ("report for last week", "noisiest switches",
  "how long does resolution take", "how good are the AI analyses") produce a **short, accurate
  report** from the ClickHouse database `hydra`, with the **SQL** to paste into Superset
  (**SQL → SQL Lab**, database **Hydra ClickHouse**) for a chart.
- **Scope:** Zabbix alert history, problem duration (MTTR), AI analyses and engineers' ratings,
  syslog volume per device, the imported inventory.
- **Agent mandate:** follow the workflow in order; `SELECT` only, always with `LIMIT` and a time
  filter; numbers only from query results — never estimate or invent.
- **Expected outcome:** summary, a table of at most 10 rows, observations with suggested actions,
  and the SQL for Superset.

## Tables (database `hydra`)
- `alert_events` — every Zabbix event: `event_time`, `zabbix_event_id`,
  `zabbix_trigger_id`, `alert_name`, `host`, `host_ip`, `severity`
  (severity class: low, info, warning, high, critical), `zabbix_severity` (Zabbix level), `status` (`firing`/`resolved`),
  `environment`.
- `ai_reports` — HolmesGPT analyses: `created_at`, `zabbix_event_id`,
  `alert_name`, `host`, `ai_analysis`, `ai_model`.
- `v_ai_ratings` — engineers' ratings of AI analyses (portal stars 1–5, latest per event):
  `zabbix_event_id`, `rating`, `rated_by`, `last_rated_at`, `host`, `alert_name`.
- `logs` — syslog: `timestamp`, `host`, `app`, `severity_name`, `message`
  (always filter by time, and preferably by `host`).

Times are in UTC. Always state the period in the report (from–to).

## Workflow
1. Clarify the period (default: last 7 days) and scope (all devices,
   environment, one host).
2. Run the needed queries (below) with `LIMIT`.
3. Answer in this format:
   - **Summary** in 2–4 sentences (the key number and trend).
   - **Table** (at most 10 rows).
   - **Observations**: repeats, devices that stand out, what to check.
   - **SQL for Superset** in a code block, with a suggested chart
     (Bar Chart, Line Chart, Table).

## Ready-made queries

**Alerts per day and severity (Line/Bar Chart):**
```sql
SELECT toDate(event_time) AS day, if(zabbix_severity != '', zabbix_severity, severity) AS level, count() AS alerts
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 7 DAY
GROUP BY day, level ORDER BY day, level
```

**Noisiest devices (Bar Chart):**
```sql
SELECT host, count() AS alerts, uniqExact(zabbix_trigger_id) AS distinct_triggers
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 7 DAY
GROUP BY host ORDER BY alerts DESC LIMIT 10
```

**Recurring problems (Table):**
```sql
SELECT host, alert_name, count() AS times, max(event_time) AS last_seen
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 30 DAY
GROUP BY host, alert_name HAVING times >= 3 ORDER BY times DESC LIMIT 20
```

**Problem duration / MTTR by severity (Table):**
```sql
SELECT level, count() AS problems, round(avg(duration_min), 1) AS avg_min, round(quantile(0.9)(duration_min), 1) AS p90_min
FROM (
  SELECT zabbix_event_id,
         any(if(zabbix_severity != '', zabbix_severity, severity)) AS level,
         dateDiff('second', minIf(event_time, status = 'firing'), minIf(event_time, status = 'resolved')) / 60 AS duration_min
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 30 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
  HAVING countIf(status = 'resolved') > 0 AND duration_min >= 0
)
GROUP BY level ORDER BY avg_min DESC
```

**AI analyses and engineer ratings (Table):**
```sql
SELECT toStartOfWeek(r.created_at) AS week, count() AS analyses,
       countIf(v.rating > 0) AS rated, round(avgIf(v.rating, v.rating > 0), 2) AS avg_stars,
       countIf(v.rating >= 4) AS good, countIf(v.rating BETWEEN 1 AND 2) AS bad
FROM hydra.ai_reports AS r
LEFT JOIN hydra.v_ai_ratings AS v ON v.zabbix_event_id = r.zabbix_event_id
WHERE r.created_at > now() - INTERVAL 60 DAY
GROUP BY week ORDER BY week
```

**Log errors of one device (Table):**
```sql
SELECT toStartOfHour(timestamp) AS hour, severity_name, count() AS messages
FROM hydra.logs
WHERE host = '<host>' AND timestamp > now() - INTERVAL 24 HOUR AND severity <= 3
GROUP BY hour, severity_name ORDER BY hour
```

## 3. Synthesize Findings
- **Correlation:** compare the period with the one before (same length) — is it better or worse?
- **What stands out:**
  | Signal | Meaning |
  |---|---|
  | one host or trigger = a large share of all alerts | noisy trigger or a real recurring fault — check its threshold and history |
  | the same alert 3+ times in 30 days | recurring problem: hardware, capacity or a wrong threshold |
  | many alerts resolved within 2–5 min | flapping or too sensitive trigger (add hysteresis / a longer evaluation period) |
  | MTTR high for one severity | slow response or missing runbook for that kind of alert |
  | low average stars, many non-conclusive verdicts | the AI lacks data (logs, NetBox, inventory) or a skill for that alert |
  | a device suddenly silent in `hydra.logs` | its syslog stopped (see log source alerts) |
- **Evidence required:** every number in the report comes from a query shown in the SQL section.

## 4. Recommended actions (the engineers decide)
- Tune the top noisy triggers (thresholds, hysteresis, dependencies) in Zabbix.
- Open problem tickets for recurring faults; replace failing hardware.
- Write or improve a skill (Settings → Skills) for alerts with low AI ratings; add rules so it is chosen.
- Import a fresh inventory if many analyses say "not in the inventory".

## Rules
- Take numbers **only from query results**; if a query returns no rows,
  say so, do not estimate.
- Do not show whole AI analyses or whole logs in the report — only numbers and
  short examples (at most 3).
- If a requested column does not exist (older schema), say which one and give the query without it.
