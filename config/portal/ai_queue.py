"""Hydra portal — ai_queue: The AI queue: every HolmesGPT question (chat, Zabbix alert, test, Re-analyze) waits here for one of
HOLMES_MAX_PARALLEL slots; it can always be stopped; the outcome per Zabbix event is remembered."""
from __future__ import annotations

import heapq
import itertools
import re
import select
import socket
import os
import threading
import time
from typing import Any

from core import (
    AI_ENGINE,
    AI_MODE,
    ENV,
    read_secret,
)


# -----------------------------------------------------------------------------
# HTTP server
# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# HolmesGPT: questions from the portal and from hydra-intake
# -----------------------------------------------------------------------------
# HolmesGPT stays STRICTLY read-only (it only reads Zabbix, NetBox, ClickHouse, K8s).
# Protection: only requests from the portal's own page (Origin), limited size, at most
# HOLMES_MAX_PARALLEL questions at once; Authelia sign-in in front of everything.
HOLMES_URL = ENV("HOLMES_URL", "http://holmes:5050").rstrip("/")
ASK_MAX_CHARS = 4000
ASK_MAX_BODY = 2 * 1024 * 1024  # the conversation history (with tool results) can be large
ASK_QUEUE_MAX_S = 900           # longest wait in the queue before giving up


def _max_run_s() -> int:
    """Hard limit for ONE investigation (AI_MAX_RUN_MINUTES, default 30): after it the
    portal stops it, so a stuck question never keeps the model busy for hours."""
    try:
        return max(5, int(ENV("AI_MAX_RUN_MINUTES", "30") or 30)) * 60
    except ValueError:
        return 1800


AI_MAX_RUN_S = _max_run_s()
# Longest silence between two events of one analysis. One step of a small model on CPU (a large
# context to read again) can take well over 10 minutes, so the only limit is AI_MAX_RUN_MINUTES.
HOLMES_TIMEOUT = AI_MAX_RUN_S


def alert_behavior() -> dict[str, bool] | None:
    """Automatic / manual alert analyses: AI_ALERT_MODE fast (no planning phase: fewer, shorter
    steps) or deep. Default: fast on a local CPU model, deep otherwise."""
    mode = (ENV("AI_ALERT_MODE", "") or "").strip().lower()
    if mode not in ("fast", "deep"):
        cpu = ENV("AI_MODE", "") == "local" and ENV("AI_ENGINE", "") == "ollama" and ENV("OLLAMA_GPU", "true") == "false"
        mode = "fast" if cpu else "deep"
    return behavior_for(mode)


def _holmes_parallel() -> int:
    """How many portal questions may run at once. A local CPU model does one at a time
    (OLLAMA_NUM_PARALLEL), so the portal keeps the others in a queue and shows it clearly."""
    raw = ENV("HOLMES_PORTAL_PARALLEL", "")
    if not raw and AI_MODE == "local" and AI_ENGINE == "ollama":
        raw = ENV("OLLAMA_NUM_PARALLEL", "1")
    try:
        return max(1, min(8, int(raw or "2")))
    except ValueError:
        return 2


class PrioritySlots:
    """HolmesGPT slots handed out by priority, then in arrival order (not "whoever wakes first").

    A caller takes a ticket once, then waits in short steps (so it can notice "stop"), and gives the
    ticket back when it stops waiting. Lower number = sooner (priority())."""

    def __init__(self, n: int) -> None:
        self._free = n
        self._cv = threading.Condition()
        self._heap: list[tuple[int, int]] = []
        self._seq = itertools.count()

    def ticket(self, prio: int = 5) -> tuple[int, int]:

        """A place in the line for this priority (lower = sooner)."""
        t = (int(prio), next(self._seq))
        with self._cv:
            heapq.heappush(self._heap, t)
        return t

    def acquire(self, ticket: tuple[int, int], timeout: float) -> bool:
        """True = this ticket got a slot (it is the first in line and a slot is free)."""
        end = time.monotonic() + timeout
        with self._cv:
            while True:
                if self._free > 0 and self._heap and self._heap[0] == ticket:
                    heapq.heappop(self._heap)
                    self._free -= 1
                    self._cv.notify_all()
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(left)

    def cancel(self, ticket: tuple[int, int]) -> None:
        """The caller stopped waiting: it leaves the line."""
        with self._cv:
            if ticket in self._heap:
                self._heap.remove(ticket)
                heapq.heapify(self._heap)
                self._cv.notify_all()

    def release(self) -> None:

        """Frees a slot; the first in line gets it."""
        with self._cv:
            self._free += 1
            self._cv.notify_all()


# Order in the AI queue: Disaster first; a person waiting (chat, Re-analyze) right after; then High,
# Average, Warning, the rest; load test alerts after every real one.
_LEVEL_PRIO = {"disaster": 0, "high": 2, "average": 3, "warning": 4}


def priority(severity: str = "", person: bool = False, loadtest: bool = False) -> int:
    """The place of a question in the AI queue (lower = sooner)."""
    p = 1 if person else _LEVEL_PRIO.get((severity or "").strip().lower(), 5)
    return p + (10 if loadtest else 0)


HOLMES_MAX_PARALLEL = _holmes_parallel()
_HOLMES_SLOTS = PrioritySlots(HOLMES_MAX_PARALLEL)
_ASK_LOCK = threading.Lock()
_ASK_ACTIVE: dict[int, float] = {}    # question id → start (duration only, no content)
_ASK_WAITING: dict[int, float] = {}
_ASK_SEQ = [0]
# Every question (waiting or running): kind (chat | alert | test), host for alerts, and its
# control dict, so "hydra ai stop", "hydra restart" and "hydra update" can stop it.
_ASK_INFO: dict[int, dict[str, Any]] = {}


def new_ctl() -> dict[str, Any]:
    """Control of one AI question: its HTTP response, 'client gone' / 'done' events, stop reason, start time."""
    return {"resp": None, "gone": threading.Event(), "done": threading.Event(),
            "last": time.time(), "wlock": threading.Lock(), "stopped": "", "t_run": 0.0}


def stop_ctl(ctl: dict[str, Any], reason: str) -> None:
    """Stops one question: closing the stream makes HolmesGPT stop after its current step,
    and HolmesGPT closing its model request makes Ollama/vLLM stop generating."""
    if ctl.get("stopped"):
        return
    ctl["stopped"] = reason
    if ctl.get("resp") is not None:
        _shutdown_resp(ctl["resp"])


def ask_register(kind: str, what: str, ctl: dict[str, Any], event: str = "") -> int:
    """Puts a question into the AI queue (waiting) and returns its number."""
    with _ASK_LOCK:
        _ASK_SEQ[0] += 1
        me = _ASK_SEQ[0]
        _ASK_WAITING[me] = time.time()
        _ASK_INFO[me] = {"kind": kind, "what": what[:120], "since": time.time(), "ctl": ctl, "event": event[:32]}
    return me


def ask_running(me: int, ctl: dict[str, Any]) -> None:
    """The question got a HolmesGPT slot: waiting → running."""
    ctl["t_run"] = time.time()
    with _ASK_LOCK:
        _ASK_WAITING.pop(me, None)
        _ASK_ACTIVE[me] = ctl["t_run"]


def ask_finished(me: int) -> None:
    """The question left the queue; a stopped one is written to the portal log with who/why."""
    with _ASK_LOCK:
        _ASK_WAITING.pop(me, None)
        _ASK_ACTIVE.pop(me, None)
        info = _ASK_INFO.pop(me, None)
    ctl = (info or {}).get("ctl") or {}
    if ctl.get("stopped"):
        mins = int((time.time() - (ctl.get("t_run") or info["since"])) / 60)
        what = f"{info['kind']} {info['what']}".strip()
        print(f"[hydra-portal] AI investigation stopped ({ctl['stopped']}): {what} after {mins} min", flush=True)


def watchdog(ctl: dict[str, Any], peer_gone=None, every: float = 2.0) -> None:
    """Stops a question that runs longer than AI_MAX_RUN_MINUTES, or whose caller left."""
    while not ctl["done"].wait(every):
        if peer_gone is not None and peer_gone():
            stop_ctl(ctl, "the caller disconnected")
        if ctl.get("t_run") and time.time() - ctl["t_run"] > AI_MAX_RUN_S:
            stop_ctl(ctl, f"time limit {AI_MAX_RUN_S // 60} min (AI_MAX_RUN_MINUTES)")
        if ctl.get("stopped"):
            return


def socket_closed(sock: Any) -> bool:
    """True when the other side closed the connection (the caller timed out, test was stopped)."""
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable) and sock.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def _holmes_headers() -> dict[str, str]:
    """Headers for HolmesGPT, with its API key (secrets/holmes_api_key)."""
    headers = {"Content-Type": "application/json"}
    key = read_secret("holmes_api_key")
    if key:
        headers["X-API-Key"] = key
    return headers


# Last outcome of an automatic / manual analysis per Zabbix event (memory: failed and stopped
# analyses leave no report in ClickHouse; after a portal restart only the reports remain)
_AI_RESULT: dict[str, dict[str, Any]] = {}
_VERDICT_RE = re.compile(r"(?im)^\W*verdict\W*[:\-]\s*\W*(non[- ]?conclusive|inconclusive|conclusive)")


def ai_result(event: str, state: str, msg: str = "", log: list[str] | None = None, secs: int = 0,
              what: str = "", work: dict[str, Any] | None = None) -> None:
    """Remembers how the last analysis of a Zabbix event ended (state, reason, AI log, how long, which host);
    the last 500 are kept."""
    with _ASK_LOCK:
        _AI_RESULT[event] = {"state": state, "at": int(time.time()), "msg": msg[:700], "log": list(log or [])[-80:],
                             "secs": int(secs), "what": what[:255], "work": work or {}}
        for k in sorted(_AI_RESULT, key=lambda k: _AI_RESULT[k]["at"])[:-500]:
            _AI_RESULT.pop(k, None)


def _pause_file() -> str:
    """The flag file of "hydra ai pause" (in the portal's data folder: no restart needed to pause or resume)."""
    return os.path.join(os.environ.get("PORTAL_DATA_DIR", "/hydra/portal-data"), "ai-paused")


def ai_paused() -> bool:
    """True while the AI is paused (hydra ai pause): new alerts are stored and shown, but not analysed."""
    return os.path.exists(_pause_file())


PAUSED = "AI paused"


def paused_answer() -> dict[str, Any]:
    """The answer for an alert that arrived while the AI was paused (stored, no email)."""
    return {"analysis": f"{PAUSED} (hydra ai pause) — this alert was stored but not analysed. "
                        "Re-analyze runs it now; hydra ai start resumes the automatic analyses.",
            "tool_calls": [], "conversation_history": [], "mail": "no"}


def ai_work(event: str) -> dict[str, Any]:
    """How the last analysis of one event went, for the page's AI timeline: state, when, how long, and what
    Hydra prepared and the AI did (stages, steps). {} when the portal does not remember it."""
    with _ASK_LOCK:
        r = _AI_RESULT.get(event)
        if not r:
            return {}
        return {"state": r["state"], "at": r["at"], "secs": r.get("secs", 0), "msg": r.get("msg", ""),
                **{k: list(v) if isinstance(v, list) else v for k, v in (r.get("work") or {}).items()}}


def ai_results() -> list[dict[str, Any]]:
    """How the remembered analyses ended, newest first, without the AI logs (hydra ai report)."""
    with _ASK_LOCK:
        rows = [dict(event=k, **{f: v[f] for f in ("state", "at", "msg") if f in v}, secs=v.get("secs", 0),
                     what=v.get("what", "")) for k, v in _AI_RESULT.items()]
    return sorted(rows, key=lambda r: r["at"], reverse=True)


def verdict_of(text: str) -> str:
    """The LAST "Verdict:" line of the answer (the prompt asks for it as the last line)."""
    found = _VERDICT_RE.findall(text or "")
    if not found:
        return ""
    return "conclusive" if found[-1].lower() == "conclusive" else "nonconclusive"


def behavior_for(mode: str) -> dict[str, bool] | None:
    """Fast = no planning phase (TodoWrite); deep = with planning."""
    if mode == "fast":
        return {"todowrite_instructions": False, "todowrite_reminder": False}
    if mode == "deep":
        return {"todowrite_instructions": True, "todowrite_reminder": True}
    return None


class ClientGone(Exception):
    """The user stopped (STOP button or closed page)."""


def _shutdown_resp(resp: Any) -> None:
    """Stops reading the answer from another thread (the user clicked STOP)."""
    try:
        sock = resp.fp.raw._sock  # noqa: SLF001 — http.client has no public access to the socket
        sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001
        pass


# --- hydra-intake keeps an alert until the portal says it is finished (audit P5-05) ---------------------------
# The portal answers 202 at once and analyses in the background; intake asks /internal/ask/status?event=…
# until "done". After a portal restart the event is "unknown" here, and intake asks again, so no alert is lost.
_ASYNC_LOCK = threading.Lock()
_ASYNC: dict[str, tuple[str, float]] = {}       # Zabbix event -> ("accepted" | "done", time)


def async_mark(event: str, state: str) -> None:
    """Remember where an accepted alert stands; finished ones are kept 6 h for intake to see."""
    if not event:
        return
    now = time.time()
    with _ASYNC_LOCK:
        _ASYNC[event] = (state, now)
        for k in [k for k, (s, t) in _ASYNC.items() if s == "done" and now - t > 6 * 3600]:
            _ASYNC.pop(k, None)


def async_state(event: str) -> str:
    """accepted (in the queue or running) | done | unknown (not seen since the portal started)."""
    with _ASYNC_LOCK:
        return _ASYNC.get(event, ("unknown", 0.0))[0]

