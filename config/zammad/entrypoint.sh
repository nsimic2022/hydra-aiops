#!/bin/bash
# =============================================================================
#  Zammad — Hydra's start wrapper around Zammad's own entrypoint
# =============================================================================
#  Zammad reads its database and Redis passwords from environment variables. Hydra keeps
#  every password in Docker Secrets, so this wrapper reads them from /run/secrets/ at start
#  (they never appear in .env, in "docker inspect" or in the process list) and then hands
#  over to Zammad's unchanged entrypoint. A service without the secrets (nginx) just starts.
# =============================================================================
set -euo pipefail

if [[ -r /run/secrets/pg_zammad_password ]]; then
  POSTGRESQL_PASS="$(cat /run/secrets/pg_zammad_password)"
  export POSTGRESQL_PASS
fi
if [[ -r /run/secrets/redis_password ]]; then
  # Hydra's Redis, database 5 (Authelia and NetBox use their own numbers); the password is hex
  REDIS_URL="redis://:$(cat /run/secrets/redis_password)@redis:6379/5"
  export REDIS_URL
fi

exec /opt/zammad/bin/docker-entrypoint "$@"
