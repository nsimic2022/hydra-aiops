#!/usr/bin/env bash
# =============================================================================
#  HYDRA AIOps — instalaciona skripta za Hydra server
# =============================================================================
#
#  Opcije:
#    1) Instalacija       — vođena podešavanja, tajne (32 bajta entropije;
#                           secrets/ chmod 700), .env, sertifikati, konfiguracije,
#                           Docker slike (iz offline paketa ili sa interneta, uz
#                           progres liniju) i "docker compose up -d"
#    2) Offline paket     — (online) preuzima sve Docker slike i izabrane lokalne
#                           AI modele, pravi Superset sliku sa ClickHouse
#                           drajverom i pakuje sve u
#                           offline-bundle/hydra-aiops-images.tar.gz
#    3) Provera zdravlja  — kontejneri, AI server, Storage server, Zabbix,
#                           AD, SMTP
#    4) Posle instalacije — NetBox read-only token za HolmesGPT i podaci za
#                           Zabbix webhook
#
#  Upotreba:   sudo ./install.sh            (interaktivni gum TUI meni)
#              sudo ./install.sh 3          (direktno opcija 3, bez menija)
#              HYDRA_NO_GUM=1 sudo ./install.sh   (običan tekstualni režim)
#
#  TUI: gum (charmbracelet/gum). Ako nije instaliran, skripta ga sama
#  preuzima u tools/ (online) ili koristi kopiju iz tools/ (offline paket).
#
#  Zahteva: bash 4+, Docker Engine 24+, Docker Compose v2.24+, openssl, curl
# =============================================================================
set -Eeuo pipefail

# -----------------------------------------------------------------------------
# Putanje
# -----------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

ENV_FILE="${SCRIPT_DIR}/.env"
VERSIONS_FILE="${SCRIPT_DIR}/versions.env"
SECRETS_DIR="${SCRIPT_DIR}/secrets"
CERTS_DIR="${SCRIPT_DIR}/certs"
RUNTIME_DIR="${SCRIPT_DIR}/runtime"
OUT_DIR="${SCRIPT_DIR}/out"
BUNDLE_DIR="${SCRIPT_DIR}/offline-bundle"
BUNDLE_FILE="${BUNDLE_DIR}/hydra-aiops-images.tar.gz"
MODELS_DIR="${SCRIPT_DIR}/models"
# Podrazumevani model za LOKALNI Ollama: mali (~3,4 GB), sa pozivanjem alata (tools)
OLLAMA_LOCAL_DEFAULT="qwen3.5:4b"

# Tajne koje skripta generiše automatski (openssl rand -hex 32 = 32 bajta entropije)
GENERATED_SECRETS=(
  pg_superuser_password
  pg_netbox_password
  pg_keep_password
  pg_superset_password
  pg_authelia_password
  redis_password
  netbox_secret_key
  netbox_api_token_pepper
  superset_secret_key
  keep_nextauth_secret
  keep_zabbix_api_key
  authelia_jwt_secret
  authelia_session_secret
  authelia_storage_encryption_key
  ch_ro_password
  ch_writer_password
  pg_rundeck_password
  st2_admin_password
  ch_admin_password
  authelia_local_admin_password
  holmes_api_key
  st2_rabbitmq_password
  st2_redis_password
  st2_mongo_password
  ch_rating_password
)

# Tajne koje unosi administrator (prazne dok se ne unesu)
MANUAL_SECRETS=(
  zabbix_api_token
  netbox_ro_token
  ldap_bind_password
  smtp_password
  llm_api_key
  kubeconfig
)

# -----------------------------------------------------------------------------
# Izgled i jezik
# -----------------------------------------------------------------------------
if [[ -t 1 ]]; then
  # Samo zelena (na crnoj pozadini terminala); stanja se razlikuju po znaku ✔ ! ✘
  C_RED=$'\e[1;32m'; C_GRN=$'\e[32m'; C_YLW=$'\e[32m'; C_BLU=$'\e[92m'
  C_BLD=$'\e[1m'; C_RST=$'\e[0m'
else
  C_RED=""; C_GRN=""; C_YLW=""; C_BLU=""; C_BLD=""; C_RST=""
fi

# Znakovi: Linux konzola (TTY, TERM=linux) nema ✔ ✘ ━ … u fontu → ASCII zamene
if [[ "${TERM:-}" == "linux" || "${HYDRA_ASCII:-0}" == "1" ]]; then
  S_OK="+"; S_ERR="x"; S_WARN="!"; S_INFO="*"; S_SKIP=">"; S_DL="v"; S_DOT="-"
  S_BAR_ON="#"; S_BAR_OFF="."; S_TITLE=">"; S_SPIN="line"
else
  S_OK="✔"; S_ERR="✘"; S_WARN="!"; S_INFO="•"; S_SKIP="»"; S_DL="↓"; S_DOT="·"
  S_BAR_ON="━"; S_BAR_OFF="─"; S_TITLE="▌"; S_SPIN="dot"
fi

LANG_UI="en"

# t "srpski tekst" "english text"  → ispisuje tekst na izabranom jeziku
t() { if [[ "${LANG_UI}" == "en" ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }

# =============================================================================
#  TUI sloj — gum (https://github.com/charmbracelet/gum, MIT licenca)
# =============================================================================
#  Ako gum postoji (u tools/bin/ ili u PATH-u), cela instalacija je vođena
#  kroz gum: meniji, unos, izbor opcija, spinneri i tabele.
#  Ako gum ne postoji i nema interneta, skripta radi u običnom tekstualnom
#  režimu (iste funkcije, isti tok). HYDRA_NO_GUM=1 forsira tekstualni režim.
# =============================================================================
GUM_VERSION="2.0.2"
TOOLS_DIR="${SCRIPT_DIR}/tools"
GUM=""

# Boje (ANSI 256)
# Samo zelena na crnoj pozadini; stanja se razlikuju po znaku (✔ ! ✘), ne po boji
GUM_ACCENT="46"    # jarko zelena — naslovi, kursor, izbor
GUM_MUTED="28"     # tamno zelena — pomoćni tekst
GUM_OKC="42"       # zelena — uspeh
GUM_WARNC="34"     # zelena — upozorenje (znak !)
GUM_ERRC="40"      # zelena — greška (znak ✘, podebljano)
GUM_BG="0"         # crna

gum_arch() {
  case "$(uname -m)" in
    x86_64|amd64)  printf 'x86_64' ;;
    aarch64|arm64) printf 'arm64' ;;
    *)             return 1 ;;
  esac
}

# Preuzima gum arhivu (uz proveru sha256) u tools/ — deo je i offline paketa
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

# Raspakuje gum iz tools/ (offline) ili ga prvo preuzme (online)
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
    printf 'Pripremam gum TUI %s… / Preparing gum TUI…\n' "${GUM_VERSION}"
    if gum_install_local 2>/dev/null; then
      GUM="${TOOLS_DIR}/bin/gum"
    else
      printf 'gum unavailable (offline?) — text mode.\n'
    fi
  fi
  # Zajedničke boje za sve gum komponente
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

# Korisnik je pritisnuo Ctrl+C / Esc u gum komponenti
ui_abort() {
  printf '\n'
  warn "$(t "Prekinuto. Ono što je već sačuvano (secrets/, .env) ostaje; pokrenite ponovo kad budete spremni." \
            "Aborted. Anything already saved (secrets/, .env) is kept; run again when ready.")"
  exit 130
}

# --- Ispis --------------------------------------------------------------------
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

# Preskočena podešavanja (prazan unos) — prikazuju se na kraju instalacije
SKIPPED=()
skipped() {
  SKIPPED+=("$1")
  _line "${GUM_MUTED}" "${C_YLW}" "${S_SKIP}" "$1: $(t "preskočeno — podesite kasnije (Opcija 1)" "skipped — set it later (Option 1)")"
}

# Naslov koraka (okvir)
title() {
  if [[ -n "${GUM}" ]]; then
    printf '\n'
    "${GUM}" style --border rounded --border-foreground "${GUM_ACCENT}" --foreground "${GUM_ACCENT}" \
      --bold --padding "0 2" "$*"
  else
    printf '\n%s== %s ==%s\n' "${C_BLD}" "$*" "${C_RST}"
  fi
}

# Podnaslov sekcije unutar koraka
section() {
  if [[ -n "${GUM}" ]]; then
    printf '\n'
    "${GUM}" style --foreground "${GUM_ACCENT}" --bold "${S_TITLE} $*"
  else
    printf '\n%s— %s —%s\n' "${C_BLD}" "$*" "${C_RST}"
  fi
}

# Sivi pomoćni tekst
hint() {
  if [[ -n "${GUM}" ]]; then
    "${GUM}" style --foreground "${GUM_MUTED}" --italic "  $*"
  else
    printf '  %s\n' "$*"
  fi
}

# Okvir sa više redova (npr. sledeći koraci)
box() {  # box BOJA red1 red2 ...
  local color="$1"; shift
  if [[ -n "${GUM}" ]]; then
    "${GUM}" style --border rounded --border-foreground "${color}" --padding "1 2" --margin "1 0" "$@"
  else
    printf '\n'; printf '  %s\n' "$@"; printf '\n'
  fi
}

on_err() { err "$(t "Neočekivana greška u liniji" "Unexpected error at line") $1: $2"; }
trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR

# -----------------------------------------------------------------------------
# Unos
# -----------------------------------------------------------------------------

# ask VAR "pitanje" "podrazumevano" [regex za proveru] ["pomoćni tekst"]
# ask PROMENLJIVA "pitanje" [podrazumevano] [regex] [napomena]
# Regex koji počinje sa "?" znači OPCIONO polje: prazan unos (Enter) = preskoči.
ask() {
  local __var="$1" __prompt="$2" __default="${3:-}" __regex="${4:-}" __hint="${5:-}" __answer __rc __optional=0
  if [[ "${__regex}" == \?* ]]; then
    __optional=1; __regex="${__regex#\?}"
    if [[ -n "${GUM}" ]]; then
      __hint="${__hint:-$(t "prazno + Enter = preskoči, podesite kasnije" "empty + Enter = skip, set it later")}"
    else
      __hint="${__hint:-$(t "prazno ili - = preskoči, podesite kasnije" "empty or - = skip, set it later")}"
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
        "${__answer:-$(t "— preskočeno" "— skipped")}"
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
      warn "$(t "Neispravan unos, pokušajte ponovo." "Invalid input, please try again.")"
      __default="${__answer}"
      continue
    fi
    printf -v "${__var}" '%s' "${__answer}"
    return 0
  done
}

# confirm "pitanje" [podrazumevano: no|yes] — vraća 0 za DA
confirm() {
  local question="$1" default="${2:-no}" rc=0 answer
  if [[ -n "${GUM}" ]]; then
    local def_flag="--default=false"
    [[ "${default}" == "yes" ]] && def_flag="--default=true"
    "${GUM}" confirm "${question}" "${def_flag}" \
      --affirmative "$(t "Da" "Yes")" --negative "$(t "Ne" "No")" || rc=$?
    [[ "${rc}" -eq 130 ]] && ui_abort
    printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${question}")" \
      "$([[ "${rc}" -eq 0 ]] && t "Da" "Yes" || t "Ne" "No")"
    return "${rc}"
  fi
  local hintyn="[y/N]"; [[ "${default}" == "yes" ]] && hintyn="[Y/n]"
  read -r -p "  ${question} ${hintyn}: " answer || ui_abort
  [[ -z "${answer}" && "${default}" == "yes" ]] && return 0
  [[ "${answer,,}" =~ ^(d|da|y|yes)$ ]]
}

# choose VAR "pitanje" PODRAZUMEVANA_VREDNOST "Opis 1|vrednost1" "Opis 2|vrednost2" ...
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
      read -r -p "  $(t "Izbor" "Choice") [*]: " __answer || ui_abort   # EOF (nema terminala) → prekid
      if [[ -z "${__answer}" && -n "${__default}" ]]; then __answer="${__default}"; break; fi
      # Prihvata i samu vrednost (npr. "0" u meniju), ne samo redni broj
      local __hit=""
      for __i in "${!__values[@]}"; do [[ "${__values[${__i}]}" == "${__answer}" ]] && __hit=1; done
      [[ -n "${__hit}" && -n "${__answer}" ]] && break
      if [[ "${__answer}" =~ ^[0-9]+$ ]] && (( __answer >= 1 && __answer <= ${#__values[@]} )); then
        __answer="${__values[$((__answer - 1))]}"; break
      fi
      warn "$(t "Neispravan izbor." "Invalid choice.")"
    done
  fi
  printf -v "${__var}" '%s' "${__answer}"
}

# ask_password VAR "pitanje" — skriven unos (gum --password ili read -s)
ask_password() {
  local __var="$1" __prompt="$2" __value __rc=0
  if [[ -n "${GUM}" ]]; then
    __value="$("${GUM}" input --password --header "${__prompt}" --placeholder "••••••••" --char-limit 0 --width 90)" || __rc=$?
    [[ "${__rc}" -eq 0 ]] || ui_abort
    printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${__prompt}:")" \
      "$([[ -n "${__value}" ]] && t "(uneto)" "(set)" || t "(prazno)" "(empty)")"
  else
    read -r -s -p "  ${__prompt}: " __value || ui_abort
    printf '\n'
  fi
  printf -v "${__var}" '%s' "${__value}"
}

# ask_secret IME_FAJLA "pitanje" [dozvoli_prazno=0]
ask_secret() {
  local name="$1" prompt="$2" allow_empty="${3:-0}" value file="${SECRETS_DIR}/$1"
  if [[ -s "${file}" && "$(cat "${file}")" != PENDING* ]]; then
    confirm "${prompt} — $(t "već je unet. Promeniti?" "already set. Change?")" || return 0
  fi
  while true; do
    ask_password value "${prompt}"
    if [[ -z "${value}" && "${allow_empty}" != "1" ]]; then
      warn "$(t "Vrednost ne sme biti prazna." "Value must not be empty.")"
      continue
    fi
    break
  done
  write_secret "${name}" "${value}"
}

# write_secret IME VREDNOST — upis bez prelaza u novi red.
# Zaštitu na hostu daje folder secrets/ (chmod 700, samo root). Fajlovi su 644
# jer ih Docker Compose montira sa istim pravima, a deo kontejnera ne radi kao
# root (PostgreSQL, NetBox, Superset, portal) i mora da ih pročita.
write_secret() {
  local file="${SECRETS_DIR}/$1"
  mkdir -p "${SECRETS_DIR}"
  chmod 700 "${SECRETS_DIR}"
  ( umask 077; printf '%s' "$2" > "${file}" )
  chmod 644 "${file}"
}

# run_step "opis" komanda [argumenti...] — spinner dok traje; izlaz samo ako ne uspe
run_step() {
  local step_title="$1"; shift
  if [[ -n "${GUM}" ]]; then
    local cmd=("$@")
    # gum spin pokreće spoljni proces — bash funkciju prosleđujemo kroz "export -f"
    if declare -F "$1" >/dev/null; then
      # shellcheck disable=SC2163  # namerno: izvozi funkciju čije je ime u $1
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
#  Preuzimanje Docker slika sa progres linijom
# =============================================================================
#  Docker Engine API (/images/create) šalje JSON tok sa napretkom svakog sloja.
#  Iz njega računamo jedan procenat po slici (preuzimanje 80 %, raspakivanje
#  20 %, težinski po veličini slojeva) i crtamo jednu liniju:
#    [ 3/27] docker.io/library/traefik:v3.8.1   ━━━━━━━━━━━━━━━━━━────────  64%
#  Ako Docker socket nije dostupan, koristi se "docker pull --quiet".

docker_socket() {
  if [[ "${DOCKER_HOST:-}" == unix://* ]]; then printf '%s' "${DOCKER_HOST#unix://}"
  elif [[ -z "${DOCKER_HOST:-}" ]]; then printf '%s' /var/run/docker.sock
  fi
}

# awk: JSON tok → "P<TAB>procenat" ili "E<TAB>poruka greške"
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

# draw_pull_line LABEL ŠIRINA_LABELE PROCENAT STANJE(run|ok|fail)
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

# pull_image_progress SLIKA OZNAKA ŠIRINA — vraća 0 ako je slika posle toga lokalno prisutna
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

# pull_images SLIKA... — preuzima redom, jedna linija po slici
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

# Escape za sed zamenu (/, &, \ i novi red)
sed_escape() { printf '%s' "$1" | sed -e 's/[\/&|\\]/\\&/g'; }

# Učitava vrednost iz postojećeg .env (za podrazumevane vrednosti pri ponovnom pokretanju)
env_get() {
  local key="$1" default="${2:-}" line
  # Vrednost uneta ranije u ovom pokretanju (izbor "Izmeni" na pregledu) ima prednost
  if [[ "${HYDRA_EDIT_PASS:-0}" == "1" && -n "${!key:-}" ]]; then
    printf '%s' "${!key}"
    return 0
  fi
  if [[ -f "${ENV_FILE}" ]]; then
    line="$(grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 || true)"
    if [[ -n "${line}" ]]; then
      printf '%s' "${line#*=}"
      return 0
    fi
  fi
  printf '%s' "${default}"
}

load_env() {
  [[ -f "${ENV_FILE}" ]] || die "$(t ".env ne postoji — prvo pokrenite Opciju 1." ".env not found — run Option 1 first.")"
  # Čita KLJUČ=vrednost doslovno (kao docker compose), bez izvršavanja: vrednosti sa
  # razmakom (npr. "OU=Service Accounts") ne smeju da se tumače kao komanda.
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
# Preduslovi
# -----------------------------------------------------------------------------
check_prerequisites() {
  title "$(t "Provera preduslova" "Checking prerequisites")"
  local missing=0
  for cmd in docker openssl curl sed grep awk sha256sum; do
    if command -v "${cmd}" >/dev/null 2>&1; then
      ok "${cmd}"
    else
      err "$(t "Nedostaje" "Missing"): ${cmd}"; missing=1
    fi
  done
  if docker compose version >/dev/null 2>&1; then
    ok "docker compose $(docker compose version --short 2>/dev/null || true)"
  else
    err "$(t "Nedostaje Docker Compose v2 (docker compose)" "Docker Compose v2 missing")"; missing=1
  fi
  if ! docker info >/dev/null 2>&1; then
    err "$(t "Docker servis ne radi ili nemate prava (pokrenite sa sudo)." "Docker daemon not running or no permission (use sudo).")"
    missing=1
  fi
  [[ "${missing}" -eq 0 ]] || die "$(t "Instalirajte šta nedostaje i pokušajte ponovo." "Install missing tools and retry.")"
}

# StackStorm servisi (po jedna zvanična slika za svaki)
ST2_SERVICES=(st2api st2auth st2stream st2scheduler st2workflowengine st2actionrunner
              st2garbagecollector st2notifier st2rulesengine st2sensorcontainer
              st2timersengine st2web)

# Izabrani opcioni moduli: .env (HYDRA_MODULES) → offline-bundle/modules.txt → ništa
current_modules() {
  local m=""
  if [[ -n "${HYDRA_MODULES+x}" ]]; then
    m="${HYDRA_MODULES}"
  elif [[ -f "${ENV_FILE}" ]]; then
    m="$(grep -E '^HYDRA_MODULES=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- || true)"
  elif [[ -f "${BUNDLE_DIR}/modules.txt" ]]; then
    m="$(head -n 1 "${BUNDLE_DIR}/modules.txt")"
  fi
  printf '%s' "${m}"
}

has_module() { [[ ",$(current_modules)," == *",$1,"* ]]; }

# Komponente koje rade LOKALNO na Hydra serveru umesto na zasebnim serverima:
# clickhouse, vllm, ollama   (.env HYDRA_LOCAL → offline-bundle/local.txt → ništa)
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

# Da li Docker vidi NVIDIA GPU (nvidia-container-toolkit)?
has_nvidia_gpu() {
  docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia && return 0
  command -v nvidia-ctk >/dev/null 2>&1 && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1
}

# Ime foldera modela za vLLM iz Hugging Face imena (Qwen/Qwen3.6-35B-A3B → Qwen3.6-35B-A3B)
hf_dir_name() { printf '%s' "${1##*/}"; }

vllm_model_present() { [[ -f "${MODELS_DIR}/hf/$(hf_dir_name "$1")/config.json" ]]; }

# Ollama manifest: models/ollama/models/manifests/registry.ollama.ai/<ns>/<ime>/<tag>
ollama_model_present() {
  local ref="$1" name tag ns
  name="${ref%%:*}"; tag="latest"; [[ "${ref}" == *:* ]] && tag="${ref##*:}"
  ns="library"; if [[ "${name}" == */* ]]; then ns="${name%%/*}"; name="${name#*/}"; fi
  [[ -f "${MODELS_DIR}/ollama/models/manifests/registry.ollama.ai/${ns}/${name}/${tag}" ]]
}

# Lista slika: osnovne iz versions.env + slike izabranih modula
list_images() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  grep -E '^[A-Z_]+_IMAGE=' "${VERSIONS_FILE}" | grep -vE '^(ST2_|RUNDECK_|CLICKHOUSE_|VLLM_|OLLAMA_)' | cut -d= -f2-
  has_local clickhouse && printf '%s\n' "${CLICKHOUSE_IMAGE}"
  has_local vllm && printf '%s\n' "${VLLM_IMAGE}"
  has_local ollama && printf '%s\n' "${OLLAMA_IMAGE}"
  if has_module stackstorm; then
    local svc
    for svc in "${ST2_SERVICES[@]}"; do printf '%s%s:%s\n' "${ST2_IMAGE_PREFIX}" "${svc}" "${ST2_VERSION}"; done
    printf '%s\n' "${ST2_MONGO_IMAGE}" "${ST2_RABBITMQ_IMAGE}"
  fi
  if has_module rundeck; then
    printf '%s\n' "${RUNDECK_IMAGE}"
  fi
}

# Izbor opcionih modula (koristi se u Opciji 2 i Opciji 1)
choose_modules() {
  local selected=() cur
  cur="$(current_modules)"
  section "$(t "Automatizacija (opciono)" "Automation (optional)")"
  hint "$(t "Hydra radi i bez ovoga. Moduli se uvek mogu dodati kasnije (Opcija 2 → Opcija 1)." \
            "Hydra works without these. Modules can be added later (Option 2 → Option 1).")"
  if confirm "$(t "Dodati Rundeck (runbook-ovi na dugme, uz SSO i zapis ko je šta pokrenuo)?" \
                  "Add Rundeck (push-button runbooks, with SSO and audit log)?")" \
       "$([[ ",${cur}," == *",rundeck,"* ]] && echo yes || echo no)"; then
    selected+=("rundeck")
  fi
  if confirm "$(t "Dodati StackStorm (event-driven automatizacija; ~16 kontejnera, samo x86_64)?" \
                  "Add StackStorm (event-driven automation; ~16 containers, x86_64 only)?")" \
       "$([[ ",${cur}," == *",stackstorm,"* ]] && echo yes || echo no)"; then
    if [[ "$(uname -m)" != "x86_64" ]]; then
      warn "$(t "StackStorm slike postoje samo za x86_64 — modul se preskače." "StackStorm images exist for x86_64 only — skipping.")"
    else
      selected+=("stackstorm")
    fi
  fi
  HYDRA_MODULES="$(IFS=,; printf '%s' "${selected[*]}")"
  export HYDRA_MODULES
}

# Izbor lokalnih komponenti za offline paket (u instalaciji ih bira collect_configuration)
choose_local_services() {
  local selected=() ai
  section "$(t "Lokalne komponente (umesto zasebnih servera)" "Local components (instead of separate servers)")"
  hint "$(t "Preporuka za produkciju: ClickHouse i LLM na zasebnim serverima. Lokalno je zgodno za test ili manje okruženje." \
            "Recommended for production: ClickHouse and LLM on separate servers. Local is handy for testing or smaller sites.")"
  if confirm "$(t "Uključiti ClickHouse kontejner (umesto Storage servera)?" "Include a ClickHouse container (instead of a Storage server)?")" \
       "$(has_local clickhouse && echo yes || echo no)"; then
    selected+=("clickhouse")
  fi
  local ai_default="none"
  has_local vllm && ai_default="vllm"
  has_local ollama && ai_default="ollama"
  choose ai "$(t "Lokalni LLM (umesto AI servera)?" "Local LLM (instead of an AI server)?")" "${ai_default}" \
    "$(t "Ne — LLM radi na AI serveru" "No — the LLM runs on an AI server")|none" \
    "$(t "vLLM (NVIDIA GPU; najbrže, preporučeno za H100/H200)" "vLLM (NVIDIA GPU; fastest, recommended for H100/H200)")|vllm" \
    "$(t "Ollama (GPU ili CPU; najjednostavnije)" "Ollama (GPU or CPU; simplest)")|ollama"
  [[ "${ai}" != "none" ]] && selected+=("${ai}")
  HYDRA_LOCAL="$(IFS=,; printf '%s' "${selected[*]}")"
  export HYDRA_LOCAL
}

# Preuzimanje modela za lokalni vLLM (Hugging Face format) u models/hf/<ime>/
download_vllm_model() {
  local repo="$1" dir
  dir="$(hf_dir_name "${repo}")"
  mkdir -p "${MODELS_DIR}/hf"
  info "$(t "Preuzimam model" "Downloading model") ${repo} → models/hf/${dir}/ ($(t "desetine GB; može da potraje" "tens of GB; this may take a while"))"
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

# Preuzimanje modela za lokalni Ollama u models/ollama/ (Ollama crta svoju progres liniju)
download_ollama_model() {
  local ref="$1" cname="hydra-ollama-pull" _i
  mkdir -p "${MODELS_DIR}/ollama"
  docker rm -f "${cname}" >/dev/null 2>&1 || true
  docker run -d --rm --name "${cname}" -v "${MODELS_DIR}/ollama:/root/.ollama" "${OLLAMA_IMAGE}" >/dev/null
  for _i in $(seq 1 30); do
    docker exec "${cname}" ollama list >/dev/null 2>&1 && break
    sleep 1
  done
  info "$(t "Preuzimam Ollama model" "Pulling Ollama model") ${ref} → models/ollama/"
  local tty=() rc=0
  [[ -t 1 ]] && tty=(-t)
  docker exec "${tty[@]}" "${cname}" ollama pull "${ref}" || rc=$?
  docker stop "${cname}" >/dev/null 2>&1 || true
  [[ "${rc}" -eq 0 ]] && ollama_model_present "${ref}"
}

# =============================================================================
#  OPCIJA 2 — Offline paket: preuzimanje slika i modela, pakovanje
# =============================================================================
option_online_staging() {
  title "$(t "Opcija 2: Offline paket (za izolovan rad ili drugu mašinu)" "Option 2: Offline bundle (for isolated operation or another machine)")"
  hint "$(t "Radi dok je server online. Paket služi za ponovnu instalaciju bez interneta ili prenos na drugu mašinu." \
            "Run while the server is online. The bundle is used to reinstall without internet or move to another machine.")"
  check_prerequisites

  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  mkdir -p "${BUNDLE_DIR}"

  choose_modules
  printf '%s\n' "${HYDRA_MODULES}" > "${BUNDLE_DIR}/modules.txt"
  choose_local_services
  printf '%s\n' "${HYDRA_LOCAL}" > "${BUNDLE_DIR}/local.txt"

  section "$(t "Docker slike" "Docker images")"
  local img pull_list=()
  while read -r img; do
    [[ "${img}" == "${SUPERSET_IMAGE}" ]] && continue   # lokalna slika, gradi se ispod
    pull_list+=("${img}")
  done < <(list_images)
  pull_images "${pull_list[@]}" \
    || die "$(t "Preuzimanje nekih slika nije uspelo — proverite ime/verziju u versions.env i internet." \
                "Some pulls failed — check name/version in versions.env and internet access.")"

  run_step "$(t "Gradim Superset sliku sa ClickHouse drajverom" "Building Superset image with ClickHouse driver")" \
    docker build --quiet \
      --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
      -t "${SUPERSET_IMAGE}" \
      "${SCRIPT_DIR}/config/superset" \
    || die "$(t "Izgradnja Superset slike nije uspela." "Superset image build failed.")"

  # --- Modeli za lokalni LLM (ne idu u .tar.gz; ostaju u models/) ---
  if has_local vllm; then
    section "$(t "Model za lokalni vLLM" "Model for local vLLM")"
    local repo
    ask repo "$(t "Hugging Face ime modela" "Hugging Face model name")" "$(env_get VLLM_HF_REPO Qwen/Qwen3.6-35B-A3B)" '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$'
    if vllm_model_present "${repo}"; then
      ok "$(t "Model već postoji:" "Model already present:") models/hf/$(hf_dir_name "${repo}")"
    else
      download_vllm_model "${repo}" || die "$(t "Preuzimanje modela nije uspelo." "Model download failed.")"
      ok "models/hf/$(hf_dir_name "${repo}")"
    fi
    printf 'vllm %s\n' "${repo}" > "${BUNDLE_DIR}/models.txt"
  fi
  if has_local ollama; then
    section "$(t "Model za lokalni Ollama" "Model for local Ollama")"
    local oref
    ask oref "$(t "Ollama model (preporuka ${OLLAMA_LOCAL_DEFAULT}, ~3,4 GB)" "Ollama model (recommended ${OLLAMA_LOCAL_DEFAULT}, ~3.4 GB)")" "$(env_get OLLAMA_MODEL "${OLLAMA_LOCAL_DEFAULT}")" '^[A-Za-z0-9._/:-]+$'
    if ollama_model_present "${oref}"; then
      ok "$(t "Model već postoji:" "Model already present:") ${oref}"
    else
      download_ollama_model "${oref}" || die "$(t "Preuzimanje modela nije uspelo." "Model download failed.")"
      ok "models/ollama: ${oref}"
    fi
    printf 'ollama %s\n' "${oref}" > "${BUNDLE_DIR}/models.txt"
  fi

  section "$(t "gum TUI za offline instalaciju" "gum TUI for offline install")"
  local arch
  for arch in x86_64 arm64; do
    run_step "gum ${GUM_VERSION} (${arch})" gum_download "${arch}" \
      || warn "$(t "gum za" "gum for") ${arch} $(t "nije preuzet — offline instalacija će koristiti tekstualni režim." "not downloaded — offline install will use text mode.")"
  done

  section "$(t "Offline paket" "Offline bundle")"
  local images=()
  while read -r img; do
    [[ "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue   # dovoljna je izgrađena slika
    images+=("${img}")
  done < <(list_images)

  run_step "$(t "Pakujem" "Packing") ${#images[@]} $(t "slika u" "images into") offline-bundle/ ($(t "nekoliko minuta" "a few minutes"))" \
    bash -c 'out="$1"; shift; docker save "$@" | gzip -1 > "${out}.tmp" && mv "${out}.tmp" "${out}"' \
      _ "${BUNDLE_FILE}" "${images[@]}" \
    || die "$(t "Pakovanje nije uspelo (dovoljno prostora na disku?)." "Packing failed (enough disk space?).")"
  run_step "$(t "Računam sha256 kontrolnu sumu" "Computing sha256 checksum")" \
    bash -c 'cd "$1" && sha256sum "$2" > "$2.sha256"' _ "${BUNDLE_DIR}" "$(basename "${BUNDLE_FILE}")"
  printf '%s\n' "${images[@]}" > "${BUNDLE_DIR}/images.txt"

  box "${GUM_OKC}" \
    "$(t "Offline paket je spreman" "Offline bundle is ready")" \
    "" \
    "  ${BUNDLE_FILE}" \
    "  $(du -h "${BUNDLE_FILE}" | cut -f1), ${#images[@]} $(t "slika" "images") + gum TUI" \
    "  $(t "Moduli:" "Modules:") ${HYDRA_MODULES:-$(t "nijedan" "none")}" \
    "  $(t "Lokalno:" "Local:") ${HYDRA_LOCAL:-$(t "ništa (zasebni serveri)" "nothing (separate servers)")}" \
    "" \
    "$(t "Za prenos na drugu mašinu kopirajte CEO folder hydra-aiops/" "To move to another machine copy the WHOLE hydra-aiops/ folder")" \
    "$(t "(zajedno sa offline-bundle/, tools/ i models/)." "(including offline-bundle/, tools/ and models/).")" \
    "" \
    "$(t "Instalacija bez interneta: Opcija 1" "Offline install: Option 1")"
}

# Učitava slike iz offline paketa ako neka nedostaje
load_offline_bundle_if_needed() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  if [[ -z "$(missing_images)" ]]; then
    ok "$(t "Sve Docker slike su već učitane." "All Docker images are already loaded.")"
    return 0
  fi

  # 1) Offline paket: učitaj ga ako sadrži bar jednu sliku koja nedostaje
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
        run_step "$(t "Proveravam integritet paketa (sha256)" "Verifying bundle integrity (sha256)")" \
          bash -c 'cd "$1" && sha256sum -c --status "$2.sha256"' _ "${BUNDLE_DIR}" "$(basename "${BUNDLE_FILE}")" \
          || die "$(t "Paket je oštećen (sha256 se ne slaže)." "Bundle is corrupted (sha256 mismatch).")"
      fi
      run_step "$(t "Učitavam slike iz offline paketa (nekoliko minuta)" "Loading images from the offline bundle (a few minutes)")" \
        bash -c 'gunzip -c "$1" | docker load' _ "${BUNDLE_FILE}" \
        || die "$(t "Učitavanje slika nije uspelo." "Loading images failed.")"
    fi
  fi

  # 2) Ono što i dalje nedostaje (npr. komponenta izabrana posle pravljenja paketa) — sa interneta
  local still=()
  mapfile -t still < <(missing_images)
  [[ "${#still[@]}" -eq 0 ]] && { ok "$(t "Sve Docker slike su spremne." "All Docker images are ready.")"; return 0; }

  if [[ -f "${BUNDLE_FILE}" ]]; then
    info "$(t "Nije u offline paketu (izabrano posle pravljenja paketa) — preuzimam sa interneta:" "Not in the offline bundle (chosen after it was built) — pulling from the internet:") ${#still[@]}"
  else
    info "$(t "Offline paket ne postoji — preuzimam slike koje nedostaju sa interneta." "No offline bundle — pulling the missing images from the internet.")"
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
      || die "$(t "Preuzimanje nije uspelo (nema interneta?). Na mašini sa internetom napravite novi offline paket (Opcija 2) sa istim izborom komponenti i kopirajte ceo folder." \
                  "Pull failed (no internet?). On a connected machine build a new offline bundle (Option 2) with the same components and copy the whole folder.")"
  fi
  if [[ "${build_superset}" -eq 1 ]]; then
    run_step "$(t "Gradim Superset sliku sa ClickHouse drajverom" "Building Superset image with ClickHouse driver")" \
      docker build --quiet --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
        -t "${SUPERSET_IMAGE}" "${SCRIPT_DIR}/config/superset" \
      || die "$(t "Izgradnja Superset slike nije uspela." "Superset image build failed.")"
  fi
  hint "$(t "Savet: pre izolacije servera napravite novi offline paket (Opcija 2), da sadrži i ove slike." \
            "Tip: before isolating the server build a new offline bundle (Option 2) so it includes these images.")"
}

# Slike koje su potrebne za trenutni izbor, a nisu u Docker-u (bez bazne Superset slike)
missing_images() {
  local img
  while read -r img; do
    [[ -z "${img}" || "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue
    docker image inspect "${img}" >/dev/null 2>&1 || printf '%s\n' "${img}"
  done < <(list_images)
}

# =============================================================================
#  OPCIJA 2 — Instalacija i pokretanje
# =============================================================================

generate_secrets() {
  title "$(t "Tajne (Docker Secrets)" "Secrets (Docker Secrets)")"
  mkdir -p "${SECRETS_DIR}"
  chmod 700 "${SECRETS_DIR}"
  local name created=0
  for name in "${GENERATED_SECRETS[@]}"; do
    if [[ -s "${SECRETS_DIR}/${name}" ]]; then
      continue   # nikada ne prepisujemo postojeću tajnu (baze bi ostale bez pristupa)
    fi
    write_secret "${name}" "$(openssl rand -hex 32)"
    created=$((created + 1))
  done
  for name in "${MANUAL_SECRETS[@]}"; do
    [[ -f "${SECRETS_DIR}/${name}" ]] || write_secret "${name}" ""
  done
  # NetBox token se unosi posle prvog pokretanja (Opcija 4)
  [[ -s "${SECRETS_DIR}/netbox_ro_token" ]] || write_secret netbox_ro_token "PENDING"
  chmod 700 "${SECRETS_DIR}"
  find "${SECRETS_DIR}" -maxdepth 1 -type f -exec chmod 644 {} +
  ok "$(t "Generisano novih tajni:" "New secrets generated:") ${created} ($(t "postojeće su sačuvane" "existing ones kept"))"
}

# Zabbix web je uvek u istom folderu kao api_jsonrpc.php (npr. http://10.223.9.80/zabbix),
# pa se web adresa izvodi iz API adrese — da link u portalu i email-u ne vodi na pogrešnu stranu.
_zbx_web_fix() {
  local api="${ZABBIX_API_URL:-}" web
  [[ "${api}" == */api_jsonrpc.php ]] || return 0
  web="${api%/api_jsonrpc.php}"
  if [[ "${web}" != "${ZABBIX_WEB_URL:-}" ]]; then
    ZABBIX_WEB_URL="${web}"
    info "$(t "Web adresa Zabbix-a (iz API adrese):" "Zabbix web URL (from the API URL):") ${web}"
    return 1
  fi
  return 0
}

collect_configuration() {
  title "$(t "Podešavanja okruženja (.env)" "Environment settings (.env)")"
  hint "$(t "Enter = prihvati ponuđenu vrednost · Esc/Ctrl+C = prekid" "Enter = accept the suggested value · Esc/Ctrl+C = abort")"

  SKIPPED=()
  local re_ip='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
  local re_domain='^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$'
  local re_url='^https?://[^[:space:]]+$'
  local re_port='^[0-9]{1,5}$'

  section "$(t "Hydra server" "Hydra server")"
  ask HYDRA_DOMAIN "$(t "Bazni domen (npr. hydra.firma.lan)" "Base domain (e.g. hydra.firma.lan)")" "$(env_get HYDRA_DOMAIN hydra.firma.lan)" "${re_domain}"
  local default_ip
  default_ip="$(env_get HYDRA_SERVER_IP "$(hostname -I 2>/dev/null | awk '{print $1}')")"
  ask HYDRA_SERVER_IP "$(t "IP adresa ovog (Hydra) servera" "IP address of this (Hydra) server")" "${default_ip}" "${re_ip}"
  ask TZ "$(t "Vremenska zona" "Time zone")" "$(env_get TZ Europe/Belgrade)"

  # ---------------------------------------------------------------- AI / LLM
  section "$(t "AI model (LLM)" "AI model (LLM)")"
  local ai_choice ai_default
  ai_default="$(env_get AI_MODE external)-$(env_get AI_ENGINE vllm)"
  choose ai_choice "$(t "Gde radi LLM?" "Where does the LLM run?")" "${ai_default}" \
    "$(t "Zaseban AI server — vLLM (preporučeno)" "Separate AI server — vLLM (recommended)")|external-vllm" \
    "$(t "Zaseban AI server — Ollama" "Separate AI server — Ollama")|external-ollama" \
    "$(t "Lokalno na Hydra serveru — vLLM kontejner (NVIDIA GPU)" "Locally on the Hydra server — vLLM container (NVIDIA GPU)")|local-vllm" \
    "$(t "Lokalno na Hydra serveru — Ollama kontejner (GPU ili CPU)" "Locally on the Hydra server — Ollama container (GPU or CPU)")|local-ollama"
  AI_MODE="${ai_choice%%-*}"; AI_ENGINE="${ai_choice#*-}"
  VLLM_HF_REPO="$(env_get VLLM_HF_REPO Qwen/Qwen3.6-35B-A3B)"
  VLLM_MODEL_DIR="$(hf_dir_name "${VLLM_HF_REPO}")"
  OLLAMA_MODEL="$(env_get OLLAMA_MODEL "${OLLAMA_LOCAL_DEFAULT}")"
  OLLAMA_GPU="$(env_get OLLAMA_GPU true)"
  VLLM_TOOL_PARSER="$(env_get VLLM_TOOL_PARSER qwen3_coder)"
  VLLM_REASONING_PARSER="$(env_get VLLM_REASONING_PARSER qwen3)"
  VLLM_EXTRA_ARGS="$(env_get VLLM_EXTRA_ARGS "")"

  if [[ "${AI_MODE}" == "external" ]]; then
    local ai_ip ai_port ai_port_default=8000
    [[ "${AI_ENGINE}" == "ollama" ]] && ai_port_default=11434
    ai_ip="$(env_get AI_LLM_BASE_URL "" | sed -E 's#^https?://([^:/]+).*#\1#')"
    [[ "${ai_ip}" == "llm" ]] && ai_ip=""
    ai_port="$(env_get AI_LLM_BASE_URL "" | sed -nE 's#^https?://[^:/]+:([0-9]+).*#\1#p')"
    [[ "$(env_get AI_ENGINE vllm)" != "${AI_ENGINE}" ]] && ai_port=""
    ask AI_IP "$(t "IP adresa AI servera" "AI server IP address")" "${ai_ip}" "?${re_ip}"
    if [[ -z "${AI_IP}" ]]; then
      AI_LLM_BASE_URL=""; AI_LLM_MODEL=""
      skipped "$(t "AI server" "AI server")"
    else
    ask AI_PORT "$(t "Port (vLLM 8000, Ollama 11434)" "Port (vLLM 8000, Ollama 11434)")" "${ai_port:-${ai_port_default}}" "${re_port}"
    AI_LLM_BASE_URL="http://${AI_IP}:${AI_PORT}/v1"
    # Model bira korisnik: lista modela koje AI server stvarno nudi (/v1/models)
    local prev_model models_json found=() m
    prev_model="$(env_get AI_LLM_MODEL "")"
    [[ "$(env_get AI_ENGINE vllm)" != "${AI_ENGINE}" || "$(env_get AI_MODE external)" != "external" ]] && prev_model=""
    models_json="$(curl -fsS --max-time 5 "${AI_LLM_BASE_URL}/models" 2>/dev/null || true)"
    while IFS= read -r m; do
      [[ -n "${m}" ]] && found+=("${m}")
    done < <(grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]+"' <<< "${models_json}" | sed -E 's/.*"([^"]+)"$/\1/')
    if [[ "${#found[@]}" -gt 0 ]]; then
      ok "$(t "AI server odgovara, modela:" "AI server responds, models:") ${#found[@]}"
      local opts=() pick sel="${prev_model}"
      [[ " ${found[*]} " == *" ${sel} "* ]] || sel="${found[0]}"
      for m in "${found[@]}"; do opts+=("${m}|${m}"); done
      opts+=("$(t "Drugi model — unesi ime ručno" "Another model — type the name")|__other__")
      choose pick "$(t "Koji model koristi HolmesGPT?" "Which model should HolmesGPT use?")" "${sel}" "${opts[@]}"
      if [[ "${pick}" == "__other__" ]]; then
        ask AI_LLM_MODEL "$(t "Ime modela" "Model name")" "${prev_model}" '^[^[:space:]]+$'
      else
        AI_LLM_MODEL="${pick}"
      fi
    else
      warn "$(t "AI server trenutno ne odgovara na" "AI server does not respond at") ${AI_LLM_BASE_URL}/models — $(t "unesite ime modela ručno" "enter the model name manually")"
      ask AI_LLM_MODEL "$(t "Ime modela (kako ga vraća /v1/models)" "Model name (as returned by /v1/models)")" \
        "${prev_model}" '?^[^[:space:]]+$'
      [[ -z "${AI_LLM_MODEL}" ]] && skipped "$(t "ime modela" "model name")"
    fi
    fi
    if [[ "${AI_ENGINE}" == "ollama" ]]; then
      hint "$(t "Ollama server: postavite OLLAMA_CONTEXT_LENGTH (npr. 131072) i OLLAMA_HOST=0.0.0.0, inače je kontekst premali za istragu." \
                "Ollama server: set OLLAMA_CONTEXT_LENGTH (e.g. 131072) and OLLAMA_HOST=0.0.0.0, otherwise the context is too small.")"
    fi
  elif [[ "${AI_ENGINE}" == "vllm" ]]; then
    has_nvidia_gpu || warn "$(t "Docker ne vidi NVIDIA GPU (nvidia-container-toolkit). vLLM kontejner neće moći da se pokrene." \
                                "Docker does not see an NVIDIA GPU (nvidia-container-toolkit). The vLLM container will not start.")"
    ask VLLM_HF_REPO "$(t "Hugging Face ime modela (folder u models/hf/)" "Hugging Face model name (folder in models/hf/)")" "${VLLM_HF_REPO}" '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$'
    VLLM_MODEL_DIR="$(hf_dir_name "${VLLM_HF_REPO}")"
    if vllm_model_present "${VLLM_HF_REPO}"; then
      ok "$(t "Model postoji:" "Model present:") models/hf/${VLLM_MODEL_DIR}"
    else
      warn "$(t "Model ne postoji u models/hf/${VLLM_MODEL_DIR}/ — preuzima se pre pokretanja (potreban internet) ili ga donesite sa offline paketom." \
                "Model missing in models/hf/${VLLM_MODEL_DIR}/ — it is downloaded before start (internet needed) or bring it with the offline bundle.")"
    fi
    AI_LLM_MODEL="${VLLM_HF_REPO}"
    AI_LLM_BASE_URL="http://llm:8000/v1"
  else
    hint "$(t "Lokalni Ollama: preporučen mali model do ~4 GB sa pozivanjem alata (${OLLAMA_LOCAL_DEFAULT}, ~3,4 GB)." \
              "Local Ollama: a small model up to ~4 GB with tool calling is recommended (${OLLAMA_LOCAL_DEFAULT}, ~3.4 GB).")"
    ask OLLAMA_MODEL "$(t "Ollama model" "Ollama model")" "${OLLAMA_MODEL}" '^[A-Za-z0-9._/:-]+$'
    local gpu_default="false"
    has_nvidia_gpu && gpu_default="true"
    [[ -n "$(env_get OLLAMA_GPU "")" ]] && gpu_default="$(env_get OLLAMA_GPU)"
    choose OLLAMA_GPU "$(t "Ollama na GPU-u?" "Ollama on GPU?")" "${gpu_default}" \
      "$(t "Da — NVIDIA GPU (preporučeno)" "Yes — NVIDIA GPU (recommended)")|true" \
      "$(t "Ne — samo CPU (radi, ali istraga traje mnogo duže)" "No — CPU only (works, but investigations take much longer)")|false"
    if [[ "${OLLAMA_GPU}" == "true" ]] && ! has_nvidia_gpu; then
      warn "$(t "Docker ne vidi NVIDIA GPU — Ollama kontejner sa GPU-om neće moći da se pokrene." "Docker does not see an NVIDIA GPU — the GPU Ollama container will not start.")"
    fi
    if ollama_model_present "${OLLAMA_MODEL}"; then
      ok "$(t "Model postoji:" "Model present:") ${OLLAMA_MODEL}"
    else
      warn "$(t "Model ${OLLAMA_MODEL} ne postoji u models/ollama/ — preuzima se pre pokretanja (potreban internet)." \
                "Model ${OLLAMA_MODEL} missing in models/ollama/ — it is pulled before start (internet needed).")"
    fi
    AI_LLM_MODEL="${OLLAMA_MODEL}"
    AI_LLM_BASE_URL="http://llm:11434/v1"
  fi
  local ctx_default=131072
  # Mali lokalni model: manji kontekst = mnogo manje RAM-a (KV keš)
  # Ollama na CPU-u: 16384 (manje RAM-a; uz OLLAMA_NUM_PARALLEL=1 oko 4× manji KV keš); na GPU-u 32768.
  if [[ "${AI_MODE}" == "local" && "${AI_ENGINE}" == "ollama" ]]; then
    ctx_default=32768
    [[ "${OLLAMA_GPU}" != "true" ]] && ctx_default=16384
  fi
  if [[ "$(env_get AI_MODE external)-$(env_get AI_ENGINE vllm)" == "${AI_MODE}-${AI_ENGINE}" ]]; then
    local ctx_old; ctx_old="$(env_get AI_MAX_CONTEXT "${ctx_default}")"
    # Stara podrazumevana vrednost (32768) za Ollama na CPU-u → nova (16384)
    if [[ ! ( "${ctx_default}" == "16384" && "${ctx_old}" == "32768" ) ]]; then ctx_default="${ctx_old}"; fi
  fi
  ask AI_MAX_CONTEXT "$(t "Maks. kontekst u tokenima" "Max context tokens")" "${ctx_default}" '^[0-9]+$'

  # ---------------------------------------------------------------- ClickHouse
  section "$(t "Arhiva (ClickHouse)" "Archive (ClickHouse)")"
  local ch_default="external"
  [[ "$(env_get CLICKHOUSE_MODE external)" == "local" ]] && ch_default="local"
  choose CLICKHOUSE_MODE "$(t "Gde radi ClickHouse?" "Where does ClickHouse run?")" "${ch_default}" \
    "$(t "Zaseban Storage server (preporučeno za produkciju)" "Separate Storage server (recommended for production)")|external" \
    "$(t "Kontejner na Hydra serveru" "Container on the Hydra server")|local"
  if [[ "${CLICKHOUSE_MODE}" == "external" ]]; then
    local ch_host_default
    ch_host_default="$(env_get CLICKHOUSE_HOST "")"
    [[ "${ch_host_default}" == "clickhouse" ]] && ch_host_default=""
    ask CLICKHOUSE_HOST "$(t "IP adresa Storage servera" "Storage server IP address")" "${ch_host_default}" "?${re_ip}"
    if [[ -z "${CLICKHOUSE_HOST}" ]]; then
      CLICKHOUSE_HTTP_PORT="8123"
      skipped "Storage server (ClickHouse)"
    else
      ask CLICKHOUSE_HTTP_PORT "$(t "ClickHouse HTTP port" "ClickHouse HTTP port")" "$(env_get CLICKHOUSE_HTTP_PORT 8123)" "${re_port}"
    fi
    CLICKHOUSE_DATA_DIR=""
  else
    CLICKHOUSE_HOST="clickhouse"; CLICKHOUSE_HTTP_PORT="8123"
    ask CLICKHOUSE_DATA_DIR "$(t "Folder za podatke (prazno = Docker volume; npr. /data/clickhouse na velikom disku)" \
                                 "Data folder (empty = Docker volume; e.g. /data/clickhouse on a large disk)")" \
      "$(env_get CLICKHOUSE_DATA_DIR "")" '^(|/[^[:space:]]*)$'
  fi

  section "Zabbix 7.0"
  ask ZABBIX_WEB_URL "$(t "Web adresa Zabbix-a (npr. https://zabbix.firma.lan)" "Zabbix web URL (e.g. https://zabbix.firma.lan)")" "$(env_get ZABBIX_WEB_URL)" "?${re_url}"
  ZABBIX_WEB_URL="${ZABBIX_WEB_URL%/}"
  if [[ -z "${ZABBIX_WEB_URL}" ]]; then
    ZABBIX_API_URL=""; ZABBIX_ORIGIN=""; ZABBIX_API_PATH=""
    ZABBIX_VERIFY_SSL="$(env_get ZABBIX_VERIFY_SSL true)"; ZABBIX_SOURCE_CIDRS=""
    skipped "Zabbix"
  else
  ask ZABBIX_API_URL "$(t "Puna adresa Zabbix API-ja" "Full Zabbix API URL")" "$(env_get ZABBIX_API_URL "${ZABBIX_WEB_URL}/api_jsonrpc.php")" "${re_url}"
  _zbx_web_fix || true
  ZABBIX_ORIGIN="$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
  ZABBIX_API_PATH="/$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^https?://[^/]+/?##')"
  choose ZABBIX_VERIFY_SSL "$(t "Provera Zabbix TLS sertifikata" "Zabbix TLS certificate verification")" "$(env_get ZABBIX_VERIFY_SSL true)" \
    "$(t "Da — proveravaj (preporučeno; CA stavite u certs/trusted/)" "Yes — verify (recommended; put the CA into certs/trusted/)")|true" \
    "$(t "Ne — samopotpisan sertifikat" "No — self-signed certificate")|false"
  # Podrazumevano: IP adresa iz Zabbix API adrese (webhook obično šalje sam Zabbix server)
  local zbx_ip_default=""
  [[ "${ZABBIX_API_URL:-}" =~ ^https?://([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)([:/]|$) ]] && zbx_ip_default="${BASH_REMATCH[1]}"
  ask ZABBIX_SOURCE_CIDRS "$(t "IP/CIDR sa kojih Zabbix šalje webhook (zarezom odvojeno)" "IP/CIDR the Zabbix webhook comes from (comma separated)")" \
    "$(env_get ZABBIX_SOURCE_CIDRS "${zbx_ip_default}")" '?^[0-9./,:a-fA-F ]+$'
  ZABBIX_SOURCE_CIDRS="${ZABBIX_SOURCE_CIDRS// /}"
  [[ -z "${ZABBIX_SOURCE_CIDRS}" ]] && skipped "$(t "Zabbix webhook (IP adrese)" "Zabbix webhook (source IPs)")"
  fi

  section "$(t "Email (SMTP)" "Email (SMTP)")"
  ask SMTP_HOST "$(t "SMTP server" "SMTP server")" "$(env_get SMTP_HOST)" "?${re_domain}"
  if [[ -z "${SMTP_HOST}" ]]; then
    SMTP_PORT="$(env_get SMTP_PORT 587)"; SMTP_ENCRYPTION="$(env_get SMTP_ENCRYPTION TLS)"; SMTP_USER=""
    skipped "SMTP"
  else
  ask SMTP_PORT "$(t "SMTP port" "SMTP port")" "$(env_get SMTP_PORT 587)" "${re_port}"
  choose SMTP_ENCRYPTION "$(t "SMTP enkripcija" "SMTP encryption")" "$(env_get SMTP_ENCRYPTION TLS)" \
    "STARTTLS (port 587)|TLS" \
    "SSL/TLS (port 465)|SSL" \
    "$(t "Bez enkripcije (port 25, samo interni relay)" "None (port 25, internal relay only)")|None"
  ask SMTP_USER "$(t "SMTP korisnik (prazno = bez prijave)" "SMTP user (empty = no auth)")" "$(env_get SMTP_USER "")"
  fi
  ask MAIL_FROM "$(t "Pošiljalac (From)" "Sender (From)")" "$(env_get MAIL_FROM "hydra-aiops@${HYDRA_DOMAIN#*.}")" '^[^@[:space:]]+@[^@[:space:]]+$'
  ask MAIL_TO "$(t "Primaoci AI izveštaja (zarezom odvojeni)" "AI report recipients (comma separated)")" "$(env_get MAIL_TO)" '?^[^[:space:]]+@[^[:space:]]+$'
  MAIL_TO="${MAIL_TO// /}"
  [[ -z "${MAIL_TO}" ]] && skipped "$(t "primaoci email-a" "email recipients")"

  section "Active Directory"
  ask LDAP_URL "$(t "LDAPS adresa domain controller-a (npr. ldaps://dc01.firma.lan:636)" "Domain controller LDAPS URL (e.g. ldaps://dc01.firma.lan:636)")" \
    "$(env_get LDAP_URL "")" '?^ldaps?://.+$' \
    "$(t "prazno = preskoči; prijava lokalnim admin nalogom dok se AD ne poveže" "empty = skip; sign in with a local admin account until AD is connected")"
  LDAP_USERS_GROUP="$(env_get LDAP_USERS_GROUP Hydra-Users)"
  LDAP_ADMINS_GROUP="$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  if [[ -z "${LDAP_URL}" ]]; then
    LDAP_TLS_SERVER_NAME=""; LDAP_TLS_SKIP_VERIFY="false"; LDAP_BASE_DN=""; LDAP_BIND_USER=""; LDAP_START_TLS=false
    skipped "Active Directory ($(t "lokalni admin nalog" "local admin account"))"
    ask HYDRA_ADMIN_USER "$(t "Korisničko ime lokalnog administratora" "Local admin username")" "$(env_get HYDRA_ADMIN_USER admin)" '^[A-Za-z0-9._-]+$'
  else
  LDAP_TLS_SERVER_NAME="$(printf '%s' "${LDAP_URL}" | sed -E 's#^ldaps?://([^:/]+).*#\1#')"
  # ldap:// bez TLS-a bi slao AD lozinke nešifrovano → tada se uvek uključuje StartTLS
  if [[ "${LDAP_URL}" == ldap://* ]]; then
    LDAP_START_TLS=true
    hint "$(t "ldap:// → uključen StartTLS (lozinke se nikad ne šalju nešifrovano). Preporuka: ldaps://…:636" "ldap:// → StartTLS enabled (passwords are never sent unencrypted). Recommended: ldaps://…:636")"
  else
    LDAP_START_TLS=false
  fi
  choose LDAP_TLS_SKIP_VERIFY "$(t "Provera sertifikata domain controller-a" "Domain controller certificate verification")" "$(env_get LDAP_TLS_SKIP_VERIFY false)" \
    "$(t "Proveravaj (preporučeno; CA stavite u certs/trusted/)" "Verify (recommended; put the CA into certs/trusted/)")|false" \
    "$(t "Ne proveravaj (samo za test)" "Do not verify (testing only)")|true"
  ask LDAP_BASE_DN "Base DN (DC=firma,DC=lan)" "$(env_get LDAP_BASE_DN)" '^.+=.+$'
  ask LDAP_BIND_USER "$(t "DN servisnog naloga za čitanje AD-a" "Service account DN for AD reads")" "$(env_get LDAP_BIND_USER "CN=svc-hydra,OU=Service Accounts,${LDAP_BASE_DN}")" '^.+=.+$'
  ask LDAP_USERS_GROUP "$(t "AD grupa korisnika (L2/L3)" "AD users group (L2/L3)")" "$(env_get LDAP_USERS_GROUP Hydra-Users)"
  ask LDAP_ADMINS_GROUP "$(t "AD grupa administratora" "AD admins group")" "$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  ask HYDRA_ADMIN_USER "$(t "AD korisničko ime prvog administratora (sAMAccountName)" "AD username of the first admin (sAMAccountName)")" "$(env_get HYDRA_ADMIN_USER)" '^[A-Za-z0-9._-]+$'
  fi

  section "PostgreSQL"
  local pg_default="local" pg_choice
  [[ "$(env_get COMPOSE_PROFILES localdb)" == *localdb* ]] || pg_default="external"
  choose pg_choice "$(t "Gde radi PostgreSQL?" "Where does PostgreSQL run?")" "${pg_default}" \
    "$(t "Kontejner na Hydra serveru (najjednostavnije)" "Container on the Hydra server (simplest)")|local" \
    "$(t "Postojeći DB server" "Existing DB server")|external"
  if [[ "${pg_choice}" == "local" ]]; then
    PG_LOCAL="true"; PG_HOST="postgres"; PG_PORT="5432"
  else
    PG_LOCAL="false"
    local pg_host_default
    pg_host_default="$(env_get PG_HOST "")"; [[ "${pg_host_default}" == "postgres" ]] && pg_host_default=""
    ask PG_HOST "$(t "IP adresa DB servera" "DB server IP address")" "${pg_host_default}" "?${re_ip}" \
      "$(t "prazno = za sada kontejner na Hydra serveru" "empty = use a container on the Hydra server for now")"
    if [[ -z "${PG_HOST}" ]]; then
      PG_LOCAL="true"; PG_HOST="postgres"; PG_PORT="5432"
      info "$(t "DB server nije unet — za sada se koristi PostgreSQL kontejner." "No DB server entered — using a PostgreSQL container for now.")"
    else
      ask PG_PORT "$(t "PostgreSQL port" "PostgreSQL port")" "$(env_get PG_PORT 5432)" "${re_port}"
    fi
  fi

  section "NetBox"
  local nb_choice
  choose nb_choice "$(t "Koji NetBox koristi Hydra?" "Which NetBox does Hydra use?")" "$(env_get NETBOX_MODE local)" \
    "$(t "Novi NetBox kontejner na Hydra serveru" "New NetBox container on the Hydra server")|local" \
    "$(t "Postojeći NetBox van Docker-a (samo čitanje preko API-ja)" "Existing NetBox outside Docker (read-only via API)")|external"
  if [[ "${nb_choice}" == "local" ]]; then
    NETBOX_MODE="local"
    NETBOX_URL="http://netbox:8080"
    NETBOX_WEB_URL="https://netbox.${HYDRA_DOMAIN}"
    NETBOX_VERIFY_SSL="true"
  else
    NETBOX_MODE="external"
    local nb_url_default
    nb_url_default="$(env_get NETBOX_URL "")"
    [[ "${nb_url_default}" == "http://netbox:8080" ]] && nb_url_default=""
    ask NETBOX_URL "$(t "Adresa postojećeg NetBox-a (npr. https://netbox.firma.lan)" \
                        "URL of the existing NetBox (e.g. https://netbox.firma.lan)")" "${nb_url_default}" "?${re_url}" \
      "$(t "prazno = za sada NetBox kontejner na Hydra serveru" "empty = use a NetBox container on the Hydra server for now")"
    NETBOX_URL="${NETBOX_URL%/}"
  fi
  if [[ "${nb_choice}" == "external" && -z "${NETBOX_URL}" ]]; then
    info "$(t "NetBox adresa nije uneta — za sada se koristi NetBox kontejner." "No NetBox URL entered — using a NetBox container for now.")"
    nb_choice="local"
    NETBOX_MODE="local"; NETBOX_URL="http://netbox:8080"
    NETBOX_WEB_URL="https://netbox.${HYDRA_DOMAIN}"; NETBOX_VERIFY_SSL="true"
  elif [[ "${nb_choice}" == "external" ]]; then
    NETBOX_WEB_URL="${NETBOX_URL}"
    choose NETBOX_VERIFY_SSL "$(t "Provera TLS sertifikata NetBox-a" "NetBox TLS certificate verification")" "$(env_get NETBOX_VERIFY_SSL true)" \
      "$(t "Da — proveravaj (preporučeno; CA stavite u certs/trusted/)" "Yes — verify (recommended; put the CA into certs/trusted/)")|true" \
      "$(t "Ne — samopotpisan sertifikat" "No — self-signed certificate")|false"
    # Brza provera dostupnosti (API vraća 403 bez tokena — i to znači da radi)
    local nb_code nb_curl=(-s -o /dev/null -w '%{http_code}' --max-time 8)
    [[ "${NETBOX_VERIFY_SSL}" == "false" ]] && nb_curl+=(-k)
    nb_code="$(curl "${nb_curl[@]}" "${NETBOX_URL}/api/status/" 2>/dev/null || true)"
    if [[ "${nb_code}" =~ ^(200|401|403)$ ]]; then
      ok "$(t "NetBox API odgovara" "NetBox API responds") (HTTP ${nb_code})"
    else
      warn "$(t "NetBox API trenutno ne odgovara" "NetBox API does not respond right now") (HTTP ${nb_code:-000}) — $(t "proverite adresu i firewall" "check URL and firewall")"
    fi
  fi

  choose_modules

  # Profili kontejnera
  local profiles=()
  [[ "${PG_LOCAL}" == "true" ]] && profiles+=("localdb")
  [[ "${NETBOX_MODE}" == "local" ]] && profiles+=("localnetbox")
  [[ ",${HYDRA_MODULES}," == *",stackstorm,"* ]] && profiles+=("stackstorm")
  [[ ",${HYDRA_MODULES}," == *",rundeck,"* ]] && profiles+=("rundeck")
  local locals=()
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then profiles+=("localch"); locals+=("clickhouse"); fi
  if [[ "${AI_MODE}" == "local" ]]; then
    locals+=("${AI_ENGINE}")
    if [[ "${AI_ENGINE}" == "vllm" ]]; then profiles+=("localvllm")
    elif [[ "${OLLAMA_GPU}" == "true" ]]; then profiles+=("localollama")
    else profiles+=("localollamacpu"); fi
  fi
  COMPOSE_PROFILES="$(IFS=,; printf '%s' "${profiles[*]}")"
  HYDRA_LOCAL="$(IFS=,; printf '%s' "${locals[*]}")"
  export HYDRA_LOCAL

  section "$(t "Kubernetes (opciono)" "Kubernetes (optional)")"
  K8S_ENABLED="$(env_get K8S_ENABLED false)"
  if confirm "$(t "Da li HolmesGPT treba read-only pristup Kubernetes-u?" "Should HolmesGPT get read-only Kubernetes access?")" \
       "$([[ "${K8S_ENABLED}" == "true" ]] && echo yes || echo no)"; then
    local kpath
    ask kpath "$(t "Putanja do read-only kubeconfig fajla (ClusterRole view)" "Path to read-only kubeconfig (ClusterRole view)")" "${SECRETS_DIR}/kubeconfig"
    if [[ -s "${kpath}" ]]; then
      if [[ "$(realpath "${kpath}")" != "$(realpath "${SECRETS_DIR}/kubeconfig")" ]]; then
        install -m 600 "${kpath}" "${SECRETS_DIR}/kubeconfig"
      fi
      K8S_ENABLED="true"
    else
      warn "$(t "Fajl ne postoji — Kubernetes ostaje isključen." "File not found — Kubernetes stays disabled.")"
      K8S_ENABLED="false"
    fi
  else
    K8S_ENABLED="false"
  fi

  section "$(t "Docker mreže" "Docker networks")"
  hint "$(t "Jedna SLOBODNA /24 u firmi (pitajte mrežni tim). Docker inače uzima 172.17–172.31, pa mašine iz tih opsega postaju nedostupne sa Hydre." \
            "One FREE /24 in your company (ask the network team). Otherwise Docker takes 172.17–172.31 and hosts in those ranges become unreachable from Hydra.")"
  while true; do
    ask HYDRA_DOCKER_NET "$(t "Prva tri okteta (npr. 192.168.252 → 192.168.252.0/24)" "First three octets (e.g. 192.168.252 → 192.168.252.0/24)")" \
      "$(env_get HYDRA_DOCKER_NET 192.168.252)" '^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'
    valid_net24 "${HYDRA_DOCKER_NET}" || { warn "$(t "Neispravna adresa." "Invalid address.")"; continue; }
    if ip -4 -o addr show 2>/dev/null | grep -vE ' (docker0|br-[0-9a-f]+) ' | grep -q " ${HYDRA_DOCKER_NET//./\\.}\."; then
      warn "$(t "Ovaj server već ima adresu u ${HYDRA_DOCKER_NET}.0/24 — izaberite drugi opseg." "This server already has an address in ${HYDRA_DOCKER_NET}.0/24 — choose another range.")"
      continue
    fi
    break
  done

  section "$(t "SIEM — kopija logova bezbednosnom timu (opciono)" "SIEM — copy of logs for the security team (optional)")"
  hint "$(t "Vector šalje kopiju svih logova (JSON po redu) na SIEM. Od SIEM-a ništa ne zavisi: ako je nedostupan, Hydra radi normalno." \
            "Vector sends a copy of all logs (JSON lines) to the SIEM. Nothing depends on it: if it is down, Hydra keeps working.")"
  ask SIEM_ENDPOINT "$(t "SIEM adresa host:port (prazno = bez SIEM-a)" "SIEM address host:port (empty = no SIEM)")" \
    "$(env_get SIEM_ENDPOINT)" '?^[A-Za-z0-9._-]+:[0-9]{1,5}$'
  SIEM_ENABLED="false"; SIEM_PROTOCOL="$(env_get SIEM_PROTOCOL tcp)"; SIEM_CA_FILE="$(env_get SIEM_CA_FILE)"
  if [[ -n "${SIEM_ENDPOINT}" ]]; then
    SIEM_ENABLED="true"
    choose SIEM_PROTOCOL "$(t "Protokol prema SIEM-u" "Protocol to the SIEM")" "${SIEM_PROTOCOL}" \
      "$(t "TLS (preporuka)" "TLS (recommended)")|tls" \
      "$(t "TCP bez šifrovanja (samo u zatvorenoj mreži)" "Plain TCP (closed network only)")|tcp"
    if [[ "${SIEM_PROTOCOL}" == "tls" ]]; then
      ask SIEM_CA_FILE "$(t "CA sertifikat SIEM-a u certs/trusted/ (prazno = sistemski)" "SIEM CA certificate in certs/trusted/ (empty = system)")" \
        "${SIEM_CA_FILE}" '?^[A-Za-z0-9._-]+$'
    fi
  else
    skipped "SIEM"
  fi
}

collect_manual_secrets() {
  title "$(t "Lozinke i tokeni (čuvaju se samo u secrets/)" "Passwords and tokens (stored only in secrets/)")"
  hint "$(t "Prazno + Enter = preskoči (unesite kasnije ponovnim pokretanjem Opcije 1)" "Empty + Enter = skip (enter later by rerunning Option 1)")"
  if [[ -n "${ZABBIX_API_URL}" ]]; then
    ask_secret zabbix_api_token "$(t "Zabbix API token (korisnik sa *.get dozvolama)" "Zabbix API token (user with *.get permissions)")" 1
  fi
  if [[ -n "${LDAP_URL}" ]]; then
    ask_secret ldap_bind_password "$(t "Lozinka AD servisnog naloga" "AD service account password")" 1
  fi
  if [[ -n "${SMTP_USER}" ]]; then
    ask_secret smtp_password "$(t "SMTP lozinka" "SMTP password")" 1
  fi
  ask_secret llm_api_key "$(t "vLLM API ključ (Enter ako ga nema)" "vLLM API key (Enter if none)")" 1
}

# Tabela svih podešavanja pre upisa; vraća 0 = sačuvaj, 1 = izmeni
review_configuration() {
  title "$(t "Pregled podešavanja" "Settings review")"
  local sk llm ch smtp ad
  sk="$(t "— preskočeno" "— skipped")"
  if [[ "${AI_MODE}" == "local" ]]; then
    llm="$(t "lokalno" "local"): ${AI_ENGINE}$([[ "${AI_ENGINE}" == "ollama" && "${OLLAMA_GPU}" != "true" ]] && printf ' (CPU)')"
  elif [[ -n "${AI_LLM_BASE_URL}" ]]; then
    llm="AI server (${AI_ENGINE}): ${AI_LLM_BASE_URL}"
  else
    llm="${sk}"
  fi
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then
    ch="$(t "kontejner" "container")${CLICKHOUSE_DATA_DIR:+ (${CLICKHOUSE_DATA_DIR})}"
  elif [[ -n "${CLICKHOUSE_HOST}" ]]; then
    ch="${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}"
  else
    ch="${sk}"
  fi
  if [[ -n "${SMTP_HOST}" ]]; then smtp="${SMTP_HOST}:${SMTP_PORT} (${SMTP_ENCRYPTION})"; else smtp="${sk}"; fi
  if [[ -n "${LDAP_URL}" ]]; then ad="${LDAP_URL}"; else ad="${sk} ($(t "lokalni admin nalog" "local admin account"))"; fi
  local rows=(
    "$(t "Bazni domen" "Base domain")|${HYDRA_DOMAIN}"
    "$(t "IP Hydra servera" "Hydra server IP")|${HYDRA_SERVER_IP}"
    "LLM|${llm}"
    "$(t "Model" "Model")|${AI_LLM_MODEL:-${sk}} (ctx ${AI_MAX_CONTEXT})"
    "ClickHouse|${ch}"
    "Zabbix API|${ZABBIX_API_URL:-${sk}}"
    "$(t "Zabbix webhook sa" "Zabbix webhook from")|${ZABBIX_SOURCE_CIDRS:-${sk}}"
    "SMTP|${smtp}"
    "$(t "Email primaoci" "Email recipients")|${MAIL_TO:-${sk}}"
    "Active Directory|${ad}"
    "Base DN|${LDAP_BASE_DN:-—}"
    "$(t "Grupe" "Groups")|${LDAP_USERS_GROUP}, ${LDAP_ADMINS_GROUP}"
    "$(t "Prvi admin" "First admin")|${HYDRA_ADMIN_USER}"
    "PostgreSQL|$([[ "${PG_LOCAL}" == "true" ]] && t "kontejner" "container" || printf '%s:%s' "${PG_HOST}" "${PG_PORT}")"
    "NetBox|$([[ "${NETBOX_MODE}" == "local" ]] && t "kontejner" "container" || printf '%s' "${NETBOX_URL}")"
    "Kubernetes|$([[ "${K8S_ENABLED}" == "true" ]] && t "da (read-only)" "yes (read-only)" || t "ne" "no")"
    "$(t "Docker mreže" "Docker networks")|${HYDRA_DOCKER_NET}.0/24"
    "SIEM|$([[ "${SIEM_ENABLED}" == "true" ]] && printf '%s (%s)' "${SIEM_ENDPOINT}" "${SIEM_PROTOCOL}" || printf '%s' "${sk}")"
    "$(t "Automatizacija" "Automation")|${HYDRA_MODULES:-$(t "nema" "none")}"
  )
  if [[ -n "${GUM}" ]]; then
    printf '%s\n' "${rows[@]}" | "${GUM}" table --print --separator "|" --border rounded \
      --border.foreground "${GUM_ACCENT}" --header.foreground "${GUM_ACCENT}" --cell.foreground "${GUM_OKC}" --columns "$(t "Podešavanje" "Setting"),$(t "Vrednost" "Value")"
  else
    local r
    for r in "${rows[@]}"; do printf '  %-22s %s\n' "${r%%|*}" "${r#*|}"; done
  fi
  local action
  choose action "$(t "Šta dalje?" "What next?")" "save" \
    "$(t "Sačuvaj i nastavi" "Save and continue")|save" \
    "$(t "Izmeni podešavanja" "Edit settings")|edit" \
    "$(t "Odustani (ništa se ne upisuje)" "Cancel (nothing is written)")|cancel"
  case "${action}" in
    save)   return 0 ;;
    edit)   return 1 ;;
    *)      ui_abort ;;
  esac
}

write_env_file() {
  title "$(t "Upisujem .env" "Writing .env")"
  [[ -f "${ENV_FILE}" ]] && cp -p "${ENV_FILE}" "${ENV_FILE}.bak"
  # Odgovor AI-ja mora da stane u kontekst zajedno sa pitanjem i podacima:
  # mali lokalni model → 4096 tokena za odgovor, ostalo 16384.
  local ai_max_output=16384 ollama_parallel=4 silent_min
  # Vrednost koja se ne pita u Opciji 1: zadrži postojeću (pre prepisivanja .env)
  silent_min="$(env_get SILENT_LOG_MINUTES 60)"
  if [[ "${AI_MODE}" == "local" && "${AI_ENGINE}" == "ollama" ]]; then
    ai_max_output=4096
    [[ "${OLLAMA_GPU}" != "true" ]] && ollama_parallel=1
  fi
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

# ClickHouse: CLICKHOUSE_MODE = external (Storage server) | local (container)
CLICKHOUSE_MODE=${CLICKHOUSE_MODE}
CLICKHOUSE_HOST=${CLICKHOUSE_HOST}
CLICKHOUSE_HTTP_PORT=${CLICKHOUSE_HTTP_PORT}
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
# ldap:// → StartTLS (true); ldaps:// → false (već TLS)
LDAP_START_TLS=${LDAP_START_TLS:-false}
LDAP_BASE_DN=${LDAP_BASE_DN}
LDAP_BIND_USER=${LDAP_BIND_USER}
LDAP_USERS_GROUP=${LDAP_USERS_GROUP}
LDAP_ADMINS_GROUP=${LDAP_ADMINS_GROUP}
HYDRA_ADMIN_USER=${HYDRA_ADMIN_USER}

# NetBox (local = container on the Hydra server; external = existing NetBox)
NETBOX_MODE=${NETBOX_MODE}
NETBOX_URL=${NETBOX_URL}
NETBOX_WEB_URL=${NETBOX_WEB_URL}
NETBOX_VERIFY_SSL=${NETBOX_VERIFY_SSL}

# Optional automation modules: stackstorm, rundeck (empty = none)
HYDRA_MODULES=${HYDRA_MODULES}

# Container profiles: localdb, localnetbox, stackstorm, rundeck,
#                    localch, localvllm, localollama, localollamacpu
COMPOSE_PROFILES=${COMPOSE_PROFILES}

# PostgreSQL
PG_HOST=${PG_HOST}
PG_PORT=${PG_PORT}

# Kubernetes
K8S_ENABLED=${K8S_ENABLED}

EOF
    cat "${VERSIONS_FILE}" >> "${ENV_FILE}"
  )
  chmod 600 "${ENV_FILE}"
  ok ".env"
}

generate_certificates() {
  title "$(t "TLS sertifikati" "TLS certificates")"
  mkdir -p "${CERTS_DIR}/trusted" "${CERTS_DIR}/ca"
  chmod 700 "${CERTS_DIR}" "${CERTS_DIR}/ca"
  if [[ -s "${CERTS_DIR}/hydra.crt" && -s "${CERTS_DIR}/hydra.key" ]]; then
    ok "$(t "Postoje certs/hydra.crt i certs/hydra.key — koristim ih." "certs/hydra.crt and certs/hydra.key exist — using them.")"
    return 0
  fi
  info "$(t "Ako imate sertifikat interne CA za *.${HYDRA_DOMAIN}, prekinite (Ctrl+C), stavite ga u certs/hydra.crt + certs/hydra.key i pokrenite ponovo." \
            "If you have an internal-CA certificate for *.${HYDRA_DOMAIN}, abort (Ctrl+C), put it into certs/hydra.crt + certs/hydra.key and rerun.")"
  confirm "$(t "Napraviti sopstvenu Hydra CA i wildcard sertifikat sada?" "Create an own Hydra CA and wildcard certificate now?")" \
    || die "$(t "Sertifikat je obavezan." "A certificate is required.")"

  local ca_key="${CERTS_DIR}/ca/hydra-ca.key" ca_crt="${CERTS_DIR}/ca/hydra-ca.crt"
  if [[ ! -s "${ca_key}" ]]; then
    ( umask 077; openssl genrsa -out "${ca_key}" 4096 2>/dev/null )
    openssl req -x509 -new -key "${ca_key}" -sha256 -days 3650 \
      -subj "/CN=Hydra AIOps Internal CA/O=Hydra AIOps" -out "${ca_crt}"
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
  ok "$(t "Sertifikat napravljen. Distribuirajte CA na računare inženjera (GPO):" "Certificate created. Distribute the CA to engineers' PCs (GPO):") ${ca_crt}"
}

# Heš lozinke: postojeći ako i dalje odgovara lozinki (isti fajl pri svakom generisanju,
# pa ažuriranje ne restartuje Authelia/StackStorm bez potrebe), inače novi.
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
  title "$(t "Generišem konfiguracije iz šablona" "Rendering configuration templates")"
  mkdir -p "${RUNTIME_DIR}/keep/workflows" "${RUNTIME_DIR}/rundeck" "${RUNTIME_DIR}/stackstorm" "${OUT_DIR}"
  chmod 700 "${OUT_DIR}"

  # Email primaoci kao YAML lista i CSV
  local mail_yaml="[" first=1 addr
  IFS=',' read -r -a _rcpts <<< "${MAIL_TO}"
  for addr in "${_rcpts[@]}"; do
    [[ -z "${addr}" ]] && continue
    if [[ "${first}" -eq 1 ]]; then mail_yaml+="\"${addr}\""; first=0; else mail_yaml+=", \"${addr}\""; fi
  done
  mail_yaml+="]"

  # --- Rundeck ACL (koristi se samo ako je modul uključen; uvek se pravi) ---
  sed -e "s|__HYDRA_ADMINS_GROUP__|$(sed_escape "${LDAP_ADMINS_GROUP}")|g" \
      -e "s|__HYDRA_USERS_GROUP__|$(sed_escape "${LDAP_USERS_GROUP}")|g" \
      "${SCRIPT_DIR}/config/rundeck/hydra.aclpolicy.tpl" > "${RUNTIME_DIR}/rundeck/hydra.aclpolicy"
  chmod 644 "${RUNTIME_DIR}/rundeck/hydra.aclpolicy"
  ok "runtime/rundeck/hydra.aclpolicy"

  # --- Authelia: lokalni admin nalog (koristi se samo dok AD nije podešen) ---
  # SHA-512 crypt heš (Authelia "sha2crypt"); lozinka ostaje samo u secrets/
  mkdir -p "${RUNTIME_DIR}/authelia"
  local admin_hash
  admin_hash="$(_reuse_hash -6 "$(sed -n "s/^ *password: '\(.*\)'$/\1/p" "${RUNTIME_DIR}/authelia/users.yml" 2>/dev/null | head -1 || true)" \
                "${SECRETS_DIR}/authelia_local_admin_password")"
  cat > "${RUNTIME_DIR}/authelia/users.yml" <<EOF_USERS
# Generated by install.sh — local Hydra administrator (until Active Directory is connected)
users:
  ${HYDRA_ADMIN_USER:-admin}:
    disabled: false
    displayname: 'Hydra administrator'
    password: '${admin_hash}'
    email: '${HYDRA_ADMIN_USER:-admin}@${HYDRA_DOMAIN}'
    groups:
      - '${LDAP_ADMINS_GROUP:-Hydra-Admins}'
      - '${LDAP_USERS_GROUP:-Hydra-Users}'
EOF_USERS
  chmod 644 "${RUNTIME_DIR}/authelia/users.yml"
  ok "runtime/authelia/users.yml"

  # --- StackStorm htpasswd: samo heš lozinke (apr1), lozinka ostaje u secrets/ ---
  local st2_hash
  st2_hash="$(_reuse_hash -apr1 "$(sed -n 's/^st2admin://p' "${RUNTIME_DIR}/stackstorm/htpasswd" 2>/dev/null | head -1 || true)" \
              "${SECRETS_DIR}/st2_admin_password")"
  printf 'st2admin:%s\n' "${st2_hash}" > "${RUNTIME_DIR}/stackstorm/htpasswd"
  chmod 644 "${RUNTIME_DIR}/stackstorm/htpasswd"
  ok "runtime/stackstorm/htpasswd"
  # --- StackStorm: interne lozinke (RabbitMQ, Redis) iz secrets/ u st2.docker.conf ---
  ( umask 077
    sed -e "s|__ST2_RABBITMQ_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/st2_rabbitmq_password" 2>/dev/null || true)")|g" \
        -e "s|__ST2_REDIS_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/st2_redis_password" 2>/dev/null || true)")|g" \
        -e "s|__ST2_MONGO_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/st2_mongo_password" 2>/dev/null || true)")|g" \
        "${SCRIPT_DIR}/config/stackstorm/st2.docker.conf" > "${RUNTIME_DIR}/stackstorm/st2.docker.conf" )
  # Fajl čitaju StackStorm kontejneri (bind mount fajla), a folder je zatvoren za ostale korisnike na hostu
  chmod 644 "${RUNTIME_DIR}/stackstorm/st2.docker.conf"
  chmod 700 "${RUNTIME_DIR}/stackstorm"
  ok "runtime/stackstorm/st2.docker.conf"

  # --- Keep workflow-i ---
  local wf
  for wf in "${SCRIPT_DIR}"/config/keep/workflows/*.yaml; do
    sed -e "s|__HYDRA_MAIL_FROM__|$(sed_escape "${MAIL_FROM}")|g" \
        -e "s|__HYDRA_MAIL_TO_YAML__|$(sed_escape "${mail_yaml}")|g" \
        -e "s|__HYDRA_MAIL_TO_CSV__|$(sed_escape "${MAIL_TO}")|g" \
        -e "s|__HYDRA_DOMAIN__|$(sed_escape "${HYDRA_DOMAIN}")|g" \
        -e "s|__HYDRA_ZABBIX_WEB_URL__|$(sed_escape "${ZABBIX_WEB_URL}")|g" \
        -e "s|__HYDRA_AI_MODEL__|$(sed_escape "${AI_LLM_MODEL}")|g" \
        -e "s|__HYDRA_HOLMES_API_KEY__|$(sed_escape "$(cat "${SECRETS_DIR}/holmes_api_key" 2>/dev/null || true)")|g" \
        "${wf}" > "${RUNTIME_DIR}/keep/workflows/$(basename "${wf}")"
    chmod 644 "${RUNTIME_DIR}/keep/workflows/$(basename "${wf}")"
    ok "runtime/keep/workflows/$(basename "${wf}")"
  done

  # --- ClickHouse (Storage server ili lokalni kontejner) ---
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
    ok "out/clickhouse_init.sql  ($(t "primenjuje se automatski na lokalni ClickHouse" "applied automatically to the local ClickHouse"))"
  else
    ok "out/clickhouse_init.sql  ($(t "sadrži lozinke — chmod 600" "contains passwords — chmod 600"))"
  fi

  # --- PostgreSQL na spoljnom DB serveru ---
  if [[ "${PG_LOCAL}" != "true" ]]; then
    (
      umask 077
      {
        echo "-- Hydra AIOps — run on the DB server as the PostgreSQL superuser:"
        echo "--   psql -U postgres -f postgres_external_init.sql"
        echo "-- In pg_hba.conf allow ONLY ${HYDRA_SERVER_IP}/32 (scram-sha-256) for these databases."
        local app
        for app in netbox keep superset authelia rundeck; do
          echo "CREATE ROLE ${app} WITH LOGIN PASSWORD '$(cat "${SECRETS_DIR}/pg_${app}_password")' NOSUPERUSER NOCREATEDB NOCREATEROLE;"
          echo "CREATE DATABASE ${app} OWNER ${app} ENCODING 'UTF8' TEMPLATE template0;"
          echo "REVOKE ALL ON DATABASE ${app} FROM PUBLIC;"
          echo "\\connect ${app}"
          echo "ALTER SCHEMA public OWNER TO ${app};"
          echo "\\connect postgres"
        done
      } > "${OUT_DIR}/postgres_external_init.sql"
    )
    ok "out/postgres_external_init.sql  ($(t "pokrenuti na DB serveru" "run on the DB server"))"
  fi
}

# ch_sql KORISNIK LOZINKA "SQL" — upit nad ClickHouse-om (lokalni kontejner ili Storage server)
ch_sql() {
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    # Lozinka ide kroz stdin u privremeni konfiguracioni fajl klijenta (ne vidi se u "ps")
    # shellcheck disable=SC2016  # $(cat) se izvršava u kontejneru
    printf '%s' "$2" | docker compose --env-file "${ENV_FILE}" exec -T clickhouse \
      sh -c 'umask 077; f=$(mktemp); printf "<clickhouse><user>%s</user><password>%s</password></clickhouse>" "$0" "$(cat)" > "$f"; clickhouse-client --config-file "$f" --query "$1"; rc=$?; rm -f "$f"; exit $rc' "$1" "$3" 2>/dev/null
  else
    # Korisnik i lozinka iz konfiguracije na stdin-u (ne vide se u "ps")
    printf 'user = "%s:%s"\n' "$1" "$2" | curl -fsS --max-time 15 -K - --data-binary "$3" \
      "http://${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}/" 2>/dev/null
  fi
}

ch_ping() {
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    docker compose --env-file "${ENV_FILE}" exec -T clickhouse \
      bash -c 'exec 3<>/dev/tcp/127.0.0.1/8123' >/dev/null 2>&1
  else
    curl -fsS --max-time 5 "http://${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}/ping" >/dev/null 2>&1
  fi
}

ch_where() {
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then t "lokalni kontejner" "local container"
  else printf 'http://%s:%s' "${CLICKHOUSE_HOST}" "${CLICKHOUSE_HTTP_PORT}"; fi
}

# llm_request PUTANJA [JSON_TELO] [TIMEOUT] — poziv LLM API-ja; ispisuje odgovor.
# Lokalni LLM je samo na izolovanoj mreži, pa se poziva iz HolmesGPT kontejnera.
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

# Proverava da je ClickHouse na Storage serveru pripremljen (nalozi postoje)
check_clickhouse_ready() {
  if ! ch_ping; then
    warn "$(t "Storage server (ClickHouse) nije dostupan na" "Storage server (ClickHouse) not reachable at") $(ch_where)"
    return 1
  fi
  if ch_sql hydra_writer "$(cat "${SECRETS_DIR}/ch_writer_password")" "SELECT 1" >/dev/null; then
    ok "$(t "ClickHouse nalog hydra_writer radi." "ClickHouse account hydra_writer works.")"
    return 0
  fi
  warn "$(t "ClickHouse radi, ali nalog hydra_writer još ne postoji ili lozinka nije ista." \
            "ClickHouse is up, but account hydra_writer does not exist yet or the password differs.")"
  return 1
}

# Primena out/clickhouse_init.sql kao administrator lokalnog ClickHouse-a (lozinka se čita u kontejneru)
_ch_apply_schema() {
  # shellcheck disable=SC2016  # $(cat ...) se namerno izvršava u kontejneru
  docker compose --env-file "$1" exec -T clickhouse \
    sh -c 'umask 077; f=$(mktemp); printf "<clickhouse><password>%s</password></clickhouse>" "$(cat /run/secrets/ch_admin_password)" > "$f"; clickhouse-client --config-file "$f" --multiquery; rc=$?; rm -f "$f"; exit $rc' < "$2"
}

# Lokalni ClickHouse: pokreni kontejner, sačekaj ga i primeni šemu + naloge
setup_local_clickhouse() {
  run_step "$(t "Pokrećem lokalni ClickHouse" "Starting the local ClickHouse")" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build clickhouse \
    || die "$(t "ClickHouse kontejner nije pokrenut — docker compose logs clickhouse" "ClickHouse container did not start — docker compose logs clickhouse")"
  local _try ready=0
  for _try in $(seq 1 60); do
    if ch_ping; then ready=1; break; fi
    sleep 2
  done
  [[ "${ready}" -eq 1 ]] || die "$(t "ClickHouse ne odgovara posle 2 minuta — docker compose logs clickhouse" "ClickHouse not responding after 2 minutes — docker compose logs clickhouse")"
  run_step "$(t "Primenjujem šemu i naloge (hydra_ro, hydra_writer)" "Applying schema and accounts (hydra_ro, hydra_writer)")" \
    _ch_apply_schema "${ENV_FILE}" "${OUT_DIR}/clickhouse_init.sql" \
    || die "$(t "Šema nije primenjena — docker compose logs clickhouse" "Schema not applied — docker compose logs clickhouse")"
  check_clickhouse_ready || die "$(t "Nalog hydra_writer ne radi posle primene šeme." "Account hydra_writer does not work after applying the schema.")"
}

# Lokalni LLM: model mora postojati u models/ pre pokretanja (preuzima se ako ima interneta)
ensure_local_model() {
  [[ "${AI_MODE:-external}" == "local" ]] || return 0
  if [[ "${AI_ENGINE}" == "vllm" ]]; then
    vllm_model_present "${VLLM_HF_REPO}" && return 0
    warn "$(t "Model za vLLM ne postoji:" "vLLM model missing:") models/hf/${VLLM_MODEL_DIR}/"
    if confirm "$(t "Preuzeti ga sada sa Hugging Face-a (potreban internet)?" "Download it now from Hugging Face (internet needed)?")" yes; then
      download_vllm_model "${VLLM_HF_REPO}" || die "$(t "Preuzimanje modela nije uspelo." "Model download failed.")"
    else
      die "$(t "Bez modela lokalni vLLM ne može da radi. Kopirajte models/hf/ sa mašine na kojoj je napravljen offline paket." \
                "The local vLLM cannot run without the model. Copy models/hf/ from the machine where the offline bundle was built.")"
    fi
  else
    ollama_model_present "${OLLAMA_MODEL}" && return 0
    warn "$(t "Ollama model ne postoji:" "Ollama model missing:") ${OLLAMA_MODEL}"
    if confirm "$(t "Preuzeti ga sada (potreban internet)?" "Pull it now (internet needed)?")" yes; then
      download_ollama_model "${OLLAMA_MODEL}" || die "$(t "Preuzimanje modela nije uspelo." "Model download failed.")"
    else
      die "$(t "Bez modela lokalni Ollama ne može da radi. Kopirajte models/ollama/ sa mašine na kojoj je napravljen offline paket." \
                "The local Ollama cannot run without the model. Copy models/ollama/ from the machine where the offline bundle was built.")"
    fi
  fi
}

# Baza za Rundeck se pravi automatski samo pri PRVOM pokretanju PostgreSQL-a.
# Ako se modul uključi kasnije, ova funkcija je napravi na postojećoj bazi.
ensure_module_databases() {
  [[ ",${HYDRA_MODULES}," == *",rundeck,"* ]] || return 0
  [[ "${PG_LOCAL}" == "true" ]] || return 0   # spoljni DB server: out/postgres_external_init.sql
  local _try
  for _try in $(seq 1 30); do
    docker compose --env-file "${ENV_FILE}" exec -T postgres pg_isready -q -U postgres >/dev/null 2>&1 && break
    sleep 2   # pokušaj ${_try}/30
  done
  if docker compose --env-file "${ENV_FILE}" exec -T postgres \
       psql -U postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='rundeck'" 2>/dev/null | grep -q 1; then
    return 0
  fi
  # SQL se izvršava UNUTAR postgres kontejnera; lozinku čita psql iz Docker secret-a
  local sqlfile
  sqlfile="$(mktemp)"
  cat > "${sqlfile}" <<'EOSQL'
\set pw `cat /run/secrets/pg_rundeck_password`
CREATE ROLE rundeck WITH LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE rundeck OWNER rundeck ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE rundeck FROM PUBLIC;
\connect rundeck
ALTER SCHEMA public OWNER TO rundeck;
EOSQL
  run_step "$(t "Pravim bazu za Rundeck na postojećem PostgreSQL-u" "Creating the Rundeck database on the existing PostgreSQL")" \
    bash -c 'docker compose --env-file "$1" exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres < "$2"' \
      _ "${ENV_FILE}" "${sqlfile}" \
    && docker compose --env-file "${ENV_FILE}" restart rundeck >/dev/null 2>&1
  rm -f -- "${sqlfile:?}"
}

# =============================================================================
#  Docker mreže u fiksnom opsegu (HYDRA_DOCKER_NET = prva tri okteta slobodne /24)
#    .0/26 hydra_edge | .64/27 hydra_internal | .96/27 hydra_automation | .128/27 hydra_data
#    .160/27 docker0 (bip) | .192/26 rezerva za ostale Docker mreže (default-address-pools)
#  Bez ovoga Docker uzima 172.17–172.31, pa mašine iz tih opsega u firmi postaju
#  nedostupne sa Hydre (ruta ka njima vodi u Docker bridge).
# =============================================================================
HYDRA_NETS=(hydra_edge:0/26 hydra_internal:64/27 hydra_automation:96/27 hydra_data:128/27)
DOCKER_DAEMON_JSON="${DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}"

valid_net24() {
  [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
  (( BASH_REMATCH[1] <= 255 && BASH_REMATCH[2] <= 255 && BASH_REMATCH[3] <= 255 ))
}

# Da li daemon.json već ima naš docker0 i rezervu
_daemon_net_ok() {
  local b="$1" f="${DOCKER_DAEMON_JSON}"
  [[ -f "${f}" ]] || return 1
  grep -qE "\"bip\"[[:space:]]*:[[:space:]]*\"${b//./\\.}\.161/27\"" "${f}" \
    && grep -qE "\"base\"[[:space:]]*:[[:space:]]*\"${b//./\\.}\.192/26\"" "${f}"
}

# Upisuje bip i default-address-pools; ostala podešavanja u daemon.json ostaju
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
  valid_net24 "${b}" || die "$(t "HYDRA_DOCKER_NET u .env nije ispravan (očekuje se npr. 192.168.252):" "HYDRA_DOCKER_NET in .env is invalid (expected e.g. 192.168.252):") ${b}"
  for entry in "${HYDRA_NETS[@]}"; do
    n="${entry%%:*}"; want="${b}.${entry#*:}"
    cur="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "${n}" 2>/dev/null || true)"
    [[ -n "${cur}" && "${cur}" != "${want}" ]] && need_down=1
  done
  _daemon_net_ok "${b}" || daemon_fix=1
  if [[ "${need_down}" -eq 0 && "${daemon_fix}" -eq 0 ]]; then
    ok "$(t "Docker mreže:" "Docker networks:") ${b}.0/24"
    return 0
  fi

  title "$(t "Docker mreže → ${b}.0/24" "Docker networks → ${b}.0/24")"
  hint "$(t "Kratko zaustavljanje Hydre (2–3 min). Podaci, lozinke i podešavanja ostaju." \
            "Short Hydra stop (2–3 min). Data, passwords and settings are kept.")"
  if [[ -n "$(docker compose --env-file "${ENV_FILE}" ps -aq 2>/dev/null)" ]]; then
    run_step "$(t "Zaustavljam Hydru" "Stopping Hydra")" \
      docker compose --env-file "${ENV_FILE}" down --remove-orphans \
      || die "$(t "Zaustavljanje nije uspelo." "Stopping failed.")"
  fi
  for entry in "${HYDRA_NETS[@]}"; do
    docker network rm "${entry%%:*}" >/dev/null 2>&1 || true
  done

  if [[ "${daemon_fix}" -eq 1 ]]; then
    _daemon_net_write "${b}" || die "$(t "Ne mogu da izmenim ${DOCKER_DAEMON_JSON} (nema python3). Dodajte ručno:" "Cannot edit ${DOCKER_DAEMON_JSON} (no python3). Add manually:") \"bip\": \"${b}.161/27\", \"default-address-pools\": [{\"base\": \"${b}.192/26\", \"size\": 28}]"
    ok "${DOCKER_DAEMON_JSON}: docker0 = ${b}.161/27, $(t "ostale mreže" "other networks") = ${b}.192/26"
    if command -v systemctl >/dev/null 2>&1; then
      run_step "$(t "Restartujem Docker servis" "Restarting the Docker service")" systemctl restart docker \
        || die "$(t "Docker se nije podigao — proverite: journalctl -u docker -n 50 (rezerva: ${DOCKER_DAEMON_JSON}.bak)" "Docker did not start — check: journalctl -u docker -n 50 (backup: ${DOCKER_DAEMON_JSON}.bak)")"
      for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 2; done
      docker info >/dev/null 2>&1 || die "$(t "Docker ne odgovara posle restarta." "Docker does not respond after restart.")"
    else
      die "$(t "Restartujte Docker ručno, pa pokrenite ponovo." "Restart Docker manually, then rerun.")"
    fi
  fi
  ok "$(t "Mreže se prave u novom opsegu pri pokretanju." "Networks are created in the new range on start.")"
}

option_install() {
  title "$(t "Opcija 1: Instalacija i pokretanje" "Option 1: Install and start")"
  check_prerequisites
  generate_secrets
  HYDRA_EDIT_PASS=0
  while true; do
    collect_configuration
    review_configuration && break
    HYDRA_EDIT_PASS=1   # sledeći prolaz nudi upravo unete vrednosti
  done
  collect_manual_secrets
  write_env_file
  generate_certificates
  render_templates
  docker_networks_apply

  title "$(t "Docker slike" "Docker images")"
  load_offline_bundle_if_needed

  if [[ "${AI_MODE}" == "local" ]]; then
    title "$(t "Lokalni LLM" "Local LLM")"
    ensure_local_model
  fi

  title "ClickHouse"
  if [[ "${CLICKHOUSE_MODE}" == "local" ]]; then
    setup_local_clickhouse
  elif [[ -z "${CLICKHOUSE_HOST}" ]]; then
    info "$(t "Storage server nije unet — Vector čuva logove u baferu dok ga ne unesete (Opcija 1)." \
              "No Storage server entered — Vector buffers logs until you enter it (Option 1).")"
  elif ! check_clickhouse_ready; then
    printf '\n'
    info "$(t "Na Storage serveru pokrenite (kao ClickHouse administrator):" "On the Storage server run (as ClickHouse admin):")"
    printf '    scp %s <storage-server>:/tmp/\n' "${OUT_DIR}/clickhouse_init.sql"
    printf '    clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql\n'
    printf '    shred -u /tmp/clickhouse_init.sql\n\n'
    confirm "$(t "Nastaviti sa pokretanjem (Vector će čuvati logove u baferu dok ClickHouse ne bude spreman)?" \
                 "Continue starting (Vector buffers logs until ClickHouse is ready)?")" || {
      info "$(t "Pokrenite Opciju 1 ponovo kada pripremite ClickHouse." "Rerun Option 1 when ClickHouse is ready.")"
      return 0
    }
  fi

  if [[ "${PG_LOCAL}" != "true" ]]; then
    warn "$(t "Spoljni PostgreSQL: pre nastavka pokrenite out/postgres_external_init.sql na DB serveru." \
              "External PostgreSQL: run out/postgres_external_init.sql on the DB server before continuing.")"
    confirm "$(t "Baze na DB serveru su spremne?" "Databases on the DB server are ready?")" || return 0
  fi

  title "$(t "Pokrećem Hydra AIOps" "Starting Hydra AIOps")"
  run_step "$(t "Provera docker-compose.yml" "Validating docker-compose.yml")" \
    docker compose --env-file "${ENV_FILE}" config --quiet \
    || die "$(t "docker-compose.yml nije ispravan sa ovim .env." "docker-compose.yml invalid with this .env.")"
  run_step "$(t "Pokrećem kontejnere (bez interneta)" "Starting containers (offline)")" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build --quiet-pull \
    || { show_failed_containers
         die "$(t "Pokretanje nije uspelo (vidi logove iznad). Posle ispravke pokrenite Opciju 1 ponovo." \
                  "Start failed (see logs above). After fixing, run Option 1 again.")"; }
  ensure_module_databases
  install_cli

  box "${GUM_OKC}" \
    "$(t "Hydra AIOps je pokrenut 🎉" "Hydra AIOps is running 🎉")" \
    "" \
    "1. $(t "Sačekajte ~3 minuta (prve migracije baza), pa Opcija 3." "Wait ~3 minutes (first DB migrations), then Option 3.")" \
    "$([[ "${AI_MODE}" == "local" ]] && t "   Lokalni LLM učitava model u memoriju još nekoliko minuta." "   The local LLM keeps loading the model for a few more minutes.")" \
    "2. DNS: portal, auth, keep, keep-api, superset$([[ "${NETBOX_MODE}" == "local" ]] && printf ', netbox')$([[ ",${HYDRA_MODULES}," == *",stackstorm,"* ]] && printf ', st2')$([[ ",${HYDRA_MODULES}," == *",rundeck,"* ]] && printf ', rundeck')" \
    "   .${HYDRA_DOMAIN} → ${HYDRA_SERVER_IP}" \
    "3. $(t "Otvorite" "Open") https://portal.${HYDRA_DOMAIN}" \
    "4. $(t "Opcija 4: NetBox token + Zabbix webhook." "Option 4: NetBox token + Zabbix webhook.")" \
    "5. $(t "Pre izolacije servera: Opcija 2 (offline paket za ponovnu instalaciju)." "Before isolating the server: Option 2 (offline bundle for reinstall).")"
  show_pending_summary
}

# =============================================================================
#  OPCIJA 5 — Ažuriranje (git pull + primena, BEZ pitanja)
#  Lozinke (secrets/), tokeni, .env i sertifikati se NE menjaju. Dodaju se samo
#  nove tajne/podešavanja koja nova verzija traži, sa podrazumevanim vrednostima.
# =============================================================================
_git() { git -C "${SCRIPT_DIR}" -c safe.directory="${SCRIPT_DIR}" "$@"; }

# Fajlovi koje servis čita pri pokretanju → servisi koje treba restartovati posle izmene
UPDATE_MAP=(
  "config/portal/|portal"
  "config/holmes/|holmes portal"
  "config/keep/|keep-api"
  "runtime/keep/|keep-api"
  "config/vector/|vector"
  "config/authelia/|authelia"
  "runtime/authelia/|authelia"
  "config/traefik/|traefik"
  "config/superset/|superset"
  "config/stackstorm/|@st2"
  "runtime/stackstorm/|@st2"
  "config/rundeck/|rundeck"
  "runtime/rundeck/|rundeck"
  "config/netbox/|netbox netbox-worker"
  "config/clickhouse/local-server.xml|clickhouse"
  "config/llm/|vllm"
)

# Dodaje u .env ključeve koje je uvela novija verzija (postojeće vrednosti ostaju)
_env_add_missing() {
  local key="$1" val="$2" comment="${3:-}"
  grep -qE "^${key}=" "${ENV_FILE}" && return 0
  { [[ -n "${comment}" ]] && printf '# %s\n' "${comment}"; printf '%s=%s\n' "${key}" "${val}"; } >> "${ENV_FILE}"
  ok ".env: + ${key}=${val}"
  UPD_ENV_ADDED=1
}

# Komanda "hydra" u PATH-u (link na ./hydra u ovom folderu)
install_cli() {
  [[ -f "${SCRIPT_DIR}/hydra" ]] || return 0
  chmod 755 "${SCRIPT_DIR}/hydra" "${SCRIPT_DIR}/install.sh" "${SCRIPT_DIR}/diag.sh" 2>/dev/null || true
  if [[ "$(readlink -f /usr/local/bin/hydra 2>/dev/null)" != "${SCRIPT_DIR}/hydra" ]]; then
    ln -sfn "${SCRIPT_DIR}/hydra" /usr/local/bin/hydra \
      && ok "$(t "Komanda 'hydra' je instalirana (hydra help)" "The 'hydra' command is installed (hydra help)")" \
      || warn "$(t "Komanda 'hydra' nije instalirana (/usr/local/bin nije upisiv)." "The 'hydra' command was not installed (/usr/local/bin not writable).")"
  fi
}

option_update() {
  local from="${UPDATE_FROM:-}"
  title "$(t "Opcija 5: Ažuriranje (git pull + primena)" "Option 5: Update (git pull + apply)")"
  [[ -f "${ENV_FILE}" ]] || die "$(t ".env ne postoji — Hydra nije instalirana. Prvo Opcija 1." ".env not found — Hydra is not installed. Run Option 1 first.")"

  # --- 1) Preuzimanje izmena (samo u prvom prolazu; posle pull-a se pokreće NOVI install.sh) ---
  if [[ -z "${UPDATE_APPLY:-}" ]]; then
    if [[ -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
      local dirty
      dirty="$(_git status --porcelain --untracked-files=no 2>/dev/null || true)"
      if [[ -n "${dirty}" ]]; then
        warn "$(t "Ovi fajlovi u git-u su menjani na serveru — ažuriranje bi ih prepisalo:" "These tracked files were changed on the server — an update would overwrite them:")"
        printf '%s\n' "${dirty}" | sed 's/^/    /'
        hint "$(t "Sačuvajte ih (git stash) ili vratite (git checkout -- <fajl>), pa pokrenite ponovo." "Save them (git stash) or revert them (git checkout -- <file>), then rerun.")"
        die "$(t "Ažuriranje prekinuto, ništa nije promenjeno." "Update aborted, nothing was changed.")"
      fi
      from="$(_git rev-parse HEAD)"
      # Ako prethodno ažuriranje nije završeno (npr. stalo na šemi), poredi od poslednje
      # USPEŠNO primenjene verzije — inače se izmene iz prekinutog pokušaja ne bi primenile
      # (npr. restart servisa čiji su fajlovi promenjeni).
      local applied=""
      applied="$(cat "${SCRIPT_DIR}/.update_applied" 2>/dev/null || true)"
      if [[ "${applied}" =~ ^[0-9a-f]{40}$ ]] && _git cat-file -e "${applied}^{commit}" 2>/dev/null \
         && [[ "${applied}" != "${from}" ]]; then
        warn "$(t "Prethodno ažuriranje nije završeno — primenjujem i izmene od verzije" "The previous update did not finish — also applying changes since version") ${applied:0:7}"
        from="${applied}"
      fi
      info "$(t "Trenutna verzija:" "Current version:") $(_git log -1 --format='%h  %cd  %s' --date=format:'%Y-%m-%d %H:%M')"
      if run_step "$(t "Preuzimam izmene sa git-a (git pull)" "Fetching changes from git (git pull)")" \
           git -C "${SCRIPT_DIR}" -c safe.directory="${SCRIPT_DIR}" pull --ff-only --quiet; then
        :
      else
        warn "$(t "git pull nije uspeo (nema interneta ili pristupa GitHub-u?). Primenjujem fajlove koji su već na serveru." \
                  "git pull failed (no internet or GitHub access?). Applying the files already on the server.")"
      fi
    else
      warn "$(t "Ovo nije git kopija — primenjujem fajlove koji su već na serveru (npr. kopirani ručno)." \
                "This is not a git checkout — applying the files already on the server (e.g. copied manually).")"
    fi
    # install.sh je možda i sam promenjen: nastavak radi NOVA verzija skripte
    UPDATE_APPLY=1 UPDATE_FROM="${from}" LANG_UI="${LANG_UI:-en}" exec bash "${SCRIPT_DIR}/install.sh" update
  fi

  install_cli

  # --- 2) Šta je novo ---
  local to="" changed=()
  if [[ -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
    to="$(_git rev-parse HEAD 2>/dev/null || true)"
    if [[ -n "${from}" && "${from}" != "${to}" ]]; then
      section "$(t "Nove izmene" "New changes")"
      _git log --format='  %h  %s' "${from}..${to}" | head -30
      mapfile -t changed < <(_git diff --name-only "${from}" "${to}")
    elif [[ -n "${from}" ]]; then
      ok "$(t "Na git-u nema novih izmena — proveravam da li je sve primenjeno." "No new changes on git — checking that everything is applied.")"
    fi
  fi
  local all_files=0
  [[ -z "${from}" ]] && all_files=1   # bez git istorije: smatraj da je sve moglo da se promeni

  # --- 3) Podešavanja i tajne: postojeće ostaju, dodaje se samo ono što nedostaje ---
  load_env
  PG_LOCAL="false"; [[ "${PG_HOST:-postgres}" == "postgres" ]] && PG_LOCAL="true"
  section "$(t "Podešavanja i tajne (postojeće se ne menjaju)" "Settings and secrets (existing ones are kept)")"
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
  _env_add_missing HYDRA_DOCKER_NET "192.168.252" "Docker networks: first three octets of a FREE /24 in your company (otherwise Docker takes 172.17–172.31)"
  if ! _zbx_web_fix; then
    sed -i "s|^ZABBIX_WEB_URL=.*|ZABBIX_WEB_URL=$(sed_escape "${ZABBIX_WEB_URL}")|" "${ENV_FILE}"
    ok ".env: ZABBIX_WEB_URL=${ZABBIX_WEB_URL}"
    UPD_ENV_ADDED=1
  fi
  [[ "${UPD_ENV_ADDED}" -eq 0 ]] && ok "$(t ".env: sva podešavanja postoje" ".env: all settings present")"
  load_env
  PG_LOCAL="false"; [[ "${PG_HOST:-postgres}" == "postgres" ]] && PG_LOCAL="true"
  local before_rt after_rt
  mkdir -p "${RUNTIME_DIR}"
  before_rt="$(find "${RUNTIME_DIR}" -type f -exec sha256sum {} + 2>/dev/null | sort || true)"
  generate_secrets
  render_templates
  after_rt="$(find "${RUNTIME_DIR}" -type f -exec sha256sum {} + 2>/dev/null | sort || true)"
  if [[ "${before_rt}" != "${after_rt}" ]]; then
    while read -r f; do [[ -n "${f}" ]] && changed+=("${f#"${SCRIPT_DIR}/"}"); done < <(
      { diff <(printf '%s\n' "${before_rt}") <(printf '%s\n' "${after_rt}") || true; } | sed -n 's/^[<>] [0-9a-f]*  //p' | sort -u)
  fi

  docker_networks_apply

  # --- 4) Docker slike (nove verzije iz versions.env, Superset ako mu se promenio Dockerfile) ---
  title "$(t "Docker slike" "Docker images")"
  local f rebuild_superset=0
  for f in "${changed[@]}"; do
    [[ "${f}" == config/superset/Dockerfile || "${f}" == config/superset/requirements* ]] && rebuild_superset=1
  done
  if [[ "${rebuild_superset}" -eq 1 ]]; then
    # shellcheck disable=SC1090
    source "${VERSIONS_FILE}"
    run_step "$(t "Ponovo gradim Superset sliku (promenjen Dockerfile)" "Rebuilding the Superset image (Dockerfile changed)")" \
      docker build --quiet --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
        -t "${SUPERSET_IMAGE}" "${SCRIPT_DIR}/config/superset" \
      || die "$(t "Izgradnja Superset slike nije uspela." "Superset image build failed.")"
  fi
  load_offline_bundle_if_needed

  # --- 5) ClickHouse šema (sve izmene su "IF NOT EXISTS" — podaci ostaju) ---
  title "ClickHouse"
  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    setup_local_clickhouse
  elif [[ -n "${CLICKHOUSE_HOST:-}" ]]; then
    local schema_changed=0
    for f in "${changed[@]}"; do [[ "${f}" == config/clickhouse/init_schema.sql ]] && schema_changed=1; done
    if [[ "${schema_changed}" -eq 1 || "${all_files}" -eq 1 ]]; then
      warn "$(t "Šema je promenjena — na Storage serveru ponovo pokrenite (podaci ostaju):" "The schema changed — rerun on the Storage server (data is kept):")"
      printf '    scp %s <storage-server>:/tmp/\n' "${OUT_DIR}/clickhouse_init.sql"
      printf '    clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql\n'
      printf '    shred -u /tmp/clickhouse_init.sql\n'
    else
      ok "$(t "Šema nije menjana." "Schema unchanged.")"
    fi
  else
    info "$(t "ClickHouse nije podešen — preskačem." "ClickHouse not configured — skipping.")"
  fi

  # --- 6) Pokretanje: compose ponovo pravi kontejnere kojima se promenila definicija/slika ---
  title "$(t "Primena izmena" "Applying changes")"
  run_step "$(t "Provera docker-compose.yml" "Validating docker-compose.yml")" \
    docker compose --env-file "${ENV_FILE}" config --quiet \
    || die "$(t "docker-compose.yml nije ispravan sa ovim .env." "docker-compose.yml invalid with this .env.")"
  run_step "$(t "Ažuriram kontejnere (samo promenjene)" "Updating containers (changed ones only)")" \
    docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build --quiet-pull --remove-orphans \
    || { show_failed_containers
         die "$(t "Ažuriranje kontejnera nije uspelo (vidi logove iznad)." "Updating containers failed (see logs above).")"; }
  ensure_module_databases

  # Servisi koji čitaju promenjene fajlove (config/, runtime/) samo pri pokretanju → restart
  local running=() restart=() entry prefix svcs s
  mapfile -t running < <(docker compose --env-file "${ENV_FILE}" ps --services --status running 2>/dev/null)
  for entry in "${UPDATE_MAP[@]}"; do
    prefix="${entry%%|*}"; svcs="${entry#*|}"
    local hit="${all_files}"
    for f in "${changed[@]}"; do [[ "${f}" == "${prefix}"* ]] && { hit=1; break; }; done
    [[ "${hit}" -eq 1 ]] || continue
    for s in ${svcs}; do
      if [[ "${s}" == "@st2" ]]; then
        for r in "${running[@]}"; do [[ "${r}" == st2* ]] && restart+=("${r}"); done
      else
        for r in "${running[@]}"; do [[ "${r}" == "${s}" ]] && restart+=("${r}"); done
      fi
    done
  done
  if [[ "${#restart[@]}" -gt 0 ]]; then
    mapfile -t restart < <(printf '%s\n' "${restart[@]}" | sort -u)
    run_step "$(t "Restartujem servise sa promenjenim fajlovima:" "Restarting services with changed files:") ${restart[*]}" \
      docker compose --env-file "${ENV_FILE}" restart "${restart[@]}" \
      || warn "$(t "Restart nije uspeo za neki servis — sudo ./install.sh 3" "Restart failed for a service — sudo ./install.sh 3")"
  else
    ok "$(t "Nijedan servis ne treba restartovati." "No service needs a restart.")"
  fi

  # --- 7) Ručni koraci koje skript ne može da uradi ---
  for f in "${changed[@]}"; do
    if [[ "${f}" == config/zabbix/keep-webhook-mediatype.js ]]; then
      warn "$(t "Promenjen je Zabbix skript: u Zabbix-u (Alerts → Media types → Hydra Keep) nalepite novi sadržaj fajla config/zabbix/keep-webhook-mediatype.js" \
                "The Zabbix script changed: in Zabbix (Alerts → Media types → Hydra Keep) paste the new content of config/zabbix/keep-webhook-mediatype.js")"
    fi
  done

  [[ -n "${to}" ]] && printf '%s\n' "${to}" > "${SCRIPT_DIR}/.update_applied"
  wait_containers_settle 120
  show_failed_containers
  box "${GUM_OKC}" \
    "$(t "Ažuriranje završeno" "Update finished")" \
    "" \
    "$(t "Verzija:" "Version:") $( [[ -n "${to}" ]] && _git log -1 --format='%h  %s' | cut -c1-64 || printf '—')" \
    "$(t "Lozinke, tokeni, .env i sertifikati nisu menjani." "Passwords, tokens, .env and certificates were not changed.")" \
    "" \
    "$(t "Portal: u pregledaču Ctrl+F5." "Portal: Ctrl+F5 in the browser.")" \
    "$(t "Provera: hydra status   ·   sve komande: hydra help" "Check: hydra status   ·   all commands: hydra help")"
}

# Posle restarta servisi (npr. StackStorm dok RabbitMQ još ne radi) nekoliko puta padnu i
# ponovo se podignu — to nije greška. Čekamo da se smire pre nego što prijavimo problem.
_count_failing() {
  docker compose --env-file "${ENV_FILE}" ps -a --format '{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null \
    | awk -F'|' '!($1=="exited" && $3=="0") && ($2=="unhealthy" || $2=="starting" || $1=="restarting" || $1=="exited" || $1=="dead")' | wc -l
}
wait_containers_settle() {
  local max="${1:-120}" waited=0 n
  n="$(_count_failing)"
  [[ "${n}" -eq 0 ]] && return 0
  info "$(t "Čekam da se servisi podignu (do ${max} s)…" "Waiting for services to come up (up to ${max} s)…")"
  while [[ "${waited}" -lt "${max}" ]]; do
    sleep 5; waited=$((waited + 5))
    n="$(_count_failing)"
    [[ "${n}" -eq 0 ]] && { ok "$(t "Svi servisi rade" "All services are up") (${waited} s)"; return 0; }
  done
  return 0
}

# Posle neuspelog pokretanja: koji kontejneri ne rade + poslednje linije njihovog loga
show_failed_containers() {
  local svc state health code nfail=0
  # "|" a ne TAB: prazno polje (npr. bez healthcheck-a) inače bi se "spojilo" sa sledećim
  while IFS='|' read -r svc state health code; do
    [[ -z "${svc}" ]] && continue
    if [[ "${state}" == "exited" && "${code}" == "0" ]]; then continue; fi   # init kontejneri
    if [[ "${health}" == "unhealthy" || "${state}" == "exited" || "${state}" == "restarting" || "${state}" == "dead" ]]; then
      nfail=1
      printf '\n'
      err "${svc}: ${state}${health:+ (${health})}$([[ "${state}" != "running" ]] && printf ', exit %s' "${code}")"
      docker compose --env-file "${ENV_FILE}" logs --no-color --tail 25 "${svc}" 2>&1 | sed 's/^/    /'
    fi
  done < <(docker compose --env-file "${ENV_FILE}" ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null)
  if [[ "${nfail}" -eq 1 ]]; then
    printf '\n'
    hint "$(t "Ceo log jednog servisa: sudo docker compose logs <servis>" "Full log of a service: sudo docker compose logs <service>")"
  fi
  return 0
}

# Šta je preskočeno + lokalni admin nalog dok AD nije podešen
show_pending_summary() {
  local lines=() item
  if [[ "${#SKIPPED[@]}" -gt 0 ]]; then
    lines+=("$(t "Preskočeno — sistem radi, ali ovo treba uneti kasnije:" "Skipped — the system runs, but enter these later:")" "")
    for item in "${SKIPPED[@]}"; do lines+=("  ${S_SKIP} ${item}"); done
    lines+=("" "$(t "Kada budete spremni: sudo ./install.sh 1 (ponuđene su sve već unete vrednosti," "When ready: sudo ./install.sh 1 (all entered values are offered again,")")
    lines+=("$(t "dovoljno je popuniti samo ono što nedostaje)." "you only fill in what is missing).")")
  fi
  if [[ -z "${LDAP_URL}" || ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    [[ "${#lines[@]}" -gt 0 ]] && lines+=("")
    lines+=("$(t "Prijava dok AD nije povezan (lokalni admin):" "Sign-in until AD is connected (local admin):")")
    lines+=("  $(t "korisnik:" "user:")  ${HYDRA_ADMIN_USER:-admin}")
    lines+=("  $(t "lozinka: sudo cat secrets/authelia_local_admin_password  (ili Opcija 4)" "password: sudo cat secrets/authelia_local_admin_password  (or Option 4)")")
  fi
  [[ "${#lines[@]}" -gt 0 ]] && box "${GUM_WARNC}" "${lines[@]}"
  return 0
}

# =============================================================================
#  OPCIJA 3 — Provera zdravlja
# =============================================================================
HC_FAIL=0
hc_ok()   { printf '  %s%s%s %s\n' "${C_GRN}" "${S_OK}" "${C_RST}" "$*"; }
hc_fail() { printf '  %s%s%s %s\n' "${C_RED}" "${S_ERR}" "${C_RST}" "$*"; HC_FAIL=$((HC_FAIL + 1)); }
hc_warn() { printf '  %s%s%s %s\n' "${C_YLW}" "${S_WARN}" "${C_RST}" "$*"; }

tcp_check() { timeout 5 bash -c "exec 3<>/dev/tcp/$1/$2" >/dev/null 2>&1; }

option_healthcheck() {
  title "$(t "Opcija 3: Provera zdravlja" "Option 3: Health check")"
  load_env
  HC_FAIL=0

  section "$(t "Kontejneri na Hydra serveru" "Containers on the Hydra server")"
  local name state health code
  # "|" a ne TAB: prazno polje (bez healthcheck-a) bi se inače spojilo sa sledećim
  while IFS='|' read -r name state health code; do
    [[ -z "${name}" ]] && continue
    # Jednokratni init kontejneri: urade posao i namerno se ugase (exit 0)
    if [[ "${name}" == *superset-init* || "${name}" == *st2makesecrets* || "${name}" == *keep-state-init* ]]; then
      if [[ "${state}" == "exited" && "${code}" == "0" ]]; then
        hc_ok "${name}: $(t "završen" "completed")"
      elif [[ "${state}" == "exited" ]]; then
        hc_fail "${name}: $(t "završen sa greškom" "finished with error") (exit ${code})"
      else
        hc_warn "${name}: ${state}"
      fi
      continue
    fi
    if [[ "${state}" == "running" && ( -z "${health}" || "${health}" == "healthy" ) ]]; then
      hc_ok "${name}: ${state}${health:+ (${health})}"
    elif [[ "${health}" == "starting" ]]; then
      hc_warn "${name}: $(t "pokreće se" "starting")"
    else
      hc_fail "${name}: ${state}${health:+ (${health})}"
    fi
  done < <(docker compose --env-file "${ENV_FILE}" ps -a --format '{{.Name}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null)

  if [[ "${AI_MODE:-external}" == "local" ]]; then
    section "$(t "Lokalni LLM" "Local LLM") (${AI_ENGINE:-vllm})"
  else
    section "$(t "AI server" "AI server") (${AI_ENGINE:-vllm})"
  fi
  local models
  if [[ -z "${AI_LLM_BASE_URL:-}" ]]; then
    hc_warn "$(t "LLM nije podešen (preskočeno) → Opcija 1" "LLM not configured (skipped) → Option 1")"
  elif models="$(llm_request /models "" 10)" && [[ -n "${models}" ]]; then
    hc_ok "${AI_LLM_BASE_URL}/models"
    if grep -qF "\"${AI_LLM_MODEL}\"" <<< "${models}"; then
      hc_ok "$(t "Model postoji:" "Model available:") ${AI_LLM_MODEL}"
    else
      hc_fail "$(t "Model NIJE pronađen:" "Model NOT found:") ${AI_LLM_MODEL}"
    fi
    # Test poziva alata — HolmesGPT ne radi bez pozivanja alata
    local tool_test
    [[ -n "${GUM}" ]] && hint "$(t "Testiram pozivanje alata na modelu (do 3 min)…" "Testing tool calling on the model (up to 3 min)…")"
    tool_test="$(llm_request /chat/completions "{
        \"model\": \"${AI_LLM_MODEL}\",
        \"messages\": [{\"role\": \"user\", \"content\": \"What time is it in Belgrade? Call the tool.\"}],
        \"tools\": [{\"type\": \"function\", \"function\": {\"name\": \"get_time\", \"description\": \"Returns the current time for a city\",
          \"parameters\": {\"type\": \"object\", \"properties\": {\"city\": {\"type\": \"string\"}}, \"required\": [\"city\"]}}}],
        \"tool_choice\": \"auto\", \"max_tokens\": 1024
      }" 180 || true)"
    if grep -q '"tool_calls"' <<< "${tool_test}" && grep -q 'get_time' <<< "${tool_test}"; then
      hc_ok "$(t "Pozivanje alata (tool calling) radi" "Tool calling works")"
    elif [[ "${AI_ENGINE:-vllm}" == "ollama" ]]; then
      hc_fail "$(t "Pozivanje alata NE radi — izaberite model sa oznakom \"tools\" (npr. ${OLLAMA_LOCAL_DEFAULT}) i noviju verziju Ollama-e" \
                    "Tool calling does NOT work — choose a model tagged \"tools\" (e.g. ${OLLAMA_LOCAL_DEFAULT}) and a newer Ollama")"
    else
      hc_fail "$(t "Pozivanje alata NE radi — vLLM mora da radi sa: --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3" \
                    "Tool calling does NOT work — vLLM must run with: --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3")"
    fi
  elif [[ "${AI_MODE:-external}" == "local" ]]; then
    hc_fail "$(t "Lokalni LLM ne odgovara (učitavanje modela traje do 15 min; docker compose logs" "Local LLM not responding (model load takes up to 15 min; docker compose logs") $([[ "${AI_ENGINE}" == vllm ]] && echo vllm || echo ollama))"
  else
    hc_fail "$(t "AI server nedostupan:" "AI server unreachable:") ${AI_LLM_BASE_URL}"
  fi

  if [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
    section "$(t "ClickHouse (lokalni kontejner)" "ClickHouse (local container)")"
  else
    section "$(t "Storage server (ClickHouse)" "Storage server (ClickHouse)")"
  fi
  if [[ -z "${CLICKHOUSE_HOST:-}" ]]; then
    hc_warn "$(t "ClickHouse nije podešen (preskočeno) — logovi čekaju u baferu → Opcija 1" "ClickHouse not configured (skipped) — logs wait in the buffer → Option 1")"
  elif ch_ping; then
    hc_ok "ClickHouse: $(ch_where)"
    local ro_pw w_pw cnt
    ro_pw="$(cat "${SECRETS_DIR}/ch_ro_password")"
    w_pw="$(cat "${SECRETS_DIR}/ch_writer_password")"
    if cnt="$(ch_sql hydra_ro "${ro_pw}" "SELECT count() FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR")"; then
      hc_ok "hydra_ro: $(t "čitanje radi; logova u poslednjih sat vremena:" "read works; logs in the last hour:") ${cnt//[[:space:]]/}"
    elif [[ "${CLICKHOUSE_MODE:-external}" == "local" ]]; then
      hc_fail "hydra_ro: $(t "prijava/čitanje ne radi (pokrenite Opciju 1 ponovo — primenjuje šemu)" "login/read failed (rerun Option 1 — it applies the schema)")"
    else
      hc_fail "hydra_ro: $(t "prijava/čitanje ne radi (pokrenite out/clickhouse_init.sql na Storage serveru)" "login/read failed (run out/clickhouse_init.sql on the Storage server)")"
    fi
    if ch_sql hydra_writer "${w_pw}" "SELECT 1" >/dev/null; then
      hc_ok "hydra_writer: $(t "prijava radi" "login works")"
    else
      hc_fail "hydra_writer: $(t "prijava ne radi" "login failed")"
    fi
  else
    hc_fail "$(t "ClickHouse nedostupan:" "ClickHouse unreachable:") $(ch_where)"
  fi

  section "Zabbix"
  if [[ -z "${ZABBIX_API_URL:-}" ]]; then
    hc_warn "$(t "Zabbix nije podešen (preskočeno) → Opcija 1" "Zabbix not configured (skipped) → Option 1")"
  else
  local zcurl=(-fsS --max-time 10)
  [[ "${ZABBIX_VERIFY_SSL}" == "false" ]] && zcurl+=(-k)
  local zver
  zver="$(curl "${zcurl[@]}" \
    -H 'Content-Type: application/json-rpc' \
    -d '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' "${ZABBIX_API_URL}" 2>/dev/null \
    | grep -oE '"result":"[^"]+"' | cut -d'"' -f4 || true)"
  if [[ -n "${zver}" ]]; then
    hc_ok "Zabbix API $(t "verzija" "version") ${zver}"
    local ztoken zhosts
    ztoken="$(cat "${SECRETS_DIR}/zabbix_api_token" 2>/dev/null || true)"
    zhosts="$(curl "${zcurl[@]}" \
      -H 'Content-Type: application/json-rpc' -H "Authorization: Bearer ${ztoken}" \
      -d '{"jsonrpc":"2.0","method":"host.get","params":{"countOutput":true},"id":1}' "${ZABBIX_API_URL}" 2>/dev/null || true)"
    if grep -q '"result"' <<< "${zhosts}"; then
      hc_ok "$(t "Zabbix token radi, broj hostova:" "Zabbix token works, host count:") $(grep -oE '"result":"[0-9]+"' <<< "${zhosts}" | cut -d'"' -f4)"
    else
      hc_fail "$(t "Zabbix token ne radi (secrets/zabbix_api_token)" "Zabbix token does not work (secrets/zabbix_api_token)")"
    fi
  else
    hc_fail "$(t "Zabbix API nedostupan:" "Zabbix API unreachable:") ${ZABBIX_API_URL}"
  fi
  fi

  section "$(t "Active Directory i SMTP" "Active Directory and SMTP")"
  local ldap_port
  ldap_port="$(printf '%s' "${LDAP_URL}" | sed -nE 's#^ldaps?://[^:/]+:([0-9]+).*#\1#p')"
  [[ -z "${ldap_port}" ]] && { [[ "${LDAP_URL}" == ldaps* ]] && ldap_port=636 || ldap_port=389; }
  if [[ -z "${LDAP_URL:-}" ]]; then
    hc_warn "$(t "AD nije podešen — prijava lokalnim admin nalogom (Opcija 4) → Opcija 1" "AD not configured — sign in with the local admin (Option 4) → Option 1")"
  elif [[ ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    hc_warn "$(t "AD lozinka servisnog naloga nije uneta — prijava lokalnim admin nalogom → Opcija 1" "AD service account password not set — local admin sign-in → Option 1")"
  elif tcp_check "${LDAP_TLS_SERVER_NAME}" "${ldap_port}"; then
    hc_ok "AD ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  else
    hc_fail "$(t "AD nedostupan:" "AD unreachable:") ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  fi
  if [[ -z "${SMTP_HOST:-}" ]]; then
    hc_warn "$(t "SMTP nije podešen (preskočeno) — email se ne šalje → Opcija 1" "SMTP not configured (skipped) — no email is sent → Option 1")"
  elif tcp_check "${SMTP_HOST}" "${SMTP_PORT}"; then
    hc_ok "SMTP ${SMTP_HOST}:${SMTP_PORT}"
  else
    hc_fail "$(t "SMTP nedostupan:" "SMTP unreachable:") ${SMTP_HOST}:${SMTP_PORT}"
  fi

  section "NetBox (${NETBOX_MODE:-local})"
  local nb_tok nb_auth nb_body nb_k=()
  nb_tok="$(cat "${SECRETS_DIR}/netbox_ro_token" 2>/dev/null || true)"
  if [[ "${NETBOX_MODE:-local}" == "external" ]]; then
    [[ "${NETBOX_VERIFY_SSL}" == "false" ]] && nb_k=(-k)
    if [[ -z "${nb_tok}" || "${nb_tok}" == PENDING* ]]; then
      hc_warn "$(t "NetBox token još nije unet → Opcija 4" "NetBox token not set yet → Option 4")"
    else
      [[ "${nb_tok}" == nbt_* ]] && nb_auth="Bearer ${nb_tok}" || nb_auth="Token ${nb_tok}"
      nb_body="$(curl -fsS --max-time 10 "${nb_k[@]}" -H "Authorization: ${nb_auth}" -H 'Accept: application/json' \
        "${NETBOX_URL}/api/status/" 2>/dev/null || true)"
      if grep -q '"netbox-version"' <<< "${nb_body}"; then
        hc_ok "$(t "Spoljni NetBox radi, verzija" "External NetBox works, version") $(grep -oE '"netbox-version"[[:space:]]*:[[:space:]]*"[^"]+"' <<< "${nb_body}" | cut -d'"' -f4)"
      else
        hc_fail "$(t "Spoljni NetBox ne odgovara ili token ne radi:" "External NetBox unreachable or token invalid:") ${NETBOX_URL}"
      fi
    fi
  else
    if [[ -z "${nb_tok}" || "${nb_tok}" == PENDING* ]]; then
      hc_warn "$(t "NetBox token za HolmesGPT još nije unet → Opcija 4" "NetBox token for HolmesGPT not set yet → Option 4")"
    else
      hc_ok "$(t "NetBox token je unet" "NetBox token is set")"
    fi
  fi

  section "$(t "Konfiguracija" "Configuration")"
  local dir_perm writable
  dir_perm="$(stat -c '%a' "${SECRETS_DIR}" 2>/dev/null || echo '?')"
  writable="$(find "${SECRETS_DIR}" -maxdepth 1 -type f -perm /022 2>/dev/null | wc -l)"
  if [[ "${dir_perm}" == "700" && "${writable}" -eq 0 ]]; then
    hc_ok "secrets/: chmod 700 ($(t "dostupno samo root-u" "root only"))"
  else
    hc_fail "secrets/: chmod ${dir_perm} $(t "— popravka: chmod 700 secrets && chmod 644 secrets/*" "— fix: chmod 700 secrets && chmod 644 secrets/*")"
  fi

  if [[ "${HC_FAIL}" -eq 0 ]]; then
    box "${GUM_OKC}" "${S_OK} $(t "Sve provere su prošle." "All checks passed.")"
  else
    box "${GUM_ERRC}" \
      "${S_ERR} $(t "Neuspešnih provera:" "Failed checks:") ${HC_FAIL}" \
      "" \
      "$(t "Logovi servisa:" "Service logs:") docker compose logs --tail 100 <$(t "servis" "service")>" \
      "$(t "Rešavanje problema: README.md, odeljak 10" "Troubleshooting: README.md, section 10")"
  fi
}

# =============================================================================
#  OPCIJA 4 — Posle instalacije
# =============================================================================
option_post_install() {
  title "$(t "Opcija 4: Podešavanja posle instalacije" "Option 4: Post-install settings")"
  load_env

  if [[ -z "${LDAP_URL:-}" || ! -s "${SECRETS_DIR}/ldap_bind_password" ]]; then
    section "$(t "Lokalni admin nalog (AD još nije povezan)" "Local admin account (AD not connected yet)")"
    if confirm "$(t "Prikazati lozinku lokalnog admin naloga?" "Show the local admin password?")" yes; then
      box "${GUM_WARNC}" \
        "$(t "korisnik:" "user:")  ${HYDRA_ADMIN_USER:-admin}" \
        "$(t "lozinka:" "password:") $(cat "${SECRETS_DIR}/authelia_local_admin_password")" \
        "$(t "Obrišite ekran posle kopiranja (clear). Kada povežete AD (Opcija 1), ovaj nalog se više ne koristi." \
             "Clear the screen after copying. Once AD is connected (Option 1), this account is no longer used.")"
    fi
  fi

  section "$(t "A) NetBox read-only token za HolmesGPT" "A) NetBox read-only token for HolmesGPT")"
  box "${GUM_ACCENT}" \
    "$(t "U NetBox-u" "In NetBox"): ${NETBOX_WEB_URL:-https://netbox.${HYDRA_DOMAIN}}" \
    "" \
    "1. Admin → Users → Add: 'hydra-holmes' ($(t "bez admin prava" "no admin rights"))" \
    "2. Admin → Permissions → Add: 'hydra-readonly'" \
    "   Actions = $(t "SAMO" "ONLY") 'Can view'; Object types = DCIM, IPAM, Circuits, Virtualization" \
    "   Users = hydra-holmes" \
    "3. Admin → API Tokens → Add: hydra-holmes, 'Write enabled' $(t "ISKLJUČENO" "OFF")" \
    "4. $(t "Kopirajte token" "Copy the token"): v2 = nbt_<key>.<token> (NetBox 4.5+)" \
    "   $(t "ili v1 = 40 heks. znakova (stariji NetBox)" "or v1 = 40 hex chars (older NetBox)")"
  if confirm "$(t "Uneti NetBox token sada?" "Enter the NetBox token now?")" yes; then
    local tok
    while true; do
      ask_password tok "NetBox token (nbt_<key>.<token> $(t "ili" "or") 40 hex)"
      [[ "${tok}" =~ ^nbt_[A-Za-z0-9]+\.[A-Za-z0-9]+$ || "${tok}" =~ ^[0-9a-fA-F]{40}$ ]] && break
      warn "$(t "Očekuje se v2 token (nbt_<key>.<token>) ili v1 token (40 heks. znakova)" "Expected a v2 token (nbt_<key>.<token>) or a v1 token (40 hex chars)")"
    done
    write_secret netbox_ro_token "${tok}"
    unset tok
    run_step "$(t "Restartujem HolmesGPT sa novim tokenom" "Restarting HolmesGPT with the new token")" \
      docker compose --env-file "${ENV_FILE}" up -d --force-recreate --no-deps holmes
  fi

  section "$(t "B) Povezivanje Zabbix-a sa Keep-om (webhook)" "B) Connecting Zabbix to Keep (webhook)")"
  box "${GUM_ACCENT}" \
    "Zabbix: Alerts → Media types → Create media type" \
    "" \
    "  Name:    Hydra Keep" \
    "  Type:    Webhook" \
    "  Script:  config/zabbix/keep-webhook-mediatype.js" \
    "  $(t "Parametri: zaglavlje .js fajla. Najvažniji:" "Parameters: see the .js header. Key ones:")" \
    "    keepApiUrl = https://keep-api.${HYDRA_DOMAIN}/alerts/event/zabbix" \
    "    keepApiKey = $(t "(prikazuje se ispod na zahtev)" "(shown below on request)")" \
    "" \
    "$(t "Users: korisnik 'hydra-keep' sa medijem 'Hydra Keep'" "Users: user 'hydra-keep' with media 'Hydra Keep'")" \
    "$(t "Actions → Trigger actions: problem I oporavak → hydra-keep" "Actions → Trigger actions: problem AND recovery → hydra-keep")" \
    "$(t "Zabbix mora da veruje Hydra CA: certs/ca/hydra-ca.crt" "Zabbix must trust the Hydra CA: certs/ca/hydra-ca.crt")"
  if confirm "$(t "Prikazati keepApiKey na ekranu?" "Show keepApiKey on screen?")"; then
    box "${GUM_WARNC}" "keepApiKey = $(cat "${SECRETS_DIR}/keep_zabbix_api_key")" \
      "$(t "Ne delite ovaj ključ; obrišite ekran posle kopiranja (clear)." "Do not share this key; clear the screen after copying.")"
  fi

  if [[ ",${HYDRA_MODULES:-}," == *",rundeck,"* ]]; then
    section "$(t "C) Rundeck" "C) Rundeck")"
    box "${GUM_ACCENT}" \
      "https://rundeck.${HYDRA_DOMAIN}  ($(t "prijava preko AD-a" "AD sign-in"))" \
      "" \
      "${LDAP_ADMINS_GROUP}: $(t "pravi projekte i job-ove (runbook-ove)" "creates projects and jobs (runbooks)")" \
      "${LDAP_USERS_GROUP}: $(t "vidi i pokreće postojeće job-ove; bez ad-hoc komandi" "views and runs existing jobs; no ad-hoc commands")" \
      "$(t "Svako pokretanje se beleži: ko, kada, sa kojim parametrima." "Every run is logged: who, when, with which parameters.")"
  fi
  if [[ ",${HYDRA_MODULES:-}," == *",stackstorm,"* ]]; then
    section "$(t "D) StackStorm" "D) StackStorm")"
    box "${GUM_ACCENT}" \
      "https://st2.${HYDRA_DOMAIN}  ($(t "samo" "only") ${LDAP_ADMINS_GROUP})" \
      "$(t "Druga prijava (StackStorm):" "Second sign-in (StackStorm):") st2admin" \
      "CLI: docker compose exec st2actionrunner st2 --help"
    if confirm "$(t "Prikazati lozinku za st2admin?" "Show the st2admin password?")"; then
      box "${GUM_WARNC}" "st2admin = $(cat "${SECRETS_DIR}/st2_admin_password")" \
        "$(t "Obrišite ekran posle kopiranja (clear)." "Clear the screen after copying.")"
    fi
  fi
}

# =============================================================================
#  MENI
# =============================================================================
choose_language() {
  # Installer is in English (the t "sr" "en" helper is kept; HYDRA_LANG=sr switches back)
  LANG_UI="${HYDRA_LANG:-en}"
}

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
      "$(t "Air-gapped AIOps za L2/L3 — AI samo čita, inženjer odlučuje." "Air-gapped AIOps for L2/L3 — AI only reads, engineers decide.")"
  else
    printf '%s%s%s\n' "${C_BLD}" "${logo}" "${C_RST}"
  fi
}

# Status u zaglavlju menija (šta je već urađeno)
menu_status() {
  local s_bundle s_env s_run
  [[ -f "${BUNDLE_FILE}" ]] && s_bundle="${S_OK}" || s_bundle="${S_DOT}"
  [[ -f "${ENV_FILE}" ]] && s_env="${S_OK}" || s_env="${S_DOT}"
  if [[ -f "${ENV_FILE}" ]] && docker compose --env-file "${ENV_FILE}" ps -q 2>/dev/null | grep -q .; then
    s_run="${S_OK}"; else s_run="${S_DOT}"; fi
  hint "${s_env} $(t "podešeno (.env)" "configured (.env)")   ${s_run} $(t "kontejneri rade" "containers running")   ${s_bundle} $(t "offline paket" "offline bundle")"
}

show_menu() {
  local __choice_var="$1"
  printf '\n'
  menu_status
  choose "${__choice_var}" "$(t "Izaberite korak" "Choose a step")" "${MENU_DEFAULT:-1}" \
    "1  $(t "Instalacija — vođena podešavanja, slike, pokretanje" "Install — guided settings, images, start")|1" \
    "2  $(t "Offline paket — slike i modeli za rad bez interneta / drugu mašinu" "Offline bundle — images and models for offline use / another machine")|2" \
    "3  $(t "Provera zdravlja — kontejneri, AI, Storage, Zabbix, AD, NetBox" "Health check — containers, AI, Storage, Zabbix, AD, NetBox")|3" \
    "4  $(t "Posle instalacije — NetBox token i Zabbix webhook" "Post-install — NetBox token and Zabbix webhook")|4" \
    "5  $(t "Ažuriranje — git pull i primena izmena, bez pitanja (lozinke ostaju)" "Update — git pull and apply changes, no questions (passwords kept)")|5" \
    "0  $(t "Izlaz" "Exit")|0"
}

run_option() {
  case "$1" in
    1) option_install ;;
    2) option_online_staging ;;
    3) option_healthcheck ;;
    4) option_post_install ;;
    5|update) option_update ;;
    0) exit 0 ;;
    *) die "$(t "Nepoznata opcija" "Unknown option"): $1" ;;
  esac
}

main() {
  ui_init
  # Direktno pokretanje opcije: sudo ./install.sh 3   (bez menija i izbora jezika)
  if [[ "${1:-}" =~ ^[0-5]$ || "${1:-}" == "update" ]]; then
    run_option "$1"
    return 0
  fi
  choose_language
  show_banner
  local choice
  while true; do
    # Predlog sledećeg koraka u meniju
    if [[ ! -f "${ENV_FILE}" ]]; then MENU_DEFAULT=1
    else MENU_DEFAULT=3; fi
    show_menu choice
    [[ "${choice}" == "0" ]] && exit 0
    # Korak se izvršava u podljusci: greška (die/Esc) vraća u meni umesto izlaza.
    # set +e/-e oko podljuske je potreban da bi "set -e" UNUTAR koraka i dalje važio
    # ("|| rc=$?" bi isključio set -e u koraku). ERR zamka važi samo unutar koraka,
    # da prekid koraka (die) ne bi bio prijavljen kao "neočekivana greška".
    local rc
    set +e
    trap - ERR
    ( trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR; set -e; run_option "${choice}" )
    rc=$?
    trap 'on_err "${LINENO}" "${BASH_COMMAND}"' ERR
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      warn "$(t "Korak nije završen (vidi poruke iznad)." "Step did not finish (see messages above).")"
    fi
  done
}

main "$@"
