# Keep (alerts and workflows)

[← Modules](../MODULES.md)

## What it does

Keep receives every Zabbix problem and recovery through the webhook. It deduplicates them (fingerprint) and
runs Hydra's workflows:

| Workflow | When | What |
|---|---|---|
| `hydra-ai-incident-triage` | Zabbix alert, `firing`, **High** or **Disaster**, not a load test host | hands the alert to the portal's AI queue (`POST /internal/ask`, `hydra_async`) and is answered "accepted" at once, so none of Keep's workflow places waits for the AI. The **portal** then emails the report to L2/L3 and archives it in `hydra.ai_reports`. If the portal cannot take the alert, Keep sends "AI analysis FAILED" |
| `hydra-ai-incident-triage-loadtest` | the same, only for load test hosts (tag `environment=loadtest`) | the same steps; email only to `LOADTEST_EMAIL` and only when the AI really analysed it ([loadtest.md](loadtest.md)) |
| `hydra-alert-events-archive` | every Zabbix alert and recovery | the alert state into `hydra.alert_events` through Vector 8689 (INCIDENTS, MTTR) |

Keep UI shows alerts, incidents and workflow runs. Hydra's own page (INCIDENTS) is built from
`hydra.alert_events`, not from Keep's UI.

## Where it lives

| | |
|---|---|
| Containers | `keep-api` (API + workflows, port 8080), `keep-ui` (port 3000), `keep-state-init` (one-time: owner of the `/state` volume) |
| Images | `KEEP_API_IMAGE`, `KEEP_UI_IMAGE` (Keep 0.55) |
| Networks | keep-api: `hydra_edge`, `hydra_internal`; keep-ui: `hydra_edge` |
| Files | `config/keep/keep-api-entrypoint.sh` (secrets → environment, SMTP provider), `config/keep/workflows/*.yaml` (templates) → `runtime/keep/workflows/` (rendered by `install.sh`) |
| Data | PostgreSQL database `keep`; volume `keep_state` (Keep's keys) |
| Secrets | `pg_keep_password`, `keep_zabbix_api_key`, `smtp_password`; keep-ui: `keep_nextauth_secret` |

### How the workflows are rendered

`install.sh` (`_render_workflow`) fills the templates:

- the mail sender and recipients;
- the domain and the Zabbix web URL;
- the model name;
- the HolmesGPT API key and the Vector password.

The AI triage template is written twice: the real one (`environment != "loadtest"`) and the load test copy.

Without `SMTP_HOST`, the parts between `# HYDRA-SMTP-BEGIN/END` are left out, because Keep rejects a workflow whose
provider is missing. Lines marked `# HYDRA-LOADTEST-LINE` stay only in the load test copy.

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | Zabbix (through Traefik) | `POST https://keep-api.<domain>/alerts/event/zabbix` | Zabbix IP allowlist (`ZABBIX_SOURCE_CIDRS`) + `X-API-KEY` |
| in | portal (Zabbix sync) | `POST /alerts/event/zabbix` | `keep_zabbix_api_key` |
| in | browser (Keep UI) | through Traefik, `keep.<domain>` | Authelia headers |
| out | portal | `POST /internal/ask` | `X-API-Key` = `holmes_api_key` |
| out | Vector | HTTP 8688 (reports), 8689 (alert states) | basic auth `keep:<vector_ingest_password>` |
| out | SMTP | `SMTP_HOST:SMTP_PORT` | `SMTP_USER` + `smtp_password` (optional; only the "AI analysis FAILED" email when the portal is unreachable, and `hydra test email`) |
| out | PostgreSQL | 5432 | `pg_keep_password` |

## Rules

* **Keep only receives from Zabbix.** It has no Zabbix provider that could change Zabbix.
* **Keep has no ClickHouse account.** It sends to Vector, which has the INSERT-only account.
* **Keep never calls HolmesGPT directly.** Every analysis goes through the portal's queue (one per host, storm
  protection, stop).
* **Problem updates are not new problems.** The media type marks ACK, comment, close and suppress, so they do not
  start another AI analysis.
* **At most 4 workflows run in parallel** (`KEEP_MAX_WORKFLOW_WORKERS`), which protects the AI during storms.
* **No telemetry** (`PUSHER_DISABLED`, `POSTHOG_DISABLED`, `SENTRY_DISABLED`).

## Configuration

`SMTP_*`, `MAIL_FROM`, `MAIL_TO`, `LOADTEST_EMAIL`, `ZABBIX_SOURCE_CIDRS`, `ZABBIX_WEB_URL`, `HYDRA_DOMAIN`. A change is
applied by `hydra update`, which renders the workflows again and restarts Keep.

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; Keep UI → Workflows (runs and errors) |
| Logs | `hydra logs keep-api` |
| Email works? | `hydra test email [address]`: one test email from `keep-api` itself, with the same settings and network path |
| Webhook works? | Zabbix → Alerts → Media types → Hydra Keep → Test (TROUBLESHOOTING 31) |
| Change a workflow | edit `config/keep/workflows/*.yaml`, keep the markers, `hydra update` |
| Backup | PostgreSQL `keep` and the `keep_state` volume are in `hydra backup` |

The usual problems are in [TROUBLESHOOTING.md](../TROUBLESHOOTING.md):

- 17 (API not available);
- 22 (permission denied on `/state`);
- 30 and 31 (webhook);
- 47 (storm).

## Tests

* **security:** the webhook route only for Zabbix IPs and only its path; Keep config mounted read-only; no
  password values in the environment.
* **load test:** the workflow template has the `environment` filter and `hydra_env`; the rendered real workflow
  differs from before only by those.
* **golden:** `/internal/ask`, as Keep calls it, for real and load test alerts.
