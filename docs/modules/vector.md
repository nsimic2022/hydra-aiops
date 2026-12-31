# Vector (logs)

[← Modules](../modules.md)

## What it does

Vector is the only door for data that is written into ClickHouse. It has three jobs:

1. **Device and application logs.** It receives syslog (514 UDP/TCP) and JSON over HTTP (8687), then passes
   them through these steps:
   * a **guard**: is the sender allowed, and is it under its rate limit?
   * normalization;
   * the **noise filter** (`LOG_MIN_SEVERITY`).

   After that it writes them to `hydra.logs` in batches, and counts events per sender and minute into
   `hydra.log_sources` (silent sources, the LOGS tab).
2. **Hydra's own results.** AI reports (8688, from the portal) go to `hydra.ai_reports`, and alert states
   (8689, from hydra-intake) go to `hydra.alert_events`.
3. **SIEM copy** *(optional)*: with `SIEM_ENABLED=true` the logs are also sent to an external SIEM.

## Where it lives

| | |
|---|---|
| Container | `vector` (image `VECTOR_IMAGE`, Vector 0.63), memory `MEM_VECTOR` (512 MB), only `NET_BIND_SERVICE` |
| Published ports | **514/udp, 514/tcp, 8687/tcp**: the only published ports besides Traefik's |
| Internal ports | 8688, 8689 (portal and hydra-intake, on `hydra_edge`, with a password; not published), 8686 (API, 127.0.0.1, healthcheck) |
| Networks | `hydra_edge`, `hydra_data` |
| Files | `config/vector/vector.toml` (pipeline), `config/vector/vector-entrypoint.sh` (secrets into a tmpfs, allowlist, noise filter, SIEM part) |
| Data | volume `vector_data`: disk buffer of 1 GiB per output, so logs survive a Storage server outage |
| Secrets | `ch_writer_password`, `vector_ingest_password` |

### The pipeline

```
:514 udp/tcp ─┐                                                       ┌► hydra.logs (batch 10 s / 5000, gzip)
:8687 json ───┴► guard (allowlist, per-sender limit) ► normalize ► drop_noise ┤
                                                                      └► per-minute counts ► hydra.log_sources
:8688 portal AI reports ─► normalize_ai_reports (allowed fields, length) ─► hydra.ai_reports
:8689 intake alert states ─► normalize_alert_events ─► real_alert_events ─► hydra.alert_events
dropped events ─► counted and logged (dropped_events_log)
```

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | devices, servers | syslog 514 (RFC 3164 / 5424, newline framed over TCP) | sender allowlist `LOG_SOURCE_CIDRS` + `HYDRA_DOCKER_NET.0/24`; at most `LOG_MAX_PER_MIN_PER_SOURCE` a minute per sender |
| in | applications | `POST :8687` JSON | the same guard |
| in | portal, intake | HTTP 8688 / 8689 | basic auth `hydra:<vector_ingest_password>` |
| in | portal | HTTP 8688 (Re-analyze archives its report) | the same password |
| in | loadtest *(test only)* | syslog TCP to the host's port 514 | the guard (its network is inside `HYDRA_DOCKER_NET.0/24`) |
| out | ClickHouse | HTTP 8123 / 8443 INSERT | `hydra_writer` (INSERT into 4 tables only) |
| out | SIEM *(optional)* | TCP / TLS `SIEM_ENDPOINT` | — / `SIEM_CA_FILE` |

## Rules

* **Vector is the only writer of logs, reports and alert states.** The portal, hydra-intake and the devices never get a ClickHouse
  account.
* **Secrets are references.** Vector 0.63 does not fill `${VARIABLES}` in its config. The entrypoint writes the
  values into a tmpfs, and the config reads them as `SECRET[hydra.<name>]`. A static test checks this.
* **The guard runs before anything else.** A sender that is not allowed, or is over its limit, is dropped and
  counted.
* **Only allowed fields reach `ai_reports`**, with limited lengths. Anything else in the body is dropped.
* **Batches, not single inserts.** 10 s or 5000 events, which means few large parts in MergeTree. This matters on
  the Storage server's disks.

## Configuration

`LOG_SOURCE_CIDRS`, `LOG_MAX_PER_MIN_PER_SOURCE`, `LOG_MIN_SEVERITY`, `SIEM_*`, `CLICKHOUSE_*`, `HYDRA_DOCKER_NET`
([configuration.md](../configuration.md), "Logs, SIEM" and "11. Vector"). Applied with `hydra update`.

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; healthcheck on the API port |
| Logs do not arrive | TROUBLESHOOTING 45: allowlist, rate limit, firewall; `hydra logs vector` shows dropped senders |
| Send logs from a device | CONFIGURATION, "Sending logs from devices" (rsyslog: `;RSYSLOG_SyslogProtocol23Format`) |
| Storage server was down | nothing to do: the disk buffer sends the backlog when it comes back |
| Backup | nothing to back up (the buffer is temporary) |

## Tests

* **static:** `vector.toml` parses, and secrets are `SECRET[...]` references.
* **security:** only 514/8687 published; the writer account may only INSERT.
* **integration:** inserts into `hydra.logs` and the view `mv_log_patterns_hourly` counts them.
* **load test:** the generator's syslog format (RFC 5424) and rate cap.
