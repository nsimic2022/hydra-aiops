"""Hydra AIOps — unusual logs (a Hydra check, no AI): per device, compared with its own last days.

Three kinds of findings, each shown in INCIDENTS as a "Log Pattern Alert" (the AI explains it on request):
  new    a kind of record the device never sent in the last LOG_ANOMALY_DAYS days (warning or worse)
  surge  a kind of record arrives LOG_ANOMALY_SURGE_RATIO× more often than usual (at least _SURGE_MIN)
  stop   a record that came every hour stopped, while the device still sends other logs

Data: hydra.log_patterns_hourly — ClickHouse counts every kind of record per device per hour by itself
(materialized view on hydra.logs). The SQL finds candidates in that small table; Drain3 (vendored,
MIT) then merges records that differ only in a word (sda0 / sda1, user names, interface names), so
a variant of a known record is not "new" and one finding covers all its variants.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from typing import Any, Callable

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
from drain3.drain import Drain  # noqa: E402  (vendored, see vendor/drain3/LICENSE.txt)

Query = Callable[[str, "dict[str, Any] | None"], "list[dict[str, Any]] | None"]
SEV_NAMES = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]


# Every setting: (.env name, kind, min, max). Settings → "Unusual logs (Drain3)" can override them;
# the override is kept in runtime/portal/log_anomaly.json (portal-data), .env stays the default.
FIELDS: dict[str, tuple[str, str, float, float]] = {
    "on": ("LOG_ANOMALY", "bool", 0, 1),
    "every_min": ("LOG_ANOMALY_EVERY_MIN", "int", 2, 120),
    "days": ("LOG_ANOMALY_DAYS", "int", 2, 28),
    "new_sev": ("LOG_ANOMALY_NEW_SEVERITY", "int", 0, 7),            # 4 = warning and worse
    "surge_ratio": ("LOG_ANOMALY_SURGE_RATIO", "float", 2, 1000),
    "surge_min": ("LOG_ANOMALY_SURGE_MIN", "int", 1, 1_000_000),     # lines in the window
    "stop_hours": ("LOG_ANOMALY_STOP_HOURS", "int", 6, 672),         # came in at least so many hours
    "stop_min": ("LOG_ANOMALY_STOP_MIN", "float", 1, 1_000_000),     # and at least so many per hour
    "max_per_host": ("LOG_ANOMALY_MAX_PER_HOST", "int", 1, 50),
    "max_total": ("LOG_ANOMALY_MAX", "int", 1, 500),
    "sim_th": ("LOG_ANOMALY_DRAIN_SIMILARITY", "float", 0.2, 0.95),  # Drain3: how alike records must be to be one template
    "ignore": ("LOG_ANOMALY_IGNORE", "list", 0, 200),
}
_DEFAULTS = {"on": True, "every_min": 10, "days": 7, "new_sev": 4, "surge_ratio": 10.0, "surge_min": 50,
             "stop_hours": 48, "stop_min": 5.0, "max_per_host": 5, "max_total": 50, "sim_th": 0.5, "ignore": []}


def _store_path() -> str:
    """Where the Settings card saves its values (runtime/portal/log_anomaly.json)."""
    return os.path.join(os.environ.get("PORTAL_DATA_DIR", "/hydra/portal-data"), "log_anomaly.json")


def _clean(key: str, value: Any) -> Any:
    """A value in its kind and range, or ValueError with a plain reason."""
    _env_name, kind, lo, hi = FIELDS[key]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in ("off", "0", "false", "no", "")
    if kind == "list":
        items = value if isinstance(value, list) else str(value or "").split(",")
        out = []
        for w in items:
            w = str(w).strip().lower()[:100]
            if w and w not in out:
                out.append(w)
        return out[: int(hi)]
    try:
        num = float(value) if kind == "float" else int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"{key}: not a number") from None
    if not lo <= num <= hi:
        raise ValueError(f"{key}: must be between {lo:g} and {hi:g}")
    return num


def env_defaults() -> dict[str, Any]:
    """The values from .env (LOG_ANOMALY_*), checked and limited — the defaults of the Settings card."""
    out = dict(_DEFAULTS)
    for key, (env_name, _kind, _lo, _hi) in FIELDS.items():
        raw = os.environ.get(env_name, "")
        if raw.strip() == "":
            continue
        try:
            out[key] = _clean(key, raw)
        except ValueError:
            pass   # a bad .env value: keep the built-in default
    return out


def stored() -> dict[str, Any]:
    """What the Settings card saved (values, who, when, history); {} when nothing."""
    try:
        with open(_store_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def settings() -> dict[str, Any]:
    """Defaults from .env, overridden by what was saved in Settings."""
    cfg = env_defaults()
    for key, value in (stored().get("values") or {}).items():
        if key in FIELDS:
            try:
                cfg[key] = _clean(key, value)
            except ValueError:
                pass
    return cfg


def _write(data: dict[str, Any]) -> None:
    """Saves the Settings card values atomically (temp file, then rename)."""
    path = _store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".la-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def save(values: dict[str, Any], user: str) -> tuple[bool, str]:
    """Keeps only the values that differ from the .env defaults (so a later .env change still works)."""
    clean: dict[str, Any] = {}
    try:
        for key, value in values.items():
            if key in FIELDS:
                clean[key] = _clean(key, value)
    except ValueError as exc:
        return False, str(exc)
    defaults = env_defaults()
    data = stored()
    current = dict(data.get("values") or {})
    current.update(clean)
    current = {k: v for k, v in current.items() if k in FIELDS and v != defaults.get(k)}
    changed = sorted(k for k in clean if clean[k] != settings().get(k))
    hist = (data.get("history") or [])[-19:]
    hist.append({"at": int(time.time()), "by": user, "action": "save", "changed": changed})
    try:
        _write({"values": current, "updated_by": user, "updated_at": int(time.time()), "history": hist})
    except OSError as exc:
        return False, f"cannot save ({exc.strerror or exc}) — run hydra update (runtime/portal)"
    return True, ("Saved: " + ", ".join(changed) + ". Used from the next check.") if changed else "Nothing changed."


def reset(user: str) -> tuple[bool, str]:
    """Back to the defaults from .env (kept in the history)."""
    data = stored()
    hist = (data.get("history") or [])[-19:]
    hist.append({"at": int(time.time()), "by": user, "action": "reset", "changed": sorted((data.get("values") or {}).keys())})
    try:
        _write({"values": {}, "updated_by": user, "updated_at": int(time.time()), "history": hist})
    except OSError as exc:
        return False, f"cannot save ({exc.strerror or exc}) — run hydra update (runtime/portal)"
    return True, "Back to the defaults from .env."


# Candidates: one row per (device, kind of record) that looks unusual. Window = the previous full hour
# plus the current one (1–2 h); baseline = the days before, only devices with at least a day of history.
_CANDIDATES_SQL = """
WITH toDateTime({rstart:UInt32}, 'UTC') AS rstart
SELECT p.host AS host, p.phash AS phash, any(p.pattern) AS pattern, min(p.severity) AS sev,
       sumIf(p.n, p.hour >= rstart) AS recent,
       sumIf(p.n, p.hour < rstart) AS base,
       uniqExactIf(p.hour, p.hour < rstart) AS base_hours,
       toUnixTimestamp(minIf(p.hour, p.hour >= rstart)) AS first_ts,
       toUnixTimestamp(maxIf(p.hour, p.hour < rstart)) AS base_last,
       greatest(24, dateDiff('hour', any(hf.first), rstart)) AS host_hours
FROM hydra.log_patterns_hourly AS p
INNER JOIN
(
    SELECT host, min(hour) AS first FROM hydra.log_patterns_hourly
    WHERE hour >= rstart - INTERVAL {days:UInt8} DAY GROUP BY host
    HAVING first <= rstart - INTERVAL 1 DAY
) AS hf ON hf.host = p.host
WHERE p.hour >= rstart - INTERVAL {days:UInt8} DAY
GROUP BY p.host, p.phash
HAVING (recent > 0 AND base = 0 AND sev <= {new_sev:UInt8})
    OR (recent >= {surge_min:UInt64} AND recent / {elapsed:Float64} >= {ratio:Float64} * greatest(base / host_hours, 1))
    OR (recent = 0 AND base_hours >= {stop_hours:UInt32} AND base / base_hours >= {stop_min:Float64}
        AND base_last >= toUnixTimestamp(rstart) - 3600)
ORDER BY sev, recent DESC
LIMIT 3000
FORMAT JSON
"""

# What a device sent before the window (to tell a variant of a known record from a really new one)
_KNOWN_SQL = """
SELECT any(pattern) AS pattern FROM hydra.log_patterns_hourly
WHERE host = {host:String} AND hour >= toDateTime({rstart:UInt32}, 'UTC') - INTERVAL {days:UInt8} DAY
  AND hour < toDateTime({rstart:UInt32}, 'UTC')
GROUP BY phash ORDER BY sum(n) DESC LIMIT 5000
FORMAT JSON
"""

_ACTIVE_SQL = """
SELECT host, sum(n) AS lines FROM hydra.log_patterns_hourly
WHERE hour >= toDateTime({rstart:UInt32}, 'UTC') GROUP BY host FORMAT JSON
"""

_IPS_SQL = """
SELECT host, any(source_ip) AS ip FROM hydra.log_sources
WHERE minute > now() - INTERVAL 1 DAY AND has(splitByChar(',', {hosts:String}), host) GROUP BY host FORMAT JSON
"""


def _kind_of(r: dict[str, Any]) -> str:
    """new (never before), surge (far more than usual) or stop (a regular record went missing)."""
    if int(r["recent"]) == 0:
        return "stop"
    return "new" if int(r["base"]) == 0 else "surge"


def _drain(sim_th: float | None = None) -> Drain:
    """A Drain3 template miner with the current similarity setting."""
    return Drain(depth=4, sim_th=float(sim_th if sim_th is not None else settings()["sim_th"]), max_children=100)


def detect(query: Query, now: float | None = None) -> dict[str, Any]:
    """One run. Returns {"at", "findings": [...], "error"}; never raises."""
    cfg = settings()
    now = now or time.time()
    out: dict[str, Any] = {"at": int(now), "findings": [], "error": "", "settings": cfg,
                           "stats": {"hosts": 0, "candidates": 0, "known": 0, "templates": 0, "variants": 0}}
    if not cfg["on"]:
        return out
    rstart = int(now // 3600 * 3600) - 3600
    elapsed = max(1.0, (now - rstart) / 3600)
    params = {"rstart": rstart, "days": cfg["days"], "new_sev": cfg["new_sev"], "surge_min": cfg["surge_min"],
              "ratio": cfg["surge_ratio"], "elapsed": round(elapsed, 3), "stop_hours": cfg["stop_hours"],
              "stop_min": cfg["stop_min"]}
    rows = query(_CANDIDATES_SQL, params)
    if rows is None:
        out["error"] = "ClickHouse is not available (hydra.log_patterns_hourly — run the schema update)"
        return out
    active = {r["host"] for r in (query(_ACTIVE_SQL, {"rstart": rstart}) or []) if int(r.get("lines") or 0) > 0}
    stats = out["stats"]
    stats["hosts"] = len(active)
    stats["candidates"] = len(rows)
    by_host: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        pat = str(r.get("pattern") or "")
        if any(w in pat.lower() for w in cfg["ignore"]):
            continue
        kind = _kind_of(r)
        if kind == "stop" and r["host"] not in active:
            continue   # the whole device is quiet: that is a silent source (its own card), not a stopped record
        r["kind"] = kind
        by_host.setdefault(r["host"], []).append(r)

    findings: list[dict[str, Any]] = []
    for host, cands in by_host.items():
        miner = _drain(cfg["sim_th"])
        if any(c["kind"] == "new" for c in cands):
            for k in query(_KNOWN_SQL, {"host": host, "rstart": rstart, "days": cfg["days"]}) or []:
                miner.add_log_message(str(k.get("pattern") or ""))
                stats["known"] += 1
        known_ids = {c.cluster_id for c in miner.clusters}
        groups: dict[tuple[str, int], dict[str, Any]] = {}
        for c in cands:
            cluster, _change = miner.add_log_message(str(c["pattern"]))
            kind = c["kind"]
            if kind == "new" and cluster.cluster_id in known_ids:
                stats["variants"] += 1
                continue   # only a variant of a record this device already sends (e.g. another disk, user, port)
            g = groups.setdefault((kind, cluster.cluster_id), {
                "kind": kind, "cluster": cluster, "patterns": [], "recent": 0, "base": 0, "sev": 7,
                "first_ts": 0, "host_hours": int(c["host_hours"]), "base_hours": 0})
            g["patterns"].append(str(c["pattern"]))
            g["recent"] += int(c["recent"])
            g["base"] += int(c["base"])
            g["base_hours"] = max(g["base_hours"], int(c["base_hours"]))
            g["sev"] = min(g["sev"], int(c["sev"]))
            ft = int(c.get("first_ts") or 0)
            if ft and (not g["first_ts"] or ft < g["first_ts"]):
                g["first_ts"] = ft
        stats["templates"] += len(miner.clusters)
        items = []
        for g in groups.values():
            template = g["cluster"].get_template()
            usual = g["base"] / g["host_hours"] if g["kind"] != "stop" else g["base"] / max(1, g["base_hours"])
            items.append({
                "kind": g["kind"], "host": host, "template": template, "examples": g["patterns"][:3],
                "variants": len(g["patterns"]), "severity": g["sev"], "severity_name": SEV_NAMES[g["sev"]],
                "recent": g["recent"], "per_hour_now": round(g["recent"] / elapsed, 1),
                "per_hour_usual": round(usual, 1), "first_ts": g["first_ts"] or rstart,
                "window_start": rstart, "days": cfg["days"],
                "key": hashlib.sha1(f"{g['kind']}|{template}".encode(), usedforsecurity=False).hexdigest()[:12],   # an id, not security
            })
        items.sort(key=lambda f: (f["severity"], {"new": 0, "surge": 1, "stop": 2}[f["kind"]], -f["recent"]))
        findings.extend(items[: cfg["max_per_host"]])

    findings.sort(key=lambda f: (f["severity"], {"new": 0, "surge": 1, "stop": 2}[f["kind"]], -f["recent"]))
    findings = findings[: cfg["max_total"]]
    if findings:
        ips = {r["host"]: r["ip"] for r in (query(_IPS_SQL, {"hosts": ",".join(sorted({f["host"] for f in findings}))}) or [])}
        for f in findings:
            f["ip"] = str(ips.get(f["host"]) or "")
    out["findings"] = findings
    return out


def short(text: str, n: int) -> str:
    """Text cut to n characters with '…'."""
    return text if len(text) <= n else text[: n - 1] + "…"


def as_incident(f: dict[str, Any], now: float) -> dict[str, Any]:
    """A finding as an INCIDENTS card (kind "logx": a Hydra check, like a silent log source)."""
    t = short(f["template"], 110)
    if f["kind"] == "new":
        name = f"New kind of log record on {f['host']}: {t}"
        sev = "average" if f["severity"] <= 3 else "warning"
    elif f["kind"] == "surge":
        name = f"Log surge on {f['host']}: {t} — {f['per_hour_now']:g}/h, usually {f['per_hour_usual']:g}/h"
        sev = "average" if f["severity"] <= 3 else "warning" if f["severity"] <= 4 else "information"
    else:
        name = f"Regular log record stopped on {f['host']}: {t}"
        sev = "warning"
    return {
        "id": f"logx:{f['host']}:{f['key']}",
        "kind": "logx",
        "logx": {k: f[k] for k in ("kind", "template", "examples", "variants", "severity_name", "recent",
                                   "per_hour_now", "per_hour_usual", "days")},
        "name": name,
        "host": f["host"],
        "host_ip": f.get("ip", ""),
        "trigger_id": "",
        "environment": "",
        "severity": sev,
        "started_ts": int(f["first_ts"]),
        "last_ts": int(now),
        "occurrences": 1,
        "history": [],
        "ai_analysis": "",
        "ai_ts": 0,
    }


# Settings → "Try on a machine": how Drain3 groups one device's records (last 24 h), before saving
_PREVIEW_SQL = """
SELECT any(pattern) AS pattern, sum(n) AS n, min(severity) AS sev FROM hydra.log_patterns_hourly
WHERE host = {host:String} AND hour >= now() - INTERVAL 1 DAY
GROUP BY phash ORDER BY n DESC LIMIT 3000
FORMAT JSON
"""
_HOSTS_SQL = """
SELECT host, sum(n) AS lines FROM hydra.log_patterns_hourly WHERE hour >= now() - INTERVAL 1 DAY
GROUP BY host ORDER BY host LIMIT 5000 FORMAT JSON
"""


def preview_hosts(query: Query) -> list[dict[str, Any]]:
    """Devices with logs in the last day (for the dry run list)."""
    return [{"host": r["host"], "lines": int(r.get("lines") or 0)} for r in (query(_HOSTS_SQL, None) or [])]


def preview(query: Query, host: str, sim_th: float) -> dict[str, Any]:
    """Dry run on one device: its last 24 h of records grouped by Drain3 with a chosen similarity."""
    rows = query(_PREVIEW_SQL, {"host": host})
    if rows is None:
        return {"ok": False, "msg": "ClickHouse is not available"}
    miner = _drain(sim_th)
    groups: dict[int, dict[str, Any]] = {}
    for r in rows:
        cluster, _ = miner.add_log_message(str(r.get("pattern") or ""))
        g = groups.setdefault(cluster.cluster_id, {"cluster": cluster, "n": 0, "sev": 7, "examples": []})
        g["n"] += int(r.get("n") or 0)
        g["sev"] = min(g["sev"], int(r.get("sev") or 7))
        if len(g["examples"]) < 3:
            g["examples"].append(str(r.get("pattern") or ""))
        g.setdefault("variants", 0)
        g["variants"] += 1
    out = sorted(({"template": g["cluster"].get_template(), "n": g["n"], "severity_name": SEV_NAMES[g["sev"]],
                   "variants": g["variants"], "examples": g["examples"]} for g in groups.values()),
                 key=lambda x: (-x["variants"], -x["n"]))
    return {"ok": True, "host": host, "sim_th": sim_th, "records": len(rows), "templates": len(out), "items": out[:60]}
