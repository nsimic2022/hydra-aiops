#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check: why an AI analysis with the cloud model sits at "step 1, thinking"
# DESC: for minutes. Times one short question to the cloud model (HTTP code, seconds, Google's
# DESC: reason) and shows HolmesGPT's and the portal's last cloud errors (429 / quota / timeout).
# DESC: Never shows the key. Changes nothing.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }
url="$(envv AI_CLOUD_URL)"; url="${url:-https://generativelanguage.googleapis.com/v1beta/openai}"
model="$(envv AI_CLOUD_MODEL)"

echo "== 1. Settings"
echo "  AI_CLOUD=$(envv AI_CLOUD)  model=${model}  AI_CLOUD_RPM=$(envv AI_CLOUD_RPM)  AI_CLOUD_RPD=$(envv AI_CLOUD_RPD)"
echo "  HOLMES_PORTAL_PARALLEL=$(envv HOLMES_PORTAL_PARALLEL)  AI_MAX_STEPS=$(envv AI_MAX_STEPS)"

echo "== 2. One short question to ${model} (straight from this server, at most 90 s)"
t0=$(date +%s)
raw="$(curl -sS --max-time 90 -w '\n%{http_code}' -H 'Content-Type: application/json' -K - "${url}/chat/completions" \
       -d "{\"model\": \"${model}\", \"max_tokens\": 20, \"messages\": [{\"role\": \"user\", \"content\": \"Answer with the word OK.\"}]}" \
       <<< "header = \"Authorization: Bearer $(tr -d '[:space:]' < secrets/ai_cloud_key)\"" 2>&1)" || true
code="$(tail -n 1 <<< "${raw}")"; raw="$(sed '$d' <<< "${raw}")"
echo "  HTTP ${code} after $(( $(date +%s) - t0 )) s"
python3 -c 'import json,sys
try:
    d = json.load(sys.stdin); d = d[0] if isinstance(d, list) else d
    e = d.get("error")
    if e:
        print("  Google says:", " ".join(str(e.get("message") or e.get("status")).split())[:400])
    else:
        print("  answer:", repr(((d.get("choices") or [{}])[0].get("message") or {}).get("content"))[:80])
except Exception:
    print("  not JSON:", sys.stdin.read()[:200] if False else "(no JSON answer)")' <<< "${raw}"

echo "== 3. HolmesGPT: last cloud errors (15 min)"
timeout -k 5 30 docker compose logs --no-color --since 15m holmes </dev/null 2>/dev/null \
  | grep -iE '429|rate.?limit|quota|RESOURCE_EXHAUSTED|timeout|timed out|NotFound|APIError|daily limit|busy' \
  | sed -E 's/(AIza)[A-Za-z0-9_-]+/\1…/g' | tail -n 12 | cut -c1-260 || true

echo "== 4. Portal: last cloud / AI lines (15 min)"
timeout -k 5 30 docker compose logs --no-color --since 15m portal </dev/null 2>/dev/null \
  | grep -iE 'cloud|429|quota|stopped|failed' | sed -E 's/(AIza)[A-Za-z0-9_-]+/\1…/g' | tail -n 12 | cut -c1-260 || true

echo "== 5. AI queue now"
timeout -k 5 30 "${hydra}" ai </dev/null 2>/dev/null | head -n 6
