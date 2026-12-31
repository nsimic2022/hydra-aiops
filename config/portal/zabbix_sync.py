"""Hydra portal — zabbix_sync: Zabbix stays the source of truth: a read-only sync (*.get with the hydra-read token) sends what the
webhook missed (new, resolved, ACK / suppress changes), at start, on a timer, by a button or hydra zabbix sync.
A new problem goes to hydra-intake (archive + AI rule); every other change straight into hydra.alert_events."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from zabbix_events import alert_row, write_alert_rows
from ai_queue import (
    _ASK_INFO,
    _ASK_LOCK,
    stop_ctl,
)
from core import (
    CH_MAX_BYTES,
    ENV,
    SSL_NOVERIFY,
    SSL_VERIFY,
    _ch_query,
    _env_bool,
    _utc,
    read_secret,
)
from incidents import (
    _HAS_ACK,
)


# -----------------------------------------------------------------------------
# Sync with Zabbix (Zabbix stays the source of truth; Hydra only READS it)
# -----------------------------------------------------------------------------
# Zabbix pushes problems to Hydra (webhook). If Hydra was down, or a message was lost,
# this catches up: at start, every ZABBIX_SYNC_MINUTES (default 5) and on demand
# (SYNC button, "hydra zabbix sync"). With the read-only Zabbix token it reads the open
# problems and sends hydra-intake exactly what the webhook would have sent:
#   open in Zabbix, unknown to Hydra        → PROBLEM (High+ gets the AI analysis)
#   open in Hydra, resolved/closed in Zabbix → RESOLVED
#   ack / suppress differs                   → update (suppressed problems are hidden)
SEV_NAMES = ["Not classified", "Information", "Warning", "Average", "High", "Disaster"]
INTAKE_URL = ENV("INTAKE_URL", "http://intake:8090").rstrip("/") + "/alerts/zabbix"
SYNC_MAX_SEND = 200
_SYNC_LOCK = threading.Lock()
_SYNC_STATE: dict[str, Any] = {"at": 0, "ok": None, "msg": "not run yet", "added": 0, "resolved": 0, "updated": 0}


def _sync_minutes() -> int:
    """How often the portal syncs with Zabbix (ZABBIX_SYNC_MINUTES, 0 = only by hand)."""
    try:
        return max(0, int(ENV("ZABBIX_SYNC_MINUTES", "1") or 1))
    except ValueError:
        return 1


def _sync_min_severity() -> int:
    """Lowest Zabbix level that is synced — keep it the same as the Zabbix action (default Warning)."""
    name = (ENV("ZABBIX_SYNC_SEVERITY", "warning") or "warning").strip().lower()
    name = {"info": "information", "notclassified": "not classified"}.get(name.replace("_", ""), name)
    names = [n.lower() for n in SEV_NAMES]
    return names.index(name) if name in names else 2


def zbx_api(method: str, params: dict[str, Any]) -> Any:
    """One read-only Zabbix API call (*.get) with the hydra-read token."""
    url = ENV("ZABBIX_API_URL", "")
    token = read_secret("zabbix_api_token")
    if not url or not token:
        raise RuntimeError("Zabbix API URL or token is not set")
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode(),
                                 headers={"Content-Type": "application/json-rpc", "Authorization": f"Bearer {token}"})
    ctx = SSL_VERIFY if _env_bool("ZABBIX_VERIFY_SSL") else SSL_NOVERIFY
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        data = json.loads(resp.read(CH_MAX_BYTES))
    if "error" in data:
        err = data["error"]
        raise RuntimeError(str(err.get("data") or err.get("message") or err)[:200])
    return data.get("result")


def hydra_alert_states(ids: list[str] | None = None) -> dict[str, dict[str, Any]] | None:
    """Last known state per Zabbix event in Hydra (8 days): status and ack."""
    where = ""
    if ids is not None:
        clean = [i for i in ids if i.isascii() and i.isdigit()][:1000]
        if not clean:
            return {}
        where = " AND zabbix_event_id IN (" + ",".join(f"'{i}'" for i in clean) + ")"
    ack = "argMax(event_ack, (received_at, event_time))" if _HAS_ACK[0] else "''"
    rows = _ch_query(f"""SELECT zabbix_event_id AS id, argMax(status, (received_at, event_time)) AS st, {ack} AS ack,
        argMax(host, (received_at, event_time)) AS host
        FROM hydra.alert_events WHERE event_time > now() - INTERVAL 8 DAY AND match(zabbix_event_id, '^[0-9]+$'){where}
        GROUP BY id FORMAT JSON""")
    if rows is None:
        return None
    return {str(r["id"]): {"st": str(r.get("st") or ""), "ack": str(r.get("ack") or ""), "host": str(r.get("host") or "")}
            for r in rows}


def _intake_send(payload: dict[str, Any]) -> None:
    """Sends one alert event to hydra-intake, as the Zabbix webhook would have."""
    key = read_secret("zabbix_webhook_key") or read_secret("keep_zabbix_api_key")
    req = urllib.request.Request(INTAKE_URL, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "X-API-KEY": key})
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read(1024)


def _deliver(payload: dict[str, Any], ai: bool) -> None:
    """A NEW problem goes to hydra-intake (it archives it and applies the AI rule); every other state
    straight into INCIDENTS (Vector). When hydra-intake does not answer, the new problem is still
    written into INCIDENTS here (only its AI analysis waits for the next message)."""
    if ai:
        try:
            _intake_send(payload)
            return
        except OSError as exc:
            print(f"[hydra-portal] Zabbix sync: hydra-intake did not take event {payload.get('id')}: {exc}", flush=True)
    write_alert_rows([alert_row(payload)])


def _event_details(ids: list[str]) -> dict[str, dict[str, Any]]:
    """Name, trigger, host, IP and tags of Zabbix events (read-only)."""
    if not ids:
        return {}
    events = zbx_api("event.get", {"eventids": ids, "output": ["eventid", "objectid", "name", "severity", "clock", "r_eventid"],
                                   "selectHosts": ["hostid", "host", "name"], "selectTags": ["tag", "value"]}) or []
    hostids = sorted({h["hostid"] for e in events for h in e.get("hosts") or []})
    ips: dict[str, str] = {}
    if hostids:
        for h in zbx_api("host.get", {"hostids": hostids, "output": ["hostid"], "selectInterfaces": ["ip", "main"]}) or []:
            main = [i for i in h.get("interfaces") or [] if str(i.get("main")) == "1"] or h.get("interfaces") or []
            ips[h["hostid"]] = main[0].get("ip", "") if main else ""
    rids = [e["r_eventid"] for e in events if str(e.get("r_eventid") or "0") != "0"]
    rclock = {}
    if rids:
        rclock = {r["eventid"]: int(r.get("clock") or 0) for r in zbx_api("event.get", {"eventids": rids, "output": ["eventid", "clock"]}) or []}
    out = {}
    for e in events:
        host = (e.get("hosts") or [{}])[0]
        out[e["eventid"]] = {"objectid": e.get("objectid", ""), "name": e.get("name", ""), "severity": int(e.get("severity") or 0),
                             "clock": int(e.get("clock") or 0), "host": host.get("host", ""), "hostname": host.get("name", ""),
                             "ip": ips.get(host.get("hostid", ""), ""), "tags": e.get("tags") or [],
                             "rclock": rclock.get(str(e.get("r_eventid") or ""), 0)}
    return out


def _sync_payload(eid: str, d: dict[str, Any], status: str, action: str, ack: bool, when: float) -> dict[str, Any]:
    """The webhook message for a problem found by the sync (new, resolved, ACK or suppress changed)."""
    sev = SEV_NAMES[min(max(d["severity"], 0), 5)]
    return {"id": eid, "triggerId": d["objectid"], "name": d["name"], "service": d["host"], "hostName": d["hostname"],
            "hostIp": d["ip"], "severity": sev, "zabbixSeverity": sev, "status": status,
            "lastReceived": _utc(when), "tags": json.dumps(d["tags"]), "url": ENV("ZABBIX_WEB_URL", ""),
            # The media type sends only "acknowledged" and "...suppressed" (it reads "unsuppressed" as suppressed)
            "update_action": status if status in ("acknowledged", "suppressed") else "",
            "hydraAction": f"hydra sync: {action}" if action else "hydra sync", "event_ack": "Yes" if ack else "No",
            "ackUser": "", "description": "", "message": "", "time": "", "value": "0" if status == "RESOLVED" else "1"}


def zabbix_sync(trigger: str) -> dict[str, Any]:
    """One sync with Zabbix (start, timer, button, hydra zabbix sync); never two at once, the button at most every 30 s."""
    if trigger.startswith("button") and time.time() - int(_SYNC_STATE.get("at") or 0) < 30:
        return dict(_SYNC_STATE, msg=f"{_SYNC_STATE.get('msg', '')} (synced less than 30 s ago)")
    if not _SYNC_LOCK.acquire(blocking=False):
        return {"ok": False, "msg": "a sync is already running"}
    try:
        res = _zabbix_sync()
    except Exception as exc:  # noqa: BLE001 — reported in the portal, never fatal
        res = {"ok": False, "msg": f"{type(exc).__name__}: {str(exc)[:200]}"}
    finally:
        _SYNC_LOCK.release()
    res.update({"at": int(time.time()), "trigger": trigger})
    _SYNC_STATE.clear()
    _SYNC_STATE.update(res)
    if not res.get("ok") or res.get("added") or res.get("resolved") or res.get("updated"):
        print(f"[hydra-portal] Zabbix sync ({trigger}): {res.get('msg')}", flush=True)
    return res


def _zabbix_sync() -> dict[str, Any]:
    """Compares Zabbix's open problems with Hydra's and sends what the webhook missed."""
    if not ENV("ZABBIX_API_URL", "") or not read_secret("zabbix_api_token"):
        return {"ok": False, "msg": "Zabbix API URL or read-only token is not set"}
    known = hydra_alert_states()
    if known is None:
        return {"ok": False, "msg": "ClickHouse is not reachable"}
    since = int(time.time() - 7 * 86400)
    probs = zbx_api("problem.get", {"output": ["eventid", "acknowledged", "suppressed", "severity"], "source": 0, "object": 0,
                                    "time_from": since, "severities": list(range(_sync_min_severity(), 6)), "recent": False}) or []
    zopen = {p["eventid"]: p for p in probs}
    hopen = {i for i, k in known.items() if k["st"] in ("firing", "acknowledged", "suppressed")}
    # Open in Hydra but not in the list: still open below the sync level, or really resolved?
    gone = sorted(hopen - set(zopen))
    if gone:
        for p in zbx_api("problem.get", {"eventids": gone, "output": ["eventid", "acknowledged", "suppressed", "severity"],
                                         "recent": False}) or []:
            zopen[p["eventid"]] = p
    resolved = sorted(hopen - set(zopen))
    added = sorted(set(zopen) - set(known))
    changed = []
    for eid in sorted(hopen & set(zopen)):
        p, k = zopen[eid], known[eid]
        if (p.get("suppressed") == "1") != (k["st"] == "suppressed") or (p.get("acknowledged") == "1") != (k["ack"] == "Yes"):
            changed.append(eid)
    todo = (resolved + added + changed)[:SYNC_MAX_SEND]
    details = _event_details(todo)
    hidden = _not_visible([e for e in todo if e in resolved and e not in details], known)
    now = time.time()
    n_res = n_add = n_upd = 0
    for eid in todo:
        d = details.get(eid)
        if d is None:                      # event deleted in Zabbix (housekeeping): close it in Hydra
            if eid not in resolved or eid in hidden:
                continue                   # ... but never when the token simply cannot see that host
            d = {"objectid": "", "name": "", "severity": 0, "clock": now, "host": "", "hostname": "", "ip": "", "tags": [], "rclock": 0}
        if eid in resolved:
            _deliver(_sync_payload(eid, d, "RESOLVED", "", False, d["rclock"] or now), ai=False)
            n_res += 1
            continue
        p = zopen[eid]
        supp, ack = p.get("suppressed") == "1", p.get("acknowledged") == "1"
        if eid in added:
            status, action = ("suppressed", "suppressed") if supp else ("PROBLEM", "")
            # a new problem goes to hydra-intake: it starts the AI analysis (and so the email)
            _deliver(_sync_payload(eid, d, status, action, ack, d["clock"]), ai=True)
            n_add += 1
        else:
            k = known[eid]
            if supp:
                action = "suppressed"
            elif k["st"] == "suppressed":
                action = "unsuppressed"
            else:
                action = "acknowledged" if ack else "unacknowledged"
            _deliver(_sync_payload(eid, d, "suppressed" if supp else "acknowledged", action, ack, now), ai=False)
            n_upd += 1
    msg = (f"{len(zopen)} open in Zabbix; added {n_add}, resolved {n_res}, updated {n_upd}"
           + (f" (first {SYNC_MAX_SEND}, the rest next time)" if len(resolved + added + changed) > SYNC_MAX_SEND else ""))
    if hidden:
        hosts = sorted({known[e]["host"] for e in hidden if known[e].get("host")})
        msg += (f"; {len(hidden)} open in Hydra on hosts the read-only token cannot see"
                f" ({', '.join(hosts[:3])}{' …' if len(hosts) > 3 else ''}): not closed. Give the read-only user's"
                " group Read on their host groups")
    return {"ok": not hidden, "msg": msg, "added": n_add, "resolved": n_res, "updated": n_upd, "hidden": len(hidden)}


def _not_visible(eids: list[str], known: dict[str, dict[str, Any]]) -> set[str]:
    """Events whose host the read-only token cannot see (no permission on its host group).

    Zabbix answers such events, problems and hosts with nothing, exactly as if they were deleted, so
    the sync must not close them: their host is looked up, and if it is not visible they are left open."""
    names = sorted({known[e]["host"] for e in eids if known.get(e, {}).get("host")})
    if not names:
        return set()
    seen = {h.get("host", "") for h in zbx_api("host.get", {"output": ["host"], "filter": {"host": names}}) or []}
    return {e for e in eids if known.get(e, {}).get("host") and known[e]["host"] not in seen}


def sync_loop() -> None:
    """Background loop: a sync at start, then every ZABBIX_SYNC_MINUTES."""
    time.sleep(60)                     # first sync one minute after start (hydra-intake and ClickHouse are up)
    while True:
        if _sync_minutes() > 0:
            zabbix_sync("auto")
        time.sleep(max(1, _sync_minutes()) * 60)


def stop_closed_alerts() -> None:
    """AI analysis of a problem that was resolved, closed or suppressed in Zabbix meanwhile → stop it."""
    with _ASK_LOCK:
        items = [(i.get("event", ""), i["ctl"]) for i in _ASK_INFO.values() if i["kind"] == "alert" and i.get("event")]
    if not items:
        return
    states = hydra_alert_states([e for e, _c in items]) or {}
    for eid, ctl in items:
        st = states.get(eid, {}).get("st", "")
        if st in ("resolved", "suppressed"):
            ctl["closed"] = True
            stop_ctl(ctl, f"the problem was {st} in Zabbix")
