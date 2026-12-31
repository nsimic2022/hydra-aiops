"""Hydra load test — report: compares the generator's journal with what Hydra received.

Runs INSIDE the portal container (hydra loadtest report), read-only: ClickHouse as hydra_ro,
the portal's own API on 127.0.0.1. The journal comes from runtime/loadtest (mounted at /hydra/loadtest).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from typing import Any

sys.path.insert(0, "/app")
from core import _ch_query, read_secret  # noqa: E402

DIR = "/hydra/loadtest"
SKIPPED = "Load test: AI skipped"


def journal(name: str = "") -> list[dict[str, Any]]:
    """The events of the last (or the named) run."""
    if not name:
        try:
            name = open(os.path.join(DIR, "last-run")).read().strip()
        except OSError:
            return []
    try:
        with open(os.path.join(DIR, os.path.basename(name)), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]
    except (OSError, ValueError):
        return []


def timed_get(path: str) -> tuple[float, Any]:
    """GET on the running portal; returns (milliseconds, JSON or None)."""
    t = time.time()
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080" + path, timeout=60) as r:
            data = json.load(r)
    except (OSError, ValueError):
        data = None
    return (time.time() - t) * 1000, data


def pct(values: list[float], p: float) -> float:
    """p-th percentile (0..100) of a list; 0 for an empty list."""
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p / 100))]


def main() -> int:
    """Prints the report (plain text, one fact per line, for the terminal)."""
    ev = journal(sys.argv[1] if len(sys.argv) > 1 else "")
    if not ev or ev[0].get("a") != "start":
        print("No load test journal yet (run: hydra loadtest run).")
        return 1
    start, end = ev[0], next((e for e in reversed(ev) if e.get("a") == "end"), None)
    t0 = float(start["t"])
    t1 = float(end["t"]) if end else time.time()
    opens = [e for e in ev if e["a"] == "open"]
    flips = [e for e in ev if e["a"] == "flip"]
    names = {(e["host"], e["name"]): e for e in opens}
    print(f"Load test {start['run']}  ({'finished: ' + end['why'] if end else 'STILL RUNNING'})")
    print(f"  duration {int((t1 - t0) / 60)} min, {start['hosts']} test hosts, seed {start['seed']}")
    print(f"  sent: {len(opens)} problems, {sum(1 for f in flips if f['up'])} re-opened by flapping, "
          f"{sum(1 for e in ev if e['a'] == 'storm')} storms, "
          f"{sum(len(e.get('events', [])) for e in ev if e['a'] == 'ack')} ACK, "
          f"{sum(len(e.get('events', [])) for e in ev if e['a'] == 'suppress')} suppressed, "
          f"{sum(len(e.get('events', [])) for e in ev if e['a'] == 'close')} closed by hand")
    kinds = {e["kind"] for e in opens}
    print(f"  alarm kinds fired: {len(kinds)}")

    p = {"t0": int(t0) - 5, "t1": int(t1) + 600}
    rows = _ch_query("""SELECT host, alert_name AS name, status, toUnixTimestamp64Milli(received_at) AS ms
        FROM hydra.alert_events
        WHERE host LIKE 'lt-%' AND received_at BETWEEN fromUnixTimestamp({t0:UInt32}) AND fromUnixTimestamp({t1:UInt32})
        ORDER BY received_at LIMIT 500000 FORMAT JSON""", p)
    print("\nZabbix → intake → Hydra (alert_events)")
    if rows is None:
        print("  ClickHouse not readable")
    else:
        by_status: dict[str, int] = {}
        first: dict[tuple[str, str], float] = {}
        for r in rows:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            if r["status"] == "firing":
                first.setdefault((r["host"], r["name"]), int(r["ms"]) / 1000)
        print("  received: " + (", ".join(f"{k} {v}" for k, v in sorted(by_status.items())) or "nothing"))
        # Zabbix sends Hydra only problems at or above the level of its action (ZABBIX_SYNC_SEVERITY is the
        # same level): the ones below are not lost, Zabbix never sends them
        lvl = {"not classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4, "disaster": 5}
        floor_name = (os.environ.get("ZABBIX_SYNC_SEVERITY", "warning") or "warning").strip().lower()
        floor = lvl.get(floor_name, 2)
        wanted = {k: e for k, e in names.items() if int(e.get("sev", 5)) >= floor}
        below = len(names) - len(wanted)
        lat = [first[k] - float(e["t"]) for k, e in wanted.items() if k in first and first[k] >= float(e["t"]) - 5]
        missing = [k for k in wanted if k not in first]
        print(f"  problems seen by Hydra: {len(wanted) - len(missing)} of {len(wanted)} at {floor_name} or above"
              + (f"  (missing e.g. {missing[0][0]} / {missing[0][1][:60]})" if missing else ""))
        if below:
            print(f"  below {floor_name}: {below} (Zabbix's action does not send them — "
                  f"to see them in INCIDENTS too: hydra zabbix level)")
        seen_lv = [int(e.get("sev", 0)) for k, e in names.items() if k in first]
        if seen_lv and min(seen_lv) > floor:
            print(f"  note: nothing below level {min(seen_lv)} arrived — the Zabbix action may send only "
                  f"{[n for n, v in lvl.items() if v == min(seen_lv)][0]} and above (ZABBIX_SYNC_SEVERITY={floor_name})")
        if lat:
            print(f"  delay to Hydra: median {pct(lat, 50):.1f} s, p95 {pct(lat, 95):.1f} s, max {max(lat):.1f} s")

    print("\nAI (ai_reports)")
    ai = _ch_query("""SELECT host, alert_name AS name, startsWith(ai_analysis, {skip:String}) AS skipped,
        length(ai_analysis) AS len, toUnixTimestamp64Milli(created_at) AS ms
        FROM hydra.ai_reports
        WHERE host LIKE 'lt-%' AND created_at BETWEEN fromUnixTimestamp({t0:UInt32}) AND fromUnixTimestamp({t1:UInt32})
        LIMIT 100000 FORMAT JSON""", dict(p, skip=SKIPPED))
    if ai is None:
        print("  ClickHouse not readable")
    else:
        done = [r for r in ai if not int(r["skipped"])]
        print(f"  reports: {len(ai)}  (real analyses {len(done)}, skipped by the load test limit {len(ai) - len(done)})")
        kind_of = {(e["host"], e["name"]): e for e in opens}
        analysed = {kind_of[(r["host"], r["name"])]["kind"] for r in done if (r["host"], r["name"]) in kind_of}
        ai_name = (os.environ.get("AI_MIN_SEVERITY", "warning") or "warning").strip().lower()
        ai_floor = {"not classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4,
                    "disaster": 5}.get(ai_name, 2)
        high = sorted({e["kind"] for e in opens if int(e["sev"]) >= ai_floor})
        left = [k for k in high if k not in analysed]
        print(f"  kinds at {ai_name} or above analysed: {len(high) - len(left)} of {len(high)}")
        if left:
            print(f"  not analysed yet: {', '.join(left[:20])}{' …' if len(left) > 20 else ''}")
        hostile = sorted(k for k in analysed if k.startswith("hostile_"))
        if hostile:
            print(f"  hostile alarms analysed (read these reports!): {', '.join(hostile)}")
    try:
        key = read_secret("holmes_api_key")
        req = urllib.request.Request("http://127.0.0.1:8080/internal/ai", headers={"X-API-Key": key})
        inv = json.load(urllib.request.urlopen(req, timeout=10)).get("investigations", [])
        run = sum(1 for a in inv if a.get("state") == "running")
        print(f"  AI right now: {run} running, {len(inv) - run} waiting")
    except (OSError, ValueError):
        print("  AI queue: the portal did not answer")

    print("\nLogs (Vector → ClickHouse)")
    sent = int(end.get("logs_sent", 0)) if end else 0
    lg = _ch_query("""SELECT count() AS n, uniqExact(host) AS hosts FROM hydra.logs
        WHERE host LIKE 'lt-%' AND timestamp BETWEEN fromUnixTimestamp({t0:UInt32}) AND fromUnixTimestamp({t1:UInt32})
        FORMAT JSON""", p)
    if lg:
        n = int(lg[0]["n"])
        print(f"  stored {n} lines from {lg[0]['hosts']} test hosts" + (f", generator sent {sent}" if sent else ""))
        if sent:
            print(f"  lost on the way (rate limit, noise filter, queue): {max(0, sent - n)} ({max(0, sent - n) * 100 / sent:.1f}%)")
        if end:
            print(f"  dropped by the generator itself (cap / Hydra unreachable): {end.get('logs_dropped', 0)}")
    ms, hosts = timed_get("/api/logs/hosts")
    if hosts:
        lt = [h for h in hosts.get("hosts", []) if h["host"].startswith("lt-")]
        print(f"  LOGS tab: {len(lt)} test hosts, {sum(1 for h in lt if h.get('unusual'))} with unusual logs (Drain3), "
              f"{sum(1 for h in lt if h.get('silent'))} silent")
    cases = [e for e in ev if e["a"] == "drain3"]
    if cases:
        print("  Drain3 cases sent: " + ", ".join(f"{e['case']} on {e['host']}" for e in cases))

    print("\nPortal response time (now)")
    for path in ("/api/status", "/api/logs/hosts", "/api/incidents/search?q=lt-"):
        got = [timed_get(path) for _ in range(3)]
        times = [ms for ms, data in got if data is not None]
        if times:
            print(f"  {path:30} {min(times):7.0f} ms best, {max(times):7.0f} ms worst")
        else:
            print(f"  {path:30} the portal did not answer")
    return 0


if __name__ == "__main__":
    sys.exit(main())
