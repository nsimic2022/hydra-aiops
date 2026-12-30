"""Hydra portal — incident_actions: Manual actions on an incident: Re-analyze (the same question as Keep's), Stop, Dismiss (Hydra only; Zabbix
is not changed), and the details the chat commands inc / an show."""
from __future__ import annotations

import base64
import glob
import json
import os
import re
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import zammad_tickets
from host_history import add_footer as history_footer, facts as history_facts, section as history_section, stages as history_stages
from light_mode import light_on, light_question, mark as light_mark

from ai_queue import (
    HOLMES_MAX_PARALLEL,
    _AI_RESULT,
    _ASK_ACTIVE,
    _ASK_INFO,
    _ASK_LOCK,
    _ASK_WAITING,
    ai_result,
    ai_work,
    alert_behavior,
    new_ctl,
    stop_ctl,
    verdict_of,
    watchdog,
)
from core import (
    ENV,
    SSL_VERIFY,
    _ch_query,
    ch_scheme,
    read_secret,
)
from holmes import (
    ask_for_alert,
    with_ai_state,
)
from incidents import (
    _HAS_ACK,
)
from inventory_api import (
    inventory_context,
    inventory_index,
)
from memory import (
    memory_for,
)
from skills_api import (
    SKILLS,
    SKILLS_DIR,
    alert_facts,
    skill_hint,
)


# -----------------------------------------------------------------------------
# Manual actions on an incident: re-analyze, stop, dismiss, details (chat "inc", "an")
# -----------------------------------------------------------------------------
KEEP_WF_TRIAGE = ENV("HYDRA_KEEP_WORKFLOWS", "/hydra/keep-workflows") + "/ai_incident_triage.yaml"
_MUSTACHE = re.compile(r"\{\{\{?\s*alert\.(\w+)\s*\}?\}\}")


def alert_prompt(d: dict[str, Any]) -> str:
    """The SAME question Keep asks (read from the Keep workflow, one source), filled in for this event."""
    lines: list[str] = []
    try:
        with open(KEEP_WF_TRIAGE, encoding="utf-8") as fh:
            src = fh.read().splitlines()
        for n, line in enumerate(src):
            if line.strip() == "ask: |":
                ind = len(line) - len(line.lstrip())
                for nxt in src[n + 1:]:
                    if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= ind:
                        break
                    lines.append(nxt)
                break
    except OSError:
        pass
    if not lines:
        lines = ["Investigate this Zabbix alert (read-only) and find the most likely root cause:",
                 "- Alert name: {{{ alert.name }}}", "- Host: {{ alert.hostname }} ({{ alert.ip_address }})",
                 "- Severity: {{ alert.zabbixSeverity }}", "- Zabbix event ID: {{ alert.id }}"]
    body = textwrap.dedent("\n".join(lines)).strip()
    values = {"name": d.get("name", ""), "hostname": d.get("host", ""), "ip_address": d.get("ip", ""),
              "zabbixSeverity": d.get("severity", ""), "lastReceived": d.get("first", ""), "id": d.get("id", ""),
              "triggerId": d.get("trigger", ""), "environment": d.get("env", ""), "description": "", "message": ""}
    return _MUSTACHE.sub(lambda m: str(values.get(m.group(1), "")), body)


def incident_details(event: str) -> dict[str, Any] | None:
    """The last known state of one Zabbix event from hydra.alert_events (name, host, IP, trigger, level, times)."""
    if not (event.isascii() and event.isdigit()):
        return None
    k = "(received_at, event_time)"
    rows = _ch_query(f"""SELECT argMax(alert_name, {k}) AS name, argMax(host, {k}) AS host, argMax(host_ip, {k}) AS ip,
        argMax(zabbix_trigger_id, {k}) AS trigger, argMax(environment, {k}) AS env,
        argMax(zabbix_severity, {k}) AS zs, argMax(severity, {k}) AS ks, argMax(status, {k}) AS status,
        toString(min(event_time)) AS first, toString(max(event_time)) AS last, count() AS rows
        FROM hydra.alert_events WHERE zabbix_event_id = {{event:String}} FORMAT JSON""", {"event": event})
    if not rows or not int(rows[0].get("rows") or 0):
        return None
    r = rows[0]
    sev = str(r.get("zs") or r.get("ks") or "").lower()
    return {"id": event, "name": r["name"], "host": r["host"], "ip": r["ip"], "trigger": r["trigger"], "env": r["env"],
            "severity": sev, "status": r["status"], "first": r["first"], "last": r["last"]}


def _archive_report(d: dict[str, Any], res: dict[str, Any], who: str) -> None:
    """A manual analysis goes to hydra.ai_reports exactly like Keep's (Vector, internal port, password)."""
    calls = "".join(f"{t.get('tool_name', '')} — {t.get('description', '')}\n" for t in res.get("tool_calls") or [])
    body = {"alert_fingerprint": "", "alert_name": d["name"], "alert_source": "zabbix", "zabbix_event_id": d["id"],
            "zabbix_trigger_id": d["trigger"], "host": d["host"], "host_ip": d["ip"], "severity": d["severity"],
            "environment": d["env"], "alert_started_at": d["first"], "alert_description": "",
            "ai_analysis": res.get("analysis", ""), "ai_model": ENV("AI_LLM_MODEL", ""), "ai_tool_calls": calls,
            "notified_to": f"manual re-analysis by {who}"}
    auth = base64.b64encode(f"keep:{read_secret('vector_ingest_password')}".encode()).decode()
    req = urllib.request.Request(ENV("VECTOR_REPORTS_URL", "http://vector:8688/"), data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read(1024)


def reanalyze(event: str, who: str, skill: str = "") -> dict[str, Any]:
    """Re-analyze: the same question as Keep's, put into the AI queue; the answer is archived like Keep's."""
    with _ASK_LOCK:
        if any(i.get("event") == event for i in _ASK_INFO.values()):
            return {"ok": False, "msg": f"event {event} is already being analyzed or waiting"}
    d = incident_details(event)
    if d is None:
        return {"ok": False, "msg": f"event {event} is not in Hydra (only Zabbix events Hydra received)"}

    def run() -> None:
        ctl = new_ctl()
        threading.Thread(target=watchdog, args=(ctl,), name="reanalyze-guard", daemon=True).start()
        light = light_on()
        hist = history_facts(event, d["host"], d["name"])
        if light:
            # Light AI mode (tests): the same short question as for a new alert (light_mode.py)
            fields = {"name": d["name"], "host": d["host"], "ip": d["ip"], "severity": d.get("severity", ""),
                      "time": d.get("first", ""), "event": event, "trigger": d.get("trigger", "")}
            payload: dict[str, Any] = {"ask": light_question(fields, inventory_index().card_line(d["host"], d["ip"]),
                                                             history_section(hist, d["host"], compact=True))}
        else:
            ctx = inventory_context(d["host"], d["ip"])
            hint, _found = skill_hint(alert_facts(d["host"], d["ip"], event, d["name"]), skill)
            mem = memory_for(event, d["host"], d["name"])
            hs = history_section(hist, d["host"])
            payload = {"ask": alert_prompt(d) + "".join(f"\n\n{x}" for x in (ctx, hint, mem, hs) if x)}
        found_names = [] if light else [m["name"] for m in _found]
        ctl["stages"] = history_stages(hist, inventory_index().card_line(d["host"], d["ip"]), found_names,
                                       "" if light else mem, light)
        if alert_behavior():
            payload["behavior_controls"] = alert_behavior()
        code, res = ask_for_alert(payload, "", ctl, "alert", event, d["host"].lower())
        ctl["done"].set()
        if light and code == 200:
            res = light_mark(res)
        if code == 200:
            res = history_footer(res, hist)
        if code == 200 and not ctl.get("stopped"):
            try:
                _archive_report(d, res, who)
            except (urllib.error.URLError, OSError) as exc:
                ai_result(event, "failed", f"analysis done, but not saved: {exc}")
            # optional helpdesk: the new analysis as an internal note on the incident's ticket
            zammad_tickets.on_analysis(event, f"(re-analysis requested by {who})\n\n{res.get('analysis', '')}", True)

    threading.Thread(target=run, name=f"reanalyze-{event}", daemon=True).start()
    print(f"[hydra-portal] re-analysis of event {event} ({d['host']}) requested by {who}"
          + (f" with skill {skill}" if skill else ""), flush=True)
    return {"ok": True, "msg": f"new analysis of event {event} ({d['name']} on {d['host']}) is in the AI queue"}


def stop_event(event: str, who: str) -> dict[str, Any]:
    """Stops the running or waiting analysis of one event."""
    with _ASK_LOCK:
        ctls = [i["ctl"] for i in _ASK_INFO.values() if i.get("event") == event]
    if not ctls:
        return {"ok": False, "msg": f"no analysis of event {event} is running or waiting"}
    for ctl in ctls:
        ctl["closed"] = True
        stop_ctl(ctl, f"stopped by {who}")
    return {"ok": True, "msg": f"analysis of event {event} stopped — the model is free"}


DISMISS_REASONS = ("dismissed", "not important", "known issue", "test", "duplicate", "other")


def dismiss(event: str, who: str, reason: str, comment: str) -> tuple[int, dict[str, Any]]:
    """Hides an incident in Hydra (who, why, when in hydra.incident_dismissals); Zabbix is not changed."""
    d = incident_details(event)
    if d is None:
        return 404, {"error": f"event {event} is not in Hydra"}
    pw, host_ch = read_secret("ch_rating_password"), ENV("CLICKHOUSE_HOST", "")
    if not pw or not host_ch:
        return 503, {"error": "ClickHouse or the portal account is not set up (hydra update)"}
    row = {"zabbix_event_id": event, "host": d["host"][:255], "alert_name": d["name"][:500],
           "reason": reason, "comment": comment[:500], "dismissed_by": who[:128] or "unknown"}
    query = urllib.parse.urlencode({"query": "INSERT INTO hydra.incident_dismissals "
                                             "(zabbix_event_id, host, alert_name, reason, comment, dismissed_by) FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                 data=json.dumps(row, ensure_ascii=False).encode(), method="POST",
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=SSL_VERIFY) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        return 503, {"error": "dismissals table or permission missing — run hydra update "
                              "(external ClickHouse: re-run out/clickhouse_init.sql)", "detail": detail}
    except (urllib.error.URLError, OSError) as exc:
        return 502, {"error": "ClickHouse is not reachable", "detail": str(exc)[:200]}
    with _ASK_LOCK:
        ctls = [i["ctl"] for i in _ASK_INFO.values() if i.get("event") == event]
    for ctl in ctls:
        ctl["closed"] = True
        stop_ctl(ctl, f"dismissed in Hydra by {who}")
    print(f"[hydra-portal] incident {event} ({d['host']}) dismissed by {who}: {reason}", flush=True)
    return 200, {"ok": True, "msg": f"incident {event} hidden in Hydra ({reason}). Close it in Zabbix to close the problem."}


def incident_ai_work(event: str) -> tuple[int, dict[str, Any]]:
    """What the AI did for one event (the AI timeline on the incident card and in the archive): the stages Hydra
    prepared, every model step and tool with its time, the sources, the model, how long. From the portal's memory
    when it has this analysis (with times), else from the saved report (tools only)."""
    if not (event.isascii() and event.isdigit()):
        return 400, {"error": "event id is a number"}
    mem = ai_work(event)
    rows = _ch_query("""SELECT toUnixTimestamp(max(created_at)) AS at, argMax(ai_tool_calls, created_at) AS tools,
        argMax(ai_model, created_at) AS model FROM hydra.ai_reports WHERE zabbix_event_id = {e:String} FORMAT JSON""",
                     {"e": event}) or []
    rep = rows[0] if rows and int(rows[0].get("at") or 0) > 0 else {}
    out: dict[str, Any] = {"event": event, "stages": [], "steps": [], "secs": 0, "model": "", "at": 0, "from": "none"}
    if mem and (not rep or int(mem.get("at") or 0) >= int(rep.get("at") or 0) - 300):
        out.update(stages=mem.get("stages") or [], steps=mem.get("steps") or [], secs=int(mem.get("secs") or 0),
                   model=mem.get("model") or "", at=int(mem.get("at") or 0), state=mem.get("state", ""),
                   msg=mem.get("msg", ""), **{"from": "portal"})
    elif rep:
        steps = []
        for line in str(rep.get("tools") or "").splitlines():
            tool, _sep, desc = line.partition(" — ")
            if tool.strip():
                steps.append({"kind": "tool", "tool": tool.strip()[:60], "desc": desc.strip()[:200], "status": "success"})
        out.update(steps=steps, model=str(rep.get("model") or ""), at=int(rep.get("at") or 0), **{"from": "report"})
    return 200, out


def incident_info(event: str) -> dict[str, Any] | None:
    """Everything Hydra knows about one Zabbix event (chat command "inc")."""
    d = incident_details(event)
    if d is None:
        return None
    upd = "update_action, ack_user" if _HAS_ACK[0] else "'' AS update_action, '' AS ack_user"
    d["timeline"] = _ch_query(f"""SELECT formatDateTime(event_time, '%d.%m. %H:%i') AS t, status, {upd}
        FROM hydra.alert_events WHERE zabbix_event_id = {{event:String}} ORDER BY received_at LIMIT 12 FORMAT JSON""",
        {"event": event}) or []
    rep_ = _ch_query("""SELECT formatDateTime(created_at, '%d.%m. %H:%i') AS t, ai_model, substring(ai_analysis, 1, 1500) AS text,
        notified_to FROM hydra.ai_reports WHERE zabbix_event_id = {event:String} ORDER BY created_at DESC LIMIT 1 FORMAT JSON""",
        {"event": event})
    d["report"] = rep_[0] if rep_ else None
    if d["report"]:
        d["report"]["verdict"] = verdict_of(d["report"]["text"])
    if d["trigger"]:
        occ = _ch_query("""SELECT uniqExact(zabbix_event_id) AS n FROM hydra.alert_events
            WHERE zabbix_trigger_id = {trig:String} AND event_time > now() - INTERVAL 30 DAY FORMAT JSON""",
            {"trig": str(d["trigger"])})
        d["occurrences_30d"] = int(occ[0]["n"]) if occ else 0
    dis = _ch_query("""SELECT formatDateTime(dismissed_at, '%d.%m. %H:%i') AS t, dismissed_by, reason, comment
        FROM hydra.incident_dismissals WHERE zabbix_event_id = {event:String} ORDER BY dismissed_at DESC LIMIT 1 FORMAT JSON""",
        {"event": event})
    d["dismissed"] = dis[0] if dis else None
    st = with_ai_state([{"id": event, "host": d["host"], "severity": d["severity"],
                         "ai_analysis": (d["report"] or {}).get("text", ""), "started_ts": 0}])[0]
    with _ASK_LOCK:
        running = [i["ctl"] for i in _ASK_INFO.values() if i.get("event") == event]
        res = dict(_AI_RESULT.get(event) or {})
    d["ai_log"] = ((running[0].get("prog") or {}).get("log") if running else res.get("log")) or []
    d["ai_msg"] = st.get("ai_msg", "")
    d["ai_status"], d["ai_secs"], d["ai_pos"] = st.get("ai_status"), st.get("ai_secs", 0), st.get("ai_pos", 0)
    d["zabbix_url"] = ENV("ZABBIX_WEB_URL", "")
    d["inv"] = inventory_index().card_line(d.get("host", ""), d.get("ip", ""))
    d["ticket"] = zammad_tickets.ticket_for(event)
    return d


def ask_queue_state() -> dict[str, Any]:
    """AI queue in short: slots, running, waiting, the oldest running (for /api/status)."""
    now = time.time()
    with _ASK_LOCK:
        active = list(_ASK_ACTIVE.values())
        waiting = len(_ASK_WAITING)
    return {"slots": HOLMES_MAX_PARALLEL, "active": len(active), "waiting": waiting,
            "oldest_s": int(now - min(active)) if active else 0}


def list_skills() -> list[dict[str, str]]:
    """Skills the AI uses (runtime/skills/active; the standard folder until the editor has run)."""
    out = []
    base = SKILLS.active if glob.glob(os.path.join(SKILLS.active, "*", "SKILL.md")) else SKILLS_DIR
    for path in sorted(glob.glob(os.path.join(base, "*", "SKILL.md"))):
        name, desc = os.path.basename(os.path.dirname(path)), ""
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read(20000)
        except OSError:
            continue
        if text.startswith("---"):
            head = text.split("---", 2)[1] if text.count("---") >= 2 else ""
            for line in head.splitlines():
                key, _, val = line.partition(":")
                val = val.strip().strip("'\"")
                if key.strip() == "name" and val:
                    name = val
                elif key.strip() == "description" and val:
                    desc = val
        out.append({"name": name, "description": desc[:400]})
    return out
