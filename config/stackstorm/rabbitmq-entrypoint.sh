#!/bin/sh
# =============================================================================
#  RabbitMQ for StackStorm — user "hydra" with a generated password (no "guest")
# =============================================================================
#  The password is read from Docker Secrets only at start (it is not in .env or in
#  "docker inspect"). RabbitMQ reads RABBITMQ_DEFAULT_USER/PASS itself and creates that
#  user when the node starts for the first time (fixed hostname: st2-rabbitmq).
# =============================================================================
set -eu
pass="$(tr -d '\r\n' < /run/secrets/st2_rabbitmq_password 2>/dev/null || true)"
if [ -z "${pass}" ]; then
  echo "[hydra] ERROR: /run/secrets/st2_rabbitmq_password is missing or empty" >&2
  exit 1
fi
export RABBITMQ_DEFAULT_USER=hydra RABBITMQ_DEFAULT_PASS="${pass}"
unset pass
exec docker-entrypoint.sh rabbitmq-server
