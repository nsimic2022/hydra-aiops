#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Move this server to Hydra 2.0 (one time). The git history on GitHub was replaced by
# DESC: one commit, so the old "hydra update" cannot follow it. This switches the checkout to
# DESC: version 2.0 and then runs "hydra update". .env, secrets, certificates, runtime data and
# DESC: databases are not touched. Files you changed by hand are listed and nothing is done.

set -uo pipefail
dir="$(dirname "$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")")"
g() { git -C "${dir}" -c safe.directory="${dir}" "$@"; }

g fetch -q origin main || { echo "No connection to GitHub — nothing was changed."; exit 1; }
if g merge-base HEAD FETCH_HEAD >/dev/null 2>&1; then
  echo "This server already follows the current history — just run: hydra update"
  exit 0
fi
dirty="$(g status --porcelain --untracked-files=no)"
if [[ -n "${dirty}" ]]; then
  echo "These tracked files were changed on this server:"
  printf '%s\n' "${dirty}" | sed 's/^/    /'
  echo "Save or revert them first (git -C ${dir} diff shows the changes). Nothing was changed."
  exit 1
fi
old="$(g rev-parse --short HEAD)"
g tag -f "before-2.0-${old}" HEAD >/dev/null
g reset --hard --quiet FETCH_HEAD || { echo "git reset failed — nothing else was changed."; exit 1; }
echo "Switched: ${old} → $(g log -1 --format='%h %s')   (old version kept locally as tag before-2.0-${old})"
echo
exec "${dir}/hydra" update
