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
  echo "[hydra] GREŠKA: CLICKHOUSE_HOST nije postavljen (.env)" >&2
  exit 1
fi

umask 077
mkdir -p "${SECRETS_DIR}"
printf 'http://%s:%s' "${CLICKHOUSE_HOST}" "${CLICKHOUSE_HTTP_PORT:-8123}" > "${SECRETS_DIR}/clickhouse_endpoint"
tr -d '\r\n' < /run/secrets/ch_writer_password > "${SECRETS_DIR}/clickhouse_writer_password"

exec /usr/bin/vector --config /etc/vector/vector.toml
