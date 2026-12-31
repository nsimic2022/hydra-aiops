"""Hydra portal — incidents: Open incidents: the last state of each Zabbix event in hydra.alert_events (however old), with the saved AI
analysis, counts per Zabbix level, silent log sources (Log Source Alert), the 90-day search and saved reports."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
import log_anomaly            # log_anomaly.py: unusual logs per device (new, surge, stopped; Drain3)

from core import (
    CH_MAX_BYTES,
    ENV,
    _ch_query,
    http_probe,
    snapshot,
)
from unusual import (
    anomaly_findings,
)


# Current incidents: Zabbix events whose last state is "firing" (however old: up to the 730-day retention),
# with the newest HolmesGPT analysis for the same Zabbix event. Most severe and newest first.
#
# The level is shown with the Zabbix name (disaster, high, average, warning, information,
# not classified). The severity class merges Average and Warning, so the zabbix_severity column
# is used (sent by the Hydra webhook); for older records the level is derived from the class.
_SEV_EXPR = """multiIf(
    lower(zs) IN ('disaster', 'high', 'average', 'warning', 'information', 'not classified'), lower(zs),
    ks = 'critical', 'disaster', ks = 'high', 'high', ks = 'warning', 'warning',
    ks = 'info', 'information', 'not classified')"""

# State = the LAST row received (received_at, then event_time): acknowledged = still open
# (an update from Zabbix), suppressed = hidden, resolved = gone. Test messages (no numeric id) never show.
_ACTIVE_SQL = """
  SELECT zabbix_event_id,
         argMax(alert_name, (received_at, event_time))        AS alert_name,
         argMax(host, (received_at, event_time))              AS host,
         argMax(host_ip, (received_at, event_time))           AS host_ip,
         argMax(zabbix_trigger_id, (received_at, event_time)) AS trigger_id,
         argMax(environment, (received_at, event_time))       AS environment,
         argMax(severity, (received_at, event_time))          AS ks,
         argMax(zabbix_severity, (received_at, event_time))   AS zs,
         argMax(status, (received_at, event_time))            AS last_status,
         {ack_cols}
         minIf(event_time, status = 'firing')  AS started_at,
         max(event_time)                       AS last_seen,
         -- Repeat key: the same Zabbix trigger (or the same host + alert name)
         if(trigger_id != '', trigger_id, concat(host, '|', alert_name)) AS rep_key
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 730 DAY AND match(zabbix_event_id, '^[0-9]+$'){dismissed}
  GROUP BY zabbix_event_id
  HAVING last_status IN ('firing', 'acknowledged')
"""
# Columns update_action/event_ack/ack_user (hydra update adds them); an older external
# ClickHouse without them still works, just without ACK.
_ACK_COLS = """argMax(event_ack, (received_at, event_time)) = 'Yes'                  AS ack,
         argMaxIf(ack_user, (received_at, event_time), ack_user != '')        AS ack_user,"""
_ACK_COLS_OLD = """0 AS ack, '' AS ack_user,"""

_INCIDENTS_SQL = """
SELECT
  e.zabbix_event_id                         AS id,
  e.alert_name                              AS name,
  e.host                                    AS host,
  e.host_ip                                 AS host_ip,
  e.trigger_id                              AS trigger_id,
  e.environment                             AS environment,
  e.ack                                     AS ack,
  e.ack_user                                AS ack_user,
  {sev}                                     AS sev,
  toUnixTimestamp(e.started_at)             AS started_ts,
  toUnixTimestamp(e.last_seen)              AS last_ts,
  p.occurrences                             AS occurrences,
  p.history                                 AS history,
  substring(r.ai_analysis, 1, 6000)         AS ai_analysis,
  toUnixTimestamp(r.ai_created_at)          AS ai_ts
FROM ({active}) AS e
LEFT JOIN
(
  -- How many times the same problem appeared in the last 30 days (and when, at most 8)
  SELECT rep_key,
         count()                                            AS occurrences,
         arraySlice(arrayReverseSort(groupArray(t)), 1, 8)  AS history
  FROM
  (
    SELECT if(zabbix_trigger_id != '', zabbix_trigger_id, concat(host, '|', alert_name)) AS rep_key,
           zabbix_event_id,
           toUnixTimestamp(min(event_time)) AS t
    FROM hydra.alert_events
    WHERE event_time > now() - INTERVAL 30 DAY AND status = 'firing' AND zabbix_event_id != ''
    GROUP BY rep_key, zabbix_event_id
  )
  GROUP BY rep_key
) AS p ON p.rep_key = e.rep_key
LEFT JOIN
(
  SELECT zabbix_event_id,
         argMax(ai_analysis, created_at) AS ai_analysis,
         max(created_at)                 AS ai_created_at
  FROM hydra.ai_reports
  WHERE created_at > now() - INTERVAL 730 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
) AS r ON r.zabbix_event_id = e.zabbix_event_id
ORDER BY indexOf(['disaster', 'high', 'average', 'warning', 'information', 'not classified'], sev),
         e.started_at DESC
-- the newest 50 OF EACH LEVEL (not 50 in all): a click on a level tile always finds that level's incidents
LIMIT 50 BY sev
FORMAT JSON
"""

_COUNTS_SQL = """
SELECT {sev} AS sev, count() AS n
FROM ({active}) AS e
GROUP BY sev
FORMAT JSON
"""

SEVERITIES = ["disaster", "high", "average", "warning", "information", "not classified"]


_HAS_ACK = [True]       # False after a query failed because the columns are missing
_HAS_DISMISS = [True]   # False while the table hydra.incident_dismissals does not exist (older schema)
_DISMISSED = """
    AND zabbix_event_id NOT IN (SELECT zabbix_event_id FROM hydra.incident_dismissals)"""


def _incident_sql(template: str) -> str:
    """The incidents query, with or without the ACK columns and the Dismiss filter (older schemas)."""
    active = _ACTIVE_SQL.format(ack_cols=_ACK_COLS if _HAS_ACK[0] else _ACK_COLS_OLD,
                                dismissed=_DISMISSED if _HAS_DISMISS[0] else "")
    return template.format(active=active, sev=_SEV_EXPR.replace("zs", "e.zs").replace("ks", "e.ks"))


def _ch_rows(base: str, auth: str, template: str) -> list[dict[str, Any]] | None:
    """Runs an incidents query as hydra_ro; on an older schema it retries without the missing columns. None = failed."""
    query = urllib.parse.urlencode({"query": _incident_sql(template)})
    ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"},
                                      max_bytes=CH_MAX_BYTES)
    if not ok and _HAS_ACK[0] and (b"event_ack" in body or b"ack_user" in body):
        _HAS_ACK[0] = False   # older schema: try again without the ACK columns
        return _ch_rows(base, auth, template)
    if not ok and _HAS_DISMISS[0] and b"incident_dismissals" in body:
        _HAS_DISMISS[0] = False   # older schema: no Dismiss filter
        return _ch_rows(base, auth, template)
    if not ok:
        return None
    try:
        return json.loads(body)["data"]
    except (ValueError, KeyError):
        return None


# Silent log sources: the device used to send logs (at least 6 of the last 24 hours),
# and now it has been silent longer than the threshold. Data: hydra.log_sources (Vector, BEFORE the noise filter).
# SILENT_LOG_MINUTES=0 turns the check off. The table does not exist → skipped quietly.
def _silent_minutes() -> int:
    """After how many minutes a regular log source counts as silent (SILENT_LOG_MINUTES, 0 = off)."""
    try:
        return max(0, int(ENV("SILENT_LOG_MINUTES", "60") or 60))
    except ValueError:
        return 60


_SILENT_SQL = """
SELECT host,
       any(source_ip)                               AS ip,
       toUnixTimestamp(max(minute))                 AS last_ts,
       dateDiff('minute', max(minute), now())       AS silent_min,
       sum(events)                                  AS events_24h
FROM hydra.log_sources
WHERE minute > now() - INTERVAL 1 DAY
GROUP BY host
HAVING uniqExact(toStartOfHour(minute)) >= 6 AND silent_min >= %d
ORDER BY silent_min DESC
LIMIT 50
FORMAT JSON
"""


def fetch_silent_sources(base: str, auth: str) -> list[dict[str, Any]]:
    """Devices that used to send logs and went silent → Log Source Alert cards in INCIDENTS."""
    thr = _silent_minutes()
    if thr == 0:
        return []
    query = urllib.parse.urlencode({"query": _SILENT_SQL % thr})
    ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"},
                                      max_bytes=CH_MAX_BYTES)
    if not ok:
        return []
    try:
        rows = json.loads(body)["data"]
    except (ValueError, KeyError):
        return []
    out = []
    for r in rows:
        host = str(r.get("host", ""))
        mins = int(r.get("silent_min") or 0)
        last = int(r.get("last_ts") or 0)
        out.append({
            "id": f"silent:{host}",
            "kind": "silent",
            "name": f"No logs received from {host} for {mins} min",
            "host": host,
            "host_ip": str(r.get("ip") or ""),
            "trigger_id": "",
            "environment": "",
            "severity": "warning",
            "started_ts": last + thr * 60,
            "last_ts": last,
            "occurrences": 1,
            "history": [],
            "ai_analysis": "",
            "ai_ts": 0,
            "silent_min": mins,
            "events_24h": int(r.get("events_24h") or 0),
        })
    return out


# Whether the last read of the open incidents worked: an empty list must not look like "nothing is open"
INCIDENTS_READ: dict[str, bool] = {"ok": True}


def fetch_incidents(base: str, auth: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """The open incidents (last state of each Zabbix event, however old) with their analysis, counts per level, silent sources."""
    rows = _ch_rows(base, auth, _INCIDENTS_SQL)
    INCIDENTS_READ["ok"] = rows is not None
    rows = rows or []
    out = []
    for r in rows:
        ai_ts = int(r.get("ai_ts") or 0)
        out.append({
            "id": str(r.get("id", "")),
            "name": str(r.get("name", "")),
            "host": str(r.get("host", "")),
            "host_ip": str(r.get("host_ip") or ""),
            "trigger_id": str(r.get("trigger_id") or ""),
            "environment": str(r.get("environment") or ""),
            "ack": bool(int(r.get("ack") or 0)),
            "ack_user": str(r.get("ack_user") or ""),
            "severity": str(r.get("sev", "not classified")),
            "started_ts": int(r.get("started_ts") or 0),
            "last_ts": int(r.get("last_ts") or 0),
            "occurrences": int(r.get("occurrences") or 1),
            "history": [int(t) for t in (r.get("history") or []) if str(t).isdigit()][:8],
            # Without an analysis LEFT JOIN returns an empty string and 1970 → treated as "none"
            "ai_analysis": str(r.get("ai_analysis") or "") if ai_ts > 0 else "",
            "ai_ts": ai_ts if ai_ts > 0 else 0,
        })
    counts = {k: 0 for k in SEVERITIES}
    for r in _ch_rows(base, auth, _COUNTS_SQL) or []:
        if r.get("sev") in counts:
            counts[r["sev"]] = int(r.get("n") or 0)
    # Silent log sources go to the end of the list, as Warning
    silent = fetch_silent_sources(base, auth)
    out.extend(silent)
    counts["warning"] = counts.get("warning", 0) + len(silent)
    # Unusual logs (new kind of record, surge, stopped record) — computed by anomaly_loop, not here
    now = time.time()
    for f in anomaly_findings():
        card = log_anomaly.as_incident(f, now)
        out.append(card)
        counts[card["severity"]] = counts.get(card["severity"], 0) + 1
    return out, counts


def incidents_search(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Open, resolved and closed incidents of the last 90 days (hydra.alert_events) + whether an AI report exists."""
    text = (q.get("q") or "").strip()[:200]
    if len(text) < 2:
        return 400, {"error": "type at least 2 characters"}
    k = "(received_at, event_time)"
    # aliases differ from the column names (an alias equal to a column would turn WHERE into an aggregate)
    rows = _ch_query(f"""SELECT zabbix_event_id AS ev, argMax(alert_name, {k}) AS nm, argMax(host, {k}) AS hst,
        argMax(host_ip, {k}) AS ipa, argMax(zabbix_severity, {k}) AS zsev, argMax(severity, {k}) AS ksev,
        argMax(status, {k}) AS st, toUnixTimestamp(min(event_time)) AS started,
        toUnixTimestamp(max(event_time)) AS last
        FROM hydra.alert_events
        WHERE received_at > now() - INTERVAL 90 DAY AND match(zabbix_event_id, '^[0-9]+$')
          AND (positionCaseInsensitiveUTF8(alert_name, {{q:String}}) > 0 OR positionCaseInsensitiveUTF8(host, {{q:String}}) > 0
               OR zabbix_event_id = {{q:String}} OR host_ip = {{q:String}})
        GROUP BY zabbix_event_id ORDER BY last DESC LIMIT 100 FORMAT JSON""", {"q": text})
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.alert_events)"}
    rows = [{"id": r["ev"], "name": r["nm"], "host": r["hst"], "ip": r["ipa"], "zsev": r["zsev"], "ksev": r["ksev"],
             "status": r["st"], "started": r["started"], "last": r["last"]} for r in rows]
    ids = [r["id"] for r in rows if str(r["id"]).isdigit()]
    reports: dict[str, int] = {}
    if ids:
        rep_rows = _ch_query(f"""SELECT zabbix_event_id AS id, toUnixTimestamp(max(created_at)) AS at FROM hydra.ai_reports
            WHERE zabbix_event_id IN ({','.join(repr(i) for i in ids)}) GROUP BY zabbix_event_id FORMAT JSON""") or []
        reports = {r["id"]: int(r["at"]) for r in rep_rows}
    open_ids = {str(i.get("id")) for i in snapshot().get("incidents") or []}
    sev_map = {"critical": "disaster", "high": "high", "warning": "warning", "info": "information", "low": "information"}
    out = []
    for r in rows:
        zsev = (r.get("zsev") or "").strip().lower() or sev_map.get((r.get("ksev") or "").lower(), "information")
        state = "open" if r["id"] in open_ids else ("resolved" if r["status"] in ("resolved", "ok") else
                                                    "closed" if r["status"] in ("suppressed", "acknowledged", "dismissed") else r["status"])
        out.append({"id": r["id"], "name": r["name"], "host": r["host"], "ip": r["ip"], "severity": zsev,
                    "state": state, "started": int(r["started"]), "last": int(r["last"]),
                    "report_at": reports.get(r["id"], 0)})
    return 200, {"results": out}


def _resolved_minutes() -> int:
    """How long a problem Zabbix resolved stays visible in INCIDENTS (RESOLVED_SHOW_MINUTES, 0-1440, default 60)."""
    try:
        return max(0, min(1440, int(ENV("RESOLVED_SHOW_MINUTES", "60") or 60)))
    except ValueError:
        return 60


def recently_resolved() -> list[dict[str, Any]]:
    """Problems Zabbix resolved in the last RESOLVED_SHOW_MINUTES, newest first, in the archive row format
    (INCIDENTS shows them under the open ones, greyed, with the saved AI report). [] when off or unreadable."""
    mins = _resolved_minutes()
    if not mins:
        return []
    k = "(received_at, event_time)"
    rows = _ch_query(f"""SELECT zabbix_event_id AS ev, argMax(alert_name, {k}) AS nm, argMax(host, {k}) AS hst,
        argMax(host_ip, {k}) AS ipa, argMax(zabbix_severity, {k}) AS zsev, argMax(severity, {k}) AS ksev,
        argMax(status, {k}) AS st, toUnixTimestamp(minIf(event_time, status = 'firing')) AS started,
        toUnixTimestamp(maxIf(event_time, status IN ('resolved', 'ok'))) AS resolved
        FROM hydra.alert_events
        WHERE event_time > now() - INTERVAL 2 DAY AND match(zabbix_event_id, '^[0-9]+$')
        GROUP BY zabbix_event_id
        HAVING st IN ('resolved', 'ok') AND resolved > toUnixTimestamp(now() - INTERVAL {{m:UInt16}} MINUTE)
        ORDER BY resolved DESC LIMIT 100 FORMAT JSON""", {"m": mins})
    if not rows:
        return []
    ids = [str(r["ev"]) for r in rows]
    rep = _ch_query("""SELECT zabbix_event_id AS id, toUnixTimestamp(max(created_at)) AS at FROM hydra.ai_reports
        WHERE has({ids:Array(String)}, zabbix_event_id) GROUP BY zabbix_event_id FORMAT JSON""", {"ids": "[" + ",".join(f"'{i}'" for i in ids) + "]"}) or []
    reports = {str(r["id"]): int(r["at"]) for r in rep}
    sev_map = {"critical": "disaster", "high": "high", "warning": "warning", "info": "information", "low": "information"}
    return [{"id": str(r["ev"]), "name": r["nm"], "host": r["hst"], "ip": r["ipa"],
             "severity": (r.get("zsev") or "").strip().lower() or sev_map.get((r.get("ksev") or "").lower(), "information"),
             "state": "resolved", "started": int(r["started"] or r["resolved"]), "last": int(r["resolved"]),
             "report_at": reports.get(str(r["ev"]), 0)} for r in rows]


def incident_report(event: str) -> tuple[int, dict[str, Any]]:
    """The saved AI analysis of one event (archive search in INCIDENTS)."""
    if not event.isdigit():
        return 400, {"error": "event id is a number"}
    rows = _ch_query("""SELECT argMax(ai_analysis, created_at) AS analysis, toUnixTimestamp(max(created_at)) AS at
        FROM hydra.ai_reports WHERE zabbix_event_id = {id:String} FORMAT JSON""", {"id": event})
    if rows is None:
        return 503, {"error": "ClickHouse is not available"}
    r = rows[0] if rows else {}
    return 200, {"analysis": r.get("analysis", ""), "at": int(r.get("at") or 0)}
