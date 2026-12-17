#!/bin/sh
# =============================================================================
#  RabbitMQ za StackStorm — korisnik "hydra" sa generisanom lozinkom (bez "guest")
# =============================================================================
#  Lozinka se čita iz Docker Secrets tek pri pokretanju (nije u .env ni u
#  "docker inspect"). RabbitMQ sam čita RABBITMQ_DEFAULT_USER/PASS i pravi tog
#  korisnika pri prvom pokretanju čvora (fiksan hostname: st2-rabbitmq).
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
