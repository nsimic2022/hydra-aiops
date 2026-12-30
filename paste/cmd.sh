#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check: why the load test stopped ("refused"). Shows the generator's last
# DESC: messages, the last run's journal, and runs the safety check (which changes nothing
# DESC: in Zabbix): how many test hosts exist in the test group. Never shows a token.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }

echo "== 1. Hydra version"
echo "  git: $(git log --oneline -1 2>/dev/null)"

echo "== 2. The generator container"
state="$(docker inspect -f '{{.State.Status}} (exit {{.State.ExitCode}}, ended {{.State.FinishedAt}})' hydra-loadtest 2>/dev/null)"
echo "  ${state:-no container (it was removed, or never started)}"
echo "  its last messages:"
docker logs --tail 25 hydra-loadtest 2>&1 | sed 's/^/    /' || true

echo "== 3. Journal of the last run"
st=runtime/loadtest
if [[ -s "${st}/last-run" ]]; then
  run="$(tr -d '\n' < "${st}/last-run")"
  echo "  last run: ${run}"
  tail -n 4 "${st}/${run}" 2>/dev/null | cut -c1-200 | sed 's/^/    /'
else
  echo "  no journal (no run has started events yet)"
fi

echo "== 4. Settings (no secrets)"
echo "  test Zabbix: $(envv LOADTEST_ZABBIX_URL | grep . || echo "(empty = the same as ZABBIX_API_URL: $(envv ZABBIX_API_URL))")"
echo "  test group:  $(envv LOADTEST_GROUP | grep . || echo 'Hydra loadtest')"
t=secrets/loadtest_zabbix_token
[[ -s "${t}" ]] && echo "  load test token: present ($(tr -d '\n' < "${t}" | wc -c) characters)" || echo "  load test token: EMPTY → hydra loadtest token"

echo "== 5. Safety check (read-only, changes nothing in Zabbix)"
timeout 120 "${hydra}" loadtest check 2>&1 | sed 's/^/  /'

echo "== done — send a photo of this screen"
