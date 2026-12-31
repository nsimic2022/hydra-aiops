"""Hydra portal — zabbix_events: one Zabbix webhook message → one hydra.alert_events row, and the write to Vector.

Used by hydra-intake (every message of the Zabbix media type) and by the Zabbix sync (zabbix_sync.py,
what the webhook missed), so the two paths build the same row: status, severity class, the original
Zabbix level, environment from the tags, host and time. Rows go to Vector 8689 (INSERT only).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import urllib.request
from typing import Any

from core import ENV, read_secret

# Zabbix level (0-5 or name) → severity class (the alert_events.severity column: low … critical)
_LEVELS = {"not classified": 0, "not_classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4,
           "disaster": 5}
_SEVERITY_CLASS = {0: "low", 1: "info", 2: "warning", 3: "warning", 4: "high", 5: "critical"}
_STATUS = {"problem": "firing", "ok": "resolved", "resolved": "resolved", "acknowledged": "acknowledged",
                "suppressed": "suppressed"}
MAX_BODY = 256 * 1024


def severity_class(value: Any) -> str:
    """Zabbix level (number or name) → severity class (low, info, warning, high, critical)."""
    text = str(value if value is not None else "").strip().lower()
    level = int(text) if text.isdigit() and 0 <= int(text) <= 5 else _LEVELS.get(text, 1)
    return _SEVERITY_CLASS[level]


def _environment(tags: Any) -> str:
    """The value of the Zabbix tag "environment" ({EVENT.TAGSJSON}), "unknown" when there is none."""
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
    """One webhook message (as the Zabbix media type sends it) → its hydra.alert_events row."""
    status = _STATUS.get(str(p.get("status") or "").strip().lower(), "firing")
    action = str(p.get("update_action") or "")
    if action == "acknowledged":
        status = "acknowledged"
    elif "suppressed" in action:
        status = "suppressed"
    eid = str(p.get("id") or "")
    return {
        "alert_fingerprint": eid,            # the fingerprint of a Zabbix alert is its event id
        "zabbix_event_id": eid,
        "zabbix_trigger_id": str(p.get("triggerId") or ""),
        "alert_name": str(p.get("name") or ""),
        "host": str(p.get("service") or p.get("hostName") or ""),
        "host_ip": str(p.get("hostIp") or ""),
        "severity": severity_class(p.get("severity")),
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
    per request); raises OSError when Vector does not take one."""
    if not rows:
        return
    auth = base64.b64encode(f"hydra:{read_secret('vector_ingest_password')}".encode()).decode()
    for row in rows:
        req = urllib.request.Request(ENV("VECTOR_EVENTS_URL", "http://vector:8689/"),
                                     data=json.dumps(row, ensure_ascii=False).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read(1024)
