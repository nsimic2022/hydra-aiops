# shellcheck shell=bash
# =============================================================================
#  Hydra AIOps — helpers shared by install.sh, diag.sh, testlinks.sh, backup.sh, hydra
#  (sourced, never run on its own)
# =============================================================================

# Value of KEY in an .env file, read literally (nothing is executed): hydra_env FILE KEY [DEFAULT]
hydra_env() {
  local line
  line="$(grep -E "^$2=" "$1" 2>/dev/null | tail -n 1 || true)"
  if [[ -n "${line}" ]]; then printf '%s' "${line#*=}"; else printf '%s' "${3:-}"; fi
}

# Is ITEM in the comma separated LIST: hydra_in_list LIST ITEM
hydra_in_list() { [[ ",$1," == *",$2,"* ]]; }

# SQL on ClickHouse without the password ever showing in "ps":
#   hydra_ch_sql strict|show DIR USER PASSWORD "SQL"
#   strict = fail on an HTTP error (installer); show = print the error text (diagnostics)
# Local container: password through stdin into a temporary client config file.
# Storage server: user and password through a curl config on stdin (https when
# CLICKHOUSE_SECURE=true in .env).
hydra_ch_sql() {
  local how="$1" dir="$2" user="$3" pass="$4" sql="$5" env="$2/.env" mode host port scheme=http
  mode="$(hydra_env "${env}" CLICKHOUSE_MODE external)"
  if [[ "${mode}" == "local" ]]; then
    # shellcheck disable=SC2016  # $(cat) runs inside the container
    printf '%s' "${pass}" | docker compose --project-directory "${dir}" --env-file "${env}" exec -T clickhouse \
      sh -c 'umask 077; f=$(mktemp); printf "<clickhouse><user>%s</user><password>%s</password></clickhouse>" "$0" "$(cat)" > "$f"; clickhouse-client --config-file "$f" --query "$1"; rc=$?; rm -f "$f"; exit $rc' \
      "${user}" "${sql}" 2>"$([[ "${how}" == "strict" ]] && echo /dev/null || echo /dev/stdout)"
    return
  fi
  host="$(hydra_env "${env}" CLICKHOUSE_HOST)"; port="$(hydra_env "${env}" CLICKHOUSE_HTTP_PORT 8123)"
  [[ -n "${host}" ]] || { echo "not configured"; return 1; }
  [[ "$(hydra_env "${env}" CLICKHOUSE_SECURE false)" == "true" ]] && scheme=https
  local fail=(); [[ "${how}" == "strict" ]] && fail=(-f)
  printf 'user = "%s:%s"\n' "${user}" "${pass}" \
    | curl "${fail[@]}" -sS --noproxy '*' --max-time 15 -K - --data-binary "${sql}" "${scheme}://${host}:${port}/" \
      2>"$([[ "${how}" == "strict" ]] && echo /dev/null || echo /dev/stdout)"
}

# AI investigations (portal chat, Zabbix alerts, hydra test links --ai), through the portal:
#   hydra_ai DIR list               → lines "state|kind|what|seconds|detail"
#   hydra_ai DIR stop "REASON"      → stops them all (the model is free at once); same lines
# Returns 1 when the portal is not running (or is an older version without this endpoint).
hydra_ai() {
  local dir="$1" act="$2" why="${3:-}"
  docker compose --project-directory "${dir}" --env-file "${dir}/.env" exec -T portal python3 - "${act}" "${why}" <<'PY' 2>/dev/null
import json, sys, urllib.request
act, why = sys.argv[1], sys.argv[2]
key = open("/run/secrets/holmes_api_key").read().strip()
url = "http://127.0.0.1:8080/internal/ai" + ("/stop" if act == "stop" else "")
data = json.dumps({"reason": why}).encode() if act == "stop" else None
req = urllib.request.Request(url, data=data, headers={"X-API-Key": key, "Content-Type": "application/json"})
d = json.load(urllib.request.urlopen(req, timeout=10))
for a in d.get("stopped" if act == "stop" else "investigations", []):
    print("%s|%s|%s|%d|%s" % (a["state"], a["kind"], a["what"] or "-", a["seconds"], a.get("detail", "")))
PY
}

# Before a restart/update cuts HolmesGPT off: warn, write what was stopped into
# runtime/ai-interrupted.log, and stop it cleanly (no orphan keeps the model busy).
#   hydra_ai_interrupt DIR "REASON"
hydra_ai_interrupt() {
  local dir="$1" why="$2" out st kind what secs n=0
  out="$(hydra_ai "${dir}" stop "${why}")" || return 0
  [[ -n "${out}" ]] || return 0
  mkdir -p "${dir}/runtime"
  while IFS='|' read -r st kind what secs _detail; do
    [[ -n "${st}" ]] || continue
    n=$((n + 1))
    printf '%s  stopped by %s: %s %s (%s, %d min)\n' "$(date '+%F %T')" "${why}" "${kind}" "${what}" "${st}" $((secs / 60)) \
      >> "${dir}/runtime/ai-interrupted.log"
    printf '  ! AI investigation stopped (%s): %s %s — %s %d min\n' "${why}" "${kind}" "${what}" "${st}" $((secs / 60)) >&2
  done <<< "${out}"
  [[ "${n}" -gt 0 ]] && printf '    (written to runtime/ai-interrupted.log; ask again in the portal when Hydra is back)\n' >&2
  return 0
}

# --- Signed updates (audit P4-07 / P4-08) -----------------------------------------------------------------
# hydra update and hydra paste run code from git as root. Once a key is trusted on this server
# (/etc/hydra/allowed_signers, written by "hydra signing trust"), they run only commits signed with it.
# The file lives outside the Hydra folder on purpose: a change in the repository cannot change who is trusted.
# HYDRA_RELEASE_KEY is the key Hydra's commits are signed with (offered by "hydra signing trust").
# shellcheck disable=SC2034  # used by the hydra CLI (hydra signing trust)
HYDRA_RELEASE_KEY='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKy87HxSEheG8vEPhSs9u2KZCtVErAQfpmprtUJCZ2w7'
hydra_signers_file() { printf '%s' "${HYDRA_SIGNERS_FILE:-/etc/hydra/allowed_signers}"; }

# hydra_check_signature DIR REV → 0 = signed by a trusted key, 1 = NOT (refuse), 2 = no trusted key set (not checked)
hydra_check_signature() {
  local dir="$1" rev="$2" f
  f="$(hydra_signers_file)"
  [[ -s "${f}" ]] || return 2
  command -v ssh-keygen >/dev/null 2>&1 || { printf '  ! ssh-keygen is missing (openssh-client): signatures cannot be checked\n' >&2; return 1; }
  git -C "${dir}" -c safe.directory="${dir}" -c gpg.format=ssh -c gpg.ssh.program=ssh-keygen \
      -c gpg.ssh.allowedSignersFile="${f}" verify-commit "${rev}" >/dev/null 2>&1
}

# --- The internal Hydra CA (audit P1-08) -------------------------------------------------------------------
# hydra_make_ca KEY CRT DOMAIN: a new root CA that can sign ONLY names under DOMAIN (nameConstraints), so even a
# stolen CA key cannot make a trusted certificate for any other site on the PCs that trust it (GPO).
hydra_make_ca() {
  local key="$1" crt="$2" domain="$3"
  ( umask 077; openssl genrsa -out "${key}" 4096 2>/dev/null )
  openssl req -x509 -new -key "${key}" -sha256 -days 3650 \
    -subj "/CN=Hydra AIOps Internal CA/O=Hydra AIOps" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "nameConstraints=critical,permitted;DNS:${domain}" \
    -out "${crt}"
}
