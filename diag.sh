#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — diagnostics of the whole system
# =============================================================================
#  Usage (from the hydra-aiops folder, or hydra diag from anywhere):
#    sudo ./diag.sh          all checks + log flow test (sends 60 test logs)
#    sudo ./diag.sh quick    all checks, without sending test logs
#    sudo ./diag.sh logs     only the log flow test (syslog → Vector → ClickHouse → portal)
#    sudo ./diag.sh proba    proof "by eye": sends ONE log with a random code,
#                            shows it from the ClickHouse database and asks HolmesGPT to find it
#
#  Changes nothing: it only reads the state and (except in "quick") sends test logs to port 514.
#  Passwords and tokens are NEVER printed.
#  The report is also saved in diag/diag-<date>-<time>.txt (the diag/ folder is not in git).
# =============================================================================
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1

MODE="${1:-all}"
[[ "$MODE" == "nolog" ]] && MODE="quick"
case "$MODE" in all|quick|logs|proba) ;; *) echo "Usage: sudo ./diag.sh [quick|logs|proba]"; exit 2 ;; esac

if [[ "$(id -u)" -ne 0 ]]; then echo "Run with sudo: sudo ./diag.sh"; exit 1; fi
[[ -f .env ]] || { echo ".env does not exist — first: sudo ./install.sh 1"; exit 1; }

# --- report also into a file (without colors) ------------------------------------
mkdir -p diag && chmod 700 diag
REPORT="diag/diag-$(date +%Y%m%d-%H%M%S).txt"
exec > >(tee >(sed -u 's/\x1b\[[0-9;]*m//g' > "$REPORT")) 2>&1

# --- look (green only; state shown by the sign + ! x) -------------------------------
if [[ -t 0 ]]; then G=$'\e[32m'; H=$'\e[1;32m'; N=$'\e[0m'; else G=""; H=""; N=""; fi
FAILS=0; WARNS=0
ok()   { printf '  %s+%s %s\n' "$G" "$N" "$*"; }
bad()  { printf '  %sx%s %s\n' "$H" "$N" "$*"; FAILS=$((FAILS + 1)); }
warn() { printf '  %s!%s %s\n' "$G" "$N" "$*"; WARNS=$((WARNS + 1)); }
info() { printf '    %s\n' "$*"; }
step() { printf '\n%s== %s ==%s\n' "$H" "$*" "$N"; }

# shellcheck source=lib/common.sh
. "$(dirname "$(readlink -f "$0")")/lib/common.sh"
env_get() { hydra_env .env "$1"; }
dc() { docker compose --env-file .env "$@"; }
running() { [[ "$(dc ps --format '{{.State}}' "$1" 2>/dev/null | head -n 1)" == "running" ]]; }
has_module() { hydra_in_list "$(env_get HYDRA_MODULES)" "$1"; }
has_profile() { hydra_in_list "$(env_get COMPOSE_PROFILES)" "$1"; }
secret_set() { [[ -s "secrets/$1" && "$(head -c 7 "secrets/$1")" != "PENDING" ]]; }
num() { tr -dc '0-9' <<< "$1"; }

DOMAIN="$(env_get HYDRA_DOMAIN)"
CH_MODE="$(env_get CLICKHOUSE_MODE)"; CH_MODE="${CH_MODE:-external}"
CH_HOST="$(env_get CLICKHOUSE_HOST)"; CH_PORT="$(env_get CLICKHOUSE_HTTP_PORT)"
AI_MODE="$(env_get AI_MODE)"; AI_ENGINE="$(env_get AI_ENGINE)"
AI_URL="$(env_get AI_LLM_BASE_URL)"; AI_MODEL="$(env_get AI_LLM_MODEL)"
RO_PW="$(cat secrets/ch_ro_password 2>/dev/null)"; W_PW="$(cat secrets/ch_writer_password 2>/dev/null)"

# SQL on ClickHouse (local container or Storage server): ch_sql USER PASSWORD "SQL"
ch_sql() { hydra_ch_sql show "$PWD" "$1" "$2" "$3"; }

# HTTPS through Traefik on this server (no DNS needed): response code for https://<name>.<domain><path>
web_code() {
  curl -sk --noproxy '*' -o /dev/null -w '%{http_code}' --max-time 10 \
    --resolve "$1.${DOMAIN}:443:127.0.0.1" "https://$1.${DOMAIN}${2:-/}" 2>/dev/null
}

printf '%sHydra AIOps — diagnostics%s  (%s, mode: %s)\n' "$H" "$N" "$(date '+%Y-%m-%d %H:%M:%S')" "$MODE"

# =============================================================================
#  PROBE: one log with a random code → database → HolmesGPT
#  The code is created only now, so nobody (not even the AI) can know it in advance:
#  if it appears in the database and in the AI's answer, the log really went the whole way.
# =============================================================================
if [[ "$MODE" == "proba" ]]; then
  CODE="PROBA-$(tr -dc 'A-Z0-9' < /dev/urandom | head -c 6)"
  step "1/3  Sending a log with code ${CODE}"
  command -v logger >/dev/null 2>&1 || { bad "no logger command (sudo apt install bsdutils)"; exit 1; }
  logger -n 127.0.0.1 -P 514 -d -p local0.err -t hydra-proba \
    "${CODE} Interface GigabitEthernet0/12 changed state to down (Hydra test)"
  info "sent: $(date '+%H:%M:%S') to 127.0.0.1:514 (syslog, UDP)"

  step "2/3  Looking for it in ClickHouse (hydra.logs)"
  TZV="$(env_get TZ)"; TZV="${TZV:-UTC}"
  row=""
  for _ in $(seq 1 20); do
    sleep 3
    row="$(ch_sql hydra_ro "$RO_PW" "SELECT toTimeZone(timestamp, '${TZV}') AS time, host, source_ip, app, severity_name AS level, message FROM hydra.logs WHERE message LIKE '%${CODE}%' ORDER BY received_at DESC LIMIT 1 FORMAT Vertical")"
    grep -q "$CODE" <<< "$row" && break
    row=""
    printf '.'
  done
  printf '\n'
  if [[ -n "$row" ]]; then
    ok "the log is in the database:"
    grep -vE '^Row |^$' <<< "$row" | sed 's/^/    /'
  else
    bad "the log did NOT reach the database within 60 s → sudo ./diag.sh logs"
    exit 1
  fi

  step "3/3  Asking HolmesGPT (AI) to find it"
  if ! running holmes || ! running portal || [[ -z "$AI_URL" ]]; then
    warn "HolmesGPT or the LLM is not configured — skipping"; exit 0
  fi
  info "question: find the log with code ${CODE} (local CPU model: 1–10 min)…"
  # Through the portal (same queue as chat/alerts, visible in "hydra ai"). Ctrl+C: the
  # signal does not reach the container, so the question is killed there explicitly.
  # shellcheck disable=SC2329  # called by the trap
  ai_cancel() {
    trap - INT TERM
    dc exec -T portal python3 -c 'import os,signal
tag = "hydra-ai-" + "diagcheck"
for p in os.listdir("/proc"):
    try:
        if p.isdigit() and tag.encode() in open("/proc/%s/cmdline" % p, "rb").read():
            os.kill(int(p), signal.SIGTERM)
    except OSError:
        pass' >/dev/null 2>&1 || true
    printf '\n  AI question stopped.\n'; exit 130
  }
  trap ai_cancel INT TERM
  dc exec -T portal python3 -u - hydra-ai-diagcheck "$CODE" <<'PY' 2>&1
import json, sys, urllib.error, urllib.request
code = sys.argv[2]
q = ("Find in the ClickHouse table hydra.logs the log whose message contains the code %s. "
     "Run the query: SELECT timestamp, host, app, message FROM hydra.logs "
     "WHERE message LIKE '%%%s%%' AND received_at > now() - INTERVAL 1 HOUR LIMIT 5 . "
     "Answer briefly in English: time, host, app and the full message text. "
     "If the query returns no rows, say NOT FOUND." % (code, code))
hdr = {"Content-Type": "application/json"}
try:
    hdr["X-API-Key"] = open("/run/secrets/holmes_api_key").read().strip()
except OSError:
    pass
req = urllib.request.Request("http://127.0.0.1:8080/internal/ask",
                             data=json.dumps({"ask": q, "hydra_kind": "test"}).encode(), headers=hdr)
try:
    d = json.load(urllib.request.urlopen(req, timeout=7200))
except urllib.error.HTTPError as e:
    try:
        msg = json.load(e).get("error")
    except ValueError:
        msg = "HTTP %d" % e.code
    print("  x HolmesGPT: %s" % msg); sys.exit(0)
except Exception as e:
    print("  x HolmesGPT error: %s" % e); sys.exit(0)
calls = d.get("tool_calls") or []
answer = (d.get("analysis") or "").strip()
print("  tools the AI called (%d):" % len(calls))
db_has = False
for c in calls:
    res = c.get("result")
    res = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
    # The whole start of the message ("<code> Interface") is searched for, which does NOT exist in
    # the question — only in the real line from the database (the result may repeat the query).
    hit = (code + " Interface") in (res or "")
    db_has = db_has or hit
    print("    - %s" % c.get("tool_name"))
    print("      query:  %s" % " ".join((c.get("description") or "").split())[:400])
    print("      database returned the code: %s" % ("YES" if hit else "NO"))
print("  AI answer:")
for line in (answer or "(empty)").splitlines():
    print("    " + line)
print("")
if not calls:
    print("  ! the AI called no tools — it never looked at the database (try again)")
elif db_has and "not found" not in answer.lower():
    print("  + the AI read the log from the database (the code came from the query, not from the question)")
elif db_has:
    print("  ! the database returned the log, but the model misread it (small model) — try again")
else:
    print("  ! the AI's query did not return the log (see 'query' above) — a small model sometimes writes wrong SQL; try again")
PY
  trap - INT TERM
  printf '\n%sCode %s was created just now — if you see it above in the database and in the AI answer,%s\n' "$H" "$CODE" "$N"
  printf '%sit is real data that went the whole way, not a demo.%s\n' "$H" "$N"
  exit 0
fi

# =============================================================================
if [[ "$MODE" != "logs" ]]; then
# =============================================================================

step "1. System"
info "Hydra version:  $(git log --oneline -1 2>/dev/null || echo '?')"
info "domain:         ${DOMAIN}    IP: $(env_get HYDRA_SERVER_IP)"
info "Docker:         $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?')    Compose: $(docker compose version --short 2>/dev/null || echo '?')"
info "LLM:            ${AI_MODE:-external} / ${AI_ENGINE:-vllm}    ClickHouse: ${CH_MODE}"
info "modules:        $(env_get HYDRA_MODULES)    profiles: $(env_get COMPOSE_PROFILES)"
disk_free="$(df -P . | awk 'NR==2 {print int($4/1024/1024)}')"
mem_free="$(awk '/MemAvailable/ {print int($2/1024/1024)}' /proc/meminfo)"
if [[ "${disk_free:-0}" -lt 10 ]]; then bad "free disk: ${disk_free} GB (less than 10 GB)"; else ok "free disk: ${disk_free} GB"; fi
if [[ "${mem_free:-0}" -lt 2 ]]; then warn "free memory: ${mem_free} GB"; else ok "free memory: ${mem_free} GB"; fi
# Correct time is a condition for logs to count as evidence (audit, DORA): NTP must work
if command -v timedatectl >/dev/null 2>&1; then
  ntp_sync="$(timedatectl show -p NTPSynchronized --value 2>/dev/null)"
  if [[ "$ntp_sync" == "yes" ]]; then ok "server clock is synchronized (NTP)"
  else warn "server clock is NOT synchronized (NTP) → timedatectl status; configure the internal NTP server"; fi
fi
if command -v chronyc >/dev/null 2>&1; then
  ntp_off="$(chronyc tracking 2>/dev/null | awk -F': *' '/^System time/ {split($2, a, " "); printf "%.0f", a[1] * 1000}')"
  if [[ -n "$ntp_off" ]]; then
    if [[ "${ntp_off#-}" -gt 50 ]]; then warn "clock offset: ${ntp_off} ms (more than 50 ms)"; else ok "clock offset: ${ntp_off} ms"; fi
  fi
fi
# Docker networks must not overlap with the company network (HYDRA_DOCKER_NET)
dnet="$(env_get HYDRA_DOCKER_NET)"
if [[ -z "$dnet" ]]; then
  warn "HYDRA_DOCKER_NET is not set → Docker uses 172.17–172.31 (hosts in those ranges are unreachable) → hydra update"
else
  net_bad=""
  for e in hydra_edge:0/27 hydra_jobs:32/28 hydra_rundeck:48/28 hydra_internal:64/27 hydra_automation:96/27 hydra_data:128/27; do
    cur="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${e%%:*}" 2>/dev/null)"
    [[ -n "$cur" && "$cur" != "${dnet}.${e#*:}" ]] && net_bad+=" ${e%%:*}=${cur}"
  done
  d0="$(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}')"
  [[ -n "$d0" && "$d0" != "${dnet}.161/27" ]] && net_bad+=" docker0=${d0}"
  if [[ -n "$net_bad" ]]; then bad "Docker networks are not in ${dnet}.0/24:${net_bad} → hydra update"
  else ok "Docker networks: ${dnet}.0/24"; fi
fi
# Unencrypted links to other servers (passwords, API keys and incident data on the network)
plain=""
[[ "$(env_get AI_MODE)" != "local" && "$(env_get AI_LLM_BASE_URL)" == http://* ]] && plain+=" AI server ($(env_get AI_LLM_BASE_URL))"
[[ "$(env_get ZABBIX_API_URL)" == http://* ]] && plain+=" Zabbix ($(env_get ZABBIX_API_URL))"
[[ "$(env_get CLICKHOUSE_MODE)" == "external" && -n "$CH_HOST" && "$(env_get CLICKHOUSE_SECURE)" != "true" ]] && plain+=" Storage/ClickHouse (CLICKHOUSE_SECURE=false)"
[[ "$(env_get NETBOX_MODE)" == "external" && "$(env_get NETBOX_URL)" == http://* ]] && plain+=" NetBox ($(env_get NETBOX_URL))"
if [[ -n "$plain" ]]; then warn "not encrypted (http):${plain} → use https in production (CA into certs/trusted/)"
else ok "links to other servers are encrypted (or local)"; fi
if [[ "$(stat -c '%a' secrets 2>/dev/null)" == "700" ]]; then ok "secrets/: chmod 700"
else bad "secrets/: permissions $(stat -c '%a' secrets 2>/dev/null) → sudo chmod 700 secrets && sudo chmod 644 secrets/*"; fi

# -----------------------------------------------------------------------------
step "2. Containers"
while IFS='|' read -r svc state health code; do
  [[ -z "$svc" ]] && continue
  cid="$(dc ps -q "$svc" 2>/dev/null | head -n 1)"
  restarts="$(docker inspect --format '{{.RestartCount}}' "$cid" 2>/dev/null || echo 0)"
  if [[ "$(docker inspect --format '{{.State.OOMKilled}}' "$cid" 2>/dev/null)" == "true" ]]; then
    warn "$svc: was stopped for using too much memory (memory limit) → raise MEM_$(printf '%s' "$svc" | tr 'a-z-' 'A-Z_') in .env, then hydra update"
  fi
  if [[ "$svc" == "superset-init" || "$svc" == "st2makesecrets" || "$svc" == "keep-state-init" ]]; then
    if [[ "$state" == "exited" && "$code" == "0" ]]; then ok "$svc: finished (one-shot, as expected)"
    elif [[ "$state" == "exited" ]]; then bad "$svc: finished with an error (exit $code) → sudo docker compose logs $svc"
    else info "$svc: $state"; fi
    continue
  fi
  if [[ "$state" == "running" && ( -z "$health" || "$health" == "healthy" ) ]]; then
    if [[ "${restarts:-0}" -gt 3 ]]; then warn "$svc: running, but restarted ${restarts}×"; else ok "$svc: running${health:+ ($health)}"; fi
  elif [[ "$health" == "starting" ]]; then
    warn "$svc: starting (wait a few minutes)"
  else
    bad "$svc: ${state}${health:+ ($health)} → sudo docker compose logs $svc --tail 40"
  fi
done < <(dc ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null | sort)

# -----------------------------------------------------------------------------
step "3. Web tools through Traefik (HTTPS on this server)"
check_route() {   # without sign-in we expect a redirect to the sign-in page (302/303/401)
  local c; c="$(web_code "$1" /)"
  case "$c" in
    302|303|401) ok "$1.${DOMAIN}: responds (asks for login, HTTP $c)" ;;
    200) ok "$1.${DOMAIN}: responds (HTTP 200)" ;;
    000|"") bad "$1.${DOMAIN}: no response → sudo docker compose logs traefik --tail 30" ;;
    *) bad "$1.${DOMAIN}: HTTP $c" ;;
  esac
}
if [[ -z "$DOMAIN" ]]; then
  bad "HYDRA_DOMAIN is not set in .env"
else
  code="$(web_code auth /api/health)"
  if [[ "$code" == "200" ]]; then ok "auth.${DOMAIN} (Authelia login): running"
  else bad "auth.${DOMAIN}: HTTP ${code:-000} → sudo docker compose logs authelia --tail 30"; fi
  check_route portal; check_route keep; check_route superset
  if has_profile localnetbox; then check_route netbox; fi
  if has_module rundeck; then check_route rundeck; fi
  if has_module stackstorm; then check_route st2; fi
  info "(on other computers: hosts file or DNS for *.${DOMAIN} → $(env_get HYDRA_SERVER_IP))"
fi

# -----------------------------------------------------------------------------
step "4. Login (Authelia)"
if [[ -n "$(env_get LDAP_URL)" ]] && secret_set ldap_bind_password; then
  ok "login through Active Directory: $(env_get LDAP_URL)"
elif [[ -s runtime/authelia/users.yml && -s secrets/authelia_local_admin_password ]]; then
  ok "AD not connected → local admin: user '$(env_get HYDRA_ADMIN_USER)', password: sudo cat secrets/authelia_local_admin_password"
else
  bad "AD not connected and no local admin account exists → sudo ./install.sh 1"
fi
if grep -q "forward-auth-session" config/traefik/dynamic.yml 2>/dev/null; then
  ok "Traefik checks only the Hydra session (StackStorm and API tokens pass through)"
else
  warn "old Authelia/Traefik link (StackStorm 401) → hydra update"
fi
if dc logs authelia --since 15m 2>&1 | grep -q 'level=fatal'; then
  bad "Authelia: configuration error in the last 15 min → sudo docker compose logs authelia --tail 30"
fi

# -----------------------------------------------------------------------------
if has_module stackstorm; then
  step "5. StackStorm"
  if running st2api && running st2auth; then
    # shellcheck disable=SC2016  # $(cat) runs inside the container (password from stdin)
    code="$(dc exec -T st2api sh -c 'printf "user = \"st2admin:%s\"\n" "$(cat)" | curl -s -o /dev/null -w "%{http_code}" -K - -X POST http://st2auth:9100/tokens' \
            < secrets/st2_admin_password 2>/dev/null)"
    case "$code" in
      201) ok "st2admin login works (password: sudo cat secrets/st2_admin_password)" ;;
      401) bad "st2admin password does not match runtime/stackstorm/htpasswd → docs/TROUBLESHOOTING.md item 14" ;;
      *)   bad "st2auth is not responding (HTTP ${code:-000})" ;;
    esac
  else
    bad "st2api/st2auth are not running"
  fi
fi

# -----------------------------------------------------------------------------
step "6. Superset"
if running superset; then
  code="$(dc exec -T superset curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8088/health 2>/dev/null)"
  if [[ "$code" == "200" ]]; then ok "Superset running"; else bad "Superset /health: HTTP ${code:-000}"; fi
  n500="$(dc logs superset --since 30m 2>&1 | grep -c '" 500 ')"
  if [[ "${n500:-0}" -gt 0 ]]; then
    bad "Superset: ${n500} responses with error 500 in the last 30 min"
    dc logs superset --since 30m 2>&1 | grep -E '(Error|Exception):' | tail -n 2 | cut -c1-200 | sed 's/^/    /'
  else
    ok "Superset: no 500 errors in the last 30 min"
  fi
  if grep -q "register_superset_auth_view = False" config/superset/superset_config.py; then
    ok "Superset login through Hydra (REMOTE_USER) configured"
  else
    warn "old Superset configuration (500 on /login) → hydra update"
  fi
else
  bad "Superset is not running"
fi

# -----------------------------------------------------------------------------
step "7. Keep and Zabbix"
if running keep-api; then
  code="$(dc exec -T keep-api python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8080/", timeout=5).status)' 2>/dev/null | tr -dc 0-9)"
  if [[ "$code" == "200" ]]; then ok "keep-api running"; else bad "keep-api is not responding → sudo docker compose logs keep-api --tail 40"; fi
  nwf="$(find runtime/keep/workflows -name '*.yaml' 2>/dev/null | wc -l)"
  if [[ "$nwf" -ge 2 ]]; then ok "Hydra workflows: ${nwf} (AI triage, alert archive)"; else bad "Hydra workflows are missing → sudo ./install.sh 1"; fi
  if secret_set keep_zabbix_api_key; then ok "API key for the Zabbix webhook exists (shown by option 4)"; else bad "keep_zabbix_api_key is missing"; fi
else
  bad "keep-api is not running"
fi
if [[ -n "$(env_get ZABBIX_API_URL)" ]]; then ok "Zabbix: $(env_get ZABBIX_API_URL)"; else warn "Zabbix is not configured — no alerts arrive (option 1, then option 4 for the webhook)"; fi
if [[ -n "$(env_get SMTP_HOST)" ]]; then ok "SMTP: $(env_get SMTP_HOST):$(env_get SMTP_PORT)"; else warn "SMTP is not configured — no email is sent"; fi

# -----------------------------------------------------------------------------
if has_profile localnetbox; then
  step "8. NetBox"
  st="$(dc ps --format '{{.Health}}' netbox 2>/dev/null | head -n 1)"
  if [[ "$st" == "healthy" ]]; then ok "NetBox running"; else bad "NetBox: ${st:-not running} (first start takes 5–10 min)"; fi
  if secret_set netbox_ro_token; then ok "NetBox token for HolmesGPT is set"; else warn "NetBox token for HolmesGPT is not set → hydra setup"; fi
fi

# -----------------------------------------------------------------------------
step "9. HolmesGPT and LLM (${AI_ENGINE:-vllm}, ${AI_MODE:-external})"
if running holmes; then
  if dc exec -T holmes python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:5050/healthz", timeout=5)' >/dev/null 2>&1; then
    ok "HolmesGPT running"
    # A request WITHOUT the key must be rejected (401) — otherwise any container in the network could use it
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
      401|403) ok "HolmesGPT API requires a key (holmes_api_key)" ;;
      0|"")    warn "Cannot check HolmesGPT API protection" ;;
      *)       warn "HolmesGPT API does not require a key (response ${auth_code}) — this version may not support HOLMES_API_KEY; after hydra update: hydra restart holmes" ;;
    esac
  else
    bad "HolmesGPT is not responding → sudo docker compose logs holmes --tail 40"
  fi
  if [[ -z "$AI_URL" ]]; then
    warn "LLM is not configured — AI analysis does not work (option 1)"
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
      ok "LLM responds: ${AI_URL}"
      if grep -qF "\"${AI_MODEL}\"" <<< "$models"; then ok "model ${AI_MODEL} is loaded"; else bad "model ${AI_MODEL} is NOT among the LLM server models"; fi
      info "(full tool-calling test: sudo ./install.sh 3)"
    else
      bad "LLM is not responding: ${AI_URL} (a local model takes up to 15 min to load)"
    fi
  fi
else
  bad "HolmesGPT is not running"
fi

# -----------------------------------------------------------------------------
step "10. ClickHouse"
if [[ "$CH_MODE" != "local" && -z "$CH_HOST" ]]; then
  warn "ClickHouse is not configured — logs wait in the Vector buffer (option 1)"
else
  r="$(ch_sql hydra_ro "$RO_PW" "SELECT 1")"
  if [[ "$(num "$r")" == "1" ]]; then ok "hydra_ro (read) works"; else bad "hydra_ro does not work: $(head -c 160 <<< "$r")"; fi
  r="$(ch_sql hydra_writer "$W_PW" "SELECT 1")"
  if [[ "$(num "$r")" == "1" ]]; then ok "hydra_writer (write, Vector) works"; else bad "hydra_writer does not work: $(head -c 160 <<< "$r")"; fi
  for t in logs alert_events ai_reports log_sources ai_ratings; do
    n="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.$t")")"
    if [[ -n "$n" ]]; then info "hydra.$t: $n rows"; else bad "table hydra.$t does not exist → sudo ./install.sh 1 (local) / clickhouse_init.sql (Storage)"; fi
  done
  zs="$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM system.columns WHERE database = 'hydra' AND ((table = 'alert_events' AND name = 'zabbix_severity') OR (table = 'ai_reports' AND name = 'ai_tool_calls') OR (table = 'log_sources' AND name = 'host'))")"
  if [[ "$(num "$zs")" == "3" ]]; then ok "schema is up to date"
  else warn "schema is out of date → hydra update (local ClickHouse) / clickhouse_init.sql (Storage)"; fi

  # Least privilege: Vector may only WRITE, the reader (portal, AI) may only READ
  wg="$(ch_sql hydra_writer "$W_PW" "SHOW GRANTS")"
  if grep -qE '^GRANT ' <<< "$wg"; then
    if grep -qE 'ALL|ALTER|DELETE|UPDATE|DROP|TRUNCATE|SELECT' <<< "$wg"; then
      bad "hydra_writer has more rights than insert: $(grep -oE 'GRANT [A-Z, ]+' <<< "$wg" | sort -u | tr '\n' ';' | head -c 160)"
    else ok "hydra_writer has INSERT only (cannot delete or change logs)"; fi
  fi
  rg="$(ch_sql hydra_ro "$RO_PW" "SHOW GRANTS")"
  if grep -qE '^GRANT ' <<< "$rg"; then
    if grep -qE 'ALL|ALTER|DELETE|UPDATE|DROP|TRUNCATE|INSERT' <<< "$rg"; then
      bad "hydra_ro has more rights than read: $(grep -oE 'GRANT [A-Z, ]+' <<< "$rg" | sort -u | tr '\n' ';' | head -c 160)"
    else ok "hydra_ro has SELECT only"; fi
  fi

  # Devices with a wrong clock: time in the log vs receive time (last hour)
  skew="$(ch_sql hydra_ro "$RO_PW" "SELECT host, round(median(dateDiff('second', timestamp, received_at))) AS s FROM hydra.logs WHERE received_at > now() - INTERVAL 1 HOUR GROUP BY host HAVING abs(s) > 60 ORDER BY abs(s) DESC LIMIT 5 FORMAT TSV")"
  if [[ -z "$skew" ]]; then ok "clocks of devices sending logs: offset within 60 s"
  elif grep -qiE 'exception|error' <<< "$skew"; then warn "device clock check failed: $(head -c 120 <<< "$skew")"
  else
    warn "devices whose log time is off by more than 60 s (wrong clock or time zone):"
    while IFS=$'\t' read -r h sec; do [[ -n "$h" ]] && info "  $h: ${sec} s"; done <<< "$skew"
  fi

  # Silent sources: they used to send logs regularly (at least 6 of 24 hours) and are silent now
  silent_min="$(env_get SILENT_LOG_MINUTES)"; silent_min="${silent_min:-60}"
  if [[ "$silent_min" != "0" ]]; then
    sil="$(ch_sql hydra_ro "$RO_PW" "SELECT host, dateDiff('minute', max(minute), now()) AS m FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY host HAVING uniqExact(toStartOfHour(minute)) >= 6 AND m >= ${silent_min} ORDER BY m DESC LIMIT 10 FORMAT TSV")"
    if [[ -z "$sil" ]]; then ok "no silent log sources (threshold ${silent_min} min)"
    elif grep -qiE 'exception|error' <<< "$sil"; then warn "silent source check failed (table log_sources?) → hydra update"
    else
      warn "sources that used to send logs and are now silent (≥ ${silent_min} min):"
      while IFS=$'\t' read -r h m; do [[ -n "$h" ]] && info "  $h: ${m} min"; done <<< "$sil"
    fi
  fi
fi

fi   # MODE != logs

# =============================================================================
if [[ "$MODE" != "quick" ]]; then
# =============================================================================
step "11. Log flow test: syslog → Vector → ClickHouse"
before="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.logs")")"
if running vector; then
  target="clickhouse"; [[ "$CH_MODE" != "local" ]] && target="${CH_HOST:-127.0.0.1}"
  if dc exec -T vector bash -c "exec 3<>/dev/tcp/${target}/${CH_PORT:-8123}" >/dev/null 2>&1; then
    ok "Vector sees ClickHouse (${target}:${CH_PORT:-8123})"
  else
    bad "Vector does NOT see ClickHouse (${target}:${CH_PORT:-8123})"
  fi
else
  bad "Vector is not running"
fi
if command -v logger >/dev/null 2>&1; then
  info "sending 60 test logs to 127.0.0.1:514 (about 15 s)…"
  for i in $(seq 1 60); do
    logger -n 127.0.0.1 -P 514 -d -p local0.err "HYDRA DIAG $i: test message" 2>/dev/null
    sleep 0.25
  done
  info "waiting 20 s for Vector to write the batch…"
  sleep 20
  after="$(num "$(ch_sql hydra_ro "$RO_PW" "SELECT count() FROM hydra.logs")")"
  if [[ -n "$before" && -n "$after" && "$after" -gt "$before" ]]; then
    ok "test logs reached ClickHouse (+$((after - before)))"
  else
    bad "test logs did NOT reach ClickHouse (before: ${before:-?}, after: ${after:-?})"
  fi
else
  bad "no logger command (sudo apt install bsdutils)"
fi
errs="$(dc logs vector --since 10m 2>&1 | grep -E 'ERROR|WARN' | grep -v E620 | tail -n 3)"
if [[ -n "$errs" ]]; then warn "Vector — latest errors (10 min):"; printf '%s\n' "$errs" | cut -c1-200 | sed 's/^/    /'; fi
fi

# =============================================================================
step "12. Portal (what the portal sees)"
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
print("    logs/min:   %s    incidents: %s    data age: %s s" % (
    m.get("logs_per_min"), len(d.get("incidents") or []), d.get("age_s")))
' 2>&1 || bad "portal is not responding"
else
  bad "portal is not running"
fi

# =============================================================================
if [[ "$MODE" != "logs" ]]; then
  step "13. Errors in container logs (last 15 min)"
  # Known harmless messages that are not counted as errors:
  #  - Vector E620 (VRL compiler warning)
  #  - Keep "Unsupported authentication scheme: Bearer": the Keep UI always sends an empty
  #    Bearer; Keep logs it as ERROR, then signs the user in through the Authelia
  #    headers (remote-user) — the request succeeds.
  KNOWN_NOISE='E620|Unsupported authentication scheme: Bearer'
  any=0
  for svc in $(dc ps --services 2>/dev/null); do
    lines="$(dc logs --no-log-prefix "$svc" --since 15m 2>&1 \
             | grep -E 'ERROR|Traceback|level=error|level=fatal|FATAL|"levelname": "(ERROR|CRITICAL)"' \
             | grep -vE "$KNOWN_NOISE")"
    n="$(grep -c . <<< "$lines")"
    if [[ -n "$lines" && "${n:-0}" -gt 0 ]]; then
      warn "$svc: $n error lines → sudo docker compose logs $svc --since 15m"
      # Most frequent distinct messages (without time and IDs), at most 2
      sed -E 's/"asctime": "[^"]*"//; s/time="[^"]*"//; s/[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9:.,]+Z?//g; s/[0-9a-f]{8,}/…/g' <<< "$lines" \
        | grep -oE '("message": "[^"]{0,160}|msg="[^"]{0,160}|[A-Za-z]*(Error|Exception): .{0,140}|ERROR[^"}]{10,150})' \
        | sort | uniq -c | sort -rn | head -n 2 | sed -E 's/^ *([0-9]+) /    ×\1  /'
      any=1
    fi
  done
  if [[ "$any" -eq 0 ]]; then ok "no errors"; fi
fi

# =============================================================================
printf '\n'
if [[ "$FAILS" -eq 0 ]]; then
  printf '%sDone: all checks passed%s (warnings: %s)\n' "$H" "$N" "$WARNS"
else
  printf '%sDone: failed checks %s%s (warnings: %s)\n' "$H" "$FAILS" "$N" "$WARNS"
fi
printf 'Report: %s    ·    Fixes: docs/TROUBLESHOOTING.md\n' "$REPORT"
