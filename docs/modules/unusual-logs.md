# Unusual logs (Drain3) and silent sources

[← Modules](../modules.md)

## What it does

Hydra's own check of the logs. It needs no AI. Each device is compared with its **own** last days. There are
three kinds of findings, and each appears in INCIDENTS as a **Log Pattern Alert**:

| Finding | When |
|---|---|
| **new** | a kind of record the device never sent in the last `LOG_ANOMALY_DAYS` days, at warning or worse |
| **surge** | a kind of record arrives `LOG_ANOMALY_SURGE_RATIO` times more often than usual (at least `LOG_ANOMALY_SURGE_MIN` lines) |
| **stop** | a record that came every hour stopped, while the device still sends other logs |

A **silent source** is a different check: a device that sent logs regularly and has been quiet for longer than
`SILENT_LOG_MINUTES` (60). It shows as a **Log Source Alert**.

The LOGS tab has one row per machine with unusual logs: what is suspicious, when and how many. A click opens the
details and a chat to investigate. The AI explains a finding only on request.

## Where it lives

| | |
|---|---|
| Code | `config/portal/log_anomaly.py` (the check), `config/portal/unusual.py` (the loop, findings, Settings card), `config/portal/logs_api.py` (LOGS tab), `config/portal/incidents.py` (silent sources) |
| Drain3 | vendored in `config/portal/vendor/drain3` (MIT). It merges records that differ in one word (`sda0` / `sda1`, user and interface names), so a variant of a known record is not "new" |
| Data | `hydra.log_patterns_hourly` (filled by the view `mv_log_patterns_hourly` from `hydra.logs`, numbers masked), `hydra.log_sources` (Vector, before the noise filter) |
| Settings | Settings → Unusual logs (Drain3): values, defaults, history, a dry run per device. Overrides are stored in `runtime/portal/log_anomaly.json`; `.env` stays the default |

## How it talks to the rest

```
devices ─► Vector ─► hydra.logs ─(view)─► hydra.log_patterns_hourly ─┐
                 └─► hydra.log_sources ───────────────────────────────┤
portal: unusual loop every LOG_ANOMALY_EVERY_MIN ◄── SQL candidates (hydra_ro) ◄┘
        Drain3 merges ─► findings ─► INCIDENTS, LOGS, map
```

## Rules

* **Read-only:** it uses `hydra_ro` and only reads the small hourly table, never the whole `logs` table, during the
  check.
* **Limits:** at most `LOG_ANOMALY_MAX` findings and `LOG_ANOMALY_MAX_PER_HOST` per device. `LOG_ANOMALY_IGNORE`
  words are left out.
* **A stopped kind on a quiet device** is left to the silent source check, so it is not reported twice.
* **ClickHouse down** is shown as an error. It does not crash the check.

## Configuration

`LOG_ANOMALY`, `LOG_ANOMALY_EVERY_MIN`, `LOG_ANOMALY_DAYS`, `LOG_ANOMALY_NEW_SEVERITY`, `LOG_ANOMALY_SURGE_RATIO`,
`LOG_ANOMALY_SURGE_MIN`, `LOG_ANOMALY_STOP_HOURS`, `LOG_ANOMALY_STOP_MIN`, `LOG_ANOMALY_DRAIN_SIMILARITY`,
`LOG_ANOMALY_IGNORE`, `LOG_ANOMALY_MAX`, `LOG_ANOMALY_MAX_PER_HOST`, `SILENT_LOG_MINUTES`
([configuration.md](../configuration.md), "Logs, SIEM"; ranges are enforced).

## Maintenance

| Task | How |
|---|---|
| Too many or no findings | TROUBLESHOOTING 58; use the dry run in Settings, then change one value at a time |
| Cannot save in Settings | TROUBLESHOOTING 60 (`runtime/portal` must be writable for the portal) |
| Back to the defaults | Settings → Unusual logs → reset |
| Try it | `hydra loadtest` sends a never-seen line, a surge and silent hosts ([loadtest.md](loadtest.md)) |

## Tests

* **logic:** defaults, `.env` overrides and bad values; ranges; save, history and reset; new / variant / surge /
  stop findings; ignore words; limits per device; ClickHouse down; turned off; the dry-run grouping.
* **integration:** the view counts the logs; detection on a real ClickHouse.
* **load test:** the generator's Drain3 cases.
