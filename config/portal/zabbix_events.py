"""Hydra portal — zabbix_events: Zabbix problems straight into INCIDENTS, without waiting for Keep.

Two ways in, both write the same row into hydra.alert_events (through Vector 8689, the same
INSERT-only path Keep's archive workflow uses):
  * the direct webhook: the "Hydra Keep" media type also POSTs every problem, recovery and
    update to https://portal.<domain>/webhook/zabbix (Zabbix IPs only, X-API-KEY = the Keep
    webhook key), so a problem is in INCIDENTS 1-2 seconds after Zabbix raises it;
  * the read-only sync (zabbix_sync.py, every minute) for whatever the webhook missed.
Keep still receives everything and runs its workflows (deduplication, AI, Keep UI). When the same
state arrives twice (Keep and here), INCIDENTS shows it once: it takes the last state per event.

The row is built exactly like Keep's Zabbix provider + Hydra's archive workflow build it, so the
two paths never disagree (status, Keep severity, environment from the tags, host, time).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import urllib.request
from typing import Any

from core import ENV, read_secret
import zammad_tickets

# Keep's Zabbix provider: Zabbix level (0-5 or name) → Keep severity
_LEVELS = {"not classified": 0, "not_classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4,
           "disaster": 5}
_KEEP_SEVERITY = {0: "low", 1: "info", 2: "warning", 3: "warning", 4: "high", 5: "critical"}
_KEEP_STATUS = {"problem": "firing", "ok": "resolved", "resolved": "resolved", "acknowledged": "acknowledged",
                "suppressed": "suppressed"}
MAX_BODY = 256 * 1024


def keep_severity(value: Any) -> str:
    """Zabbix level (number or name) → the Keep severity Keep would store (low, info, warning, high, critical)."""
    text = str(value if value is not None else "").strip().lower()
    level = int(text) if text.isdigit() and 0 <= int(text) <= 5 else _LEVELS.get(text, 1)
    return _KEEP_SEVERITY[level]


def _environment(tags: Any) -> str:
    """The value of the Zabbix tag "environment" ({EVENT.TAGSJSON}), "unknown" when there is none (as Keep)."""
    try:
        items = json.loads(tags) if isinstance(tags, str) else (tags or [])
        env = {str(t.get("tag")): t.get("value") for t in items if isinstance(t, dict)}.get("environment")
    except (ValueError, TypeError, AttributeError):
        return "unknown"
    return str(env) if env else "unknown"


def _event_time(last_received: Any) -> str:
    """The media type's lastReceived ("2026.12.29 10:15:00", UTC) → "2026-12-29 10:15:00.000"; now when missing."""
    try:
        t = dt.datetime.strptime(str(last_received), "%Y.%m.%d %H:%M:%S")
    except ValueError:
        t = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    return t.strftime("%Y-%m-%d %H:%M:%S.000")


def alert_row(p: dict[str, Any]) -> dict[str, str]:
    """One webhook message (as the media type sends it to Keep) → the hydra.alert_events row Keep would write."""
    status = _KEEP_STATUS.get(str(p.get("status") or "").strip().lower(), "firing")
    action = str(p.get("update_action") or "")
    if action == "acknowledged":
        status = "acknowledged"
    elif "suppressed" in action:
        status = "suppressed"
    eid = str(p.get("id") or "")
    return {
        "alert_fingerprint": eid,            # Keep's Zabbix fingerprint is the event id
        "zabbix_event_id": eid,
        "zabbix_trigger_id": str(p.get("triggerId") or ""),
        "alert_name": str(p.get("name") or ""),
        "host": str(p.get("service") or p.get("hostName") or ""),
        "host_ip": str(p.get("hostIp") or ""),
        "severity": keep_severity(p.get("severity")),
        "zabbix_severity": str(p.get("zabbixSeverity") or p.get("severity") or "").lower(),
        "status": status,
        "update_action": str(p.get("hydraAction") or ""),
        "event_ack": str(p.get("event_ack") or ""),
        "ack_user": str(p.get("ackUser") or ""),
        "environment": _environment(p.get("tags")),
        "event_time": _event_time(p.get("lastReceived")),
    }


def write_alert_rows(rows: list[dict[str, str]]) -> None:
    """Sends rows to Vector 8689 (→ hydra.alert_events), one request each (the source takes one JSON object
    per request, like Keep sends); raises OSError when Vector does not take one."""
    if not rows:
        return
    auth = base64.b64encode(f"keep:{read_secret('vector_ingest_password')}".encode()).decode()
    for row in rows:
        req = urllib.request.Request(ENV("VECTOR_EVENTS_URL", "http://vector:8689/"),
                                     data=json.dumps(row, ensure_ascii=False).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read(1024)


def webhook_event(p: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """The direct webhook: one Zabbix message → hydra.alert_events at once. Test messages are not stored."""
    row = alert_row(p)
    if not row["zabbix_event_id"].isdigit():
        return 200, {"ok": True, "stored": False, "msg": "test message (no event id): not stored"}
    try:
        write_alert_rows([row])
    except OSError as exc:
        return 502, {"ok": False, "msg": f"Vector did not take the event: {exc}"}
    zammad_tickets.on_zabbix(p, row)   # optional helpdesk: queued, never waits
    return 200, {"ok": True, "stored": True}
