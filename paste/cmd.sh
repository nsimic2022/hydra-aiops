#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: StackStorm services still use the old MongoDB settings (without password)
# OPIS: because the previous update stopped before restarting them.
# OPIS: Checks that the config has the st2 user, restarts the StackStorm services
# OPIS: (not mongo/rabbitmq/redis, about 1 min), then checks the StackStorm login.

set -e
conf=runtime/stackstorm/st2.docker.conf
if ! grep -q '^username = st2' "${conf}"; then
  echo "${conf} has no MongoDB user — run: hydra update"; exit 1
fi
if grep -q '__ST2_MONGO_PASSWORD__' "${conf}"; then
  echo "${conf} still has the placeholder — run: hydra update"; exit 1
fi
echo "Config OK: MongoDB user st2 with password"
mapfile -t svcs < <(docker compose --env-file .env ps --services --status running | grep '^st2' | grep -vE 'mongo|rabbitmq|redis' | sort)
echo "Restarting: ${svcs[*]}"
docker compose --env-file .env restart "${svcs[@]}"
echo "Waiting 60 s for StackStorm to start ..."
sleep 60
echo
echo "MongoDB auth errors after restart (should be 0):"
docker compose --env-file .env logs --since 1m 2>/dev/null | grep -c 'requires authentication' || true
echo
"$HYDRA" diag quick
