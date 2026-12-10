#!/bin/sh
# =============================================================================
#  Keep API — wrapper entrypoint (Hydra AIOps)
# =============================================================================
#  Keep ne podržava *_FILE promenljive, pa ovaj skript:
#    1. učita tajne iz /run/secrets (Docker Secrets) u promenljive okruženja
#       ISKLJUČIVO ovog procesa (nisu u .env, ni u docker inspect),
#    2. napravi /tmp/hydra/providers.json (provisioning SMTP providera),
#    3. pokrene originalni Keep entrypoint i gunicorn (isto kao Dockerfile).
# =============================================================================
set -eu

read_secret() {
  # Vraća sadržaj tajne bez prelaza u novi red; prazno ako fajl ne postoji
  if [ -r "/run/secrets/$1" ]; then
    tr -d '\r\n' < "/run/secrets/$1"
  fi
}

# --- 1) Baza ----------------------------------------------------------------
# Lozinke koje generiše install.sh su heksadecimalne, pa nije potrebno URL-kodiranje.
PG_KEEP_PASSWORD="$(read_secret pg_keep_password)"
if [ -z "${PG_KEEP_PASSWORD}" ]; then
  echo "[hydra] GREŠKA: /run/secrets/pg_keep_password je prazan" >&2
  exit 1
fi
export DATABASE_CONNECTION_STRING="postgresql+psycopg2://keep:${PG_KEEP_PASSWORD}@${PG_HOST:-postgres}:${PG_PORT:-5432}/keep"
unset PG_KEEP_PASSWORD

# --- 2) API ključ za Zabbix webhook (uloga "webhook" = samo slanje alarma) ---
ZABBIX_KEY="$(read_secret keep_zabbix_api_key)"
if [ -n "${ZABBIX_KEY}" ]; then
  export KEEP_DEFAULT_API_KEYS="zabbix-webhook:webhook:${ZABBIX_KEY}"
fi
unset ZABBIX_KEY

# --- 3) SMTP provider ---------------------------------------------------------
# Keep zamenjuje vrednosti oblika "$(IME)" promenljivom okruženja IME, pa lozinka
# NE završava u JSON fajlu na disku — samo referenca na promenljivu.
HYDRA_SMTP_PASSWORD="$(read_secret smtp_password)"
export HYDRA_SMTP_PASSWORD

mkdir -p /tmp/hydra
umask 077
if [ -z "${SMTP_HOST:-}" ]; then
  # SMTP još nije podešen (preskočen u install.sh): bez SMTP providera.
  # Alarmi i arhiva rade; email se ne šalje dok se SMTP ne unese (Opcija 1).
  echo "[hydra] UPOZORENJE: SMTP_HOST nije podešen — email se ne šalje" >&2
  printf '{}\n' > /tmp/hydra/providers.json
else
{
  printf '{\n'
  printf '  "hydra-smtp": {\n'
  printf '    "type": "smtp",\n'
  printf '    "authentication": {\n'
  printf '      "smtp_server": "%s",\n' "${SMTP_HOST}"
  printf '      "smtp_port": %s,\n' "${SMTP_PORT:-587}"
  if [ -n "${SMTP_USER:-}" ] && [ -n "${HYDRA_SMTP_PASSWORD}" ]; then
    printf '      "smtp_username": "%s",\n' "${SMTP_USER}"
    printf '      "smtp_password": "$(HYDRA_SMTP_PASSWORD)",\n'
  fi
  printf '      "encryption": "%s"\n' "${SMTP_ENCRYPTION:-TLS}"
  printf '    }\n'
  printf '  }\n'
  printf '}\n'
} > /tmp/hydra/providers.json
fi

# --- 4) Pokretanje Keep-a -------------------------------------------------------
# Putanja zavisi od Python verzije u slici (npr. python3.13), zato je tražimo.
KEEP_PKG_DIR="$(ls -d /venv/lib/python3*/site-packages/keep 2>/dev/null | head -n 1)"
if [ -z "${KEEP_PKG_DIR}" ]; then
  echo "[hydra] GREŠKA: Keep paket nije pronađen u /venv" >&2
  exit 1
fi

exec "${KEEP_PKG_DIR}/entrypoint.sh" \
  gunicorn keep.api.api:get_app \
  -k uvicorn.workers.UvicornWorker \
  -c "${KEEP_PKG_DIR}/api/config.py" \
  --preload
