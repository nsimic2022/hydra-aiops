#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check after Keep was removed: no Keep container, volume, image or database is
# DESC: left, the last archive exists, hydra-intake is healthy and receives alerts, and the
# DESC: webhook key is in place (names only, no values). Changes nothing.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
dc() { docker compose --env-file .env "$@"; }
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }

echo "== 1. Hydra version"
echo "  git: $(git log --oneline -1 2>/dev/null)"

echo "== 2. Keep containers, volume, images (expected: none)"
show() { if [[ -n "$2" ]]; then sed "s/^/  $1: /" <<< "$2"; else echo "  $1: none"; fi; }
show container "$(docker ps -a --format '{{.Names}}' | grep -i keep)"
show volume "$(docker volume ls --format '{{.Name}}' | grep -i keep)"
show image "$(docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -i keephq)"

echo "== 3. Keep database in PostgreSQL (expected: none)"
show database "$(dc exec -T postgres psql -tA -U postgres -c "SELECT datname FROM pg_database WHERE datname='keep'" 2>/dev/null | grep .)"

echo "== 4. Last archive of Keep (expected: one file)"
bdir="$(envv BACKUP_DIR)"; bdir="${bdir:-/var/backups/hydra}"
show archive "$(ls -la "${bdir}"/retired-keep-*.tar.gz 2>/dev/null)"

echo "== 5. Secrets (names only)"
for f in zabbix_webhook_key keep_zabbix_api_key pg_keep_password keep_nextauth_secret; do
  if [[ -s "secrets/${f}" ]]; then echo "  ${f}: present"; else echo "  ${f}: -"; fi
done

echo "== 6. hydra-intake"
docker ps --filter "name=intake" --format '  {{.Names}}  {{.Status}}'
dc exec -T intake python -c "import urllib.request,json; print('  ' + json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=5))))" 2>&1 | tail -n 1
echo "  last messages:"
dc logs --tail 8 --no-log-prefix intake 2>&1 | sed 's/^/    /'

echo "== 7. Settings"
echo "  AI_MIN_SEVERITY=$(envv AI_MIN_SEVERITY)  ZABBIX_SYNC_SEVERITY=$(envv ZABBIX_SYNC_SEVERITY)"
echo "== Done (nothing was changed)"
