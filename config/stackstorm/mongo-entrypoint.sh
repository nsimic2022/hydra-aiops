#!/bin/bash
# =============================================================================
#  MongoDB za StackStorm — prijava lozinkom (korisnik "st2", samo baza "st2")
# =============================================================================
#  Radi i sa POSTOJEĆIM podacima: pri prvom pokretanju (ili kad se lozinka
#  promeni) Mongo se kratko podigne BEZ prijave, samo na 127.0.0.1 unutar
#  kontejnera, napravi/ažurira korisnika i ugasi se. Zatim se pokreće sa --auth.
#  Lozinka se čita iz Docker Secrets i ne pojavljuje se u argumentima procesa.
# =============================================================================
set -euo pipefail
PASS="$(tr -d '\r\n' < /run/secrets/st2_mongo_password 2>/dev/null || true)"
if [[ -z "${PASS}" ]]; then
  echo "[hydra] ERROR: /run/secrets/st2_mongo_password is missing or empty" >&2
  exit 1
fi
MARK=/data/db/.hydra-auth
WANT="$(printf '%s' "${PASS}" | sha256sum | cut -c1-64)"

if [[ "$(cat "${MARK}" 2>/dev/null || true)" != "${WANT}" ]]; then
  echo "[hydra] MongoDB: creating/updating user st2 (one-time, localhost only)" >&2
  chown -R mongodb:mongodb /data/db 2>/dev/null || true
  gosu mongodb mongod --dbpath /data/db --bind_ip 127.0.0.1 --port 27017 \
    --fork --logpath /tmp/mongod-init.log >/dev/null
  for _ in $(seq 1 60); do
    mongosh --quiet --port 27017 --eval 'db.adminCommand("ping").ok' >/dev/null 2>&1 && break
    sleep 1
  done
  HYDRA_PW="${PASS}" mongosh --quiet --port 27017 --eval '
    const pw = process.env.HYDRA_PW;
    const roles = [{ role: "dbOwner", db: "st2" }];
    // Isti korisnik u bazama "st2" i "admin": radi bez obzira na to gde StackStorm
    // (pymongo authSource) traži korisnika. Prava su u oba slučaja samo na bazi st2.
    for (const name of ["st2", "admin"]) {
      const d = db.getSiblingDB(name);
      if (d.getUser("st2")) { d.updateUser("st2", { pwd: pw, roles: roles }); print(name + ": updated"); }
      else { d.createUser({ user: "st2", pwd: pw, roles: roles }); print(name + ": created"); }
    }
  ' >&2
  gosu mongodb mongod --dbpath /data/db --shutdown >/dev/null
  printf '%s' "${WANT}" > "${MARK}"
  chown mongodb:mongodb "${MARK}"; chmod 600 "${MARK}"
fi
unset PASS WANT
exec docker-entrypoint.sh mongod --auth --bind_ip_all
