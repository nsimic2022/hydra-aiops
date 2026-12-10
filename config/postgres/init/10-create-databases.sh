#!/bin/bash
# =============================================================================
#  PostgreSQL — prvo pokretanje: baze i nalozi za Hydra aplikacije
# =============================================================================
#  Pokreće ga zvanična postgres slika SAMO kada je volume pg_data prazan.
#  Lozinke čita iz Docker Secrets (/run/secrets/pg_<app>_password) i prosleđuje
#  ih psql-u kao promenljivu, pa se nigde ne ispisuju.
#
#  Svaka aplikacija dobija SOPSTVENU bazu i SOPSTVENI nalog (vlasnik samo
#  svoje baze) — Keep ne može da čita NetBox bazu i obrnuto.
# =============================================================================
set -euo pipefail

create_app_db() {
  local app="$1"
  local secret_file="/run/secrets/pg_${app}_password"

  if [[ ! -s "${secret_file}" ]]; then
    echo "[hydra-init] GREŠKA: nedostaje ${secret_file}" >&2
    exit 1
  fi

  echo "[hydra-init] Kreiram nalog i bazu: ${app}"
  # Lozinka se čita UNUTAR psql-a (\set ... `cat fajl`), pa se ne pojavljuje
  # u listi procesa niti u argumentima komande. Putanja fajla nije tajna.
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

  # PostgreSQL 15+: šema "public" pripada vlasniku baze
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${app}" \
       -v app="${app}" <<'EOSQL'
ALTER SCHEMA public OWNER TO :"app";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
}

for app in netbox keep superset authelia rundeck; do
  create_app_db "${app}"
done

echo "[hydra-init] Baze netbox, keep, superset, authelia i rundeck su spremne."
