#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only: where did the load test problems get lost? Counts the last 3 hours of
# DESC: lt- problems at every step: Zabbix (problems it created, media sends that failed),
# DESC: hydra-intake (what it received), ClickHouse (alert_events). Changes nothing, no keys.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
dc() { docker compose --env-file .env "$@"; }

echo "== 1. Hydra version"
echo "  git: $(git log --oneline -1 2>/dev/null)"

echo "== 2. Zabbix: lt- problems it created, and its webhook sends (last 3 h, read-only API)"
dc exec -T -w /app portal python - <<'PY' 2>&1 | sed 's/^/  /'
import time
from collections import Counter
from zabbix_sync import zbx_api
since = int(time.time()) - 3 * 3600
groups = zbx_api("hostgroup.get", {"output": ["groupid", "name"], "filter": {"name": ["Hydra loadtest"]}}) or []
if not groups:
    print("test group 'Hydra loadtest' not visible to Hydra's read token")
gid = [g["groupid"] for g in groups]
ev = zbx_api("event.get", {"output": ["eventid", "severity", "value", "name"], "source": 0, "object": 0,
                           "groupids": gid, "time_from": since, "value": 1}) or []
print(f"problem events: {len(ev)}  by level: {dict(sorted(Counter(e['severity'] for e in ev).items()))}  (0=n/c 1=info 2=warn 3=avg 4=high 5=dis)")
al = zbx_api("alert.get", {"output": ["alertid", "eventid", "status", "error", "retries", "mediatypeid"],
                           "groupids": gid, "time_from": since}) or []
st = Counter(a["status"] for a in al)
print(f"media sends: {len(al)}  sent ok: {st.get('1', 0)}  failed: {st.get('2', 0)}  still trying: {st.get('0', 0) + st.get('3', 0)}")
errs = Counter((a.get("error") or "")[:150] for a in al if a["status"] == "2")
for e, n in errs.most_common(5):
    print(f"  failed x{n}: {e}")
sent_ev = {a["eventid"] for a in al}
no_send = [e for e in ev if e["eventid"] not in sent_ev]
print(f"problems with NO media send at all: {len(no_send)}  by level: {dict(sorted(Counter(e['severity'] for e in no_send).items()))}")
for e in no_send[:3]:
    print(f"  e.g. level {e['severity']}: {e['name'][:70]}")
PY

echo "== 3. hydra-intake: what it received (lt- hosts, last 3 h)"
dc exec -T intake python - <<'PY' 2>&1 | sed 's/^/  /'
import sqlite3, time
c = sqlite3.connect("file:/data/intake.db?mode=ro", uri=True)
since = time.time() - 3 * 3600
print("events by last state:", dict(c.execute("SELECT status, COUNT(*) FROM events WHERE host LIKE 'lt-%' AND updated>? GROUP BY status", (since,)).fetchall()))
print("asked the AI for:", c.execute("SELECT COUNT(*) FROM events WHERE host LIKE 'lt-%' AND asked=1 AND updated>?", (since,)).fetchone()[0])
print("jobs still waiting:", dict(c.execute("SELECT kind, COUNT(*) FROM jobs GROUP BY kind").fetchall()))
PY
echo "  its warnings / errors:"
dc logs --since 3h --no-log-prefix intake 2>&1 | grep -viE 'listening on' | tail -n 8 | sed 's/^/    /'

echo "== 4. ClickHouse: alert_events of lt- hosts (last 3 h)"
dc exec -T -w /app portal python - <<'PY' 2>&1 | sed 's/^/  /'
from core import _ch_query
r = _ch_query("""SELECT status, count() AS rows, uniqExact(zabbix_event_id) AS events FROM hydra.alert_events
  WHERE host LIKE 'lt-%' AND received_at > now() - INTERVAL 3 HOUR GROUP BY status FORMAT JSON""", {})
print(r if r is None else [(x["status"], int(x["rows"]), int(x["events"])) for x in r])
PY
echo "== Done (nothing was changed)"
