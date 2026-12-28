# Hydra AIOps — testing

Hydra has its own tests. They check that the code works, that nothing is hard-coded, that links and paths in the
docs are not broken, and that the security rules we agreed on still hold. They **change nothing** on the server:
they read the repository, start a temporary portal on a free local port, and (optionally) a temporary ClickHouse
in a temporary folder.

```bash
hydra selftest            # on the Hydra server (same as tests/run.sh)
```

Exit code `0` means every test that ran passed. Levels that need a tool you don't have are skipped with a note,
never counted as passed silently.

## Contents

1. [Levels](#1-levels)
2. [What is checked](#2-what-is-checked)
3. [Running the optional levels](#3-running-the-optional-levels)
4. [When a test fails](#4-when-a-test-fails)
5. [What the tests cannot prove](#5-what-the-tests-cannot-prove)

## 1. Levels

| Level | File | Needs | Runs by default |
|---|---|---|---|
| static | `tests/test_static.py` | Python 3 (bash, shellcheck, PyYAML used when present) | ✅ |
| security | `tests/test_security.py` | Python 3 (PyYAML for the compose checks; Ubuntu has it as `python3-yaml`) | ✅ |
| logic | `tests/test_portal_units.py` | Python 3 | ✅ |
| ui | `ui/tests/*.test.js` | Node.js | when `node` is installed |
| integration | `tests/test_integration.py` | a ClickHouse binary (`HYDRA_TEST_CLICKHOUSE`) | when the variable is set |
| golden | `tests/test_golden.py` | a ClickHouse binary (`HYDRA_TEST_CLICKHOUSE`) | when the variable is set |
| browser | `tests/test_browser.py` | Playwright + Chromium | when Playwright is installed |

Only the Python standard library is required. Nothing is installed by the tests.

## 2. What is checked

**static** — the code and the docs are real and consistent:
- every shell script passes `bash -n` (and `shellcheck` when installed); every Python file compiles; JSON, TOML and YAML parse;
- no lab values (IP addresses, hostnames, domains of a real site) in code, demo data or docs;
- no secret files in git, no private keys, no password literals; `.env`, `secrets/`, `certs/` are in `.gitignore`;
- every Markdown link and `#anchor` points to something that exists, and every repository path named in the docs exists;
- every API call in the UI exists in the portal server; the page has no inline scripts or styles (strict CSP);
- the built UI bundle (`config/portal/static/ui/`) is exactly what `ui/src` builds to (when `ui/node_modules` is installed);
- everything is in English; the page loads nothing from the internet (air-gapped);
- every skill has the agreed structure and every default skill rule points to an existing skill;
- every environment variable the code reads is documented in `docs/CONFIGURATION.md`.

**security** — the rules from the specification:
- Docker networks: databases only on `internal: true` networks; only Traefik (80, 443) and Vector (514, 8687) publish ports;
  no privileged containers, no `docker.sock`, no host network; passwords only as Docker secrets from `./secrets/`;
  the portal is read-only, non-root, `no-new-privileges`, and may write only to its own runtime folders;
- Traefik strips identity headers on every route and puts every route behind Authelia (except the Zabbix webhook,
  which is POST-only and allowed only from the Zabbix server); HolmesGPT and Vector have no web route;
- Authelia denies by default and denies `/internal`; admin pages need the admin group;
- Zabbix: only `*.get` and `apiinfo.version` calls; HolmesGPT tools are read-only;
- ClickHouse accounts: `hydra_writer` INSERT only, `hydra_ro` SELECT + readonly, `hydra_rating` INSERT on its few tables only;
  the log view runs with its definer so the writer stays INSERT-only;
- SQL: text from people only as query parameters; f-string SQL only in an allowlist of fixed fragments;
- a real portal is started: security headers, admin pages need the admin group, POSTs from a foreign `Origin` are refused,
  internal endpoints need the internal key, path traversal is refused, bad input gives 400.

**logic** — the portal's own modules with fake inputs: unusual-log detection (new / variant / surge / stop / ignore / limits /
ClickHouse down), Drain3 settings, semantic memory client (Ollama and OpenAI-compatible, down / 404), memory of earlier cases,
skill rules and the skill store, inventory import.

**ui** — Markdown is shown as text (no HTML injection), incident logic, Hydra checks, chat context, Zabbix URL encoding, number formatting.

**integration** — a real ClickHouse: the schema applies twice without errors; the writer inserts logs and the view counts them;
each account can do only what it should; unusual-log detection, memory and semantic memory on real tables; and the portal end to end:
an alert in the database appears in INCIDENTS, earlier rated cases are found, a rating is saved, search, inventory import,
the LOGS summary and the Drain3 Settings card.

**golden** — the portal's behaviour, recorded: a walk through every route (GET and POST, as a super admin
and as a user) on a real ClickHouse with fixed rows, and what the portal sends to Zabbix, HolmesGPT
(the full alert question with inventory, skills and memory), Keep and Vector — against fake servers.
The answers are stored in `tests/golden/portal_api.json`; times, random ports and generated passwords
are replaced by placeholders, everything else must stay exactly the same. A code cleanup or split that
changes any answer fails here. After a **deliberate** change, record again and review the diff in git:
`HYDRA_GOLDEN_UPDATE=1 HYDRA_TEST_CLICKHOUSE=… python3 -m unittest test_golden`.

**browser** — the whole portal in demo mode in Chromium: all six tabs, panels, keyboard, no console or JavaScript errors;
and readability with axe-core (when `ui/node_modules` is installed): text contrast at least 4.5:1 (WCAG AA), no button
inside a button, no unnamed control — in all 7 themes, at normal and at the largest text size, with an incident open.

## 3. Running the optional levels

These are for a development machine; don't install extra tools on the Hydra server just for this.

```bash
# integration: any ClickHouse server binary
HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse tests/run.sh

# browser
pip install playwright && playwright install chromium
tests/run.sh

# one level or one test
cd tests && python3 -m unittest -v test_security
cd tests && python3 -m unittest test_static.Links

# speed of the ClickHouse queries on 20 M log lines (not in selftest; a few minutes)
HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse python3 tests/bench_queries.py

# UI tests and bundle
cd ui && npm ci && npm test && npm run build
```

## 4. When a test fails

The message says what and where (file and line, or the route). Typical cases:

| Message | Fix |
|---|---|
| `hydra-ui.js is stale` | `cd ui && npm run build`, then commit `config/portal/static/ui/` |
| a broken link or anchor | fix the link in the named `.md` file |
| an env variable is not documented | add a row to `docs/CONFIGURATION.md` |
| a lab value was found | replace it with an example value (`10.20.x.x`, `example.lan`) |
| a security test | read the test's docstring: it names the rule; change the config, not the test |

## 5. What the tests cannot prove

- The real embedding model (`nomic-embed-text`) is replaced by a fake server; the similarity threshold
  `AI_MEMORY_MIN_SIMILARITY` (0.72) still needs checking on real rated cases.
- Zabbix, the LLM, Active Directory and SMTP are not called. For those use the live checks on the server:
  `hydra test`, `hydra test zabbix`, `hydra test links --ai`, `hydra status`.
- The Zabbix anomaly trigger recipes in [ZABBIX_ANOMALY_TRIGGERS.md](ZABBIX_ANOMALY_TRIGGERS.md) are checked only
  for naming and skill routing, not on a live Zabbix.
