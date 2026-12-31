# hydra-intake: receiving the Zabbix alerts

[← Modules](../modules.md)

## What it does

`hydra-intake` is the first stop of every Zabbix alert. It is Hydra's own small Python service (since 2.0 it
replaces Keep):

```
Zabbix media type ──HTTPS──► Traefik (Zabbix IPs only) ──► intake :8090
                                                            │ 202 at once, message kept on disk (SQLite)
                                                            ├─► Vector :8689 → hydra.alert_events  (every state change)
                                                            └─► portal /internal/ask               (new problem, Warning and up)
                                                                  └─ portal: AI analysis → report + email
```

1. It checks the webhook key and answers **202 at once**, so Zabbix never waits. The message is written to disk
   before the answer, so a restart of intake, or a portal that is away, loses nothing: the job waits on disk.
   The job also stays **after the portal has taken the alert** (HTTP 202). Intake asks the portal every minute
   whether it is finished (`/internal/ask/status`). If the portal restarted and no longer knows the alert, intake
   hands it over again; if its AI report is already stored, it counts as finished, so it is not analysed twice.
   No result `INTAKE_RESULT_WAIT_MINUTES` (90) after the portal took it means the FAILED email.
2. **Exact repeats are dropped**: the same event in the same state (status, update, ACK, level). An older media
   type sends every message to two addresses; it is kept once.
3. **Every state change is archived** in `hydra.alert_events` through Vector (problem, update, recovery). That
   is what INCIDENTS, MTTR and the AI stop read.
4. **The AI rule:** a new problem (status firing) at **`AI_MIN_SEVERITY` or above** (default Warning:
   Warning, Average, High, Disaster) is handed to the portal's AI queue,
   once per Zabbix event. Updates, recoveries and lower levels are only archived. Load test hosts (tag
   `environment=loadtest`) go the same way; the portal limits them (`LOADTEST_AI_*`).
5. **Retries:** while the portal is away, the question is sent again (every 5–60 s). When the portal has not taken
   it after `INTAKE_ASK_GIVE_UP_MINUTES` (default 15), intake emails **"AI analysis FAILED"** with the alert to
   `MAIL_TO` (load test: `LOADTEST_EMAIL`), so the alert never goes unnoticed. Vector is retried for a day.

The question to the AI is the text in `config/intake/alert_question.txt` (the alert fields are filled in). The
rows and the emails are built by the portal's own code (`zabbix_events.py`, `alert_notify.py`, mounted
read-only), so the two never disagree.

## Where it lives

| | |
|---|---|
| Container | `intake`, image `PORTAL_IMAGE` (Python, standard library only) |
| Code | `config/intake/intake.py`, `config/intake/alert_question.txt` |
| Data | `runtime/intake/intake.db` (last state per event, jobs not done yet; events older than 30 days are forgotten) |
| Network | `hydra_edge` only (never the database network); no published port |
| Addresses | `https://portal.<domain>/alerts/zabbix`; also `…/webhook/zabbix` and `https://keep-api.<domain>/alerts/event/zabbix`, so media types made before 2.0 keep working |
| Secrets | `zabbix_webhook_key` (the key Zabbix sends; the first update copies the old `keep_zabbix_api_key`, so nothing changes in Zabbix), `holmes_api_key`, `vector_ingest_password`, `smtp_password` |

## Rules

* **Locked down like the portal:** user 65534, read-only file system, no capabilities, `no-new-privileges`,
  memory limit (`MEM_INTAKE`, default 192m), health check (`/health`).
* **Only Zabbix may send:** the Traefik routes allow only `ZABBIX_SOURCE_CIDRS`, only these paths, only POST, a
  rate limit, and identity headers are removed. intake checks the key itself (constant-time compare).
* **Read-only towards the infrastructure:** it only receives, and writes to Vector and the portal.

## Maintenance

| Command | What it does |
|---|---|
| `hydra logs intake` | what it received, retries, FAILED emails |
| `curl -s http://127.0.0.1:8090/health` inside the container | waiting jobs, last alert |
| `hydra loadtest clean` | also deletes the load test events from intake's store (`purge-loadtest`) |
| `hydra loadtest leftovers` | also counts them (`count-loadtest`) |

## Settings

`AI_MIN_SEVERITY` (warning), `INTAKE_ASK_GIVE_UP_MINUTES` (15), `MEM_INTAKE` (192m). The Zabbix action and
`ZABBIX_SYNC_SEVERITY` must reach down to `AI_MIN_SEVERITY` (`hydra update` lowers the sync level when it is higher). Mail: `SMTP_*`, `MAIL_FROM`, `MAIL_TO`, `LOADTEST_EMAIL`.

## Tests

`tests/test_intake.py` (level `intake`): the key, test messages, the AI rule, repeats, updates and recoveries,
retries, the FAILED email, survival of a restart, the load test purge, `/health`.
