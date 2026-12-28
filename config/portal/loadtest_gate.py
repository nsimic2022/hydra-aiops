"""Hydra portal — loadtest_gate: during a load test only a few alerts of each alarm kind reach the AI.

A load test (`hydra loadtest run`) raises hundreds of alarms on test hosts (Zabbix tag
environment=loadtest). A slow local model would never catch up, so per alarm KIND only the
first LOADTEST_AI_PER_KIND alerts (default 1) and at most LOADTEST_AI_MAX in total (default 60)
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


def take(name: str, now: float | None = None) -> bool:
    """True = analyse this load test alert (and count it); False = skip it."""
    now = time.time() if now is None else now
    kind = alarm_kind(name)
    with _LOCK:
        if now - _STATE["last"] > _QUIET_S:
            _TAKEN.clear()
            _STATE["total"] = 0
        _STATE["last"] = now
        if _TAKEN.get(kind, 0) >= _limit("LOADTEST_AI_PER_KIND", 1) or _STATE["total"] >= _limit("LOADTEST_AI_MAX", 60):
            return False
        _TAKEN[kind] = _TAKEN.get(kind, 0) + 1
        _STATE["total"] += 1
        return True


def give_back(name: str) -> None:
    """The analysis failed: the kind gets another chance with its next alert."""
    kind = alarm_kind(name)
    with _LOCK:
        if _TAKEN.get(kind, 0) > 0:
            _TAKEN[kind] -= 1
            _STATE["total"] = max(0, _STATE["total"] - 1)


def skipped_answer(name: str) -> dict[str, Any]:
    """The answer Keep gets for a skipped load test alert (archived, no email: mail = "no")."""
    return {"analysis": f"{SKIPPED} — an alarm of this kind ({alarm_kind(name)[:120]}) was already analysed in this "
                        "load test (LOADTEST_AI_PER_KIND / LOADTEST_AI_MAX).",
            "tool_calls": [], "conversation_history": [], "mail": "no"}
