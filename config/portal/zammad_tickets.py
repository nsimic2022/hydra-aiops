"""Hydra portal — zammad_tickets: one Zammad ticket per incident (optional module "zammad").

When the module is on (HYDRA_MODULES contains "zammad"):
  * a NEW Zabbix problem at or above ZAMMAD_TICKET_SEVERITY (default High) opens one ticket, in the
    group from the Zabbix tag ZAMMAD_TEAM_TAG ("team") or ZAMMAD_DEFAULT_GROUP (NOC), for the
    organization named by the Zabbix tag ZAMMAD_CUSTOMER_TAG ("customer") or "Internal";
    the first article is an INTERNAL note with the alarm, the host and the links;
  * when the AI analysis ends, it is added to the same ticket as an internal note;
  * when Zabbix resolves the problem, an internal note says so (people close the ticket);
  * customers: only for an organization with a contract (field "Contract" ≠ none) and a customer
    contact. They get a short email when the ticket opens and, only when the organization has
    "Customer gets AI summary" = yes, the "Summary" part of the analysis with IP addresses removed.
    The full analysis never goes to a customer (it describes internal systems).
Zammad decides everything else with its own rules: SLAs, escalation, who of the group gets which
notification. Hydra only writes to Zammad, through its own agent account (hydra@<domain>), and
never writes to Zabbix.

Calls run one at a time in a background worker, so INCIDENTS (1-2 s) never waits for Zammad, and
an alarm storm does not flood it. Event → ticket is kept in runtime/portal/zammad-tickets.json.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import ENV, read_secret

_LEVELS = {"not classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4, "disaster": 5}
_PRIORITY = {5: "3 high", 4: "3 high", 3: "2 normal", 2: "2 normal"}
KEEP_DAYS = 120
_JOBS: "queue.Queue[tuple[str, tuple[Any, ...]]]" = queue.Queue(maxsize=5000)
_STARTED = threading.Event()
_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, Any]] = {}
STATS = {"opened": 0, "notes": 0, "customer_mails": 0, "errors": 0, "dropped": 0, "last_error": ""}


def enabled() -> bool:
    """The module is chosen in ./install.sh (HYDRA_MODULES)."""
    return "zammad" in {m.strip() for m in ENV("HYDRA_MODULES", "").split(",")}


def web_url() -> str:
    """The address people open (through Traefik and the Hydra sign-in)."""
    return ENV("ZAMMAD_WEB_URL", "") or f"https://zammad.{ENV('HYDRA_DOMAIN', 'hydra.local')}"


def _store_path() -> str:
    """runtime/portal/zammad-tickets.json (event → ticket)."""
    return os.path.join(os.environ.get("PORTAL_DATA_DIR", "/hydra/portal-data"), "zammad-tickets.json")


def _load() -> dict[str, dict[str, Any]]:
    """Event → ticket, as saved; {} when there is no file yet."""
    try:
        with open(_store_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict[str, dict[str, Any]]) -> None:
    """Saves event → ticket (atomic rename), without entries older than KEEP_DAYS."""
    cut = time.time() - KEEP_DAYS * 86400
    data = {k: v for k, v in data.items() if float(v.get("at") or 0) >= cut}
    path = _store_path()
    tmp = f"{path}.tmp"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def ticket_for(event: str) -> dict[str, Any] | None:
    """The ticket of a Zabbix event ({"id", "number", "url"}), or None (for the incident card and 'inc')."""
    if not enabled():
        return None
    with _LOCK:
        t = _load().get(str(event))
    if not t:
        return None
    return {"id": t["id"], "number": t["number"], "url": f"{web_url()}/#ticket/zoom/{t['id']}"}


def with_tickets(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds {"ticket": {"number", "url"}} to the incident cards that have a Zammad ticket."""
    if not enabled():
        return incidents
    with _LOCK:
        data = _load()
    base = web_url()
    return [dict(x, ticket={"number": data[str(x.get("id"))]["number"],
                            "url": f"{base}/#ticket/zoom/{data[str(x.get('id'))]['id']}"})
            if str(x.get("id")) in data else x for x in incidents]


# --- Zammad API ---------------------------------------------------------------------------------
def _api(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """One call to Zammad's REST API inside Docker, as hydra@<domain>; raises OSError on any failure."""
    url = ENV("ZAMMAD_URL", "http://zammad-nginx:8080").rstrip("/") + "/api/v1/" + path.lstrip("/")
    user = f"hydra@{ENV('HYDRA_DOMAIN', 'hydra.local')}"
    auth = base64.b64encode(f"{user}:{read_secret('zammad_hydra_password')}".encode()).decode()
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        raise OSError(f"Zammad {method} {path}: HTTP {exc.code} {' '.join(detail.split())[:300]}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise OSError(f"Zammad not reachable: {exc}") from None
    return json.loads(raw) if raw.strip() else {}


def _cached(key: str, fn, ttl: float = 300.0) -> Any:
    """Zammad lists that rarely change (groups, organizations, users), kept for ttl seconds."""
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    _CACHE[key] = (time.time(), value)
    return value


def _groups() -> dict[str, str]:
    """Active Zammad groups, lower-case name → name."""
    return _cached("groups", lambda: {str(g.get("name", "")).lower(): str(g.get("name", ""))
                                       for g in _api("GET", "groups?per_page=500") or [] if g.get("active", True)})


def _organizations() -> dict[str, dict[str, Any]]:
    """Organizations, lower-case name → organization (with member_ids and Hydra's fields)."""
    def load() -> dict[str, dict[str, Any]]:
        """All pages of organizations."""
        out: dict[str, dict[str, Any]] = {}
        for page in range(1, 21):
            batch = _api("GET", f"organizations?per_page=500&page={page}") or []
            for o in batch:
                out[str(o.get("name", "")).lower()] = o
            if len(batch) < 500:
                break
        return out
    return _cached("orgs", load)


def _user(uid: int) -> dict[str, Any]:
    """One Zammad user (cached)."""
    return _cached(f"user:{uid}", lambda: _api("GET", f"users/{uid}") or {})


# --- what a ticket gets -------------------------------------------------------------------------
def _tags(p: dict[str, Any]) -> dict[str, str]:
    """The Zabbix tags of the message, lower-case tag → value."""
    try:
        items = json.loads(p.get("tags") or "[]") if isinstance(p.get("tags"), str) else (p.get("tags") or [])
        return {str(t.get("tag", "")).lower(): str(t.get("value", "")) for t in items if isinstance(t, dict)}
    except (ValueError, TypeError, AttributeError):
        return {}


def level(name: Any) -> int:
    """Zabbix severity (name or 0-5) → 0-5."""
    text = str(name or "").strip().lower()
    return int(text) if text.isdigit() and int(text) <= 5 else _LEVELS.get(text, 1)


def wants_ticket(p: dict[str, Any], row: dict[str, str]) -> bool:
    """A new problem (not a test message, not a load test host) at or above ZAMMAD_TICKET_SEVERITY."""
    return (row.get("status") == "firing" and str(row.get("zabbix_event_id") or "").isdigit()
            and row.get("environment") != "loadtest"
            and level(p.get("zabbixSeverity") or p.get("severity")) >= level(ENV("ZAMMAD_TICKET_SEVERITY", "high")))


def _placement(p: dict[str, Any]) -> tuple[str, dict[str, Any] | None, int | None, str]:
    """Group, organization, customer id and customer email (empty = the system customer)."""
    tags = _tags(p)
    groups = _groups()
    group = groups.get(tags.get(ENV("ZAMMAD_TEAM_TAG", "team").lower(), "").lower()) or \
        groups.get(ENV("ZAMMAD_DEFAULT_GROUP", "NOC").lower()) or ENV("ZAMMAD_DEFAULT_GROUP", "NOC")
    orgs = _organizations()
    org = orgs.get(tags.get(ENV("ZAMMAD_CUSTOMER_TAG", "customer").lower(), "").lower())
    if org:
        for uid in org.get("member_ids") or []:
            u = _user(int(uid))
            if u.get("active", True) and "@" in str(u.get("email") or ""):
                return group, org, int(uid), str(u["email"])
    if org and str(org.get("hydra_contract") or "none") != "none":
        _error(f"organization {org.get('name')} has a contract but no active contact with an email: "
               "the ticket goes to Internal (add the contact person in Zammad)")
    return group, org or orgs.get("internal"), None, ""


def _alarm_text(p: dict[str, Any], row: dict[str, str]) -> str:
    """The first internal note: what Zabbix said, where it is, and the links."""
    zurl = ENV("ZABBIX_WEB_URL", "").rstrip("/")
    zlink = (f"{zurl}/tr_events.php?triggerid={row['zabbix_trigger_id']}&eventid={row['zabbix_event_id']}"
             if zurl and row.get("zabbix_trigger_id") else zurl)
    return (f"Alert:        {row['alert_name']}\nHost:         {row['host']} ({row['host_ip']})\n"
            f"Severity:     {p.get('zabbixSeverity') or p.get('severity')}\nTime (UTC):   {row['event_time'][:19]}\n"
            f"Zabbix event: {row['zabbix_event_id']}\nEnvironment:  {row['environment']}\n"
            f"Description:  {p.get('description') or '-'}\n\n"
            f"Zabbix: {zlink or '-'}\nHydra:  https://portal.{ENV('HYDRA_DOMAIN', 'hydra.local')} (chat: inc {row['zabbix_event_id']})\n\n"
            "The Hydra AI analysis follows as another note when it is ready.\n")


_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b")


def customer_summary(analysis: str) -> str:
    """Only the "Summary" part of an AI analysis, without IP addresses ("" when there is none)."""
    m = re.search(r"(?ims)^#+\s*summary\s*$(.*?)(?=^#+\s|\Z)", analysis or "")
    text = " ".join((m.group(1) if m else "").split())
    return _IPV4.sub("[address]", text)[:1200]


# --- the work (run by the worker, one at a time) -------------------------------------------------
def _open(p: dict[str, Any], row: dict[str, str]) -> None:
    """Opens the ticket of a new problem (once per event) and tells a customer with a contract."""
    event = row["zabbix_event_id"]
    with _LOCK:
        if event in _load():
            return
    group, org, customer_id, customer_email = _placement(p)
    title = f"[{p.get('zabbixSeverity') or p.get('severity')}] {row['host']}: {row['alert_name']}"[:250]
    body: dict[str, Any] = {
        "title": title, "group": group, "priority": _PRIORITY.get(level(p.get("zabbixSeverity") or p.get("severity")), "1 low"),
        "state": "new", "article": {"subject": title, "body": _alarm_text(p, row), "type": "note", "internal": True,
                                    "content_type": "text/plain"}}
    if customer_id:
        body["customer_id"] = customer_id
        body["organization_id"] = org["id"]
    else:
        body["customer"] = f"monitoring@{ENV('HYDRA_DOMAIN', 'hydra.local')}"
    t = _api("POST", "tickets", body)
    for tag in ("hydra", f"zabbix-{event}"):
        try:
            _api("POST", "tags/add", {"object": "Ticket", "o_id": t["id"], "item": tag})
        except OSError:
            pass  # tags only feed the overview "Hydra incidents"
    contract = str((org or {}).get("hydra_contract") or "none")
    entry = {"id": int(t["id"]), "number": str(t.get("number") or t["id"]), "at": time.time(),
             "customer": customer_email if contract != "none" else "",
             "summary": bool((org or {}).get("hydra_customer_summary")) and contract != "none",
             "title": title}
    with _LOCK:
        data = _load()
        data[event] = entry
        _save(data)
    STATS["opened"] += 1
    print(f"[hydra-portal] Zammad: ticket #{entry['number']} for event {event} ({group})", flush=True)
    if entry["customer"]:
        _customer_mail(entry, f"We detected a problem: {row['alert_name']} on {row['host']}",
                       f"Hello,\n\nour monitoring detected a problem with {row['host']}: {row['alert_name']}.\n"
                       f"Our team is working on it. Your ticket number is {entry['number']}; you can reply to this "
                       "email.\n\nBest regards,\nNOC\n")


def _customer_mail(entry: dict[str, Any], subject: str, text: str) -> bool:
    """An email article to the customer contact; Zammad sends it (needs a mailbox under Channels → Email).
    True when Zammad took it."""
    try:
        _api("POST", "ticket_articles", {"ticket_id": entry["id"], "to": entry["customer"], "subject": subject[:250],
                                         "body": text, "content_type": "text/plain", "type": "email",
                                         "internal": False, "sender": "Agent"})
        STATS["customer_mails"] += 1
        return True
    except OSError as exc:
        _error(f"customer email for ticket #{entry['number']} not sent (is a mailbox set up under Channels → Email?): {exc}")
        return False


def _note(event: str, subject: str, text: str) -> dict[str, Any] | None:
    """An internal note on the ticket of the event; None when the event has no ticket."""
    with _LOCK:
        entry = _load().get(event)
    if not entry:
        return None
    _api("POST", "ticket_articles", {"ticket_id": entry["id"], "subject": subject[:250], "body": text[:60000],
                                     "content_type": "text/plain", "type": "note", "internal": True})
    STATS["notes"] += 1
    return entry


def _analysis(event: str, analysis: str, ok: bool) -> None:
    """The AI analysis (or its failure) as a note; the summary to a customer who may get it."""
    if ok:
        entry = _note(event, "Hydra AI analysis", analysis or "(empty answer)")
        # the customer gets the summary once: a re-analysis is a note for the team only
        if entry and entry.get("summary") and entry.get("customer") and not entry.get("summary_sent"):
            summary = customer_summary(analysis)
            if summary and _customer_mail(entry, f"Update on ticket {entry['number']}",
                                          f"Hello,\n\nan update on your ticket {entry['number']}:\n\n{summary}\n\n"
                                          "Our team continues to work on it.\n\nBest regards,\nNOC\n"):
                with _LOCK:
                    data = _load()
                    if event in data:
                        data[event]["summary_sent"] = True
                        _save(data)
    else:
        _note(event, "Hydra AI analysis failed", f"The AI analysis failed: {analysis[:2000]}\nPlease triage manually.")


def _resolved(event: str, when: str) -> None:
    """Zabbix resolved the problem: a note (people close the ticket)."""
    _note(event, "Resolved in Zabbix", f"Zabbix reports the problem as resolved ({when[:19]} UTC).\n"
                                       "Close the ticket when the work is done.")


def _error(msg: str) -> None:
    """Counts and logs a Zammad problem (never raised: Hydra works without Zammad)."""
    STATS["errors"] += 1
    STATS["last_error"] = msg[:300]
    print(f"[hydra-portal] Zammad: {msg}", flush=True)


def _worker() -> None:
    """Runs the queued Zammad calls one at a time."""
    while True:
        kind, args = _JOBS.get()
        try:
            {"open": _open, "analysis": _analysis, "resolved": _resolved}[kind](*args)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            _error(f"{kind} failed: {exc}")
        finally:
            _JOBS.task_done()


def _put(kind: str, *args: Any) -> None:
    """Queues a call (starts the worker the first time); a full queue drops it and counts it."""
    if not _STARTED.is_set():
        with _LOCK:
            if not _STARTED.is_set():
                threading.Thread(target=_worker, name="zammad", daemon=True).start()
                _STARTED.set()
    try:
        _JOBS.put_nowait((kind, args))
    except queue.Full:
        STATS["dropped"] += 1


# --- the hooks the rest of the portal calls (never raise, never wait) -----------------------------
def on_zabbix(p: dict[str, Any], row: dict[str, str]) -> None:
    """A Zabbix state reached INCIDENTS (webhook or sync): open a ticket, or note the resolution."""
    if not enabled():
        return
    if wants_ticket(p, row):
        _put("open", dict(p), dict(row))
    elif row.get("status") == "resolved" and str(row.get("zabbix_event_id") or "").isdigit():
        _put("resolved", row["zabbix_event_id"], row.get("event_time", ""))


def on_analysis(event: str, analysis: str, ok: bool) -> None:
    """The AI analysis of an alert ended (alert_notify.finish)."""
    if enabled() and str(event).isdigit():
        _put("analysis", str(event), str(analysis or ""), bool(ok))


def state() -> dict[str, Any]:
    """For the status round / hydra status: counters and the last error (no secrets)."""
    return {"enabled": enabled(), "queue": _JOBS.qsize(), **STATS}
