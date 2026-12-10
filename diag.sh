#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — brza dijagnostika toka logova i portala
# =============================================================================
#  Upotreba:   sudo ./diag.sh          (pošalje 60 test logova i proveri sve)
#              sudo ./diag.sh nolog    (samo provera, bez slanja logova)
#
#  Proverava redom: kontejnere → slanje syslog-a → ClickHouse → portal → Vector.
#  Ništa ne menja (samo čita), osim što pošalje test logove na port 514.
# =============================================================================
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1

G=$'\e[32m'; R=$'\e[1;32m'; B=$'\e[1m'; N=$'\e[0m'
[[ -t 1 ]] || { G=""; R=""; B=""; N=""; }
ok()   { printf '  %s+%s %s\n' "$G" "$N" "$*"; }
bad()  { printf '  %sx%s %s\n' "$R" "$N" "$*"; FAILS=$((FAILS + 1)); }
info() { printf '  %s\n' "$*"; }
step() { printf '\n%s== %s ==%s\n' "$B" "$*" "$N"; }
FAILS=0

[[ -f .env ]] || { echo ".env ne postoji — prvo sudo ./install.sh 1"; exit 1; }
CH_MODE="$(grep -E '^CLICKHOUSE_MODE=' .env | cut -d= -f2-)"
CH_HOST="$(grep -E '^CLICKHOUSE_HOST=' .env | cut -d= -f2-)"
CH_PORT="$(grep -E '^CLICKHOUSE_HTTP_PORT=' .env | cut -d= -f2-)"
RO_PW="$(cat secrets/ch_ro_password 2>/dev/null)"
dc() { docker compose --env-file .env "$@"; }

ch_query() {   # ch_query "SQL" → ispis rezultata
  if [[ "${CH_MODE}" == "local" ]]; then
    dc exec -T clickhouse clickhouse-client --user hydra_ro --password "${RO_PW}" --query "$1" 2>&1
  else
    curl -sS --max-time 15 -u "hydra_ro:${RO_PW}" --data-binary "$1" "http://${CH_HOST}:${CH_PORT:-8123}/" 2>&1
  fi
}

# -----------------------------------------------------------------------------
step "1. Kontejneri"
for svc in vector portal $([[ "${CH_MODE}" == "local" ]] && echo clickhouse); do
  st="$(dc ps --format '{{.State}} {{.Health}}' "$svc" 2>/dev/null | head -n 1)"
  if [[ "$st" == running* && "$st" != *unhealthy* ]]; then ok "$svc: $st"; else bad "$svc: ${st:-ne radi}"; fi
done

# -----------------------------------------------------------------------------
before="$(ch_query "SELECT count() FROM hydra.logs" | tr -dc '0-9')"
if [[ "${1:-}" != "nolog" ]]; then
  step "2. Šaljem 60 test logova na port 514 (oko 15 s)"
  if command -v logger >/dev/null 2>&1; then
    for i in $(seq 1 60); do
      logger -n 127.0.0.1 -P 514 -d -p local0.err "HYDRA DIAG $i: test poruka" 2>/dev/null
      sleep 0.25
    done
    ok "poslato 60 logova"
  else
    bad "nema komande logger (apt install bsdutils)"
  fi
  info "čekam 20 s da Vector upiše paket u ClickHouse…"
  sleep 20
fi

# -----------------------------------------------------------------------------
step "3. ClickHouse (hydra.logs)"
after="$(ch_query "SELECT count() FROM hydra.logs" | tr -dc '0-9')"
last_min="$(ch_query "SELECT count() FROM hydra.logs WHERE received_at > now() - INTERVAL 1 MINUTE" | tr -dc '0-9')"
last="$(ch_query "SELECT max(received_at) FROM hydra.logs")"
if [[ -z "$after" ]]; then
  bad "upit ne radi: $(ch_query 'SELECT 1' | head -n 2)"
else
  info "ukupno logova: ${after}  (pre testa: ${before:-?})  ·  u poslednjem minutu: ${last_min:-0}"
  info "poslednji primljen (UTC): ${last}"
  if [[ "${1:-}" != "nolog" ]]; then
    if [[ -n "$before" && "$after" -gt "$before" ]]; then ok "test logovi su stigli (+$((after - before)))"
    else bad "test logovi NISU stigli u ClickHouse"; fi
  fi
fi

# -----------------------------------------------------------------------------
step "4. Portal (/api/status)"
dc exec -T portal python -c '
import json, urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8080/api/status", timeout=10))
s = d.get("services", {}); m = d.get("metrics", {})
def show(k, label):
    v = s.get(k) or {}
    print(f"  {label:<11} {v.get(\"state\", \"?\"):<9} {v.get(\"detail\", \"\")}")
show("clickhouse", "clickhouse:")
show("devices", "syslog:")
show("vector", "vector:")
print(f"  logs/min:   {m.get(\"logs_per_min\")}")
print(f"  incidenti:  {len(d.get(\"incidents\") or [])}   starost podataka: {d.get(\"age_s\")} s")
' 2>&1 || bad "portal ne odgovara"

# -----------------------------------------------------------------------------
step "5. Vector — poslednje greške (bez upozorenja E620)"
errs="$(dc logs vector 2>&1 | grep -E 'ERROR|WARN' | grep -v E620 | tail -n 5)"
if [[ -z "$errs" ]]; then ok "nema grešaka"; else printf '%s\n' "$errs" | cut -c1-220 | sed 's/^/  /'; fi

# -----------------------------------------------------------------------------
step "Verzija"
info "git: $(git log --oneline -1 2>/dev/null)"
printf '\n'
if [[ "$FAILS" -eq 0 ]]; then printf '%sSve provere su prošle.%s\n' "$G" "$N"; else printf '%sNeuspešnih provera: %s%s\n' "$R" "$FAILS" "$N"; fi
