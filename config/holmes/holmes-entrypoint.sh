#!/bin/sh
# =============================================================================
#  HolmesGPT — wrapper entrypoint (Hydra AIOps)
# =============================================================================
#  HolmesGPT reads credentials from environment variables ({{ env.X }} in
#  custom_toolsets.yaml). This script loads them from Docker Secrets only at
#  start, so they are not in .env or in "docker inspect".
#
#  ALL credentials below are READ-ONLY accounts:
#    - Zabbix:     API token of a user whose role allows only *.get methods
#    - NetBox:     API token with "Write enabled" off (local or external NetBox)
#    - ClickHouse: user hydra_ro (readonly profile)
#    - Kubernetes: ServiceAccount bound to the ClusterRole "view"
# =============================================================================
set -eu

read_secret() {
  if [ -r "/run/secrets/$1" ]; then
    tr -d '\r\n' < "/run/secrets/$1"
  fi
}

# --- Values that are not set up yet (skipped in install.sh) ---------------------
# Invalid .invalid addresses: the tool is disabled / the call fails, but nothing goes
# to the internet (e.g. the default OpenAI API).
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

# --- LLM (vLLM usually needs no key; LiteLLM still expects some value) ---
OPENAI_API_KEY="$(read_secret llm_api_key)"
export OPENAI_API_KEY="${OPENAI_API_KEY:-none}"

# --- API key: HolmesGPT answers only those who know it (portal, diag) ---
HOLMES_API_KEY="$(read_secret holmes_api_key)"
if [ -n "${HOLMES_API_KEY}" ]; then export HOLMES_API_KEY; else unset HOLMES_API_KEY; fi

# --- Test phase only: cloud AI through the portal's relay (AI_CLOUD=on, hydra ai cloud) ---
# HolmesGPT never sees the cloud key: it calls the portal with its own API key, the portal
# adds the cloud key and the request brake (llm_relay.py).
if [ "${HYDRA_AI_CLOUD:-off}" = "on" ] && [ -n "${HOLMES_API_KEY:-}" ] && [ -n "${HYDRA_AI_CLOUD_MODEL:-}" ]; then
  echo "[hydra] CLOUD AI (test only): model ${HYDRA_AI_CLOUD_MODEL} through the portal relay — data leaves the data center" >&2
  export OPENAI_API_BASE="http://portal:8080/internal/llm/v1"
  export MODEL="openai/${HYDRA_AI_CLOUD_MODEL}"
  export OPENAI_API_KEY="${HOLMES_API_KEY}"
  export OVERRIDE_MAX_CONTENT_SIZE="${HYDRA_AI_CLOUD_CONTEXT:-32768}"
  export OVERRIDE_MAX_OUTPUT_TOKEN="4096"
fi

# --- Zabbix -------------------------------------------------------------------
ZABBIX_TOKEN="$(read_secret zabbix_api_token)"
export ZABBIX_TOKEN
[ -n "${ZABBIX_TOKEN}" ] || echo "[hydra] WARNING: zabbix_api_token is empty — the Zabbix tool will not work" >&2

# --- NetBox (local container OR an existing external NetBox) ------------------
# NETBOX_URL: http://netbox-api:8083 (local, through Traefik: GET /api/ only) or e.g. https://netbox.example.lan/netbox
NETBOX_URL="${NETBOX_URL:-http://netbox-api:8083}"
NETBOX_URL="${NETBOX_URL%/}"
# Origin (scheme://host[:port]) for the list of allowed hosts of the HolmesGPT tool
NETBOX_ORIGIN="$(printf '%s' "${NETBOX_URL}" | sed -E 's#^(https?://[^/]+).*#\1#')"
# Path before /api (empty if NetBox is at the root of the domain)
NETBOX_PATH_PREFIX="$(printf '%s' "${NETBOX_URL}" | sed -E 's#^https?://[^/]+##')"
export NETBOX_URL NETBOX_ORIGIN NETBOX_PATH_PREFIX

# Token: v2 (NetBox 4.5+, form nbt_<key>.<token>) → "Bearer ...";
#        v1 (older NetBox, 40 hex characters)    → "Token ..."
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
# The password is hexadecimal (install.sh), so it is safe in a URL without encoding.
CH_RO_PASSWORD="$(read_secret ch_ro_password)"
CH_TLS=""; [ "${CLICKHOUSE_SECURE:-false}" = "true" ] && CH_TLS="?protocol=https"
export HYDRA_CH_RO_URL="clickhouse+http://hydra_ro:${CH_RO_PASSWORD}@${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT:-8123}/hydra${CH_TLS}"
unset CH_RO_PASSWORD

# --- Kubernetes (optional) -----------------------------------------------------
if [ "${K8S_ENABLED:-false}" = "true" ] && [ -s /run/secrets/kubeconfig ]; then
  export KUBECONFIG=/run/secrets/kubeconfig
else
  # Without a kubeconfig the Kubernetes tools are disabled automatically (prerequisites)
  export KUBECONFIG=/nonexistent/kubeconfig
  echo "[hydra] Kubernetes access is not configured — K8s tools are disabled" >&2
fi

# --- Internal CAs (AD, Zabbix, external NetBox) ------------------------------------
# Certificates from certs/trusted/ (*.crt, *.pem) are added to the standard trust
# list, so HTTPS to internal systems works with verify_ssl=true.
if ls /hydra/trusted/*.crt /hydra/trusted/*.pem >/dev/null 2>&1; then
  BASE_BUNDLE="$(python -c 'import certifi; print(certifi.where())' 2>/dev/null || echo /etc/ssl/certs/ca-certificates.crt)"
  cat "${BASE_BUNDLE}" /hydra/trusted/*.crt /hydra/trusted/*.pem > /tmp/hydra-ca-bundle.pem 2>/dev/null || true
  export REQUESTS_CA_BUNDLE=/tmp/hydra-ca-bundle.pem
  export SSL_CERT_FILE=/tmp/hydra-ca-bundle.pem
  echo "[hydra] Added internal CA certificates from certs/trusted/" >&2
fi

# --- Max investigation steps (AI_MAX_STEPS in .env) ------------------------------
# config.yaml is read-only; a copy with the chosen value goes to /tmp (tmpfs).
if printf '%s' "${AI_MAX_STEPS:-}" | grep -Eq '^[0-9]+$' && [ "${AI_MAX_STEPS}" -gt 0 ]; then
  mkdir -p /tmp/holmes-etc
  sed "s/^max_steps:.*/max_steps: ${AI_MAX_STEPS}/" /etc/holmes/config.yaml > /tmp/holmes-etc/config.yaml
  export HOLMES_CONFIGPATH_DIR=/tmp/holmes-etc
fi

# --- Light AI mode (AI_LIGHT=on, "hydra ai light on"): tests on a small CPU model ----------
# The whole flow keeps working, only the analysis is short: the fixed part of every question
# drops from about 9000 to about 1500 tokens (no general guidelines, no skill catalog, no list of
# disabled toolsets), only the Zabbix and ClickHouse tools stay, every tool answer is cut, and
# there are at most AI_LIGHT_STEPS model calls. The portal sends a short question with the
# light skill (config/portal/light_mode.py). Off = everything as before.
if [ "${HYDRA_AI_LIGHT:-off}" = "on" ]; then
  mkdir -p /tmp/holmes-etc
  src=/etc/holmes/config.yaml
  [ -f /tmp/holmes-etc/config.yaml ] && src=/tmp/holmes-etc/config.yaml
  python - "${src}" /tmp/holmes-etc/config.yaml.new "${AI_LIGHT_STEPS:-3}" <<'PY' || exit 1
import sys, yaml
src, dst, steps = sys.argv[1], sys.argv[2], sys.argv[3]
with open(src, encoding="utf-8") as fh:
    cfg = yaml.safe_load(fh) or {}
cfg["max_steps"] = max(1, min(10, int(steps) if steps.isdigit() else 3))
ts = cfg.setdefault("toolsets", {}) or {}
for name in ("netbox", "kubernetes/core", "kubernetes/logs", "kubernetes/kube-prometheus-stack",
             "core_investigation", "connectivity_check", "skills"):
    ts[name] = {"enabled": False, "type": "http"} if name == "netbox" else {"enabled": False}
cfg["toolsets"] = ts
with open(dst, "w", encoding="utf-8") as fh:
    yaml.safe_dump(cfg, fh, sort_keys=False)
PY
  mv /tmp/holmes-etc/config.yaml.new /tmp/holmes-etc/config.yaml
  export HOLMES_CONFIGPATH_DIR=/tmp/holmes-etc
  export ENABLED_PROMPTS="intro"
  export OVERRIDE_MAX_CONTENT_SIZE="${AI_LIGHT_CONTEXT:-6144}"
  export OVERRIDE_MAX_OUTPUT_TOKEN="${AI_LIGHT_OUTPUT:-2048}"
  export TOOL_MAX_ALLOCATED_CONTEXT_WINDOW_TOKENS="${AI_LIGHT_TOOL_TOKENS:-700}"
  echo "[hydra] LIGHT AI mode (test): ${AI_LIGHT_STEPS:-3} steps, context ${OVERRIDE_MAX_CONTENT_SIZE}, output ${OVERRIDE_MAX_OUTPUT_TOKEN}, tools: Zabbix and ClickHouse" >&2
fi

cd /app
exec python -u server.py
