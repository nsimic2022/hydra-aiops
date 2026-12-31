#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — tests            hydra selftest   (or: tests/run.sh)
# =============================================================================
#  Always (python3 only, nothing is changed, no network):
#    static    every script and config parses, no lab values or secrets in git,
#              doc links work, the page loads only allowed files, skills are complete
#    security  isolated networks, no privileged containers, SSO and identity headers,
#              strict CSP, typed SQL parameters, least-privilege ClickHouse accounts,
#              read-only Zabbix — and a live portal on a free port attacked with bad requests
#    logic     unusual-log detection, Drain3, settings, memory of earlier cases,
#              semantic vectors, skill rules, inventory parsing
#    loadtest  the load test generator against a fake Zabbix: safety gates, lt- hosts only, every
#              alarm kind fires, everything closes on stop; the portal's per-kind AI limit
#    intake    hydra-intake (receives the Zabbix alerts) against a fake portal and Vector: the key, the
#              AI rule, repeats, retries, the FAILED email, restart survival, the load test purge
#    standby   the second (standby) server: copies over a fake ssh, checked, the last good one kept, promote
#              refused while the primary answers, the key runs only the copy command (root only)
#  When the tool is there (otherwise shown as skipped):
#    ui           node            UI logic (Markdown is never HTML, incident logic)
#    integration  ClickHouse bin  real database: schema twice, account rights, the pattern
#                                 view, detection, memory, vectors, portal APIs
#                                 (HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse)
#    browser      Playwright      every tab in Chromium, no browser errors (CSP)
#  Exit code 0 = everything that ran passed.
# =============================================================================
set -uo pipefail
TESTS="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROOT="$(dirname "${TESTS}")"
if [[ -t 1 ]]; then G=$'\e[32m'; R=$'\e[31m'; D=$'\e[2m'; B=$'\e[1m'; N=$'\e[0m'; else G='' R='' D='' B='' N=''; fi
fail=0

run() {   # run NAME COMMAND...
  local name="$1"; shift
  printf '%s── %s%s\n' "${B}" "${name}" "${N}"
  if "$@"; then printf '%s✓ %s%s\n\n' "${G}" "${name}" "${N}"; else printf '%s✗ %s%s\n\n' "${R}" "${name}" "${N}"; fail=1; fi
}

command -v python3 >/dev/null || { echo "python3 is needed"; exit 2; }
cd "${TESTS}" || exit 2
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS="default,ignore::ResourceWarning"
run "static"   python3 -m unittest test_static
run "security" python3 -m unittest test_security
run "logic"    python3 -m unittest test_portal_units
run "loadtest" python3 -m unittest test_loadtest
run "intake"   python3 -m unittest test_intake
run "standby"  python3 -m unittest test_standby
run "tunnel"   python3 -m unittest test_llm_tunnel

if command -v node >/dev/null; then
  run "ui" node --test --test-reporter=dot "${ROOT}"/ui/tests/*.test.js
else
  printf '%s– ui: skipped (node not installed)%s\n\n' "${D}" "${N}"
fi
if [[ -n "${HYDRA_TEST_CLICKHOUSE:-}" ]]; then
  run "integration" python3 -m unittest test_integration
  run "golden" python3 -m unittest test_golden
else
  printf '%s– integration: skipped (needs a test ClickHouse, see docs/testing.md)%s\n\n' "${D}" "${N}"
fi
if python3 -c "import playwright" 2>/dev/null; then
  run "browser" python3 -m unittest test_browser
else
  printf '%s– browser: skipped (Playwright not installed)%s\n\n' "${D}" "${N}"
fi

if [[ "${fail}" == 0 ]]; then printf '%sAll tests that ran passed.%s\n' "${G}${B}" "${N}"
else printf '%sSome tests failed — see ✗ above.%s\n' "${R}${B}" "${N}"; fi
exit "${fail}"
