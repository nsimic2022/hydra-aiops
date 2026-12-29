#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check: why the Zammad page does not open. Shows whether the module is chosen,
# DESC: the state of every Zammad container and its last log lines, memory and the search
# DESC: setting, the DNS name, the Traefik route and what the page answers (inside Docker and
# DESC: through Traefik). Never shows a password. Changes nothing.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }
dc() { timeout -k 5 60 docker compose "$@" </dev/null; }
domain="$(envv HYDRA_DOMAIN)"
host="zammad.${domain}"

echo "== 1. Module chosen?"
echo "  HYDRA_MODULES=$(envv HYDRA_MODULES)"
echo "  COMPOSE_PROFILES=$(envv COMPOSE_PROFILES)"
echo "  git: $(git log --oneline -1 2>/dev/null)"

echo "== 2. Memory and search setting"
free -h | sed -n 1,2p | sed 's/^/  /'
echo "  vm.max_map_count=$(sysctl -n vm.max_map_count 2>/dev/null) (Zammad's search needs 262144)"

echo "== 3. Zammad containers"
dc ps -a --format '  {{.Service}}  {{.State}}  {{.Status}}' 2>/dev/null | grep -E 'zammad' || echo "  none — the module did not start (see 1.)"

echo "== 4. Last log lines of each part"
for s in zammad-init zammad-hydra-setup zammad-railsserver zammad-nginx zammad-elasticsearch; do
  echo "  --- ${s}"
  dc logs --no-color --tail 12 "${s}" 2>/dev/null | cut -c1-220 | sed 's/^/  /' || true
done

echo "== 5. DNS: ${host}"
getent hosts "${host}" | sed 's/^/  /' || echo "  ${host} is not in DNS / hosts (add it like portal.${domain})"
echo "  portal.${domain}: $(getent hosts "portal.${domain}" | awk '{print $1}')"

echo "== 6. Traefik and Authelia know Zammad?"
echo "  Traefik HYDRA_MODULES=$(dc exec -T traefik printenv HYDRA_MODULES 2>/dev/null || echo '?')"
grep -c "zammad" config/authelia/configuration.yml 2>/dev/null | sed 's/^/  Authelia rule lines with zammad: /'

echo "== 7. The page"
echo "  inside Docker (portal → zammad-nginx:8080): $(dc exec -T portal python3 -c "
import urllib.request
try:
    r = urllib.request.urlopen('http://zammad-nginx:8080/', timeout=10); print('HTTP', r.status)
except Exception as e:
    print(type(e).__name__, str(e)[:120])" 2>/dev/null)"
echo "  through Traefik (https://${host}): $(curl -sk -o /dev/null -w 'HTTP %{http_code} → %{redirect_url}' --max-time 15 \
  --resolve "${host}:443:127.0.0.1" "https://${host}/" 2>&1)"
echo "  (302 to auth.${domain} = fine: sign in to Hydra first)"
