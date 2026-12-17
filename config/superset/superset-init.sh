#!/bin/sh
# =============================================================================
#  Superset — jednokratna inicijalizacija (kontejner "superset-init")
# =============================================================================
#  1. Kreira/ažurira šemu metapodataka u PostgreSQL-u
#  2. Kreira administratora (AD korisničko ime iz HYDRA_ADMIN_USER)
#  3. Inicijalizuje uloge i dozvole
#  4. Registruje ClickHouse (Storage server) kao izvor podataka "Hydra ClickHouse"
#
#  Bezbedno je pokretati više puta (idempotentno).
# =============================================================================
set -eu

echo "[hydra] Superset: migracija baze metapodataka..."
superset db upgrade

echo "[hydra] Superset: administrator '${HYDRA_ADMIN_USER}'..."
# Lozinka nije potrebna (prijava ide preko Authelia/AD), ali je Superset
# zahteva — postavlja se nasumična vrednost koja se nigde ne čuva.
RANDOM_PW="$(python -c 'import secrets; print(secrets.token_hex(32))')"
superset fab create-admin \
  --username "${HYDRA_ADMIN_USER}" \
  --firstname "Hydra" \
  --lastname "Admin" \
  --email "${HYDRA_ADMIN_USER}@${HYDRA_DOMAIN}" \
  --password "${RANDOM_PW}" || echo "[hydra] Administrator already exists — skipping."
unset RANDOM_PW

echo "[hydra] Superset: uloge i dozvole..."
superset init

if [ -z "${CLICKHOUSE_HOST:-}" ]; then
  echo "[hydra] ClickHouse is not configured yet — skipping registration (option 1 once it is set)."
  echo "[hydra] Superset initialization finished."
  exit 0
fi
echo "[hydra] Superset: registracija ClickHouse baze 'Hydra ClickHouse'..."
CH_RO_PASSWORD="$(tr -d '\r\n' < /run/secrets/ch_ro_password)"
superset set-database-uri \
  --database_name "Hydra ClickHouse" \
  --uri "clickhousedb://hydra_ro:${CH_RO_PASSWORD}@${CLICKHOUSE_HOST}:${CLICKHOUSE_HTTP_PORT:-8123}/hydra" \
  || echo "[hydra] UPOZORENJE: ClickHouse nije registrovan (Storage server nedostupan?). Pokreni ponovo: docker compose up superset-init"
unset CH_RO_PASSWORD

echo "[hydra] Superset initialization finished."
