"""Hydra portal — holmes: Talking to HolmesGPT: Zabbix alerts (one analysis per host at a time, reused for ALERT_DEDUP_MINUTES), the SSE
stream turned into short JSON lines for the chat, live progress, and plain-words reasons when an analysis fails."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from light_mode import light_on, light_steps
from ai_queue import (
    ClientGone,
    HOLMES_TIMEOUT,
    HOLMES_URL,
    _AI_RESULT,
    _ASK_ACTIVE,
    _ASK_INFO,
    _ASK_LOCK,
    _HOLMES_SLOTS,
    _holmes_headers,
    ai_result,
    ask_finished,
    ask_register,
    ask_running,
    behavior_for,
    stop_ctl,
    verdict_of,
)
from core import (
    ENV,
    SSL_VERIFY,
    _short,
)


def ai_list() -> list[dict[str, Any]]:
    """Every AI question now running or waiting, with its progress (hydra ai, /internal/ai)."""
    now = time.time()
    with _ASK_LOCK:
        items = [{"id": me, "kind": i["kind"], "what": i["what"], "event": i.get("event", ""),
                  "state": "running" if me in _ASK_ACTIVE else "waiting",
                  "seconds": int(now - (_ASK_ACTIVE.get(me) or i["since"])), "ctl": i["ctl"]}
                 for me, i in sorted(_ASK_INFO.items())]
    for it in items:
        ctl = it.pop("ctl")
        if it["state"] == "running":
            pr = ai_progress(ctl)
            what = (f"thinking {pr['ai_idle'] // 60} min" if pr["ai_phase"] == "thinking" else f"tool {pr['ai_tool']}")
            ctx = f", context {_fmt_k(pr['ai_ctx'])}/{_fmt_k(pr['ai_ctx_max'])}" if pr["ai_ctx"] and pr["ai_ctx_max"] else ""
            it["detail"] = f"step {pr['ai_step']}/{pr['ai_max']}, {what}{ctx}"
        else:
            it["detail"] = ""
    return items


def ai_stop_all(reason: str) -> list[dict[str, Any]]:
    """Stops every running and waiting AI question (hydra ai stop, restart, update)."""
    items = ai_list()
    with _ASK_LOCK:
        ctls = [i["ctl"] for i in _ASK_INFO.values()]
    for ctl in ctls:
        stop_ctl(ctl, reason)
    return items


def with_ai_state(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The REAL AI status of each incident, never a guess:
    analyzing (running) | queued (#n) | finished | nonconclusive | failed | stopped | starting | none."""
    now = time.time()
    by_event: dict[str, dict[str, Any]] = {}
    by_host: dict[str, dict[str, Any]] = {}
    with _ASK_LOCK:
        waiting = sorted((i["since"], me) for me, i in _ASK_INFO.items() if me not in _ASK_ACTIVE)
        pos = {me: n + 1 for n, (_t, me) in enumerate(waiting)}
        for me, i in _ASK_INFO.items():
            if i["kind"] != "alert":
                continue
            running = me in _ASK_ACTIVE
            st = {"ai_status": "analyzing" if running else "queued",
                  "ai_secs": int(now - (_ASK_ACTIVE.get(me) or i["since"])), "ai_pos": pos.get(me, 0)}
            if running:
                st.update(ai_progress(i["ctl"]))
                st["ai_steps"] = list(((i["ctl"].get("prog") or {}).get("steps") or [])[-12:])
            st["ai_stages"] = list(i["ctl"].get("stages") or [])
            if i.get("event"):
                by_event[i["event"]] = st
            if i.get("what"):
                by_host[i["what"]] = st
        results = dict(_AI_RESULT)
    out = []
    for x in incidents:
        eid = str(x.get("id") or "")
        st = by_event.get(eid) or by_host.get(str(x.get("host") or "").lower())
        if st is None:
            text = str(x.get("ai_analysis") or "")
            res = results.get(eid)
            newer = res and res["at"] > int(x.get("ai_ts") or 0)
            if res and newer and res["state"] in ("failed", "stopped"):
                st = {"ai_status": res["state"], "ai_msg": res["msg"]}
            elif re.search(r"(?m)^_?AI analysis (stopped|skipped):", text):
                st = {"ai_status": "stopped"}
            elif text.startswith("Load test: AI skipped"):
                st = {"ai_status": "skipped"}
            elif text.startswith("AI paused"):
                st = {"ai_status": "paused"}
            elif text:
                st = {"ai_status": "nonconclusive" if verdict_of(text) == "nonconclusive" else "finished"}
            elif x.get("kind") in ("silent", "logx"):
                st = {"ai_status": "none"}
            elif x.get("severity") in ("high", "disaster") and now - int(x.get("started_ts") or now) < 120:
                st = {"ai_status": "starting"}
            else:
                st = {"ai_status": "none"}
        out.append(dict(x, **st))
    return out


# -----------------------------------------------------------------------------
# hydra-intake -> HolmesGPT through the portal (B1: alert storms)
# -----------------------------------------------------------------------------
# hydra-intake sends every alert at AI_MIN_SEVERITY or above here, not straight to HolmesGPT. The
# portal puts it in the SAME queue as questions from the chat (the local model can
# only do one thing at a time), and the same host is not investigated twice:
#  - an investigation for that host is already running -> wait and reuse its answer
#  - the host was investigated less than ALERT_DEDUP_MINUTES ago -> reuse that answer
#  - waited longer than ALERT_QUEUE_MAX_S -> HTTP 503 (hydra-intake tries again, later emails "AI analysis FAILED")
ALERT_QUEUE_MAX_S = 2700           # longest wait in the queue for an alert
_ALERT_LOCK = threading.Lock()
_ALERT_RUNNING: dict[str, threading.Event] = {}
_ALERT_DONE: dict[str, tuple[float, int, dict[str, Any]]] = {}
_ALERT_DONE_EVENT: dict[str, str] = {}   # which Zabbix event each remembered analysis was for


def _alert_dedup_s() -> int:
    """How long one analysis per host is reused for the next alert of that host (ALERT_DEDUP_MINUTES)."""
    try:
        return max(0, int(ENV("ALERT_DEDUP_MINUTES", "15") or 15)) * 60
    except ValueError:
        return 900


def _holmes_collect(payload: dict[str, Any], ctl: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """One HolmesGPT investigation over the stream (so it CAN be stopped), answered as one JSON."""
    out: dict[str, Any] = {}
    results: list[str] = []

    def emit(ev: dict[str, Any]) -> None:
        if ev.get("type") in ("done", "error"):
            out.update(ev)
        elif ev.get("type") == "tool_end":
            results.append(str(ev.get("preview") or ""))

    try:
        holmes_stream(dict(payload), emit, ctl)
    except ClientGone:
        pass
    if out.get("type") == "done":
        return 200, {"analysis": out.get("analysis", ""),
                     "tool_calls": [{"tool_name": t.get("tool", ""), "description": t.get("description", ""),
                                     "result": results[i] if i < len(results) else ""}
                                    for i, t in enumerate(out.get("tool_calls") or [])],
                     "conversation_history": out.get("conversation_history") or []}
    if ctl.get("stopped"):
        return _stopped_answer(ctl)
    return 502, {"error": out.get("error") or "HolmesGPT did not answer", "detail": out.get("detail", "")}


def _stopped_answer(ctl: dict[str, Any], waiting: bool = False) -> tuple[int, dict[str, Any]]:
    """Closed/suppressed in Zabbix → a normal answer (no "AI analysis FAILED" email)."""
    if ctl.get("closed"):
        return 200, {"analysis": f"AI analysis {'skipped' if waiting else 'stopped'}: {ctl['stopped']} "
                                 "before it finished.", "tool_calls": [], "conversation_history": []}
    return 504, {"error": f"AI analysis stopped{' while waiting' if waiting else ''}: {ctl['stopped']}"}


NO_ANSWER = "The model ended its turn without an answer"


def no_answer(result: dict[str, Any]) -> bool:
    """True when HolmesGPT came back without any answer text (a small model that stopped or ran out of room)."""
    text = str(result.get("analysis") or "").strip()
    return not text or text.startswith(NO_ANSWER)


# Alert storms: the SAME alert on many hosts at once (a switch, a site, a storage) is one cause.
# The first host is analysed; the others within AI_GROUP_SECONDS get that analysis (with a note
# naming the hosts), so a slow model is not busy 20 times with the same question.
_GROUP_LOCK = threading.Lock()
_GROUPS: dict[str, dict[str, Any]] = {}


def _group_s() -> int:
    """How long after the first alert the same alert on other hosts joins it (AI_GROUP_SECONDS; 0 = off)."""
    try:
        return max(0, int(ENV("AI_GROUP_SECONDS", "180") or 0))
    except ValueError:
        return 180


def group_key(alert_name: str) -> str:
    """The alert name without its numbers (interface, slot, values), lower case: what is 'the same alert'."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", alert_name or "")).strip().lower()[:200]


def group_join(alert_name: str, host: str, event: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(joined, led): the leading analysis this alert waits for (another host, same alert, within
    AI_GROUP_SECONDS), or the new group this alert leads (it is analysed; finish it with group_done(led, …)).
    (None, None) = no grouping. The leader keeps its own group object, so a group replaced in _GROUPS
    (window over, a new storm of the same alert) is still finished for the alerts that wait on it."""
    window = _group_s()
    key = group_key(alert_name)
    if not window or not key or not host:
        return None, None
    now = time.time()
    me = host.lower()
    with _GROUP_LOCK:
        # forget finished groups after an hour, unfinished ones only long after any wait would have ended
        for k in [k for k, g in _GROUPS.items()
                  if now - g["since"] > (max(window, 3600) if g["done"].is_set() else ALERT_QUEUE_MAX_S + 3600)]:
            _GROUPS.pop(k, None)
        g = _GROUPS.get(key)
        if g and not g["done"].is_set() and now - g["since"] <= window and g["host"] != me:
            if me not in g["members"]:
                g["members"].append(me)
            return g, None
        if g and not g["done"].is_set() and g["host"] == me:
            return None, None          # the leading host itself again: analysed on its own, the group stays
        led = {"since": now, "host": me, "event": event, "members": [], "done": threading.Event(), "result": None}
        _GROUPS[key] = led
        return None, led


def group_done(led: dict[str, Any] | None, code: int, result: dict[str, Any]) -> None:
    """The leading analysis ended: the alerts waiting on THIS group get its answer."""
    if led is None:
        return
    with _GROUP_LOCK:
        led["result"] = (code, dict(result))
        led["done"].set()


def group_answer(g: dict[str, Any], host: str, ctl: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Waits for the leading analysis of the group and returns it for this host, with a note."""
    while not g["done"].wait(2):
        if ctl.get("stopped"):
            return _stopped_answer(ctl, waiting=True)
        if time.time() - g["since"] > ALERT_QUEUE_MAX_S:
            return 503, {"error": "the leading analysis of this alert storm did not finish — triage this alert manually"}
    code, res = g["result"]
    if code != 200:
        return code, dict(res)
    others = [h for h in g["members"] if h != host.lower()]
    note = (f"Alert storm: the same alert came from {len(g['members']) + 1} hosts within {_group_s() // 60 or 1} min "
            f"({', '.join([g['host']] + others[:9])}{' …' if len(others) > 9 else ''}). "
            f"Hydra analysed it once, on {g['host']} (event {g['event']}); that analysis is shown here. "
            "Re-analyze on this card analyses this host on its own.")
    out = dict(res)
    out["analysis"] = note + "\n\n" + str(res.get("analysis") or "")
    out["hydra_group"] = g["host"]
    return code, out


def forget_alert(key: str) -> None:
    """Drops a remembered analysis (an empty one must not be reused for the next alert of the host)."""
    with _ALERT_LOCK:
        _ALERT_DONE.pop(key, None)
        _ALERT_DONE_EVENT.pop(key, None)


def ask_for_alert(payload: dict[str, Any], key: str, ctl: dict[str, Any], kind: str = "alert",
                  event: str = "", what: str = "") -> tuple[int, dict[str, Any]]:
    """One Zabbix alert → HolmesGPT through the queue: at most one analysis per host at a time, reused for ALERT_DEDUP_MINUTES."""
    now = time.time()
    with _ALERT_LOCK:
        for k in [k for k, (t, _c, _r) in _ALERT_DONE.items() if now - t > _alert_dedup_s()]:
            _ALERT_DONE.pop(k, None)
            _ALERT_DONE_EVENT.pop(k, None)
        if key and key in _ALERT_DONE:
            t, code, res = _ALERT_DONE[key]
            mins = max(1, int((now - t) / 60))
            reused = dict(res)
            if event and event == _ALERT_DONE_EVENT.get(key):
                # the SAME Zabbix event came again (an update of it): it is analysed, reported and
                # emailed already — nothing new to store or send
                reused["hydra_same_event"] = True
            reused["analysis"] = (f"The same host was analyzed {mins} min ago — that analysis is shown again.\n\n"
                                  + str(res.get("analysis") or ""))
            return code, reused
        running = _ALERT_RUNNING.get(key) if key else None
        if running is None and key:
            _ALERT_RUNNING[key] = threading.Event()
    if running is not None:                       # same host is being investigated: wait for it
        while not running.wait(2):
            if ctl.get("stopped"):
                return _stopped_answer(ctl, waiting=True)
        return ask_for_alert(payload, key, ctl, kind, event, what)
    me = ask_register(kind, what or key, ctl, event)
    got = False
    ticket = _HOLMES_SLOTS.ticket(int(ctl.get("prio", 5)))
    try:
        t0 = time.time()
        while not (got := _HOLMES_SLOTS.acquire(ticket, timeout=2)):
            if ctl.get("stopped"):
                return _stopped_answer(ctl, waiting=True)
            if time.time() - t0 > ALERT_QUEUE_MAX_S:
                return 503, {"error": "HolmesGPT was busy too long (alert storm) — triage this alert manually"}
        if ctl.get("stopped"):
            return _stopped_answer(ctl, waiting=True)
        ask_running(me, ctl)
        label = f"{kind} {what or key or '-'}" + (f" (event {event})" if event else "")
        print(f"[hydra-portal] AI analysis started: {label}", flush=True)
        code, res = _holmes_collect(payload, ctl)
        print(f"[hydra-portal] AI analysis finished: {label}, HTTP {code}, "
              f"{int(time.time() - ctl['t_run'])} s", flush=True)
        if event:
            # stopped by a person or because the problem was closed = STOPPED; time limit or error = FAILED
            stopped = str(ctl.get("stopped") or "")
            state = ("failed" if stopped.startswith("time limit") else "stopped") if stopped else \
                ("finished" if code == 200 else "failed")
            log = (ctl.get("prog") or {}).get("log") or []
            secs = int(time.time() - ctl["t_run"])
            work = {"steps": list((ctl.get("prog") or {}).get("steps") or []), "stages": list(ctl.get("stages") or []),
                    "model": ENV("AI_LLM_MODEL", "")}
            if state == "finished" or ctl.get("closed"):
                ai_result(event, state, ctl.get("stopped") or "", log, secs, what or key, work)
            else:
                why = diagnose(ctl, str(res.get("error") or ""))
                ai_result(event, state, why, log, secs, what or key, work)
                print(f"[hydra-portal] AI analysis {state}: {label} — why: {why}", flush=True)
                threading.Thread(target=_after_failure, args=(event, label), name="model-check", daemon=True).start()
        # Only a real analysis is reused for the same host (not "stopped: resolved in Zabbix")
        if key and code == 200 and not ctl.get("stopped"):
            with _ALERT_LOCK:
                _ALERT_DONE[key] = (time.time(), code, res)
                _ALERT_DONE_EVENT[key] = event
        return code, res
    finally:
        ctl["done"].set()
        ask_finished(me)
        if got:
            _HOLMES_SLOTS.release()
        else:
            _HOLMES_SLOTS.cancel(ticket)
        if key:
            with _ALERT_LOCK:
                ev = _ALERT_RUNNING.pop(key, None)
            if ev is not None:
                ev.set()


def _sse_events(resp: Any):
    """Reads SSE (event:/data:) line by line and returns (name, data)."""
    event, data = "message", []
    while True:
        raw = resp.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data:
                payload = "\n".join(data)
                try:
                    yield event, json.loads(payload)
                except ValueError:
                    yield event, {"raw": payload}
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        try:
            yield event, json.loads("\n".join(data))
        except ValueError:
            pass


def ask_holmes_stream(question: str, history: list[Any] | None, mode: str, emit, ctl: dict[str, Any] | None = None) -> None:
    """Question from the portal chat (history, Fast/Deep mode) → holmes_stream."""
    payload: dict[str, Any] = {"ask": question}
    if history:
        payload["conversation_history"] = history
    controls = behavior_for(mode)
    if controls:
        payload["behavior_controls"] = controls
    holmes_stream(payload, emit, ctl, mode)


def _fmt_k(n: int) -> str:
    """11200 → '11.2K' (context tokens in the progress line)."""
    return f"{n / 1000:.1f}K" if n >= 1000 else str(n)


def _progress(ctl: dict[str, Any] | None, name: str, d: dict[str, Any]) -> None:
    """Flight recorder of one analysis: model step n, tools running or the model thinking, last activity,
    context use, and a short journal. One model step = the model answers (thinking), then calls tools."""
    if ctl is None:
        return
    now = time.time()
    p = ctl.setdefault("prog", {"round": 0, "phase": "thinking", "pending": 0, "tool": "", "act": now,
                                "since": now, "tstart": {}, "ctx": 0, "ctx_max": 0, "compacted": 0, "log": [],
                                "steps": [], "t0": now})
    log = p["log"]
    steps = p.setdefault("steps", [])     # the page's timeline: model thinking and every tool, with times

    def step(kind: str, **kw: Any) -> dict[str, Any]:
        s = {"kind": kind, "at": int(now - p.get("t0", now)), **kw}
        steps.append(s)
        del steps[:-40]
        return s

    def note(text: str) -> None:
        log.append(f"{time.strftime('%H:%M:%S', time.gmtime(now))}  {text}")
        del log[:-80]

    if name == "start_tool_calling":
        if p["phase"] != "tools":
            p["round"] += 1
            note(f"step {p['round']}: the model thought {int(now - p['since'])} s, now calls tools")
            step("think", secs=int(now - p["since"]), round=p["round"])
            p["phase"] = "tools"
        tid = str(d.get("id", ""))
        p["tstart"][tid] = now
        step("tool", id=tid, tool=str(d.get("tool_name", ""))[:60], status="running", secs=0)
        p["pending"] += 1
        p["tool"] = str(d.get("tool_name", ""))[:60]
        p["act"] = now
    elif name == "tool_calling_result":
        tid = str(d.get("tool_call_id", ""))
        res = d.get("result") if isinstance(d.get("result"), dict) else {}
        size = len(str(res.get("data") or res.get("error") or ""))
        took = now - p["tstart"].pop(tid, now)
        note(f"  {str(d.get('name') or p['tool'])[:40]}: {res.get('status', '?')}, {took:.1f} s, {_fmt_k(size)} chars")
        for s in reversed(steps):
            if s["kind"] == "tool" and s.get("id") == tid:
                s.update(status=str(res.get("status", "?"))[:20], secs=round(took, 1), chars=size,
                         desc=_short(d.get("description"), 200))
                break
        p["pending"] = max(0, p["pending"] - 1)
        p["act"] = now
        if p["pending"] == 0:
            p["phase"] = "thinking"
            p["since"] = now
    elif name == "token_count":
        md = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
        tok = md.get("tokens") if isinstance(md.get("tokens"), dict) else {}
        if tok.get("total_tokens"):
            p["ctx"] = int(tok["total_tokens"])
        if md.get("max_tokens"):
            p["ctx_max"] = int(md["max_tokens"])
        p["act"] = now
    elif name == "conversation_history_compaction_start":
        p["compacted"] += 1
        note("context almost full — HolmesGPT is shortening the conversation (compaction)")
        p["act"] = now
    elif name == "ai_message":
        p["act"] = now
    elif name == "error":
        note(f"HolmesGPT error: {str(d.get('msg') or d.get('description') or '')[:200]}")
    elif name == "ai_answer_end":
        step("answer", secs=int(now - p["since"]))


def ai_progress(ctl: dict[str, Any]) -> dict[str, Any]:
    """Progress of a running analysis: model step n of AI_MAX_STEPS, what it does now, context used, last activity."""
    p = ctl.get("prog") or {"round": 0, "phase": "thinking", "tool": "", "act": ctl.get("t_run") or time.time()}
    try:
        max_steps = light_steps() if light_on() else int(ENV("AI_MAX_STEPS", "30") or 30)
    except ValueError:
        max_steps = 30
    step = p["round"] if p["phase"] == "tools" else p["round"] + 1
    try:
        ctx_max = int(p.get("ctx_max") or ENV("AI_MAX_CONTEXT", "0") or 0)
    except ValueError:
        ctx_max = 0
    return {"ai_step": min(step, max_steps), "ai_max": max_steps, "ai_phase": p["phase"],
            "ai_tool": p.get("tool", ""), "ai_idle": int(time.time() - (p.get("act") or time.time())),
            "ai_ctx": int(p.get("ctx") or 0), "ai_ctx_max": ctx_max}


def diagnose(ctl: dict[str, Any], error: str) -> str:
    """Why an analysis did not finish, in plain words, from the flight recorder."""
    pr = ai_progress(ctl)
    p = ctl.get("prog") or {}
    why: list[str] = []
    if pr["ai_ctx"] and pr["ai_ctx_max"] and pr["ai_ctx"] >= 0.85 * pr["ai_ctx_max"]:
        why.append(f"the context was almost full ({_fmt_k(pr['ai_ctx'])} of {_fmt_k(pr['ai_ctx_max'])} tokens) — "
                   "too much data for this model (AI_MAX_CONTEXT)")
    if p.get("compacted"):
        why.append(f"the conversation had to be shortened {p['compacted']}× (context full)")
    if p.get("round", 0) >= pr["ai_max"]:
        why.append(f"the step limit was reached (AI_MAX_STEPS={pr['ai_max']})")
    if pr["ai_phase"] == "thinking" and pr["ai_idle"] >= 300:
        why.append(f"after step {p.get('round', 0)} the model was thinking for {pr['ai_idle'] // 60} min without an answer "
                   "— too slow for this hardware, or stuck")
    elif pr["ai_phase"] == "tools" and pr["ai_idle"] >= 120:
        why.append(f"the tool {pr['ai_tool']} did not answer for {pr['ai_idle'] // 60} min")
    if ctl.get("stopped") and not ctl.get("closed"):
        why.append(str(ctl["stopped"]))
    if error and not (ctl.get("stopped") and str(ctl["stopped"]) in error) and not any(error[:40] in w for w in why):
        why.append(error[:200])
    return "; ".join(why) or "no clear cause recorded"


def _after_failure(event: str, label: str) -> None:
    """After a failed analysis: is the model still alive? The answer is added to the explanation."""
    time.sleep(3)
    health = model_health()
    with _ASK_LOCK:
        res = _AI_RESULT.get(event)
        if res:
            res["msg"] = f"{res['msg']} · {health}"[:900]
            res["log"].append(f"{time.strftime('%H:%M:%S', time.gmtime())}  {health}")
    print(f"[hydra-portal] model check after {label}: {health}", flush=True)


def model_health() -> str:
    """Is the model alive? Only when it is free (one request at a time on CPU): a one-word question."""
    with _ASK_LOCK:
        if _ASK_ACTIVE:
            return "model check skipped: it is busy with another analysis"
    base = (ENV("AI_LLM_BASE_URL", "") or "").rstrip("/")
    if not base:
        return "model check skipped: AI_LLM_BASE_URL is not set"
    loaded = ""
    if ENV("AI_ENGINE", "") == "ollama" or base.endswith(":11434/v1"):
        try:
            with urllib.request.urlopen(base[:-3] + "/api/ps", timeout=10) as resp:
                models = json.loads(resp.read(65536)).get("models") or []
            loaded = ("model in memory: " + ", ".join(f"{m.get('name')} (context {m.get('context_length', '?')})" for m in models)
                      if models else "NO model in memory (unloaded — out of RAM?)")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return f"model check: Ollama does not answer ({type(exc).__name__}) — the llm container may be down"
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps({
        "model": ENV("AI_LLM_MODEL", ""), "max_tokens": 5, "stream": False,
        "messages": [{"role": "user", "content": "Reply with the single word OK."}]}).encode(),
        headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120, context=SSL_VERIFY) as resp:
            resp.read(65536)
        alive = f"model alive: answered a short test in {time.time() - t0:.0f} s"
    except urllib.error.HTTPError as exc:
        alive = f"model server answers (HTTP {exc.code} to the test)"
    except (urllib.error.URLError, OSError) as exc:
        alive = f"model did NOT answer a short test in {time.time() - t0:.0f} s ({type(exc).__name__}) — stuck or overloaded"
    return f"{alive}; {loaded}" if loaded else alive


def holmes_stream(payload: dict[str, Any], emit, ctl: dict[str, Any] | None = None, mode: str = "") -> None:
    """HolmesGPT with stream=true; turns the events into short JSON lines. Always streaming:
    when the stream is closed (user, time limit, hydra ai stop) HolmesGPT stops after its
    current step, instead of finishing a long investigation nobody waits for."""
    payload["stream"] = True
    req = urllib.request.Request(f"{HOLMES_URL}/api/chat", data=json.dumps(payload).encode(),
                                 headers=_holmes_headers(), method="POST")
    t0 = time.time()
    tools: list[dict[str, str]] = []
    names: dict[str, str] = {}
    try:
        resp = urllib.request.urlopen(req, timeout=HOLMES_TIMEOUT)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        msg = "HolmesGPT rejects the API key (secrets/holmes_api_key)" if exc.code == 401 else f"HolmesGPT returned HTTP {exc.code}"
        emit({"type": "error", "error": msg, "detail": detail})
        return
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        emit({"type": "error", "error": "HolmesGPT is not reachable", "detail": str(exc)[:300]})
        return
    if ctl is not None:
        ctl["resp"] = resp
        if ctl["gone"].is_set() or ctl.get("stopped"):
            resp.close()
            if ctl.get("stopped"):
                emit({"type": "error", "error": f"Stopped: {ctl['stopped']}"})
            return
    meta = {"model": ENV("AI_LLM_MODEL", ""), "mode": mode or "default"}
    try:
        ctype = resp.headers.get("Content-Type", "")
        if "event-stream" not in ctype:
            # Older version without streaming: the whole answer at once
            try:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            except ValueError:
                emit({"type": "error", "error": "HolmesGPT returned an unexpected response"})
                return
            for t in data.get("tool_calls") or []:
                if isinstance(t, dict):
                    tools.append({"tool": str(t.get("tool_name", "")), "description": _short(t.get("description"), 300)})
            meta["duration_s"] = int(time.time() - t0)
            meta["streamed"] = False
            emit({"type": "done", "analysis": str(data.get("analysis") or ""),
                  "conversation_history": data.get("conversation_history") or [], "tool_calls": tools, "meta": meta})
            return
        for name, d in _sse_events(resp):
            if not isinstance(d, dict):
                continue
            _progress(ctl, name, d)
            if name == "start_tool_calling":
                tid = str(d.get("id", ""))
                names[tid] = str(d.get("tool_name", ""))
                emit({"type": "tool_start", "id": tid, "tool": names[tid]})
            elif name == "tool_calling_result":
                tid = str(d.get("tool_call_id", ""))
                res = d.get("result") if isinstance(d.get("result"), dict) else {}
                tool = str(d.get("name") or names.get(tid, ""))
                desc = _short(d.get("description"), 300)
                status = str(res.get("status", ""))
                body = res.get("error") if res.get("error") else res.get("data")
                tools.append({"tool": tool, "description": desc})
                emit({"type": "tool_end", "id": tid, "tool": tool, "description": desc, "status": status,
                      "params": _short(res.get("params"), 600), "preview": _short(body, 3000)})
            elif name == "ai_message":
                text = str(d.get("content") or d.get("reasoning") or "").strip()
                if text:
                    emit({"type": "thought", "content": _short(text, 2000)})
            elif name == "conversation_history_compaction_start":
                emit({"type": "info", "text": "Compacting a long conversation history…"})
            elif name == "approval_required":
                emit({"type": "error", "error": "HolmesGPT asked for approval of an action — Hydra is read-only, the investigation was stopped."})
                return
            elif name == "error":
                emit({"type": "error", "error": str(d.get("msg") or d.get("description") or "HolmesGPT error")[:500]})
                return
            elif name == "ai_answer_end":
                meta["duration_s"] = int(time.time() - t0)
                meta["streamed"] = True
                emit({"type": "done", "analysis": str(d.get("analysis") or ""),
                      "conversation_history": d.get("conversation_history") or [], "tool_calls": tools, "meta": meta})
                return
        if ctl is not None and ctl.get("stopped"):
            emit({"type": "error", "error": f"Stopped: {ctl['stopped']}"})
        else:
            emit({"type": "error", "error": "HolmesGPT ended the answer before it finished"})
    except (TimeoutError, OSError) as exc:
        if ctl is not None and ctl["gone"].is_set():
            raise ClientGone() from exc
        if ctl is not None and ctl.get("stopped"):
            emit({"type": "error", "error": f"Stopped: {ctl['stopped']}"})
            return
        emit({"type": "error", "error": "HolmesGPT is not responding (timeout)", "detail": str(exc)[:200]})
    finally:
        resp.close()
