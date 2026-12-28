"""Hydra portal — logs_api: LOGS tab: machines, records, lines and context (read-only, typed text only as query parameters).

Part of the portal (server.py starts it); code moved here unchanged."""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
import log_anomaly            # log_anomaly.py: unusual logs per device (new, surge, stopped; Drain3)

from core import (
    ENV,
    _ch_query,
)
from unusual import (
    anomaly_findings,
)


# -----------------------------------------------------------------------------
# LOGS tab and the incident search (read-only, hydra_ro; typed text only as query parameters)
# -----------------------------------------------------------------------------
LOG_COLS = ("toUnixTimestamp64Milli(timestamp) AS ts, host, source_ip, app, severity, severity_name, "
            "substring(message, 1, 4000) AS message")


def _qs(path: str) -> dict[str, str]:
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).items() if v}


# One "record" (kind of log line) = the message with the changing parts replaced:
# IP addresses, long hex/ids and standalone numbers -> placeholders. 1,000 identical lines = 1 record.
LOG_PATTERN = (r"concat(app, ': ', trim(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll("
               r"substring(message, 1, 300), '\\b\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?\\b', '‹ip›'), "
               r"'\\b(0x)?[0-9a-fA-F]*\\d[0-9a-fA-F]{7,}\\b', '‹id›'), '\\b\\d+\\b', '‹n›'), '\\s+', ' ')))")
_LOG_HOSTS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}


def logs_hosts() -> tuple[int, dict[str, Any]]:
    """LOGS tab: one entry per machine — records (kinds), lines, errors, warnings in the last hour; silent ones."""
    if _LOG_HOSTS_CACHE["data"] is not None and time.time() - _LOG_HOSTS_CACHE["at"] < 15:
        return 200, _LOG_HOSTS_CACHE["data"]
    hour = _ch_query(f"""SELECT host AS h, count() AS lines, countIf(severity <= 3) AS err, countIf(severity = 4) AS warn,
        uniqExact({LOG_PATTERN}) AS kinds, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
        FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR GROUP BY h LIMIT 5000 FORMAT JSON""")
    if hour is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    day = _ch_query("""SELECT host AS h, any(source_ip) AS ip, toUnixTimestamp(max(minute)) AS last_min
        FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY h LIMIT 5000 FORMAT JSON""") or []
    # per machine the record to look at first: errors before warnings, then the most frequent; how many, first and last time
    tops = _ch_query(f"""SELECT h, t.1 AS rec, t.2 AS n, t.3 AS sev, t.4 AS first_ts, t.5 AS last_ts
        FROM (SELECT h, argMax((pat, n, sev, f, l), (sev <= 3, n)) AS t
              FROM (SELECT host AS h, {LOG_PATTERN} AS pat, count() AS n, min(severity) AS sev,
                           toUnixTimestamp(min(timestamp)) AS f, toUnixTimestamp(max(timestamp)) AS l
                    FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR AND severity <= 4
                    GROUP BY h, pat)
              GROUP BY h LIMIT 5000)
        FORMAT JSON""") or []
    silent_s = int(ENV("SILENT_LOG_MINUTES", "60") or 60) * 60
    now_ms = int(time.time() * 1000)
    hosts: dict[str, dict[str, Any]] = {}
    for r in day:
        hosts[r["h"]] = {"host": r["h"], "ip": r["ip"], "lines": 0, "err": 0, "warn": 0, "kinds": 0, "top": None,
                         "last_ts": int(r["last_min"]) * 1000}
    for r in hour:
        e = hosts.setdefault(r["h"], {"host": r["h"], "ip": "", "top": None})  # not in log_sources yet
        e.update(lines=int(r["lines"]), err=int(r["err"]), warn=int(r["warn"]), kinds=int(r["kinds"]),
                 last_ts=int(r["last_ts"]))
    for r in tops:
        if r["h"] in hosts:
            hosts[r["h"]]["top"] = {"record": str(r["rec"])[:300], "n": int(r["n"]), "severity": int(r["sev"]),
                                    "first_ts": int(r["first_ts"]), "last_ts": int(r["last_ts"])}
    unusual: dict[str, int] = {}
    first: dict[str, dict[str, Any]] = {}
    for f in anomaly_findings():
        unusual[f["host"]] = unusual.get(f["host"], 0) + 1
        first.setdefault(f["host"], f)
    for e in hosts.values():
        e["unusual"] = unusual.get(e["host"], 0)
        if e["host"] in first:  # the detector's most serious finding on this machine
            f = first[e["host"]]
            e["finding"] = {"kind": f.get("kind", ""), "template": str(f.get("template", ""))[:300],
                            "severity": int(f.get("severity", 7)), "recent": int(f.get("recent", 0)),
                            "per_hour_now": f.get("per_hour_now", 0), "per_hour_usual": f.get("per_hour_usual", 0),
                            "first_ts": int(f.get("first_ts") or 0), "days": f.get("days", 7)}
        e["silent"] = now_ms - e["last_ts"] > silent_s * 1000
        e["state"] = "silent" if e["silent"] else "err" if e["err"] else "warn" if e["warn"] else "ok"
    data = {"hosts": sorted(hosts.values(), key=lambda x: x["host"]), "silent_minutes": silent_s // 60}
    _LOG_HOSTS_CACHE.update(at=time.time(), data=data)
    return 200, data


def logs_host(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Quick summary of one machine (no AI): totals and the top records, problems first."""
    host = (q.get("host") or "").strip()[:255]
    if not host:
        return 400, {"error": "host is required"}
    for window in ("1 HOUR", "1 DAY"):
        tot = _ch_query(f"""SELECT count() AS lines, countIf(severity <= 3) AS err, countIf(severity = 4) AS warn,
            uniqExact({LOG_PATTERN}) AS kinds, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
            FROM hydra.logs WHERE host = {{host:String}} AND timestamp > now() - INTERVAL {window} FORMAT JSON""", {"host": host})
        if tot is None:
            return 503, {"error": "ClickHouse is not available (hydra.logs)"}
        if tot and int(tot[0]["lines"]):
            break
    t = tot[0] if tot else {"lines": 0, "err": 0, "warn": 0, "kinds": 0, "last_ts": 0}
    rows = _ch_query(f"""SELECT {LOG_PATTERN} AS rec, count() AS n, min(severity) AS sev,
        toUnixTimestamp64Milli(max(timestamp)) AS last_ts, any(substring(message, 1, 300)) AS sample
        FROM hydra.logs WHERE host = {{host:String}} AND timestamp > now() - INTERVAL {window}
        GROUP BY rec ORDER BY sev, n DESC LIMIT 400 FORMAT JSON""", {"host": host}) or []
    top = merge_records(rows)
    unusual = [{k: f[k] for k in ("kind", "template", "severity_name", "recent", "per_hour_now", "per_hour_usual",
                                  "variants", "days")} for f in anomaly_findings() if f["host"] == host]
    return 200, {"host": host, "window": window.lower(), "lines": int(t["lines"]), "err": int(t["err"]),
                 "warn": int(t["warn"]), "kinds": int(t["kinds"]),
                 "last_ts": int(t["last_ts"] or 0), "top": top[:12], "unusual": unusual}


def merge_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drain3: records that differ only in a word (disk sda0/sda1, user, interface) become one record."""
    miner = log_anomaly._drain()
    groups: dict[int, dict[str, Any]] = {}
    for r in rows:
        cluster, _ = miner.add_log_message(str(r["rec"]))
        g = groups.setdefault(cluster.cluster_id, {"cluster": cluster, "n": 0, "severity": 7, "last_ts": 0,
                                                   "sample": r["sample"], "variants": 0})
        g["n"] += int(r["n"])
        g["variants"] += 1
        g["severity"] = min(g["severity"], int(r["sev"]))
        g["last_ts"] = max(g["last_ts"], int(r["last_ts"]))
    out = [{"record": g["cluster"].get_template(), "n": g["n"], "severity": g["severity"], "last_ts": g["last_ts"],
            "sample": g["sample"], "variants": g["variants"]} for g in groups.values()]
    return sorted(out, key=lambda x: (x["severity"], -x["n"]))


def logs_list(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Newest logs; filters: text (90 days), host, lowest severity, since (ms, for the live view)."""
    where, params = [], {}
    text = (q.get("q") or "").strip()[:200]
    since = q.get("since", "")
    if text:
        where.append("timestamp > now() - INTERVAL 90 DAY")
        where.append("positionCaseInsensitiveUTF8(concat(host, ' ', app, ' ', source_ip, ' ', message), {q:String}) > 0")
        params["q"] = text
    else:
        where.append("timestamp > now() - INTERVAL 1 DAY")
    if since.isdigit():
        where.append("timestamp > fromUnixTimestamp64Milli({since:Int64})")
        params["since"] = since
    if q.get("host"):
        where.append("host = {host:String}")
        params["host"] = q["host"][:255]
    sev = q.get("sev", "")
    if sev.isdigit() and int(sev) <= 7:
        where.append("severity <= {sev:UInt8}")
        params["sev"] = sev
    try:
        limit = max(1, min(500, int(q.get("limit") or 200)))
    except ValueError:
        limit = 200
    rows = _ch_query(f"SELECT {LOG_COLS} FROM hydra.logs WHERE {' AND '.join(where)} "
                     f"ORDER BY timestamp DESC LIMIT {limit} FORMAT JSON", params)
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    for r in rows:
        r["ts"] = int(r["ts"])
        r["severity"] = int(r["severity"])
    return 200, {"logs": rows, "searched_days": 90 if text else 1}


def logs_sources() -> tuple[int, dict[str, Any]]:
    """Who sends logs: last message (exact, last hour) and messages per minute (log_sources)."""
    rates = _ch_query("""SELECT host, any(source_ip) AS ip, toUnixTimestamp(max(minute)) AS last_min,
        sumIf(events, minute >= now() - INTERVAL 5 MINUTE) AS last5, sum(events) AS day
        FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY host ORDER BY last_min DESC LIMIT 300 FORMAT JSON""")
    if rates is None:
        return 503, {"error": "ClickHouse is not available (hydra.log_sources)"}
    exact = _ch_query("""SELECT host, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
        FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR GROUP BY host FORMAT JSON""") or []
    last = {r["host"]: int(r["last_ts"]) for r in exact}
    out = [{"host": r["host"], "ip": r["ip"], "per_min": round(int(r["last5"]) / 5, 1), "day": int(r["day"]),
            "last_ts": last.get(r["host"]) or int(r["last_min"]) * 1000} for r in rates]
    out.sort(key=lambda x: -x["last_ts"])
    return 200, {"sources": out}


def logs_context(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The same host, 5 minutes before and after one log line."""
    ts, host = q.get("ts", ""), (q.get("host") or "")[:255]
    if not ts.isdigit() or not host:
        return 400, {"error": "host and ts are required"}
    rows = _ch_query(f"""SELECT {LOG_COLS} FROM hydra.logs WHERE host = {{host:String}}
        AND timestamp BETWEEN fromUnixTimestamp64Milli({{ts:Int64}}) - INTERVAL 5 MINUTE
                          AND fromUnixTimestamp64Milli({{ts:Int64}}) + INTERVAL 5 MINUTE
        ORDER BY timestamp LIMIT 300 FORMAT JSON""", {"host": host, "ts": ts})
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    for r in rows:
        r["ts"] = int(r["ts"])
        r["severity"] = int(r["severity"])
    return 200, {"logs": rows}
