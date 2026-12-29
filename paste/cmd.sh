#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check of the cloud AI key: why "hydra ai cloud" says "The cloud did not
# DESC: answer with models". Asks Google once with the saved key and prints the HTTP code and
# DESC: Google's own reason. Shows only the key's length, never the key. Changes nothing.

set -uo pipefail
dir="$(dirname "$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")")"
key_file="${dir}/secrets/ai_cloud_key"
url="$(grep -E '^AI_CLOUD_URL=' "${dir}/.env" 2>/dev/null | tail -n 1 | cut -d= -f2-)"
url="${url:-https://generativelanguage.googleapis.com/v1beta/openai}"

echo "== 1. Saved key"
if [[ -s "${key_file}" ]]; then
  len="$(tr -d '[:space:]' < "${key_file}" | wc -c)"
  start="$(head -c 4 "${key_file}")"
  echo "  length ${len} characters, starts with '${start}…'  (a Google AI Studio key: 39 characters, starts with 'AIza')"
  [[ "$(wc -c < "${key_file}")" != "${len}" ]] && echo "  note: the file has spaces or a line break around the key"
else
  echo "  no key saved (secrets/ai_cloud_key is empty) — paste it again in: hydra ai cloud"
fi

echo "== 2. Can this server reach Google?"
getent hosts generativelanguage.googleapis.com | head -n 1 | sed 's/^/  DNS: /' || echo "  DNS: the name does not resolve"
env | grep -iE '^(https?|no)_proxy=' | sed 's/=.*/=(set)/; s/^/  proxy: /' || echo "  proxy: none set"

echo "== 3. Google's answer with the saved key"
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -K - "${url}/models" \
       <<< "header = \"Authorization: Bearer $(tr -d '[:space:]' < "${key_file}" 2>/dev/null)\"" 2>&1)" || true
code="$(tail -n 1 <<< "${raw}")"; body="$(sed '$d' <<< "${raw}")"
echo "  URL ${url}/models → HTTP ${code}"
python3 - "${body}" <<'PY'
import json, sys
raw = sys.argv[1]
try:
    d = json.loads(raw)
except ValueError:
    print("  answer: " + raw[:300].replace("\n", " "))
    sys.exit()
d = d[0] if isinstance(d, list) and d else d
if isinstance(d, dict) and d.get("data"):
    ids = sorted({m["id"].split("/")[-1] for m in d["data"]})
    print("  OK: %d models, e.g. %s" % (len(ids), ", ".join(i for i in ids if "flash" in i)[:200]))
else:
    e = d.get("error", {}) if isinstance(d, dict) else {}
    print("  Google says: %s (%s)" % (e.get("message", "?")[:300], e.get("status", "")))
PY
