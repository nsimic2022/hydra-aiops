#!/usr/bin/env bash
# =============================================================================
#  HYDRA AIOps — instalaciona skripta za Hydra server
# =============================================================================
#
#  Opcije:
#    1) Online priprema   — preuzima sve Docker slike, pravi Superset sliku sa
#                           ClickHouse drajverom i pakuje sve u
#                           offline-bundle/hydra-aiops-images.tar.gz
#    2) Instalacija       — (radi i bez interneta) učitava slike iz paketa,
#                           generiše tajne (32 bajta entropije; secrets/ chmod 700),
#                           pravi .env, sertifikate i konfiguracije, pa
#                           pokreće "docker compose up -d"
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
  C_RED=$'\e[31m'; C_GRN=$'\e[32m'; C_YLW=$'\e[33m'; C_BLU=$'\e[34m'
  C_BLD=$'\e[1m'; C_RST=$'\e[0m'
else
  C_RED=""; C_GRN=""; C_YLW=""; C_BLU=""; C_BLD=""; C_RST=""
fi

LANG_UI="sr"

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
GUM_ACCENT="212"   # roze — naslovi, kursor
GUM_MUTED="245"    # sivo — pomoćni tekst
GUM_OKC="42"       # zeleno
GUM_WARNC="214"    # narandžasto
GUM_ERRC="196"     # crveno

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
      printf 'gum nije dostupan (offline?) — tekstualni režim. / gum unavailable — text mode.\n'
    fi
  fi
  # Zajedničke boje za sve gum komponente
  export GUM_INPUT_CURSOR_FOREGROUND="${GUM_ACCENT}" GUM_INPUT_PROMPT_FOREGROUND="${GUM_ACCENT}"
  export GUM_INPUT_HEADER_FOREGROUND="${GUM_ACCENT}" GUM_CHOOSE_HEADER_FOREGROUND="${GUM_ACCENT}"
  export GUM_CHOOSE_CURSOR_FOREGROUND="${GUM_ACCENT}" GUM_CHOOSE_SELECTED_FOREGROUND="${GUM_ACCENT}"
  export GUM_SPIN_SPINNER_FOREGROUND="${GUM_ACCENT}"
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
info()  { _line "${GUM_ACCENT}" "${C_BLU}" "•" "$*"; }
ok()    { _line "${GUM_OKC}"    "${C_GRN}" "✔" "$*"; }
warn()  { _line "${GUM_WARNC}"  "${C_YLW}" "!" "$*" >&2; }
err()   { _line "${GUM_ERRC}"   "${C_RED}" "✘" "$*" >&2; }
die()   { err "$*"; exit 1; }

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
    "${GUM}" style --foreground "${GUM_ACCENT}" --bold "▌ $*"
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

trap 'err "$(t "Neočekivana greška u liniji" "Unexpected error at line") ${LINENO}: ${BASH_COMMAND}"' ERR

# -----------------------------------------------------------------------------
# Unos
# -----------------------------------------------------------------------------

# ask VAR "pitanje" "podrazumevano" [regex za proveru] ["pomoćni tekst"]
ask() {
  local __var="$1" __prompt="$2" __default="${3:-}" __regex="${4:-}" __hint="${5:-}" __answer __rc
  while true; do
    if [[ -n "${GUM}" ]]; then
      __rc=0
      __answer="$("${GUM}" input --header "${__prompt}" --value "${__default}" \
                   --placeholder "${__hint:-…}" --char-limit 0 --width 90)" || __rc=$?
      [[ "${__rc}" -eq 0 ]] || ui_abort
      __answer="${__answer:-${__default}}"
      printf '  %s %s\n' "$("${GUM}" style --foreground "${GUM_MUTED}" "${__prompt}:")" "${__answer}"
    else
      [[ -n "${__hint}" ]] && printf '  (%s)\n' "${__hint}"
      if [[ -n "${__default}" ]]; then
        read -r -p "  ${__prompt} [${__default}]: " __answer || ui_abort
        __answer="${__answer:-${__default}}"
      else
        read -r -p "  ${__prompt}: " __answer || ui_abort
      fi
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
  local hintyn="[d/N]"; [[ "${default}" == "yes" ]] && hintyn="[D/n]"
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
    if "${GUM}" spin --spinner dot --title " ${step_title}" --show-error -- "${cmd[@]}"; then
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
  [[ -f "${ENV_FILE}" ]] || die "$(t ".env ne postoji — prvo pokrenite Opciju 2." ".env not found — run Option 2 first.")"
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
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

# Lista slika: osnovne iz versions.env + slike izabranih modula
list_images() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  grep -E '^[A-Z_]+_IMAGE=' "${VERSIONS_FILE}" | grep -vE '^(ST2_|RUNDECK_)' | cut -d= -f2-
  if has_module stackstorm; then
    local svc
    for svc in "${ST2_SERVICES[@]}"; do printf '%s%s:%s\n' "${ST2_IMAGE_PREFIX}" "${svc}" "${ST2_VERSION}"; done
    printf '%s\n' "${ST2_MONGO_IMAGE}" "${ST2_RABBITMQ_IMAGE}"
  fi
  if has_module rundeck; then
    printf '%s\n' "${RUNDECK_IMAGE}"
  fi
}

# Izbor opcionih modula (koristi se u Opciji 1 i Opciji 2)
choose_modules() {
  local selected=() cur
  cur="$(current_modules)"
  section "$(t "Automatizacija (opciono)" "Automation (optional)")"
  hint "$(t "Hydra radi i bez ovoga. Moduli se uvek mogu dodati kasnije (Opcija 1 → Opcija 2)." \
            "Hydra works without these. Modules can be added later (Option 1 → Option 2).")"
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

# =============================================================================
#  OPCIJA 1 — Online priprema: preuzimanje slika i pravljenje offline paketa
# =============================================================================
option_online_staging() {
  title "$(t "Opcija 1: Online priprema offline paketa" "Option 1: Online staging of the offline bundle")"
  check_prerequisites

  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  mkdir -p "${BUNDLE_DIR}"

  choose_modules
  printf '%s\n' "${HYDRA_MODULES}" > "${BUNDLE_DIR}/modules.txt"

  section "$(t "Docker slike" "Docker images")"
  local img
  while read -r img; do
    [[ "${img}" == "${SUPERSET_IMAGE}" ]] && continue   # lokalna slika, gradi se ispod
    run_step "docker pull ${img}" docker pull --quiet "${img}" \
      || die "$(t "Preuzimanje nije uspelo — proverite ime/verziju u versions.env i internet." \
                  "Pull failed — check name/version in versions.env and internet access.")"
  done < <(list_images)

  run_step "$(t "Gradim Superset sliku sa ClickHouse drajverom" "Building Superset image with ClickHouse driver")" \
    docker build --quiet \
      --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
      -t "${SUPERSET_IMAGE}" \
      "${SCRIPT_DIR}/config/superset" \
    || die "$(t "Izgradnja Superset slike nije uspela." "Superset image build failed.")"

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
    "" \
    "$(t "Za prenos na drugu mašinu kopirajte CEO folder hydra-aiops/" "To move to another machine copy the WHOLE hydra-aiops/ folder")" \
    "$(t "(zajedno sa offline-bundle/ i tools/)." "(including offline-bundle/ and tools/).")" \
    "" \
    "$(t "Sledeće: Opcija 2 — Instalacija" "Next: Option 2 — Install")"
}

# Učitava slike iz offline paketa ako neka nedostaje
load_offline_bundle_if_needed() {
  # shellcheck disable=SC1090
  source "${VERSIONS_FILE}"
  local missing=0 img
  while read -r img; do
    [[ "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue
    docker image inspect "${img}" >/dev/null 2>&1 || { missing=1; break; }
  done < <(list_images)

  if [[ "${missing}" -eq 0 ]]; then
    ok "$(t "Sve Docker slike su već učitane." "All Docker images are already loaded.")"
    return 0
  fi

  if [[ -f "${BUNDLE_FILE}" ]]; then
    if [[ -f "${BUNDLE_DIR}/modules.txt" ]]; then
      local m
      for m in ${HYDRA_MODULES//,/ }; do
        grep -qw "${m}" "${BUNDLE_DIR}/modules.txt" \
          || warn "$(t "Modul" "Module") ${m} $(t "nije u offline paketu — ponovite Opciju 1 dok ste online." "is not in the offline bundle — rerun Option 1 while online.")"
      done
    fi
    if [[ -f "${BUNDLE_FILE}.sha256" ]]; then
      run_step "$(t "Proveravam integritet paketa (sha256)" "Verifying bundle integrity (sha256)")" \
        bash -c 'cd "$1" && sha256sum -c --status "$2.sha256"' _ "${BUNDLE_DIR}" "$(basename "${BUNDLE_FILE}")" \
        || die "$(t "Paket je oštećen (sha256 se ne slaže)." "Bundle is corrupted (sha256 mismatch).")"
    fi
    run_step "$(t "Učitavam slike iz offline paketa (nekoliko minuta)" "Loading images from the offline bundle (a few minutes)")" \
      bash -c 'gunzip -c "$1" | docker load' _ "${BUNDLE_FILE}" \
      || die "$(t "Učitavanje slika nije uspelo." "Loading images failed.")"
    # Provera da su posle učitavanja zaista sve potrebne slike tu
    while read -r img; do
      [[ "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue
      docker image inspect "${img}" >/dev/null 2>&1 \
        || die "$(t "U paketu nedostaje slika:" "Image missing from the bundle:") ${img} — $(t "ponovite Opciju 1 (online)." "rerun Option 1 (online).")"
    done < <(list_images)
  else
    warn "$(t "Offline paket ne postoji, a neke slike nedostaju." "Offline bundle missing and some images are not present.")"
    if confirm "$(t "Preuzeti slike sa interneta sada (Opcija 1)?" "Pull images from the internet now (Option 1)?")"; then
      option_online_staging
    else
      die "$(t "Bez slika instalacija ne može da se nastavi." "Cannot continue without images.")"
    fi
  fi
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

collect_configuration() {
  title "$(t "Podešavanja okruženja (.env)" "Environment settings (.env)")"
  hint "$(t "Enter = prihvati ponuđenu vrednost · Esc/Ctrl+C = prekid" "Enter = accept the suggested value · Esc/Ctrl+C = abort")"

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

  section "$(t "AI server (vLLM)" "AI server (vLLM)")"
  local ai_ip ai_port
  ai_ip="$(env_get AI_LLM_BASE_URL "" | sed -E 's#^https?://([^:/]+).*#\1#')"
  ai_port="$(env_get AI_LLM_BASE_URL "" | sed -nE 's#^https?://[^:/]+:([0-9]+).*#\1#p')"
  ask AI_IP "$(t "IP adresa AI servera" "AI server IP address")" "${ai_ip}" "${re_ip}"
  ask AI_PORT "$(t "vLLM port" "vLLM port")" "${ai_port:-8000}" "${re_port}"
  AI_LLM_BASE_URL="http://${AI_IP}:${AI_PORT}/v1"
  # Pokušaj automatskog otkrivanja imena modela
  local detected_model=""
  detected_model="$(curl -fsS --max-time 5 "${AI_LLM_BASE_URL}/models" 2>/dev/null \
    | grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]+"' | head -n 1 | sed -E 's/.*"([^"]+)"$/\1/' || true)"
  if [[ -n "${detected_model}" ]]; then
    ok "$(t "AI server odgovara, model:" "AI server responds, model:") ${detected_model}"
  else
    warn "$(t "AI server trenutno ne odgovara na" "AI server does not respond at") ${AI_LLM_BASE_URL}/models — $(t "unesite ime modela ručno" "enter the model name manually")"
  fi
  ask AI_LLM_MODEL "$(t "Ime modela (kako ga vraća /v1/models)" "Model name (as returned by /v1/models)")" \
    "$(env_get AI_LLM_MODEL "${detected_model:-Qwen/Qwen3.6-35B-A3B}")"
  ask AI_MAX_CONTEXT "$(t "Maks. kontekst u tokenima (<= --max-model-len)" "Max context tokens (<= --max-model-len)")" "$(env_get AI_MAX_CONTEXT 131072)" '^[0-9]+$'

  section "$(t "Storage server (ClickHouse)" "Storage server (ClickHouse)")"
  ask CLICKHOUSE_HOST "$(t "IP adresa Storage servera" "Storage server IP address")" "$(env_get CLICKHOUSE_HOST)" "${re_ip}"
  ask CLICKHOUSE_HTTP_PORT "$(t "ClickHouse HTTP port" "ClickHouse HTTP port")" "$(env_get CLICKHOUSE_HTTP_PORT 8123)" "${re_port}"

  section "Zabbix 7.0"
  ask ZABBIX_WEB_URL "$(t "Web adresa Zabbix-a (npr. https://zabbix.firma.lan)" "Zabbix web URL (e.g. https://zabbix.firma.lan)")" "$(env_get ZABBIX_WEB_URL)" "${re_url}"
  ZABBIX_WEB_URL="${ZABBIX_WEB_URL%/}"
  ask ZABBIX_API_URL "$(t "Puna adresa Zabbix API-ja" "Full Zabbix API URL")" "$(env_get ZABBIX_API_URL "${ZABBIX_WEB_URL}/api_jsonrpc.php")" "${re_url}"
  ZABBIX_ORIGIN="$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
  ZABBIX_API_PATH="/$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^https?://[^/]+/?##')"
  choose ZABBIX_VERIFY_SSL "$(t "Provera Zabbix TLS sertifikata" "Zabbix TLS certificate verification")" "$(env_get ZABBIX_VERIFY_SSL true)" \
    "$(t "Da — proveravaj (preporučeno; CA stavite u certs/trusted/)" "Yes — verify (recommended; put the CA into certs/trusted/)")|true" \
    "$(t "Ne — samopotpisan sertifikat" "No — self-signed certificate")|false"
  ask ZABBIX_SOURCE_CIDRS "$(t "IP/CIDR sa kojih Zabbix šalje webhook (zarezom odvojeno)" "IP/CIDR the Zabbix webhook comes from (comma separated)")" \
    "$(env_get ZABBIX_SOURCE_CIDRS)" '^[0-9./,:a-fA-F ]+$'
  ZABBIX_SOURCE_CIDRS="${ZABBIX_SOURCE_CIDRS// /}"

  section "$(t "Email (SMTP)" "Email (SMTP)")"
  ask SMTP_HOST "$(t "SMTP server" "SMTP server")" "$(env_get SMTP_HOST)" "${re_domain}"
  ask SMTP_PORT "$(t "SMTP port" "SMTP port")" "$(env_get SMTP_PORT 587)" "${re_port}"
  choose SMTP_ENCRYPTION "$(t "SMTP enkripcija" "SMTP encryption")" "$(env_get SMTP_ENCRYPTION TLS)" \
    "STARTTLS (port 587)|TLS" \
    "SSL/TLS (port 465)|SSL" \
    "$(t "Bez enkripcije (port 25, samo interni relay)" "None (port 25, internal relay only)")|None"
  ask SMTP_USER "$(t "SMTP korisnik (prazno = bez prijave)" "SMTP user (empty = no auth)")" "$(env_get SMTP_USER "")"
  ask MAIL_FROM "$(t "Pošiljalac (From)" "Sender (From)")" "$(env_get MAIL_FROM "hydra-aiops@${HYDRA_DOMAIN#*.}")" '^[^@[:space:]]+@[^@[:space:]]+$'
  ask MAIL_TO "$(t "Primaoci AI izveštaja (zarezom odvojeni)" "AI report recipients (comma separated)")" "$(env_get MAIL_TO)" '^[^[:space:]]+@[^[:space:]]+$'
  MAIL_TO="${MAIL_TO// /}"

  section "Active Directory"
  ask LDAP_URL "$(t "LDAPS adresa domain controller-a" "Domain controller LDAPS URL")" "$(env_get LDAP_URL "ldaps://dc01.${HYDRA_DOMAIN#*.}:636")" '^ldaps?://.+$'
  LDAP_TLS_SERVER_NAME="$(printf '%s' "${LDAP_URL}" | sed -E 's#^ldaps?://([^:/]+).*#\1#')"
  choose LDAP_TLS_SKIP_VERIFY "$(t "Provera sertifikata domain controller-a" "Domain controller certificate verification")" "$(env_get LDAP_TLS_SKIP_VERIFY false)" \
    "$(t "Proveravaj (preporučeno; CA stavite u certs/trusted/)" "Verify (recommended; put the CA into certs/trusted/)")|false" \
    "$(t "Ne proveravaj (samo za test)" "Do not verify (testing only)")|true"
  ask LDAP_BASE_DN "Base DN (DC=firma,DC=lan)" "$(env_get LDAP_BASE_DN)" '^.+=.+$'
  ask LDAP_BIND_USER "$(t "DN servisnog naloga za čitanje AD-a" "Service account DN for AD reads")" "$(env_get LDAP_BIND_USER "CN=svc-hydra,OU=Service Accounts,${LDAP_BASE_DN}")" '^.+=.+$'
  ask LDAP_USERS_GROUP "$(t "AD grupa korisnika (L2/L3)" "AD users group (L2/L3)")" "$(env_get LDAP_USERS_GROUP Hydra-Users)"
  ask LDAP_ADMINS_GROUP "$(t "AD grupa administratora" "AD admins group")" "$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  ask HYDRA_ADMIN_USER "$(t "AD korisničko ime prvog administratora (sAMAccountName)" "AD username of the first admin (sAMAccountName)")" "$(env_get HYDRA_ADMIN_USER)" '^[A-Za-z0-9._-]+$'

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
    ask PG_HOST "$(t "IP adresa DB servera" "DB server IP address")" "$(env_get PG_HOST)" "${re_ip}"
    ask PG_PORT "$(t "PostgreSQL port" "PostgreSQL port")" "$(env_get PG_PORT 5432)" "${re_port}"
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
                        "URL of the existing NetBox (e.g. https://netbox.firma.lan)")" "${nb_url_default}" "${re_url}"
    NETBOX_URL="${NETBOX_URL%/}"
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
  COMPOSE_PROFILES="$(IFS=,; printf '%s' "${profiles[*]}")"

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
}

collect_manual_secrets() {
  title "$(t "Lozinke i tokeni (čuvaju se samo u secrets/)" "Passwords and tokens (stored only in secrets/)")"
  ask_secret zabbix_api_token "$(t "Zabbix API token (korisnik sa *.get dozvolama)" "Zabbix API token (user with *.get permissions)")"
  ask_secret ldap_bind_password "$(t "Lozinka AD servisnog naloga" "AD service account password")"
  if [[ -n "${SMTP_USER}" ]]; then
    ask_secret smtp_password "$(t "SMTP lozinka" "SMTP password")"
  fi
  ask_secret llm_api_key "$(t "vLLM API ključ (Enter ako ga nema)" "vLLM API key (Enter if none)")" 1
}

# Tabela svih podešavanja pre upisa; vraća 0 = sačuvaj, 1 = izmeni
review_configuration() {
  title "$(t "Pregled podešavanja" "Settings review")"
  local rows=(
    "$(t "Bazni domen" "Base domain")|${HYDRA_DOMAIN}"
    "$(t "IP Hydra servera" "Hydra server IP")|${HYDRA_SERVER_IP}"
    "$(t "AI server" "AI server")|${AI_LLM_BASE_URL}"
    "$(t "Model" "Model")|${AI_LLM_MODEL} (ctx ${AI_MAX_CONTEXT})"
    "$(t "Storage server" "Storage server")|${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}"
    "Zabbix API|${ZABBIX_API_URL}"
    "$(t "Zabbix webhook sa" "Zabbix webhook from")|${ZABBIX_SOURCE_CIDRS}"
    "SMTP|${SMTP_HOST}:${SMTP_PORT} (${SMTP_ENCRYPTION})"
    "$(t "Email primaoci" "Email recipients")|${MAIL_TO}"
    "Active Directory|${LDAP_URL}"
    "Base DN|${LDAP_BASE_DN}"
    "$(t "AD grupe" "AD groups")|${LDAP_USERS_GROUP}, ${LDAP_ADMINS_GROUP}"
    "$(t "Prvi admin" "First admin")|${HYDRA_ADMIN_USER}"
    "PostgreSQL|$([[ "${PG_LOCAL}" == "true" ]] && t "kontejner" "container" || printf '%s:%s' "${PG_HOST}" "${PG_PORT}")"
    "NetBox|$([[ "${NETBOX_MODE}" == "local" ]] && t "kontejner" "container" || printf '%s' "${NETBOX_URL}")"
    "Kubernetes|$([[ "${K8S_ENABLED}" == "true" ]] && t "da (read-only)" "yes (read-only)" || t "ne" "no")"
    "$(t "Automatizacija" "Automation")|${HYDRA_MODULES:-$(t "nema" "none")}"
  )
  if [[ -n "${GUM}" ]]; then
    printf '%s\n' "${rows[@]}" | "${GUM}" table --print --separator "|" --border rounded \
      --border.foreground "${GUM_ACCENT}" --columns "$(t "Podešavanje" "Setting"),$(t "Vrednost" "Value")"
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
  (
    umask 077
    cat > "${ENV_FILE}" <<EOF
# =============================================================================
#  Hydra AIOps — .env (generisao install.sh $(date '+%Y-%m-%d %H:%M'))
#  OVDE NEMA LOZINKI — sve tajne su u secrets/ (Docker Secrets).
# =============================================================================
COMPOSE_PROJECT_NAME=hydra-aiops
TZ=${TZ}
HYDRA_DOMAIN=${HYDRA_DOMAIN}
HYDRA_SERVER_IP=${HYDRA_SERVER_IP}

# AI server
AI_LLM_BASE_URL=${AI_LLM_BASE_URL}
AI_LLM_MODEL=${AI_LLM_MODEL}
AI_MAX_CONTEXT=${AI_MAX_CONTEXT}
AI_MAX_OUTPUT=16384

# Storage server
CLICKHOUSE_HOST=${CLICKHOUSE_HOST}
CLICKHOUSE_HTTP_PORT=${CLICKHOUSE_HTTP_PORT}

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

# Active Directory
LDAP_URL=${LDAP_URL}
LDAP_TLS_SERVER_NAME=${LDAP_TLS_SERVER_NAME}
LDAP_TLS_SKIP_VERIFY=${LDAP_TLS_SKIP_VERIFY}
LDAP_BASE_DN=${LDAP_BASE_DN}
LDAP_BIND_USER=${LDAP_BIND_USER}
LDAP_USERS_GROUP=${LDAP_USERS_GROUP}
LDAP_ADMINS_GROUP=${LDAP_ADMINS_GROUP}
HYDRA_ADMIN_USER=${HYDRA_ADMIN_USER}

# NetBox (local = kontejner na Hydra serveru; external = postojeći NetBox)
NETBOX_MODE=${NETBOX_MODE}
NETBOX_URL=${NETBOX_URL}
NETBOX_WEB_URL=${NETBOX_WEB_URL}
NETBOX_VERIFY_SSL=${NETBOX_VERIFY_SSL}

# Opcioni moduli automatizacije: stackstorm, rundeck (prazno = bez njih)
HYDRA_MODULES=${HYDRA_MODULES}

# Profili kontejnera: localdb, localnetbox, stackstorm, rundeck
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

  # --- StackStorm htpasswd: samo heš lozinke (apr1), lozinka ostaje u secrets/ ---
  local st2_hash
  st2_hash="$(openssl passwd -apr1 -stdin < "${SECRETS_DIR}/st2_admin_password")"
  printf 'st2admin:%s\n' "${st2_hash}" > "${RUNTIME_DIR}/stackstorm/htpasswd"
  chmod 644 "${RUNTIME_DIR}/stackstorm/htpasswd"
  ok "runtime/stackstorm/htpasswd"

  # --- Keep workflow-i ---
  local wf
  for wf in "${SCRIPT_DIR}"/config/keep/workflows/*.yaml; do
    sed -e "s|__HYDRA_MAIL_FROM__|$(sed_escape "${MAIL_FROM}")|g" \
        -e "s|__HYDRA_MAIL_TO_YAML__|$(sed_escape "${mail_yaml}")|g" \
        -e "s|__HYDRA_MAIL_TO_CSV__|$(sed_escape "${MAIL_TO}")|g" \
        -e "s|__HYDRA_DOMAIN__|$(sed_escape "${HYDRA_DOMAIN}")|g" \
        -e "s|__HYDRA_ZABBIX_WEB_URL__|$(sed_escape "${ZABBIX_WEB_URL}")|g" \
        -e "s|__HYDRA_AI_MODEL__|$(sed_escape "${AI_LLM_MODEL}")|g" \
        "${wf}" > "${RUNTIME_DIR}/keep/workflows/$(basename "${wf}")"
    chmod 644 "${RUNTIME_DIR}/keep/workflows/$(basename "${wf}")"
    ok "runtime/keep/workflows/$(basename "${wf}")"
  done

  # --- ClickHouse (za Storage server) ---
  (
    umask 077
    sed -e "s|__HYDRA_SERVER_IP__|$(sed_escape "${HYDRA_SERVER_IP}")|g" \
        -e "s|__CH_WRITER_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/ch_writer_password")")|g" \
        -e "s|__CH_RO_PASSWORD__|$(sed_escape "$(cat "${SECRETS_DIR}/ch_ro_password")")|g" \
        "${SCRIPT_DIR}/config/clickhouse/init_schema.sql" > "${OUT_DIR}/clickhouse_init.sql"
  )
  ok "out/clickhouse_init.sql  ($(t "sadrži lozinke — chmod 600" "contains passwords — chmod 600"))"

  # --- PostgreSQL na spoljnom DB serveru ---
  if [[ "${PG_LOCAL}" != "true" ]]; then
    (
      umask 077
      {
        echo "-- Hydra AIOps — pokrenuti na DB serveru kao PostgreSQL superuser:"
        echo "--   psql -U postgres -f postgres_external_init.sql"
        echo "-- U pg_hba.conf dozvoliti SAMO ${HYDRA_SERVER_IP}/32 (scram-sha-256) za ove baze."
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

# Proverava da je ClickHouse pripremljen (nalozi postoje) pre pokretanja
check_clickhouse_ready() {
  local url="http://${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}"
  if ! curl -fsS --max-time 5 "${url}/ping" >/dev/null 2>&1; then
    warn "$(t "Storage server (ClickHouse) nije dostupan na" "Storage server (ClickHouse) not reachable at") ${url}"
    return 1
  fi
  local pw
  pw="$(cat "${SECRETS_DIR}/ch_writer_password")"
  if curl -fsS --max-time 5 -u "hydra_writer:${pw}" "${url}/?query=SELECT%201" >/dev/null 2>&1; then
    ok "$(t "ClickHouse nalog hydra_writer radi." "ClickHouse account hydra_writer works.")"
    return 0
  fi
  warn "$(t "ClickHouse radi, ali nalog hydra_writer još ne postoji ili lozinka nije ista." \
            "ClickHouse is up, but account hydra_writer does not exist yet or the password differs.")"
  return 1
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

option_install() {
  title "$(t "Opcija 2: Instalacija i pokretanje" "Option 2: Install and start")"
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

  title "$(t "Docker slike" "Docker images")"
  load_offline_bundle_if_needed

  title "$(t "Storage server (ClickHouse)" "Storage server (ClickHouse)")"
  if ! check_clickhouse_ready; then
    printf '\n'
    info "$(t "Na Storage serveru pokrenite (kao ClickHouse administrator):" "On the Storage server run (as ClickHouse admin):")"
    printf '    scp %s <storage-server>:/tmp/\n' "${OUT_DIR}/clickhouse_init.sql"
    printf '    clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql\n'
    printf '    shred -u /tmp/clickhouse_init.sql\n\n'
    confirm "$(t "Nastaviti sa pokretanjem (Vector će čuvati logove u baferu dok ClickHouse ne bude spreman)?" \
                 "Continue starting (Vector buffers logs until ClickHouse is ready)?")" || {
      info "$(t "Pokrenite Opciju 2 ponovo kada pripremite ClickHouse." "Rerun Option 2 when ClickHouse is ready.")"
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
    || die "$(t "Pokretanje nije uspelo — pogledajte: docker compose logs" "Start failed — see: docker compose logs")"
  ensure_module_databases

  box "${GUM_OKC}" \
    "$(t "Hydra AIOps je pokrenut 🎉" "Hydra AIOps is running 🎉")" \
    "" \
    "1. $(t "Sačekajte ~3 minuta (prve migracije baza), pa Opcija 3." "Wait ~3 minutes (first DB migrations), then Option 3.")" \
    "2. DNS: portal, auth, keep, keep-api, superset$([[ "${NETBOX_MODE}" == "local" ]] && printf ', netbox')$([[ ",${HYDRA_MODULES}," == *",stackstorm,"* ]] && printf ', st2')$([[ ",${HYDRA_MODULES}," == *",rundeck,"* ]] && printf ', rundeck')" \
    "   .${HYDRA_DOMAIN} → ${HYDRA_SERVER_IP}" \
    "3. $(t "Otvorite" "Open") https://portal.${HYDRA_DOMAIN}" \
    "4. $(t "Opcija 4: NetBox token + Zabbix webhook." "Option 4: NetBox token + Zabbix webhook.")"
}

# =============================================================================
#  OPCIJA 3 — Provera zdravlja
# =============================================================================
HC_FAIL=0
hc_ok()   { printf '  %s✔%s %s\n' "${C_GRN}" "${C_RST}" "$*"; }
hc_fail() { printf '  %s✘%s %s\n' "${C_RED}" "${C_RST}" "$*"; HC_FAIL=$((HC_FAIL + 1)); }
hc_warn() { printf '  %s!%s %s\n' "${C_YLW}" "${C_RST}" "$*"; }

tcp_check() { timeout 5 bash -c "exec 3<>/dev/tcp/$1/$2" >/dev/null 2>&1; }

option_healthcheck() {
  title "$(t "Opcija 3: Provera zdravlja" "Option 3: Health check")"
  load_env
  HC_FAIL=0

  section "$(t "Kontejneri na Hydra serveru" "Containers on the Hydra server")"
  local line name state health
  while IFS=$'\t' read -r name state health; do
    [[ -z "${name}" ]] && continue
    if [[ "${name}" == *superset-init* ]]; then
      [[ "${state}" == "exited" ]] && hc_ok "${name}: $(t "završen" "completed")" || hc_warn "${name}: ${state}"
      continue
    fi
    if [[ "${state}" == "running" && ( -z "${health}" || "${health}" == "healthy" ) ]]; then
      hc_ok "${name}: ${state}${health:+ (${health})}"
    elif [[ "${health}" == "starting" ]]; then
      hc_warn "${name}: $(t "pokreće se" "starting")"
    else
      hc_fail "${name}: ${state}${health:+ (${health})}"
    fi
  done < <(docker compose --env-file "${ENV_FILE}" ps -a --format '{{.Name}}\t{{.State}}\t{{.Health}}' 2>/dev/null)

  section "$(t "AI server (vLLM)" "AI server (vLLM)")"
  local key auth_hdr=()
  key="$(cat "${SECRETS_DIR}/llm_api_key" 2>/dev/null || true)"
  [[ -n "${key}" ]] && auth_hdr=(-H "Authorization: Bearer ${key}")
  local models
  if models="$(curl -fsS --max-time 10 "${auth_hdr[@]}" "${AI_LLM_BASE_URL}/models" 2>/dev/null)"; then
    hc_ok "${AI_LLM_BASE_URL}/models"
    if grep -qF "\"${AI_LLM_MODEL}\"" <<< "${models}"; then
      hc_ok "$(t "Model postoji:" "Model available:") ${AI_LLM_MODEL}"
    else
      hc_fail "$(t "Model NIJE pronađen:" "Model NOT found:") ${AI_LLM_MODEL}"
    fi
    # Test poziva alata — HolmesGPT ne radi bez --enable-auto-tool-choice i --tool-call-parser
    local tool_test
    [[ -n "${GUM}" ]] && hint "$(t "Testiram pozivanje alata na modelu (do 2 min)…" "Testing tool calling on the model (up to 2 min)…")"
    tool_test="$(curl -fsS --max-time 120 "${auth_hdr[@]}" -H 'Content-Type: application/json' \
      "${AI_LLM_BASE_URL}/chat/completions" -d "{
        \"model\": \"${AI_LLM_MODEL}\",
        \"messages\": [{\"role\": \"user\", \"content\": \"Koliko je sati u Beogradu? Pozovi alat.\"}],
        \"tools\": [{\"type\": \"function\", \"function\": {\"name\": \"get_time\", \"description\": \"Vraća trenutno vreme za grad\",
          \"parameters\": {\"type\": \"object\", \"properties\": {\"city\": {\"type\": \"string\"}}, \"required\": [\"city\"]}}}],
        \"tool_choice\": \"auto\", \"max_tokens\": 1024
      }" 2>/dev/null || true)"
    if grep -q '"tool_calls"' <<< "${tool_test}" && grep -q 'get_time' <<< "${tool_test}"; then
      hc_ok "$(t "Pozivanje alata (tool calling) radi" "Tool calling works")"
    else
      hc_fail "$(t "Pozivanje alata NE radi — na AI serveru pokrenite vLLM sa: --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3" \
                    "Tool calling does NOT work — start vLLM with: --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3")"
    fi
  else
    hc_fail "$(t "AI server nedostupan:" "AI server unreachable:") ${AI_LLM_BASE_URL}"
  fi

  section "$(t "Storage server (ClickHouse)" "Storage server (ClickHouse)")"
  local ch="http://${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT}"
  if curl -fsS --max-time 5 "${ch}/ping" >/dev/null 2>&1; then
    hc_ok "${ch}/ping"
    local ro_pw w_pw
    ro_pw="$(cat "${SECRETS_DIR}/ch_ro_password")"
    w_pw="$(cat "${SECRETS_DIR}/ch_writer_password")"
    if curl -fsS --max-time 10 -u "hydra_ro:${ro_pw}" "${ch}/?query=SELECT%20count()%20FROM%20hydra.logs" >/dev/null 2>&1; then
      local cnt
      cnt="$(curl -fsS --max-time 10 -u "hydra_ro:${ro_pw}" "${ch}/?query=SELECT%20count()%20FROM%20hydra.logs%20WHERE%20timestamp%20%3E%20now()%20-%20INTERVAL%201%20HOUR")"
      hc_ok "hydra_ro: $(t "čitanje radi; logova u poslednjih sat vremena:" "read works; logs in the last hour:") ${cnt}"
    else
      hc_fail "hydra_ro: $(t "prijava/čitanje ne radi (pokrenite out/clickhouse_init.sql na Storage serveru)" "login/read failed (run out/clickhouse_init.sql on the Storage server)")"
    fi
    if curl -fsS --max-time 10 -u "hydra_writer:${w_pw}" "${ch}/?query=SELECT%201" >/dev/null 2>&1; then
      hc_ok "hydra_writer: $(t "prijava radi" "login works")"
    else
      hc_fail "hydra_writer: $(t "prijava ne radi" "login failed")"
    fi
  else
    hc_fail "$(t "ClickHouse nedostupan:" "ClickHouse unreachable:") ${ch}"
  fi

  section "Zabbix"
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

  section "$(t "Active Directory i SMTP" "Active Directory and SMTP")"
  local ldap_port
  ldap_port="$(printf '%s' "${LDAP_URL}" | sed -nE 's#^ldaps?://[^:/]+:([0-9]+).*#\1#p')"
  [[ -z "${ldap_port}" ]] && { [[ "${LDAP_URL}" == ldaps* ]] && ldap_port=636 || ldap_port=389; }
  if tcp_check "${LDAP_TLS_SERVER_NAME}" "${ldap_port}"; then
    hc_ok "AD ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  else
    hc_fail "$(t "AD nedostupan:" "AD unreachable:") ${LDAP_TLS_SERVER_NAME}:${ldap_port}"
  fi
  if tcp_check "${SMTP_HOST}" "${SMTP_PORT}"; then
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
    box "${GUM_OKC}" "$(t "✔ Sve provere su prošle." "✔ All checks passed.")"
  else
    box "${GUM_ERRC}" \
      "$(t "✘ Neuspešnih provera:" "✘ Failed checks:") ${HC_FAIL}" \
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
  local l
  choose l "Jezik / Language" "sr" "Srpski|sr" "English|en"
  LANG_UI="${l}"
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
  [[ -f "${BUNDLE_FILE}" ]] && s_bundle="✔" || s_bundle="·"
  [[ -f "${ENV_FILE}" ]] && s_env="✔" || s_env="·"
  if [[ -f "${ENV_FILE}" ]] && docker compose --env-file "${ENV_FILE}" ps -q 2>/dev/null | grep -q .; then
    s_run="✔"; else s_run="·"; fi
  hint "${s_bundle} $(t "offline paket" "offline bundle")   ${s_env} .env   ${s_run} $(t "kontejneri rade" "containers running")"
}

show_menu() {
  local __choice_var="$1"
  printf '\n'
  menu_status
  choose "${__choice_var}" "$(t "Izaberite korak" "Choose a step")" "${MENU_DEFAULT:-1}" \
    "1  $(t "Online priprema — preuzmi slike i napravi offline paket" "Online staging — pull images and build the offline bundle")|1" \
    "2  $(t "Instalacija — podešavanja, tajne, sertifikati, pokretanje" "Install — settings, secrets, certificates, start")|2" \
    "3  $(t "Provera zdravlja — kontejneri, AI, Storage, Zabbix, AD, NetBox" "Health check — containers, AI, Storage, Zabbix, AD, NetBox")|3" \
    "4  $(t "Posle instalacije — NetBox token i Zabbix webhook" "Post-install — NetBox token and Zabbix webhook")|4" \
    "0  $(t "Izlaz" "Exit")|0"
}

run_option() {
  case "$1" in
    1) option_online_staging ;;
    2) option_install ;;
    3) option_healthcheck ;;
    4) option_post_install ;;
    0) exit 0 ;;
    *) die "$(t "Nepoznata opcija" "Unknown option"): $1" ;;
  esac
}

main() {
  ui_init
  # Direktno pokretanje opcije: sudo ./install.sh 3   (bez menija i izbora jezika)
  if [[ "${1:-}" =~ ^[0-4]$ ]]; then
    run_option "$1"
    return 0
  fi
  choose_language
  show_banner
  local choice
  while true; do
    # Predlog sledećeg koraka u meniju
    if [[ ! -f "${BUNDLE_FILE}" ]]; then MENU_DEFAULT=1
    elif [[ ! -f "${ENV_FILE}" ]]; then MENU_DEFAULT=2
    else MENU_DEFAULT=3; fi
    show_menu choice
    [[ "${choice}" == "0" ]] && exit 0
    # Korak se izvršava u podljusci: greška (die/Esc) vraća u meni umesto izlaza.
    # set +e/-e oko podljuske je potreban da bi "set -e" UNUTAR koraka i dalje važio.
    local rc
    set +e
    ( set -e; run_option "${choice}" )
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      warn "$(t "Korak nije završen (vidi poruke iznad)." "Step did not finish (see messages above).")"
    fi
  done
}

main "$@"
