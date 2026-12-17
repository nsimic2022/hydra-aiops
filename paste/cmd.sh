#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Allow the Zabbix server to send alerts to Hydra (ZABBIX_SOURCE_CIDRS was empty).
# OPIS: Takes the IP from the Zabbix URL in .env (backup: .env.bak), restarts Traefik
# OPIS: (a few seconds), then runs hydra test links again.

set -e
url="$(grep -E '^ZABBIX_API_URL=' .env | tail -1 | cut -d= -f2-)"
ip="$(sed -nE 's#^https?://([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+).*#\1#p' <<< "${url}")"
[[ -n "${ip}" ]] || { echo "Cannot read an IP address from ZABBIX_API_URL=${url}"; exit 1; }
cur="$(grep -E '^ZABBIX_SOURCE_CIDRS=' .env | tail -1 | cut -d= -f2- || true)"
if [[ -n "${cur}" ]]; then
  echo "ZABBIX_SOURCE_CIDRS is already set: ${cur} — nothing to change"
else
  cp -p .env .env.bak
  if grep -qE '^ZABBIX_SOURCE_CIDRS=' .env; then
    sed -i "s|^ZABBIX_SOURCE_CIDRS=.*|ZABBIX_SOURCE_CIDRS=${ip}|" .env
  else
    printf 'ZABBIX_SOURCE_CIDRS=%s\n' "${ip}" >> .env
  fi
  echo "ZABBIX_SOURCE_CIDRS=${ip}  (backup: .env.bak)"
  docker compose --env-file .env up -d --no-deps traefik
fi
echo
"$HYDRA" test links
