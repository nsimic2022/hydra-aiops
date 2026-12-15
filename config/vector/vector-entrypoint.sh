#!/bin/sh
# =============================================================================
#  Vector — wrapper entrypoint (Hydra AIOps)
# =============================================================================
#  Vector 0.63 podrazumevano ne zamenjuje ${PROMENLJIVE} u konfiguraciji.
#  Zato ovaj skript pri pokretanju upisuje adresu ClickHouse-a i lozinku
#  naloga "hydra_writer" (iz Docker Secrets) u /run/hydra-vector/ — tmpfs
#  direktorijum koji postoji samo u memoriji kontejnera. vector.toml ih
#  čita preko "directory" secret backend-a (SECRET[hydra.<ime>]).
# =============================================================================
set -eu

SECRETS_DIR=/run/hydra-vector

if [ ! -s /run/secrets/ch_writer_password ]; then
  echo "[hydra] GREŠKA: /run/secrets/ch_writer_password ne postoji ili je prazan" >&2
  exit 1
fi
if [ -z "${CLICKHOUSE_HOST:-}" ]; then
  # ClickHouse još nije podešen (preskočen u install.sh). Vector ipak prima logove
  # i čuva ih u disk baferu (do 1 GB) dok se ClickHouse ne unese (Opcija 1).
  echo "[hydra] UPOZORENJE: CLICKHOUSE_HOST nije podešen — logovi čekaju u baferu" >&2
  CLICKHOUSE_HOST="clickhouse-not-configured.invalid"
fi

umask 077
mkdir -p "${SECRETS_DIR}"
printf 'http://%s:%s' "${CLICKHOUSE_HOST}" "${CLICKHOUSE_HTTP_PORT:-8123}" > "${SECRETS_DIR}/clickhouse_endpoint"
tr -d '\r\n' < /run/secrets/ch_writer_password > "${SECRETS_DIR}/clickhouse_writer_password"

# -----------------------------------------------------------------------------
#  OPCIONO: kopija logova spoljnom SIEM-u (SIEM_ENABLED=true u .env)
#  Pravi se poseban konfig samo kada je SIEM uključen i adresa ispravna, pa
#  pogrešna ili nedostupna adresa NIKADA ne zaustavlja Vector ni glavni tok:
#  izlaz ima sopstveni disk bafer koji, kada se napuni, odbacuje najnovije.
# -----------------------------------------------------------------------------
CONFIGS="--config /etc/vector/vector.toml"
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
    echo "[hydra] SIEM: kopija logova ide na ${SIEM_ENDPOINT} (${SIEM_PROTOCOL:-tcp}, JSON po redu)" >&2
  else
    echo "[hydra] UPOZORENJE: SIEM_ENABLED=true, ali SIEM_ENDPOINT nije u obliku host:port — SIEM preskočen" >&2
  fi
fi

# shellcheck disable=SC2086  # CONFIGS su namerno odvojeni argumenti
exec /usr/bin/vector ${CONFIGS}
