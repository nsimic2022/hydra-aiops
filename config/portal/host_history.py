"""History of a host: what Hydra already saw on it, for every alert question (full and light mode).

No ratings are needed: everything comes from what Hydra stored anyway (hydra.alert_events: every Zabbix state
change; hydra.ai_reports: every analysis). For a new alert the portal looks up, read-only:

* the same kind of alert on this host in the last HOST_HISTORY_HOURS (default 24): how many times, when the
  last one was, whether it flaps (3 or more within an hour);
* the newest earlier analysis of that kind on this host (its conclusion, whether an engineer rated it);
* other alerts on this host in the same hours;
* other hosts that got alerts within 5 minutes of this one (a switch, a rack, a site: a shared cause).

The AI gets it as a short section (one to four lines) and is asked to say whether this is a repeat or part of a
wider problem. Hydra also adds one line of these facts to the report, so a person sees it even if the AI does not
mention it. HOST_HISTORY=off turns it off.
"""
from __future__ import annotations

import time
from typing import Any

from core import ENV, _ch_query

HISTORY_MARK = "_Hydra history:"
_KIND = "replaceRegexpAll(lower({col}), '\\\\d+', '#')"

_EVENTS_SQL = f"""
SELECT zabbix_event_id AS ev, any(alert_name) AS name, toUnixTimestamp(min(event_time)) AS at,
       {_KIND.format(col='any(alert_name)')} = {_KIND.format(col='{name:String}')} AS same_kind
FROM hydra.alert_events
WHERE lower(host) = lower({{host:String}}) AND event_time > now() - INTERVAL {{hours:UInt16}} HOUR
  AND status = 'firing' AND zabbix_event_id != {{event:String}}
GROUP BY zabbix_event_id
ORDER BY at DESC
LIMIT 500
FORMAT JSON
"""

_NEAR_SQL = """
SELECT host, any(alert_name) AS name, toUnixTimestamp(min(event_time)) AS at
FROM hydra.alert_events
WHERE status = 'firing' AND lower(host) != lower({host:String})
  AND startsWith(lower(host), 'lt-') = startsWith(lower({host:String}), 'lt-')
  AND event_time BETWEEN fromUnixTimestamp({t:UInt32}) - INTERVAL 5 MINUTE AND fromUnixTimestamp({t:UInt32}) + INTERVAL 5 MINUTE
GROUP BY host
ORDER BY at
LIMIT 200
FORMAT JSON
"""

_TIME_SQL = """
SELECT toUnixTimestamp(min(event_time)) AS at FROM hydra.alert_events WHERE zabbix_event_id = {event:String} FORMAT JSON
"""

_LAST_SQL = f"""
SELECT r.ev AS ev, r.at AS at, r.txt AS analysis, rt.stars AS rating
FROM
(
    SELECT zabbix_event_id AS ev, toUnixTimestamp(max(created_at)) AS at, substring(argMax(ai_analysis, created_at), 1, 3000) AS txt
    FROM hydra.ai_reports
    WHERE lower(host) = lower({{host:String}}) AND created_at > now() - INTERVAL {{days:UInt16}} DAY
      AND zabbix_event_id != {{event:String}} AND zabbix_event_id != ''
      AND {_KIND.format(col='alert_name')} = {_KIND.format(col='{name:String}')}
      AND NOT startsWith(ai_analysis, 'Load test: AI skipped') AND NOT match(ai_analysis, '^_?AI analysis (stopped|skipped):')
    GROUP BY zabbix_event_id
    ORDER BY at DESC
    LIMIT 1
) AS r
LEFT JOIN
(
    SELECT zabbix_event_id AS ev, argMax(rating, rated_at) AS stars FROM hydra.ai_ratings
    WHERE rated_at > now() - INTERVAL {{days:UInt16}} DAY GROUP BY zabbix_event_id
) AS rt ON rt.ev = r.ev
FORMAT JSON
"""


def history_on() -> bool:
    """Host history on? (HOST_HISTORY, default on)."""
    return (ENV("HOST_HISTORY", "on") or "on").strip().lower() not in ("off", "0", "false", "no")


def _hours() -> int:
    """How far back the history looks (HOST_HISTORY_HOURS, 1-168, default 24)."""
    try:
        return max(1, min(168, int(ENV("HOST_HISTORY_HOURS", "24") or 24)))
    except ValueError:
        return 24


def _ago(secs: float) -> str:
    """'40 min ago', '6 h ago', '2 days ago'."""
    secs = max(0, int(secs))
    if secs < 3600:
        return f"{max(1, secs // 60)} min ago"
    if secs < 2 * 86400:
        return f"{secs // 3600} h ago"
    return f"{secs // 86400} days ago"


def _hhmm(ts: float) -> str:
    """A Unix time as 'YYYY-MM-DD HH:MM UTC'."""
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


def _conclusion(text: str, n: int = 260) -> str:
    """The first lines of an analysis as one short line (headings and Hydra notes left out)."""
    lines = [ln.strip(" -*•#_") for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if ln and not ln.lower().startswith(
        ("verdict:", "ai analysis", "summary", "light ai mode", "hydra history", "most likely cause"))]
    out = " ".join(lines)
    return out if len(out) <= n else out[: n - 1] + "…"


def facts(event: str, host: str, alert_name: str, now: float | None = None) -> dict[str, Any]:
    """What Hydra knows about this host before the analysis (empty dict when off, unknown or ClickHouse is down)."""
    if not history_on() or not host.strip():
        return {}
    now = time.time() if now is None else now
    hours = _hours()
    p = {"host": host[:255], "name": alert_name[:500], "event": event or "-", "hours": hours}
    rows = _ch_query(_EVENTS_SQL, p)
    if rows is None:
        return {}
    same = [r for r in rows if int(r.get("same_kind") or 0)]
    other: dict[str, int] = {}
    for r in rows:
        if not int(r.get("same_kind") or 0):
            other[str(r.get("name") or "")] = other.get(str(r.get("name") or ""), 0) + 1
    times = sorted(int(r.get("at") or 0) for r in same)
    flapping = any(times[i + 2] - times[i] <= 3600 for i in range(len(times) - 2))
    t = now
    if event.isdigit():
        tr = _ch_query(_TIME_SQL, {"event": event}) or []
        if tr and int(tr[0].get("at") or 0) > 0:
            t = int(tr[0]["at"])
    near = _ch_query(_NEAR_SQL, {"host": host[:255], "t": int(t)}) or []
    last = (_ch_query(_LAST_SQL, dict(p, days=7)) or [None])[0]
    out: dict[str, Any] = {"hours": hours, "repeats": len(same), "flapping": flapping,
                           "last_at": times[-1] if times else 0, "other": sorted(other.items(), key=lambda x: -x[1])[:3],
                           "near": [(str(r.get("host") or ""), str(r.get("name") or "")) for r in near], "now": now}
    if last and str(last.get("analysis") or "").strip():
        out["last_analysis"] = {"event": str(last.get("ev") or ""), "at": int(last.get("at") or 0),
                                "rating": int(last.get("rating") or 0),
                                "conclusion": _conclusion(str(last.get("analysis") or ""))}
    return out


def section(f: dict[str, Any], host: str, compact: bool = False) -> str:
    """The history as text for the AI question; compact = the light mode (at most 4 short lines)."""
    if not f:
        return ""
    lines: list[str] = []
    h = f["hours"]
    if f["repeats"]:
        lines.append(f"- This alert on {host}: {f['repeats']} earlier time(s) in the last {h} h, the last "
                     f"{_ago(f['now'] - f['last_at'])}" + (" — it FLAPS (3+ times within an hour)" if f["flapping"] else ""))
    else:
        lines.append(f"- This alert on {host}: first time in the last {h} h")
    la = f.get("last_analysis")
    if la:
        rated = f"rated {la['rating']}/5" if la["rating"] else "not rated"
        lines.append(f"- Earlier analysis of it ({_ago(f['now'] - la['at'])}, event {la['event']}, {rated}): "
                     f"{la['conclusion'][: 160 if compact else 260]}")
    if f["other"] and not compact:
        lines.append(f"- Other alerts on {host} in {h} h: " + ", ".join(f"{n} ×{c}" for n, c in f["other"]))
    near = f["near"]
    if len(near) >= 2:
        shown = ", ".join(f"{hh}: {nm}" for hh, nm in near[: 3 if compact else 6])
        lines.append(f"- Within 5 minutes {len(near)} other host(s) got alerts too ({shown}"
                     + (" …" if len(near) > (3 if compact else 6) else "") + ") — maybe one shared cause upstream")
    head = "## History (Hydra's records, facts — not rated)"
    ask = ("Say in the Summary whether this is a repeat, a flapping alert or part of a wider problem, "
           "and use the earlier conclusion only if today's data shows the same.")
    return "\n".join([head, *lines, ask])


def footer(f: dict[str, Any]) -> str:
    """One line of facts Hydra adds to the report (repeat, flapping, others at the same time); '' when nothing."""
    if not f:
        return ""
    parts: list[str] = []
    if f["repeats"]:
        parts.append(f"repeat — {f['repeats'] + 1}{_th(f['repeats'] + 1)} time in {f['hours']} h on this host"
                     + (", flapping" if f["flapping"] else ""))
    if f.get("last_analysis"):
        parts.append(f"earlier analysis: event {f['last_analysis']['event']}")
    if len(f["near"]) >= 2:
        parts.append(f"{len(f['near'])} other hosts alerted within 5 min")
    return f"{HISTORY_MARK} {'; '.join(parts)}._" if parts else ""


def _th(n: int) -> str:
    """English ordinal suffix: 2nd, 3rd, 4th, 11th."""
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def add_footer(result: dict[str, Any], f: dict[str, Any]) -> dict[str, Any]:
    """The report with Hydra's history line at the end (once)."""
    line = footer(f)
    text = str(result.get("analysis") or "")
    if not line or not text or HISTORY_MARK in text or text.lstrip("_").startswith(("AI analysis", "Load test: AI skipped")):
        return result
    return dict(result, analysis=text.rstrip() + "\n\n" + line)


def stages(f: dict[str, Any], inventory_line: str = "", skills: list[str] | None = None, memory: str = "",
           light: bool = False) -> list[dict[str, str]]:
    """What Hydra prepared before the AI started (the first part of the page's AI timeline)."""
    out = [{"name": "alert", "text": "Zabbix alert received"}]
    if inventory_line:
        out.append({"name": "inventory", "text": inventory_line[:160]})
    if f:
        bits = []
        if f.get("repeats"):
            bits.append(f"{f['repeats'] + 1}{_th(f['repeats'] + 1)} time in {f['hours']} h" + (", flapping" if f.get("flapping") else ""))
        else:
            bits.append(f"first time in {f['hours']} h")
        if f.get("last_analysis"):
            bits.append(f"earlier analysis {f['last_analysis']['event']}")
        if len(f.get("near") or []) >= 2:
            bits.append(f"{len(f['near'])} other hosts at the same time")
        out.append({"name": "history", "text": "; ".join(bits)})
    if skills:
        out.append({"name": "skills", "text": ", ".join(skills[:4])})
    n = sum(1 for ln in memory.splitlines() if ln.startswith("- "))
    if n:
        out.append({"name": "memory", "text": f"{n} earlier similar case(s)"})
    if light:
        out.append({"name": "light", "text": "light mode: at most 2 lookups"})
    return out
