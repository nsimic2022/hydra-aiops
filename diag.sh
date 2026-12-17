#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — dijagnostika celog sistema
# =============================================================================
#  Upotreba (iz foldera hydra-aiops):
#    sudo ./diag.sh          sve provere + test toka logova (pošalje 60 test logova)
#    sudo ./diag.sh quick    sve provere, bez slanja test logova
#    sudo ./diag.sh logs     samo test toka logova (syslog → Vector → ClickHouse → portal)
#    sudo ./diag.sh proba    dokaz "na oko": pošalje JEDAN log sa nasumičnom šifrom,
#                            prikaže ga iz ClickHouse baze i pita HolmesGPT da ga nađe
#
#  Ništa ne menja: samo čita stanje i (osim u "quick") pošalje test logove na port 514.
#  Lozinke i tokeni se NIKAD ne ispisuju.
#  Izveštaj se čuva i u diag/diag-<datum>-<vreme>.txt (folder diag/ nije u git-u).
# =============================================================================
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1

MODE="${1:-all}"
[[ "$MODE" == "nolog" ]] && MODE="quick"
case "$MODE" in all|quick|logs|proba) ;; *) echo "Upotreba: sudo ./diag.sh [quick|logs|proba]"; exit 2 ;; esac

if [[ "$(id -u)" -ne 0 ]]; then echo "Pokrenite sa sudo: sudo ./diag.sh"; exit 1; fi
[[ -f .env ]] || { echo ".env ne postoji — prvo: sudo ./install.sh 1"; exit 1; }

# --- izveštaj i u fajl (bez boja) ------------------------------------------------
mkdir -p diag && chmod 700 diag
REPORT="diag/diag-$(date +%Y%m%d-%H%M%S).txt"
exec > >(tee >(sed -u 's/\x1b\[[0-9;]*m//g' > "$REPORT")) 2>&1

# --- izgled (samo zelena; stanje po znaku + ! x) --------------------------------
if [[ -t 0 ]]; then G=$'\e[32m'; H=$'\e[1;32m'; N=$'\e[0m'; else G=""; H=""; N=""; fi
FAILS=0; WARNS=0
ok()   { printf '  %s+%s %s\n' "$G" "$N" "$*"; }
bad()  { printf '  %sx%s %s\n' "$H" "$N" "$*"; FAILS=$((FAILS + 1)); }
warn() { printf '  %s!%s %s\n' "$G" "$N" "$*"; WARNS=$((WARNS + 1)); }
info() { printf '    %s\n' "$*"; }
step() { printf '\n%s== %s ==%s\n' "$H" "$*" "$N"; }

env_get() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2-; }
dc() { docker compose --env-file .env "$@"; }
running() { [[ "$(dc ps --format '{{.State}}' "$1" 2>/dev/null | head -n 1)" == "running" ]]; }
has_module() { [[ ",$(env_get HYDRA_MODULES)," == *",$1,"* ]]; }
has_profile() { [[ ",$(env_get COMPOSE_PROFILES)," == *",$1,"* ]]; }
secret_set() { [[ -s "secrets/$1" && "$(head -c 7 "secrets/$1")" != "PENDING" ]]; }
num() { tr -dc '0-9' <<< "$1"; }

DOMAIN="$(env_get HYDRA_DOMAIN)"
CH_MODE="$(env_get CLICKHOUSE_MODE)"; CH_MODE="${CH_MODE:-external}"
CH_HOST="$(env_get CLICKHOUSE_HOST)"; CH_PORT="$(env_get CLICKHOUSE_HTTP_PORT)"
AI_MODE="$(env_get AI_MODE)"; AI_ENGINE="$(env_get AI_ENGINE)"
AI_URL="$(env_get AI_LLM_BASE_URL)"; AI_MODEL="$(env_get AI_LLM_MODEL)"
RO_PW="$(cat secrets/ch_ro_password 2>/dev/null)"; W_PW="$(cat secrets/ch_writer_password 2>/dev/null)"

# SQL nad ClickHouse-om (lokalni kontejner ili Storage server): ch_sql KORISNIK LOZINKA "SQL"
ch_sql() {
  if [[ "$CH_MODE" == "local" ]]; then
    dc exec -T clickhouse clickhouse-client --user "$1" --password "$2" --query "$3" 2>&1
  elif [[ -n "$CH_HOST" ]]; then
    curl -sS --noproxy '*' --max-time 15 -u "$1:$2" --data-binary "$3" "http://${CH_HOST}:${CH_PORT:-8123}/" 2>&1
  else
    echo "nije podešen"
  fi
}

# HTTPS kroz Traefik na ovom serveru (bez DNS-a): kod odgovora za https://<ime>.<domen><putanja>
web_code() {
  curl -sk --noproxy '*' -o /dev/null -w '%{http_code}' --max-time 10 \
    --resolve "$1.${DOMAIN}:443:127.0.0.1" "https://$1.${DOMAIN}${2:-/}" 2>/dev/null
}

printf '%sHydra AIOps — dijagnostika%s  (%s, režim: %s)\n' "$H" "$N" "$(date '+%Y-%m-%d %H:%M:%S')" "$MODE"

# =============================================================================
#  PROBA: jedan log sa nasumičnom šifrom → baza → HolmesGPT
#  Šifra se pravi tek sada, pa je niko (ni AI) ne može unapred znati:
#  ako se pojavi u bazi i u odgovoru AI-ja, log je zaista prošao ceo put.
# =============================================================================
if [[ "$MODE" == "proba" ]]; then
  CODE="PROBA-$(tr -dc 'A-Z0-9' < /dev/urandom | head -c 6)"
  step "1/3  Šaljem log sa šifrom ${CODE}"
  command -v logger >/dev/null 2>&1 || { bad "nema komande logger (sudo apt install bsdutils)"; exit 1; }
  logger -n 127.0.0.1 -P 514 -d -p local0.err -t hydra-proba \
    "${CODE} Interface GigabitEthernet0/12 changed state to down (Hydra proba)"
  info "poslato: $(date '+%H:%M:%S') na 127.0.0.1:514 (syslog, UDP)"

  step "2/3  Tražim ga u ClickHouse bazi (hydra.logs)"
  TZV="$(env_get TZ)"; TZV="${TZV:-UTC}"
  row=""
  for _ in $(seq 1 20); do
    sleep 3
    row="$(ch_sql hydra_ro "$RO_PW" "SELECT toTimeZone(timestamp, '${TZV}') AS vreme, host, source_ip, app, severity_name AS nivo, message AS poruka FROM hydra.logs WHERE message LIKE '%${CODE}%' ORDER BY received_at DESC LIMIT 1 FORMAT Vertical")"
    grep -q "$CODE" <<< "$row" && break
    row=""
    printf '.'
  done
  printf '\n'
  if [[ -n "$row" ]]; then
    ok "log je u bazi:"
    grep -vE '^Row |^$' <<< "$row" | sed 's/^/    /'
  else
    bad "log NIJE stigao u bazu za 60 s → sudo ./diag.sh logs"
    exit 1
  fi

  step "3/3  Pitam HolmesGPT (AI) da ga nađe"
  if ! running holmes || [[ -z "$AI_URL" ]]; then
    warn "HolmesGPT ili LLM nije podešen — preskačem"; exit 0
  fi
  info "pitanje: nađi log sa šifrom ${CODE} (lokalni model na CPU: 1–10 min)…"
  dc exec -T holmes python3 - "$CODE" <<'PY' 2>&1
import json, sys, urllib.request
code = sys.argv[1]
q = ("Pronađi u ClickHouse tabeli hydra.logs log čija poruka sadrži šifru %s. "
     "Pokreni upit: SELECT timestamp, host, app, message FROM hydra.logs "
     "WHERE message LIKE '%%%s%%' AND received_at > now() - INTERVAL 1 HOUR LIMIT 5 . "
     "Odgovori kratko na srpskom: vreme, host, app i ceo tekst poruke. "
     "Ako upit ne vrati nijedan red, napiši da ga nema." % (code, code))
hdr = {"Content-Type": "application/json"}
try:
    hdr["X-API-Key"] = open("/run/secrets/holmes_api_key").read().strip()
except OSError:
    pass
req = urllib.request.Request("http://127.0.0.1:5050/api/chat",
                             data=json.dumps({"ask": q}).encode(), headers=hdr)
try:
    d = json.load(urllib.request.urlopen(req, timeout=900))
except Exception as e:
    print("  x HolmesGPT greška: %s" % e); sys.exit(0)
calls = d.get("tool_calls") or []
answer = (d.get("analysis") or "").strip()
print("  alati koje je AI pozvao (%d):" % len(calls))
db_has = False
for c in calls:
    res = c.get("result")
    res = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
    # Traži se ceo početak poruke ("<šifra> Interface"), koji NE postoji u
    # pitanju — samo u stvarnom redu iz baze (rezultat može ponoviti i upit).
    hit = (code + " Interface") in (res or "")
    db_has = db_has or hit
    print("    - %s" % c.get("tool_name"))
    print("      upit:   %s" % " ".join((c.get("description") or "").split())[:400])
    print("      baza vratila šifru: %s" % ("DA" if hit else "NE"))
print("  odgovor AI-ja:")
for line in (answer or "(prazno)").splitlines():
    print("    " + line)
print("")
if not calls:
    print("  ! AI nije pozvao nijedan alat — nije ni pogledao bazu (pokušajte ponovo)")
elif db_has and "nema" not in answer.lower():
    print("  + AI je pročitao log iz baze (šifra je stigla iz upita, ne iz pitanja)")
elif db_has:
    print("  ! baza je AI-ju vratila log, ali ga je model pogrešno protumačio (mali model) — pokušajte ponovo")
else:
    print("  ! AI-jev upit nije vratio log (pogledajte 'upit' gore) — mali model ponekad napiše pogrešan SQL; pokušajte ponovo")
PY
  printf '\n%sŠifra %s je napravljena tek sada — ako je vidite gore u bazi i u odgovoru AI-ja,%s\n' "$H" "$CODE" "$N"
  printf '%sto je pravi podatak koji je prošao ceo put, a ne prikaz za demonstraciju.%s\n' "$H" "$N"
  exit 0
fi

# =============================================================================
if [[ "$MODE" != "logs" ]]; then
# =============================================================================

step "1. Sistem"
info "verzija Hydre:  $(git log --oneline -1 2>/dev/null || echo '?')"
info "domen:          ${DOMAIN}    IP: $(env_get HYDRA_SERVER_IP)"
info "Docker:         $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?')    Compose: $(docker compose version --short 2>/dev/null || echo '?')"
info "LLM:            ${AI_MODE:-external} / ${AI_ENGINE:-vllm}    ClickHouse: ${CH_MODE}"
info "moduli:         $(env_get HYDRA_MODULES)    profili: $(env_get COMPOSE_PROFILES)"
disk_free="$(df -P . | awk 'NR==2 {print int($4/1024/1024)}')"
mem_free="$(awk '/MemAvailable/ {print int($2/1024/1024)}' /proc/meminfo)"
if [[ "${disk_free:-0}" -lt 10 ]]; then bad "slobodno na disku: ${disk_free} GB (manje od 10 GB)"; else ok "slobodno na disku: ${disk_free} GB"; fi
if [[ "${mem_free:-0}" -lt 2 ]]; then warn "slobodna memorija: ${mem_free} GB"; else ok "slobodna memorija: ${mem_free} GB"; fi
# Tačno vreme je uslov da logovi važe kao dokaz (revizija, DORA/NBS): NTP mora da radi
if command -v timedatectl >/dev/null 2>&1; then
  ntp_sync="$(timedatectl show -p NTPSynchronized --value 2>/dev/null)"
  if [[ "$ntp_sync" == "yes" ]]; then ok "sat servera je sinhronizovan (NTP)"
  else warn "sat servera NIJE sinhronizovan (NTP) → timedatectl status; podesite interni NTP server"; fi
fi
if command -v chronyc >/dev/null 2>&1; then
  ntp_off="$(chronyc tracking 2>/dev/null | awk -F': *' '/^System time/ {split($2, a, " "); printf "%.0f", a[1] * 1000}')"
  if [[ -n "$ntp_off" ]]; then
    if [[ "${ntp_off#-}" -gt 50 ]]; then warn "odstupanje sata: ${ntp_off} ms (više od 50 ms)"; else ok "odstupanje sata: ${ntp_off} ms"; fi
  fi
fi
# Docker mreže ne smeju da se preklapaju sa firmskom mrežom (HYDRA_DOCKER_NET)
dnet="$(env_get HYDRA_DOCKER_NET)"
if [[ -z "$dnet" ]]; then
  warn "HYDRA_DOCKER_NET nije podešen → Docker koristi 172.17–172.31 (mašine u tim opsezima su nedostupne) → hydra update"
else
  net_bad=""
  for e in hydra_edge:0/26 hydra_internal:64/27 hydra_automation:96/27 hydra_data:128/27; do
    cur="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${e%%:*}" 2>/dev/null)"
    [[ -n "$cur" && "$cur" != "${dnet}.${e#*:}" ]] && net_bad+=" ${e%%:*}=${cur}"
  done
  d0="$(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}')"
  [[ -n "$d0" && "$d0" != "${dnet}.161/27" ]] && net_bad+=" docker0=${d0}"
  if [[ -n "$net_bad" ]]; then bad "Docker mreže nisu u ${dnet}.0/24:${net_bad} → hydra update"
  else ok "Docker mreže: ${dnet}.0/24"; fi
fi
if [[ "$(stat -c '%a' secrets 2>/dev/null)" == "700" ]]; then ok "secrets/: chmod 700"
else bad "secrets/: prava $(stat -c '%a' secrets 2>/dev/null) → sudo chmod 700 secrets && sudo chmod 644 secrets/*"; fi

# -----------------------------------------------------------------------------
step "2. Kontejneri"
while IFS='|' read -r svc state health code; do
  [[ -z "$svc" ]] && continue
  cid="$(dc ps -q "$svc" 2>/dev/null | head -n 1)"
  restarts="$(docker inspect --format '{{.RestartCount}}' "$cid" 2>/dev/null || echo 0)"
  if [[ "$svc" == "superset-init" || "$svc" == "st2makesecrets" || "$svc" == "keep-state-init" ]]; then
    if [[ "$state" == "exited" && "$code" == "0" ]]; then ok "$svc: završen (jednokratni, tako treba)"
    elif [[ "$state" == "exited" ]]; then bad "$svc: završen sa greškom (exit $code) → sudo docker compose logs $svc"
    else info "$svc: $state"; fi
    continue
  fi
  if [[ "$state" == "running" && ( -z "$health" || "$health" == "healthy" ) ]]; then
    if [[ "${restarts:-0}" -gt 3 ]]; then warn "$svc: radi, ali je restartovan ${restarts}×"; else ok "$svc: running${health:+ ($health)}"; fi
  elif [[ "$health" == "starting" ]]; then
    warn "$svc: pokreće se (sačekajte par minuta)"
  else
    bad "$svc: ${state}${health:+ ($health)} → sudo docker compose logs $svc --tail 40"
  fi
done < <(dc ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null | sort)

# -----------------------------------------------------------------------------
step "3. Web alati kroz Traefik (HTTPS na ovom serveru)"
check_route() {   # bez prijave očekujemo preusmerenje na prijavu (302/303/401)
  local c; c="$(web_code "$1" /)"
  case "$c" in
    302|303|401) ok "$1.${DOMAIN}: odgovara (traži prijavu, HTTP $c)" ;;
    200) ok "$1.${DOMAIN}: odgovara (HTTP 200)" ;;
    000|"") bad "$1.${DOMAIN}: nema odgovora → sudo docker compose logs traefik --tail 30" ;;
    *) bad "$1.${DOMAIN}: HTTP $c" ;;
  esac
}
if [[ -z "$DOMAIN" ]]; then
  bad "HYDRA_DOMAIN nije podešen u .env"
else
  code="$(web_code auth /api/health)"
  if [[ "$code" == "200" ]]; then ok "auth.${DOMAIN} (Authelia prijava): radi"
  else bad "auth.${DOMAIN}: HTTP ${code:-000} → sudo docker compose logs authelia --tail 30"; fi
  check_route portal; check_route keep; check_route superset
  if has_profile localnetbox; then check_route netbox; fi
  if has_module rundeck; then check_route rundeck; fi
  if has_module stackstorm; then check_route st2; fi
  info "(na drugim računarima: hosts fajl ili DNS za *.${DOMAIN} → $(env_get HYDRA_SERVER_IP))"
fi

# -----------------------------------------------------------------------------
step "4. Prijava (Authelia)"
if [[ -n "$(env_get LDAP_URL)" ]] && secret_set ldap_bind_password; then
  ok "prijava preko Active Directory-ja: $(env_get LDAP_URL)"
elif [[ -s runtime/authelia/users.yml && -s secrets/authelia_local_admin_password ]]; then
  ok "AD nije povezan → lokalni admin: korisnik '$(env_get HYDRA_ADMIN_USER)', lozinka: sudo cat secrets/authelia_local_admin_password"
else
  bad "AD nije povezan, a lokalni admin nalog ne postoji → sudo ./install.sh 1"
fi
if grep -q "forward-auth-session" config/traefik/dynamic.yml 2>/dev/null; then
  ok "Traefik proverava samo Hydra sesiju (StackStorm i API tokeni prolaze)"
else
  warn "stara veza Authelia/Traefik (StackStorm 401) → git pull && sudo docker compose restart authelia traefik"
fi
if dc logs authelia --since 15m 2>&1 | grep -q 'level=fatal'; then
  bad "Authelia: greška u konfiguraciji u poslednjih 15 min → sudo docker compose logs authelia --tail 30"
fi

# -----------------------------------------------------------------------------
if has_module stackstorm; then
  step "5. StackStorm"
  if running st2api && running st2auth; then
    # shellcheck disable=SC2016  # $(cat) se izvršava u kontejneru (lozinka sa stdin-a)
    code="$(dc exec -T st2api sh -c 'curl -s -o /dev/null -w "%{http_code}" -u "st2admin:$(cat)" -X POST http://st2auth:9100/tokens' \
            < secrets/st2_admin_password 2>/dev/null)"
    case "$code" in
      201) ok "st2admin prijava radi (lozinka: sudo cat secrets/st2_admin_password)" ;;
      401) bad "st2admin lozinka se ne slaže sa runtime/stackstorm/htpasswd → docs/RESAVANJE-PROBLEMA.md tačka 14" ;;
      *)   bad "st2auth ne odgovara (HTTP ${code:-000})" ;;
    esac
  else
    bad "st2api/st2auth ne rade"
  fi
fi

# -----------------------------------------------------------------------------
step "6. Superset"
if running superset; then
  code="$(dc exec -T superset curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8088/health 2>/dev/null)"
  if [[ "$code" == "200" ]]; then ok "Superset radi"; else bad "Superset /health: HTTP ${code:-000}"; fi
  n500="$(dc logs superset --since 30m 2>&1 | grep -c '" 500 ')"
  if [[ "${n500:-0}" -gt 0 ]]; then
    bad "Superset: ${n500} odgovora sa greškom 500 u poslednjih 30 min"
    dc logs superset --since 30m 2>&1 | grep -E '(Error|Exception):' | tail -n 2 | cut -c1-200 | sed 's/^/    /'
  else
    ok "Superset: nema grešaka 500 u poslednjih 30 min"
  fi
  if grep -q "register_superset_auth_view = False" config/superset/superset_config.py; then
    ok "Superset prijava preko Hydre (REMOTE_USER) podešena"
  else
    warn "stara Superset konfiguracija (500 na /login) → git pull && sudo docker compose restart superset"
  fi
else
  bad "Superset ne radi"
fi

# -----------------------------------------------------------------------------
step "7. Keep i Zabbix"
if running keep-api; then
  code="$(dc exec -T keep-api python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8080/", timeout=5).status)' 2>/dev/null | tr -dc 0-9)"
  if [[ "$code" == "200" ]]; then ok "keep-api radi"; else bad "keep-api ne odgovara → sudo docker compose logs keep-api --tail 40"; fi
  nwf="$(find runtime/keep/workflows -name '*.yaml' 2>/dev/null | wc -l)"
  if [[ "$nwf" -ge 2 ]]; then ok "Hydra workflow-i: ${nwf} (AI trijaža, arhiva alarma)"; else bad "Hydra workflow-i nedostaju → sudo ./install.sh 1"; fi
  if secret_set keep_zabbix_api_key; then ok "API ključ za Zabbix webhook postoji (prikazuje ga Opcija 4)"; else bad "nema keep_zabbix_api_key"; fi
else
  bad "keep-api ne radi"
fi
if [[ -n "$(env_get ZABBIX_API_URL)" ]]; then ok "Zabbix: $(env_get ZABBIX_API_URL)"; else warn "Zabbix nije podešen — alarmi ne stižu (Opcija 1, pa Opcija 4 za webhook)"; fi
if [[ -n "$(env_get SMTP_HOST)" ]]; then ok "SMTP: $(env_get SMTP_HOST):$(env_get SMTP_PORT)"; else warn "SMTP nije podešen — email se ne šalje"; fi

# -----------------------------------------------------------------------------
if has_profile localnetbox; then
  step "8. NetBox"
  st="$(dc ps --format '{{.Health}}' netbox 2>/dev/null | head -n 1)"
  if [[ "$st" == "healthy" ]]; then ok "NetBox radi"; else bad "NetBox: ${st:-ne radi} (prvi start traje 5–10 min)"; fi
  if secret_set netbox_ro_token; then ok "NetBox token za HolmesGPT je unet"; else warn "NetBox token za HolmesGPT nije unet → sudo ./install.sh 4"; fi
fi

# -----------------------------------------------------------------------------
step "9. HolmesGPT i LLM (${AI_ENGINE:-vllm}, ${AI_MODE:-external})"
if running holmes; then
  if dc exec -T holmes python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:5050/healthz", timeout=5)' >/dev/null 2>&1; then
    ok "HolmesGPT radi"
    # Zahtev BEZ ključa mora biti odbijen (401) — inače svaki kontejner u mreži može da ga koristi
    auth_code="$(dc exec -T holmes python3 -c '
import urllib.request, urllib.error
r = urllib.request.Request("http://127.0.0.1:5050/api/chat", data=b"{}", headers={"Content-Type": "application/json"})
try:
    urllib.request.urlopen(r, timeout=10); print(200)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print(0)' 2>/dev/null | tr -dc '0-9')"
    case "${auth_code}" in
      401|403) ok "HolmesGPT API traži ključ (holmes_api_key)" ;;
      0|"")    warn "Ne mogu da proverim zaštitu HolmesGPT API-ja" ;;
      *)       warn "HolmesGPT API ne traži ključ (odgovor ${auth_code}) — ova verzija možda ne podržava HOLMES_API_KEY; posle hydra update: hydra restart holmes" ;;
    esac
  else
    bad "HolmesGPT ne odgovara → sudo docker compose logs holmes --tail 40"
  fi
  if [[ -z "$AI_URL" ]]; then
    warn "LLM nije podešen — AI analiza ne radi (Opcija 1)"
  else
    models="$(dc exec -T holmes python3 -c '
import sys, urllib.request
req = urllib.request.Request(sys.argv[1] + "/models")
try:
    key = open("/run/secrets/llm_api_key").read().strip()
except OSError:
    key = ""
if key:
    req.add_header("Authorization", "Bearer " + key)
print(urllib.request.urlopen(req, timeout=10).read().decode())
' "$AI_URL" 2>/dev/null)"
    if [[ -n "$models" ]]; then
      ok "LLM odgovara: ${AI_URL}"
      if grep -qF "\"${AI_MODEL}\"" <<< "$models"; then ok "model ${AI_MODEL} je učitan"; else bad "model ${AI_MODEL} NIJE među modelima LLM servera"; fi
      info "(potpun test pozivanja alata: sudo ./install.sh 3)"
    else
      bad "LLM ne odgovara: ${AI_URL} (lokalni model se učitava do 15 min)"
    fi
  fi
else
  bad "HolmesGPT ne radi"
fi

# -----------------------------------------------------------------------------
step "10. ClickHouse"
if [[ "$CH_MODE" != "local" && -z "$CH_HOST" ]]; then
  warn "ClickHouse nije podešen — logovi čekaju u Vector baferu (Opcija 1)"
else
  r="$(ch_sql hydra_ro "$RO_PW" "SELECT 1")"
  if [[ "$(num "$r")" == "1" ]]; then ok "hydra_ro (čitanje) radi"; else bad "hydra_ro ne radi: $(head -c 160 <<< "$r")"; fi
  r="$(ch_sql hydra_writer "$W_PW" "SELECT 1")"
  if [[ "$(num "$r")" == "1" ]]; then ok "hydra_writer (upis, Vector) radi"; else bad "hydra_writer ne radi: $(head -c 160 <<< "$r")"; fi
  for t in logs alert_events ai_reports; do
    n="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.$t")")"
    if [[ -n "$n" ]]; then info "hydra.$t: $n redova"; else bad "tabela hydra.$t ne postoji → sudo ./install.sh 1 (lokalni) / clickhouse_init.sql (Storage)"; fi
  done
  zs="$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM system.columns WHERE database = 'hydra' AND ((table = 'alert_events' AND name = 'zabbix_severity') OR (table = 'ai_reports' AND name = 'ai_tool_calls') OR (table = 'log_sources' AND name = 'host'))")"
  if [[ "$(num "$zs")" == "3" ]]; then ok "šema je ažurna"
  else warn "šema nije ažurna → hydra update (lokalni ClickHouse) / clickhouse_init.sql (Storage)"; fi

  # Najmanja prava: Vector sme samo da UPISUJE, čitalac (portal, AI) samo da ČITA
  wg="$(ch_sql hydra_writer "$W_PW" "SHOW GRANTS")"
  if grep -qE '^GRANT ' <<< "$wg"; then
    if grep -qE 'ALL|ALTER|DELETE|UPDATE|DROP|TRUNCATE|SELECT' <<< "$wg"; then
      bad "hydra_writer ima više prava od upisa: $(grep -oE 'GRANT [A-Z, ]+' <<< "$wg" | sort -u | tr '\n' ';' | head -c 160)"
    else ok "hydra_writer ima samo INSERT (ne može da briše ni menja logove)"; fi
  fi
  rg="$(ch_sql hydra_ro "$RO_PW" "SHOW GRANTS")"
  if grep -qE '^GRANT ' <<< "$rg"; then
    if grep -qE 'ALL|ALTER|DELETE|UPDATE|DROP|TRUNCATE|INSERT' <<< "$rg"; then
      bad "hydra_ro ima više prava od čitanja: $(grep -oE 'GRANT [A-Z, ]+' <<< "$rg" | sort -u | tr '\n' ';' | head -c 160)"
    else ok "hydra_ro ima samo SELECT"; fi
  fi

  # Uređaji sa pogrešnim satom: vreme u logu vs vreme prijema (poslednji sat)
  skew="$(ch_sql hydra_ro "$RO_PW" "SELECT host, round(median(dateDiff('second', timestamp, received_at))) AS s FROM hydra.logs WHERE received_at > now() - INTERVAL 1 HOUR GROUP BY host HAVING abs(s) > 60 ORDER BY abs(s) DESC LIMIT 5 FORMAT TSV")"
  if [[ -z "$skew" ]]; then ok "satovi uređaja koji šalju logove: odstupanje do 60 s"
  elif grep -qiE 'exception|error' <<< "$skew"; then warn "provera satova uređaja nije uspela: $(head -c 120 <<< "$skew")"
  else
    warn "uređaji čije vreme u logu odstupa više od 60 s (pogrešan sat ili vremenska zona):"
    while IFS=$'\t' read -r h sec; do [[ -n "$h" ]] && info "  $h: ${sec} s"; done <<< "$skew"
  fi

  # Utihnuli izvori: redovno su slali logove (bar 6 od 24 sata), a sada ćute
  silent_min="$(env_get SILENT_LOG_MINUTES)"; silent_min="${silent_min:-60}"
  if [[ "$silent_min" != "0" ]]; then
    sil="$(ch_sql hydra_ro "$RO_PW" "SELECT host, dateDiff('minute', max(minute), now()) AS m FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY host HAVING uniqExact(toStartOfHour(minute)) >= 6 AND m >= ${silent_min} ORDER BY m DESC LIMIT 10 FORMAT TSV")"
    if [[ -z "$sil" ]]; then ok "nema utihnulih izvora logova (prag ${silent_min} min)"
    elif grep -qiE 'exception|error' <<< "$sil"; then warn "provera utihnulih izvora nije uspela (tabela log_sources?) → hydra update"
    else
      warn "izvori koji su redovno slali logove, a sada ćute (≥ ${silent_min} min):"
      while IFS=$'\t' read -r h m; do [[ -n "$h" ]] && info "  $h: ${m} min"; done <<< "$sil"
    fi
  fi
fi

fi   # MODE != logs

# =============================================================================
if [[ "$MODE" != "quick" ]]; then
# =============================================================================
step "11. Test toka logova: syslog → Vector → ClickHouse"
before="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.logs")")"
if running vector; then
  target="clickhouse"; [[ "$CH_MODE" != "local" ]] && target="${CH_HOST:-127.0.0.1}"
  if dc exec -T vector bash -c "exec 3<>/dev/tcp/${target}/${CH_PORT:-8123}" >/dev/null 2>&1; then
    ok "Vector vidi ClickHouse (${target}:${CH_PORT:-8123})"
  else
    bad "Vector NE vidi ClickHouse (${target}:${CH_PORT:-8123})"
  fi
else
  bad "Vector ne radi"
fi
if command -v logger >/dev/null 2>&1; then
  info "šaljem 60 test logova na 127.0.0.1:514 (oko 15 s)…"
  for i in $(seq 1 60); do
    logger -n 127.0.0.1 -P 514 -d -p local0.err "HYDRA DIAG $i: test poruka" 2>/dev/null
    sleep 0.25
  done
  info "čekam 20 s da Vector upiše paket…"
  sleep 20
  after="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.logs")")"
  if [[ -n "$before" && -n "$after" && "$after" -gt "$before" ]]; then
    ok "test logovi su stigli u ClickHouse (+$((after - before)))"
  else
    bad "test logovi NISU stigli u ClickHouse (pre: ${before:-?}, posle: ${after:-?})"
  fi
else
  bad "nema komande logger (sudo apt install bsdutils)"
fi
errs="$(dc logs vector --since 10m 2>&1 | grep -E 'ERROR|WARN' | grep -v E620 | tail -n 3)"
if [[ -n "$errs" ]]; then warn "Vector — poslednje greške (10 min):"; printf '%s\n' "$errs" | cut -c1-200 | sed 's/^/    /'; fi
fi

# =============================================================================
step "12. Portal (šta portal vidi)"
# =============================================================================
if running portal; then
  dc exec -T portal python -c '
import json, urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8080/api/status", timeout=10))
s = d.get("services", {}); m = d.get("metrics", {})
for key in ("clickhouse", "devices", "vector", "keep", "holmes", "vllm", "zabbix", "email"):
    v = s.get(key)
    if v:
        print("    %-11s %-9s %s" % (key, v.get("state", "?"), v.get("detail", "")))
print("    logs/min:   %s    incidenti: %s    podaci stari: %s s" % (
    m.get("logs_per_min"), len(d.get("incidents") or []), d.get("age_s")))
' 2>&1 || bad "portal ne odgovara"
else
  bad "portal ne radi"
fi

# =============================================================================
if [[ "$MODE" != "logs" ]]; then
  step "13. Greške u logovima kontejnera (poslednjih 15 min)"
  # Poznate bezopasne poruke koje se ne broje kao greška:
  #  - Vector E620 (upozorenje VRL kompajlera)
  #  - Keep "Unsupported authentication scheme: Bearer": Keep UI uvek šalje prazan
  #    Bearer; Keep to zabeleži kao ERROR, pa prijavi korisnika preko Authelia
  #    zaglavlja (remote-user) — zahtev uspe.
  KNOWN_NOISE='E620|Unsupported authentication scheme: Bearer'
  any=0
  for svc in $(dc ps --services 2>/dev/null); do
    lines="$(dc logs --no-log-prefix "$svc" --since 15m 2>&1 \
             | grep -E 'ERROR|Traceback|level=error|level=fatal|FATAL|"levelname": "(ERROR|CRITICAL)"' \
             | grep -vE "$KNOWN_NOISE")"
    n="$(grep -c . <<< "$lines")"
    if [[ -n "$lines" && "${n:-0}" -gt 0 ]]; then
      warn "$svc: $n redova sa greškom → sudo docker compose logs $svc --since 15m"
      # Najčešće različite poruke (bez vremena i ID-jeva), najviše 2
      sed -E 's/"asctime": "[^"]*"//; s/time="[^"]*"//; s/[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9:.,]+Z?//g; s/[0-9a-f]{8,}/…/g' <<< "$lines" \
        | grep -oE '("message": "[^"]{0,160}|msg="[^"]{0,160}|[A-Za-z]*(Error|Exception): .{0,140}|ERROR[^"}]{10,150})' \
        | sort | uniq -c | sort -rn | head -n 2 | sed -E 's/^ *([0-9]+) /    ×\1  /'
      any=1
    fi
  done
  if [[ "$any" -eq 0 ]]; then ok "nema grešaka"; fi
fi

# =============================================================================
printf '\n'
if [[ "$FAILS" -eq 0 ]]; then
  printf '%sGotovo: sve provere su prošle%s (upozorenja: %s)\n' "$H" "$N" "$WARNS"
else
  printf '%sGotovo: neuspešnih provera %s%s (upozorenja: %s)\n' "$H" "$FAILS" "$N" "$WARNS"
fi
printf 'Izveštaj: %s    ·    Rešenja: docs/RESAVANJE-PROBLEMA.md\n' "$REPORT"
