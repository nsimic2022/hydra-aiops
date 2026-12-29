#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check during the load test: why INCIDENTS stays empty and SYNC says
# DESC: "the portal does not answer". Shows the state of portal / Keep / HolmesGPT,
# DESC: memory, the AI queue, what arrived in ClickHouse and the last errors. Changes nothing.

set -uo pipefail
dir="$(dirname "$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")")"
cd "${dir}" || exit 1
dc() { docker compose --project-directory "${dir}" --env-file "${dir}/.env" "$@"; }

echo "== 1. Containers (state, restarts, killed for memory)"
for c in portal keep-api holmes vector clickhouse postgres ollama-cpu; do
  id="$(dc ps -q "${c}" 2>/dev/null)"
  [[ -n "${id}" ]] || { printf '  %-11s not running\n' "${c}"; continue; }
  docker inspect -f '  {{.Name}}  {{.State.Status}}  health={{if .State.Health}}{{.State.Health.Status}}{{end}}  restarts={{.RestartCount}}  oom={{.State.OOMKilled}}  since={{.State.StartedAt}}' "${id}" | sed 's|/hydra-aiops-||'
done

echo "== 2. CPU / memory now"
docker stats --no-stream --format '  {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' | grep -E 'portal|keep|holmes|vector|clickhouse|ollama|loadtest' | sed 's/hydra-aiops-//'

echo "== 3. AI queue"
timeout -k 3 15 "${dir}/hydra" ai </dev/null 2>&1 | head -12 | sed 's/^/  /'

echo "== 4. What reached Hydra in the last 30 minutes (ClickHouse)"
timeout -k 3 30 docker compose --project-directory "${dir}" --env-file "${dir}/.env" exec -T portal python3 -c "
import sys; sys.path.insert(0,'/app')
from core import _ch_query
q=lambda s: _ch_query(s+' FORMAT JSON', {}) or []
for r in q(\"SELECT if(host LIKE 'lt-%','test hosts','other hosts') AS who, status, count() AS n FROM hydra.alert_events WHERE received_at > now() - INTERVAL 30 MINUTE GROUP BY who, status ORDER BY who, status\"):
    print('  alerts  %-11s %-13s %s' % (r['who'], r['status'], r['n']))
for r in q(\"SELECT count() AS n, max(received_at) AS last FROM hydra.alert_events\"):
    print('  alerts total %s, last received %s' % (r['n'], r['last']))
for r in q(\"SELECT count() AS n FROM hydra.ai_reports WHERE created_at > now() - INTERVAL 30 MINUTE\"):
    print('  AI reports in 30 min: %s' % r['n'])
for r in q(\"SELECT count() AS n FROM hydra.logs WHERE host LIKE 'lt-%' AND timestamp > now() - INTERVAL 30 MINUTE\"):
    print('  test host log lines in 30 min: %s' % r['n'])
" </dev/null 2>&1 | tail -15 || echo "  ClickHouse query did not answer"

echo "== 5. Keep: last errors"
dc logs --no-color --since 30m keep-api 2>&1 | grep -iE 'error|exception|timed? ?out|refused|failed' | grep -viE 'E620' | tail -8 | cut -c1-220 | sed 's/^/  /'

echo "== 6. Portal: last lines"
dc logs --no-color --tail 12 portal 2>&1 | cut -c1-220 | sed 's/^/  /'

echo "== 7. Load test"
docker logs --tail 3 hydra-loadtest 2>&1 | sed 's/^/  /' || echo "  not running"

echo "== 8. Does the portal answer inside Docker? (last: it may hang)"
timeout -k 3 15 docker compose --project-directory "${dir}" --env-file "${dir}/.env" exec -T portal python3 -c "
import time,urllib.request
for p in ('/healthz','/api/status'):
    t=time.time()
    try: urllib.request.urlopen('http://127.0.0.1:8080'+p, timeout=10).read(); print('  %-12s ok %5.0f ms'%(p,(time.time()-t)*1000))
    except Exception as e: print('  %-12s FAIL %s'%(p,e))
" </dev/null 2>&1 || echo "  no answer within 15 s"

