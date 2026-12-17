#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Runs hydra diag quick and shows only the FAILED checks (lines with x),
# OPIS: plus the last line (number of failed checks and warnings). Changes nothing.

out="$("$HYDRA" diag quick 2>&1 | sed 's/\x1b\[[0-9;]*m//g')"
echo
echo "== Failed checks =="
fails="$(grep -E '^ +x ' <<< "${out}" || true)"
if [[ -n "${fails}" ]]; then printf '%s\n' "${fails}"; else echo "  none — all checks passed"; fi
echo
grep -E '^Done:' <<< "${out}" || true
