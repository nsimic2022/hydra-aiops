# Zabbix integration

[← Modules](../MODULES.md)

## What it does

Zabbix is not part of Hydra. It is the monitoring system Hydra listens to, and Zabbix stays the source of
truth. The integration has four parts:

1. **Webhook (Zabbix → Hydra).** The media type "Hydra Keep" sends every problem and update twice: straight to
   the portal (INCIDENTS) and to Keep (the AI analysis).
2. **Read-only API (Hydra → Zabbix).** HolmesGPT and the portal read problems, events, history, hosts and
   templates with the token of a user who may only call `*.get` methods.
3. **Sync.** Every minute the portal compares Hydra's open incidents with Zabbix's open problems. What the
   webhooks missed (new problems, resolutions, ACK and suppress changes) it writes straight into INCIDENTS; new
   problems also go to Keep, for the AI analysis.
4. **Skill facts.** The host groups, templates and tags of the alert's host decide which skills the AI gets
   ([skills.md](skills.md)).

**How fast an alert reaches Hydra.** The media type "Hydra Keep" posts every Zabbix message twice: first to the
portal (`hydraUrl`, `/webhook/zabbix`), which writes it straight into `hydra.alert_events` — INCIDENTS shows it in
1–2 seconds; then to Keep, which starts the AI analysis. Hydra failing does not stop Keep's copy, and the other way round.
The sync runs every minute as a safety net: whatever both webhooks missed is in INCIDENTS within a minute.
After an update, **re-import the media type** (Settings → Zabbix → Hydra alerts) so it gets `hydraUrl`; without it
the media type works as before (Keep only).


The step-by-step setup is in [ZABBIX_INTEGRATION.md](../ZABBIX_INTEGRATION.md). Triggers for unusual metrics
are in [ZABBIX_ANOMALY_TRIGGERS.md](../ZABBIX_ANOMALY_TRIGGERS.md).

## Where it lives

| | |
|---|---|
| Media type script | `config/zabbix/keep-webhook-mediatype.js`. The portal offers it ready to import with the right URL and key (Settings → Zabbix → Hydra alerts) |
| Direct webhook | `config/portal/zabbix_events.py`, portal route `POST /webhook/zabbix`, Traefik router `hydra-zabbix-webhook` |
| Sync | `config/portal/zabbix_sync.py` (loop `zabbix-sync`, every minute), `hydra zabbix sync`, the SYNC button |
| Read-only token | `secrets/zabbix_api_token` (user `hydra-read`, role with API methods allow list `*.get`) |
| Commands | `hydra test zabbix` (URL, token, hosts, read-only), `hydra zabbix level <level>`, `hydra zabbix sync` |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| Zabbix → | Traefik → keep-api | HTTPS POST `/alerts/event/zabbix` | Zabbix IP allowlist + `X-API-KEY` |
| → Zabbix | holmes | JSON-RPC POST | bearer `zabbix_api_token` |
| → Zabbix | portal (sync, status, skill facts) | JSON-RPC POST | the same token |
| → Keep | portal (sync) | POST `/alerts/event/zabbix` | `keep_zabbix_api_key` |
| → Zabbix | loadtest *(test Zabbix only)* | JSON-RPC POST | its own token ([loadtest.md](loadtest.md)) |

## Rules

* **Hydra never writes to Zabbix** ([R4](../MODULES.md#2-rules-that-hold-for-every-module)). Zabbix enforces this
  through the role of the `hydra-read` user. A security test checks that the portal, `install.sh`, `hydra`,
  `diag.sh` and `testlinks.sh` call only `*.get` methods (and `apiinfo.version`).
* **The API key is never logged.** The media type does not write it to the Zabbix log, not even at debug level.
* **Updates are not new problems.** ACK, comment, close and suppress carry the original action in `hydraAction`,
  so Keep does not start another AI analysis.
* **The sync never closes what it cannot see.** Zabbix answers events on a host the token has no permission for
  with nothing, exactly as if they had been deleted. So before the sync closes such an incident, it looks the host
  up. If the host is not visible, the incident stays open and the sync reports it ("… on hosts the read-only token
  cannot see").
* **The sync level matches the action.** `ZABBIX_SYNC_SEVERITY` must equal the lowest severity of the
  "Hydra AI triage" action. `hydra zabbix level` changes both in Hydra.
* **Times are UTC.** `lastReceived` is the send time in UTC, not Zabbix's local `{DATE} {TIME}`.
* **The load test is the one exception.** Its own user may write only to the group `Hydra loadtest` on a
  test Zabbix.

## Configuration

`ZABBIX_API_URL`, `ZABBIX_WEB_URL`, `ZABBIX_VERIFY_SSL`, `ZABBIX_SOURCE_CIDRS`, `ZABBIX_SYNC_MINUTES`,
`ZABBIX_SYNC_SEVERITY` ([ZABBIX_INTEGRATION.md](../ZABBIX_INTEGRATION.md#8-settings-at-a-glance-env)).

## Maintenance

| Task | How |
|---|---|
| Check everything | `hydra test zabbix` |
| Incidents do not match Zabbix | `hydra zabbix sync`; TROUBLESHOOTING 50 |
| Change the level that reaches Hydra | `hydra zabbix level warning` (and the same in the Zabbix action) |
| New token | `./install.sh`, option 1, or `hydra test zabbix` (asks for it) |
| Move to a production Zabbix | [ZABBIX_INTEGRATION.md](../ZABBIX_INTEGRATION.md#7-moving-to-another-production-zabbix-server) |

The usual problems are TROUBLESHOOTING 24–31.

## Tests

* **security:** Hydra only reads Zabbix (only `*.get` methods); the webhook route only for Zabbix IPs and its path.
* **golden:** the sync route, the skill facts and the Zabbix card with a fake Zabbix.
* **on the server:** `hydra test zabbix`.
