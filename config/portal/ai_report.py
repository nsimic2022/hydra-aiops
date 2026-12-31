"""hydra ai report: a plain-text export of what the AI did — every analysis with its tools and answer.

Runs INSIDE the portal container (hydra ai report), read-only: hydra.ai_reports as hydra_ro, and the portal's
own memory of how analyses ended (failed, stopped, how long) through /internal/ai?results=1.

  ai_report.py [hours]        the last N hours (default 24), every host
  ai_report.py loadtest       the time of the last load test, test hosts (lt-*) only

Writes the report to stdout; the hydra command saves it to logs/ai-report-<time>.txt.
"""
from __future__ import annotations

import json
import os
import re
import sys
import textwrap
import time
import urllib.request
from collections import Counter
from typing import Any

sys.path.insert(0, "/app")
from ai_queue import verdict_of  # noqa: E402
from core import _ch_query, read_secret  # noqa: E402
from host_history import HISTORY_MARK  # noqa: E402
from light_mode import LIGHT_NOTE, light_on, light_steps  # noqa: E402

ENV = os.environ.get
LOADTEST_DIR = "/hydra/loadtest"
SKIPPED = "Load test: AI skipped"
CLOSED = re.compile(r"_?AI analysis (stopped|skipped):")
MAX_ROWS = 2000


def utc(ts: float) -> str:
    """A Unix time as 'YYYY-MM-DD HH:MM:SS UTC'."""
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts))


def loadtest_window() -> tuple[float, float, str] | None:
    """Start and end of the last load test from its journal (runtime/loadtest), and its name."""
    try:
        with open(os.path.join(LOADTEST_DIR, "last-run"), encoding="utf-8") as fh:
            name = os.path.basename(fh.read().strip())
        with open(os.path.join(LOADTEST_DIR, name), encoding="utf-8") as fh:
            ev = [json.loads(x) for x in fh if x.strip()]
    except (OSError, ValueError):
        return None
    if not ev or ev[0].get("a") != "start":
        return None
    end = next((e for e in reversed(ev) if e.get("a") == "end"), None)
    return float(ev[0]["t"]), float(end["t"]) if end else time.time(), str(ev[0].get("run") or name)


def portal_results() -> list[dict[str, Any]] | None:
    """How the analyses the portal remembers ended (since its last start); None = the portal did not answer."""
    try:
        req = urllib.request.Request("http://127.0.0.1:8080/internal/ai?results=1",
                                     headers={"X-API-Key": read_secret("holmes_api_key")})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return list(json.load(resp).get("results") or [])
    except (OSError, ValueError):
        return None


def kind_of(text: str) -> str:
    """What one saved report is: analysis, skipped (load test limit), closed (problem closed in Zabbix)."""
    if text.startswith(SKIPPED):
        return "skipped"
    if CLOSED.match(text):
        return "closed"
    return "analysis"


def pct(values: list[int], p: float) -> int:
    """p-th percentile of a list (0 when empty)."""
    if not values:
        return 0
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p / 100))]


def fmt_s(secs: int) -> str:
    """Seconds as '95 s' or '6 min 20 s'."""
    return f"{secs} s" if secs < 60 else f"{secs // 60} min {secs % 60} s"


def build(args: list[str]) -> str:
    """The whole report as text."""
    now = time.time()
    test_only = bool(args) and args[0] == "loadtest"
    if test_only:
        win = loadtest_window()
        if win is None:
            return "No load test journal yet (run: hydra loadtest run).\n"
        t0, t1, label = win
        period = f"load test {label}: {utc(t0)} – {utc(t1)}, test hosts (lt-*) only"
    else:
        hours = int(args[0]) if args and args[0].isdigit() and 0 < int(args[0]) <= 24 * 90 else 24
        t0, t1 = now - hours * 3600, now
        period = f"last {hours} h: {utc(t0)} – {utc(t1)}"
    # one row per Zabbix event (its newest report): a repeated delivery of the same event is not a new analysis
    rows = _ch_query("""SELECT toUnixTimestamp64Milli(max(created_at)) AS ms, argMax(alert_name, created_at) AS name,
        argMax(host, created_at) AS host, argMax(host_ip, created_at) AS ip, argMax(severity, created_at) AS severity,
        any(zabbix_event_id) AS event, argMax(zabbix_trigger_id, created_at) AS trigger, argMax(ai_model, created_at) AS model,
        argMax(ai_tool_calls, created_at) AS tools, argMax(ai_analysis, created_at) AS analysis,
        argMax(notified_to, created_at) AS notified
        FROM (SELECT * FROM hydra.ai_reports
              WHERE created_at BETWEEN fromUnixTimestamp({t0:UInt32}) AND fromUnixTimestamp({t1:UInt32})
                AND (NOT {test:UInt8} OR host LIKE 'lt-%'))
        GROUP BY if(zabbix_event_id = '', toString(created_at), zabbix_event_id)
        ORDER BY ms DESC LIMIT {lim:UInt32} FORMAT JSON""",
                      {"t0": int(t0), "t1": int(t1) + 60, "test": int(test_only), "lim": MAX_ROWS})
    results = portal_results()
    by_event = {str(r.get("event")): r for r in results or []}
    out: list[str] = []
    w = out.append
    w("HYDRA AI REPORT")
    w("=" * 78)
    w(f"Made:    {utc(now)}")
    w(f"Period:  {period}")
    w(f"Model:   {ENV('AI_LLM_MODEL', '') or '?'}  ({ENV('AI_MODE', '?')} / {ENV('AI_ENGINE', '?')})")
    w(f"AI mode: " + (f"LIGHT (test) — {light_steps()} model calls at most, Zabbix and ClickHouse only"
                      if light_on() else f"full — up to {ENV('AI_MAX_STEPS', '30')} steps"))
    if rows is None:
        w("")
        w("ClickHouse is not readable — no saved analyses can be shown.")
        return "\n".join(out) + "\n"

    kinds = Counter(kind_of(str(r["analysis"])) for r in rows)
    real = [r for r in rows if kind_of(str(r["analysis"])) == "analysis"]
    verdicts = Counter(verdict_of(str(r["analysis"])) or "none" for r in real)
    tools = Counter()
    for r in real:
        for line in str(r["tools"]).splitlines():
            name = line.split(" — ", 1)[0].strip()
            if name:
                tools[name] += 1
    secs = [int(by_event[str(r["event"])].get("secs") or 0) for r in real
            if str(r["event"]) in by_event and by_event[str(r["event"])].get("secs")]
    in_window = [r for r in results or [] if t0 <= float(r.get("at") or 0) <= t1 + 60
                 and (not test_only or str(r.get("what") or "").startswith("lt-"))]
    bad = [r for r in in_window if r.get("state") in ("failed", "stopped")]

    w("")
    w("SUMMARY")
    w("-" * 78)
    w(f"Saved reports:        {len(rows)}" + ("  (only the newest shown)" if len(rows) >= MAX_ROWS else ""))
    w(f"  real analyses:      {kinds['analysis']}")
    w(f"  skipped (load test limit, kind already analysed): {kinds['skipped']}")
    w(f"  stopped, problem closed in Zabbix first:          {kinds['closed']}")
    w(f"Verdict:              conclusive {verdicts['conclusive']}, nonconclusive {verdicts['nonconclusive']}, "
      f"no verdict line {verdicts['none']}")
    known = [r for r in real if HISTORY_MARK in str(r["analysis"])]
    repeats = sum(1 for r in known if "repeat —" in str(r["analysis"]))
    flaps = sum(1 for r in known if ", flapping" in str(r["analysis"]))
    wide = sum(1 for r in known if "other hosts alerted" in str(r["analysis"]))
    w(f"Recognized by Hydra: {len(known)} of {len(real)} analyses had history — repeats {repeats} "
      f"(flapping {flaps}), other hosts at the same time {wide}")
    light = sum(1 for r in real if LIGHT_NOTE in str(r["analysis"]))
    if light:
        w(f"Light analyses:       {light} of {len(real)}")
    if results is None:
        w("Failed / time:        the portal did not answer (hydra ps)")
    else:
        w(f"Failed or stopped:    {len(bad)}  (" + (", ".join(f"{k} {v}" for k, v in
                                                       Counter(str(r.get('state')) for r in bad).items()) or "none")
          + ")  — remembered since the portal's last start")
        if secs:
            w(f"Time per analysis:    median {fmt_s(pct(secs, 50))}, p95 {fmt_s(pct(secs, 95))}, "
              f"longest {fmt_s(max(secs))}  ({len(secs)} measured)")
    w("Tools used:           " + (", ".join(f"{k} {v}" for k, v in tools.most_common()) or "none"))
    hosts = Counter(str(r["host"]) for r in real)
    if hosts:
        w("Most analysed hosts:  " + ", ".join(f"{h} {n}" for h, n in hosts.most_common(10)))

    if bad:
        w("")
        w("FAILED OR STOPPED (no report saved)")
        w("-" * 78)
        for r in bad:
            w(f"{utc(float(r['at']))}  event {r['event']}  {r.get('what') or '-'}  {str(r['state']).upper()}"
              + (f" after {fmt_s(int(r['secs']))}" if r.get("secs") else ""))
            if r.get("msg"):
                w(textwrap.fill(str(r["msg"]), 76, initial_indent="    why: ", subsequent_indent="         "))

    w("")
    w("ANALYSES (newest first)")
    w("-" * 78)
    if not real:
        w("No real analyses in this period.")
    for n, r in enumerate(real, 1):
        took = by_event.get(str(r["event"]), {}).get("secs")
        w("")
        w(f"[{n}] {utc(int(r['ms']) / 1000)}  {str(r['severity']).upper() or '-'}  {r['host']}"
          + (f" ({r['ip']})" if r["ip"] else "") + f"  — {r['name']}")
        w(f"    event {r['event'] or '-'}, trigger {r['trigger'] or '-'}, model {r['model'] or '-'}, "
          f"verdict {verdict_of(str(r['analysis'])) or 'none'}" + (f", took {fmt_s(int(took))}" if took else ""))
        hist = next((ln.strip() for ln in str(r["analysis"]).splitlines() if ln.strip().startswith(HISTORY_MARK)), "")
        if hist:
            w("    RECOGNIZED: " + hist[len(HISTORY_MARK):].strip(" _"))
        if r["notified"]:
            w(f"    sent to: {r['notified']}")
        calls = [x.strip() for x in str(r["tools"]).splitlines() if x.strip()]
        w(f"    what the AI looked at ({len(calls)}):" if calls else "    what the AI looked at: nothing (answered from the question)")
        for c in calls:
            w(textwrap.fill(c, 76, initial_indent="      - ", subsequent_indent="        "))
        w("    answer:")
        for line in str(r["analysis"]).strip().splitlines():
            w("      " + line if line.strip() else "")
    w("")
    w("=" * 78)
    w("End of report. Read-only: made from hydra.ai_reports and the portal's AI memory.")
    return "\n".join(out) + "\n"


def main() -> int:
    """Prints the report."""
    sys.stdout.write(build(sys.argv[1:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
