#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Cleans the logs/ folder: the old reports Hydra wrote there (ai-report-*,
# DESC: loadtest-report-*, ai-report-loadtest-*, loadtest-finish.log). The newest report of each
# DESC: kind stays. Everything deleted goes first into one archive in BACKUP_DIR. Files with other
# DESC: names are only listed, never touched. Each deleted file is printed.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }

logs="${dir}/logs"
if [[ ! -d "${logs}" ]]; then
  echo "== logs/ does not exist — nothing to clean."
  exit 0
fi

echo "== 1. What is in logs/ now"
n_all="$(find "${logs}" -maxdepth 1 -type f | wc -l)"
echo "  ${n_all} file(s), $(du -sh "${logs}" 2>/dev/null | cut -f1) in total"

# Hydra's own report names (written by: hydra ai report, hydra loadtest run/clean)
kinds=("ai-report-loadtest-*.txt" "loadtest-report-*.txt" "ai-report-[0-9]*h-*.txt")
del=()
for k in "${kinds[@]}"; do
  mapfile -t files < <(find "${logs}" -maxdepth 1 -type f -name "${k}" -printf '%T@ %p\n' | sort -n | cut -d' ' -f2-)
  [[ "${#files[@]}" -gt 1 ]] && del+=("${files[@]:0:${#files[@]}-1}")   # all but the newest
done
# the background log of the finish-run watcher: older than 1 day = no run is using it
find "${logs}" -maxdepth 1 -type f -name 'loadtest-finish.log' -mtime +0 | grep -q . \
  && del+=("${logs}/loadtest-finish.log")

echo "== 2. Kept"
keep_n=0
while IFS= read -r f; do
  printf '%s\n' "${del[@]}" | grep -qxF "${f}" && continue
  keep_n=$((keep_n + 1))
  echo "  ${f#"${dir}/"}"
done < <(find "${logs}" -maxdepth 1 -type f | sort)
[[ "${keep_n}" -eq 0 ]] && echo "  (nothing)"

echo "== 3. Not Hydra's names (only shown, never deleted — tell Claude if they should go)"
other=0
while IFS= read -r f; do
  b="$(basename "${f}")"
  case "${b}" in ai-report-*.txt|loadtest-report-*.txt|loadtest-finish.log) continue ;; esac
  other=$((other + 1)); echo "  ${f#"${dir}/"}"
done < <(find "${logs}" -mindepth 1 -maxdepth 1 | sort)
[[ "${other}" -eq 0 ]] && echo "  (none)"

if [[ "${#del[@]}" -eq 0 ]]; then
  echo "== 4. Nothing old to delete."
  exit 0
fi

echo "== 4. Archive first (${#del[@]} file(s))"
bdir="$(envv BACKUP_DIR)"; bdir="${bdir:-/var/backups/hydra}"
mkdir -p "${bdir}" && chmod 700 "${bdir}"
arch="${bdir}/old-logs-$(date +%Y%m%d-%H%M%S).tar.gz"
rel=(); for f in "${del[@]}"; do rel+=("${f#"${logs}/"}"); done
if ! ( umask 077; tar -C "${logs}" -czf "${arch}" -- "${rel[@]}" ); then
  echo "  could not write ${arch} — NOTHING deleted"
  exit 1
fi
echo "  ${arch} ($(du -h "${arch}" | cut -f1))"

echo "== 5. Deleted"
for f in "${del[@]}"; do
  rm -f -- "${f}" && echo "  ${f#"${dir}/"}"
done
echo "== Done: logs/ now $(find "${logs}" -maxdepth 1 -type f | wc -l) file(s), $(du -sh "${logs}" | cut -f1). Delete the archive when you no longer need it."
