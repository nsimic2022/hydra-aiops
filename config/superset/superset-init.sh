#!/bin/sh
# =============================================================================
#  Superset — one-time initialization (container "superset-init")
# =============================================================================
#  1. Creates/updates the metadata schema in PostgreSQL
#  2. Creates the administrator (AD user name from HYDRA_ADMIN_USER)
#  3. Initializes roles and permissions
#  4. Registers ClickHouse (Storage server) as the data source "Hydra ClickHouse"
#
#  Safe to run several times (idempotent).
# =============================================================================
set -eu

echo "[hydra] Superset: migrating the metadata database..."
superset db upgrade

echo "[hydra] Superset: administrator '${HYDRA_ADMIN_USER}'..."
# No password is needed (sign-in goes through Authelia/AD), but Superset
# requires one — a random value is set and never stored.
RANDOM_PW="$(python -c 'import secrets; print(secrets.token_hex(32))')"
superset fab create-admin \
  --username "${HYDRA_ADMIN_USER}" \
  --firstname "Hydra" \
  --lastname "Admin" \
  --email "${HYDRA_ADMIN_USER}@${HYDRA_DOMAIN}" \
  --password "${RANDOM_PW}" || echo "[hydra] Administrator already exists — skipping."
unset RANDOM_PW

echo "[hydra] Superset: roles and permissions..."
superset init

if [ -z "${CLICKHOUSE_HOST:-}" ]; then
  echo "[hydra] ClickHouse is not configured yet — skipping registration (option 1 once it is set)."
  echo "[hydra] Superset initialization finished."
  exit 0
fi
echo "[hydra] Superset: registering the ClickHouse database 'Hydra ClickHouse'..."
CH_RO_PASSWORD="$(tr -d '\r\n' < /run/secrets/ch_ro_password)"
superset set-database-uri \
  --database_name "Hydra ClickHouse" \
  --uri "clickhousedb://hydra_ro:${CH_RO_PASSWORD}@${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT:-8123}/hydra$([ "${CLICKHOUSE_SECURE:-false}" = "true" ] && printf '?secure=true')" \
  || echo "[hydra] WARNING: ClickHouse is not registered (Storage server unreachable?). Run again: docker compose up superset-init"
unset CH_RO_PASSWORD

echo "[hydra] Superset initialization finished."
