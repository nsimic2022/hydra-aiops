#!/bin/bash
# =============================================================================
#  MongoDB for StackStorm — password sign-in (user "st2", database "st2" only)
# =============================================================================
#  Works with EXISTING data too: on the first start (or when the password
#  changes) Mongo starts briefly WITHOUT sign-in, only on 127.0.0.1 inside the
#  container, creates/updates the user and stops. Then it starts with --auth.
#  The password is read from Docker Secrets and never appears in process arguments.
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
    // The same user in the "st2" and "admin" databases: works wherever StackStorm
    // (pymongo authSource) looks for the user. Rights are on the st2 database only in both cases.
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
