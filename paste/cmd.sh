#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check of hydra-intake (receives the Zabbix alerts in place of Keep): is it
# DESC: running and healthy, its queue, its last messages, whether Traefik sends the Zabbix
# DESC: webhook to it, and whether Keep still gets anything. Changes nothing, shows no keys.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
dc() { docker compose --env-file .env "$@"; }

echo "== 1. Hydra version"
echo "  git: $(git log --oneline -1 2>/dev/null)"

echo "== 2. The intake container"
docker ps -a --filter "name=intake" --format '  {{.Names}}  {{.Status}}' | grep -v loadtest || echo "  not found — run: hydra update"

echo "== 3. Its queue (health)"
dc exec -T intake python -c "import urllib.request,json; print('  ' + json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=5))))" 2>&1 | tail -n 1

echo "== 4. Its last messages"
dc logs --tail 20 --no-log-prefix intake 2>&1 | sed 's/^/  /'

echo "== 5. Store: events and jobs on disk"
ls -la runtime/intake/ 2>/dev/null | sed 's/^/  /'

echo "== 6. Traefik: the Zabbix webhook goes to intake"
grep -nE 'service: intake|zabbix-webhook:' runtime/traefik/dynamic.yml config/traefik/dynamic.yml 2>/dev/null | head -n 6 | sed 's/^/  /'

echo "== 7. Keep: does it still receive alerts? (last 30 minutes of its log)"
n="$(dc logs --since 30m keep-api 2>&1 | grep -c 'alerts/event/zabbix' || true)"
echo "  webhook calls to Keep in the last 30 min: ${n:-0} (expected 0 now)"

echo "== 8. Portal: is intake in the status round?"
dc exec -T portal python -c "import urllib.request,json; s=json.load(urllib.request.urlopen('http://127.0.0.1:8080/api/status', timeout=10)); print('  intake:', (s.get('services') or {}).get('intake'))" 2>&1 | tail -n 1
echo "== Done (nothing was changed)"
