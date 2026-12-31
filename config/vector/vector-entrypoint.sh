#!/bin/sh
# =============================================================================
#  Vector — wrapper entrypoint (Hydra AIOps)
# =============================================================================
#  By default Vector 0.63 does not replace ${VARIABLES} in its configuration.
#  So at start this script writes the ClickHouse address and the password of the
#  "hydra_writer" account (from Docker Secrets) into /run/hydra-vector/ — a tmpfs
#  folder that exists only in the container's memory. vector.toml reads them
#  through the "directory" secret backend (SECRET[hydra.<name>]).
# =============================================================================
set -eu

SECRETS_DIR=/run/hydra-vector

if [ ! -s /run/secrets/ch_writer_password ]; then
  echo "[hydra] ERROR: /run/secrets/ch_writer_password is missing or empty" >&2
  exit 1
fi
if [ -z "${CLICKHOUSE_HOST:-}" ]; then
  # ClickHouse is not set up yet (skipped in install.sh). Vector still receives logs
  # and keeps them in its disk buffer (up to 1 GB) until ClickHouse is entered (option 1).
  echo "[hydra] WARNING: CLICKHOUSE_HOST is not set — logs wait in the buffer" >&2
  CLICKHOUSE_HOST="clickhouse-not-configured.invalid"
fi

umask 077
mkdir -p "${SECRETS_DIR}"
CH_SCHEME=http; [ "${CLICKHOUSE_SECURE:-false}" = "true" ] && CH_SCHEME=https
printf '%s://%s:%s' "${CH_SCHEME}" "${CLICKHOUSE_HOST}" "${CLICKHOUSE_HTTP_PORT:-8123}" > "${SECRETS_DIR}/clickhouse_endpoint"
# Internal CA certificates (certs/trusted/) for HTTPS to the Storage server
if ls /etc/hydra/trusted/*.crt /etc/hydra/trusted/*.pem >/dev/null 2>&1; then
  cat /etc/ssl/certs/ca-certificates.crt /etc/hydra/trusted/*.crt /etc/hydra/trusted/*.pem > "${SECRETS_DIR}/ca-bundle.pem" 2>/dev/null || true
  export SSL_CERT_FILE="${SECRETS_DIR}/ca-bundle.pem"
fi
tr -d '\r\n' < /run/secrets/ch_writer_password > "${SECRETS_DIR}/clickhouse_writer_password"

# Password for the internal inputs 8688/8689 (AI reports from the portal, alert states from hydra-intake)
if [ -s /run/secrets/vector_ingest_password ]; then
  tr -d '\r\n' < /run/secrets/vector_ingest_password > "${SECRETS_DIR}/ingest_password"
else
  echo "[hydra] ERROR: /run/secrets/vector_ingest_password is missing — run: hydra update" >&2
  exit 1
fi

# -----------------------------------------------------------------------------
#  Log sources guard (.env, applied with hydra update):
#    LOG_SOURCE_CIDRS            who may send syslog/JSON logs (empty = everyone)
#    LOG_MAX_PER_MIN_PER_SOURCE  max messages per minute from ONE sender (0 = no limit)
#  Anything else is dropped before it reaches ClickHouse and the AI.
# -----------------------------------------------------------------------------
GUARD_CONF="${SECRETS_DIR}/guard.toml"
cidrs=""
for c in $(printf '%s' "${LOG_SOURCE_CIDRS:-}" | tr ',' ' '); do
  if ! printf '%s' "${c}" | grep -Eq '^[0-9A-Fa-f:.]+(/[0-9]{1,3})?$'; then
    echo "[hydra] WARNING: LOG_SOURCE_CIDRS: '${c}' is not an IP or CIDR — ignored" >&2
    continue
  fi
  case "${c}" in
    */*) ;;
    *:*) c="${c}/128" ;;
    *)   c="${c}/32" ;;
  esac
  cidrs="${cidrs:+${cidrs}, }\"${c}\""
done
# Hydra's own test logs (hydra diag, hydra test links) come from the Docker gateway
if [ -n "${cidrs}" ] && printf '%s' "${HYDRA_DOCKER_NET:-}" | grep -Eq '^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'; then
  cidrs="${cidrs}, \"${HYDRA_DOCKER_NET}.0/24\", \"127.0.0.0/8\""
fi
limit="${LOG_MAX_PER_MIN_PER_SOURCE:-30000}"
printf '%s' "${limit}" | grep -Eq '^[0-9]+$' || limit=30000
{
  echo '[transforms.log_allow]'
  echo 'type = "filter"'
  echo 'inputs = ["syslog_udp", "syslog_tcp", "http_logs"]'
  if [ -n "${cidrs}" ]; then
    echo "condition = 'ip_cidr_contains([${cidrs}], string(.source_ip) ?? \"\") ?? false'"
    echo "[hydra] Logs accepted only from: ${cidrs}" >&2
  else
    echo "condition = 'true'"
  fi
  echo ''
  echo '[transforms.log_guard]'
  if [ "${limit}" -gt 0 ]; then
    echo 'type = "throttle"'
    echo 'inputs = ["log_allow"]'
    echo 'key_field = "{{ source_ip }}"'
    echo "threshold = ${limit}"
    echo 'window_secs = 60'
  else
    echo 'type = "filter"'
    echo 'inputs = ["log_allow"]'
    echo "condition = 'true'"
  fi
} > "${GUARD_CONF}"

# -----------------------------------------------------------------------------
#  Noise filter (.env LOG_MIN_SEVERITY, applied with hydra update): the lowest syslog
#  level that is KEPT — emerg alert crit err warning notice info debug (or 0-7).
#  Default info: systemd start/stop, reboots and most Linux messages are info.
# -----------------------------------------------------------------------------
case "$(printf '%s' "${LOG_MIN_SEVERITY:-info}" | tr '[:upper:]' '[:lower:]')" in
  0|emerg|emergency) min_sev=0 ;;
  1|alert)           min_sev=1 ;;
  2|crit|critical)   min_sev=2 ;;
  3|err|error)       min_sev=3 ;;
  4|warn|warning)    min_sev=4 ;;
  5|notice)          min_sev=5 ;;
  6|info|informational) min_sev=6 ;;
  7|debug|all)       min_sev=7 ;;
  *) echo "[hydra] WARNING: LOG_MIN_SEVERITY='${LOG_MIN_SEVERITY}' is not a syslog level — using info" >&2
     min_sev=6 ;;
esac
{
  echo ''
  echo '[transforms.drop_noise]'
  echo 'type = "filter"'
  echo 'inputs = ["normalize_logs"]'
  echo "condition = '(to_int(.severity) ?? 7) <= ${min_sev}'"
} >> "${GUARD_CONF}"
echo "[hydra] Logs kept from level ${min_sev} (0 emerg … 7 debug) and more severe" >&2

# -----------------------------------------------------------------------------
#  OPTIONAL: copy of the logs to an external SIEM (SIEM_ENABLED=true in .env)
#  A separate config is written only when the SIEM is on and the address is valid, so
#  a wrong or unreachable address NEVER stops Vector or the main flow:
#  the output has its own disk buffer that drops the newest events when it is full.
# -----------------------------------------------------------------------------
CONFIGS="--config /etc/vector/vector.toml --config ${GUARD_CONF}"
if [ "${SIEM_ENABLED:-false}" = "true" ]; then
  if printf '%s' "${SIEM_ENDPOINT:-}" | grep -Eq '^[A-Za-z0-9._-]+:[0-9]{1,5}$'; then
    SIEM_CONF="${SECRETS_DIR}/siem.toml"
    {
      echo '[sinks.siem]'
      echo 'type = "socket"'
      echo 'inputs = ["normalize_logs"]'
      echo 'mode = "tcp"'
      echo "address = \"${SIEM_ENDPOINT}\""
      echo 'encoding.codec = "json"'
      echo 'framing.method = "newline_delimited"'
      echo 'buffer.type = "disk"'
      echo 'buffer.max_size = 536870912'
      echo 'buffer.when_full = "drop_newest"'
      echo 'healthcheck.enabled = false'
      if [ "${SIEM_PROTOCOL:-tcp}" = "tls" ]; then
        echo 'tls.enabled = true'
        echo 'tls.verify_certificate = true'
        echo 'tls.verify_hostname = true'
        if [ -n "${SIEM_CA_FILE:-}" ] && [ -f "/etc/hydra/trusted/${SIEM_CA_FILE}" ]; then
          echo "tls.ca_file = \"/etc/hydra/trusted/${SIEM_CA_FILE}\""
        fi
      fi
    } > "${SIEM_CONF}"
    CONFIGS="${CONFIGS} --config ${SIEM_CONF}"
    echo "[hydra] SIEM: log copy goes to ${SIEM_ENDPOINT} (${SIEM_PROTOCOL:-tcp}, JSON lines)" >&2
  else
    echo "[hydra] WARNING: SIEM_ENABLED=true, but SIEM_ENDPOINT is not host:port — SIEM skipped" >&2
  fi
fi

# shellcheck disable=SC2086  # CONFIGS are separate arguments on purpose
exec /usr/bin/vector ${CONFIGS}
