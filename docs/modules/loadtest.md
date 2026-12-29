# Load test (test Zabbix only)

[← Modules](../MODULES.md)

## What it does

`hydra loadtest` fills a **test** Zabbix with test hosts and fires random incidents and syslog at Hydra. It shows
how the whole chain reacts under load:

- Zabbix → Keep → INCIDENTS;
- the AI queue;
- the emails;
- LOGS and Drain3;
- the portal's response times.

At the end it reports what was sent and what Hydra received. The user guide (Zabbix setup, commands, settings,
report) is [LOADTEST.md](../LOADTEST.md). This page is for maintainers.

## Where it lives

| | |
|---|---|
| Container | `loadtest` (profile `loadtest`, image `PORTAL_IMAGE`, one-shot; never started by `hydra start` or `hydra update`), read-only, user 65534, no capabilities, 256 MB, half a CPU |
| Network | `hydra_loadtest` (a free /28 inside `HYDRA_DOCKER_NET.160–255`, picked by `hydra loadtest`, exported as `LOADTEST_SUBNET`) |
| Code | `loadtest/catalog.py` (16 roles, 82 alarm kinds, log lines), `loadtest/zabbix.py` (API client and safety gates), `loadtest/logs.py` (RFC 5424 syslog with a rate cap), `loadtest/loadtest.py` (plan, scenario, commands), `loadtest/report.py` (runs inside the portal container, read-only) |
| State | `runtime/loadtest/` (journal `run-*.jsonl`, `last-run`, `STOP`), mounted read-write in the generator and read-only in the portal |
| Secret | `loadtest_zabbix_token` only |
| In the portal | `config/portal/loadtest_gate.py` (AI only for the first alert of each kind) |
| In Keep | the workflow `hydra-ai-incident-triage-loadtest` (email only to `LOADTEST_EMAIL`) |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| out | test Zabbix | JSON-RPC: `host.create`, `item.create`, `trigger.create`, `history.push`, `problem.get`, `event.acknowledge`, `host.delete` | `loadtest_zabbix_token` |
| out | Vector | syslog TCP to the host's published port 514 (`hydra-host:host-gateway`) | Vector's sender allowlist (its network is inside `HYDRA_DOCKER_NET.0/24`) |
| ↺ | Zabbix → Keep → portal | the normal webhook path; the tag `environment=loadtest` selects the load test workflow and the AI gate | — |
| report | portal container | `hydra loadtest report` runs `report.py` there: ClickHouse as `hydra_ro`, the portal's own API | — |
| clean | local ClickHouse | `hydra loadtest clean` deletes `host LIKE 'lt-%'` rows as admin (or prints the SQL for a Storage server) | admin |

## Rules

These are the safety gates. The generator checks every gate before every step. If any gate fails, it stops and changes nothing.

1. **The token is not a Super admin.**
2. **The token can write to exactly one host group, `Hydra loadtest`.** A production Zabbix does not have it, and a
   token that can write anywhere else is refused.
3. **Every host in that group is a test host**: the name starts with `lt-` and it has the tag `hydra=loadtest`.
4. **Every write passes `_own()` / `_own_names()`**, so only ids and names of those test hosts get through.
   Acknowledgements are allowed only for problem ids seen on test hosts.
5. **Hard caps** that `.env` cannot raise: 3000 hosts, 400 open problems, 120 new a minute, 500 log lines a second,
   8 hours.
6. **Stop closes everything.** `hydra loadtest stop`, Ctrl+C or the end of the time first sends OK to every open
   test problem.
7. **Hydra's own Zabbix token is never used here**, and stays read-only ([R4](../MODULES.md#2-rules-that-hold-for-every-module)).

Real alerts never pass through the AI gate. Only `environment=loadtest` alerts do, and 30 minutes without one
start the counters again.

## Maintenance

| Task | How |
|---|---|
| A new alarm kind | add a `Kind` to a role in `catalog.py` (name ≤ 255 characters, example IPs only), `hydra loadtest setup` adds the missing checks |
| Network error "Pool overlaps" | fixed: `hydra loadtest` picks a free /28; if none is free it says so |
| A run that was killed | `hydra loadtest resolve` closes every test problem |
| Remove everything | `hydra loadtest clean`, then delete the Zabbix group, user group and user by hand |

## Tests

`tests/test_loadtest.py`:

* the gates refuse a Super admin, a token that can write elsewhere, a missing group, a foreign host, and an `lt-`
  host without the tag;
* writes reach only test hosts;
* `setup` twice adds nothing;
* a run on a fake clock writes the journal and closes everything;
* `clean` deletes only test hosts;
* the scenario starts with 20 and covers every kind;
* new problems per minute are capped;
* the hard caps and the catalog limits hold;
* the syslog format and rate cap;
* the portal gate (per kind, total, give back, a new test after 30 minutes);
* the compose wiring: own network, only its own secret, read-only, no restart.
