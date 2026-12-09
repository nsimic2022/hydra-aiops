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
#                           generiše tajne (32 bajta entropije, chmod 600),
#                           pravi .env, sertifikate i konfiguracije, pa
#                           pokreće "docker compose up -d"
#    3) Provera zdravlja  — kontejneri, AI server, Storage server, Zabbix,
#                           AD, SMTP
#    4) Posle instalacije — NetBox read-only token za HolmesGPT i podaci za
#                           Zabbix webhook
#
#  Upotreba:   sudo ./install.sh            (interaktivni meni)
#              sudo ./install.sh 3          (direktno opcija 3)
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

info()  { printf '%s[i]%s %s\n' "${C_BLU}" "${C_RST}" "$*"; }
ok()    { printf '%s[OK]%s %s\n' "${C_GRN}" "${C_RST}" "$*"; }
warn()  { printf '%s[!]%s %s\n' "${C_YLW}" "${C_RST}" "$*" >&2; }
err()   { printf '%s[X]%s %s\n' "${C_RED}" "${C_RST}" "$*" >&2; }
title() { printf '\n%s== %s ==%s\n' "${C_BLD}" "$*" "${C_RST}"; }
die()   { err "$*"; exit 1; }

trap 'err "$(t "Neočekivana greška u liniji" "Unexpected error at line") ${LINENO}: ${BASH_COMMAND}"' ERR

# -----------------------------------------------------------------------------
# Pomoćne funkcije za unos
# -----------------------------------------------------------------------------

# ask VAR "pitanje" "podrazumevano" [regex za proveru]
ask() {
  local __var="$1" __prompt="$2" __default="${3:-}" __regex="${4:-}" __answer
  while true; do
    if [[ -n "${__default}" ]]; then
      read -r -p "  ${__prompt} [${__default}]: " __answer || true
      __answer="${__answer:-${__default}}"
    else
      read -r -p "  ${__prompt}: " __answer || true
    fi
    if [[ -n "${__regex}" && ! "${__answer}" =~ ${__regex} ]]; then
      warn "$(t "Neispravan unos, pokušajte ponovo." "Invalid input, please try again.")"
      continue
    fi
    printf -v "${__var}" '%s' "${__answer}"
    return 0
  done
}

# ask_secret IME_FAJLA "pitanje" [dozvoli_prazno=0]
ask_secret() {
  local name="$1" prompt="$2" allow_empty="${3:-0}" value file="${SECRETS_DIR}/$1"
  if [[ -s "${file}" ]]; then
    local change
    read -r -p "  ${prompt} — $(t "već postoji. Promeniti? [d/N]" "already set. Change? [y/N]"): " change || true
    [[ "${change,,}" =~ ^(d|da|y|yes)$ ]] || return 0
  fi
  while true; do
    read -r -s -p "  ${prompt}: " value || true
    printf '\n'
    if [[ -z "${value}" && "${allow_empty}" != "1" ]]; then
      warn "$(t "Vrednost ne sme biti prazna." "Value must not be empty.")"
      continue
    fi
    break
  done
  write_secret "${name}" "${value}"
}

# write_secret IME VREDNOST — upis bez prelaza u novi red, chmod 600
write_secret() {
  local file="${SECRETS_DIR}/$1"
  ( umask 077; printf '%s' "$2" > "${file}" )
  chmod 600 "${file}"
}

confirm() {
  local answer
  read -r -p "  $1 [d/N]: " answer || true
  [[ "${answer,,}" =~ ^(d|da|y|yes)$ ]]
}

# Escape za sed zamenu (/, &, \ i novi red)
sed_escape() { printf '%s' "$1" | sed -e 's/[\/&|\\]/\\&/g'; }

# Učitava vrednost iz postojećeg .env (za podrazumevane vrednosti pri ponovnom pokretanju)
env_get() {
  local key="$1" default="${2:-}" line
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

# Lista svih slika iz versions.env (bez Superset bazne slike koja se samo gradi)
list_images() {
  grep -E '^[A-Z_]+_IMAGE=' "${VERSIONS_FILE}" | cut -d= -f2-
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

  info "$(t "Preuzimam Docker slike…" "Pulling Docker images…")"
  local img
  while read -r img; do
    [[ "${img}" == "${SUPERSET_IMAGE}" ]] && continue   # lokalna slika, gradi se ispod
    info "  docker pull ${img}"
    docker pull "${img}"
  done < <(list_images)

  info "$(t "Pravim Superset sliku sa ClickHouse drajverom…" "Building Superset image with ClickHouse driver…")"
  docker build \
    --build-arg "SUPERSET_BASE_IMAGE=${SUPERSET_BASE_IMAGE}" \
    -t "${SUPERSET_IMAGE}" \
    "${SCRIPT_DIR}/config/superset"

  info "$(t "Pakujem slike u" "Saving images to") ${BUNDLE_FILE} ($(t "može potrajati" "this may take a while"))…"
  local images=()
  while read -r img; do
    [[ "${img}" == "${SUPERSET_BASE_IMAGE}" ]] && continue   # dovoljna je izgrađena slika
    images+=("${img}")
  done < <(list_images)

  docker save "${images[@]}" | gzip -1 > "${BUNDLE_FILE}.tmp"
  mv "${BUNDLE_FILE}.tmp" "${BUNDLE_FILE}"
  ( cd "${BUNDLE_DIR}" && sha256sum "$(basename "${BUNDLE_FILE}")" > "$(basename "${BUNDLE_FILE}").sha256" )
  printf '%s\n' "${images[@]}" > "${BUNDLE_DIR}/images.txt"

  ok "$(t "Offline paket je spreman:" "Offline bundle ready:") ${BUNDLE_FILE} ($(du -h "${BUNDLE_FILE}" | cut -f1))"
  info "$(t "Za prenos na drugu mašinu kopirajte CEO direktorijum hydra-aiops/ (sa offline-bundle/)." \
            "To move to another machine copy the WHOLE hydra-aiops/ directory (including offline-bundle/).")"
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
    if [[ -f "${BUNDLE_FILE}.sha256" ]]; then
      info "$(t "Proveravam integritet paketa (sha256)…" "Verifying bundle integrity (sha256)…")"
      ( cd "${BUNDLE_DIR}" && sha256sum -c "$(basename "${BUNDLE_FILE}").sha256" ) \
        || die "$(t "Paket je oštećen (sha256 se ne slaže)." "Bundle is corrupted (sha256 mismatch).")"
    fi
    info "$(t "Učitavam slike iz offline paketa…" "Loading images from the offline bundle…")"
    gunzip -c "${BUNDLE_FILE}" | docker load
    ok "$(t "Slike su učitane." "Images loaded.")"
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
  chmod 600 "${SECRETS_DIR}"/*
  ok "$(t "Generisano novih tajni:" "New secrets generated:") ${created} ($(t "postojeće su sačuvane" "existing ones kept"))"
}

collect_configuration() {
  title "$(t "Podešavanja okruženja (.env)" "Environment settings (.env)")"
  info "$(t "Enter = prihvati vrednost u [zagradama]." "Enter = accept the value in [brackets].")"

  local re_ip='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
  local re_domain='^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$'
  local re_url='^https?://[^[:space:]]+$'
  local re_port='^[0-9]{1,5}$'

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "— Hydra server —" "— Hydra server —")" "${C_RST}"
  ask HYDRA_DOMAIN "$(t "Bazni domen (npr. hydra.firma.lan)" "Base domain (e.g. hydra.firma.lan)")" "$(env_get HYDRA_DOMAIN hydra.firma.lan)" "${re_domain}"
  local default_ip
  default_ip="$(env_get HYDRA_SERVER_IP "$(hostname -I 2>/dev/null | awk '{print $1}')")"
  ask HYDRA_SERVER_IP "$(t "IP adresa ovog (Hydra) servera" "IP address of this (Hydra) server")" "${default_ip}" "${re_ip}"
  ask TZ "$(t "Vremenska zona" "Time zone")" "$(env_get TZ Europe/Belgrade)"

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "— AI server (vLLM) —" "— AI server (vLLM) —")" "${C_RST}"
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
    ok "$(t "Pronađen model na AI serveru:" "Model found on AI server:") ${detected_model}"
  fi
  ask AI_LLM_MODEL "$(t "Ime modela (kako ga vraća /v1/models)" "Model name (as returned by /v1/models)")" \
    "$(env_get AI_LLM_MODEL "${detected_model:-Qwen/Qwen3.6-35B-A3B}")"
  ask AI_MAX_CONTEXT "$(t "Maks. kontekst u tokenima (<= --max-model-len)" "Max context tokens (<= --max-model-len)")" "$(env_get AI_MAX_CONTEXT 131072)" '^[0-9]+$'

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "— Storage server (ClickHouse) —" "— Storage server (ClickHouse) —")" "${C_RST}"
  ask CLICKHOUSE_HOST "$(t "IP adresa Storage servera" "Storage server IP address")" "$(env_get CLICKHOUSE_HOST)" "${re_ip}"
  ask CLICKHOUSE_HTTP_PORT "$(t "ClickHouse HTTP port" "ClickHouse HTTP port")" "$(env_get CLICKHOUSE_HTTP_PORT 8123)" "${re_port}"

  printf '\n%s%s%s\n' "${C_BLD}" "— Zabbix 7.0 —" "${C_RST}"
  ask ZABBIX_WEB_URL "$(t "Web adresa Zabbix-a (npr. https://zabbix.firma.lan)" "Zabbix web URL (e.g. https://zabbix.firma.lan)")" "$(env_get ZABBIX_WEB_URL)" "${re_url}"
  ZABBIX_WEB_URL="${ZABBIX_WEB_URL%/}"
  ask ZABBIX_API_URL "$(t "Puna adresa Zabbix API-ja" "Full Zabbix API URL")" "$(env_get ZABBIX_API_URL "${ZABBIX_WEB_URL}/api_jsonrpc.php")" "${re_url}"
  ZABBIX_ORIGIN="$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
  ZABBIX_API_PATH="/$(printf '%s' "${ZABBIX_API_URL}" | sed -E 's#^https?://[^/]+/?##')"
  ask ZABBIX_VERIFY_SSL "$(t "Proveravati Zabbix TLS sertifikat? (true/false)" "Verify Zabbix TLS certificate? (true/false)")" "$(env_get ZABBIX_VERIFY_SSL true)" '^(true|false)$'
  ask ZABBIX_SOURCE_CIDRS "$(t "IP/CIDR sa kojih Zabbix šalje webhook (zarezom odvojeno)" "IP/CIDR the Zabbix webhook comes from (comma separated)")" \
    "$(env_get ZABBIX_SOURCE_CIDRS)" '^[0-9./,:a-fA-F ]+$'
  ZABBIX_SOURCE_CIDRS="${ZABBIX_SOURCE_CIDRS// /}"

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "— Email (SMTP) —" "— Email (SMTP) —")" "${C_RST}"
  ask SMTP_HOST "$(t "SMTP server" "SMTP server")" "$(env_get SMTP_HOST)" "${re_domain}"
  ask SMTP_PORT "$(t "SMTP port" "SMTP port")" "$(env_get SMTP_PORT 587)" "${re_port}"
  ask SMTP_ENCRYPTION "$(t "Enkripcija (TLS=STARTTLS, SSL, None)" "Encryption (TLS=STARTTLS, SSL, None)")" "$(env_get SMTP_ENCRYPTION TLS)" '^(TLS|SSL|None)$'
  ask SMTP_USER "$(t "SMTP korisnik (prazno = bez prijave)" "SMTP user (empty = no auth)")" "$(env_get SMTP_USER "")"
  ask MAIL_FROM "$(t "Pošiljalac (From)" "Sender (From)")" "$(env_get MAIL_FROM "hydra-aiops@${HYDRA_DOMAIN#*.}")" '^[^@[:space:]]+@[^@[:space:]]+$'
  ask MAIL_TO "$(t "Primaoci AI izveštaja (zarezom odvojeni)" "AI report recipients (comma separated)")" "$(env_get MAIL_TO)" '^[^[:space:]]+@[^[:space:]]+$'
  MAIL_TO="${MAIL_TO// /}"

  printf '\n%s%s%s\n' "${C_BLD}" "— Active Directory —" "${C_RST}"
  ask LDAP_URL "$(t "LDAPS adresa domain controller-a" "Domain controller LDAPS URL")" "$(env_get LDAP_URL "ldaps://dc01.${HYDRA_DOMAIN#*.}:636")" '^ldaps?://.+$'
  LDAP_TLS_SERVER_NAME="$(printf '%s' "${LDAP_URL}" | sed -E 's#^ldaps?://([^:/]+).*#\1#')"
  ask LDAP_TLS_SKIP_VERIFY "$(t "Preskočiti proveru AD sertifikata? (false preporučeno)" "Skip AD certificate check? (false recommended)")" "$(env_get LDAP_TLS_SKIP_VERIFY false)" '^(true|false)$'
  ask LDAP_BASE_DN "Base DN (DC=firma,DC=lan)" "$(env_get LDAP_BASE_DN)" '^.+=.+$'
  ask LDAP_BIND_USER "$(t "DN servisnog naloga za čitanje AD-a" "Service account DN for AD reads")" "$(env_get LDAP_BIND_USER "CN=svc-hydra,OU=Service Accounts,${LDAP_BASE_DN}")" '^.+=.+$'
  ask LDAP_USERS_GROUP "$(t "AD grupa korisnika (L2/L3)" "AD users group (L2/L3)")" "$(env_get LDAP_USERS_GROUP Hydra-Users)"
  ask LDAP_ADMINS_GROUP "$(t "AD grupa administratora" "AD admins group")" "$(env_get LDAP_ADMINS_GROUP Hydra-Admins)"
  ask HYDRA_ADMIN_USER "$(t "AD korisničko ime prvog administratora (sAMAccountName)" "AD username of the first admin (sAMAccountName)")" "$(env_get HYDRA_ADMIN_USER)" '^[A-Za-z0-9._-]+$'

  printf '\n%s%s%s\n' "${C_BLD}" "— PostgreSQL —" "${C_RST}"
  local pg_default="L"
  [[ "$(env_get COMPOSE_PROFILES localdb)" == *localdb* ]] || pg_default="S"
  local pg_choice
  ask pg_choice "$(t "PostgreSQL Lokalno (kontejner) ili na Spoljnom DB serveru? [L/S]" "PostgreSQL Local (container) or External DB server? [L/S]")" "${pg_default}" '^[LlSsEe]$'
  if [[ "${pg_choice,,}" == "l" ]]; then
    PG_LOCAL="true"; PG_HOST="postgres"; PG_PORT="5432"
  else
    PG_LOCAL="false"
    ask PG_HOST "$(t "IP adresa DB servera" "DB server IP address")" "$(env_get PG_HOST)" "${re_ip}"
    ask PG_PORT "$(t "PostgreSQL port" "PostgreSQL port")" "$(env_get PG_PORT 5432)" "${re_port}"
  fi

  printf '\n%s%s%s\n' "${C_BLD}" "— NetBox —" "${C_RST}"
  local nb_default="L" nb_choice
  [[ "$(env_get NETBOX_MODE local)" == "external" ]] && nb_default="S"
  ask nb_choice "$(t "NetBox Lokalno (novi kontejner) ili koristiti postojeći Spoljni NetBox? [L/S]" \
                     "NetBox Local (new container) or use an existing External NetBox? [L/S]")" "${nb_default}" '^[LlSsEe]$'
  if [[ "${nb_choice,,}" == "l" ]]; then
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
    ask NETBOX_VERIFY_SSL "$(t "Proveravati TLS sertifikat NetBox-a? (true/false; CA stavite u certs/trusted/)" \
                               "Verify NetBox TLS certificate? (true/false; put the CA into certs/trusted/)")" \
      "$(env_get NETBOX_VERIFY_SSL true)" '^(true|false)$'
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

  # Profili kontejnera
  local profiles=()
  [[ "${PG_LOCAL}" == "true" ]] && profiles+=("localdb")
  [[ "${NETBOX_MODE}" == "local" ]] && profiles+=("localnetbox")
  COMPOSE_PROFILES="$(IFS=,; printf '%s' "${profiles[*]}")"

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "— Kubernetes (opciono) —" "— Kubernetes (optional) —")" "${C_RST}"
  K8S_ENABLED="$(env_get K8S_ENABLED false)"
  if confirm "$(t "Da li HolmesGPT treba read-only pristup Kubernetes-u?" "Should HolmesGPT get read-only Kubernetes access?")"; then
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

# Profili kontejnera: localdb (PostgreSQL kontejner), localnetbox (NetBox kontejner)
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
  mkdir -p "${RUNTIME_DIR}/homer" "${RUNTIME_DIR}/keep/workflows" "${OUT_DIR}"
  chmod 700 "${OUT_DIR}"

  # Email primaoci kao YAML lista i CSV
  local mail_yaml="[" first=1 addr
  IFS=',' read -r -a _rcpts <<< "${MAIL_TO}"
  for addr in "${_rcpts[@]}"; do
    [[ -z "${addr}" ]] && continue
    if [[ "${first}" -eq 1 ]]; then mail_yaml+="\"${addr}\""; first=0; else mail_yaml+=", \"${addr}\""; fi
  done
  mail_yaml+="]"

  # --- Homer ---
  sed -e "s|__HYDRA_DOMAIN__|$(sed_escape "${HYDRA_DOMAIN}")|g" \
      -e "s|__ZABBIX_WEB_URL__|$(sed_escape "${ZABBIX_WEB_URL}")|g" \
      -e "s|__NETBOX_WEB_URL__|$(sed_escape "${NETBOX_WEB_URL}")|g" \
      "${SCRIPT_DIR}/config/homer/config.yml.tpl" > "${RUNTIME_DIR}/homer/config.yml"
  chmod 644 "${RUNTIME_DIR}/homer/config.yml"
  ok "runtime/homer/config.yml"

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
        for app in netbox keep superset authelia; do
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

option_install() {
  title "$(t "Opcija 2: Instalacija i pokretanje" "Option 2: Install and start")"
  check_prerequisites
  load_offline_bundle_if_needed
  generate_secrets
  collect_configuration
  collect_manual_secrets
  write_env_file
  generate_certificates
  render_templates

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
  docker compose --env-file "${ENV_FILE}" config --quiet \
    || die "$(t "docker-compose.yml nije ispravan sa ovim .env (vidi grešku iznad)." "docker-compose.yml invalid with this .env (see error above).")"
  docker compose --env-file "${ENV_FILE}" up -d --pull never --no-build
  ok "$(t "Kontejneri su pokrenuti. Prvo pokretanje traje 2–4 minuta (migracije baza)." \
          "Containers started. First start takes 2–4 minutes (database migrations).")"

  title "$(t "Sledeći koraci" "Next steps")"
  cat <<EOF
  1. $(t "Sačekajte 3 minuta, pa pokrenite Opciju 3 (provera zdravlja)." "Wait 3 minutes, then run Option 3 (health check).")
  2. $(t "DNS: usmerite" "DNS: point") portal/auth/keep/keep-api/superset$([[ "${NETBOX_MODE}" == "local" ]] && printf '/netbox').${HYDRA_DOMAIN} → ${HYDRA_SERVER_IP}
  3. $(t "Otvorite" "Open") https://portal.${HYDRA_DOMAIN}
  4. $(t "Opcija 4: unesite NetBox read-only token i podesite Zabbix webhook." "Option 4: enter the NetBox read-only token and configure the Zabbix webhook.")
EOF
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

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "Kontejneri na Hydra serveru" "Containers on the Hydra server")" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "AI server (vLLM)" "AI server (vLLM)")" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "Storage server (ClickHouse)" "Storage server (ClickHouse)")" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "Zabbix" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "Active Directory i SMTP" "Active Directory and SMTP")" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "NetBox (${NETBOX_MODE:-local})" "${C_RST}"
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

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "Konfiguracija" "Configuration")" "${C_RST}"
  local perms_bad
  perms_bad="$(find "${SECRETS_DIR}" -type f ! -perm 600 2>/dev/null | wc -l)"
  [[ "${perms_bad}" -eq 0 ]] && hc_ok "secrets/: chmod 600" || hc_fail "secrets/: ${perms_bad} $(t "fajlova nema chmod 600" "files are not chmod 600")"

  printf '\n'
  if [[ "${HC_FAIL}" -eq 0 ]]; then
    ok "$(t "Sve provere su prošle." "All checks passed.")"
  else
    err "$(t "Neuspešnih provera:" "Failed checks:") ${HC_FAIL}"
    info "$(t "Logovi: docker compose logs --tail 100 <servis>" "Logs: docker compose logs --tail 100 <service>")"
  fi
}

# =============================================================================
#  OPCIJA 4 — Posle instalacije
# =============================================================================
option_post_install() {
  title "$(t "Opcija 4: Podešavanja posle instalacije" "Option 4: Post-install settings")"
  load_env

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "A) NetBox read-only token za HolmesGPT" "A) NetBox read-only token for HolmesGPT")" "${C_RST}"
  cat <<EOF
  $(t "U NetBox-u" "In NetBox") (${NETBOX_WEB_URL:-https://netbox.${HYDRA_DOMAIN}}):
    1. $(t "Admin → Users → Add: korisnik" "Admin → Users → Add: user") 'hydra-holmes' ($(t "bez admin prava" "no admin rights"))
    2. $(t "Admin → Permissions → Add: ime 'hydra-readonly', Actions = SAMO 'Can view'," "Admin → Permissions → Add: name 'hydra-readonly', Actions = ONLY 'Can view',")
       $(t "Object types = svi (DCIM, IPAM, Circuits, Virtualization), Users = hydra-holmes" "Object types = all (DCIM, IPAM, Circuits, Virtualization), Users = hydra-holmes")
    3. $(t "Admin → API Tokens → Add: korisnik hydra-holmes, 'Write enabled' ISKLJUČENO" "Admin → API Tokens → Add: user hydra-holmes, 'Write enabled' OFF")
    4. $(t "Kopirajte token: NetBox 4.5+ daje v2 token oblika" "Copy the token: NetBox 4.5+ gives a v2 token like") nbt_<key>.<token>;
       $(t "stariji NetBox daje v1 token od 40 heksadecimalnih znakova — oba rade." "older NetBox gives a 40-hex v1 token — both work.")
EOF
  if confirm "$(t "Uneti NetBox token sada?" "Enter the NetBox token now?")"; then
    local tok
    while true; do
      read -r -s -p "  NetBox token (nbt_...): " tok || true; printf '\n'
      [[ "${tok}" =~ ^nbt_[A-Za-z0-9]+\.[A-Za-z0-9]+$ || "${tok}" =~ ^[0-9a-fA-F]{40}$ ]] && break
      warn "$(t "Očekuje se v2 token (nbt_<key>.<token>) ili v1 token (40 heks. znakova)" "Expected a v2 token (nbt_<key>.<token>) or a v1 token (40 hex chars)")"
    done
    write_secret netbox_ro_token "${tok}"
    docker compose --env-file "${ENV_FILE}" up -d --force-recreate --no-deps holmes
    ok "$(t "Token sačuvan, HolmesGPT je restartovan." "Token saved, HolmesGPT restarted.")"
  fi

  printf '\n%s%s%s\n' "${C_BLD}" "$(t "B) Povezivanje Zabbix-a sa Keep-om (webhook)" "B) Connecting Zabbix to Keep (webhook)")" "${C_RST}"
  cat <<EOF
  $(t "U Zabbix-u: Alerts → Media types → Create media type" "In Zabbix: Alerts → Media types → Create media type")
    Name:   Hydra Keep
    Type:   Webhook
    Script: $(t "sadržaj fajla" "content of") config/zabbix/keep-webhook-mediatype.js
    $(t "Parametri (svi su navedeni u zaglavlju .js fajla); najvažniji:" "Parameters (all listed in the .js header); the important ones:")
      keepApiUrl = https://keep-api.${HYDRA_DOMAIN}/alerts/event/zabbix
      keepApiKey = $(t "(prikazuje se ispod na zahtev)" "(shown below on request)")
  $(t "Zatim: Users → kreirajte korisnika 'hydra-keep' sa medijem 'Hydra Keep'," "Then: Users → create user 'hydra-keep' with media 'Hydra Keep',")
  $(t "i Alerts → Actions → Trigger actions: šalji problem I oporavak tom korisniku." "and Alerts → Actions → Trigger actions: send problem AND recovery to that user.")
  $(t "Zabbix mora da veruje Hydra CA (certs/ca/hydra-ca.crt) ili interne CA." "Zabbix must trust the Hydra CA (certs/ca/hydra-ca.crt) or your internal CA.")
EOF
  if confirm "$(t "Prikazati keepApiKey na ekranu?" "Show keepApiKey on screen?")"; then
    printf '\n    keepApiKey = %s\n\n' "$(cat "${SECRETS_DIR}/keep_zabbix_api_key")"
  fi
}

# =============================================================================
#  MENI
# =============================================================================
choose_language() {
  printf '\n  1) Srpski\n  2) English\n'
  local l
  read -r -p "  Jezik / Language [1]: " l || true
  [[ "${l}" == "2" ]] && LANG_UI="en" || LANG_UI="sr"
}

show_menu() {
  printf '\n%s' "${C_BLD}"
  cat <<'EOF'
  ██╗  ██╗██╗   ██╗██████╗ ██████╗  █████╗      █████╗ ██╗ ██████╗ ██████╗ ███████╗
  ██║  ██║╚██╗ ██╔╝██╔══██╗██╔══██╗██╔══██╗    ██╔══██╗██║██╔═══██╗██╔══██╗██╔════╝
  ███████║ ╚████╔╝ ██║  ██║██████╔╝███████║    ███████║██║██║   ██║██████╔╝███████╗
  ██╔══██║  ╚██╔╝  ██║  ██║██╔══██╗██╔══██║    ██╔══██║██║██║   ██║██╔═══╝ ╚════██║
  ██║  ██║   ██║   ██████╔╝██║  ██║██║  ██║    ██║  ██║██║╚██████╔╝██║     ███████║
  ╚═╝  ╚═╝   ╚═╝   ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝    ╚═╝  ╚═╝╚═╝ ╚═════╝ ╚═╝     ╚══════╝
EOF
  printf '%s\n' "${C_RST}"
  printf '  1) %s\n' "$(t "Online priprema — preuzmi slike i napravi offline paket" "Online staging — pull images and build the offline bundle")"
  printf '  2) %s\n' "$(t "Instalacija — tajne, .env, sertifikati, pokretanje (radi offline)" "Install — secrets, .env, certificates, start (works offline)")"
  printf '  3) %s\n' "$(t "Provera zdravlja — kontejneri, AI server, Storage server, Zabbix, AD" "Health check — containers, AI server, Storage server, Zabbix, AD")"
  printf '  4) %s\n' "$(t "Posle instalacije — NetBox token i Zabbix webhook" "Post-install — NetBox token and Zabbix webhook")"
  printf '  0) %s\n\n' "$(t "Izlaz" "Exit")"
}

main() {
  if [[ "${1:-}" =~ ^[0-4]$ ]]; then
    choice="$1"
  else
    choose_language
    show_menu
    read -r -p "  $(t "Izbor" "Choice"): " choice || true
  fi
  case "${choice}" in
    1) option_online_staging ;;
    2) option_install ;;
    3) option_healthcheck ;;
    4) option_post_install ;;
    0) exit 0 ;;
    *) die "$(t "Nepoznata opcija" "Unknown option"): ${choice}" ;;
  esac
}

main "$@"
