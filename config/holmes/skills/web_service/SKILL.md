---
name: web_service
description: "Web service and HTTP alerts: website or API down, HTTP 5xx, slow response time, web scenario failed, SSL/TLS certificate expiring or invalid, nginx/Apache/IIS/Tomcat problems, load balancer backends down. Strictly read-only."
---

# Web service and HTTP (Hydra AIOps)

## 1. Goal
- **Primary objective:** for an HTTP/web alert, find whether the site is down or slow, at which layer (DNS, TLS, load balancer, web server, application, database) and why.
- **Scope:** web scenarios and HTTP checks in Zabbix, web servers (nginx, Apache, IIS, Tomcat), load balancers; access/error logs in `hydra.logs` when forwarded.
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
1. Down, errors (which status codes) or slow — and from which check?
2. Which layer fails: DNS, TLS, load balancer, web server, application, database?
3. Is it all URLs/backends or one?
4. Any deploy, certificate change or config change at that time?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Confirm in Zabbix
- **Action:** `item.get` with `search.key_` = `web.test` (scenario: fail step, response code, time, speed) and
  `net.tcp.service`, `ssl`/`cert` items; `history.get` 2 h before to 30 min after.
- **Interpretation:** IF the failing step is the first (DNS/connect) → name resolution or network. IF the code is
  5xx → server/application side; 502/503/504 → backend down or slow behind a proxy/load balancer. IF 4xx → auth/URL
  change. IF only time is high → slow backend/database. IF the certificate check → days left and the issuer.

### Step 2 — Web and application logs (ClickHouse, if forwarded)
- **Action:** `hydra.logs` for the web hosts: `upstream timed out`, `connect() failed`, `no live upstreams`,
  `502`, `503`, `504`, `AH01630`, `java.lang.OutOfMemoryError`, `SEVERE`, `w3wp` crash events, `certificate`, `handshake`.
- **Interpretation:** IF `upstream timed out`/`no live upstreams` → backends (app servers) are slow/down. IF OOM
  in Tomcat/Java → application server memory. IF TLS handshake errors after a change → certificate/cipher config.

### Step 3 — Backends and dependencies
- **Action:** `problem.get` on the backend hosts and the database host (same group/name pattern); Inventory section
  for where they run.
- **Interpretation:** IF a backend or the database also alerts → the web alert is a symptom (follow that cause).
  IF all backends are fine → web server/load balancer configuration or capacity.

### Step 4 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** compare the scenario failure time with backend/database alerts and the first error log lines; the deepest failing layer is the cause.

| Signal | Likely cause |
|---|---|
| fails at connect/DNS step | DNS record, firewall or the VIP/load balancer is down |
| 502/504 + `upstream timed out` | backend application slow or hung |
| 503 + `no live upstreams` | all backends down or failing health checks |
| 500 after a deploy | application bug/config in the new release |
| response time high, backend DB slow | database is the bottleneck (`postgresql`/`mssql`) |
| Java `OutOfMemoryError` | application server heap exhausted |
| certificate < 14 days / expired / name mismatch | certificate renewal or wrong certificate deployed |
| 401/403 suddenly | auth change, expired credentials in the check, WAF rule |

- **Prioritization:** site down/5xx for users first, then expired certificate (that is an outage), then slowness, then certificate expiring soon.
- **Evidence required:** the failing step/status code and time, plus a log line or backend alert that explains it.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** portal.example.lan: scenario fails at step 2 with 504 since 11:02; nginx logs `upstream timed out` to app-01/app-02; app-01 has `OutOfMemoryError` at 11:01 → application server out of memory, web tier is fine.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only: `curl -vk https://<site>/health`, `openssl s_client -connect <site>:443 -servername <site>` (expiry), web server status pages, load balancer pool health.
  - Check which backends the load balancer marks down.
- **Permanent solution:**
  - Fix or roll back the release; size the application server; database tuning.
  - Certificate: renew and automate renewal reminders (Zabbix days-left trigger).
- **Verification:**
  - Scenario green and response time normal for 30 min; no new 5xx in logs.
- **Escalation:**
  - Customer-facing site down → application owner and on-call at once; certificate expired → whoever owns PKI.
- **Post-remediation monitoring:**
  - Response time and 5xx rate for 24 h after the fix.
- **References:** Zabbix web monitoring documentation; nginx/Apache/IIS error code references.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
