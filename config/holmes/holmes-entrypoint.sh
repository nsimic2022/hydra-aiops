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
#    - NetBox:     v2 API token sa isključenim "Write enabled"
#    - ClickHouse: korisnik hydra_ro (profil readonly=1)
#    - Kubernetes: ServiceAccount vezan za ClusterRole "view"
# =============================================================================
set -eu

read_secret() {
  if [ -r "/run/secrets/$1" ]; then
    tr -d '\r\n' < "/run/secrets/$1"
  fi
}

# --- LLM (vLLM obično ne traži ključ; LiteLLM ipak očekuje neku vrednost) ---
OPENAI_API_KEY="$(read_secret llm_api_key)"
export OPENAI_API_KEY="${OPENAI_API_KEY:-none}"

# --- Zabbix -------------------------------------------------------------------
ZABBIX_TOKEN="$(read_secret zabbix_api_token)"
export ZABBIX_TOKEN
[ -n "${ZABBIX_TOKEN}" ] || echo "[hydra] UPOZORENJE: zabbix_api_token je prazan — Zabbix alat neće raditi" >&2

# --- NetBox (v2 token: nbt_<key>.<token>) -----------------------------------
NETBOX_TOKEN="$(read_secret netbox_ro_token)"
export NETBOX_TOKEN
case "${NETBOX_TOKEN}" in
  ""|PENDING*)
    echo "[hydra] UPOZORENJE: NetBox token još nije unet (install.sh → Opcija 4)" >&2
    export NETBOX_TOKEN="not-configured"
    ;;
esac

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
  echo "[hydra] Kubernetes pristup nije podešen — K8s alati su isključeni" >&2
fi

cd /app
exec python -u server.py
