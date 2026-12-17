#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Shows what uses the disk (Docker images, volumes, build cache, Hydra folders,
# OPIS: system logs). Read-only: deletes and changes NOTHING.

echo "== Disk =="
df -h / /var/lib/docker 2>/dev/null | awk 'NR==1 || !seen[$1]++'
echo
echo "== Docker (RECLAIMABLE = what could be freed) =="
docker system df
echo
echo "== Unused images (not used by any container) =="
docker images --filter dangling=true -q | wc -l | xargs echo "  dangling (<none>) images:"
docker image ls --format '{{.Repository}}:{{.Tag}} {{.Size}}' | sort > /tmp/hydra-imgs.$$
docker ps -a --format '{{.Image}}' | sort -u > /tmp/hydra-used.$$
grep -vFf /tmp/hydra-used.$$ /tmp/hydra-imgs.$$ | grep -v '<none>' | sed 's/^/  /' | head -20
rm -f /tmp/hydra-imgs.$$ /tmp/hydra-used.$$
echo
echo "== Hydra folder (largest) =="
du -sh ./* ./.git 2>/dev/null | sort -rh | head -8
echo
echo "== Largest Docker volumes =="
du -sh /var/lib/docker/volumes/* 2>/dev/null | sort -rh | head -8
echo
echo "== System logs =="
journalctl --disk-usage 2>/dev/null
du -sh /var/log 2>/dev/null
