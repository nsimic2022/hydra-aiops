"""Hydra portal — loadtest_gate: during a load test only a few alerts of each alarm kind reach the AI.

A load test (`hydra loadtest run`) raises hundreds of alarms on test hosts (Zabbix tag
environment=loadtest). A slow local model would never catch up, so per alarm KIND only the
first LOADTEST_AI_PER_KIND alerts (default 3, so repeats and their history are analysed too) and at most LOADTEST_AI_MAX in total (default 60)
are analysed; the rest get a short "skipped" answer at once. Every kind is still analysed once.
Real alerts (any other environment) never pass through here. After 30 minutes without a
load test alert the counters start again (the next load test is a new test).
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any

from core import ENV

SKIPPED = "Load test: AI skipped"
_LOCK = threading.Lock()
_TAKEN: dict[str, int] = {}
_STATE = {"total": 0, "last": 0.0}
# Which alerts of each kind went to the AI (event, host, time): named in the "skipped" answer
_WHO: dict[str, list[dict[str, Any]]] = {}
_QUIET_S = 30 * 60


def _limit(name: str, default: int) -> int:
    """A whole-number setting from .env (never negative)."""
    try:
        return max(0, int(ENV(name, str(default)) or default))
    except ValueError:
        return default


def is_loadtest(env: str) -> bool:
    """Is this alert from a load test host (Zabbix tag environment=loadtest)?"""
    return env.strip().lower() == "loadtest"


def alarm_kind(name: str) -> str:
    """The kind of an alarm: its name in lower case with every number as # (port 24 and port 7 are one kind)."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", name.lower())).strip()[:200]


def take(name: str, now: float | None = None, event: str = "", host: str = "") -> bool:
    """True = analyse this load test alert (and count it, with its event and host); False = skip it."""
    now = time.time() if now is None else now
    kind = alarm_kind(name)
    with _LOCK:
        if now - _STATE["last"] > _QUIET_S:
            _TAKEN.clear()
            _WHO.clear()
            _STATE["total"] = 0
        _STATE["last"] = now
        if _TAKEN.get(kind, 0) >= _limit("LOADTEST_AI_PER_KIND", 3) or _STATE["total"] >= _limit("LOADTEST_AI_MAX", 60):
            return False
        _TAKEN[kind] = _TAKEN.get(kind, 0) + 1
        _STATE["total"] += 1
        _WHO.setdefault(kind, []).append({"event": event, "host": host, "at": now})
        return True


def give_back(name: str, event: str = "") -> None:
    """The analysis failed: the kind gets another chance with its next alert."""
    kind = alarm_kind(name)
    with _LOCK:
        if _TAKEN.get(kind, 0) > 0:
            _TAKEN[kind] -= 1
            _STATE["total"] = max(0, _STATE["total"] - 1)
            who = _WHO.get(kind, [])
            for i in range(len(who) - 1, -1, -1):
                if not event or who[i]["event"] == event:
                    del who[i]
                    break


def skipped_answer(name: str, host: str = "", history: str = "") -> dict[str, Any]:
    """The answer Keep gets for a skipped load test alert (archived, no email: mail = "no"): why, which alerts of
    this kind the AI did analyse (event, host, when — same host marked), and Hydra's history of this host."""
    kind = alarm_kind(name)
    with _LOCK:
        who = list(_WHO.get(kind, []))
        per, total, done = _limit("LOADTEST_AI_PER_KIND", 3), _limit("LOADTEST_AI_MAX", 60), _STATE["total"]
    why = (f"the AI already analysed {len(who)} alarm(s) of this kind in this load test (limit {per} per kind)"
           if who or done < total else f"the load test limit of {total} AI analyses is reached")
    lines = [f"{SKIPPED} — {why}. Kind: {kind[:120]}."]
    if who:
        lines.append("")
        lines.append("Analysed alarms of this kind (open them in INCIDENTS, or: hydra ai report loadtest):")
        for w in who[-5:]:
            same = " — SAME HOST" if host and w["host"].lower() == host.lower() else ""
            lines.append(f"- event {w['event'] or '?'} on {w['host'] or '?'}, "
                         f"{time.strftime('%H:%M UTC', time.gmtime(w['at']))}{same}")
    if history:
        lines += ["", history.replace("## History (Hydra's records, facts — not rated)", "Hydra's history of this host:")
                  .split("\nSay in the Summary")[0]]
    lines += ["", f"No AI ran for this alarm, so the model stays free (change: hydra loadtest ai <per kind> <total>; "
                  f"now {per} / {total}). Re-analyze runs it now."]
    return {"analysis": "\n".join(lines), "tool_calls": [], "conversation_history": [], "mail": "no"}
