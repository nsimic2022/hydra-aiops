#!/bin/bash
# =============================================================================
#  PostgreSQL — first start: databases and accounts for the Hydra applications
# =============================================================================
#  Run by the official postgres image ONLY when the pg_data volume is empty.
#  Reads the passwords from Docker Secrets (/run/secrets/pg_<app>_password) and passes
#  them to psql as a variable, so they are never printed.
#
#  Every application gets its OWN database and its OWN account (owner of its own
#  database only) — Keep cannot read the NetBox database and vice versa.
# =============================================================================
set -euo pipefail

create_app_db() {
  local app="$1"
  local secret_file="/run/secrets/pg_${app}_password"

  if [[ ! -s "${secret_file}" ]]; then
    echo "[hydra-init] ERROR: missing ${secret_file}" >&2
    exit 1
  fi

  echo "[hydra-init] Creating account and database: ${app}"
  # The password is read INSIDE psql (\set ... `cat file`), so it never appears
  # in the process list or in command arguments. The file path is not secret.
  {
    printf '\\set pw `cat %s`\n' "${secret_file}"
    cat <<'EOSQL'
CREATE ROLE :"app" WITH LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE :"app" OWNER :"app" ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE :"app" FROM PUBLIC;
EOSQL
  } | psql -v ON_ERROR_STOP=1 \
           --username "${POSTGRES_USER}" \
           --dbname "${POSTGRES_DB}" \
           -v app="${app}"

  # PostgreSQL 15+: the "public" schema belongs to the database owner
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${app}" \
       -v app="${app}" <<'EOSQL'
ALTER SCHEMA public OWNER TO :"app";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
}

for app in netbox keep superset authelia rundeck zammad; do
  create_app_db "${app}"
done

echo "[hydra-init] Databases netbox, keep, superset, authelia, rundeck and zammad are ready."
