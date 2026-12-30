# Tests (`hydra selftest`)

[← Modules](../MODULES.md)

## What it does

Hydra's own tests prove that a change did not break what worked before. They check scripts, configs, security
rules, logic and the page, and they change nothing on the server. `hydra selftest` runs every level that can run
where it is started. A level that needs a tool that is not there prints "skipped" with the reason.

## Where it lives

`tests/run.sh` (= `hydra selftest`) runs the levels in this order:

| Level | File | Needs | What |
|---|---|---|---|
| static | `tests/test_static.py` | Python | scripts parse, shellcheck, configs parse, no lab values or secrets, English everywhere, docs links, code map, docstrings, bundle up to date, every module documented |
| security | `tests/test_security.py` | Python | networks, published ports, secrets, Traefik and Authelia rules, CSP, SQL parameters, read-only Zabbix and HolmesGPT tools, ClickHouse grants; a live portal for roles, Origin and keys |
| logic | `tests/test_portal_units.py` | Python | units of the portal: Drain3, memory, vectors, skills, inventory, attacks, cloud relay, SMTP test |
| loadtest | `tests/test_loadtest.py` | Python | the load test generator against a fake Zabbix; the portal's per-kind AI limit |
| zammad | `tests/test_zammad.py` | Python | the Zammad connector against a fake Zammad: tickets, notes, customer rules, the admin reset |
| tunnel | `tests/test_llm_tunnel.py` | Python (+ `HYDRA_TEST_CHISEL` for the real tunnel) | the AI-server tunnel: locked-down service, key and one-listener account, the AI server's script |
| ui | `ui/tests/*.test.js` | Node | the page's logic: Markdown safety, incidents, chat, LOGS rows |
| integration | `tests/test_integration.py` | `HYDRA_TEST_CLICKHOUSE` | schema, accounts, unusual logs, memory, the portal end to end on a real ClickHouse |
| golden | `tests/test_golden.py` | `HYDRA_TEST_CLICKHOUSE` | every portal route with fake upstreams; the answers must stay identical to `tests/golden/portal_api.json` |
| browser | `tests/test_browser.py` | Playwright | the page in a real browser: tabs, keyboard, LOGS table, axe readability in 7 themes |

Helpers:

- `tests/_common.py`: paths, file readers, `portal_code()`;
- `tests/_clickhouse.py`: a ClickHouse server for a test;
- `tests/code_map.py`: generates [CODE_MAP.md](../CODE_MAP.md); with `--check`, says whether it is up to date;
- `tests/bench_queries.py`: an optional benchmark on 20 M rows;
- `tests/screenshots.py`: the README pictures (every page in demo mode, the tour GIF, the themes sheet).

The details are in [TESTING.md](../TESTING.md).

## Rules

* **A change that should not alter behaviour leaves the golden file identical.** That is the protection against
  "cleaning up" that silently breaks a feature. When behaviour should change, re-record it with
  `HYDRA_GOLDEN_UPDATE=1` and read the diff line by line.
* **Tests patch the module that owns a name**, never the `server.py` facade (static test).
* **No real data in the repository.** Only example values (`10.20.x.x`, `example.lan`). Optional local words for
  your own site go in the gitignored `tests/.local-words`.
* **A new route, portal file or service** needs a golden step, a code map entry and a module page. The static tests
  fail otherwise.

## Maintenance

| Task | How |
|---|---|
| On the server | `hydra selftest` (static, security, logic, loadtest; ui when Node is there) |
| Everything | on a workstation with Node, Playwright and a ClickHouse binary: `HYDRA_TEST_CLICKHOUSE=<path> bash tests/run.sh` |
| A failure | TROUBLESHOOTING 61; the message names the file and the rule |
