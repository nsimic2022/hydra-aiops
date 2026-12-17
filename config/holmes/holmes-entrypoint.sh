#!/bin/sh
# =============================================================================
#  HolmesGPT — wrapper entrypoint (Hydra AIOps)
# =============================================================================
#  HolmesGPT čita kredencijale iz promenljivih okruženja ({{ env.X }} u
#  custom_toolsets.yaml). Ovaj skript ih učitava iz Docker Secrets tek u
#  trenutku pokretanja, tako da nisu u .env niti u "docker inspect".
#
#  SVI kredencijali ispod su READ-ONLY nalozi:
#    - Zabbix:     API token korisnika čija uloga dozvoljava samo *.get metode
#    - NetBox:     API token sa isključenim "Write enabled" (lokalni ili spoljni NetBox)
#    - ClickHouse: korisnik hydra_ro (profil readonly=1)
#    - Kubernetes: ServiceAccount vezan za ClusterRole "view"
# =============================================================================
set -eu

read_secret() {
  if [ -r "/run/secrets/$1" ]; then
    tr -d '\r\n' < "/run/secrets/$1"
  fi
}

# --- Vrednosti koje još nisu podešene (preskočene u install.sh) -----------------
# Neispravne .invalid adrese: alat se isključi / poziv ne uspe, ali ništa ne ide
# na internet (npr. podrazumevani OpenAI API).
if [ -z "${OPENAI_API_BASE:-}" ]; then
  echo "[hydra] WARNING: LLM is not configured (AI_LLM_BASE_URL) — investigations will not work" >&2
  export OPENAI_API_BASE="http://llm-not-configured.invalid/v1"
fi
[ "${MODEL:-openai/}" = "openai/" ] && export MODEL="openai/not-configured"
if [ -z "${ZABBIX_ORIGIN:-}" ]; then
  echo "[hydra] WARNING: Zabbix is not configured — the Zabbix tool will not work" >&2
  export ZABBIX_ORIGIN="https://zabbix-not-configured.invalid" ZABBIX_API_PATH="/api_jsonrpc.php"
  export ZABBIX_API_URL="https://zabbix-not-configured.invalid/api_jsonrpc.php"
fi
if [ -z "${CLICKHOUSE_HOST:-}" ]; then
  echo "[hydra] WARNING: ClickHouse is not configured — log history is not available" >&2
  export CLICKHOUSE_HOST="clickhouse-not-configured.invalid"
fi

# --- LLM (vLLM obično ne traži ključ; LiteLLM ipak očekuje neku vrednost) ---
OPENAI_API_KEY="$(read_secret llm_api_key)"
export OPENAI_API_KEY="${OPENAI_API_KEY:-none}"

# --- API ključ: HolmesGPT odgovara samo onima koji ga znaju (portal, Keep, diag) ---
HOLMES_API_KEY="$(read_secret holmes_api_key)"
if [ -n "${HOLMES_API_KEY}" ]; then export HOLMES_API_KEY; else unset HOLMES_API_KEY; fi

# --- Zabbix -------------------------------------------------------------------
ZABBIX_TOKEN="$(read_secret zabbix_api_token)"
export ZABBIX_TOKEN
[ -n "${ZABBIX_TOKEN}" ] || echo "[hydra] WARNING: zabbix_api_token is empty — the Zabbix tool will not work" >&2

# --- NetBox (lokalni kontejner ILI postojeći spoljni NetBox) ------------------
# NETBOX_URL: http://netbox:8080 (lokalni) ili npr. https://netbox.firma.lan/netbox
NETBOX_URL="${NETBOX_URL:-http://netbox:8080}"
NETBOX_URL="${NETBOX_URL%/}"
# Origin (šema://host[:port]) za listu dozvoljenih hostova HolmesGPT alata
NETBOX_ORIGIN="$(printf '%s' "${NETBOX_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
# Putanja ispred /api (prazno ako je NetBox na korenu domena)
NETBOX_PATH_PREFIX="$(printf '%s' "${NETBOX_URL}" | sed -E 's#^https?://[^/]+##')"
export NETBOX_URL NETBOX_ORIGIN NETBOX_PATH_PREFIX

# Token: v2 (NetBox 4.5+, oblik nbt_<key>.<token>) → "Bearer ...";
#        v1 (stariji NetBox, 40 heks. znakova)   → "Token ..."
NETBOX_TOKEN="$(read_secret netbox_ro_token)"
case "${NETBOX_TOKEN}" in
  ""|PENDING*)
    echo "[hydra] WARNING: NetBox token is not set yet (hydra setup)" >&2
    NETBOX_AUTH_HEADER="Token not-configured"
    ;;
  nbt_*)
    NETBOX_AUTH_HEADER="Bearer ${NETBOX_TOKEN}"
    ;;
  *)
    NETBOX_AUTH_HEADER="Token ${NETBOX_TOKEN}"
    ;;
esac
export NETBOX_AUTH_HEADER
unset NETBOX_TOKEN

# --- ClickHouse (read-only) ----------------------------------------------------
# Lozinka je heksadecimalna (install.sh), pa je bezbedna u URL-u bez kodiranja.
CH_RO_PASSWORD="$(read_secret ch_ro_password)"
export HYDRA_CH_RO_URL="clickhouse+http://hydra_ro:${CH_RO_PASSWORD}@${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT:-8123}/hydra"
unset CH_RO_PASSWORD

# --- Kubernetes (opciono) ------------------------------------------------------
if [ "${K8S_ENABLED:-false}" = "true" ] && [ -s /run/secrets/kubeconfig ]; then
  export KUBECONFIG=/run/secrets/kubeconfig
else
  # Bez kubeconfig-a Kubernetes alati se automatski isključuju (prerequisites)
  export KUBECONFIG=/nonexistent/kubeconfig
  echo "[hydra] Kubernetes access is not configured — K8s tools are disabled" >&2
fi

# --- Interne CA (AD, Zabbix, spoljni NetBox) --------------------------------------
# Sertifikati iz certs/trusted/ (*.crt, *.pem) se dodaju na standardnu listu
# poverenja, da bi HTTPS ka internim sistemima radio i sa verify_ssl=true.
if ls /hydra/trusted/*.crt /hydra/trusted/*.pem >/dev/null 2>&1; then
  BASE_BUNDLE="$(python -c 'import certifi; print(certifi.where())' 2>/dev/null || echo /etc/ssl/certs/ca-certificates.crt)"
  cat "${BASE_BUNDLE}" /hydra/trusted/*.crt /hydra/trusted/*.pem > /tmp/hydra-ca-bundle.pem 2>/dev/null || true
  export REQUESTS_CA_BUNDLE=/tmp/hydra-ca-bundle.pem
  export SSL_CERT_FILE=/tmp/hydra-ca-bundle.pem
  echo "[hydra] Added internal CA certificates from certs/trusted/" >&2
fi

cd /app
exec python -u server.py
