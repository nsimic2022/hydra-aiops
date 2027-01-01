#!/usr/bin/env bash
# =============================================================================
#  HYDRA AIOps — installer for the Hydra server
# =============================================================================
#
#  Options:
#    1) Installation      — guided settings, secrets (32 bytes of entropy;
#                           secrets/ chmod 700), .env, certificates, configuration,
#                           Docker images (from the offline bundle or the internet, with
#                           a progress line) and "docker compose up -d"
#    2) Offline bundle    — (online) downloads all Docker images and the chosen local
#                           AI models, builds the Superset image with the ClickHouse
#                           driver and packs everything into
#                           offline-bundle/hydra-aiops-images.tar.gz
#    3) Health check      — containers, AI server, Storage server, Zabbix,
#                           AD, SMTP
#    4) After installation — NetBox read-only token for HolmesGPT and the data for
#                           Zabbix webhook
#    5) Update            — git pull + apply, no questions (hydra update)
#  Usage:      sudo ./install.sh            (interactive gum TUI menu)
#              sudo ./install.sh 3          (option 3 directly, without the menu)
#              HYDRA_NO_GUM=1 sudo ./install.sh   (plain text mode)
#
#  TUI: gum (charmbracelet/gum). If it is not installed, the script downloads it
#  into tools/ (online) or uses the copy in tools/ (offline bundle).
#
#  Requires: bash 4+, Docker Engine 24+, Docker Compose v2.24+, openssl, curl
# =============================================================================
set -Eeuo pipefail

# -----------------------------------------------------------------------------
# Paths
# -----------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

ENV_FILE="${SCRIPT_DIR}/.env"
# shellcheck source=lib/common.sh
. "${SCRIPT_DIR}/lib/common.sh"
VERSIONS_FILE="${SCRIPT_DIR}/versions.env"
SECRETS_DIR="${SCRIPT_DIR}/secrets"
CERTS_DIR="${SCRIPT_DIR}/certs"
RUNTIME_DIR="${SCRIPT_DIR}/runtime"
OUT_DIR="${SCRIPT_DIR}/out"
BUNDLE_DIR="${SCRIPT_DIR}/offline-bundle"
BUNDLE_FILE="${BUNDLE_DIR}/hydra-aiops-images.tar.gz"
MODELS_DIR="${SCRIPT_DIR}/models"
# Default model for the LOCAL Ollama: small (~3.4 GB), with tool calling (tools)
OLLAMA_LOCAL_DEFAULT="qwen3.5:4b"
# Small embedding model for the semantic memory (similar earlier cases by meaning), ~270 MB
EMBED_MODEL_DEFAULT="nomic-embed-text"

# Secrets the script generates automatically (openssl rand -hex 32 = 32 bytes of entropy)
GENERATED_SECRETS=(
  pg_superuser_password
  pg_netbox_password
  pg_superset_password
  pg_authelia_password
  redis_password
  netbox_secret_key
  netbox_api_token_pepper
  superset_secret_key
  authelia_jwt_secret
  authelia_session_secret
  authelia_storage_encryption_key
  ch_ro_password
  ch_writer_password
  ch_admin_password
  authelia_local_admin_password
  holmes_api_key
  ch_rating_password
  vector_ingest_password
  proxy_key
)

# Secrets entered by the administrator (empty until entered)
MANUAL_SECRETS=(
  zabbix_api_token
  netbox_ro_token
  ldap_bind_password
  smtp_password
  llm_api_key
  kubeconfig
  loadtest_zabbix_token
  ai_cloud_key
  notify_webhooks
)

# -----------------------------------------------------------------------------
# Look
# -----------------------------------------------------------------------------
if [[ -t 1 ]]; then
  # Green only (on the black terminal background); states differ by sign ✔ ! ✘
  C_RED=$'\e[1;32m'; C_GRN=$'\e[32m'; C_YLW=$'\e[32m'; C_BLU=$'\e[92m'
  C_BLD=$'\e[1m'; C_RST=$'\e[0m'
else
  C_RED=""; C_GRN=""; C_YLW=""; C_BLU=""; C_BLD=""; C_RST=""
fi

# Signs: the Linux console (TTY, TERM=linux) has no ✔ ✘ ━ … in its font → ASCII replacements
if [[ "${TERM:-}" == "linux" || "${HYDRA_ASCII:-0}" == "1" ]]; then
  S_OK="+"; S_ERR="x"; S_WARN="!"; S_INFO="*"; S_SKIP=">"; S_DL="v"; S_DOT="-"
  S_BAR_ON="#"; S_BAR_OFF="."; S_TITLE=">"; S_SPIN="line"
else
  S_OK="✔"; S_ERR="✘"; S_WARN="!"; S_INFO="•"; S_SKIP="»"; S_DL="↓"; S_DOT="·"
  S_BAR_ON="━"; S_BAR_OFF="─"; S_TITLE="▌"; S_SPIN="dot"
fi


# =============================================================================
#  TUI layer — gum (https://github.com/charmbracelet/gum, MIT license)
# =============================================================================
#  If gum exists (in tools/bin/ or in PATH), the whole installation is guided
#  through gum: menus, input, choices, spinners and tables.
#  If gum does not exist and there is no internet, the script works in plain text
#  mode (same functions, same flow). HYDRA_NO_GUM=1 forces text mode.
# =============================================================================
GUM_VERSION="2.0.2"
TOOLS_DIR="${SCRIPT_DIR}/tools"
GUM=""

# Colors (ANSI 256)
# Green only on a black background; states differ by sign (✔ ! ✘), not by color
GUM_ACCENT="46"    # bright green — titles, cursor, selection
GUM_MUTED="28"     # dark green — help text
GUM_OKC="42"       # green — success
GUM_WARNC="34"     # green — warning (sign !)
GUM_ERRC="40"      # green — error (sign ✘, bold)
GUM_BG="0"         # black

gum_arch() {
  case "$(uname -m)" in
    x86_64|amd64)  printf 'x86_64' ;;
    aarch64|arm64) printf 'arm64' ;;
    *)             return 1 ;;
  esac
}

# Downloads the gum archive (with a sha256 check) into tools/ — also part of the offline bundle
gum_download() {
  local arch="$1" tarball base
  tarball="gum_${GUM_VERSION}_Linux_${arch}.tar.gz"
  base="https://github.com/charmbracelet/gum/releases/download/v${GUM_VERSION}"
  mkdir -p "${TOOLS_DIR}"
  [[ -s "${TOOLS_DIR}/${tarball}" ]] && return 0
  local dl rc=1
  dl="$(mktemp -d)"
  if curl -fsSL --max-time 60  -o "${dl}/checksums.txt" "${base}/checksums.txt" \
     && curl -fsSL --max-time 120 -o "${dl}/${tarball}" "${base}/${tarball}" \
     && ( cd "${dl}" && grep -E "  ${tarball}\$" checksums.txt | sha256sum -c --status ); then
    mv "${dl}/${tarball}" "${TOOLS_DIR}/${tarball}"
    mv "${dl}/checksums.txt" "${TOOLS_DIR}/gum_checksums.txt"
    rc=0
  fi
  rm -rf -- "${dl:?}"
  return "${rc}"
}

# Unpacks gum from tools/ (offline) or downloads it first (online)
gum_install_local() {
  local arch tarball tmp
  arch="$(gum_arch)" || return 1
  tarball="gum_${GUM_VERSION}_Linux_${arch}.tar.gz"
  [[ -s "${TOOLS_DIR}/${tarball}" ]] || gum_download "${arch}" || return 1
  tmp="$(mktemp -d)"
  if tar -xzf "${TOOLS_DIR}/${tarball}" -C "${tmp}"; then
    mkdir -p "${TOOLS_DIR}/bin"
    install -m 755 "$(find "${tmp}" -type f -name gum | head -n 1)" "${TOOLS_DIR}/bin/gum"
  fi
  rm -rf -- "${tmp:?}"
  [[ -x "${TOOLS_DIR}/bin/gum" ]]
}

ui_init() {
  GUM=""
  [[ "${HYDRA_NO_GUM:-0}" == "1" ]] && return 0
  [[ -t 0 && -t 1 ]] || return 0
  if [[ -x "${TOOLS_DIR}/bin/gum" ]]; then
    GUM="${TOOLS_DIR}/bin/gum"
  elif command -v gum >/dev/null 2>&1; then
    GUM="$(command -v gum)"
  else
    printf 'Preparing gum TUI %s…\n' "${GUM_VERSION}"
    if gum_install_local 2>/dev/null; then
      GUM="${TOOLS_DIR}/bin/gum"
    else
      printf 'gum unavailable (offline?) — text mode.\n'
    fi
  fi
  # Shared colors for all gum components
  export GUM_INPUT_CURSOR_FOREGROUND="${GUM_ACCENT}" GUM_INPUT_PROMPT_FOREGROUND="${GUM_ACCENT}"
  export GUM_INPUT_HEADER_FOREGROUND="${GUM_ACCENT}" GUM_CHOOSE_HEADER_FOREGROUND="${GUM_ACCENT}"
  export GUM_CHOOSE_CURSOR_FOREGROUND="${GUM_ACCENT}" GUM_CHOOSE_SELECTED_FOREGROUND="${GUM_ACCENT}"
  export GUM_SPIN_SPINNER_FOREGROUND="${GUM_ACCENT}" GUM_SPIN_TITLE_FOREGROUND="${GUM_OKC}"
  export GUM_INPUT_PLACEHOLDER_FOREGROUND="${GUM_MUTED}"
  export GUM_CHOOSE_ITEM_FOREGROUND="${GUM_OKC}"
  export GUM_CONFIRM_PROMPT_FOREGROUND="${GUM_ACCENT}"
  export GUM_CONFIRM_SELECTED_FOREGROUND="${GUM_BG}" GUM_CONFIRM_SELECTED_BACKGROUND="${GUM_ACCENT}"
  export GUM_CONFIRM_UNSELECTED_FOREGROUND="${GUM_OKC}" GUM_CONFIRM_UNSELECTED_BACKGROUND="${GUM_BG}"
  return 0
}

# The user pressed Ctrl+C / Esc in a gum component
ui_abort() {
  printf '\n'
  warn "Aborted. Anything already saved (secrets/, .env) is kept; run again when ready."
  exit 130
}

# --- Output -------------------------------------------------------------------
_line() {  # _line BOJA_GUM BOJA_ANSI OZNAKA TEKST
  if [[ -n "${GUM}" ]]; then
    printf '%s %s\n' "$("${GUM}" style --foreground "$1" --bold "$3")" "$4"
  else
    printf '%s%s%s %s\n' "$2" "$3" "${C_RST}" "$4"
  fi
}
info()  { _line "${GUM_ACCENT}" "${C_BLU}" "${S_INFO}" "$*"; }
ok()    { _line "${GUM_OKC}"    "${C_GRN}" "${S_OK}" "$*"; }
warn()  { _line "${GUM_WARNC}"  "${C_YLW}" "!" "$*" >&2; }
err()   { _line "${GUM_ERRC}"   "${C_RED}" "${S_ERR}" "$*" >&2; }
die()   { err "$*"; exit 1; }

# Skipped settings (empty input) — listed at the end of the installation
SKIPPED=()
skipped() {
  SKIPPED+=("$1")
  _line "${GUM_MUTED}" "${C_YLW}" "${S_SKIP}" "$1: skipped — set it later (Option 1)"
}

# Step title (box)
title() {
  if [[ -n "${GUM}" ]]; then
    printf '\n'
    "${GUM}" style --border rounded --border-foreground "${GUM_ACCENT}" --foreground "${GUM_ACCENT}" \
      --bold --padding "0 2" "$*"
  else
    printf '\n%s== %s ==%s\n' "${C_BLD}" "$*" "${C_RST}"
  fi
}

# Section subtitle inside a step
section() {
  if [[ -n "${GUM}" ]]; then
    printf '\n'
    "${GUM}" style --foreground "${GUM_ACCENT}" --bold "${S_TITLE} $*"
  else
    printf '\n%s— %s —%s\n' "${C_BLD}" "$*" "${C_RST}"
  fi
}

# Grey help text
hint() {
  if [[ -n "${GUM}" ]]; then
    "${GUM}" style --foreground "${GUM_MUTED}" --italic "  $*"
  else
    printf '  %s\n' "$*"
  fi
}

# Box with several lines (e.g. next steps)
box() {  # box BOJA red1 red2 ...
  local color="$1"; shift
  if [[ -n "${GUM}" ]]; then
    "${GUM}" style --border rounded --border-foreground "${color}" --padding "1 2" --margin "1 0" "$@"
  else
    printf '\n'; printf '  %s\n' "$@"; printf '\n'
  fi
}

on_err() { err "Unexpected error at line $1: $2"; }
trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR

# -----------------------------------------------------------------------------
# Input
# -----------------------------------------------------------------------------

# ask VAR "question" "default" [regex to check] ["help text"]
# ask VARIABLE "question" [default] [regex] [note]
# A regex that starts with "?" means an OPTIONAL field: empty input (Enter) = skip.
ask() {
  local __var="$1" __prompt="$2" __default="${3:-}" __regex="${4:-}" __hint="${5:-}" __answer __rc __optional=0
  if [[ "${__regex}" == \?* ]]; then
    __optional=1; __regex="${__regex#\?}"
    if [[ -n "${GUM}" ]]; then
      __hint="${__hint:-empty + Enter = skip, set it later}"
    else
      __hint="${__hint:-empty or - = skip, set it later}"
    fi
  fi
  while true; do
    if [[ -n "${GUM}" ]]; then
      __rc=0
      __answer="$("${GUM}" input --header "${__prompt}" --value "${__default}" \
                   --placeholder "${__hint:-…}" --char-limit 0 --width 90)" || __rc=$?
      [[ "${__rc}" -eq 0 ]] || ui_abort
      [[ "${__optional}" -eq 1 ]] || __answer="${__answer:-${__default}}"
      printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${__prompt}:")" \
        "${__answer:-— skipped}"
    else
      [[ -n "${__hint}" ]] && printf '  (%s)\n' "${__hint}"
      if [[ -n "${__default}" ]]; then
        read -r -p "  ${__prompt} [${__default}]: " __answer || ui_abort
        __answer="${__answer:-${__default}}"
      else
        read -r -p "  ${__prompt}: " __answer || ui_abort
      fi
    fi
    if [[ "${__optional}" -eq 1 && ( -z "${__answer}" || "${__answer}" == "-" ) ]]; then
      printf -v "${__var}" '%s' ""
      return 0
    fi
    if [[ -n "${__regex}" && ! "${__answer}" =~ ${__regex} ]]; then
      warn "Invalid input, please try again."
      __default="${__answer}"
      continue
    fi
    printf -v "${__var}" '%s' "${__answer}"
    return 0
  done
}

# confirm "question" [default: no|yes] — returns 0 for YES
confirm() {
  local question="$1" default="${2:-no}" rc=0 answer
  if [[ -n "${GUM}" ]]; then
    local def_flag="--default=false"
    [[ "${default}" == "yes" ]] && def_flag="--default=true"
    "${GUM}" confirm "${question}" "${def_flag}" \
      --affirmative "Yes" --negative "No" || rc=$?
    [[ "${rc}" -eq 130 ]] && ui_abort
    printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${question}")" \
      "$([[ "${rc}" -eq 0 ]] && printf '%s' "Yes" || printf '%s' "No")"
    return "${rc}"
  fi
  local hintyn="[y/N]"; [[ "${default}" == "yes" ]] && hintyn="[Y/n]"
  read -r -p "  ${question} ${hintyn}: " answer || ui_abort
  [[ -z "${answer}" && "${default}" == "yes" ]] && return 0
  [[ "${answer,,}" =~ ^(d|da|y|yes)$ ]]
}

# choose VAR "question" DEFAULT_VALUE "Label 1|value1" "Label 2|value2" ...
choose() {
  local __var="$1" __prompt="$2" __default="$3"; shift 3
  local __opts=("$@") __o __labels=() __values=() __sel="" __answer __rc=0 __i
  for __o in "${__opts[@]}"; do
    __labels+=("${__o%%|*}"); __values+=("${__o#*|}")
    [[ "${__o#*|}" == "${__default}" ]] && __sel="${__o%%|*}"
  done
  if [[ -n "${GUM}" ]]; then
    local __args=(choose --header "${__prompt}" --label-delimiter "|" --height 12)
    [[ -n "${__sel}" ]] && __args+=(--selected "${__sel}")
    __answer="$("${GUM}" "${__args[@]}" "${__opts[@]}")" || __rc=$?
    [[ "${__rc}" -eq 0 && -n "${__answer}" ]] || ui_abort
    for __i in "${!__values[@]}"; do
      if [[ "${__values[${__i}]}" == "${__answer}" ]]; then
        printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${__prompt}")" "${__labels[${__i}]}"
      fi
    done
  else
    printf '  %s\n' "${__prompt}"
    for __i in "${!__labels[@]}"; do
      printf '    %d) %s%s\n' "$((__i + 1))" "${__labels[${__i}]}" \
        "$([[ "${__values[${__i}]}" == "${__default}" ]] && printf ' *')"
    done
    while true; do
      read -r -p "  Choice [*]: " __answer || ui_abort   # EOF (no terminal) → abort
      if [[ -z "${__answer}" && -n "${__default}" ]]; then __answer="${__default}"; break; fi
      # Also accepts the value itself (e.g. "0" in the menu), not only the number
      local __hit=""
      for __i in "${!__values[@]}"; do [[ "${__values[${__i}]}" == "${__answer}" ]] && __hit=1; done
      [[ -n "${__hit}" && -n "${__answer}" ]] && break
      if [[ "${__answer}" =~ ^[0-9]+$ ]] && (( __answer >= 1 && __answer <= ${#__values[@]} )); then
        __answer="${__values[$((__answer - 1))]}"; break
      fi
      warn "Invalid choice."
    done
  fi
  printf -v "${__var}" '%s' "${__answer}"
}

# ask_password VAR "question" — hidden input (gum --password or read -s)
ask_password() {
  local __var="$1" __prompt="$2" __value __rc=0
  if [[ -n "${GUM}" ]]; then
    __value="$("${GUM}" input --password --header "${__prompt}" --placeholder "••••••••" --char-limit 0 --width 90)" || __rc=$?
    [[ "${__rc}" -eq 0 ]] || ui_abort
    printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${__prompt}:")" \
      "$([[ -n "${__value}" ]] && printf '%s' "(set)" || printf '%s' "(empty)")"
  else
    read -r -s -p "  ${__prompt}: " __value || ui_abort
    printf '\n'
  fi
  printf -v "${__var}" '%s' "${__value}"
}

# ask_secret FILE_NAME "question" [allow_empty=0]
ask_secret() {
  local name="$1" prompt="$2" allow_empty="${3:-0}" value file="${SECRETS_DIR}/$1"
  if [[ -s "${file}" && "$(cat "${file}")" != PENDING* ]]; then
    confirm "${prompt} — already set. Change?" || return 0
  fi
  while true; do
    ask_password value "${prompt}"
    if [[ -z "${value}" && "${allow_empty}" != "1" ]]; then
      warn "Value must not be empty."
      continue
    fi
    break
  done
  write_secret "${name}" "${value}"
}

# write_secret NAME VALUE — written without a trailing newline.
# Protection on the host comes from the secrets/ folder (chmod 700, root only). Files are 644
# because Docker Compose mounts them with the same permissions, and some containers do not run as
# root (PostgreSQL, NetBox, Superset, portal) and must read them.
write_secret() {
  local file="${SECRETS_DIR}/$1"
  mkdir -p "${SECRETS_DIR}"
  chmod 700 "${SECRETS_DIR}"
  ( umask 077; printf '%s' "$2" > "${file}" )
  chmod 644 "${file}"
}

# run_step "description" command [arguments...] — spinner while it runs; output only on failure
run_step() {
  local step_title="$1"; shift
  if [[ -n "${GUM}" ]]; then
    local cmd=("$@")
    # gum spin starts an external process — the bash function is passed through "export -f"
    if declare -F "$1" >/dev/null; then
      # shellcheck disable=SC2163  # on purpose: exports the function whose name is in $1
      export -f "$1"
      export TOOLS_DIR GUM_VERSION
      cmd=(bash -c '"$@"' _ "$@")
    fi
    if "${GUM}" spin --spinner "${S_SPIN}" --title " ${step_title}" --show-error -- "${cmd[@]}"; then
      ok "${step_title}"
    else
      err "${step_title}"
      return 1
    fi
  else
    info "${step_title}"
    "$@"
  fi
}

# =============================================================================
#  Downloading Docker images with a progress line
# =============================================================================
#  The Docker Engine API (/images/create) sends a JSON stream with the progress of each layer.
#  From it one percentage per image is computed (download 80 %, extraction
#  20 %, weighted by layer size) and one line is drawn:
#    [ 3/27] docker.io/library/traefik:v3.8.1   ━━━━━━━━━━━━━━━━━━────────  64%
#  If the Docker socket is not available, "docker pull --quiet" is used.

docker_socket() {
  if [[ "${DOCKER_HOST:-}" == unix://* ]]; then printf '%s' "${DOCKER_HOST#unix://}"
  elif [[ -z "${DOCKER_HOST:-}" ]]; then printf '%s' /var/run/docker.sock
  fi
}

# awk: JSON stream → "P<TAB>percent" or "E<TAB>error message"
PULL_PROGRESS_AWK='
function val(key,   re) {
  re = "\"" key "\":\"[^\"]*\""
  if (match(line, re)) return substr(line, RSTART + length(key) + 4, RLENGTH - length(key) - 5)
  return ""
}
function num(key,   re) {
  re = "\"" key "\":[0-9]+"
  if (match(line, re)) return substr(line, RSTART + length(key) + 3, RLENGTH - length(key) - 3) + 0
  return -1
}
BEGIN { last = -1; n = 0 }
{
  line = $0
  if (line == "") next
  if (substr(line, 1, 1) != "{") { print "E\t" line; fflush(); next }
  e = val("error");   if (e != "") { print "E\t" e; fflush(); next }
  e = val("message"); if (e != "") { print "E\t" e; fflush(); next }
  st = val("status"); id = val("id")
  if (st ~ /^Status:/) { print "P\t100"; fflush(); next }
  if (id == "" || st ~ /^(Pulling from|Digest:)/) next
  if (!(id in seen)) { seen[id] = 1; ids[++n] = id; prog[id] = 0 }
  cur = num("current"); tot = num("total")
  if (st == "Already exists") skip[id] = 1
  else if (st == "Downloading") { if (tot > 0) { size[id] = tot; if (cur >= 0) prog[id] = 0.8 * cur / tot } }
  else if (st == "Verifying Checksum" || st == "Download complete") prog[id] = 0.8
  else if (st == "Extracting") { if (tot > 0 && cur >= 0) prog[id] = 0.8 + 0.2 * cur / tot; else if (prog[id] < 0.8) prog[id] = 0.8 }
  else if (st == "Pull complete") prog[id] = 1
  known = 0; ks = 0
  for (i = 1; i <= n; i++) { k = ids[i]; if ((k in size) && !(k in skip)) { ks += size[k]; known++ } }
  avg = (known > 0) ? ks / known : 1
  wsum = 0; psum = 0
  for (i = 1; i <= n; i++) {
    k = ids[i]; if (k in skip) continue
    w = (k in size) ? size[k] : avg
    wsum += w; psum += w * prog[k]
  }
  if (wsum > 0) {
    p = int(100 * psum / wsum); if (p > 99) p = 99
    if (p != last) { print "P\t" p; fflush(); last = p }
  }
}'

# draw_pull_line LABEL LABEL_WIDTH PERCENT STATE(run|ok|fail)
draw_pull_line() {
  local label="$1" lw="$2" pct="$3" state="$4" width=30 bar="" i filled mark
  filled=$(( pct * width / 100 ))
  for (( i = 0; i < width; i++ )); do
    if (( i < filled )); then bar+="${S_BAR_ON}"; else bar+="${S_BAR_OFF}"; fi
  done
  case "${state}" in
    ok)   mark="${C_GRN}${S_OK}${C_RST}" ;;
    fail) mark="${C_RED}${S_ERR}${C_RST}" ;;
    *)    mark="${C_BLU}${S_DL}${C_RST}" ;;
  esac
  local color="${C_BLU}"
  [[ "${state}" == "ok" ]] && color="${C_GRN}"
  [[ "${state}" == "fail" ]] && color="${C_RED}"
  if [[ -t 1 ]]; then
    printf '\r\e[K  %s %-*s  %s%s%s %3d%%' "${mark}" "${lw}" "${label}" "${color}" "${bar}" "${C_RST}" "${pct}"
    [[ "${state}" != "run" ]] && printf '\n'
  elif [[ "${state}" != "run" ]]; then
    printf '  %-4s %-*s  %s %3d%%\n' "$([[ "${state}" == ok ]] && echo OK || echo FAIL)" "${lw}" "${label}" "${bar}" "${pct}"
  fi
  return 0
}

# pull_image_progress IMAGE LABEL WIDTH — returns 0 if the image is present locally afterwards
pull_image_progress() {
  local img="$1" label="$2" lw="$3" sock name tag pct=0 kind v errmsg=""
  sock="$(docker_socket)"
  if [[ -n "${sock}" && -S "${sock}" && -r "${sock}" ]]; then
    name="${img%:*}"; tag="${img##*:}"
    if [[ "${tag}" == */* || "${name}" == "${img}" ]]; then name="${img}"; tag="latest"; fi
    draw_pull_line "${label}" "${lw}" 0 run
    while IFS=$'\t' read -r kind v; do
      case "${kind}" in
        P) if (( v > pct )); then pct="${v}"; draw_pull_line "${label}" "${lw}" "${pct}" run; fi ;;
        E) errmsg="${v}" ;;
      esac
    done < <(curl -sSN --unix-socket "${sock}" -X POST \
               "http://localhost/images/create?fromImage=${name}&tag=${tag}" 2>&1 \
             | awk "${PULL_PROGRESS_AWK}")
  else
    draw_pull_line "${label}" "${lw}" 0 run
    errmsg="$(docker pull --quiet "${img}" 2>&1 >/dev/null || true)"
  fi
  if docker image inspect "${img}" >/dev/null 2>&1; then
    draw_pull_line "${label}" "${lw}" 100 ok
    return 0
  fi
  draw_pull_line "${label}" "${lw}" "${pct}" fail
  [[ -n "${errmsg}" ]] && printf '      %s%s%s\n' "${C_RED}" "${errmsg}" "${C_RST}" >&2
  return 1
}

# pull_images IMAGE... — downloads one by one, one line per image
pull_images() {
  local total=$# idx=0 img lw=0 label failed=0
  for img in "$@"; do (( ${#img} > lw )) && lw=${#img}; done
  lw=$(( lw + ${#total} * 2 + 4 ))
  (( lw > 72 )) && lw=72
  for img in "$@"; do
    idx=$((idx + 1))
    label="$(printf '[%*d/%d] %s' "${#total}" "${idx}" "${total}" "${img}")"
    (( ${#label} > lw )) && label="${label:0:$((lw - 1))}…"
    pull_image_progress "${img}" "${label}" "${lw}" || failed=$((failed + 1))
  done
  return "${failed}"
}

# Escape for a sed replacement (/, &, \ and newline)
sed_escape() { printf '%s' "$1" | sed -e 's/[\/&|\\]/\\&/g'; }

# Reads a value from the existing .env (defaults when the script runs again)
env_get() {
  local key="$1"
  # A value entered earlier in this run ("Edit" on the review screen) wins
  if [[ "${HYDRA_EDIT_PASS:-0}" == "1" && -n "${!key:-}" ]]; then
    printf '%s' "${!key}"
    return 0
  fi
  hydra_env "${ENV_FILE}" "${key}" "${2:-}"
}

load_env() {
  [[ -f "${ENV_FILE}" ]] || die ".env not found — run Option 1 first."
  # Reads KEY=value literally (like docker compose), without executing anything: values with
  # a space (e.g. "OU=Service Accounts") must not be interpreted as a command.
  local line k v
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    k="${BASH_REMATCH[1]}"; v="${BASH_REMATCH[2]}"
    if [[ "${v}" =~ ^\"(.*)\"$ || "${v}" =~ ^\'(.*)\'$ ]]; then v="${BASH_REMATCH[1]}"; fi
    printf -v "${k}" '%s' "${v}"
    export "${k?}"
  done < "${ENV_FILE}"
}

# -----------------------------------------------------------------------------
# Prerequisites
# -----------------------------------------------------------------------------
check_prerequisites() {
  title "Checking prerequisites"
  local missing=0
  for cmd in docker openssl curl sed grep awk sha256sum; do
    if command -v "${cmd}" >/dev/null 2>&1; then
      ok "${cmd}"
    else
      err "Missing: ${cmd}"; missing=1
    fi
  done
  if docker compose version >/dev/null 2>&1; then
    ok "docker compose $(docker compose version --short 2>/dev/null || true)"
  else
    err "Docker Compose v2 missing"; missing=1
  fi
  if ! docker info >/dev/null 2>&1; then
    err "Docker daemon not running or no permission (use sudo)."
    missing=1
  fi
  [[ "${missing}" -eq 0 ]] || die "Install missing tools and retry."
}

# Components that run LOCALLY on the Hydra server instead of on separate servers:
# clickhouse, vllm, ollama   (.env HYDRA_LOCAL → offline-bundle/local.txt → none)
current_local() {
  local m=""
  if [[ -n "${HYDRA_LOCAL+x}" ]]; then
    m="${HYDRA_LOCAL}"
  elif [[ -f "${ENV_FILE}" ]]; then
    m="$(grep -E '^HYDRA_LOCAL=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- || true)"
  elif [[ -f "${BUNDLE_DIR}/local.txt" ]]; then
    m="$(head -n 1 "${BUNDLE_DIR}/local.txt")"
  fi
  printf '%s' "${m}"
}

has_local() { [[ ",$(current_local)," == *",$1,"* ]]; }

# Does Docker see an NVIDIA GPU (nvidia-container-toolkit)?
has_nvidia_gpu() {
  docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia && return 0
  command -v nvidia-ctk >/dev/null 2>&1 && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1
}

# vLLM model folder name from the Hugging Face name (Qwen/Qwen3.6-35B-A3B → Qwen3.6-35B-A3B)
hf_dir_name() { printf '%s' "${1##*/}"; }

vllm_model_present() { [[ -f "${MODELS_DIR}/hf/$(hf_dir_name "$1")/config.json" ]]; }

# Ollama manifest: models/ollama/models/manifests/registry.ollama.ai/<ns>/<name>/<tag>
ollama_model_present() {
  local ref="$1" name tag ns
  name="${ref%%:*}"; tag="latest"; [[ "${ref}" == *:* ]] && tag="${ref##*:}"
  ns="library"; if [[ "${name}" == */* ]]; then ns="${name%%/*}"; name="${name#*/}"; fi
  [[ -f "${MODELS_DIR}/ollama/models/manifests/registry.ollama.ai/${ns}/${name}/${tag}" ]]
}

# Image list: base images from versions.env + images of the chosen local components
list_images() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  grep -E '^[A-Z_]+_IMAGE=' "${VERSIONS_FILE}" | grep -vE '^(LLM_TUNNEL_|CLICKHOUSE_|VLLM_|OLLAMA_)' | cut -d= -f2-
  has_local clickhouse && printf '%s\n' "${CLICKHOUSE_IMAGE}"
  has_local vllm && printf '%s\n' "${VLLM_IMAGE}"
  has_local ollama && printf '%s\n' "${OLLAMA_IMAGE}"
  [[ "$(env_get LLM_TUNNEL "${LLM_TUNNEL:-off}")" == "on" ]] && printf '%s\n' "${LLM_TUNNEL_IMAGE}"
  return 0
}

# Choice of local components for the offline bundle (during installation collect_configuration chooses them)
choose_local_services() {
  local selected=() ai
  section "Local components (instead of separate servers)"
  hint "Recommended for production: ClickHouse and LLM on separate servers. Local is handy for testing or smaller sites."
  if confirm "Include a ClickHouse container (instead of a Storage server)?" \
       "$(has_local clickhouse && echo yes || echo no)"; then
    selected+=("clickhouse")
  fi
  local ai_default="none"
  has_local vllm && ai_default="vllm"
  has_local ollama && ai_default="ollama"
  choose ai "Local LLM (instead of an AI server)?" "${ai_default}" \
    "No — the LLM runs on an AI server|none" \
    "vLLM (NVIDIA GPU; fastest, recommended for H100/H200)|vllm" \
    "Ollama (GPU or CPU; simplest)|ollama"
  [[ "${ai}" != "none" ]] && selected+=("${ai}")
  HYDRA_LOCAL="$(IFS=,; printf '%s' "${selected[*]}")"
  export HYDRA_LOCAL
}

# Downloading the model for a local vLLM (Hugging Face format) into models/hf/<name>/
download_vllm_model() {
  local repo="$1" dir
  dir="$(hf_dir_name "${repo}")"
  mkdir -p "${MODELS_DIR}/hf"
  info "Downloading model ${repo} → models/hf/${dir}/ (tens of GB; this may take a while)"
  local tty=()
  [[ -t 1 ]] && tty=(-t)
  docker run --rm "${tty[@]}" -v "${MODELS_DIR}/hf:/models" --entrypoint sh "${VLLM_IMAGE}" -c '
    if command -v hf >/dev/null 2>&1; then
      exec hf download "$0" --local-dir "/models/$1"
    fi
    exec python3 -c "import sys; from huggingface_hub import snapshot_download as s; s(sys.argv[1], local_dir=sys.argv[2])" "$0" "/models/$1"
  ' "${repo}" "${dir}"
  vllm_model_present "${repo}"
}

# Downloading the model for a local Ollama into models/ollama/ (Ollama draws its own progress line)
download_ollama_model() {
  local ref="$1" cname="hydra-ollama-pull" _i
  mkdir -p "${MODELS_DIR}/ollama"
  docker rm -f "${cname}" >/dev/null 2>&1 || true
  docker run -d --rm --name "${cname}" -v "${MODELS_DIR}/ollama:/root/.ollama" "${OLLAMA_IMAGE}" >/dev/null
  for _i in $(seq 1 30); do
    docker exec "${cname}" ollama list >/dev/null 2>&1 && break
    sleep 1
  done
  info "Pulling Ollama model ${ref} → models/ollama/"
  local tty=() rc=0
  [[ -t 1 ]] && tty=(-t)
  docker exec "${tty[@]}" "${cname}" ollama pull "${ref}" || rc=$?
  docker stop "${cname}" >/dev/null 2>&1 || true
  [[ "${rc}" -eq 0 ]] && ollama_model_present "${ref}"
}

# =============================================================================
#  OPTION 2 — Offline bundle: downloading images and models, packing
# =============================================================================
option_online_staging() {
  title "Option 2: Offline bundle (for isolated operation or another machine)"
  hint "Run while the server is online. The bundle is used to reinstall without internet or move to another machine."
  check_prerequisites

  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  mkdir -p "${BUNDLE_DIR}"

  choose_local_services
  printf '%s\n' "${HYDRA_LOCAL}" > "${BUNDLE_DIR}/local.txt"

  section "Docker images"
  local img pull_list=()
  while read -r img; do
    [[ "${img}" == "${SUPERSET_IMAGE}" ]] && continue   # local image, built below
    pull_list+=("${img}")
  done < <(list_images)
  pull_images "${pull_list[@]}" \
    || die "Some pulls failed — check name/version in versions.env and internet access."

  run_step "Building Superset image with ClickHouse driver" \
    docker build --quiet \
      --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
      -t "${SUPERSET_IMAGE}" \
      "${SCRIPT_DIR}/config/superset" \
    || die "Superset image build failed."

  # --- Models for a local LLM (not in the .tar.gz; they stay in models/) ---
  if has_local vllm; then
    section "Model for local vLLM"
    local repo
    ask repo "Hugging Face model name" "$(env_get VLLM_HF_REPO Qwen/Qwen3.6-35B-A3B)" '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$'
    if vllm_model_present "${repo}"; then
      ok "Model already present: models/hf/$(hf_dir_name "${repo}")"
    else
      download_vllm_model "${repo}" || die "Model download failed."
      ok "models/hf/$(hf_dir_name "${repo}")"
    fi
    printf 'vllm %s\n' "${repo}" > "${BUNDLE_DIR}/models.txt"
  fi
  if has_local ollama; then
    section "Model for local Ollama"
    local oref
    ask oref "Ollama model (recommended ${OLLAMA_LOCAL_DEFAULT}, ~3.4 GB)" "$(env_get OLLAMA_MODEL "${OLLAMA_LOCAL_DEFAULT}")" '^[A-Za-z0-9._/:-]+$'
    if ollama_model_present "${oref}"; then
      ok "Model already present: ${oref}"
    else
      download_ollama_model "${oref}" || die "Model download failed."
      ok "models/ollama: ${oref}"
    fi
    printf 'ollama %s\n' "${oref}" > "${BUNDLE_DIR}/models.txt"
    if ollama_model_present "${EMBED_MODEL_DEFAULT}" || download_ollama_model "${EMBED_MODEL_DEFAULT}"; then
      ok "models/ollama: ${EMBED_MODEL_DEFAULT} (semantic memory)"
      printf 'ollama %s\n' "${EMBED_MODEL_DEFAULT}" >> "${BUNDLE_DIR}/models.txt"
    else
      warn "Embedding model ${EMBED_MODEL_DEFAULT} not downloaded — the memory will search by alert name only."
    fi
  fi

  section "gum TUI for offline install"
  local arch
  for arch in x86_64 arm64; do
    run_step "gum ${GUM_VERSION} (${arch})" gum_download "${arch}" \
      || warn "gum for ${arch} not downloaded — offline install will use text mode."
  done

  section "Offline bundle"
  local images=()
  while read -r img; do
    [[ "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue   # the built image is enough
    images+=("${img}")
  done < <(list_images)

  run_step "Packing ${#images[@]} images into offline-bundle/ (a few minutes)" \
    bash -c 'out="$1"; shift; docker save "$@" | gzip -1 > "${out}.tmp" && mv "${out}.tmp" "${out}"' \
      _ "${BUNDLE_FILE}" "${images[@]}" \
    || die "Packing failed (enough disk space?)."
  run_step "Computing sha256 checksum" \
    bash -c 'cd "$1" && sha256sum "$2" > "$2.sha256"' _ "${BUNDLE_DIR}" "$(basename "${BUNDLE_FILE}")"
  printf '%s\n' "${images[@]}" > "${BUNDLE_DIR}/images.txt"

  box "${GUM_OKC}" \
    "Offline bundle is ready" \
    "" \
    "  ${BUNDLE_FILE}" \
    "  $(du -h "${BUNDLE_FILE}" | cut -f1), ${#images[@]} images + gum TUI" \
    "  Local: ${HYDRA_LOCAL:-nothing (separate servers)}" \
    "" \
    "To move to another machine copy the WHOLE hydra-aiops/ folder" \
    "(including offline-bundle/, tools/ and models/)." \
    "" \
    "Offline install: Option 1"
}

# Loads images from the offline bundle if any is missing
load_offline_bundle_if_needed() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  if [[ -z "$(missing_images)" ]]; then
    ok "All Docker images are already loaded."
    return 0
  fi

  # 1) Offline bundle: load it if it contains at least one missing image
  if [[ -f "${BUNDLE_FILE}" ]]; then
    local in_bundle=0 img
    if [[ -f "${BUNDLE_DIR}/images.txt" ]]; then
      while read -r img; do
        grep -qxF "${img}" "${BUNDLE_DIR}/images.txt" && { in_bundle=1; break; }
      done < <(missing_images)
    else
      in_bundle=1
    fi
    if [[ "${in_bundle}" -eq 1 ]]; then
      if [[ -f "${BUNDLE_FILE}.sha256" ]]; then
        run_step "Verifying bundle integrity (sha256)" \
          bash -c 'cd "$1" && sha256sum -c --status "$2.sha256"' _ "${BUNDLE_DIR}" "$(basename "${BUNDLE_FILE}")" \
          || die "Bundle is corrupted (sha256 mismatch)."
      fi
      run_step "Loading images from the offline bundle (a few minutes)" \
        bash -c 'gunzip -c "$1" | docker load' _ "${BUNDLE_FILE}" \
        || die "Loading images failed."
    fi
  fi

  # 2) Whatever is still missing (e.g. a component chosen after the bundle was made) — from the internet
  local still=()
  mapfile -t still < <(missing_images)
  [[ "${#still[@]}" -eq 0 ]] && { ok "All Docker images are ready."; return 0; }

  if [[ -f "${BUNDLE_FILE}" ]]; then
    info "Not in the offline bundle (chosen after it was built) — pulling from the internet: ${#still[@]}"
  else
    info "No offline bundle — pulling the missing images from the internet."
  fi
  local pull_list=() build_superset=0
  for img in "${still[@]}"; do
    if [[ "${img}" == "${SUPERSET_IMAGE}" ]]; then build_superset=1; else pull_list+=("${img}"); fi
  done
  if [[ "${build_superset}" -eq 1 ]] && ! docker image inspect "${SUPERSET_BASE_IMAGE}" >/dev/null 2>&1; then
    pull_list+=("${SUPERSET_BASE_IMAGE}")
  fi
  if [[ "${#pull_list[@]}" -gt 0 ]]; then
    pull_images "${pull_list[@]}" \
      || die "Pull failed (no internet?). On a connected machine build a new offline bundle (Option 2) with the same components and copy the whole folder."
  fi
  if [[ "${build_superset}" -eq 1 ]]; then
    run_step "Building Superset image with ClickHouse driver" \
      docker build --quiet --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
        -t "${SUPERSET_IMAGE}" "${SCRIPT_DIR}/config/superset" \
      || die "Superset image build failed."
  fi
  hint "Tip: before isolating the server build a new offline bundle (Option 2) so it includes these images."
}

# Images needed for the current choice that are not in Docker (without the Superset base image)
missing_images() {
  local img
  while read -r img; do
    [[ -z "${img}" || "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue
    docker image inspect "${img}" >/dev/null 2>&1 || printf '%s\n' "${img}"
  done < <(list_images)
}

# =============================================================================
#  OPTION 1 — Installation and start
# =============================================================================

generate_secrets() {
  title "Secrets (Docker Secrets)"
  mkdir -p "${SECRETS_DIR}"
  chmod 700 "${SECRETS_DIR}"
  local name created=0
  for name in "${GENERATED_SECRETS[@]}"; do
    if [[ -s "${SECRETS_DIR}/${name}" ]]; then
      continue   # an existing secret is never overwritten (the databases would lose access)
    fi
    write_secret "${name}" "$(openssl rand -hex 32)"
    created=$((created + 1))
  done
  for name in "${MANUAL_SECRETS[@]}"; do
    [[ -f "${SECRETS_DIR}/${name}" ]] || write_secret "${name}" ""
  done
  # The NetBox token is entered after the first start (option 4)
  [[ -s "${SECRETS_DIR}/netbox_ro_token" ]] || write_secret netbox_ro_token "PENDING"
  chmod 700 "${SECRETS_DIR}"
  find "${SECRETS_DIR}" -maxdepth 1 -type f -exec chmod 644 {} +
  ok "New secrets generated: ${created} (existing ones kept)"
}

# The Zabbix web is always in the same folder as api_jsonrpc.php (e.g. http://10.20.0.10/zabbix),
# so the web URL is derived from the API URL — so the link in the portal and email does not lead to a wrong page.
_zbx_web_fix() {
  local api="${ZABBIX_API_URL:-}" web
  [[ "${api}" == */api_jsonrpc.php ]] || return 0
  web="${api%/api_jsonrpc.php}"
  if [[ "${web}" != "${ZABBIX_WEB_URL:-}" ]]; then
    ZABBIX_WEB_URL="${web}"
    info "Zabbix web URL (from the API URL): ${web}"
    return 1
  fi
  return 0
}

collect_configuration() {
  title "Environment settings (.env)"
  hint "Enter = accept the suggested value · Esc/Ctrl+C = abort"

  SKIPPED=()
  local re_ip='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
  local re_domain='^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$'
  local re_url='^https?://[^[:space:]]+$'
  local re_port='^[0-9]{1,5}$'

  section "Hydra server"
  ask HYDRA_DOMAIN "Base domain (e.g. hydra.example.lan)" "$(env_get HYDRA_DOMAIN hydra.example.lan)" "${re_domain}"
  local default_ip
  default_ip="$(env_get HYDRA_SERVER_IP "$(hostname -I 2>/dev/null | awk '{print $1}')")"
  ask HYDRA_SERVER_IP "IP address of this (Hydra) server" "${default_ip}" "${re_ip}"
  ask TZ "Time zone" "$(env_get TZ Europe/Belgrade)"

  # ---------------------------------------------------------------- AI / LLM
  section "AI model (LLM)"
  local ai_choice ai_default
  ai_default="$(env_get AI_MODE external)-$(env_get AI_ENGINE vllm)"
  [[ "$(env_get LLM_TUNNEL off)" == "on" ]] && ai_default="tunnel-vllm"
  choose ai_choice "Where does the LLM run?" "${ai_default}" \
    "Separate AI server — vLLM (recommended)|external-vllm" \
    "Separate AI server at another site (no route) — vLLM through a tunnel|tunnel-vllm" \
    "Separate AI server — Ollama|external-ollama" \
    "Locally on the Hydra server — vLLM container (NVIDIA GPU)|local-vllm" \
    "Locally on the Hydra server — Ollama container (GPU or CPU)|local-ollama"
  AI_MODE="${ai_choice%%-*}"; AI_ENGINE="${ai_choice#*-}"
  LLM_TUNNEL=off
  LLM_TUNNEL_PUBLIC_HOST="$(env_get LLM_TUNNEL_PUBLIC_HOST "")"
  LLM_TUNNEL_PORT="$(env_get LLM_TUNNEL_PORT 2222)"
  LLM_TUNNEL_TARGET="$(env_get LLM_TUNNEL_TARGET 127.0.0.1:8000)"
  VLLM_HF_REPO="$(env_get VLLM_HF_REPO Qwen/Qwen3.6-35B-A3B)"
  VLLM_MODEL_DIR="$(hf_dir_name "${VLLM_HF_REPO}")"
  OLLAMA_MODEL="$(env_get OLLAMA_MODEL "${OLLAMA_LOCAL_DEFAULT}")"
  OLLAMA_GPU="$(env_get OLLAMA_GPU true)"
  VLLM_TOOL_PARSER="$(env_get VLLM_TOOL_PARSER qwen3_coder)"
  VLLM_REASONING_PARSER="$(env_get VLLM_REASONING_PARSER qwen3)"
  VLLM_EXTRA_ARGS="$(env_get VLLM_EXTRA_ARGS "")"

  if [[ "${AI_MODE}" == "tunnel" ]]; then
    # The AI server connects OUT to Hydra (chisel); Hydra sees its model as llm-tunnel:18000.
    # Everything that depends on where Hydra runs is asked here, so a move only means option 1 again.
    AI_MODE="external"; AI_ENGINE="vllm"; LLM_TUNNEL=on
    hint "The AI server connects to Hydra; its site's firewall needs nothing. Hydra's site: one port to this server (docs/modules/llm-tunnel.md)."
    ask LLM_TUNNEL_PUBLIC_HOST "Address the AI server reaches Hydra at (public IP or name of Hydra's site)" \
      "${LLM_TUNNEL_PUBLIC_HOST}" '^[A-Za-z0-9.-]+$'
    ask LLM_TUNNEL_PORT "Port on that address, forwarded to this server (TCP)" "${LLM_TUNNEL_PORT}" "${re_port}"
    ask LLM_TUNNEL_TARGET "The model on the AI server, as seen there (host:port)" "${LLM_TUNNEL_TARGET}" \
      '^[A-Za-z0-9.-]+:[0-9]+$'
    AI_LLM_BASE_URL="http://llm-tunnel:18000/v1"
    local prev_model; prev_model="$(env_get AI_LLM_MODEL "")"
    [[ "$(env_get LLM_TUNNEL off)" == "on" ]] || prev_model=""
    hint "The model list is not reachable before the tunnel is up: type the name as the AI server's /v1/models shows it."
    ask AI_LLM_MODEL "Model name" "${prev_model}" '^[^[:space:]]+$'
  elif [[ "${AI_MODE}" == "external" ]]; then
    local ai_ip ai_port ai_port_default=8000
    [[ "${AI_ENGINE}" == "ollama" ]] && ai_port_default=11434
    ai_ip="$(env_get AI_LLM_BASE_URL "" | sed -E 's#^https?://([^:/]+).*#\1#')"
    [[ "${ai_ip}" == "llm" ]] && ai_ip=""
    ai_port="$(env_get AI_LLM_BASE_URL "" | sed -nE 's#^https?://[^:/]+:([0-9]+).*#\1#p')"
    [[ "$(env_get AI_ENGINE vllm)" != "${AI_ENGINE}" ]] && ai_port=""
    ask AI_IP "AI server IP address" "${ai_ip}" "?${re_ip}"
    if [[ -z "${AI_IP}" ]]; then
      AI_LLM_BASE_URL=""; AI_LLM_MODEL=""
      skipped "AI server"
    else
    ask AI_PORT "Port (vLLM 8000, Ollama 11434)" "${ai_port:-${ai_port_default}}" "${re_port}"
    AI_LLM_BASE_URL="http://${AI_IP}:${AI_PORT}/v1"
    # The user picks the model: the list of models the AI server really offers (/v1/models)
    local prev_model models_json found=() m
    prev_model="$(env_get AI_LLM_MODEL "")"
    [[ "$(env_get AI_ENGINE vllm)" != "${AI_ENGINE}" || "$(env_get AI_MODE external)" != "external" ]] && prev_model=""
    models_json="$(curl -fsS --max-time 5 "${AI_LLM_BASE_URL}/models" 2>/dev/null || true)"
    while IFS= read -r m; do
      [[ -n "${m}" ]] && found+=("${m}")
    done < <(grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]+"' <<< "${models_json}" | sed -E 's/.*"([^"]+)"$/\1/')
    if [[ "${#found[@]}" -gt 0 ]]; then
      ok "AI server responds, models: ${#found[@]}"
      local opts=() pick sel="${prev_model}"
      [[ " ${found[*]} " == *" ${sel} "* ]] || sel="${found[0]}"
      for m in "${found[@]}"; do opts+=("${m}|${m}"); done
      opts+=("Another model — type the name|__other__")
      choose pick "Which model should HolmesGPT use?" "${sel}" "${opts[@]}"
      if [[ "${pick}" == "__other__" ]]; then
        ask AI_LLM_MODEL "Model name" "${prev_model}" '^[^[:space:]]+$'
      else
        AI_LLM_MODEL="${pick}"
      fi
    else
      warn "AI server does not respond at ${AI_LLM_BASE_URL}/models — enter the model name manually"
      ask AI_LLM_MODEL "Model name (as returned by /v1/models)" \
        "${prev_model}" '?^[^[:space:]]+$'
      [[ -z "${AI_LLM_MODEL}" ]] && skipped "model name"
    fi
    fi
    if [[ "${AI_ENGINE}" == "ollama" ]]; then
      hint "Ollama server: set OLLAMA_CONTEXT_LENGTH (e.g. 131072) and OLLAMA_HOST=0.0.0.0, otherwise the context is too small."
    fi
  elif [[ "${AI_ENGINE}" == "vllm" ]]; then
    has_nvidia_gpu || warn "Docker does not see an NVIDIA GPU (nvidia-container-toolkit). The vLLM container will not start."
    ask VLLM_HF_REPO "Hugging Face model name (folder in models/hf/)" "${VLLM_HF_REPO}" '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$'
    VLLM_MODEL_DIR="$(hf_dir_name "${VLLM_HF_REPO}")"
    if vllm_model_present "${VLLM_HF_REPO}"; then
      ok "Model present: models/hf/${VLLM_MODEL_DIR}"
    else
      warn "Model missing in models/hf/${VLLM_MODEL_DIR}/ — it is downloaded before start (internet needed) or bring it with the offline bundle."
    fi
    AI_LLM_MODEL="${VLLM_HF_REPO}"
    AI_LLM_BASE_URL="http://llm:8000/v1"
  else
    hint "Local Ollama: a small model up to ~4 GB with tool calling is recommended (${OLLAMA_LOCAL_DEFAULT}, ~3.4 GB)."
    ask OLLAMA_MODEL "Ollama model" "${OLLAMA_MODEL}" '^[A-Za-z0-9._/:-]+$'
    local gpu_default="false"
    has_nvidia_gpu && gpu_default="true"
    [[ -n "$(env_get OLLAMA_GPU "")" ]] && gpu_default="$(env_get OLLAMA_GPU)"
    choose OLLAMA_GPU "Ollama on GPU?" "${gpu_default}" \
      "Yes — NVIDIA GPU (recommended)|true" \
      "No — CPU only (works, but investigations take much longer)|false"
    if [[ "${OLLAMA_GPU}" == "true" ]] && ! has_nvidia_gpu; then
      warn "Docker does not see an NVIDIA GPU — the GPU Ollama container will not start."
    fi
    if ollama_model_present "${OLLAMA_MODEL}"; then
      ok "Model present: ${OLLAMA_MODEL}"
    else
      warn "Model ${OLLAMA_MODEL} missing in models/ollama/ — it is pulled before start (internet needed)."
    fi
    AI_LLM_MODEL="${OLLAMA_MODEL}"
    AI_LLM_BASE_URL="http://llm:11434/v1"
  fi
  local ctx_default=131072
  # Small local model: smaller context = much less RAM (KV cache)
  # Ollama on CPU: 16384 (less RAM; with OLLAMA_NUM_PARALLEL=1 about 4× smaller KV cache); on GPU 32768.
  if [[ "${AI_MODE}" == "local" && "${AI_ENGINE}" == "ollama" ]]; then
    ctx_default=32768
    [[ "${OLLAMA_GPU}" != "true" ]] && ctx_default=16384
  fi
  if [[ "$(env_get AI_MODE external)-$(env_get AI_ENGINE vllm)" == "${AI_MODE}-${AI_ENGINE}" ]]; then
    local ctx_old; ctx_old="$(env_get AI_MAX_CONTEXT "${ctx_default}")"
    # Old default (32768) for Ollama on CPU → new (16384)
    if [[ ! ( "${ctx_default}" == "16384" && "${ctx_old}" == "32768" ) ]]; then ctx_default="${ctx_old}"; fi
  fi
  ask AI_MAX_CONTEXT "Max context tokens" "${ctx_default}" '^[0-9]+$'
  # How many AI analyses run at once: a CPU model does one; a GPU server (vLLM, Ollama on GPU) 2–4
  local par_default=2
  [[ "${AI_MODE}" == "local" && "${AI_ENGINE}" == "ollama" && "${OLLAMA_GPU:-false}" != "true" ]] && par_default=1
  par_default="$(env_get HOLMES_PORTAL_PARALLEL "${par_default}")"
  hint "AI analyses at once: 1 for a CPU model; 2–4 with a GPU, up to 8 on a big one (later: hydra ai parallel <1-8>)."
  ask HOLMES_PORTAL_PARALLEL "AI analyses at once (1-8)" "${par_default}" '^[1-8]$'

  # ---------------------------------------------------------------- Second server
  section "Second Hydra server (optional)"
  hint "A STANDBY server keeps Hydra stopped and gets a copy of the primary every 15 min; when the primary is lost: hydra standby promote. Later too: hydra standby setup <primary>."
  local sb_default=""
  [[ "$(env_get HYDRA_ROLE single)" == "standby" ]] && sb_default="$(env_get STANDBY_PEER '')"
  HYDRA_ROLE_NEW="$(env_get HYDRA_ROLE single)"
  ask STANDBY_OF "This is the standby of (primary IP or name; empty = no, this is the primary or the only one)" "${sb_default}" '?^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$'
  [[ -z "${STANDBY_OF}" && "${HYDRA_ROLE_NEW}" == "standby" ]] && HYDRA_ROLE_NEW=single   # no longer a standby

  # ---------------------------------------------------------------- ClickHouse
  section "Archive (ClickHouse)"
  local ch_default="external"
  [[ "$(env_get CLICKHOUSE_MODE external)" == "local" ]] && ch_default="local"
  choose CLICKHOUSE_MODE "Where does ClickHouse run?" "${ch_default}" \
    "Separate Storage server (recommended for production)|external" \
    "Container on the Hydra server|local"
  if [[ "${CLICKHOUSE_MODE}" == "external" ]]; then
    local ch_host_default
    ch_host_default="$(env_get CLICKHOUSE_HOST "")"
    [[ "${ch_host_default}" == "clickhouse" ]] && ch_host_default=""
    ask CLICKHOUSE_HOST "Storage server IP address" "${ch_host_default}" "?${re_ip}"
    if [[ -z "${CLICKHOUSE_HOST}" ]]; then
      CLICKHOUSE_HTTP_PORT="8123"
      skipped "Storage server (ClickHouse)"
    else
      choose CLICKHOUSE_SECURE "Connection to the Storage server" "$(env_get CLICKHOUSE_SECURE false)" \
        "HTTPS — encrypted (recommended for production; usually port 8443)|true" \
        "HTTP — not encrypted (lab only; usually port 8123)|false"
      local ch_port_default=8123; [[ "${CLICKHOUSE_SECURE}" == "true" ]] && ch_port_default=8443
      ask CLICKHOUSE_HTTP_PORT "ClickHouse HTTP(S) port" "$(env_get CLICKHOUSE_HTTP_PORT "${ch_port_default}")" "${re_port}"
    fi
    CLICKHOUSE_DATA_DIR=""
  else
    CLICKHOUSE_HOST="clickhouse"; CLICKHOUSE_HTTP_PORT="8123"; CLICKHOUSE_SECURE="false"
    ask CLICKHOUSE_DATA_DIR "Data folder (empty = Docker volume; e.g. /data/clickhouse on a large disk)" \
      "$(env_get CLICKHOUSE_DATA_DIR "")" '^(|/[^[:space:]]*)$'
  fi

  section "Zabbix 7.0"
  ask ZABBIX_WEB_URL "Zabbix web URL (e.g. https://zabbix.example.lan)" "$(env_get ZABBIX_WEB_URL)" "?${re_url}"
  ZABBIX_WEB_URL="${ZABBIX_WEB_URL%/}"
  if [[ -z "${ZABBIX_WEB_URL}" ]]; then
    ZABBIX_API_URL=""; ZABBIX_ORIGIN=""; ZABBIX_API_PATH=""
    ZABBIX_VERIFY_SSL="$(env_get ZABBIX_VERIFY_SSL true)"; ZABBIX_SOURCE_CIDRS=""
    skipped "Zabbix"
  else
  ask ZABBIX_API_URL "Full Zabbix API URL" "$(env_get ZABBIX_API_URL "${ZABBIX_WEB_URL}/api_jsonrpc.php")" "${re_url}"
  _zbx_web_fix || true
  ZABBIX_ORIGIN="$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
  ZABBIX_API_PATH="/$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^https?://[^/]+/?##')"
  choose ZABBIX_VERIFY_SSL "Zabbix TLS certificate verification" "$(env_get ZABBIX_VERIFY_SSL true)" \
    "Yes — verify (recommended; put the CA into certs/trusted/)|true" \
    "No — self-signed certificate|false"
  # Default: the IP address from the Zabbix API URL (the webhook is usually sent by the Zabbix server itself)
  local zbx_ip_default=""
  [[ "${ZABBIX_API_URL:-}" =~ ^https?://([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)([:/]|$) ]] && zbx_ip_default="${BASH_REMATCH[1]}"
  ask ZABBIX_SOURCE_CIDRS "IP/CIDR the Zabbix webhook comes from (comma separated)" \
    "$(env_get ZABBIX_SOURCE_CIDRS "${zbx_ip_default}")" '?^[0-9./,:a-fA-F ]+$'
  ZABBIX_SOURCE_CIDRS="${ZABBIX_SOURCE_CIDRS// /}"
  [[ -z "${ZABBIX_SOURCE_CIDRS}" ]] && skipped "Zabbix webhook (source IPs)"
  fi

  section "Log senders"
  ask LOG_SOURCE_CIDRS "Who may send syslog/JSON logs to Hydra (IPs or networks, comma separated)" \
    "$(env_get LOG_SOURCE_CIDRS "")" '?^[0-9./,:a-fA-F ]+$' \
    "empty = every device in the network; e.g. 10.10.0.0/16,10.20.0.10"
  LOG_SOURCE_CIDRS="${LOG_SOURCE_CIDRS// /}"
  LOG_MAX_PER_MIN_PER_SOURCE="$(env_get LOG_MAX_PER_MIN_PER_SOURCE 30000)"

  section "Email (SMTP)"
  ask SMTP_HOST "SMTP server" "$(env_get SMTP_HOST)" "?${re_domain}"
  if [[ -z "${SMTP_HOST}" ]]; then
    SMTP_PORT="$(env_get SMTP_PORT 587)"; SMTP_ENCRYPTION="$(env_get SMTP_ENCRYPTION TLS)"; SMTP_USER=""
    skipped "SMTP"
  else
  ask SMTP_PORT "SMTP port" "$(env_get SMTP_PORT 587)" "${re_port}"
  choose SMTP_ENCRYPTION "SMTP encryption" "$(env_get SMTP_ENCRYPTION TLS)" \
    "STARTTLS (port 587)|TLS" \
    "SSL/TLS (port 465)|SSL" \
    "None (port 25, internal relay only)|None"
  ask SMTP_USER "SMTP user (empty = no auth)" "$(env_get SMTP_USER "")"
  if [[ -n "${SMTP_USER}" ]]; then
    # Right here, next to the user (it used to come only at the end, in "Passwords and tokens")
    if [[ "${SMTP_HOST}" == "smtp.gmail.com" ]]; then
      hint "Gmail: the 16-letter App Password (myaccount.google.com/apppasswords), NOT the normal Gmail password"
    fi
    ask_secret smtp_password "SMTP password" 1
    if [[ "${SMTP_HOST}" == "smtp.gmail.com" && -s "${SECRETS_DIR}/smtp_password" ]]; then
      # Google shows the App Password in groups of 4 ("abcd efgh ijkl mnop"); it is used without spaces
      write_secret smtp_password "$(tr -d '[:space:]' < "${SECRETS_DIR}/smtp_password")"
    fi
    SMTP_PASSWORD_ASKED=1
  fi
  fi
  local from_default="hydra-aiops@${HYDRA_DOMAIN#*.}"
  # Gmail sends only as the signed-in account
  [[ "${SMTP_HOST}" == "smtp.gmail.com" && -n "${SMTP_USER}" ]] && from_default="${SMTP_USER}"
  ask MAIL_FROM "Sender (From)" "$(env_get MAIL_FROM "${from_default}")" '^[^@[:space:]]+@[^@[:space:]]+$'
  if [[ "${SMTP_HOST}" == "smtp.gmail.com" && -n "${SMTP_USER}" && "${MAIL_FROM}" != "${SMTP_USER}" ]]; then
    warn "Gmail replaces the sender with ${SMTP_USER} — use that address as the sender"
  fi
  ask MAIL_TO "AI report recipients (comma separated)" "$(env_get MAIL_TO)" '?^[^[:space:]]+@[^[:space:]]+$'
  MAIL_TO="${MAIL_TO// /}"
  [[ -z "${MAIL_TO}" ]] && skipped "email recipients"
  [[ -n "${SMTP_HOST}" ]] && hint "After saving, check it with: hydra test email"

  section "Active Directory"
  ask LDAP_URL "Domain controller LDAPS URL (e.g. ldaps://dc01.example.lan:636)" \
    "$(env_get LDAP_URL "")" '?^ldaps?://.+$' \
    "empty = skip; sign in with a local admin account until AD is connected"
  LDAP_USERS_GROUP="$(env_get LDAP_USERS_GROUP Hydra-Users)"
  LDAP_ADMINS_GROUP="$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  HYDRA_SUPERADMINS_GROUP="$(env_get HYDRA_SUPERADMINS_GROUP Hydra-SuperAdmins)"
  if [[ -z "${LDAP_URL}" ]]; then
    LDAP_TLS_SERVER_NAME=""; LDAP_TLS_SKIP_VERIFY="false"; LDAP_BASE_DN=""; LDAP_BIND_USER=""; LDAP_START_TLS=false
    skipped "Active Directory (local admin account)"
    ask HYDRA_ADMIN_USER "Local admin username" "$(env_get HYDRA_ADMIN_USER admin)" '^[A-Za-z0-9._-]+$'
  else
  LDAP_TLS_SERVER_NAME="$(printf '%s' "${LDAP_URL}" | sed -E 's#^ldaps?://([^:/]+).*#\1#')"
  # ldap:// without TLS would send AD passwords unencrypted → StartTLS is then always on
  if [[ "${LDAP_URL}" == ldap://* ]]; then
    LDAP_START_TLS=true
    hint "ldap:// → StartTLS enabled (passwords are never sent unencrypted). Recommended: ldaps://…:636"
  else
    LDAP_START_TLS=false
  fi
  choose LDAP_TLS_SKIP_VERIFY "Domain controller certificate verification" "$(env_get LDAP_TLS_SKIP_VERIFY false)" \
    "Verify (recommended; put the CA into certs/trusted/)|false" \
    "Do not verify (testing only)|true"
  ask LDAP_BASE_DN "Base DN (DC=example,DC=lan)" "$(env_get LDAP_BASE_DN)" '^.+=.+$'
  ask LDAP_BIND_USER "Service account DN for AD reads" "$(env_get LDAP_BIND_USER "CN=svc-hydra,OU=Service Accounts,${LDAP_BASE_DN}")" '^.+=.+$'
  ask LDAP_USERS_GROUP "AD users group (L2/L3)" "$(env_get LDAP_USERS_GROUP Hydra-Users)"
  ask LDAP_ADMINS_GROUP "AD admins group" "$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  ask HYDRA_SUPERADMINS_GROUP "AD super admins group (Settings, users)" "$(env_get HYDRA_SUPERADMINS_GROUP Hydra-SuperAdmins)"
  ask HYDRA_ADMIN_USER "AD username of the first admin (sAMAccountName)" "$(env_get HYDRA_ADMIN_USER)" '^[A-Za-z0-9._-]+$'
  fi
  # Two-factor sign-in: TOTP app on the phone (works offline, needs only a correct server clock)
  choose HYDRA_2FA "Two-factor sign-in (code from a phone app, works offline)" "$(env_get HYDRA_2FA off)" \
    "Off — password only|off" \
    "Admins: Settings and the admin tasks|admin" \
    "Everyone, everywhere|all"

  section "PostgreSQL"
  local pg_default="local" pg_choice
  [[ "$(env_get COMPOSE_PROFILES localdb)" == *localdb* ]] || pg_default="external"
  choose pg_choice "Where does PostgreSQL run?" "${pg_default}" \
    "Container on the Hydra server (simplest)|local" \
    "Existing DB server|external"
  if [[ "${pg_choice}" == "local" ]]; then
    PG_LOCAL="true"; PG_HOST="postgres"; PG_PORT="5432"
  else
    PG_LOCAL="false"
    local pg_host_default
    pg_host_default="$(env_get PG_HOST "")"; [[ "${pg_host_default}" == "postgres" ]] && pg_host_default=""
    ask PG_HOST "DB server IP address" "${pg_host_default}" "?${re_ip}" \
      "empty = use a container on the Hydra server for now"
    if [[ -z "${PG_HOST}" ]]; then
      PG_LOCAL="true"; PG_HOST="postgres"; PG_PORT="5432"
      info "No DB server entered — using a PostgreSQL container for now."
    else
      ask PG_PORT "PostgreSQL port" "$(env_get PG_PORT 5432)" "${re_port}"
    fi
  fi

  section "NetBox"
  local nb_choice
  choose nb_choice "Which NetBox does Hydra use?" "$(env_get NETBOX_MODE local)" \
    "New NetBox container on the Hydra server|local" \
    "Existing NetBox outside Docker (read-only via API)|external"
  if [[ "${nb_choice}" == "local" ]]; then
    NETBOX_MODE="local"
    NETBOX_URL="http://netbox-api:8083"
    NETBOX_WEB_URL="https://netbox.${HYDRA_DOMAIN}"
    NETBOX_VERIFY_SSL="true"
  else
    NETBOX_MODE="external"
    local nb_url_default
    nb_url_default="$(env_get NETBOX_URL "")"
    [[ "${nb_url_default}" == http://netbox:8080 || "${nb_url_default}" == http://netbox-api:8083 ]] && nb_url_default=""
    ask NETBOX_URL "URL of the existing NetBox (e.g. https://netbox.example.lan)" "${nb_url_default}" "?${re_url}" \
      "empty = use a NetBox container on the Hydra server for now"
    NETBOX_URL="${NETBOX_URL%/}"
  fi
  if [[ "${nb_choice}" == "external" && -z "${NETBOX_URL}" ]]; then
    info "No NetBox URL entered — using a NetBox container for now."
    nb_choice="local"
    NETBOX_MODE="local"; NETBOX_URL="http://netbox-api:8083"
    NETBOX_WEB_URL="https://netbox.${HYDRA_DOMAIN}"; NETBOX_VERIFY_SSL="true"
  elif [[ "${nb_choice}" == "external" ]]; then
    NETBOX_WEB_URL="${NETBOX_URL}"
    choose NETBOX_VERIFY_SSL "NetBox TLS certificate verification" "$(env_get NETBOX_VERIFY_SSL true)" \
      "Yes — verify (recommended; put the CA into certs/trusted/)|true" \
      "No — self-signed certificate|false"
    # Quick reachability check (the API returns 403 without a token — that also means it works)
    local nb_code nb_curl=(-s -o /dev/null -w '%{http_code}' --max-time 8)
    [[ "${NETBOX_VERIFY_SSL}" == "false" ]] && nb_curl+=(-k)
    nb_code="$(curl "${nb_curl[@]}" "${NETBOX_URL}/api/status/" 2>/dev/null || true)"
    if [[ "${nb_code}" =~ ^(200|401|403)$ ]]; then
      ok "NetBox API responds (HTTP ${nb_code})"
    else
      warn "NetBox API does not respond right now (HTTP ${nb_code:-000}) — check URL and firewall"
    fi
  fi

  # Container profiles
  local profiles=()
  [[ "${PG_LOCAL}" == "true" ]] && profiles+=("localdb")
  [[ "${NETBOX_MODE}" == "local" ]] && profiles+=("localnetbox")
  local locals=()
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then profiles+=("localch"); locals+=("clickhouse"); fi
  if [[ "${AI_MODE}" == "local" ]]; then
    locals+=("${AI_ENGINE}")
    if [[ "${AI_ENGINE}" == "vllm" ]]; then profiles+=("localvllm")
    elif [[ "${OLLAMA_GPU}" == "true" ]]; then profiles+=("localollama")
    else profiles+=("localollamacpu"); fi
  fi
  [[ "${LLM_TUNNEL:-off}" == "on" ]] && profiles+=("llmtunnel")
  COMPOSE_PROFILES="$(IFS=,; printf '%s' "${profiles[*]}")"
  HYDRA_LOCAL="$(IFS=,; printf '%s' "${locals[*]}")"
  export HYDRA_LOCAL

  section "Kubernetes (optional)"
  K8S_ENABLED="$(env_get K8S_ENABLED false)"
  if confirm "Should HolmesGPT get read-only Kubernetes access?" \
       "$([[ "${K8S_ENABLED}" == "true" ]] && echo yes || echo no)"; then
    local kpath
    ask kpath "Path to read-only kubeconfig (ClusterRole view)" "${SECRETS_DIR}/kubeconfig"
    if [[ -s "${kpath}" ]]; then
      if [[ "$(realpath "${kpath}")" != "$(realpath "${SECRETS_DIR}/kubeconfig")" ]]; then
        install -m 600 "${kpath}" "${SECRETS_DIR}/kubeconfig"
      fi
      K8S_ENABLED="true"
    else
      warn "File not found — Kubernetes stays disabled."
      K8S_ENABLED="false"
    fi
  else
    K8S_ENABLED="false"
  fi

  section "Docker networks"
  hint "One FREE /24 in your company (ask the network team). Otherwise Docker takes 172.17–172.31 and hosts in those ranges become unreachable from Hydra."
  while true; do
    ask HYDRA_DOCKER_NET "First three octets (e.g. 192.168.252 → 192.168.252.0/24)" \
      "$(env_get HYDRA_DOCKER_NET 192.168.252)" '^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'
    valid_net24 "${HYDRA_DOCKER_NET}" || { warn "Invalid address."; continue; }
    if ip -4 -o addr show 2>/dev/null | grep -vE ' (docker0|br-[0-9a-f]+) ' | grep -q " ${HYDRA_DOCKER_NET//./\\.}\."; then
      warn "This server already has an address in ${HYDRA_DOCKER_NET}.0/24 — choose another range."
      continue
    fi
    break
  done

  section "SIEM — copy of logs for the security team (optional)"
  hint "Vector sends a copy of all logs (JSON lines) to the SIEM. Nothing depends on it: if it is down, Hydra keeps working."
  ask SIEM_ENDPOINT "SIEM address host:port (empty = no SIEM)" \
    "$(env_get SIEM_ENDPOINT)" '?^[A-Za-z0-9._-]+:[0-9]{1,5}$'
  SIEM_ENABLED="false"; SIEM_PROTOCOL="$(env_get SIEM_PROTOCOL tcp)"; SIEM_CA_FILE="$(env_get SIEM_CA_FILE)"
  if [[ -n "${SIEM_ENDPOINT}" ]]; then
    SIEM_ENABLED="true"
    choose SIEM_PROTOCOL "Protocol to the SIEM" "${SIEM_PROTOCOL}" \
      "TLS (recommended)|tls" \
      "Plain TCP (closed network only)|tcp"
    if [[ "${SIEM_PROTOCOL}" == "tls" ]]; then
      ask SIEM_CA_FILE "SIEM CA certificate in certs/trusted/ (empty = system)" \
        "${SIEM_CA_FILE}" '?^[A-Za-z0-9._-]+$'
    fi
  else
    skipped "SIEM"
  fi
}

collect_manual_secrets() {
  title "Passwords and tokens (stored only in secrets/)"
  hint "Empty + Enter = skip (enter later by rerunning Option 1)"
  if [[ -n "${ZABBIX_API_URL}" ]]; then
    ask_secret zabbix_api_token "Zabbix API token (user with *.get permissions)" 1
  fi
  if [[ -n "${LDAP_URL}" ]]; then
    ask_secret ldap_bind_password "AD service account password" 1
  fi
  if [[ -n "${SMTP_USER}" && -z "${SMTP_PASSWORD_ASKED:-}" ]]; then
    ask_secret smtp_password "SMTP password" 1
  fi
  ask_secret llm_api_key "vLLM API key (Enter if none)" 1
}

# Table of all settings before writing; returns 0 = save, 1 = edit
review_configuration() {
  title "Settings review"
  local sk llm ch smtp ad
  sk="— skipped"
  if [[ "${AI_MODE}" == "local" ]]; then
    llm="local: ${AI_ENGINE}$([[ "${AI_ENGINE}" == "ollama" && "${OLLAMA_GPU}" != "true" ]] && printf ' (CPU)')"
  elif [[ -n "${AI_LLM_BASE_URL}" ]]; then
    llm="AI server (${AI_ENGINE}): ${AI_LLM_BASE_URL}"
  else
    llm="${sk}"
  fi
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then
    ch="container${CLICKHOUSE_DATA_DIR:+ (${CLICKHOUSE_DATA_DIR})}"
  elif [[ -n "${CLICKHOUSE_HOST}" ]]; then
    ch="${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}"
  else
    ch="${sk}"
  fi
  if [[ -n "${SMTP_HOST}" ]]; then smtp="${SMTP_HOST}:${SMTP_PORT} (${SMTP_ENCRYPTION})"; else smtp="${sk}"; fi
  if [[ -n "${LDAP_URL}" ]]; then ad="${LDAP_URL}"; else ad="${sk} (local admin account)"; fi
  local rows=(
    "Base domain|${HYDRA_DOMAIN}"
    "Hydra server IP|${HYDRA_SERVER_IP}"
    "LLM|${llm}"
    "Model|${AI_LLM_MODEL:-${sk}} (ctx ${AI_MAX_CONTEXT})"
    "ClickHouse|${ch}"
    "Zabbix API|${ZABBIX_API_URL:-${sk}}"
    "Zabbix webhook from|${ZABBIX_SOURCE_CIDRS:-${sk}}"
    "SMTP|${smtp}"
    "Email recipients|${MAIL_TO:-${sk}}"
    "Active Directory|${ad}"
    "Base DN|${LDAP_BASE_DN:-—}"
    "Groups|${LDAP_USERS_GROUP}, ${LDAP_ADMINS_GROUP}"
    "First admin|${HYDRA_ADMIN_USER}"
    "PostgreSQL|$([[ "${PG_LOCAL}" == "true" ]] && printf '%s' "container" || printf '%s:%s' "${PG_HOST}" "${PG_PORT}")"
    "NetBox|$([[ "${NETBOX_MODE}" == "local" ]] && printf '%s' "container" || printf '%s' "${NETBOX_URL}")"
    "Kubernetes|$([[ "${K8S_ENABLED}" == "true" ]] && printf '%s' "yes (read-only)" || printf '%s' "no")"
    "Docker networks|${HYDRA_DOCKER_NET}.0/24"
    "SIEM|$([[ "${SIEM_ENABLED}" == "true" ]] && printf '%s (%s)' "${SIEM_ENDPOINT}" "${SIEM_PROTOCOL}" || printf '%s' "${sk}")"
  )
  if [[ -n "${GUM}" ]]; then
    printf '%s\n' "${rows[@]}" | "${GUM}" table --print --separator "|" --border rounded \
      --border.foreground "${GUM_ACCENT}" --header.foreground "${GUM_ACCENT}" --cell.foreground "${GUM_OKC}" --columns "Setting,Value"
  else
    local r
    for r in "${rows[@]}"; do printf '  %-22s %s\n' "${r%%|*}" "${r#*|}"; done
  fi
  local action
  choose action "What next?" "save" \
    "Save and continue|save" \
    "Edit settings|edit" \
    "Cancel (nothing is written)|cancel"
  case "${action}" in
    save)   return 0 ;;
    edit)   return 1 ;;
    *)      ui_abort ;;
  esac
}

write_env_file() {
  title "Writing .env"
  [[ -f "${ENV_FILE}" ]] && cp -p "${ENV_FILE}" "${ENV_FILE}.bak"
  # The AI answer must fit into the context together with the question and the data:
  # small local model → 4096 tokens for the answer, otherwise 16384.
  local ai_max_output=16384 ollama_parallel=4 silent_min ai_steps=30
  # A value Option 1 does not ask about: keep the existing one (before .env is rewritten)
  silent_min="$(env_get SILENT_LOG_MINUTES 60)"
  if [[ "${AI_MODE}" == "local" && "${AI_ENGINE}" == "ollama" ]]; then
    ai_max_output=4096
    [[ "${OLLAMA_GPU}" != "true" ]] && { ollama_parallel=1; ai_steps=15; }
  fi
  # Settings that Option 1 does not ask about: keep the current values (read BEFORE .env is rewritten)
  local keep_ai_max_steps keep_ai_max_run keep_zbx_sync_min keep_zbx_sync_sev keep_alert_dedup_minutes keep_backup_dir keep_backup_keep keep_backup_daily keep_backup_on_update keep_backup_clickhouse_logs
  keep_ai_max_steps="$(env_get AI_MAX_STEPS "${ai_steps}")"
  keep_alert_dedup_minutes="$(env_get ALERT_DEDUP_MINUTES 15)"
  keep_ai_max_run="$(env_get AI_MAX_RUN_MINUTES 30)"
  local keep_ai_light keep_ai_light_steps keep_ai_light_ctx keep_ai_light_out keep_ai_light_tool
  keep_ai_light="$(env_get AI_LIGHT off)"; keep_ai_light_steps="$(env_get AI_LIGHT_STEPS 3)"
  keep_ai_light_ctx="$(env_get AI_LIGHT_CONTEXT 6144)"; keep_ai_light_out="$(env_get AI_LIGHT_OUTPUT 2048)"
  keep_ai_light_tool="$(env_get AI_LIGHT_TOOL_TOKENS 700)"
  keep_zbx_sync_min="$(env_get ZABBIX_SYNC_MINUTES 1)"
  keep_zbx_sync_sev="$(env_get ZABBIX_SYNC_SEVERITY warning)"
  local keep_log_min_sev
  keep_log_min_sev="$(env_get LOG_MIN_SEVERITY info)"
  keep_log_anomaly="$(env_get LOG_ANOMALY on)"
  keep_ai_memory="$(env_get AI_MEMORY on)"
  keep_log_anomaly_ignore="$(env_get LOG_ANOMALY_IGNORE "")"
  keep_backup_dir="$(env_get BACKUP_DIR /var/backups/hydra)"
  keep_backup_keep="$(env_get BACKUP_KEEP 7)"
  keep_backup_daily="$(env_get BACKUP_DAILY true)"
  keep_backup_on_update="$(env_get BACKUP_ON_UPDATE true)"
  keep_backup_clickhouse_logs="$(env_get BACKUP_CLICKHOUSE_LOGS false)"
  # Lines added by hand (e.g. MEM_CLICKHOUSE=8g, HOLMES_PORTAL_PARALLEL) are kept too
  local old_env=""
  [[ -f "${ENV_FILE}" ]] && old_env="$(cat "${ENV_FILE}")"
  (
    umask 077
    cat > "${ENV_FILE}" <<EOF
# =============================================================================
#  Hydra AIOps — .env (generated by install.sh $(date '+%Y-%m-%d %H:%M'))
#  NO PASSWORDS HERE — all secrets are in secrets/ (Docker Secrets).
# =============================================================================
COMPOSE_PROJECT_NAME=hydra-aiops
TZ=${TZ}
HYDRA_DOMAIN=${HYDRA_DOMAIN}
HYDRA_SERVER_IP=${HYDRA_SERVER_IP}

# LLM: AI_MODE = external (AI server) | local (container); AI_ENGINE = vllm | ollama
AI_MODE=${AI_MODE}
AI_ENGINE=${AI_ENGINE}
AI_LLM_BASE_URL=${AI_LLM_BASE_URL}
AI_LLM_MODEL=${AI_LLM_MODEL}
AI_MAX_CONTEXT=${AI_MAX_CONTEXT}
AI_MAX_OUTPUT=${ai_max_output}
# Light AI mode for tests (hydra ai light on|off): short analyses on a small model, only the
# Zabbix and ClickHouse tools; off = full analyses. The limits below apply only when it is on.
AI_LIGHT=${keep_ai_light}
AI_LIGHT_STEPS=${keep_ai_light_steps}
AI_LIGHT_CONTEXT=${keep_ai_light_ctx}
AI_LIGHT_OUTPUT=${keep_ai_light_out}
AI_LIGHT_TOOL_TOKENS=${keep_ai_light_tool}
# Tunnel to an AI server at another site (on = the AI server's chisel client connects to this
# server; HolmesGPT uses http://llm-tunnel:18000/v1). Change these after a move, then run
# "hydra tunnel client" again and the new script on the AI server.
LLM_TUNNEL=${LLM_TUNNEL:-off}
LLM_TUNNEL_PUBLIC_HOST=${LLM_TUNNEL_PUBLIC_HOST:-}
LLM_TUNNEL_PORT=${LLM_TUNNEL_PORT:-2222}
LLM_TUNNEL_TARGET=${LLM_TUNNEL_TARGET:-127.0.0.1:8000}
# Local vLLM: model in models/hf/\${VLLM_MODEL_DIR}/ (Hugging Face format)
VLLM_HF_REPO=${VLLM_HF_REPO}
VLLM_MODEL_DIR=${VLLM_MODEL_DIR}
VLLM_TOOL_PARSER=${VLLM_TOOL_PARSER}
VLLM_REASONING_PARSER=${VLLM_REASONING_PARSER}
VLLM_EXTRA_ARGS=${VLLM_EXTRA_ARGS}
# Local Ollama: model in models/ollama/
OLLAMA_MODEL=${OLLAMA_MODEL}
OLLAMA_GPU=${OLLAMA_GPU}
# Parallel Ollama requests (each gets its own context in RAM): CPU 1, GPU 4
OLLAMA_NUM_PARALLEL=${ollama_parallel}
# AI analyses (and chat questions) the portal runs at once: 1 on CPU, 2–4 with a GPU (hydra ai parallel)
HOLMES_PORTAL_PARALLEL=${HOLMES_PORTAL_PARALLEL:-$(env_get HOLMES_PORTAL_PARALLEL 2)}

# ClickHouse: CLICKHOUSE_MODE = external (Storage server) | local (container)
CLICKHOUSE_MODE=${CLICKHOUSE_MODE}
CLICKHOUSE_HOST=${CLICKHOUSE_HOST}
CLICKHOUSE_HTTP_PORT=${CLICKHOUSE_HTTP_PORT}
# HTTPS to the Storage server (true = encrypted; its CA certificate goes into certs/trusted/)
CLICKHOUSE_SECURE=${CLICKHOUSE_SECURE:-false}
CLICKHOUSE_DATA_DIR=${CLICKHOUSE_DATA_DIR}

# Local components instead of separate servers: clickhouse, vllm, ollama
HYDRA_LOCAL=${HYDRA_LOCAL}

# Zabbix
ZABBIX_WEB_URL=${ZABBIX_WEB_URL}
ZABBIX_API_URL=${ZABBIX_API_URL}
ZABBIX_ORIGIN=${ZABBIX_ORIGIN}
ZABBIX_API_PATH=${ZABBIX_API_PATH}
ZABBIX_VERIFY_SSL=${ZABBIX_VERIFY_SSL}
ZABBIX_SOURCE_CIDRS=${ZABBIX_SOURCE_CIDRS}

# Email
SMTP_HOST=${SMTP_HOST}
SMTP_PORT=${SMTP_PORT}
SMTP_ENCRYPTION=${SMTP_ENCRYPTION}
SMTP_USER=${SMTP_USER}
MAIL_FROM=${MAIL_FROM}
MAIL_TO=${MAIL_TO}

# Optional: copy of all logs to an external SIEM (nothing depends on it)
SIEM_ENABLED=${SIEM_ENABLED:-false}
SIEM_ENDPOINT=${SIEM_ENDPOINT:-}
SIEM_PROTOCOL=${SIEM_PROTOCOL:-tcp}
SIEM_CA_FILE=${SIEM_CA_FILE:-}

# A device that used to send logs and is silent this many minutes → card in INCIDENTS (0 = off)
SILENT_LOG_MINUTES=${silent_min}

# Docker networks: first three octets of a FREE /24 in your company (otherwise Docker takes 172.17–172.31)
HYDRA_DOCKER_NET=${HYDRA_DOCKER_NET:-192.168.252}

# Active Directory
LDAP_URL=${LDAP_URL}
LDAP_TLS_SERVER_NAME=${LDAP_TLS_SERVER_NAME}
LDAP_TLS_SKIP_VERIFY=${LDAP_TLS_SKIP_VERIFY}
# ldap:// → StartTLS (true); ldaps:// → false (TLS already)
LDAP_START_TLS=${LDAP_START_TLS:-false}
LDAP_BASE_DN=${LDAP_BASE_DN}
LDAP_BIND_USER=${LDAP_BIND_USER}
LDAP_USERS_GROUP=${LDAP_USERS_GROUP}
LDAP_ADMINS_GROUP=${LDAP_ADMINS_GROUP}
# Super admins: Settings and the Users page (the installation admin is always one)
HYDRA_SUPERADMINS_GROUP=${HYDRA_SUPERADMINS_GROUP}
HYDRA_ADMIN_USER=${HYDRA_ADMIN_USER}
# Two-factor sign-in (TOTP): off | admin (Settings) | all (everything)
HYDRA_2FA=${HYDRA_2FA:-off}

# Log senders allowed to send syslog/JSON logs (comma separated IPs/CIDRs; empty = everyone)
LOG_SOURCE_CIDRS=${LOG_SOURCE_CIDRS:-}
# Max log messages per minute from ONE sender; more is dropped (0 = no limit)
LOG_MAX_PER_MIN_PER_SOURCE=${LOG_MAX_PER_MIN_PER_SOURCE:-30000}
# Lowest syslog level kept in hydra.logs: emerg alert crit err warning notice info debug
LOG_MIN_SEVERITY=${keep_log_min_sev}
# Unusual logs per device (new kind of record, surge, stopped record) → card in INCIDENTS (on / off)
LOG_ANOMALY=${keep_log_anomaly}
# Records containing any of these words are never reported as unusual (comma separated)
LOG_ANOMALY_IGNORE=${keep_log_anomaly_ignore}

# Memory: earlier analyses of the same kind of alert, rated by engineers, go into the AI question (on / off)
AI_MEMORY=${keep_ai_memory}
# Max HolmesGPT investigation steps (CPU 15, GPU/AI server 30)
AI_MAX_STEPS=${keep_ai_max_steps}
# One AI investigation is stopped after this many minutes (frees the model)
AI_MAX_RUN_MINUTES=${keep_ai_max_run}
# Alert storms: the same host is investigated at most once in this many minutes
ALERT_DEDUP_MINUTES=${keep_alert_dedup_minutes}
# Sync with Zabbix (read-only): every N minutes, 0 = only the SYNC button / hydra zabbix sync
ZABBIX_SYNC_MINUTES=${keep_zbx_sync_min}
# Lowest Zabbix level that is synced — the same as the condition of the Zabbix action
ZABBIX_SYNC_SEVERITY=${keep_zbx_sync_sev}
# Lowest Zabbix level the AI analyses (information | warning | average | high | disaster);
# warning = Warning, Average, High and Disaster. Zabbix's action must send at least this level.
AI_MIN_SEVERITY=$(env_get AI_MIN_SEVERITY warning)
# Alert storm: the same alert on other hosts within this many seconds gets the first host's analysis (0 = off)
AI_GROUP_SECONDS=$(env_get AI_GROUP_SECONDS 180)
# hydra-intake: minutes without the portal taking an alert, then the "AI analysis FAILED" email
INTAKE_ASK_GIVE_UP_MINUTES=$(env_get INTAKE_ASK_GIVE_UP_MINUTES 15)


# Backups (hydra backup / hydra restore): folder, how many are kept, nightly, before every update
BACKUP_DIR=${keep_backup_dir}
BACKUP_KEEP=${keep_backup_keep}
BACKUP_DAILY=${keep_backup_daily}
BACKUP_ON_UPDATE=${keep_backup_on_update}
BACKUP_CLICKHOUSE_LOGS=${keep_backup_clickhouse_logs}
# Second Hydra server (hydra standby): single | primary | standby; the other server; minutes between copies (5-60)
HYDRA_ROLE=${HYDRA_ROLE_NEW:-$(env_get HYDRA_ROLE single)}
STANDBY_PEER=$(env_get STANDBY_PEER '')
STANDBY_SYNC_MINUTES=$(env_get STANDBY_SYNC_MINUTES 15)

# NetBox (local = container on the Hydra server; external = existing NetBox)
NETBOX_MODE=${NETBOX_MODE}
NETBOX_URL=${NETBOX_URL}
NETBOX_WEB_URL=${NETBOX_WEB_URL}
NETBOX_VERIFY_SSL=${NETBOX_VERIFY_SSL}

# Container profiles: localdb, localnetbox, localch, localvllm, localollama, localollamacpu
COMPOSE_PROFILES=${COMPOSE_PROFILES}

# PostgreSQL
PG_HOST=${PG_HOST}
PG_PORT=${PG_PORT}

# Kubernetes
K8S_ENABLED=${K8S_ENABLED}

EOF
    cat "${VERSIONS_FILE}" >> "${ENV_FILE}"
    local line key extra=""
    while IFS= read -r line; do
      [[ "${line}" =~ ^([A-Za-z_][A-Za-z0-9_]*)= ]] || continue
      key="${BASH_REMATCH[1]}"
      grep -qE "^${key}=" "${ENV_FILE}" || extra+="${line}"$'\n'
    done <<< "${old_env}"
    if [[ -n "${extra}" ]]; then
      printf '\n# Kept from the previous .env (added by hand)\n%s' "${extra}" >> "${ENV_FILE}"
    fi
  )
  chmod 600 "${ENV_FILE}"
  ok ".env"
}

generate_certificates() {
  title "TLS certificates"
  mkdir -p "${CERTS_DIR}/trusted" "${CERTS_DIR}/ca"
  chmod 700 "${CERTS_DIR}" "${CERTS_DIR}/ca"
  if [[ -s "${CERTS_DIR}/hydra.crt" && -s "${CERTS_DIR}/hydra.key" ]]; then
    ok "certs/hydra.crt and certs/hydra.key exist — using them."
    return 0
  fi
  info "If you have an internal-CA certificate for *.${HYDRA_DOMAIN}, abort (Ctrl+C), put it into certs/hydra.crt + certs/hydra.key and rerun."
  confirm "Create an own Hydra CA and wildcard certificate now?" \
    || die "A certificate is required."

  local ca_key="${CERTS_DIR}/ca/hydra-ca.key" ca_crt="${CERTS_DIR}/ca/hydra-ca.crt"
  if [[ ! -s "${ca_key}" ]]; then
    hydra_make_ca "${ca_key}" "${ca_crt}" "${HYDRA_DOMAIN}"     # limited to *.HYDRA_DOMAIN (nameConstraints)
  fi
  ( umask 077; openssl genrsa -out "${CERTS_DIR}/hydra.key" 2048 2>/dev/null )
  local ext
  ext="$(mktemp)"
  cat > "${ext}" <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:*.${HYDRA_DOMAIN},DNS:${HYDRA_DOMAIN}
EOF
  openssl req -new -key "${CERTS_DIR}/hydra.key" -subj "/CN=*.${HYDRA_DOMAIN}/O=Hydra AIOps" -out "${CERTS_DIR}/hydra.csr"
  openssl x509 -req -in "${CERTS_DIR}/hydra.csr" -CA "${ca_crt}" -CAkey "${ca_key}" -CAcreateserial \
    -out "${CERTS_DIR}/hydra.leaf.crt" -days 825 -sha256 -extfile "${ext}" 2>/dev/null
  cat "${CERTS_DIR}/hydra.leaf.crt" "${ca_crt}" > "${CERTS_DIR}/hydra.crt"
  rm -f "${ext}" "${CERTS_DIR}/hydra.csr" "${CERTS_DIR}/hydra.leaf.crt"
  chmod 600 "${CERTS_DIR}/hydra.key"
  chmod 644 "${CERTS_DIR}/hydra.crt"
  ok "Certificate created. Distribute the CA to engineers' PCs (GPO): ${ca_crt}"
}

# Password hash: the existing one if it still matches the password (the same file on every render,
# so an update does not restart Authelia without need), otherwise a new one.
_reuse_hash() {
  local algo="$1" old="$2" pwfile="$3" salt new
  if [[ -n "${old}" ]]; then
    salt="$(printf '%s' "${old}" | cut -d'$' -f3)"
    new="$(openssl passwd "${algo}" -salt "${salt}" -stdin < "${pwfile}" 2>/dev/null || true)"
    if [[ -n "${salt}" && "${new}" == "${old}" ]]; then printf '%s' "${old}"; return 0; fi
  fi
  openssl passwd "${algo}" -stdin < "${pwfile}"
}

render_templates() {
  title "Rendering configuration templates"
  mkdir -p "${RUNTIME_DIR}/backup" "${OUT_DIR}"
  chmod 700 "${OUT_DIR}"

  # --- Authelia: local admin account (used only until AD is set up) ---
  # SHA-512 crypt hash (Authelia "sha2crypt"); the password stays only in secrets/
  mkdir -p "${RUNTIME_DIR}/authelia"
  local admin_hash admin_old admin_marker=""
  admin_old="$(sed -n "s/^ *password: '\(.*\)'$/\1/p" "${RUNTIME_DIR}/authelia/users.yml" 2>/dev/null | head -1 || true)"
  # The admin changed the password in the portal (Settings → Users): keep that hash.
  # Back to the password from secrets/: hydra admin-reset
  admin_marker="$(grep -m1 '^# ADMIN PASSWORD SET IN THE PORTAL' "${RUNTIME_DIR}/authelia/users.yml" 2>/dev/null || true)"
  if [[ -n "${admin_marker}" && "${admin_old}" == '$6$'* ]]; then
    admin_hash="${admin_old}"
  else
    admin_marker=""
    admin_hash="$(_reuse_hash -6 "${admin_old}" "${SECRETS_DIR}/authelia_local_admin_password")"
  fi
  # Users added on the portal's Users page live below the marker line and are kept as they are
  local users_file="${RUNTIME_DIR}/authelia/users.yml" portal_users=""
  portal_users="$(sed -n '/^# --- USERS ADDED IN THE PORTAL/,$p' "${users_file}" 2>/dev/null | tail -n +2 || true)"
  { [[ -n "${admin_marker}" ]] && printf '%s\n' "${admin_marker}"; cat <<EOF_USERS
# Generated by install.sh — the installation admin (super admin). Do not edit by hand:
# users are added on the portal's Settings → Users page (below the marker line).
users:
  ${HYDRA_ADMIN_USER:-admin}:
    disabled: false
    displayname: 'Hydra administrator'
    password: '${admin_hash}'
    email: '${HYDRA_ADMIN_USER:-admin}@${HYDRA_DOMAIN}'
    groups:
      - '${HYDRA_SUPERADMINS_GROUP:-Hydra-SuperAdmins}'
      - '${LDAP_ADMINS_GROUP:-Hydra-Admins}'
      - '${LDAP_USERS_GROUP:-Hydra-Users}'
# --- USERS ADDED IN THE PORTAL (Settings → Users; kept by hydra update) ---
EOF_USERS
  } > "${users_file}"
  [[ -n "${portal_users}" ]] && printf '%s\n' "${portal_users}" >> "${users_file}"
  # The portal (user 65534) edits the list on the Users page; only password hashes, no passwords
  chown 65534:65534 "${users_file}" 2>/dev/null || true
  chmod 644 "${users_file}"
  ok "runtime/authelia/users.yml"

  # --- Skills: editor data (Settings → Skills) and the folder HolmesGPT reads ---
  # user/ and versions/ are never touched by an update; active/ is rebuilt by the portal
  # (standard + user skills, minus the ones turned off). First start: copy the standard ones.
  local skills_rt="${RUNTIME_DIR}/skills"
  mkdir -p "${skills_rt}/user" "${skills_rt}/versions" "${skills_rt}/active"
  if [[ -z "$(ls -A "${skills_rt}/active" 2>/dev/null)" ]]; then
    cp -r "${SCRIPT_DIR}/config/holmes/skills/." "${skills_rt}/active/"
  fi
  chown -R 65534:65534 "${skills_rt}" 2>/dev/null || true
  chmod -R u+rwX,go+rX,go-w "${skills_rt}"
  ok "runtime/skills (skill editor)"

  # --- Portal settings changed in the browser (Settings → Unusual logs / Drain3) ---
  mkdir -p "${RUNTIME_DIR}/portal"
  chown -R 65534:65534 "${RUNTIME_DIR}/portal" 2>/dev/null || true
  chmod -R u+rwX,go+rX,go-w "${RUNTIME_DIR}/portal"
  ok "runtime/portal (settings from the portal)"

  # --- Load test journal (hydra loadtest; written by the generator, read by the portal report) ---
  mkdir -p "${RUNTIME_DIR}/loadtest"
  chown 65534:65534 "${RUNTIME_DIR}/loadtest" 2>/dev/null || true
  chmod 755 "${RUNTIME_DIR}/loadtest"

  # --- ClickHouse (Storage server or local container) ---
  local ch_host_clause="HOST IP '${HYDRA_SERVER_IP}'"
  [[ "${CLICKHOUSE_MODE:-external}" == "local" ]] && ch_host_clause="HOST ANY"
  (
    umask 077
    sed -e "s|__CH_HOST_CLAUSE__|$(sed_escape "${ch_host_clause}")|g" \
        -e "s|__CH_WRITER_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/ch_writer_password")")|g" \
        -e "s|__CH_RO_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/ch_ro_password")")|g" \
        -e "s|__CH_RATING_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/ch_rating_password")")|g" \
        "${SCRIPT_DIR}/config/clickhouse/init_schema.sql" > "${OUT_DIR}/clickhouse_init.sql"
  )
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    ok "out/clickhouse_init.sql  (applied automatically to the local ClickHouse)"
  else
    ok "out/clickhouse_init.sql  (contains passwords — chmod 600)"
  fi

  # --- PostgreSQL on an external DB server ---
  if [[ "${PG_LOCAL}" != "true" ]]; then
    (
      umask 077
      {
        echo "-- Hydra AIOps — run on the DB server as the PostgreSQL superuser:"
        echo "--   psql -U postgres -f postgres_external_init.sql"
        echo "-- In pg_hba.conf allow ONLY ${HYDRA_SERVER_IP}/32 (scram-sha-256) for these databases."
        local app
        for app in netbox superset authelia; do
          echo "CREATE ROLE ${app} WITH LOGIN PASSWORD '$(cat "${SECRETS_DIR}/pg_${app}_password")' NOSUPERUSER NOCREATEDB NOCREATEROLE;"
          echo "CREATE DATABASE ${app} OWNER ${app} ENCODING 'UTF8' TEMPLATE template0;"
          echo "REVOKE ALL ON DATABASE ${app} FROM PUBLIC;"
          echo "\\connect ${app}"
          echo "ALTER SCHEMA public OWNER TO ${app};"
          echo "\\connect postgres"
        done
      } > "${OUT_DIR}/postgres_external_init.sql"
    )
    ok "out/postgres_external_init.sql  (run on the DB server)"
  fi
}

# ch_sql USER PASSWORD "SQL" — query on ClickHouse (local container or Storage server)
ch_sql() { hydra_ch_sql strict "${SCRIPT_DIR}" "$1" "$2" "$3"; }

ch_ping() {
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    docker compose --env-file "${ENV_FILE}" exec -T clickhouse \
      bash -c 'exec 3<>/dev/tcp/127.0.0.1/8123' >/dev/null 2>&1
  else
    curl -fsS --max-time 5 "$(ch_url)/ping" >/dev/null 2>&1
  fi
}

ch_where() {
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then printf '%s' "local container"
  else ch_url; fi
}

# Base URL of the external ClickHouse (https when CLICKHOUSE_SECURE=true)
ch_url() {
  local scheme=http; [[ "${CLICKHOUSE_SECURE:-false}" == "true" ]] && scheme=https
  printf '%s://%s:%s' "${scheme}" "${CLICKHOUSE_HOST}" "${CLICKHOUSE_HTTP_PORT}"
}

# llm_request PATH [JSON_BODY] [TIMEOUT] — call to the LLM API; prints the answer.
# A local LLM is only on the isolated network, so it is called from the HolmesGPT container.
llm_request() {
  local path="$1" body="${2:-}" tmo="${3:-10}"
  if [[ "${AI_MODE:-external}" == "local" ]]; then
    printf '%s' "${body}" | docker compose --env-file "${ENV_FILE}" exec -T holmes python3 -c '
import sys, urllib.request
url, tmo = sys.argv[1], float(sys.argv[2])
data = sys.stdin.buffer.read() or None
req = urllib.request.Request(url, data=data)
try:
    key = open("/run/secrets/llm_api_key").read().strip()
except OSError:
    key = ""
if key:
    req.add_header("Authorization", "Bearer " + key)
if data:
    req.add_header("Content-Type", "application/json")
sys.stdout.write(urllib.request.urlopen(req, timeout=tmo).read().decode())
' "${AI_LLM_BASE_URL}${path}" "${tmo}" 2>/dev/null
  else
    local key auth_hdr=() data_arg=()
    key="$(cat "${SECRETS_DIR}/llm_api_key" 2>/dev/null || true)"
    [[ -n "${key}" ]] && auth_hdr=(-H "Authorization: Bearer ${key}")
    [[ -n "${body}" ]] && data_arg=(-H 'Content-Type: application/json' -d "${body}")
    curl -fsS --max-time "${tmo}" "${auth_hdr[@]}" "${data_arg[@]}" "${AI_LLM_BASE_URL}${path}" 2>/dev/null
  fi
}

# Checks that ClickHouse on the Storage server is prepared (the accounts exist)
check_clickhouse_ready() {
  if ! ch_ping; then
    warn "Storage server (ClickHouse) not reachable at $(ch_where)"
    return 1
  fi
  if ch_sql hydra_writer "$(cat "${SECRETS_DIR}/ch_writer_password")" "SELECT 1" >/dev/null; then
    ok "ClickHouse account hydra_writer works."
    return 0
  fi
  warn "ClickHouse is up, but account hydra_writer does not exist yet or the password differs."
  return 1
}

# Applies out/clickhouse_init.sql as the local ClickHouse administrator (the password is read in the container)
_ch_apply_schema() {
  # shellcheck disable=SC2016  # $(cat ...) runs inside the container on purpose
  docker compose --env-file "$1" exec -T clickhouse \
    sh -c 'umask 077; f=$(mktemp); printf "<clickhouse><password>%s</password></clickhouse>" "$(cat /run/secrets/ch_admin_password)" > "$f"; clickhouse-client --config-file "$f" --multiquery; rc=$?; rm -f "$f"; exit $rc' < "$2"
}

# Local ClickHouse: start the container, wait for it and apply the schema + accounts
setup_local_clickhouse() {
  run_step "Starting the local ClickHouse" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build clickhouse \
    || die "ClickHouse container did not start — docker compose logs clickhouse"
  local _try ready=0
  for _try in $(seq 1 60); do
    if ch_ping; then ready=1; break; fi
    sleep 2
  done
  [[ "${ready}" -eq 1 ]] || die "ClickHouse not responding after 2 minutes — docker compose logs clickhouse"
  run_step "Applying schema and accounts (hydra_ro, hydra_writer)" \
    _ch_apply_schema "${ENV_FILE}" "${OUT_DIR}/clickhouse_init.sql" \
    || die "Schema not applied — docker compose logs clickhouse"
  check_clickhouse_ready || die "Account hydra_writer does not work after applying the schema."
}

# Local LLM: the model must exist in models/ before the start (downloaded if there is internet)
ensure_local_model() {
  [[ "${AI_MODE:-external}" == "local" ]] || return 0
  if [[ "${AI_ENGINE}" == "vllm" ]]; then
    vllm_model_present "${VLLM_HF_REPO}" && return 0
    warn "vLLM model missing: models/hf/${VLLM_MODEL_DIR}/"
    if confirm "Download it now from Hugging Face (internet needed)?" yes; then
      download_vllm_model "${VLLM_HF_REPO}" || die "Model download failed."
    else
      die "The local vLLM cannot run without the model. Copy models/hf/ from the machine where the offline bundle was built."
    fi
  else
    ollama_model_present "${OLLAMA_MODEL}" && return 0
    warn "Ollama model missing: ${OLLAMA_MODEL}"
    if confirm "Pull it now (internet needed)?" yes; then
      download_ollama_model "${OLLAMA_MODEL}" || die "Model download failed."
    else
      die "The local Ollama cannot run without the model. Copy models/ollama/ from the machine where the offline bundle was built."
    fi
  fi
}

# Semantic memory (AI_MEMORY_SEMANTIC): the small embedding model in the local Ollama.
# Never fatal: without it the memory of earlier cases searches by the alert name only.
ensure_embed_model() {
  [[ "${AI_MODE:-external}" == "local" && "${AI_ENGINE:-}" == "ollama" ]] || return 0
  [[ "$(env_get AI_MEMORY_SEMANTIC on)" != "off" ]] || return 0
  [[ -n "$(env_get EMBED_URL "")" ]] && return 0   # another embedding server is used
  local m
  m="$(env_get EMBED_MODEL "${EMBED_MODEL_DEFAULT}")"
  if ollama_model_present "${m}"; then ok "Embedding model present: ${m} (semantic memory)"; return 0; fi
  if curl -sS --max-time 6 -o /dev/null https://registry.ollama.ai/v2/ 2>/dev/null; then
    if download_ollama_model "${m}"; then ok "models/ollama: ${m} (semantic memory)"
    else warn "Embedding model ${m} not downloaded — memory searches by alert name only."; fi
  else
    warn "Embedding model ${m} missing and no internet — memory searches by alert name only. Bring models/ollama/ from an offline bundle (Option 2), then hydra update."
  fi
}

# Hydra 2.0 dropped Rundeck, StackStorm and the optional Zammad helpdesk (Hydra collects,
# analyses and notifies by email; people fix and track the work in their own tools).
# An older .env may still name them: they are taken out before the containers start, so
# "up --remove-orphans" stops their containers; retire_*_leftovers removes the rest.
# HYDRA_MODULES (only ever these modules) and the ZAMMAD_* settings go out of .env too.
retire_automation_modules() {
  [[ -f "${ENV_FILE}" ]] || return 0
  local val new changed=0
  val="$(grep -E "^COMPOSE_PROFILES=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- || true)"
  new="$(tr ',' '\n' <<< "${val}" | grep -vxE 'rundeck|stackstorm|zammad' | paste -sd, - || true)"
  if [[ "${new}" != "${val}" ]]; then
    sed -i "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=${new}|" "${ENV_FILE}"
    changed=1
  fi
  if grep -qE '^(HYDRA_MODULES|ZAMMAD_[A-Z_]+)=' "${ENV_FILE}"; then
    # each key line goes with the comment lines right above it (Hydra wrote them)
    local tmp
    tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
    awk '/^#/ { buf = buf $0 "\n"; next }
         /^(HYDRA_MODULES|ZAMMAD_[A-Z_]+)=/ { buf = ""; next }
         { printf "%s%s\n", buf, $0; buf = "" }
         END { printf "%s", buf }' "${ENV_FILE}" | grep -vE '^# zammad +=' \
      | sed -E '/^# (Container|Compose) profiles/ s/, *zammad//' | cat -s > "${tmp}" \
      && chmod --reference="${ENV_FILE}" "${tmp}" && mv -f -- "${tmp}" "${ENV_FILE}" \
      || { rm -f -- "${tmp}"; warn "Could not take the Zammad settings out of .env"; }
    changed=1
  fi
  unset HYDRA_MODULES
  [[ "${changed}" -eq 1 ]] \
    && warn "Rundeck, StackStorm and Zammad are no longer part of Hydra: removed from .env (their containers stop)."
  return 0
}

# Everything Rundeck and StackStorm left behind, removed on the next update or option 1.
# Only what is provably Hydra's: exact names Hydra created, volumes with this compose project's
# label, the PostgreSQL role and database "rundeck" (created by Hydra), images by their exact
# Hydra version, files Hydra generated. Before anything is deleted, the volumes and the database
# are saved once as one archive in BACKUP_DIR. Every deleted item is printed.
retire_automation_leftovers() {
  local project net vol img f removed=0
  project="$(env_get COMPOSE_PROJECT_NAME hydra-aiops)"
  local vols=(rundeck_data rundeck_logs rundeck_projects stackstorm_keys stackstorm_packs
              stackstorm_packs_configs stackstorm_packs_dev stackstorm_virtualenvs stackstorm_ssh
              stackstorm_mongodb stackstorm_rabbitmq stackstorm_redis)
  local have=()
  for vol in "${vols[@]}"; do
    [[ "$(docker volume inspect -f '{{ index .Labels "com.docker.compose.project" }}/{{ index .Labels "com.docker.compose.volume" }}' \
           "${project}_${vol}" 2>/dev/null)" == "${project}/${vol}" ]] && have+=("${vol}")
  done
  local pg_has=0
  if [[ "${PG_LOCAL:-true}" == "true" ]] && docker compose --env-file "${ENV_FILE}" exec -T postgres \
       psql -U postgres -tAc "SELECT 1 FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname='rundeck' AND r.rolname='rundeck'" \
       2>/dev/null | grep -q 1; then
    pg_has=1
  fi
  # --- one last archive (volumes + database), so nothing is lost by mistake ---
  if [[ "${#have[@]}" -gt 0 || "${pg_has}" -eq 1 ]]; then
    removed=1
    local bdir arch work mounts=()
    bdir="$(env_get BACKUP_DIR /var/backups/hydra)"
    arch="${bdir}/retired-rundeck-stackstorm-$(date +%Y%m%d-%H%M%S).tar.gz"
    work="$(mktemp -d)"
    mkdir -p "${bdir}" && chmod 700 "${bdir}"
    if [[ "${pg_has}" -eq 1 ]]; then
      docker compose --env-file "${ENV_FILE}" exec -T postgres pg_dump -U postgres --clean --if-exists rundeck \
        | gzip > "${work}/rundeck-db.sql.gz" || { rm -rf "${work}"; warn "Could not save the Rundeck database — nothing deleted"; return 0; }
    fi
    if [[ "${#have[@]}" -gt 0 ]]; then
      for vol in "${have[@]}"; do mounts+=(-v "${project}_${vol}:/vol/${vol}:ro"); done
      docker run --rm --network none "${mounts[@]}" -v "${work}:/out" "$(env_get PORTAL_IMAGE docker.io/library/python:3.13-alpine)" \
        tar -C /vol -czf /out/volumes.tar.gz "${have[@]}" \
        || { rm -rf "${work}"; warn "Could not save the Rundeck / StackStorm volumes — nothing deleted"; return 0; }
    fi
    ( umask 077; tar -C "${work}" -czf "${arch}" . ) || { rm -rf "${work}"; warn "Could not write ${arch} — nothing deleted"; return 0; }
    rm -rf "${work}"
    ok "Last copy of the Rundeck / StackStorm data: ${arch} (delete it when you no longer need it)"
  fi
  # --- delete ---
  if [[ "${pg_has}" -eq 1 ]]; then
    docker compose --env-file "${ENV_FILE}" exec -T postgres psql -q -U postgres \
      -c "DROP DATABASE IF EXISTS rundeck" -c "DROP ROLE IF EXISTS rundeck" >/dev/null 2>&1 \
      && ok "PostgreSQL: database and account rundeck deleted"
  fi
  for vol in "${have[@]}"; do
    docker volume rm "${project}_${vol}" >/dev/null 2>&1 && ok "Docker volume ${project}_${vol} deleted"
  done
  for net in hydra_jobs hydra_st2jobs hydra_rundeck hydra_automation; do
    [[ "$(docker network inspect -f '{{ index .Labels "com.docker.compose.project" }}' "${net}" 2>/dev/null)" == "${project}" ]] || continue
    docker network rm "${net}" >/dev/null 2>&1 && { ok "Docker network ${net} deleted"; removed=1; }
  done
  # images of the exact versions Hydra used (removed only when no container uses them)
  for img in docker.io/rundeck/rundeck:5.20.1 rundeck/rundeck:5.20.1 docker.io/library/mongo:7.0 mongo:7.0 \
             docker.io/library/rabbitmq:3.13-alpine rabbitmq:3.13-alpine \
             $(printf 'docker.io/stackstorm/%s:3.9.0 ' st2api st2auth st2stream st2scheduler st2workflowengine \
               st2actionrunner st2garbagecollector st2notifier st2rulesengine st2sensorcontainer st2timersengine st2web); do
    docker image inspect "${img}" >/dev/null 2>&1 || continue
    docker image rm "${img}" >/dev/null 2>&1 && { ok "Docker image ${img} deleted"; removed=1; }
  done
  # files Hydra generated for them
  for f in runtime/rundeck runtime/stackstorm; do
    [[ -e "${SCRIPT_DIR}/${f}" ]] || continue
    rm -rf -- "${SCRIPT_DIR:?}/${f}" && { ok "${f}/ deleted"; removed=1; }
  done
  for f in pg_rundeck_password st2_admin_password st2_rabbitmq_password st2_redis_password st2_mongo_password; do
    [[ -e "${SECRETS_DIR}/${f}" ]] || continue
    rm -f -- "${SECRETS_DIR:?}/${f}" && { ok "secrets/${f} deleted"; removed=1; }
  done
  if [[ -f "${BUNDLE_DIR}/modules.txt" ]]; then
    rm -f -- "${BUNDLE_DIR:?}/modules.txt" && removed=1   # the bundle's module list (no modules any more)
  fi
  [[ "${removed}" -eq 1 ]] && info "Rundeck and StackStorm are fully removed from this server."
  return 0
}

# Everything the optional Zammad helpdesk left behind, removed on the next update or option 1.
# Same rules: only what is provably Hydra's (the PostgreSQL role and database "zammad" that
# Hydra created, volumes with this compose project's label, images of the exact versions Hydra
# used, secrets and the sysctl file Hydra wrote, Redis database 5 that Hydra gave Zammad).
# The database and the volumes go into one last archive in BACKUP_DIR before anything is deleted.
retire_zammad_leftovers() {
  local project vol img f removed=0
  project="$(env_get COMPOSE_PROJECT_NAME hydra-aiops)"
  local have=()
  for vol in zammad_storage zammad_es; do
    [[ "$(docker volume inspect -f '{{ index .Labels "com.docker.compose.project" }}/{{ index .Labels "com.docker.compose.volume" }}' \
           "${project}_${vol}" 2>/dev/null)" == "${project}/${vol}" ]] && have+=("${vol}")
  done
  local pg_has=0
  if [[ "${PG_LOCAL:-true}" == "true" ]] && docker compose --env-file "${ENV_FILE}" exec -T postgres \
       psql -U postgres -tAc "SELECT 1 FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname='zammad' AND r.rolname='zammad'" \
       2>/dev/null | grep -q 1; then
    pg_has=1
  fi
  # --- one last archive (database + volumes) ---
  if [[ "${#have[@]}" -gt 0 || "${pg_has}" -eq 1 ]]; then
    removed=1
    local bdir arch work mounts=()
    bdir="$(env_get BACKUP_DIR /var/backups/hydra)"
    arch="${bdir}/retired-zammad-$(date +%Y%m%d-%H%M%S).tar.gz"
    work="$(mktemp -d)"
    mkdir -p "${bdir}" && chmod 700 "${bdir}"
    if [[ "${pg_has}" -eq 1 ]]; then
      docker compose --env-file "${ENV_FILE}" exec -T postgres pg_dump -U postgres --clean --if-exists zammad \
        | gzip > "${work}/zammad-db.sql.gz" || { rm -rf "${work}"; warn "Could not save the Zammad database — nothing deleted"; return 0; }
    fi
    if [[ "${#have[@]}" -gt 0 ]]; then
      for vol in "${have[@]}"; do mounts+=(-v "${project}_${vol}:/vol/${vol}:ro"); done
      docker run --rm --network none "${mounts[@]}" -v "${work}:/out" "$(env_get PORTAL_IMAGE docker.io/library/python:3.13-alpine)" \
        tar -C /vol -czf /out/volumes.tar.gz "${have[@]}" \
        || { rm -rf "${work}"; warn "Could not save the Zammad volumes — nothing deleted"; return 0; }
    fi
    ( umask 077; tar -C "${work}" -czf "${arch}" . ) || { rm -rf "${work}"; warn "Could not write ${arch} — nothing deleted"; return 0; }
    rm -rf "${work}"
    ok "Last copy of the Zammad data (tickets, attachments): ${arch} (delete it when you no longer need it)"
  fi
  # --- delete ---
  if [[ "${pg_has}" -eq 1 ]]; then
    docker compose --env-file "${ENV_FILE}" exec -T postgres psql -q -U postgres \
      -c "DROP DATABASE IF EXISTS zammad" -c "DROP ROLE IF EXISTS zammad" >/dev/null 2>&1 \
      && ok "PostgreSQL: database and account zammad deleted"
    # Redis database 5 was Zammad's alone (sessions, jobs); Authelia and NetBox use other numbers
    docker compose --env-file "${ENV_FILE}" exec -T redis sh -c \
      'REDISCLI_AUTH="$(cat /run/secrets/redis_password)" redis-cli -n 5 FLUSHDB' >/dev/null 2>&1 \
      && ok "Redis: database 5 (Zammad) emptied"
  fi
  for vol in "${have[@]}"; do
    docker volume rm "${project}_${vol}" >/dev/null 2>&1 && ok "Docker volume ${project}_${vol} deleted"
  done
  for img in ghcr.io/zammad/zammad:7.3.1-0066 docker.io/library/elasticsearch:9.6.0 elasticsearch:9.6.0 \
             docker.io/library/memcached:1.6.47-alpine memcached:1.6.47-alpine; do
    docker image inspect "${img}" >/dev/null 2>&1 || continue
    docker image rm "${img}" >/dev/null 2>&1 && { ok "Docker image ${img} deleted"; removed=1; }
  done
  for f in pg_zammad_password zammad_admin_password zammad_hydra_password; do
    [[ -e "${SECRETS_DIR}/${f}" ]] || continue
    rm -f -- "${SECRETS_DIR:?}/${f}" && { ok "secrets/${f} deleted"; removed=1; }
  done
  # the search index setting Hydra wrote for Zammad (the running value stays until a reboot)
  f="${SYSCTL_DIR:-/etc/sysctl.d}/99-hydra-zammad.conf"
  if [[ -f "${f}" ]] && grep -qx 'vm.max_map_count=262144' "${f}"; then
    rm -f -- "${f}" && { ok "${f} deleted"; removed=1; }
  fi
  [[ "${removed}" -eq 1 ]] && info "Zammad is fully removed from this server."
  return 0
}

# Nothing the AI should analyse may be missed: the Zabbix sync must reach down to AI_MIN_SEVERITY.
# A higher ZABBIX_SYNC_SEVERITY (e.g. high) is lowered to it, and the Zabbix action must match.
_align_sync_level() {
  local -A lv=([information]=1 [warning]=2 [average]=3 [high]=4 [disaster]=5)
  local ai sync
  ai="$(env_get AI_MIN_SEVERITY warning)"; ai="${ai,,}"
  sync="$(env_get ZABBIX_SYNC_SEVERITY warning)"; sync="${sync,,}"
  [[ -n "${lv[${ai}]:-}" && -n "${lv[${sync}]:-}" ]] || return 0
  if (( lv[${sync}] > lv[${ai}] )); then
    sed -i "s|^ZABBIX_SYNC_SEVERITY=.*|ZABBIX_SYNC_SEVERITY=${ai}|" "${ENV_FILE}"
    ok ".env: ZABBIX_SYNC_SEVERITY ${sync} → ${ai} (the AI analyses ${ai} and above, so Hydra must see them)"
    warn "Zabbix: the Hydra action must send ${ai} and above too (Alerts → Actions → Trigger actions → its condition 'Trigger severity')."
    UPD_ENV_ADDED=1
  fi
}

# Everything Keep left behind, removed on the next update or option 1 (hydra-intake replaced it).
# Same rules: only what is provably Hydra's (the PostgreSQL role and database "keep" that Hydra
# created, the volume keep_state with this compose project's label, the images of the exact
# version Hydra used, the secrets and runtime/keep/ Hydra generated). The database, the volume and
# runtime/keep/ go into one last archive in BACKUP_DIR before anything is deleted.
# The old webhook key is deleted only once zabbix_webhook_key holds the same value.
retire_keep_leftovers() {
  local project img f removed=0 vol_has=0 pg_has=0
  project="$(env_get COMPOSE_PROJECT_NAME hydra-aiops)"
  [[ "$(docker volume inspect -f '{{ index .Labels "com.docker.compose.project" }}/{{ index .Labels "com.docker.compose.volume" }}' \
         "${project}_keep_state" 2>/dev/null)" == "${project}/keep_state" ]] && vol_has=1
  if [[ "${PG_LOCAL:-true}" == "true" ]] && docker compose --env-file "${ENV_FILE}" exec -T postgres \
       psql -U postgres -tAc "SELECT 1 FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname='keep' AND r.rolname='keep'" \
       2>/dev/null | grep -q 1; then
    pg_has=1
  fi
  # --- one last archive (database, volume, rendered workflows) ---
  if [[ "${vol_has}" -eq 1 || "${pg_has}" -eq 1 || -d "${SCRIPT_DIR}/runtime/keep" ]]; then
    removed=1
    local bdir arch work
    bdir="$(env_get BACKUP_DIR /var/backups/hydra)"
    arch="${bdir}/retired-keep-$(date +%Y%m%d-%H%M%S).tar.gz"
    work="$(mktemp -d)"
    mkdir -p "${bdir}" && chmod 700 "${bdir}"
    if [[ "${pg_has}" -eq 1 ]]; then
      docker compose --env-file "${ENV_FILE}" exec -T postgres pg_dump -U postgres --clean --if-exists keep \
        | gzip > "${work}/keep-db.sql.gz" || { rm -rf "${work}"; warn "Could not save the Keep database — nothing deleted"; return 0; }
    fi
    if [[ "${vol_has}" -eq 1 ]]; then
      docker run --rm --network none -v "${project}_keep_state:/vol/keep_state:ro" -v "${work}:/out" \
        "$(env_get PORTAL_IMAGE docker.io/library/python:3.13-alpine)" tar -C /vol -czf /out/volumes.tar.gz keep_state \
        || { rm -rf "${work}"; warn "Could not save the Keep volume — nothing deleted"; return 0; }
    fi
    if [[ -d "${SCRIPT_DIR}/runtime/keep" ]]; then
      tar -C "${SCRIPT_DIR}/runtime" -czf "${work}/runtime-keep.tar.gz" keep \
        || { rm -rf "${work}"; warn "Could not save runtime/keep — nothing deleted"; return 0; }
    fi
    ( umask 077; tar -C "${work}" -czf "${arch}" . ) || { rm -rf "${work}"; warn "Could not write ${arch} — nothing deleted"; return 0; }
    rm -rf "${work}"
    ok "Last copy of the Keep data: ${arch} (delete it when you no longer need it)"
  fi
  # --- delete ---
  if [[ "${pg_has}" -eq 1 ]]; then
    docker compose --env-file "${ENV_FILE}" exec -T postgres psql -q -U postgres \
      -c "DROP DATABASE IF EXISTS keep" -c "DROP ROLE IF EXISTS keep" >/dev/null 2>&1 \
      && ok "PostgreSQL: database and account keep deleted"
  elif [[ "${PG_LOCAL:-true}" != "true" ]]; then
    info "Keep's database is on the DB server: its administrator may drop the database and role 'keep' (after a backup)."
  fi
  if [[ "${vol_has}" -eq 1 ]]; then
    docker volume rm "${project}_keep_state" >/dev/null 2>&1 && ok "Docker volume ${project}_keep_state deleted"
  fi
  for img in us-central1-docker.pkg.dev/keephq/keep/keep-api:0.55.0 us-central1-docker.pkg.dev/keephq/keep/keep-ui:0.55.0; do
    docker image inspect "${img}" >/dev/null 2>&1 || continue
    docker image rm "${img}" >/dev/null 2>&1 && { ok "Docker image ${img} deleted"; removed=1; }
  done
  if [[ -d "${SCRIPT_DIR}/runtime/keep" ]]; then
    rm -rf -- "${SCRIPT_DIR:?}/runtime/keep" && ok "runtime/keep/ deleted"
  fi
  for f in pg_keep_password keep_nextauth_secret; do
    [[ -e "${SECRETS_DIR}/${f}" ]] || continue
    rm -f -- "${SECRETS_DIR:?}/${f}" && { ok "secrets/${f} deleted"; removed=1; }
  done
  f="${SECRETS_DIR}/keep_zabbix_api_key"
  if [[ -e "${f}" && -s "${SECRETS_DIR}/zabbix_webhook_key" ]] && cmp -s "${f}" "${SECRETS_DIR}/zabbix_webhook_key"; then
    rm -f -- "${f}" && { ok "secrets/keep_zabbix_api_key deleted (the same key lives on as zabbix_webhook_key)"; removed=1; }
  fi
  [[ "${removed}" -eq 1 ]] && info "Keep is fully removed from this server."
  return 0
}

# hydra-intake (receives the Zabbix alerts): its webhook key and its folder.
# The key is the one Zabbix already has (the old Keep key, copied once before Keep is retired),
# so a media type made for Keep keeps working.
# INTEGRATIONS: the rules file of who is told about an alert (runtime/notify/notify.conf), from the example once;
# never overwritten (it is the administrator's file; hydra notify edit).
# Traefik → portal: the header that proves a request came through Traefik (audit P1-04). From secrets/proxy_key
# (generated once); rewritten on every install/update so it always matches the secret. Root-only: it holds the key.
ensure_proxy_key() {
  local d="${SCRIPT_DIR}/runtime/traefik" key
  key="$(cat "${SCRIPT_DIR}/secrets/proxy_key" 2>/dev/null || true)"
  [[ "${key}" =~ ^[0-9a-f]{32,}$ ]] || die "secrets/proxy_key is missing or not a generated key — run the install again"
  install -d -m 700 "${d}"
  ( umask 077
    printf '# Written by install.sh (ensure_proxy_key) from secrets/proxy_key. Do not edit.\nhttp:\n  middlewares:\n    hydra-proxy-key:\n      headers:\n        customRequestHeaders:\n          X-Hydra-Proxy: "%s"\n' \
      "${key}" > "${d}/proxy-key.yml.new" )
  mv -f "${d}/proxy-key.yml.new" "${d}/proxy-key.yml"
}

ensure_notify() {
  local d="${SCRIPT_DIR}/runtime/notify"
  install -d -m 755 "${d}"
  if [[ ! -f "${d}/notify.conf" && -f "${SCRIPT_DIR}/config/notify/notify.conf.example" ]]; then
    install -m 644 "${SCRIPT_DIR}/config/notify/notify.conf.example" "${d}/notify.conf"
    ok "runtime/notify/notify.conf: who gets the emails (hydra notify edit; until then MAIL_TO)"
  fi
}

ensure_intake() {
  local key="${SECRETS_DIR}/zabbix_webhook_key" old="${SECRETS_DIR}/keep_zabbix_api_key"
  if [[ ! -s "${key}" ]]; then
    if [[ -s "${old}" ]]; then
      ( umask 077; cp -- "${old}" "${key}" ) || die "could not create ${key}"
      ok "zabbix_webhook_key: the same key Zabbix already sends (from keep_zabbix_api_key)"
    else
      write_secret zabbix_webhook_key "$(openssl rand -hex 32)"
      ok "Generated: zabbix_webhook_key"
    fi
    chmod 644 "${key}"
  fi
  mkdir -p "${RUNTIME_DIR}/intake"
  chown 65534:65534 "${RUNTIME_DIR}/intake" 2>/dev/null || true
  chmod 700 "${RUNTIME_DIR}/intake"
}

# The tunnel's chisel key (EC P-256, PEM) and its one account (users.json: may open only
# 0.0.0.0:18000 in llm-tunnel). Created always (Compose needs the files), used only with LLM_TUNNEL=on.
ensure_llm_tunnel_secrets() {
  local key="${SECRETS_DIR}/llm_tunnel_key" users="${SECRETS_DIR}/llm_tunnel_users"
  if [[ ! -s "${key}" ]]; then
    ( umask 077; openssl ecparam -name prime256v1 -genkey -noout -out "${key}" 2>/dev/null ) \
      || die "could not create ${key} (openssl)"
    ok "Generated: llm_tunnel_key"
  fi
  if [[ ! -s "${users}" ]]; then
    # %s is the password; the regex is passed as an argument so printf does not touch its backslashes
    ( umask 077; printf '{"llm:%s": ["%s"]}\n' "$(openssl rand -hex 32)" '^R:0\\.0\\.0\\.0:18000$' > "${users}" ) \
      || die "could not create ${users}"
    ok "Generated: llm_tunnel_users"
  fi
  chmod 644 "${key}" "${users}"
}


# =============================================================================
#  Docker networks in a fixed range (HYDRA_DOCKER_NET = first three octets of a free /24)
#    .0/27 hydra_edge | .64/27 hydra_internal | .96/27 hydra_web | .128/27 hydra_data (.32-.63 free)
#    .160/27 docker0 (bip) | .192/26 reserve for other Docker networks (default-address-pools)
#  Without this Docker takes 172.17–172.31, so company hosts in those ranges become
#  unreachable from Hydra (the route to them leads into a Docker bridge).
# =============================================================================
HYDRA_NETS=(hydra_edge:0/27 hydra_internal:64/27 hydra_web:96/27 hydra_data:128/27)
DOCKER_DAEMON_JSON="${DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}"

valid_net24() {
  [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
  (( BASH_REMATCH[1] <= 255 && BASH_REMATCH[2] <= 255 && BASH_REMATCH[3] <= 255 ))
}

# Does daemon.json already have our docker0 and reserve
_daemon_net_ok() {
  local b="$1" f="${DOCKER_DAEMON_JSON}"
  [[ -f "${f}" ]] || return 1
  grep -qE "\"bip\"[[:space:]]*:[[:space:]]*\"${b//./\\.}\.161/27\"" "${f}" \
    && grep -qE "\"base\"[[:space:]]*:[[:space:]]*\"${b//./\\.}\.192/26\"" "${f}"
}

# Writes bip and default-address-pools; the other settings in daemon.json stay
_daemon_net_write() {
  local b="$1" f="${DOCKER_DAEMON_JSON}"
  mkdir -p "$(dirname "${f}")"
  if [[ ! -s "${f}" ]] || [[ -z "$(tr -d '[:space:]{}' < "${f}")" ]]; then
    printf '{\n  "bip": "%s.161/27",\n  "default-address-pools": [ { "base": "%s.192/26", "size": 28 } ]\n}\n' "${b}" "${b}" > "${f}"
    return 0
  fi
  command -v python3 >/dev/null 2>&1 || return 1
  cp -p "${f}" "${f}.bak"
  python3 - "${f}" "${b}" <<'PY'
import json, sys
f, b = sys.argv[1], sys.argv[2]
with open(f) as fh:
    d = json.load(fh)
d["bip"] = b + ".161/27"
d["default-address-pools"] = [{"base": b + ".192/26", "size": 28}]
with open(f, "w") as fh:
    json.dump(d, fh, indent=2)
    fh.write("\n")
PY
}

docker_networks_apply() {
  local b="${HYDRA_DOCKER_NET:-}" entry n want cur need_down=0 daemon_fix=0 i
  [[ -n "${b}" ]] || return 0
  valid_net24 "${b}" || die "HYDRA_DOCKER_NET in .env is invalid (expected e.g. 192.168.252): ${b}"
  for entry in "${HYDRA_NETS[@]}"; do
    n="${entry%%:*}"; want="${b}.${entry#*:}"
    cur="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${n}" 2>/dev/null || true)"
    [[ -n "${cur}" && "${cur}" != "${want}" ]] && need_down=1
  done
  _daemon_net_ok "${b}" || daemon_fix=1
  if [[ "${need_down}" -eq 0 && "${daemon_fix}" -eq 0 ]]; then
    ok "Docker networks: ${b}.0/24"
    return 0
  fi

  title "Docker networks → ${b}.0/24"
  hint "Short Hydra stop (2–3 min). Data, passwords and settings are kept."
  if [[ -n "$(docker compose --env-file "${ENV_FILE}" ps -aq 2>/dev/null)" ]]; then
    run_step "Stopping Hydra" \
      docker compose --env-file "${ENV_FILE}" down --remove-orphans \
      || die "Stopping failed."
  fi
  for entry in "${HYDRA_NETS[@]}"; do
    docker network rm "${entry%%:*}" >/dev/null 2>&1 || true
  done

  if [[ "${daemon_fix}" -eq 1 ]]; then
    _daemon_net_write "${b}" || die "Cannot edit ${DOCKER_DAEMON_JSON} (no python3). Add manually: \"bip\": \"${b}.161/27\", \"default-address-pools\": [{\"base\": \"${b}.192/26\", \"size\": 28}]"
    ok "${DOCKER_DAEMON_JSON}: docker0 = ${b}.161/27, other networks = ${b}.192/26"
    if command -v systemctl >/dev/null 2>&1; then
      run_step "Restarting the Docker service" systemctl restart docker \
        || die "Docker did not start — check: journalctl -u docker -n 50 (backup: ${DOCKER_DAEMON_JSON}.bak)"
      for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 2; done
      docker info >/dev/null 2>&1 || die "Docker does not respond after restart."
    else
      die "Restart Docker manually, then rerun."
    fi
  fi
  ok "Networks are created in the new range on start."
}

option_install() {
  title "Option 1: Install and start"
  check_prerequisites
  generate_secrets
  ensure_llm_tunnel_secrets
  ensure_intake
  ensure_notify
  ensure_proxy_key
  HYDRA_EDIT_PASS=0
  while true; do
    collect_configuration
    review_configuration && break
    HYDRA_EDIT_PASS=1   # the next pass offers the values just entered
  done
  collect_manual_secrets
  write_env_file
  generate_certificates
  render_templates
  docker_networks_apply

  title "Docker images"
  load_offline_bundle_if_needed

  if [[ "${AI_MODE}" == "local" ]]; then
    title "Local LLM"
    ensure_local_model
    ensure_embed_model
  fi

  title "ClickHouse"
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then
    setup_local_clickhouse
  elif [[ -z "${CLICKHOUSE_HOST}" ]]; then
    info "No Storage server entered — Vector buffers logs until you enter it (Option 1)."
  elif ! check_clickhouse_ready; then
    printf '\n'
    info "On the Storage server run (as ClickHouse admin):"
    printf '    scp %s <storage-server>:/tmp/\n' "${OUT_DIR}/clickhouse_init.sql"
    printf '    clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql\n'
    printf '    shred -u /tmp/clickhouse_init.sql\n\n'
    confirm "Continue starting (Vector buffers logs until ClickHouse is ready)?" || {
      info "Rerun Option 1 when ClickHouse is ready."
      return 0
    }
  fi

  if [[ "${PG_LOCAL}" != "true" ]]; then
    warn "External PostgreSQL: run out/postgres_external_init.sql on the DB server before continuing."
    confirm "Databases on the DB server are ready?" || return 0
  fi

  title "Starting Hydra AIOps"
  retire_automation_modules
  run_step "Validating docker-compose.yml" \
    docker compose --env-file "${ENV_FILE}" config --quiet \
    || die "docker-compose.yml invalid with this .env."
  run_step "Starting containers (offline)" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build --quiet-pull --remove-orphans \
    || { show_failed_containers
         die "Start failed (see logs above). After fixing, run Option 1 again."; }
  retire_automation_leftovers
  retire_zammad_leftovers
  retire_keep_leftovers
  install_cli
  if [[ -n "${STANDBY_OF:-}" ]]; then
    "${SCRIPT_DIR}/standby.sh" setup "${STANDBY_OF}" --yes \
      || warn "The standby setup did not finish — run it again: hydra standby setup ${STANDBY_OF}"
    show_pending_summary
    return 0
  fi

  box "${GUM_OKC}" \
    "Hydra AIOps is running 🎉" \
    "" \
    "1. Wait ~3 minutes (first DB migrations), then Option 3." \
    "$([[ "${AI_MODE}" == "local" ]] && printf '%s' "   The local LLM keeps loading the model for a few more minutes.")" \
    "2. DNS: portal, auth, superset$([[ "${NETBOX_MODE}" == "local" ]] && printf ', netbox')" \
    "   .${HYDRA_DOMAIN} → ${HYDRA_SERVER_IP}" \
    "3. Open https://portal.${HYDRA_DOMAIN}" \
    "4. Option 4: NetBox token + Zabbix webhook." \
    "5. Before isolating the server: Option 2 (offline bundle for reinstall)."
  show_pending_summary
}

# =============================================================================
#  OPTION 5 — Update (git pull + apply, NO questions)
#  Passwords (secrets/), tokens, .env and certificates are NOT changed. Only the new
#  secrets/settings the new version needs are added, with default values.
# =============================================================================
_git() { git -C "${SCRIPT_DIR}" -c safe.directory="${SCRIPT_DIR}" "$@"; }

# Files a service reads at start → services to restart after a change
UPDATE_MAP=(
  "config/portal/|portal intake"
  "config/intake/|intake"
  "config/holmes/|holmes portal"
  "config/vector/|vector"
  "config/authelia/|authelia"
  "runtime/authelia/|authelia"
  "config/traefik/|traefik"
  "config/superset/|superset"
  "config/netbox/|netbox netbox-worker"
  "config/clickhouse/local-server.xml|clickhouse"
  "config/llm/|vllm"
)

# Adds to .env the keys a newer version introduced (existing values stay)
_env_add_missing() {
  local key="$1" val="$2" comment="${3:-}"
  grep -qE "^${key}=" "${ENV_FILE}" && return 0
  { [[ -n "${comment}" ]] && printf '# %s\n' "${comment}"; printf '%s=%s\n' "${key}" "${val}"; } >> "${ENV_FILE}"
  ok ".env: + ${key}=${val}"
  UPD_ENV_ADDED=1
}

# The "hydra" command in PATH (link to ./hydra in this folder) + nightly backup
# Nightly backup (BACKUP_DAILY=true): /etc/cron.d/hydra-backup at 02:17
install_backup_cron() {
  local cron=/etc/cron.d/hydra-backup
  [[ -d /etc/cron.d ]] || return 0
  if [[ "$(env_get BACKUP_DAILY true)" == "true" && "$(env_get HYDRA_ROLE single)" != "standby" && -f "${SCRIPT_DIR}/backup.sh" ]]; then
    printf '# Hydra AIOps — nightly backup (BACKUP_DAILY in .env)\nSHELL=/bin/bash\nPATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n17 2 * * * root %q backup --quiet >/dev/null 2>&1\n' \
      "${SCRIPT_DIR}/backup.sh" > "${cron}.tmp" && chmod 644 "${cron}.tmp" && mv -f "${cron}.tmp" "${cron}"
  else
    rm -f "${cron}"
  fi
}

install_cli() {
  [[ -f "${SCRIPT_DIR}/hydra" ]] || return 0
  chmod 755 "${SCRIPT_DIR}/hydra" "${SCRIPT_DIR}/install.sh" "${SCRIPT_DIR}/diag.sh" "${SCRIPT_DIR}/backup.sh" "${SCRIPT_DIR}/standby.sh" 2>/dev/null || true
  install_backup_cron
  if [[ "$(readlink -f /usr/local/bin/hydra 2>/dev/null)" != "${SCRIPT_DIR}/hydra" ]]; then
    ln -sfn "${SCRIPT_DIR}/hydra" /usr/local/bin/hydra \
      && ok "The 'hydra' command is installed (hydra help)" \
      || warn "The 'hydra' command was not installed (/usr/local/bin not writable)."
  fi
}

option_update() {
  local from="${UPDATE_FROM:-}"
  title "Option 5: Update (git pull + apply)"
  [[ -f "${ENV_FILE}" ]] || die ".env not found — Hydra is not installed. Run Option 1 first."

  # --- 1) Fetching changes (first pass only; after the pull the NEW install.sh runs) ---
  if [[ -z "${UPDATE_APPLY:-}" ]]; then
    if [[ -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
      local dirty
      dirty="$(_git status --porcelain --untracked-files=no 2>/dev/null || true)"
      if [[ -n "${dirty}" ]]; then
        warn "These tracked files were changed on the server — an update would overwrite them:"
        printf '%s\n' "${dirty}" | sed 's/^/    /'
        hint "Save them (git stash) or revert them (git checkout -- <file>), then rerun."
        die "Update aborted, nothing was changed."
      fi
      from="$(_git rev-parse HEAD)"
      # If the previous update did not finish (e.g. stopped at the schema), compare from the last
      # SUCCESSFULLY applied version — otherwise the changes of the interrupted attempt would not be applied
      # (e.g. the restart of services whose files changed).
      local applied=""
      applied="$(cat "${SCRIPT_DIR}/.update_applied" 2>/dev/null || true)"
      if [[ "${applied}" =~ ^[0-9a-f]{40}$ ]] && _git cat-file -e "${applied}^{commit}" 2>/dev/null \
         && [[ "${applied}" != "${from}" ]]; then
        warn "The previous update did not finish — also applying changes since version ${applied:0:7}"
        from="${applied}"
      fi
      info "Current version: $(_git log -1 --format='%h  %cd  %s' --date=format:'%Y-%m-%d %H:%M')"
      if run_step "Fetching changes from git" _git fetch -q origin main; then
        # Only a commit signed with a key trusted on THIS server is installed (audit P4-08; hydra signing)
        local sig=0; hydra_check_signature "${SCRIPT_DIR}" FETCH_HEAD || sig=$?
        case "${sig}" in
          0) ok "The new version is signed with a trusted key." ;;
          1) die "The new version on git is NOT signed with a trusted key — nothing was installed. (hydra signing)" ;;
          *) warn "Signatures are not checked on this server yet (turn it on: hydra signing trust)." ;;
        esac
        if _git merge-base --is-ancestor HEAD FETCH_HEAD 2>/dev/null; then
          run_step "Moving to the new version" _git merge --ff-only --quiet FETCH_HEAD \
            || die "Could not move to the new version (git merge). Nothing else was changed."
        elif ! _git merge-base HEAD FETCH_HEAD >/dev/null 2>&1; then
          # The history on GitHub was replaced (e.g. Hydra 2.0 = one new commit): a fast-forward cannot follow it.
          # The tree is clean (checked above) and .env, secrets/, certs/, runtime/ are not tracked, so nothing local is lost.
          warn "Hydra's git history was replaced by a new version — switching to it."
          _git tag -f "before-$(_git rev-parse --short HEAD)" HEAD >/dev/null 2>&1 || true
          run_step "Switching to the new version" _git reset --hard --quiet FETCH_HEAD \
            || die "Could not switch to the new version (git reset). Nothing else was changed."
        else
          warn "This server has its own commits that are not on git — not changed. Applying the files already on the server."
        fi
      else
        warn "git fetch failed (no internet or GitHub access?). Applying the files already on the server."
      fi
    else
      warn "This is not a git checkout — applying the files already on the server (e.g. copied manually)."
    fi
    # install.sh itself may have changed: the NEW version of the script continues
    UPDATE_APPLY=1 UPDATE_FROM="${from}" exec bash "${SCRIPT_DIR}/install.sh" update
  fi

  install_cli

  # --- 2) What is new ---
  local to="" changed=()
  if [[ -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
    to="$(_git rev-parse HEAD 2>/dev/null || true)"
    if [[ -n "${from}" && "${from}" != "${to}" ]]; then
      section "New changes"
      _git log --format='  %h  %s' "${from}..${to}" | head -30
      mapfile -t changed < <(_git diff --name-only "${from}" "${to}")
    elif [[ -n "${from}" ]]; then
      ok "No new changes on git — checking that everything is applied."
    fi
  fi
  local all_files=0
  [[ -z "${from}" ]] && all_files=1   # no git history: assume everything may have changed

  # --- 2a) AI investigations that the restart would cut off: warn, log, stop cleanly ---
  local ai_restart=${all_files} f
  for f in "${changed[@]}"; do
    case "${f}" in config/holmes/*|config/portal/*|config/llm/*|versions.env|docker-compose.yml) ai_restart=1 ;; esac
  done
  [[ "${ai_restart}" -eq 1 ]] && hydra_ai_interrupt "${SCRIPT_DIR}" "hydra update"

  # --- 2b) Backup BEFORE anything is applied (BACKUP_ON_UPDATE=false turns it off) ---
  if [[ "$(env_get BACKUP_ON_UPDATE true)" != "false" && -x "${SCRIPT_DIR}/backup.sh" ]]; then
    section "Backup before the update"
    if "${SCRIPT_DIR}/backup.sh" backup --quiet; then
      ok "Backup saved in $(env_get BACKUP_DIR /var/backups/hydra) (list: hydra backup list)"
    else
      warn "Backup failed — the update continues. Check later: hydra backup"
    fi
  fi

  # --- 3) Settings and secrets: existing ones stay, only what is missing is added ---
  load_env
  PG_LOCAL="false"; [[ "${PG_HOST:-postgres}" == "postgres" ]] && PG_LOCAL="true"
  section "Settings and secrets (existing ones are kept)"
  UPD_ENV_ADDED=0
  local par=4
  [[ "${AI_MODE:-}" == "local" && "${AI_ENGINE:-}" == "ollama" && "${OLLAMA_GPU:-true}" != "true" ]] && par=1
  _env_add_missing OLLAMA_NUM_PARALLEL "${par}" "Parallel Ollama requests (CPU 1, GPU 4)"
  _env_add_missing SIEM_ENABLED "false" "Optional: copy of all logs to an external SIEM (nothing depends on it)"
  _env_add_missing SIEM_ENDPOINT ""
  _env_add_missing SIEM_PROTOCOL "tcp"
  _env_add_missing SIEM_CA_FILE ""
  _env_add_missing SILENT_LOG_MINUTES "60" "A device that used to send logs and is silent this many minutes → card in INCIDENTS (0 = off)"
  local start_tls=false; [[ "$(env_get LDAP_URL)" == ldap://* ]] && start_tls=true
  _env_add_missing LDAP_START_TLS "${start_tls}" "ldap:// → StartTLS (true); ldaps:// → false (already TLS)"
  _env_add_missing LOG_SOURCE_CIDRS "" "Log senders allowed to send syslog/JSON logs (comma separated IPs/CIDRs; empty = everyone)"
  _env_add_missing LOG_MAX_PER_MIN_PER_SOURCE "30000" "Max log messages per minute from ONE sender; more is dropped (0 = no limit)"
  _env_add_missing BACKUP_DIR "/var/backups/hydra" "Backups (hydra backup / hydra restore): folder, how many are kept, nightly, before every update"
  _env_add_missing BACKUP_KEEP "7"
  _env_add_missing BACKUP_DAILY "true"
  _env_add_missing BACKUP_ON_UPDATE "true"
  _env_add_missing BACKUP_CLICKHOUSE_LOGS "false"
  _env_add_missing CLICKHOUSE_SECURE "false" "HTTPS to the Storage server (true = encrypted; its CA certificate goes into certs/trusted/)"
  local steps=30; [[ "${AI_MODE:-}" == "local" && "${AI_ENGINE:-}" == "ollama" && "${OLLAMA_GPU:-true}" != "true" ]] && steps=15
  _env_add_missing AI_MAX_STEPS "${steps}" "Max HolmesGPT investigation steps (CPU 15, GPU/AI server 30)"
  _env_add_missing AI_MAX_RUN_MINUTES "30" "One AI investigation is stopped after this many minutes (frees the model)"
  _env_add_missing ZABBIX_SYNC_MINUTES "1" "Sync with Zabbix (read-only): every N minutes, 0 = only the SYNC button / hydra zabbix sync"
  _env_add_missing RESOLVED_SHOW_MINUTES "60" "INCIDENTS: minutes a problem Zabbix resolved stays visible (greyed)"
  _env_add_missing HOST_HISTORY "on" "Host history in every AI question (repeats, flapping, earlier conclusion, other hosts at the same time)"
  _env_add_missing HOST_HISTORY_HOURS "24" "Host history: how many hours back (1-168)"
  _env_add_missing LOADTEST_AI_PER_KIND "3" "Load test: AI analyses per alarm kind (hydra loadtest ai)"
  _env_add_missing LOADTEST_AI_MAX "60" "Load test: AI analyses in one test at most"
  _env_add_missing AI_LIGHT "off" "Light AI mode for tests: on | off (hydra ai light on|off)"
  _env_add_missing AI_LIGHT_STEPS "3" "Light AI mode: model calls per analysis (2 lookups + the answer)"
  _env_add_missing AI_LIGHT_CONTEXT "6144" "Light AI mode: context tokens"
  _env_add_missing AI_LIGHT_OUTPUT "2048" "Light AI mode: tokens of the answer (small models think first)"
  _env_add_missing AI_LIGHT_TOOL_TOKENS "700" "Light AI mode: largest tool answer in tokens"
  _env_add_missing LLM_TUNNEL "off" "Tunnel to an AI server at another site: on | off (./install.sh → option 1 → AI model)"
  _env_add_missing LLM_TUNNEL_PUBLIC_HOST "" "Tunnel: address the AI server reaches Hydra at (public IP of Hydra's site)"
  _env_add_missing LLM_TUNNEL_PORT "2222" "Tunnel: TCP port on that address, forwarded to this server"
  _env_add_missing LLM_TUNNEL_TARGET "127.0.0.1:8000" "Tunnel: the model on the AI server, as seen there"
  # Light mode: small models used up the answer room thinking → the old defaults 4096 / 1024 become 6144 / 2048
  if grep -qE '^AI_LIGHT_OUTPUT=1024$' "${ENV_FILE}"; then
    sed -i 's/^AI_LIGHT_OUTPUT=1024$/AI_LIGHT_OUTPUT=2048/; s/^AI_LIGHT_CONTEXT=4096$/AI_LIGHT_CONTEXT=6144/' "${ENV_FILE}"
    ok ".env: light mode answer 1024 → 2048 tokens, context 4096 → 6144 (room for the answer)"
    UPD_ENV_ADDED=1
  fi
  _env_add_missing LOADTEST_CLOSE_AT_END "off" "Load test: off = the test problems stay open at the end for review (hydra loadtest clean closes them); on = closed at the end"
  # 2.0 → the sync is the safety net of the direct webhook: the old default 5 becomes 1 (other values stay)
  if grep -qE '^ZABBIX_SYNC_MINUTES=5$' "${ENV_FILE}"; then
    sed -i 's/^ZABBIX_SYNC_MINUTES=5$/ZABBIX_SYNC_MINUTES=1/' "${ENV_FILE}"
    ok ".env: ZABBIX_SYNC_MINUTES 5 → 1 (safety net of the direct Zabbix webhook)"
    UPD_ENV_ADDED=1
  fi
  _env_add_missing ZABBIX_SYNC_SEVERITY "warning" "Lowest Zabbix level that is synced — the same as the condition of the Zabbix action (change: hydra zabbix level <level>)"
  _env_add_missing LOG_MIN_SEVERITY "info" "Lowest syslog level kept in hydra.logs: emerg alert crit err warning notice info debug"
  _env_add_missing AI_MEMORY_SEMANTIC "on" "Memory also finds similar cases by meaning (small embedding model in the local Ollama; off = by alert name only)"
  _env_add_missing EMBED_MODEL "nomic-embed-text" "Embedding model for the semantic memory"
  _env_add_missing AI_MEMORY "on" "Memory: earlier analyses of the same kind of alert, rated by engineers, go into the AI question (on / off)"
  _env_add_missing LOG_ANOMALY "on" "Unusual logs per device (new kind of record, surge, stopped record) → card in INCIDENTS (on / off)"
  _env_add_missing LOG_ANOMALY_IGNORE "" "Records containing any of these words are never reported as unusual (comma separated)"
  _env_add_missing ALERT_DEDUP_MINUTES "15" "Alert storms: the same host is investigated at most once in this many minutes"
  _env_add_missing HYDRA_SUPERADMINS_GROUP "Hydra-SuperAdmins" "Super admins: Settings and the Users page (the installation admin is always one)"
  # A local NetBox is read through Traefik's netbox-api door now (audit P1-04): the old direct address moves
  if [[ "$(env_get NETBOX_MODE local)" == "local" && "$(env_get NETBOX_URL "")" == "http://netbox:8080" ]]; then
    sed -i 's|^NETBOX_URL=http://netbox:8080$|NETBOX_URL=http://netbox-api:8083|' "${ENV_FILE}"
    ok ".env: NETBOX_URL=http://netbox-api:8083 (NetBox is read through Traefik)"
  fi
  _env_add_missing HYDRA_ROLE "single" "Second Hydra server (hydra standby): single | primary | standby"
  _env_add_missing STANDBY_PEER "" "The other Hydra server (hydra standby setup / allow)"
  _env_add_missing STANDBY_SYNC_MINUTES "15" "Minutes between copies to the standby server (5-60)"
  _env_add_missing AI_GROUP_SECONDS "180" "Alert storm: the same alert on other hosts within this many seconds gets the first analysis (0 = off)"
  _env_add_missing AI_MIN_SEVERITY "warning" "Lowest Zabbix level the AI analyses (warning = Warning, Average, High, Disaster)"
  _env_add_missing INTAKE_ASK_GIVE_UP_MINUTES "15" "hydra-intake: minutes without the portal taking an alert before the AI analysis FAILED email"
  _env_add_missing HYDRA_2FA "off" "Two-factor sign-in (TOTP): off | admin (Settings) | all (everything)"
  _env_add_missing HYDRA_DOCKER_NET "192.168.252" "Docker networks: first three octets of a FREE /24 in your company (otherwise Docker takes 172.17–172.31)"
  _align_sync_level
  if ! _zbx_web_fix; then
    sed -i "s|^ZABBIX_WEB_URL=.*|ZABBIX_WEB_URL=$(sed_escape "${ZABBIX_WEB_URL}")|" "${ENV_FILE}"
    ok ".env: ZABBIX_WEB_URL=${ZABBIX_WEB_URL}"
    UPD_ENV_ADDED=1
  fi
  [[ "${UPD_ENV_ADDED}" -eq 0 ]] && ok ".env: all settings present"
  load_env
  PG_LOCAL="false"; [[ "${PG_HOST:-postgres}" == "postgres" ]] && PG_LOCAL="true"
  local before_rt after_rt
  mkdir -p "${RUNTIME_DIR}"
  before_rt="$(find "${RUNTIME_DIR}" -type f -exec sha256sum {} + 2>/dev/null | sort || true)"
  generate_secrets
  ensure_llm_tunnel_secrets
  ensure_intake
  ensure_notify
  ensure_proxy_key
  render_templates
  after_rt="$(find "${RUNTIME_DIR}" -type f -exec sha256sum {} + 2>/dev/null | sort || true)"
  if [[ "${before_rt}" != "${after_rt}" ]]; then
    while read -r f; do [[ -n "${f}" ]] && changed+=("${f#"${SCRIPT_DIR}/"}"); done < <(
      { diff <(printf '%s\n' "${before_rt}") <(printf '%s\n' "${after_rt}") || true; } | sed -n 's/^[<>] [0-9a-f]*  //p' | sort -u)
  fi

  docker_networks_apply

  # --- 4) Docker images (new versions from versions.env, Superset if its Dockerfile changed) ---
  title "Docker images"
  local f rebuild_superset=0
  for f in "${changed[@]}"; do
    [[ "${f}" == config/superset/Dockerfile || "${f}" == config/superset/requirements* ]] && rebuild_superset=1
  done
  if [[ "${rebuild_superset}" -eq 1 ]]; then
    # shellcheck disable=SC1090
    source "${VERSIONS_FILE}"
    run_step "Rebuilding the Superset image (Dockerfile changed)" \
      docker build --quiet --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
        -t "${SUPERSET_IMAGE}" "${SCRIPT_DIR}/config/superset" \
      || die "Superset image build failed."
  fi
  load_offline_bundle_if_needed
  ensure_embed_model

  # --- 5) ClickHouse schema (every change is "IF NOT EXISTS" — data stays) ---
  title "ClickHouse"
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    setup_local_clickhouse
  elif [[ -n "${CLICKHOUSE_HOST:-}" ]]; then
    local schema_changed=0
    for f in "${changed[@]}"; do [[ "${f}" == config/clickhouse/init_schema.sql ]] && schema_changed=1; done
    if [[ "${schema_changed}" -eq 1 || "${all_files}" -eq 1 ]]; then
      warn "The schema changed — rerun on the Storage server (data is kept):"
      printf '    scp %s <storage-server>:/tmp/\n' "${OUT_DIR}/clickhouse_init.sql"
      printf '    clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql\n'
      printf '    shred -u /tmp/clickhouse_init.sql\n'
    else
      ok "Schema unchanged."
    fi
  else
    info "ClickHouse not configured — skipping."
  fi

  # --- 6) Start: compose recreates containers whose definition/image changed ---
  title "Applying changes"
  retire_automation_modules
  run_step "Validating docker-compose.yml" \
    docker compose --env-file "${ENV_FILE}" config --quiet \
    || die "docker-compose.yml invalid with this .env."
  run_step "Updating containers (changed ones only)" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build --quiet-pull --remove-orphans \
    || { show_failed_containers
         die "Updating containers failed (see logs above)."; }
  retire_automation_leftovers
  retire_zammad_leftovers
  retire_keep_leftovers

  # Services that read changed files (config/, runtime/) only at start → restart
  local running=() restart=() entry prefix svcs s
  mapfile -t running < <(docker compose --env-file "${ENV_FILE}" ps --services --status running 2>/dev/null)
  for entry in "${UPDATE_MAP[@]}"; do
    prefix="${entry%%|*}"; svcs="${entry#*|}"
    local hit="${all_files}"
    for f in "${changed[@]}"; do [[ "${f}" == "${prefix}"* ]] && { hit=1; break; }; done
    [[ "${hit}" -eq 1 ]] || continue
    for s in ${svcs}; do
      for r in "${running[@]}"; do [[ "${r}" == "${s}" ]] && restart+=("${r}"); done
    done
  done
  if [[ "${#restart[@]}" -gt 0 ]]; then
    mapfile -t restart < <(printf '%s\n' "${restart[@]}" | sort -u)
    run_step "Restarting services with changed files: ${restart[*]}" \
      docker compose --env-file "${ENV_FILE}" restart "${restart[@]}" \
      || warn "Restart failed for a service — sudo ./install.sh 3"
  else
    ok "No service needs a restart."
  fi

  # --- 7) Manual steps the script cannot do ---
  for f in "${changed[@]}"; do
    if [[ "${f}" == config/zabbix/hydra-webhook-mediatype.js ]]; then
      warn "The Zabbix script changed: Settings → Zabbix → download the media type again and import it in Zabbix (Update existing)"
    fi
  done

  [[ -n "${to}" ]] && printf '%s\n' "${to}" > "${SCRIPT_DIR}/.update_applied"
  wait_containers_settle 120
  show_failed_containers
  box "${GUM_OKC}" \
    "Update finished" \
    "" \
    "Version: $( [[ -n "${to}" ]] && _git log -1 --format='%h  %s' | cut -c1-64 || printf '—')" \
    "Passwords, tokens, .env and certificates were not changed." \
    "" \
    "Portal: Ctrl+F5 in the browser." \
    "Check: hydra status   ·   all commands: hydra help"
}

# After a restart some services (e.g. NetBox while its database migrates) fail a few times and
# come up again — that is not an error. We wait for them to settle before reporting a problem.
_count_failing() {
  docker compose --env-file "${ENV_FILE}" ps -a --format '{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null \
    | awk -F'|' '!($1=="exited" && $3=="0") && ($2=="unhealthy" || $2=="starting" || $1=="restarting" || $1=="exited" || $1=="dead")' | wc -l
}
wait_containers_settle() {
  local max="${1:-120}" waited=0 n
  n="$(_count_failing)"
  [[ "${n}" -eq 0 ]] && return 0
  info "Waiting for services to come up (up to ${max} s)…"
  while [[ "${waited}" -lt "${max}" ]]; do
    sleep 5; waited=$((waited + 5))
    n="$(_count_failing)"
    [[ "${n}" -eq 0 ]] && { ok "All services are up (${waited} s)"; return 0; }
  done
  return 0
}

# After a failed start: which containers do not run + the last lines of their logs
show_failed_containers() {
  local svc state health code nfail=0
  # "|" and not TAB: an empty field (e.g. no healthcheck) would otherwise "merge" with the next one
  while IFS='|' read -r svc state health code; do
    [[ -z "${svc}" ]] && continue
    if [[ "${state}" == "exited" && "${code}" == "0" ]]; then continue; fi   # init containers
    if [[ "${health}" == "unhealthy" || "${state}" == "exited" || "${state}" == "restarting" || "${state}" == "dead" ]]; then
      nfail=1
      printf '\n'
      err "${svc}: ${state}${health:+ (${health})}$([[ "${state}" != "running" ]] && printf ', exit %s' "${code}")"
      docker compose --env-file "${ENV_FILE}" logs --no-color --tail 25 "${svc}" 2>&1 | sed 's/^/    /'
    fi
  done < <(docker compose --env-file "${ENV_FILE}" ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null)
  if [[ "${nfail}" -eq 1 ]]; then
    printf '\n'
    hint "Full log of a service: sudo docker compose logs <service>"
  fi
  return 0
}

# What was skipped + the local admin account until AD is set up
show_pending_summary() {
  local lines=() item
  if [[ "${#SKIPPED[@]}" -gt 0 ]]; then
    lines+=("Skipped — the system runs, but enter these later:" "")
    for item in "${SKIPPED[@]}"; do lines+=("  ${S_SKIP} ${item}"); done
    lines+=("" "When ready: sudo ./install.sh 1 (all entered values are offered again,")
    lines+=("you only fill in what is missing).")
  fi
  if [[ -z "${LDAP_URL}" || ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    [[ "${#lines[@]}" -gt 0 ]] && lines+=("")
    lines+=("Sign-in until AD is connected (local admin):")
    lines+=("  user:  ${HYDRA_ADMIN_USER:-admin}")
    lines+=("  password: sudo cat secrets/authelia_local_admin_password  (or Option 4)")
  fi
  [[ "${#lines[@]}" -gt 0 ]] && box "${GUM_WARNC}" "${lines[@]}"
  return 0
}

# =============================================================================
#  OPTION 3 — Health check
# =============================================================================
HC_FAIL=0
hc_ok()   { printf '  %s%s%s %s\n' "${C_GRN}" "${S_OK}" "${C_RST}" "$*"; }
hc_fail() { printf '  %s%s%s %s\n' "${C_RED}" "${S_ERR}" "${C_RST}" "$*"; HC_FAIL=$((HC_FAIL + 1)); }
hc_warn() { printf '  %s%s%s %s\n' "${C_YLW}" "${S_WARN}" "${C_RST}" "$*"; }

tcp_check() { timeout 5 bash -c "exec 3<>/dev/tcp/$1/$2" >/dev/null 2>&1; }

option_healthcheck() {
  title "Option 3: Health check"
  load_env
  HC_FAIL=0

  section "Containers on the Hydra server"
  local name state health code
  # "|" and not TAB: an empty field (no healthcheck) would otherwise merge with the next one
  while IFS='|' read -r name state health code; do
    [[ -z "${name}" ]] && continue
    # One-shot init containers: they do their job and exit on purpose (exit 0)
    if [[ "${name}" == *superset-init* ]]; then
      if [[ "${state}" == "exited" && "${code}" == "0" ]]; then
        hc_ok "${name}: completed"
      elif [[ "${state}" == "exited" ]]; then
        hc_fail "${name}: finished with error (exit ${code})"
      else
        hc_warn "${name}: ${state}"
      fi
      continue
    fi
    if [[ "${state}" == "running" && ( -z "${health}" || "${health}" == "healthy" ) ]]; then
      hc_ok "${name}: ${state}${health:+ (${health})}"
    elif [[ "${health}" == "starting" ]]; then
      hc_warn "${name}: starting"
    else
      hc_fail "${name}: ${state}${health:+ (${health})}"
    fi
  done < <(docker compose --env-file "${ENV_FILE}" ps -a --format '{{.Name}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null)

  if [[ "${AI_MODE:-external}" == "local" ]]; then
    section "Local LLM (${AI_ENGINE:-vllm})"
  else
    section "AI server (${AI_ENGINE:-vllm})"
  fi
  local models
  if [[ -z "${AI_LLM_BASE_URL:-}" ]]; then
    hc_warn "LLM not configured (skipped) → Option 1"
  elif models="$(llm_request /models "" 10)" && [[ -n "${models}" ]]; then
    hc_ok "${AI_LLM_BASE_URL}/models"
    if grep -qF "\"${AI_LLM_MODEL}\"" <<< "${models}"; then
      hc_ok "Model available: ${AI_LLM_MODEL}"
    else
      hc_fail "Model NOT found: ${AI_LLM_MODEL}"
    fi
    # Tool calling test — HolmesGPT does not work without tool calling
    local tool_test
    [[ -n "${GUM}" ]] && hint "Testing tool calling on the model (up to 3 min)…"
    tool_test="$(llm_request /chat/completions "{
        \"model\": \"${AI_LLM_MODEL}\",
        \"messages\": [{\"role\": \"user\", \"content\": \"What time is it in Belgrade? Call the tool.\"}],
        \"tools\": [{\"type\": \"function\", \"function\": {\"name\": \"get_time\", \"description\": \"Returns the current time for a city\",
          \"parameters\": {\"type\": \"object\", \"properties\": {\"city\": {\"type\": \"string\"}}, \"required\": [\"city\"]}}}],
        \"tool_choice\": \"auto\", \"max_tokens\": 1024
      }" 180 || true)"
    if grep -q '"tool_calls"' <<< "${tool_test}" && grep -q 'get_time' <<< "${tool_test}"; then
      hc_ok "Tool calling works"
    elif [[ "${AI_ENGINE:-vllm}" == "ollama" ]]; then
      hc_fail "Tool calling does NOT work — choose a model tagged \"tools\" (e.g. ${OLLAMA_LOCAL_DEFAULT}) and a newer Ollama"
    else
      hc_fail "Tool calling does NOT work — vLLM must run with: --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3"
    fi
  elif [[ "${AI_MODE:-external}" == "local" ]]; then
    hc_fail "Local LLM not responding (model load takes up to 15 min; docker compose logs $([[ "${AI_ENGINE}" == vllm ]] && echo vllm || echo ollama))"
  else
    hc_fail "AI server unreachable: ${AI_LLM_BASE_URL}"
  fi

  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    section "ClickHouse (local container)"
  else
    section "Storage server (ClickHouse)"
  fi
  if [[ -z "${CLICKHOUSE_HOST:-}" ]]; then
    hc_warn "ClickHouse not configured (skipped) — logs wait in the buffer → Option 1"
  elif ch_ping; then
    hc_ok "ClickHouse: $(ch_where)"
    local ro_pw w_pw cnt
    ro_pw="$(cat "${SECRETS_DIR}/ch_ro_password")"
    w_pw="$(cat "${SECRETS_DIR}/ch_writer_password")"
    if cnt="$(ch_sql hydra_ro "${ro_pw}" "SELECT count() FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR")"; then
      hc_ok "hydra_ro: read works; logs in the last hour: ${cnt//[[:space:]]/}"
    elif [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
      hc_fail "hydra_ro: login/read failed (rerun Option 1 — it applies the schema)"
    else
      hc_fail "hydra_ro: login/read failed (run out/clickhouse_init.sql on the Storage server)"
    fi
    if ch_sql hydra_writer "${w_pw}" "SELECT 1" >/dev/null; then
      hc_ok "hydra_writer: login works"
    else
      hc_fail "hydra_writer: login failed"
    fi
  else
    hc_fail "ClickHouse unreachable: $(ch_where)"
  fi

  section "Zabbix"
  if [[ -z "${ZABBIX_API_URL:-}" ]]; then
    hc_warn "Zabbix not configured (skipped) → Option 1"
  else
  local zcurl=(-fsS --max-time 10)
  [[ "${ZABBIX_VERIFY_SSL}" == "false" ]] && zcurl+=(-k)
  local zver
  zver="$(curl "${zcurl[@]}" \
    -H 'Content-Type: application/json-rpc' \
    -d '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' "${ZABBIX_API_URL}" 2>/dev/null \
    | grep -oE '"result":"[^"]+"' | cut -d'"' -f4 || true)"
  if [[ -n "${zver}" ]]; then
    hc_ok "Zabbix API version ${zver}"
    local ztoken zhosts
    ztoken="$(cat "${SECRETS_DIR}/zabbix_api_token" 2>/dev/null || true)"
    zhosts="$(curl "${zcurl[@]}" \
      -H 'Content-Type: application/json-rpc' -H "Authorization: Bearer ${ztoken}" \
      -d '{"jsonrpc":"2.0","method":"host.get","params":{"countOutput":true},"id":1}' "${ZABBIX_API_URL}" 2>/dev/null || true)"
    if grep -q '"result"' <<< "${zhosts}"; then
      hc_ok "Zabbix token works, host count: $(grep -oE '"result":"[0-9]+"' <<< "${zhosts}" | cut -d'"' -f4)"
    else
      hc_fail "Zabbix token does not work (secrets/zabbix_api_token)"
    fi
  else
    hc_fail "Zabbix API unreachable: ${ZABBIX_API_URL}"
  fi
  fi

  section "Active Directory and SMTP"
  local ldap_port
  ldap_port="$(printf '%s' "${LDAP_URL}" | sed -nE 's#^ldaps?://[^:/]+:([0-9]+).*#\1#p')"
  [[ -z "${ldap_port}" ]] && { [[ "${LDAP_URL}" == ldaps* ]] && ldap_port=636 || ldap_port=389; }
  if [[ -z "${LDAP_URL:-}" ]]; then
    hc_warn "AD not configured — sign in with the local admin (Option 4) → Option 1"
  elif [[ ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    hc_warn "AD service account password not set — local admin sign-in → Option 1"
  elif tcp_check "${LDAP_TLS_SERVER_NAME}" "${ldap_port}"; then
    hc_ok "AD ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  else
    hc_fail "AD unreachable: ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  fi
  if [[ -z "${SMTP_HOST:-}" ]]; then
    hc_warn "SMTP not configured (skipped) — no email is sent → Option 1"
  elif tcp_check "${SMTP_HOST}" "${SMTP_PORT}"; then
    hc_ok "SMTP ${SMTP_HOST}:${SMTP_PORT}"
  else
    hc_fail "SMTP unreachable: ${SMTP_HOST}:${SMTP_PORT}"
  fi

  section "NetBox (${NETBOX_MODE:-local})"
  local nb_tok nb_auth nb_body nb_k=()
  nb_tok="$(cat "${SECRETS_DIR}/netbox_ro_token" 2>/dev/null || true)"
  if [[ "${NETBOX_MODE:-local}" == "external" ]]; then
    [[ "${NETBOX_VERIFY_SSL}" == "false" ]] && nb_k=(-k)
    if [[ -z "${nb_tok}" || "${nb_tok}" == PENDING* ]]; then
      hc_warn "NetBox token not set yet → Option 4"
    else
      [[ "${nb_tok}" == nbt_* ]] && nb_auth="Bearer ${nb_tok}" || nb_auth="Token ${nb_tok}"
      nb_body="$(curl -fsS --max-time 10 "${nb_k[@]}" -H "Authorization: ${nb_auth}" -H 'Accept: application/json' \
        "${NETBOX_URL}/api/status/" 2>/dev/null || true)"
      if grep -q '"netbox-version"' <<< "${nb_body}"; then
        hc_ok "External NetBox works, version $(grep -oE '"netbox-version"[[:space:]]*:[[:space:]]*"[^"]+"' <<< "${nb_body}" | cut -d'"' -f4)"
      else
        hc_fail "External NetBox unreachable or token invalid: ${NETBOX_URL}"
      fi
    fi
  else
    if [[ -z "${nb_tok}" || "${nb_tok}" == PENDING* ]]; then
      hc_warn "NetBox token for HolmesGPT not set yet → Option 4"
    else
      hc_ok "NetBox token is set"
    fi
  fi

  section "Configuration"
  local dir_perm writable
  dir_perm="$(stat -c '%a' "${SECRETS_DIR}" 2>/dev/null || echo '?')"
  writable="$(find "${SECRETS_DIR}" -maxdepth 1 -type f -perm /022 2>/dev/null | wc -l)"
  if [[ "${dir_perm}" == "700" && "${writable}" -eq 0 ]]; then
    hc_ok "secrets/: chmod 700 (root only)"
  else
    hc_fail "secrets/: chmod ${dir_perm} — fix: chmod 700 secrets && chmod 644 secrets/*"
  fi

  if [[ "${HC_FAIL}" -eq 0 ]]; then
    box "${GUM_OKC}" "${S_OK} All checks passed."
  else
    box "${GUM_ERRC}" \
      "${S_ERR} Failed checks: ${HC_FAIL}" \
      "" \
      "Service logs: docker compose logs --tail 100 <service>" \
      "Troubleshooting: README.md, section 10"
  fi
}

# =============================================================================
#  OPTION 4 — After installation
# =============================================================================
option_post_install() {
  title "Option 4: Post-install settings"
  load_env

  if [[ -z "${LDAP_URL:-}" || ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    section "Local admin account (AD not connected yet)"
    if confirm "Show the local admin password?" yes; then
      box "${GUM_WARNC}" \
        "user:  ${HYDRA_ADMIN_USER:-admin}" \
        "password: $(cat "${SECRETS_DIR}/authelia_local_admin_password")" \
        "Clear the screen after copying. Once AD is connected (Option 1), this account is no longer used."
    fi
  fi

  section "A) NetBox read-only token for HolmesGPT"
  box "${GUM_ACCENT}" \
    "In NetBox: ${NETBOX_WEB_URL:-https://netbox.${HYDRA_DOMAIN}}" \
    "" \
    "1. Admin → Users → Add: 'hydra-holmes' (no admin rights)" \
    "2. Admin → Permissions → Add: 'hydra-readonly'" \
    "   Actions = ONLY 'Can view'; Object types = DCIM, IPAM, Circuits, Virtualization" \
    "   Users = hydra-holmes" \
    "3. Admin → API Tokens → Add: hydra-holmes, 'Write enabled' OFF" \
    "4. Copy the token: v2 = nbt_<key>.<token> (NetBox 4.5+)" \
    "   or v1 = 40 hex chars (older NetBox)"
  if confirm "Enter the NetBox token now?" yes; then
    local tok
    while true; do
      ask_password tok "NetBox token (nbt_<key>.<token> or 40 hex)"
      [[ "${tok}" =~ ^nbt_[A-Za-z0-9]+\.[A-Za-z0-9]+$ || "${tok}" =~ ^[0-9a-fA-F]{40}$ ]] && break
      warn "Expected a v2 token (nbt_<key>.<token>) or a v1 token (40 hex chars)"
    done
    write_secret netbox_ro_token "${tok}"
    unset tok
    run_step "Restarting HolmesGPT with the new token" \
      docker compose --env-file "${ENV_FILE}" up -d --force-recreate --no-deps holmes
  fi

  section "B) Connecting Zabbix to Hydra (webhook)"
  box "${GUM_ACCENT}" \
    "Easiest: portal → Settings → Zabbix → DOWNLOAD MEDIA TYPE (URL and key filled in)," \
    "then in Zabbix: Alerts → Media types → Import." \
    "" \
    "  Name:    Hydra   (Type: Webhook, script config/zabbix/hydra-webhook-mediatype.js)" \
    "    hydraUrl = https://portal.${HYDRA_DOMAIN}/alerts/zabbix" \
    "    hydraKey = (shown below on request)" \
    "" \
    "Users: user 'hydra' with media 'Hydra', all severities" \
    "Actions → Trigger actions: severity >= Warning; problem, recovery AND update → hydra" \
    "Zabbix must trust the Hydra CA: certs/ca/hydra-ca.crt"
  if confirm "Show hydraKey on screen?"; then
    box "${GUM_WARNC}" "hydraKey = $(cat "${SECRETS_DIR}/zabbix_webhook_key")" \
      "Do not share this key; clear the screen after copying."
  fi

}

# =============================================================================
#  MENI
# =============================================================================

show_banner() {
  local logo
  logo="$(cat <<'BANNER'
 _   _           _                 _    ___ ___
| | | |_   _  __| |_ __ __ _      / \  |_ _/ _ \ _ __  ___
| |_| | | | |/ _` | '__/ _` |    / _ \  | | | | | '_ \/ __|
|  _  | |_| | (_| | | | (_| |   / ___ \ | | |_| | |_) \__ \
|_| |_|\__, |\__,_|_|  \__,_|  /_/   \_\___\___/| .__/|___/
       |___/                                    |_|
BANNER
)"
  if [[ -n "${GUM}" ]]; then
    "${GUM}" style --foreground "${GUM_ACCENT}" --bold "${logo}"
    "${GUM}" style --foreground "${GUM_MUTED}" --italic \
      "Air-gapped AIOps for L2/L3 — AI only reads, engineers decide."
  else
    printf '%s%s%s\n' "${C_BLD}" "${logo}" "${C_RST}"
  fi
}

# Status in the menu header (what is already done)
menu_status() {
  local s_bundle s_env s_run
  [[ -f "${BUNDLE_FILE}" ]] && s_bundle="${S_OK}" || s_bundle="${S_DOT}"
  [[ -f "${ENV_FILE}" ]] && s_env="${S_OK}" || s_env="${S_DOT}"
  if [[ -f "${ENV_FILE}" ]] && docker compose --env-file "${ENV_FILE}" ps -q 2>/dev/null | grep -q .; then
    s_run="${S_OK}"; else s_run="${S_DOT}"; fi
  hint "${s_env} configured (.env)   ${s_run} containers running   ${s_bundle} offline bundle"
}

show_menu() {
  local __choice_var="$1"
  printf '\n'
  menu_status
  choose "${__choice_var}" "Choose a step" "${MENU_DEFAULT:-1}" \
    "1  Install — guided settings, images, start|1" \
    "2  Offline bundle — images and models for offline use / another machine|2" \
    "3  Health check — containers, AI, Storage, Zabbix, AD, NetBox|3" \
    "4  Post-install — NetBox token and Zabbix webhook|4" \
    "5  Update — git pull and apply changes, no questions (passwords kept)|5" \
    "0  Exit|0"
}

run_option() {
  case "$1" in
    1) option_install ;;
    2) option_online_staging ;;
    3) option_healthcheck ;;
    4) option_post_install ;;
    5|update) option_update ;;
    0) exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
}

main() {
  ui_init
  # Running an option directly: sudo ./install.sh 3   (no menu)
  if [[ "${1:-}" =~ ^[0-5]$ || "${1:-}" == "update" ]]; then
    run_option "$1"
    return 0
  fi
  show_banner
  local choice
  while true; do
    # Suggested next step in the menu
    if [[ ! -f "${ENV_FILE}" ]]; then MENU_DEFAULT=1
    else MENU_DEFAULT=3; fi
    show_menu choice
    [[ "${choice}" == "0" ]] && exit 0
    # The step runs in a subshell: an error (die/Esc) returns to the menu instead of exiting.
    # set +e/-e around the subshell is needed so "set -e" INSIDE the step still works
    # ("|| rc=$?" would turn off set -e in the step). The ERR trap applies only inside the step,
    # so cancelling a step (die) is not reported as an "unexpected error".
    local rc
    set +e
    trap - ERR
    ( trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR; set -e; run_option "${choice}" )
    rc=$?
    trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      warn "Step did not finish (see messages above)."
    fi
  done
}

main "$@"
