"""Cloud AI relay (TEST phase only): HolmesGPT → portal → a cloud LLM, with a brake on requests.

With AI_CLOUD=on (`hydra ai cloud`) HolmesGPT does not call the model itself: it calls
/internal/llm/v1/… here with the HolmesGPT API key, and the portal forwards the request to
AI_CLOUD_URL (any OpenAI-compatible https API, e.g. Google Gemini) with the cloud key from
secrets/ai_cloud_key. Only the portal knows that key.

Free cloud plans allow few requests a minute and a day, and one investigation makes 5-15 model
calls. So every call waits for a free slot (AI_CLOUD_RPM a minute, AI_CLOUD_RPD a day), and
an answer "429 too many requests" is retried after the wait the cloud asks for.

WARNING: in this mode the alert, Zabbix data and logs that HolmesGPT reads LEAVE the data center.
For the test phase only; `hydra ai local` switches back to the local model.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from typing import Any, Callable

from core import ENV, build_ssl_context, read_secret

_LOCK = threading.Lock()
_MINUTE: deque[float] = deque()
_DAY: deque[float] = deque()
STATS = {"calls": 0, "waited_s": 0.0, "retries_429": 0, "refused_day": 0, "errors": 0}
MAX_WAIT_S = 600
PATHS = {"/internal/llm/v1/chat/completions": "/chat/completions", "/internal/llm/v1/models": "/models"}


def cloud_on() -> bool:
    """Is the cloud AI switched on (AI_CLOUD=on and a URL)?"""
    return ENV("AI_CLOUD", "off").strip().lower() in ("on", "true", "1", "yes") and bool(ENV("AI_CLOUD_URL", ""))


def _int(name: str, default: int) -> int:
    """A whole-number setting (at least 1)."""
    try:
        return max(1, int(ENV(name, str(default)) or default))
    except ValueError:
        return default


def slot(now_fn: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> str:
    """Waits for a free request slot. Returns "" when the call may go, or why it may not (daily limit / waited too long)."""
    t0 = now_fn()
    while True:
        now = now_fn()
        with _LOCK:
            while _MINUTE and now - _MINUTE[0] >= 60:
                _MINUTE.popleft()
            while _DAY and now - _DAY[0] >= 86400:
                _DAY.popleft()
            if len(_DAY) >= _int("AI_CLOUD_RPD", 1000):
                STATS["refused_day"] += 1
                return f"cloud AI daily limit reached ({len(_DAY)} requests in 24 h, AI_CLOUD_RPD)"
            if len(_MINUTE) < _int("AI_CLOUD_RPM", 10):
                _MINUTE.append(now)
                _DAY.append(now)
                STATS["waited_s"] += now - t0
                return ""
            wait = 60 - (now - _MINUTE[0]) + 0.05
        if now - t0 + wait > MAX_WAIT_S:
            return "cloud AI busy: no free request slot for 10 minutes (AI_CLOUD_RPM)"
        sleep(min(wait, 5.0))


def retry_after(headers: Any, body: bytes) -> float:
    """How long the cloud asks to wait after a 429: the Retry-After header or Gemini's "retryDelay": "17s"."""
    try:
        if headers and headers.get("Retry-After"):
            return min(120.0, max(1.0, float(headers.get("Retry-After"))))
    except ValueError:
        pass
    m = re.search(rb'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body or b"")
    return min(120.0, max(1.0, float(m.group(1)))) if m else 20.0


def state() -> dict[str, Any]:
    """For /api/status and hydra ai: on/off, model, requests in the last minute / day, counters."""
    with _LOCK:
        now = time.time()
        minute = sum(1 for t in _MINUTE if now - t < 60)
        day = sum(1 for t in _DAY if now - t < 86400)
    return {"on": cloud_on(), "model": ENV("AI_CLOUD_MODEL", ""), "minute": minute, "day": day,
            "rpm": _int("AI_CLOUD_RPM", 10), "rpd": _int("AI_CLOUD_RPD", 1000), **STATS}


def forward(path: str, body: bytes | None, write_head: Callable[[int, str], None],
            write: Callable[[bytes], None]) -> None:
    """Sends one model request to the cloud and passes the answer (also a stream) back unchanged.

    write_head(status, content_type) is called once, then write(chunk) for the body."""
    target = ENV("AI_CLOUD_URL", "").rstrip("/") + PATHS[path]
    key = read_secret("ai_cloud_key")
    if body is not None:
        try:   # the model name Holmes sends is replaced by the configured one (one place to change it)
            data = json.loads(body)
            if ENV("AI_CLOUD_MODEL", ""):
                data["model"] = ENV("AI_CLOUD_MODEL", "")
            body = json.dumps(data).encode()
        except ValueError:
            pass
    for attempt in range(5):
        if body is not None:
            why = slot()
            if why:
                _error(write_head, write, 429, why)
                return
        STATS["calls"] += 1
        req = urllib.request.Request(target, data=body, method="POST" if body is not None else "GET",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            resp = urllib.request.urlopen(req, timeout=600, context=build_ssl_context(True))
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if exc.code == 429 and attempt < 4:
                STATS["retries_429"] += 1
                time.sleep(retry_after(exc.headers, raw))
                continue
            STATS["errors"] += 1
            write_head(exc.code, exc.headers.get("Content-Type") or "application/json")
            write(raw)
            return
        except (urllib.error.URLError, OSError) as exc:
            STATS["errors"] += 1
            _error(write_head, write, 502, f"cloud AI not reachable: {exc}")
            return
        with resp:
            write_head(resp.status, resp.headers.get("Content-Type") or "application/json")
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                write(chunk)
        return
    _error(write_head, write, 429, "cloud AI kept answering 429 (too many requests)")


def _error(write_head: Callable[[int, str], None], write: Callable[[bytes], None], code: int, msg: str) -> None:
    """An OpenAI-style error answer (LiteLLM shows the message)."""
    write_head(code, "application/json")
    write(json.dumps({"error": {"message": msg, "type": "hydra_cloud_relay", "code": code}}).encode())
