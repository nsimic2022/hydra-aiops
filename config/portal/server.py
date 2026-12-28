#!/usr/bin/env python3
"""
Hydra AIOps — portal and read-only status API
=============================================

* Serves the portal (static/index.html, app.css and the Svelte app ui/hydra-ui.js built from ui/): incidents, AI chat, system map.
* /api/status returns the state of all components and a few live numbers.
* Every REFRESH_SECONDS seconds it checks all components in the background;
  browser requests always get the last cached result, so the number of
  open portals does not increase the load on the system.

Security
--------
* Checks change nothing; the only writes are star ratings (hydra_rating, INSERT only).
* ClickHouse is read with the hydra_ro account (readonly profile).
* Secrets are read from /run/secrets (Docker Secrets), never from the environment.
* The service is reachable only through Traefik, behind Authelia SSO.

Dependencies: Python standard library only (runs in python:3.13-alpine).
"""

from __future__ import annotations

import base64
import concurrent.futures
import glob
import hmac
import json
import hashlib
import os
import re
import select
import secrets
import socket
import ssl
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import inventory as inv_mod   # inventory.py next to this file (RVTools / device lists)
import skills_store           # skills_store.py: skill editor (Settings → Skills)
import log_anomaly            # log_anomaly.py: unusual logs per device (new, surge, stopped; Drain3)
import semantic               # semantic.py: embedding model client (semantic memory of earlier cases)

# -----------------------------------------------------------------------------
# Settings (from the container environment)
# -----------------------------------------------------------------------------
LISTEN_PORT = int(os.environ.get("PORTAL_PORT", "") or 8080)   # tests run the portal on another port
REFRESH_SECONDS = 10
PROBE_TIMEOUT = 4.0
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

ENV = os.environ.get
DOMAIN = ENV("HYDRA_DOMAIN", "hydra.local")
MODULES = {m.strip() for m in ENV("HYDRA_MODULES", "").split(",") if m.strip()}
K8S_ENABLED = ENV("K8S_ENABLED", "false").lower() == "true"
NETBOX_MODE = ENV("NETBOX_MODE", "local")
AI_MODE = ENV("AI_MODE", "external")          # external = AI server, local = container
AI_ENGINE = ENV("AI_ENGINE", "vllm")          # vllm | ollama
OLLAMA_GPU = ENV("OLLAMA_GPU", "true").lower() == "true"
CLICKHOUSE_MODE = ENV("CLICKHOUSE_MODE", "external")


def _env_bool(name: str, default: bool = True) -> bool:
    return ENV(name, "true" if default else "false").lower() != "false"


def read_secret(name: str) -> str:
    """Reads a Docker secret; empty string if it does not exist."""
    try:
        with open(os.path.join(os.environ.get("HYDRA_SECRETS_DIR", "/run/secrets"), name), encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


# -----------------------------------------------------------------------------
# TLS: system CAs + internal CAs from certs/trusted/ (AD, Zabbix, external NetBox)
# -----------------------------------------------------------------------------
def build_ssl_context(verify: bool) -> ssl.SSLContext:
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context()
    for path in glob.glob("/hydra/trusted/*.crt") + glob.glob("/hydra/trusted/*.pem"):
        try:
            ctx.load_verify_locations(cafile=path)
        except (ssl.SSLError, OSError):
            pass
    return ctx


SSL_VERIFY = build_ssl_context(True)
SSL_NOVERIFY = build_ssl_context(False)


# -----------------------------------------------------------------------------
# Helper functions for the checks
# -----------------------------------------------------------------------------
def http_probe(url: str, *, ok_codes: tuple[int, ...] = (200,), method: str = "GET",
               data: bytes | None = None, headers: dict[str, str] | None = None,
               verify: bool = True, max_bytes: int = 262144) -> tuple[bool, int, float, bytes]:
    """Returns (success, http_code, latency_ms, body). ClickHouse answers can be large
    (50 incidents x 6000 characters of AI analysis), so callers pass a bigger max_bytes."""
    start = time.monotonic()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    ctx = SSL_VERIFY if verify else SSL_NOVERIFY
    try:
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT, context=ctx) as resp:
            body = resp.read(max_bytes)
            code = resp.status
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096)     # the error text (e.g. ClickHouse: unknown column)
        except OSError:
            body = b""
        code = exc.code
    except (urllib.error.URLError, OSError, ValueError):
        return False, 0, (time.monotonic() - start) * 1000, b""
    latency = (time.monotonic() - start) * 1000
    return code in ok_codes, code, latency, body


def tcp_probe(host: str, port: int) -> tuple[bool, float]:
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
            return True, (time.monotonic() - start) * 1000
    except OSError:
        return False, (time.monotonic() - start) * 1000


def result(state: str, detail: str, latency: float | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"state": state, "detail": detail}
    if latency is not None:
        out["latency_ms"] = round(latency)
    return out


# -----------------------------------------------------------------------------
# Checks of the individual components (state: ok | warn | down | disabled)
# -----------------------------------------------------------------------------
def probe_zabbix() -> dict[str, Any]:
    url = ENV("ZABBIX_API_URL", "")
    if not url:
        return result("disabled", "not configured")
    payload = json.dumps({"jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1}).encode()
    ok, code, ms, body = http_probe(url, method="POST", data=payload,
                                    headers={"Content-Type": "application/json-rpc"},
                                    verify=_env_bool("ZABBIX_VERIFY_SSL"))
    if ok:
        try:
            version = json.loads(body).get("result", "?")
        except ValueError:
            version = "?"
        return result("ok", f"Zabbix {version}", ms)
    return result("down", f"API not responding (HTTP {code or '—'})", ms)


def probe_http_service(url: str, ok_codes: tuple[int, ...] = (200,), label: str = "") -> dict[str, Any]:
    ok, code, ms, _ = http_probe(url, ok_codes=ok_codes)
    if ok:
        return result("ok", label or f"HTTP {code}", ms)
    return result("down", f"not responding (HTTP {code or '—'})", ms)


def probe_vllm() -> dict[str, Any]:
    base = ENV("AI_LLM_BASE_URL", "").rstrip("/")
    model = ENV("AI_LLM_MODEL", "")
    if not base:
        return result("disabled", "not configured")
    headers = {}
    key = read_secret("llm_api_key")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    ok, code, ms, body = http_probe(f"{base}/models", headers=headers)
    if not ok:
        where = "local LLM" if AI_MODE == "local" else "AI server"
        return result("down", f"{where} not responding (HTTP {code or '—'})", ms)
    try:
        ids = [m.get("id") for m in json.loads(body).get("data", [])]
    except (ValueError, AttributeError):
        ids = []
    if model and model not in ids:
        return result("warn", f"model {model} not loaded", ms)
    short = model.split("/")[-1] if model else (ids[0] if ids else "?")
    return result("ok", short, ms)


def probe_netbox() -> dict[str, Any]:
    if NETBOX_MODE == "external":
        url = ENV("NETBOX_URL", "").rstrip("/") + "/api/status/"
        ok, code, ms, _ = http_probe(url, ok_codes=(200, 401, 403), verify=_env_bool("NETBOX_VERIFY_SSL"))
        return result("ok", "external NetBox", ms) if ok else result("down", f"not responding (HTTP {code or '—'})", ms)
    return probe_http_service("http://netbox:8080/login/", ok_codes=(200, 302), label="local NetBox")


def probe_tcp_service(host: str, port: int, label: str) -> dict[str, Any]:
    ok, ms = tcp_probe(host, port)
    return result("ok", label, ms) if ok else result("down", f"{host}:{port} unreachable", ms)


# Optional external SIEM (copy of the logs from Vector). TCP reachability check only.
SIEM_ENABLED = ENV("SIEM_ENABLED", "false").lower() == "true" and bool(ENV("SIEM_ENDPOINT", ""))


def probe_siem() -> dict[str, Any]:
    endpoint = ENV("SIEM_ENDPOINT", "")
    host, _, port = endpoint.rpartition(":")
    if not host or not port.isdigit():
        return result("warn", "SIEM_ENDPOINT is not host:port")
    ok, ms = tcp_probe(host, int(port))
    proto = ENV("SIEM_PROTOCOL", "tcp").upper()
    return result("ok", f"{proto} {endpoint}", ms) if ok else result("down", f"{endpoint} unreachable (logs wait in the buffer)", ms)


def probe_ldap() -> dict[str, Any]:
    url = urllib.parse.urlparse(ENV("LDAP_URL", ""))
    if not url.hostname:
        return result("disabled", "not configured")
    port = url.port or (636 if url.scheme == "ldaps" else 389)
    return probe_tcp_service(url.hostname, port, "AD reachable")


# -----------------------------------------------------------------------------
# Numbers from ClickHouse (one query, account hydra_ro)
# -----------------------------------------------------------------------------
METRICS_SQL = """
SELECT
  -- received_at (receive time), not the device timestamp: device clocks can be late/early
  (SELECT count() FROM hydra.logs WHERE received_at > now() - INTERVAL 1 MINUTE)               AS logs_per_min,
  (SELECT count() FROM hydra.logs)                                                            AS logs_total,
  (SELECT count() FROM hydra.alert_events WHERE status = 'firing'
          AND received_at > now() - INTERVAL 15 MINUTE)                                       AS alerts_15m,
  (SELECT count() FROM hydra.alert_events WHERE status = 'firing')                            AS alerts_firing_total,
  (SELECT count() FROM hydra.alert_events WHERE status = 'firing'
          AND severity IN ('critical', 'high'))                                               AS alerts_high_total,
  (SELECT count() FROM (
      SELECT zabbix_event_id, argMax(status, event_time) AS last_status
      FROM hydra.alert_events
      WHERE event_time > now() - INTERVAL 7 DAY AND zabbix_event_id != ''
      GROUP BY zabbix_event_id
      HAVING last_status = 'firing'))                                                         AS alerts_active,
  (SELECT count() FROM hydra.ai_reports WHERE created_at >= today())                          AS ai_reports_today,
  (SELECT count() FROM hydra.ai_reports)                                                      AS ai_reports_total,
  (SELECT toUnixTimestamp(max(created_at)) FROM hydra.ai_reports)                             AS last_ai_report_ts,
  (SELECT toUnixTimestamp(max(received_at)) FROM hydra.alert_events WHERE status = 'firing'
          AND severity IN ('critical', 'high'))                                               AS last_high_alert_ts
FORMAT JSON
"""


# Current incidents: Zabbix events whose last state is "firing" (last 7 days),
# with the newest HolmesGPT analysis for the same Zabbix event. Most severe and newest first.
#
# The level is shown with the Zabbix name (disaster, high, average, warning, information,
# not classified). Keep merges Average and Warning, so the zabbix_severity column is used
# (sent by the Hydra webhook); for older records the level is derived from the Keep level.
_SEV_EXPR = """multiIf(
    lower(zs) IN ('disaster', 'high', 'average', 'warning', 'information', 'not classified'), lower(zs),
    ks = 'critical', 'disaster', ks = 'high', 'high', ks = 'warning', 'warning',
    ks = 'info', 'information', 'not classified')"""

# State = the LAST row received (received_at, then event_time): acknowledged = still open
# (an update from Zabbix), suppressed = hidden, resolved = gone. Test messages (no numeric id) never show.
_ACTIVE_SQL = """
  SELECT zabbix_event_id,
         argMax(alert_name, (received_at, event_time))        AS alert_name,
         argMax(host, (received_at, event_time))              AS host,
         argMax(host_ip, (received_at, event_time))           AS host_ip,
         argMax(zabbix_trigger_id, (received_at, event_time)) AS trigger_id,
         argMax(environment, (received_at, event_time))       AS environment,
         argMax(severity, (received_at, event_time))          AS ks,
         argMax(zabbix_severity, (received_at, event_time))   AS zs,
         argMax(status, (received_at, event_time))            AS last_status,
         {ack_cols}
         minIf(event_time, status = 'firing')  AS started_at,
         max(event_time)                       AS last_seen,
         -- Repeat key: the same Zabbix trigger (or the same host + alert name)
         if(trigger_id != '', trigger_id, concat(host, '|', alert_name)) AS rep_key
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 7 DAY AND match(zabbix_event_id, '^[0-9]+$'){dismissed}
  GROUP BY zabbix_event_id
  HAVING last_status IN ('firing', 'acknowledged')
"""
# Columns update_action/event_ack/ack_user (hydra update adds them); an older external
# ClickHouse without them still works, just without ACK.
_ACK_COLS = """argMax(event_ack, (received_at, event_time)) = 'Yes'                  AS ack,
         argMaxIf(ack_user, (received_at, event_time), ack_user != '')        AS ack_user,"""
_ACK_COLS_OLD = """0 AS ack, '' AS ack_user,"""

_INCIDENTS_SQL = """
SELECT
  e.zabbix_event_id                         AS id,
  e.alert_name                              AS name,
  e.host                                    AS host,
  e.host_ip                                 AS host_ip,
  e.trigger_id                              AS trigger_id,
  e.environment                             AS environment,
  e.ack                                     AS ack,
  e.ack_user                                AS ack_user,
  {sev}                                     AS sev,
  toUnixTimestamp(e.started_at)             AS started_ts,
  toUnixTimestamp(e.last_seen)              AS last_ts,
  p.occurrences                             AS occurrences,
  p.history                                 AS history,
  substring(r.ai_analysis, 1, 6000)         AS ai_analysis,
  toUnixTimestamp(r.ai_created_at)          AS ai_ts
FROM ({active}) AS e
LEFT JOIN
(
  -- How many times the same problem appeared in the last 30 days (and when, at most 8)
  SELECT rep_key,
         count()                                            AS occurrences,
         arraySlice(arrayReverseSort(groupArray(t)), 1, 8)  AS history
  FROM
  (
    SELECT if(zabbix_trigger_id != '', zabbix_trigger_id, concat(host, '|', alert_name)) AS rep_key,
           zabbix_event_id,
           toUnixTimestamp(min(event_time)) AS t
    FROM hydra.alert_events
    WHERE event_time > now() - INTERVAL 30 DAY AND status = 'firing' AND zabbix_event_id != ''
    GROUP BY rep_key, zabbix_event_id
  )
  GROUP BY rep_key
) AS p ON p.rep_key = e.rep_key
LEFT JOIN
(
  SELECT zabbix_event_id,
         argMax(ai_analysis, created_at) AS ai_analysis,
         max(created_at)                 AS ai_created_at
  FROM hydra.ai_reports
  WHERE created_at > now() - INTERVAL 7 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
) AS r ON r.zabbix_event_id = e.zabbix_event_id
ORDER BY indexOf(['disaster', 'high', 'average', 'warning', 'information', 'not classified'], sev),
         e.started_at DESC
LIMIT 50
FORMAT JSON
"""

_COUNTS_SQL = """
SELECT {sev} AS sev, count() AS n
FROM ({active}) AS e
GROUP BY sev
FORMAT JSON
"""

SEVERITIES = ["disaster", "high", "average", "warning", "information", "not classified"]


_HAS_ACK = [True]       # False after a query failed because the columns are missing
_HAS_DISMISS = [True]   # False while the table hydra.incident_dismissals does not exist (older schema)
_DISMISSED = """
    AND zabbix_event_id NOT IN (SELECT zabbix_event_id FROM hydra.incident_dismissals)"""


def _incident_sql(template: str) -> str:
    active = _ACTIVE_SQL.format(ack_cols=_ACK_COLS if _HAS_ACK[0] else _ACK_COLS_OLD,
                                dismissed=_DISMISSED if _HAS_DISMISS[0] else "")
    return template.format(active=active, sev=_SEV_EXPR.replace("zs", "e.zs").replace("ks", "e.ks"))


CH_MAX_BYTES = 16 * 1024 * 1024   # whole answer must be read, a cut-off JSON cannot be parsed


def _ch_rows(base: str, auth: str, template: str) -> list[dict[str, Any]] | None:
    query = urllib.parse.urlencode({"query": _incident_sql(template)})
    ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"},
                                      max_bytes=CH_MAX_BYTES)
    if not ok and _HAS_ACK[0] and (b"event_ack" in body or b"ack_user" in body):
        _HAS_ACK[0] = False   # older schema: try again without the ACK columns
        return _ch_rows(base, auth, template)
    if not ok and _HAS_DISMISS[0] and b"incident_dismissals" in body:
        _HAS_DISMISS[0] = False   # older schema: no Dismiss filter
        return _ch_rows(base, auth, template)
    if not ok:
        return None
    try:
        return json.loads(body)["data"]
    except (ValueError, KeyError):
        return None


# Silent log sources: the device used to send logs (at least 6 of the last 24 hours),
# and now it has been silent longer than the threshold. Data: hydra.log_sources (Vector, BEFORE the noise filter).
# SILENT_LOG_MINUTES=0 turns the check off. The table does not exist → skipped quietly.
def _silent_minutes() -> int:
    try:
        return max(0, int(ENV("SILENT_LOG_MINUTES", "60") or 60))
    except ValueError:
        return 60


_SILENT_SQL = """
SELECT host,
       any(source_ip)                               AS ip,
       toUnixTimestamp(max(minute))                 AS last_ts,
       dateDiff('minute', max(minute), now())       AS silent_min,
       sum(events)                                  AS events_24h
FROM hydra.log_sources
WHERE minute > now() - INTERVAL 1 DAY
GROUP BY host
HAVING uniqExact(toStartOfHour(minute)) >= 6 AND silent_min >= %d
ORDER BY silent_min DESC
LIMIT 50
FORMAT JSON
"""


def fetch_silent_sources(base: str, auth: str) -> list[dict[str, Any]]:
    thr = _silent_minutes()
    if thr == 0:
        return []
    query = urllib.parse.urlencode({"query": _SILENT_SQL % thr})
    ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"},
                                      max_bytes=CH_MAX_BYTES)
    if not ok:
        return []
    try:
        rows = json.loads(body)["data"]
    except (ValueError, KeyError):
        return []
    out = []
    for r in rows:
        host = str(r.get("host", ""))
        mins = int(r.get("silent_min") or 0)
        last = int(r.get("last_ts") or 0)
        out.append({
            "id": f"silent:{host}",
            "kind": "silent",
            "name": f"No logs received from {host} for {mins} min",
            "host": host,
            "host_ip": str(r.get("ip") or ""),
            "trigger_id": "",
            "environment": "",
            "severity": "warning",
            "started_ts": last + thr * 60,
            "last_ts": last,
            "occurrences": 1,
            "history": [],
            "ai_analysis": "",
            "ai_ts": 0,
            "silent_min": mins,
            "events_24h": int(r.get("events_24h") or 0),
        })
    return out


def fetch_incidents(base: str, auth: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows = _ch_rows(base, auth, _INCIDENTS_SQL) or []
    out = []
    for r in rows:
        ai_ts = int(r.get("ai_ts") or 0)
        out.append({
            "id": str(r.get("id", "")),
            "name": str(r.get("name", "")),
            "host": str(r.get("host", "")),
            "host_ip": str(r.get("host_ip") or ""),
            "trigger_id": str(r.get("trigger_id") or ""),
            "environment": str(r.get("environment") or ""),
            "ack": bool(int(r.get("ack") or 0)),
            "ack_user": str(r.get("ack_user") or ""),
            "severity": str(r.get("sev", "not classified")),
            "started_ts": int(r.get("started_ts") or 0),
            "last_ts": int(r.get("last_ts") or 0),
            "occurrences": int(r.get("occurrences") or 1),
            "history": [int(t) for t in (r.get("history") or []) if str(t).isdigit()][:8],
            # Without an analysis LEFT JOIN returns an empty string and 1970 → treated as "none"
            "ai_analysis": str(r.get("ai_analysis") or "") if ai_ts > 0 else "",
            "ai_ts": ai_ts if ai_ts > 0 else 0,
        })
    counts = {k: 0 for k in SEVERITIES}
    for r in _ch_rows(base, auth, _COUNTS_SQL) or []:
        if r.get("sev") in counts:
            counts[r["sev"]] = int(r.get("n") or 0)
    # Silent log sources go to the end of the list, as Warning
    silent = fetch_silent_sources(base, auth)
    out.extend(silent)
    counts["warning"] = counts.get("warning", 0) + len(silent)
    # Unusual logs (new kind of record, surge, stopped record) — computed by anomaly_loop, not here
    now = time.time()
    for f in anomaly_findings():
        card = log_anomaly.as_incident(f, now)
        out.append(card)
        counts[card["severity"]] = counts.get(card["severity"], 0) + 1
    return out, counts


# -----------------------------------------------------------------------------
# Unusual logs: a check every LOG_ANOMALY_EVERY_MIN minutes on hydra.log_patterns_hourly (log_anomaly.py)
# -----------------------------------------------------------------------------
_ANOMALY: dict[str, Any] = {"at": 0, "findings": [], "error": "", "ms": 0, "stats": {}, "runs": 0}
_ANOMALY_LOCK = threading.Lock()
_ANOMALY_WAKE = threading.Event()   # Settings → "Check now"


def anomaly_summary() -> dict[str, Any]:
    """For /api/status (PIPELINE block Drain3) and Settings."""
    cfg = log_anomaly.settings()
    with _ANOMALY_LOCK:
        a = dict(_ANOMALY)
    return {"on": bool(cfg["on"]), "at": int(a["at"]), "findings": len(a["findings"]), "error": a["error"],
            "ms": int(a["ms"]), "stats": a.get("stats") or {}, "every_min": int(cfg["every_min"]), "runs": int(a["runs"]),
            "hosts_with_findings": len({f["host"] for f in a["findings"]})}


def anomaly_findings() -> list[dict[str, Any]]:
    with _ANOMALY_LOCK:
        return list(_ANOMALY["findings"])


def anomaly_loop() -> None:
    time.sleep(20)
    while True:
        t0 = time.time()
        try:
            res = log_anomaly.detect(_ch_query)
            res["ms"] = int((time.time() - t0) * 1000)
            with _ANOMALY_LOCK:
                prev = {f"{f['host']}|{f['key']}" for f in _ANOMALY["findings"]}
                res["runs"] = int(_ANOMALY.get("runs") or 0) + 1
                _ANOMALY.update(res)
            new = [f for f in res["findings"] if f"{f['host']}|{f['key']}" not in prev]
            if res["error"]:
                print(f"[hydra-portal] unusual logs: {res['error']}", flush=True)
            elif new:
                print(f"[hydra-portal] unusual logs: {len(res['findings'])} finding(s), new: " +
                      "; ".join(f"{f['host']} {f['kind']} {log_anomaly.short(f['template'], 80)}" for f in new[:5]) +
                      f" ({res['ms']} ms)", flush=True)
        except Exception as exc:  # noqa: BLE001 — the check must never stop
            print(f"[hydra-portal] unusual logs failed: {type(exc).__name__}: {exc}", flush=True)
        _ANOMALY_WAKE.wait(log_anomaly.settings()["every_min"] * 60)
        _ANOMALY_WAKE.clear()


def anomaly_admin_view() -> dict[str, Any]:
    data = log_anomaly.stored()
    return {"settings": log_anomaly.settings(), "defaults": log_anomaly.env_defaults(),
            "custom": sorted((data.get("values") or {}).keys()), "updated_by": data.get("updated_by", ""),
            "updated_at": int(data.get("updated_at") or 0), "history": (data.get("history") or [])[-8:],
            "env_names": {k: v[0] for k, v in log_anomaly.FIELDS.items()}, "summary": anomaly_summary(),
            "hosts": log_anomaly.preview_hosts(_ch_query)}


def anomaly_admin_post(body: dict[str, Any], user: str) -> tuple[int, dict[str, Any]]:
    action = str(body.get("action") or "")
    if action == "save":
        ok, msg = log_anomaly.save(body.get("values") or {}, user)
        if ok:
            print(f"[hydra-portal] unusual logs: settings changed by {user}: {msg}", flush=True)
        return (200 if ok else 400), {"ok": ok, "msg": msg}
    if action == "reset":
        ok, msg = log_anomaly.reset(user)
        return (200 if ok else 400), {"ok": ok, "msg": msg}
    if action == "run":
        _ANOMALY_WAKE.set()
        return 200, {"ok": True, "msg": "Checking now — the result appears in a few seconds."}
    if action == "preview":
        host = str(body.get("host") or "").strip()[:255]
        if not host:
            return 400, {"ok": False, "msg": "choose a machine"}
        try:
            sim = log_anomaly._clean("sim_th", body.get("sim_th", log_anomaly.settings()["sim_th"]))
        except ValueError as exc:
            return 400, {"ok": False, "msg": str(exc)}
        return 200, log_anomaly.preview(_ch_query, host, float(sim))
    return 400, {"ok": False, "msg": "unknown action"}


def ch_scheme() -> str:
    return "https" if _env_bool("CLICKHOUSE_SECURE", False) else "http"


def probe_clickhouse() -> tuple[dict[str, Any], dict[str, Any], tuple[list[dict[str, Any]], dict[str, int]]]:
    host = ENV("CLICKHOUSE_HOST", "")
    port = ENV("CLICKHOUSE_HTTP_PORT", "8123")
    if not host:
        return result("disabled", "not configured"), {}, ([], {})
    base = f"{ch_scheme()}://{host}:{port}"
    ok, code, ms, _ = http_probe(f"{base}/ping")
    if not ok:
        where = "local ClickHouse" if CLICKHOUSE_MODE == "local" else "Storage server"
        return result("down", f"{where} not responding (HTTP {code or '—'})", ms), {}, ([], {})
    auth = base64.b64encode(f"hydra_ro:{read_secret('ch_ro_password')}".encode()).decode()
    query = urllib.parse.urlencode({"query": METRICS_SQL})
    ok, code, ms_q, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"})
    if not ok:
        return result("warn", f"running, but hydra_ro cannot read (HTTP {code})", ms), {}, ([], {})
    try:
        row = json.loads(body)["data"][0]
        metrics = {k: int(v) if str(v).lstrip("-").isdigit() else v for k, v in row.items()}
    except (ValueError, KeyError, IndexError):
        return result("warn", "unexpected response", ms), {}, ([], {})
    return result("ok", f"{ms_q:.0f} ms query", ms), metrics, fetch_incidents(base, auth)


# -----------------------------------------------------------------------------
# List of components — ui/src/pipeline/nodes.js uses the same identifiers
# -----------------------------------------------------------------------------
def tool_urls() -> dict[str, str]:
    netbox_web = ENV("NETBOX_WEB_URL", "") or f"https://netbox.{DOMAIN}"
    urls = {
        "zabbix": ENV("ZABBIX_WEB_URL", ""),
        "keep": f"https://keep.{DOMAIN}",
        "netbox": netbox_web,
        "superset": f"https://superset.{DOMAIN}",
    }
    if "stackstorm" in MODULES:
        urls["stackstorm"] = f"https://st2.{DOMAIN}"
    if "rundeck" in MODULES:
        urls["rundeck"] = f"https://rundeck.{DOMAIN}"
    return urls


# Checks of OTHER servers (Zabbix, mail relay, AD, SIEM, AI server) run once a minute,
# not every REFRESH_SECONDS: each check is a new connection in their logs (B2).
EXTERNAL_PROBE_SECONDS = 60
_EXT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _every_minute(name: str, fn):
    def run() -> dict[str, Any]:
        hit = _EXT_CACHE.get(name)
        if hit and time.monotonic() - hit[0] < EXTERNAL_PROBE_SECONDS and hit[1].get("state") == "ok":
            return hit[1]
        res = fn()
        _EXT_CACHE[name] = (time.monotonic(), res)
        return res
    return run


def collect() -> dict[str, Any]:
    started = time.monotonic()
    probes: dict[str, Any] = {
        "zabbix": probe_zabbix,
        "keep": lambda: probe_http_service("http://keep-api:8080/", label="API running"),
        "holmes": lambda: probe_http_service("http://holmes:5050/healthz", label="ready"),
        "vllm": probe_vllm,
        "netbox": probe_netbox,
        "vector": lambda: probe_tcp_service("vector", 8688, "receiving logs"),
        "superset": lambda: probe_http_service("http://superset:8088/health", label="running"),
        "authelia": lambda: probe_http_service("http://authelia:9091/api/health", label="SSO running"),
        "email": lambda: (probe_tcp_service(ENV("SMTP_HOST"), int(ENV("SMTP_PORT", "587") or 587), "SMTP reachable")
                          if ENV("SMTP_HOST") else result("disabled", "not configured")),
        "ad": probe_ldap,
    }
    if "stackstorm" in MODULES:
        probes["stackstorm"] = lambda: probe_http_service("http://st2web:80/", label="running")
    if "rundeck" in MODULES:
        probes["rundeck"] = lambda: probe_http_service("http://rundeck:4440/", ok_codes=(200, 302, 401, 403), label="running")
    if SIEM_ENABLED:
        probes["siem"] = probe_siem
    for name in ("zabbix", "email", "ad", "siem") + (("vllm",) if AI_MODE != "local" else ()):
        if name in probes:
            probes[name] = _every_minute(name, probes[name])

    services: dict[str, Any] = {}
    metrics: dict[str, Any] = {}
    incidents: list[dict[str, Any]] = []
    severity_counts: dict[str, int] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(fn): name for name, fn in probes.items()}
        ch_future = pool.submit(probe_clickhouse)
        for fut in concurrent.futures.as_completed(futures):
            name = futures[fut]
            try:
                services[name] = fut.result()
            except Exception as exc:  # noqa: BLE001 — a check must never take the portal down
                services[name] = result("down", f"check failed: {type(exc).__name__}")
        try:
            services["clickhouse"], metrics, (incidents, severity_counts) = ch_future.result()
        except Exception as exc:  # noqa: BLE001
            services["clickhouse"] = result("down", f"check failed: {type(exc).__name__}")

    # Components without their own check — state derived from the data
    logs_per_min = metrics.get("logs_per_min")
    if logs_per_min is None:
        services["devices"] = result("disabled", "no data (ClickHouse)")
    elif logs_per_min > 0:
        services["devices"] = result("ok", f"{logs_per_min} logs/min")
    else:
        services["devices"] = result("warn", "no syslog messages in the last minute")
    services["k8s"] = result("ok", "read-only access") if K8S_ENABLED else result("disabled", "not configured")
    a = anomaly_summary()
    if not a["on"]:
        services["drain3"] = result("disabled", "turned off (Settings)")
    elif a["error"]:
        services["drain3"] = result("down", a["error"][:120])
    elif not a["at"]:
        services["drain3"] = result("unknown", "first check soon")
    else:
        services["drain3"] = result("warn" if a["findings"] else "ok",
                                    f"{a['findings']} unusual · {a['stats'].get('hosts', 0)} devices", a["ms"])
    services["inventory"] = probe_inventory()
    if not SIEM_ENABLED:
        services["siem"] = result("disabled", "not configured (optional)")

    states = [s["state"] for s in services.values() if s["state"] != "disabled"]
    overall = "down" if "down" in states else ("warn" if "warn" in states else "ok")
    return {
        "generated_at": int(time.time()),
        "collect_ms": round((time.monotonic() - started) * 1000),
        "overall": overall,
        "problems": sum(1 for s in states if s != "ok"),
        "domain": DOMAIN,
        "modules": sorted(MODULES),
        "k8s_enabled": K8S_ENABLED,
        "siem_enabled": SIEM_ENABLED,
        "netbox_mode": NETBOX_MODE,
        "ai_mode": AI_MODE,
        "ai_engine": AI_ENGINE,
        "ai_gpu": OLLAMA_GPU if AI_ENGINE == "ollama" else True,
        "clickhouse_mode": CLICKHOUSE_MODE,
        "model": ENV("AI_LLM_MODEL", ""),
        "urls": tool_urls(),
        "services": services,
        "metrics": metrics,
        "incidents": incidents,
        "severity_counts": severity_counts,
        "zabbix_configured": bool(ENV("ZABBIX_API_URL", "")),
        "zabbix_sync": dict(_SYNC_STATE, every_min=_sync_minutes()),
        "anomaly": anomaly_summary(),
    }


# -----------------------------------------------------------------------------
# Background refresh
# -----------------------------------------------------------------------------
# The last status round. Replaced as a whole every REFRESH_SECONDS: always read it through snapshot(),
# never keep a reference (a copy taken once would show the incidents of that moment forever).
_STATE: dict[str, dict[str, Any]] = {"snap": {"overall": "unknown", "services": {}, "metrics": {}, "generated_at": 0}}
_LOCK = threading.Lock()


def snapshot() -> dict[str, Any]:
    """The latest status round (components, numbers, open incidents)."""
    return _STATE["snap"]


def refresher() -> None:
    while True:
        try:
            snap = collect()
        except Exception as exc:  # noqa: BLE001
            snap = {"overall": "unknown", "error": type(exc).__name__, "services": {}, "metrics": {},
                    "generated_at": int(time.time())}
        with _LOCK:
            _STATE["snap"] = snap
        try:
            stop_closed_alerts()
        except Exception as exc:  # noqa: BLE001
            print(f"[hydra-portal] closed-alert check failed: {type(exc).__name__}", flush=True)
        time.sleep(REFRESH_SECONDS)


# -----------------------------------------------------------------------------
# HTTP server
# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# HolmesGPT: questions from the portal and from Keep
# -----------------------------------------------------------------------------
# HolmesGPT stays STRICTLY read-only (it only reads Zabbix, NetBox, ClickHouse, K8s).
# Protection: only requests from the portal's own page (Origin), limited size, at most
# HOLMES_MAX_PARALLEL questions at once; Authelia sign-in in front of everything.
HOLMES_URL = ENV("HOLMES_URL", "http://holmes:5050").rstrip("/")
HOLMES_TIMEOUT = 600            # (replaced below by AI_MAX_RUN_S: on CPU one model step can take >10 min)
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
SKILLS_DIR = os.environ.get("HYDRA_SKILLS_DIR", "/hydra/skills")              # standard skills (git, read-only)
SKILLS_DATA_DIR = os.environ.get("HYDRA_SKILLS_DATA", "/hydra/skills-data")   # runtime/skills (editor, rw)
SKILLS = skills_store.SkillStore(SKILLS_DIR, SKILLS_DATA_DIR)


def _holmes_parallel() -> int:
    """How many portal questions may run at once. A local CPU model does one at a time
    (OLLAMA_NUM_PARALLEL), so the portal keeps the others in a queue and shows it clearly."""
    raw = ENV("HOLMES_PORTAL_PARALLEL", "")
    if not raw and AI_MODE == "local" and AI_ENGINE == "ollama":
        raw = ENV("OLLAMA_NUM_PARALLEL", "1")
    try:
        return max(1, min(4, int(raw or "2")))
    except ValueError:
        return 2


HOLMES_MAX_PARALLEL = _holmes_parallel()
_HOLMES_SLOTS = threading.Semaphore(HOLMES_MAX_PARALLEL)
_ASK_LOCK = threading.Lock()
_ASK_ACTIVE: dict[int, float] = {}    # question id → start (duration only, no content)
_ASK_WAITING: dict[int, float] = {}
_ASK_SEQ = [0]
# Every question (waiting or running): kind (chat | alert | test), host for alerts, and its
# control dict, so "hydra ai stop", "hydra restart" and "hydra update" can stop it.
_ASK_INFO: dict[int, dict[str, Any]] = {}


def new_ctl() -> dict[str, Any]:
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
    with _ASK_LOCK:
        _ASK_SEQ[0] += 1
        me = _ASK_SEQ[0]
        _ASK_WAITING[me] = time.time()
        _ASK_INFO[me] = {"kind": kind, "what": what[:120], "since": time.time(), "ctl": ctl, "event": event[:32]}
    return me


def ask_running(me: int, ctl: dict[str, Any]) -> None:
    ctl["t_run"] = time.time()
    with _ASK_LOCK:
        _ASK_WAITING.pop(me, None)
        _ASK_ACTIVE[me] = ctl["t_run"]


def ask_finished(me: int) -> None:
    with _ASK_LOCK:
        _ASK_WAITING.pop(me, None)
        _ASK_ACTIVE.pop(me, None)
        info = _ASK_INFO.pop(me, None)
    ctl = (info or {}).get("ctl") or {}
    if ctl.get("stopped"):
        mins = int((time.time() - (ctl.get("t_run") or info["since"])) / 60)
        what = f"{info['kind']} {info['what']}".strip()
        print(f"[hydra-portal] AI investigation stopped ({ctl['stopped']}): {what} after {mins} min", flush=True)


def ai_list() -> list[dict[str, Any]]:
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
    items = ai_list()
    with _ASK_LOCK:
        ctls = [i["ctl"] for i in _ASK_INFO.values()]
    for ctl in ctls:
        stop_ctl(ctl, reason)
    return items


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
    """True when the other side closed the connection (Keep timed out, test was stopped)."""
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable) and sock.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def _holmes_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = read_secret("holmes_api_key")
    if key:
        headers["X-API-Key"] = key
    return headers


# Last outcome of an automatic / manual analysis per Zabbix event (memory: failed and stopped
# analyses leave no report in ClickHouse; after a portal restart only the reports remain)
_AI_RESULT: dict[str, dict[str, Any]] = {}
_VERDICT_RE = re.compile(r"(?im)^\W*verdict\W*[:\-]\s*\W*(non[- ]?conclusive|inconclusive|conclusive)")


def ai_result(event: str, state: str, msg: str = "", log: list[str] | None = None) -> None:
    with _ASK_LOCK:
        _AI_RESULT[event] = {"state": state, "at": int(time.time()), "msg": msg[:700], "log": list(log or [])[-80:]}
        for k in sorted(_AI_RESULT, key=lambda k: _AI_RESULT[k]["at"])[:-500]:
            _AI_RESULT.pop(k, None)


def verdict_of(text: str) -> str:
    """The LAST "Verdict:" line of the answer (the prompt asks for it as the last line)."""
    found = _VERDICT_RE.findall(text or "")
    if not found:
        return ""
    return "conclusive" if found[-1].lower() == "conclusive" else "nonconclusive"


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
    with _ASK_LOCK:
        if any(i.get("event") == event for i in _ASK_INFO.values()):
            return {"ok": False, "msg": f"event {event} is already being analyzed or waiting"}
    d = incident_details(event)
    if d is None:
        return {"ok": False, "msg": f"event {event} is not in Hydra (only Zabbix events Hydra received)"}

    def run() -> None:
        ctl = new_ctl()
        threading.Thread(target=watchdog, args=(ctl,), name="reanalyze-guard", daemon=True).start()
        ctx = inventory_context(d["host"], d["ip"])
        hint, _found = skill_hint(alert_facts(d["host"], d["ip"], event, d["name"]), skill)
        mem = memory_for(event, d["host"], d["name"])
        payload: dict[str, Any] = {"ask": alert_prompt(d) + "".join(f"\n\n{x}" for x in (ctx, hint, mem) if x)}
        if alert_behavior():
            payload["behavior_controls"] = alert_behavior()
        code, res = ask_for_alert(payload, "", ctl, "alert", event, d["host"].lower())
        ctl["done"].set()
        if code == 200 and not ctl.get("stopped"):
            try:
                _archive_report(d, res, who)
            except (urllib.error.URLError, OSError) as exc:
                ai_result(event, "failed", f"analysis done, but not saved: {exc}")

    threading.Thread(target=run, name=f"reanalyze-{event}", daemon=True).start()
    print(f"[hydra-portal] re-analysis of event {event} ({d['host']}) requested by {who}"
          + (f" with skill {skill}" if skill else ""), flush=True)
    return {"ok": True, "msg": f"new analysis of event {event} ({d['name']} on {d['host']}) is in the AI queue"}


def stop_event(event: str, who: str) -> dict[str, Any]:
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
    return d


def ask_queue_state() -> dict[str, Any]:
    now = time.time()
    with _ASK_LOCK:
        active = list(_ASK_ACTIVE.values())
        waiting = len(_ASK_WAITING)
    return {"slots": HOLMES_MAX_PARALLEL, "active": len(active), "waiting": waiting,
            "oldest_s": int(now - min(active)) if active else 0}


def behavior_for(mode: str) -> dict[str, bool] | None:
    """Fast = no planning phase (TodoWrite); deep = with planning."""
    if mode == "fast":
        return {"todowrite_instructions": False, "todowrite_reminder": False}
    if mode == "deep":
        return {"todowrite_instructions": True, "todowrite_reminder": True}
    return None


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


# -----------------------------------------------------------------------------
# Keep -> HolmesGPT through the portal (B1: alert storms)
# -----------------------------------------------------------------------------
# Keep sends every High/Disaster alert here instead of straight to HolmesGPT. The
# portal puts it in the SAME queue as questions from the chat (the local model can
# only do one thing at a time), and the same host is not investigated twice:
#  - an investigation for that host is already running -> wait and reuse its answer
#  - the host was investigated less than ALERT_DEDUP_MINUTES ago -> reuse that answer
#  - waited longer than ALERT_QUEUE_MAX_S -> HTTP 503 (Keep sends "AI analysis failed")
ALERT_QUEUE_MAX_S = 2700           # Keep waits 3600 s for this step
_ALERT_LOCK = threading.Lock()
_ALERT_RUNNING: dict[str, threading.Event] = {}
_ALERT_DONE: dict[str, tuple[float, int, dict[str, Any]]] = {}


def _alert_dedup_s() -> int:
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
    """Closed/suppressed in Zabbix → a normal answer (Keep must not send "AI analysis FAILED")."""
    if ctl.get("closed"):
        return 200, {"analysis": f"AI analysis {'skipped' if waiting else 'stopped'}: {ctl['stopped']} "
                                 "before it finished.", "tool_calls": [], "conversation_history": []}
    return 504, {"error": f"AI analysis stopped{' while waiting' if waiting else ''}: {ctl['stopped']}"}


def ask_for_alert(payload: dict[str, Any], key: str, ctl: dict[str, Any], kind: str = "alert",
                  event: str = "", what: str = "") -> tuple[int, dict[str, Any]]:
    now = time.time()
    with _ALERT_LOCK:
        for k in [k for k, (t, _c, _r) in _ALERT_DONE.items() if now - t > _alert_dedup_s()]:
            _ALERT_DONE.pop(k, None)
        if key and key in _ALERT_DONE:
            t, code, res = _ALERT_DONE[key]
            mins = max(1, int((now - t) / 60))
            reused = dict(res)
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
    try:
        t0 = time.time()
        while not (got := _HOLMES_SLOTS.acquire(timeout=2)):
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
            if state == "finished" or ctl.get("closed"):
                ai_result(event, state, ctl.get("stopped") or "", log)
            else:
                why = diagnose(ctl, str(res.get("error") or ""))
                ai_result(event, state, why, log)
                print(f"[hydra-portal] AI analysis {state}: {label} — why: {why}", flush=True)
                threading.Thread(target=_after_failure, args=(event, label), name="model-check", daemon=True).start()
        # Only a real analysis is reused for the same host (not "stopped: resolved in Zabbix")
        if key and code == 200 and not ctl.get("stopped"):
            with _ALERT_LOCK:
                _ALERT_DONE[key] = (time.time(), code, res)
        return code, res
    finally:
        ctl["done"].set()
        ask_finished(me)
        if got:
            _HOLMES_SLOTS.release()
        if key:
            with _ALERT_LOCK:
                ev = _ALERT_RUNNING.pop(key, None)
            if ev is not None:
                ev.set()


class ClientGone(Exception):
    """The user stopped (STOP button or closed page)."""


def _short(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + " …"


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


def _shutdown_resp(resp: Any) -> None:
    """Stops reading the answer from another thread (the user clicked STOP)."""
    try:
        sock = resp.fp.raw._sock  # noqa: SLF001 — http.client has no public access to the socket
        sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001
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
    return f"{n / 1000:.1f}K" if n >= 1000 else str(n)


def _progress(ctl: dict[str, Any] | None, name: str, d: dict[str, Any]) -> None:
    """Flight recorder of one analysis: model step n, tools running or the model thinking, last activity,
    context use, and a short journal. One model step = the model answers (thinking), then calls tools."""
    if ctl is None:
        return
    now = time.time()
    p = ctl.setdefault("prog", {"round": 0, "phase": "thinking", "pending": 0, "tool": "", "act": now,
                                "since": now, "tstart": {}, "ctx": 0, "ctx_max": 0, "compacted": 0, "log": []})
    log = p["log"]

    def note(text: str) -> None:
        log.append(f"{time.strftime('%H:%M:%S', time.gmtime(now))}  {text}")
        del log[:-80]

    if name == "start_tool_calling":
        if p["phase"] != "tools":
            p["round"] += 1
            note(f"step {p['round']}: the model thought {int(now - p['since'])} s, now calls tools")
            p["phase"] = "tools"
        tid = str(d.get("id", ""))
        p["tstart"][tid] = now
        p["pending"] += 1
        p["tool"] = str(d.get("tool_name", ""))[:60]
        p["act"] = now
    elif name == "tool_calling_result":
        tid = str(d.get("tool_call_id", ""))
        res = d.get("result") if isinstance(d.get("result"), dict) else {}
        size = len(str(res.get("data") or res.get("error") or ""))
        took = now - p["tstart"].pop(tid, now)
        note(f"  {str(d.get('name') or p['tool'])[:40]}: {res.get('status', '?')}, {took:.1f} s, {_fmt_k(size)} chars")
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


def ai_progress(ctl: dict[str, Any]) -> dict[str, Any]:
    p = ctl.get("prog") or {"round": 0, "phase": "thinking", "tool": "", "act": ctl.get("t_run") or time.time()}
    try:
        max_steps = int(ENV("AI_MAX_STEPS", "30") or 30)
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


# -----------------------------------------------------------------------------
# Settings (VIEW only): values from .env, which contains NO passwords.
# They are still changed through install.sh (option 1 / option 4) on the server.
# -----------------------------------------------------------------------------
SETTINGS_GROUPS: list[dict[str, Any]] = [
    {"id": "general", "title": "General", "how": "sudo ./install.sh 1",
     "keys": [("HYDRA_DOMAIN", "Base domain"), ("HYDRA_SERVER_IP", "Server IP"), ("TZ", "Time zone"),
              ("HYDRA_MODULES", "Optional modules"), ("COMPOSE_PROFILES", "Compose profiles"),
              ("HYDRA_LOCAL", "Local components")]},
    {"id": "ai", "title": "AI / LLM", "how": "sudo ./install.sh 1",
     "keys": [("AI_MODE", "Mode (external / local)"), ("AI_ENGINE", "Engine (vllm / ollama)"),
              ("AI_LLM_BASE_URL", "LLM API URL"), ("AI_LLM_MODEL", "Model"), ("AI_MAX_CONTEXT", "Max context (tokens)"),
              ("AI_MAX_OUTPUT", "Max answer (tokens)"), ("AI_MEMORY", "Memory of rated cases (on / off)"),
              ("AI_MEMORY_SEMANTIC", "Memory by meaning (on / off)"), ("EMBED_MODEL", "Embedding model"),
              ("EMBED_URL", "Embedding server (empty = local Ollama)"), ("OLLAMA_MODEL", "Local Ollama model"), ("OLLAMA_GPU", "Ollama on GPU"),
              ("OLLAMA_NUM_PARALLEL", "Ollama parallel requests"), ("VLLM_HF_REPO", "Local vLLM model (HF)")]},
    {"id": "zabbix", "title": "Zabbix", "how": "sudo ./install.sh 1  (API token: option 4)",
     "keys": [("ZABBIX_WEB_URL", "Web URL"), ("ZABBIX_API_URL", "API URL"), ("ZABBIX_VERIFY_SSL", "Verify TLS"),
              ("ZABBIX_SOURCE_CIDRS", "Allowed webhook sources")]},
    {"id": "clickhouse", "title": "ClickHouse (archive)", "how": "sudo ./install.sh 1",
     "keys": [("CLICKHOUSE_MODE", "Mode (external / local)"), ("CLICKHOUSE_HOST", "Host"),
              ("CLICKHOUSE_HTTP_PORT", "HTTP port"), ("CLICKHOUSE_DATA_DIR", "Local data folder")]},
    {"id": "netbox", "title": "NetBox", "how": "sudo ./install.sh 1  (API token: option 4)",
     "keys": [("NETBOX_MODE", "Mode"), ("NETBOX_URL", "API URL"), ("NETBOX_WEB_URL", "Web URL"),
              ("NETBOX_VERIFY_SSL", "Verify TLS")]},
    {"id": "email", "title": "Email (SMTP)", "how": "sudo ./install.sh 1",
     "keys": [("SMTP_HOST", "SMTP server"), ("SMTP_PORT", "Port"), ("SMTP_ENCRYPTION", "Encryption"),
              ("SMTP_USER", "User"), ("MAIL_FROM", "From"), ("MAIL_TO", "L2/L3 recipients")]},
    {"id": "auth", "title": "Sign-in (Authelia / AD)", "how": "sudo ./install.sh 1",
     "keys": [("LDAP_URL", "AD / LDAP URL"), ("LDAP_BASE_DN", "Base DN"), ("LDAP_BIND_USER", "Bind user"),
              ("LDAP_USERS_GROUP", "Users group"), ("LDAP_ADMINS_GROUP", "Admins group"),
              ("HYDRA_ADMIN_USER", "Local admin (without AD)"), ("HYDRA_2FA", "Two-factor sign-in (off / admin / all)")]},
    {"id": "siem", "title": "SIEM forwarding (optional)", "how": "sudo ./install.sh 1",
     "keys": [("SIEM_ENABLED", "Enabled"), ("SIEM_ENDPOINT", "Endpoint (host:port)"), ("SIEM_PROTOCOL", "Protocol (tcp / tls)"),
              ("SIEM_CA_FILE", "CA file (certs/trusted/)")]},
    {"id": "logsrc", "title": "Log sources", "how": ".env, then hydra update",
     "keys": [("SILENT_LOG_MINUTES", "Silent source alert after (min, 0 = off)"),
              ("LOG_SOURCE_CIDRS", "Allowed senders (empty = everyone)"),
              ("LOG_MAX_PER_MIN_PER_SOURCE", "Max messages / min per sender (0 = no limit)"),
              ("LOG_ANOMALY", "Unusual-log check (on / off; default on)"),
              ("LOG_ANOMALY_DAYS", "Compared with the last (days; default 7)"),
              ("LOG_ANOMALY_SURGE_RATIO", "Surge = this many times more than usual (default 10)"),
              ("LOG_ANOMALY_IGNORE", "Ignore records containing (comma-separated)")]},
    {"id": "database", "title": "PostgreSQL", "how": "sudo ./install.sh 1",
     "keys": [("PG_HOST", "Host"), ("PG_PORT", "Port")]},
]


# -----------------------------------------------------------------------------
# Zabbix: ready media type "Hydra Keep" to import (Alerts → Media types → Import)
# -----------------------------------------------------------------------------
# The file is made for THIS Hydra: the URL and API key are already in it, so nothing
# has to be typed or pasted in Zabbix. That is why only administrators get it (it contains the key).
ZBX_SCRIPT_PATH = "/hydra/zabbix/keep-webhook-mediatype.js"
ZBX_PARAMS = [
    ("description", "{TRIGGER.DESCRIPTION}"), ("event_ack", "{EVENT.ACK.STATUS}"),
    ("hostIp", "{HOST.IP}"), ("hostName", "{HOST.NAME}"), ("HTTPProxy", ""),
    ("id", "{EVENT.ID}"), ("lastReceived", "{DATE} {TIME}"), ("message", "{ALERT.MESSAGE}"),
    ("ackUser", "{USER.FULLNAME}"),
    ("name", "{EVENT.NAME}"), ("service", "{HOST.HOST}"), ("severity", "{EVENT.SEVERITY}"),
    ("status", "{EVENT.STATUS}"), ("tags", "{EVENT.TAGSJSON}"), ("time", "{EVENT.TIME}"),
    ("triggerId", "{TRIGGER.ID}"), ("update_action", "{EVENT.UPDATE.ACTION}"),
    ("url", "{$ZABBIX.URL}"), ("value", "{EVENT.VALUE}"),
]


def save_rating(event_id: str, rating: int, host: str, alert_name: str, user: str, comment: str = "") -> tuple[int, dict[str, Any]]:
    """Writes a rating into hydra.ai_ratings with the hydra_rating account (may ONLY INSERT into that table)."""
    host_ch = ENV("CLICKHOUSE_HOST", "")
    if not host_ch:
        return 503, {"error": "ClickHouse is not configured"}
    pw = read_secret("ch_rating_password")
    if not pw:
        return 503, {"error": "rating account is not set up yet (hydra update)"}
    row = {"zabbix_event_id": event_id[:64], "host": host[:255], "alert_name": alert_name[:500],
           "rating": rating, "comment": comment[:2000], "rated_by": user[:128] or "unknown",
           "ai_model": ENV("AI_LLM_MODEL", "")[:128]}
    query = urllib.parse.urlencode({"query": "INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, comment, rated_by, ai_model) FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                 data=json.dumps(row, ensure_ascii=False).encode("utf-8"),
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10, context=SSL_VERIFY) as resp:
            resp.read()
        return 200, {"saved": True, "rating": rating}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403, 516) or "UNKNOWN_TABLE" in detail or "ACCESS_DENIED" in detail or "AUTHENTICATION_FAILED" in detail:
            return 503, {"error": "ratings table or account missing — run hydra update (external ClickHouse: re-run out/clickhouse_init.sql)", "detail": detail}
        return 502, {"error": f"ClickHouse returned HTTP {exc.code}", "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, {"error": "ClickHouse is not reachable", "detail": str(exc)[:200]}


def ch_insert_portal(table: str, rows: list[dict[str, Any]]) -> tuple[bool, str]:
    """INSERT rows (JSONEachRow) with the portal's write account hydra_rating (insert only, few tables)."""
    host_ch = ENV("CLICKHOUSE_HOST", "")
    pw = read_secret("ch_rating_password")
    if not host_ch or not pw:
        return False, "ClickHouse or the portal write account is not set up (hydra update)"
    query = urllib.parse.urlencode({"query": f"INSERT INTO {table} FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}", data=data,
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_VERIFY) as resp:
            resp.read()
        return True, ""
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, str(exc)[:200]


def keep_webhook_url() -> str:
    return f"https://keep-api.{DOMAIN}/alerts/event/zabbix"


def _groups(headers: Any) -> list[str]:
    """Authelia (through Traefik) sends the user's groups; the client cannot fake them."""
    return [g.strip().lower() for g in (headers.get("Remote-Groups") or "").split(",") if g.strip()]


def is_superadmin(headers: Any) -> bool:
    """Super admins: Settings and the Users page."""
    return (ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins").lower() in _groups(headers)


def is_admin(headers: Any) -> bool:
    """Administrators (Dismiss …); a super admin is also an administrator."""
    return (ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins").lower() in _groups(headers) or is_superadmin(headers)


# -----------------------------------------------------------------------------
# Local accounts (Settings → Users, super admins). Only when Active Directory is not connected:
# the Authelia file users.yml. The installation admin (above the marker line) is written by
# install.sh; the users below the marker are managed here. Passwords: SHA-512 crypt hashes only.
# -----------------------------------------------------------------------------
USERS_FILE = ENV("HYDRA_USERS_FILE", "/hydra/authelia/users.yml")
USERS_MARKER = "# --- USERS ADDED IN THE PORTAL"
_USERS_LOCK = threading.Lock()
_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")


def sha512_crypt(password: str, salt: str | None = None, rounds: int = 5000) -> str:
    """SHA-512 crypt ($6$) — the same as `openssl passwd -6` (install.sh) and Authelia "sha2crypt"."""
    pw = password.encode("utf-8")
    salt = (salt or "".join(secrets.choice(_B64) for _ in range(16)))[:16]
    sb_ = salt.encode("ascii")
    b = hashlib.sha512(pw + sb_ + pw).digest()
    a = hashlib.sha512(pw + sb_)
    a.update((b * (len(pw) // 64 + 1))[:len(pw)])
    n = len(pw)
    while n:
        a.update(b if n & 1 else pw)
        n >>= 1
    ad = a.digest()
    p = (hashlib.sha512(pw * len(pw)).digest() * (len(pw) // 64 + 1))[:len(pw)]
    sx = (hashlib.sha512(sb_ * (16 + ad[0])).digest() * (len(sb_) // 64 + 1))[:len(sb_)]
    c = ad
    for i in range(rounds):
        h = hashlib.sha512()
        h.update(p if i & 1 else c)
        if i % 3:
            h.update(sx)
        if i % 7:
            h.update(p)
        h.update(c if i & 1 else p)
        c = h.digest()
    order = [(0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
             (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
             (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41)]
    out = []
    for x, y, z in order:
        v = (c[x] << 16) | (c[y] << 8) | c[z]
        for _ in range(4):
            out.append(_B64[v & 63])
            v >>= 6
    v = c[63]
    for _ in range(2):
        out.append(_B64[v & 63])
        v >>= 6
    prefix = "$6$" if rounds == 5000 else f"$6$rounds={rounds}$"
    return f"{prefix}{salt}${''.join(out)}"


def sha512_check(password: str, hashed: str) -> bool:
    parts = hashed.split("$")
    if len(parts) < 4 or parts[1] != "6":
        return False
    rounds, salt = 5000, parts[2]
    if salt.startswith("rounds="):
        rounds, salt = int(salt[7:]), parts[3]
    return hmac.compare_digest(sha512_crypt(password, salt, rounds), hashed)


def _q(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _unq(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    return v


def _parse_users(text: str) -> dict[str, dict[str, Any]]:
    """The users.yml that install.sh and this portal write (a fixed, simple shape)."""
    users: dict[str, dict[str, Any]] = {}
    cur: dict[str, Any] | None = None
    in_groups = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ind = len(line) - len(line.lstrip(" "))
        body = line.strip()
        if ind == 2 and body.endswith(":"):
            cur = users.setdefault(body[:-1].strip(), {"groups": [], "disabled": False})
            in_groups = False
        elif cur is not None and ind == 4 and ":" in body:
            k, v = body.split(":", 1)
            in_groups = k.strip() == "groups"
            if not in_groups:
                cur[k.strip()] = _unq(v)
        elif cur is not None and in_groups and body.startswith("- "):
            cur["groups"].append(_unq(body[2:]))
    for u in users.values():
        u["disabled"] = str(u.get("disabled", "false")).lower() == "true"
    return users


def _user_block(name: str, u: dict[str, Any]) -> str:
    lines = [f"  {name}:", f"    disabled: {'true' if u.get('disabled') else 'false'}",
             f"    displayname: {_q(u.get('displayname') or name)}", f"    password: {_q(u['password'])}",
             f"    email: {_q(u.get('email') or '')}", "    groups:"]
    lines += [f"      - {_q(g)}" for g in u.get("groups") or []]
    return "\n".join(lines) + "\n"


def users_local() -> bool:
    return not ENV("LDAP_URL", "")


def _read_users() -> tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """(text above the marker incl. the marker, built-in users, portal users)."""
    with open(USERS_FILE, encoding="utf-8") as fh:
        text = fh.read()
    pos = text.find(USERS_MARKER)
    if pos < 0:
        raise RuntimeError("users.yml has no portal section yet — run hydra update once")
    end = text.find("\n", pos)
    head = text[: end + 1 if end >= 0 else len(text)]
    return head, _parse_users(text[:pos]), _parse_users("users:\n" + text[len(head):])


def _write_users(head: str, portal: dict[str, dict[str, Any]]) -> None:
    body = "".join(_user_block(n, u) for n, u in sorted(portal.items()))
    with open(USERS_FILE, "w", encoding="utf-8") as fh:   # in place: the same file Authelia watches
        fh.write(head + body)


def _role_groups(role: str) -> list[str]:
    users = ENV("LDAP_USERS_GROUP", "") or "Hydra-Users"
    admins = ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins"
    supers = ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins"
    return {"superadmin": [supers, admins, users], "admin": [admins, users]}.get(role, [users])


def _role_of(groups: list[str]) -> str:
    g = [x.lower() for x in groups]
    if (ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins").lower() in g:
        return "superadmin"
    if (ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins").lower() in g:
        return "admin"
    return "user"


def users_list(me: str = "") -> dict[str, Any]:
    info: dict[str, Any] = {"mode": "local" if users_local() else "ad",
                            "groups": {"superadmin": ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins",
                                       "admin": ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins",
                                       "user": ENV("LDAP_USERS_GROUP", "") or "Hydra-Users"}}
    if not users_local():
        info["users"] = []
        return info
    with _USERS_LOCK:
        _head, builtin, portal = _read_users()
    rows = [{"username": n, "displayname": u.get("displayname", ""), "email": u.get("email", ""),
             "role": _role_of(u["groups"]), "disabled": u["disabled"], "builtin": True} for n, u in builtin.items()]
    rows += [{"username": n, "displayname": u.get("displayname", ""), "email": u.get("email", ""),
              "role": _role_of(u["groups"]), "disabled": u["disabled"], "builtin": False} for n, u in sorted(portal.items())]
    info["users"] = rows
    info["me"] = me
    return info


def users_action(body: dict[str, Any], who: str) -> tuple[int, dict[str, Any]]:
    if not users_local():
        return 409, {"error": "Active Directory is connected — users are managed in AD (groups shown here)"}
    action = str(body.get("action") or "")
    name = str(body.get("username") or "").strip().lower()
    if not USER_RE.match(name):
        return 400, {"error": "username: 2–32 characters, lowercase letters, digits, . _ -"}
    with _USERS_LOCK:
        try:
            head, builtin, portal = _read_users()
        except (OSError, RuntimeError) as exc:
            return 503, {"error": f"cannot read the users file: {exc}"}
        if name in builtin:
            return 409, {"error": "the installation admin is changed only with install.sh (option 4)"}
        res: dict[str, Any] = {"ok": True}
        if action == "add":
            if name in portal:
                return 409, {"error": f"user {name} already exists"}
            role = str(body.get("role") or "admin")
            if role not in ("superadmin", "admin", "user"):
                return 400, {"error": "role: superadmin, admin or user"}
            email = str(body.get("email") or "").strip() or f"{name}@{DOMAIN}"
            if not re.match(r"^[^@\s']+@[^@\s']+$", email):
                return 400, {"error": "email is not valid"}
            pw = secrets.token_urlsafe(12)
            portal[name] = {"disabled": False, "displayname": str(body.get("displayname") or name).strip()[:64].replace("\n", " "),
                            "password": sha512_crypt(pw), "email": email, "groups": _role_groups(role)}
            res.update(msg=f"user {name} added ({role})", password=pw)
        elif name not in portal:
            return 404, {"error": f"user {name} not found"}
        elif action == "reset":
            pw = secrets.token_urlsafe(12)
            portal[name]["password"] = sha512_crypt(pw)
            res.update(msg=f"new password for {name}", password=pw)
        elif action in ("disable", "enable"):
            portal[name]["disabled"] = action == "disable"
            res.update(msg=f"user {name} {'disabled' if action == 'disable' else 'enabled'}")
        elif action == "delete":
            portal.pop(name)
            res.update(msg=f"user {name} deleted")
        elif action == "role":
            role = str(body.get("role") or "")
            if role not in ("superadmin", "admin", "user"):
                return 400, {"error": "role: superadmin, admin or user"}
            portal[name]["groups"] = _role_groups(role)
            res.update(msg=f"{name} is now {role}")
        else:
            return 400, {"error": "action: add, reset, disable, enable, delete or role"}
        try:
            _write_users(head, portal)
        except OSError as exc:
            return 503, {"error": f"cannot write the users file: {exc} (run hydra update once)"}
    print(f"[hydra-portal] users: {res['msg']} — by {who}", flush=True)
    return 200, res


ADMIN_PW_MARKER = "# ADMIN PASSWORD SET IN THE PORTAL"   # install.sh keeps the admin hash while this line exists


def change_own_password(who: str, old: str, new: str) -> tuple[int, dict[str, Any]]:
    if not users_local():
        return 409, {"error": "passwords are changed in Active Directory"}
    if len(new) < 10:
        return 400, {"error": "the new password must have at least 10 characters"}
    with _USERS_LOCK:
        try:
            head, builtin, portal = _read_users()
        except (OSError, RuntimeError) as exc:
            return 503, {"error": f"cannot read the users file: {exc}"}
        if who in builtin:
            # The installation admin: new hash in the head + a marker, so hydra update keeps it
            # (without the marker install.sh would set the password from secrets/ again).
            if not sha512_check(old, builtin[who].get("password", "")):
                return 403, {"error": "the current password is not correct"}
            new_head, n = re.subn(r"(?m)^(\s+password:\s*)'[^']*'", lambda m: m.group(1) + "'" + sha512_crypt(new) + "'",
                                  head, count=1)
            if n != 1:
                return 503, {"error": "cannot find the admin password in users.yml — run hydra update"}
            if ADMIN_PW_MARKER not in new_head:
                new_head = f"{ADMIN_PW_MARKER} {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n" + new_head
            head = new_head
        else:
            u = portal.get(who)
            if not u or not sha512_check(old, u.get("password", "")):
                return 403, {"error": "the current password is not correct"}
            u["password"] = sha512_crypt(new)
        try:
            _write_users(head, portal)
        except OSError as exc:
            return 503, {"error": f"cannot write the users file: {exc}"}
    print(f"[hydra-portal] users: {who} changed the password", flush=True)
    return 200, {"ok": True, "msg": "password changed — use it at the next sign-in"}


def zabbix_mediatype_yaml() -> str:
    def q(v: str) -> str:
        return "'" + v.replace("'", "''") + "'"
    with open(ZBX_SCRIPT_PATH, encoding="utf-8") as handle:
        script = handle.read().replace("\t", "  ").rstrip("\n")
    params = ZBX_PARAMS + [("keepApiKey", read_secret("keep_zabbix_api_key")), ("keepApiUrl", keep_webhook_url())]
    out = [
        "# Hydra AIOps — Zabbix media type \"Hydra Keep\" for " + DOMAIN,
        "# CONTAINS THE API KEY: import it, then delete this file.",
        "# Zabbix: Alerts -> Media types -> Import -> select this file -> Import",
        "zabbix_export:",
        "  version: '7.0'",
        "  media_types:",
        "    - name: 'Hydra Keep'",
        "      type: WEBHOOK",
        "      parameters:",
    ]
    for k, v in sorted(params, key=lambda kv: kv[0].lower()):
        out += [f"        - name: {q(k)}", f"          value: {q(v)}"]
    # 10 attempts, one per minute: Zabbix waits ~10 min for Hydra (restart, update)
    out += ["      max_sessions: '5'", "      attempts: '10'", "      attempt_interval: 60s",
            "      script: |"]
    out += [("        " + line) if line else "" for line in script.split("\n")]
    out += [
        "      timeout: 10s",
        "      description: " + q("Sends Zabbix problems and recoveries to Hydra AIOps (Keep). Only one HTTPS request; changes nothing."),
        "      message_templates:",
        "        - event_source: TRIGGERS",
        "          operation_mode: PROBLEM",
        "          subject: " + q("Problem: {EVENT.NAME}"),
        "          message: " + q("{EVENT.NAME} on {HOST.NAME} ({EVENT.SEVERITY})"),
        "        - event_source: TRIGGERS",
        "          operation_mode: RECOVERY",
        "          subject: " + q("Resolved: {EVENT.NAME}"),
        "          message: " + q("Resolved: {EVENT.NAME} on {HOST.NAME}"),
        "        - event_source: TRIGGERS",
        "          operation_mode: UPDATE",
        "          subject: " + q("Updated: {EVENT.NAME}"),
        "          message: " + q("{USER.FULLNAME} {EVENT.UPDATE.ACTION} {EVENT.NAME} on {HOST.NAME}"),
        "",
    ]
    return "\n".join(out)


# -----------------------------------------------------------------------------
# Sync with Zabbix (Zabbix stays the source of truth; Hydra only READS it)
# -----------------------------------------------------------------------------
# Zabbix pushes problems to Hydra (webhook). If Hydra was down, or a message was lost,
# this catches up: at start, every ZABBIX_SYNC_MINUTES (default 5) and on demand
# (SYNC button, "hydra zabbix sync"). With the read-only Zabbix token it reads the open
# problems and sends Keep exactly what the webhook would have sent:
#   open in Zabbix, unknown to Hydra        → PROBLEM (High+ gets the AI analysis)
#   open in Hydra, resolved/closed in Zabbix → RESOLVED
#   ack / suppress differs                   → update (suppressed problems are hidden)
SEV_NAMES = ["Not classified", "Information", "Warning", "Average", "High", "Disaster"]
KEEP_ZABBIX_URL = ENV("KEEP_API_URL", "http://keep-api:8080").rstrip("/") + "/alerts/event/zabbix"
SYNC_MAX_SEND = 200
_SYNC_LOCK = threading.Lock()
_SYNC_STATE: dict[str, Any] = {"at": 0, "ok": None, "msg": "not run yet", "added": 0, "resolved": 0, "updated": 0}


def _sync_minutes() -> int:
    try:
        return max(0, int(ENV("ZABBIX_SYNC_MINUTES", "5") or 5))
    except ValueError:
        return 5


def _sync_min_severity() -> int:
    """Lowest Zabbix level that is synced — keep it the same as the Zabbix action (default Warning)."""
    name = (ENV("ZABBIX_SYNC_SEVERITY", "warning") or "warning").strip().lower()
    name = {"info": "information", "notclassified": "not classified"}.get(name.replace("_", ""), name)
    names = [n.lower() for n in SEV_NAMES]
    return names.index(name) if name in names else 2


def zbx_api(method: str, params: dict[str, Any]) -> Any:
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


def _ch_query(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]] | None:
    """SELECT as hydra_ro. Values typed by people go ONLY through params ({name:Type} in the SQL,
    sent as param_<name>), never into the SQL text."""
    host = ENV("CLICKHOUSE_HOST", "")
    if not host:
        return None
    base = f"{ch_scheme()}://{host}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}"
    auth = base64.b64encode(f"hydra_ro:{read_secret('ch_ro_password')}".encode()).decode()
    q = {"query": sql}
    for k, v in (params or {}).items():
        q[f"param_{k}"] = str(v)
    ok, _code, _ms, body = http_probe(f"{base}/?{urllib.parse.urlencode(q)}",
                                      headers={"Authorization": f"Basic {auth}"}, max_bytes=CH_MAX_BYTES)
    if not ok:
        return None
    try:
        return json.loads(body)["data"]
    except (ValueError, KeyError):
        return None


def hydra_alert_states(ids: list[str] | None = None) -> dict[str, dict[str, Any]] | None:
    """Last known state per Zabbix event in Hydra (8 days): status and ack."""
    where = ""
    if ids is not None:
        clean = [i for i in ids if i.isascii() and i.isdigit()][:1000]
        if not clean:
            return {}
        where = " AND zabbix_event_id IN (" + ",".join(f"'{i}'" for i in clean) + ")"
    ack = "argMax(event_ack, (received_at, event_time))" if _HAS_ACK[0] else "''"
    rows = _ch_query(f"""SELECT zabbix_event_id AS id, argMax(status, (received_at, event_time)) AS st, {ack} AS ack
        FROM hydra.alert_events WHERE event_time > now() - INTERVAL 8 DAY AND match(zabbix_event_id, '^[0-9]+$'){where}
        GROUP BY id FORMAT JSON""")
    if rows is None:
        return None
    return {str(r["id"]): {"st": str(r.get("st") or ""), "ack": str(r.get("ack") or "")} for r in rows}


def _utc(ts: int | float) -> str:
    """Keep reads lastReceived as YYYY.MM.DD HH:MM:SS; Hydra stores UTC (like the webhook)."""
    return time.strftime("%Y.%m.%d %H:%M:%S", time.gmtime(ts))


def _keep_send(payload: dict[str, Any]) -> None:
    req = urllib.request.Request(KEEP_ZABBIX_URL, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "X-API-KEY": read_secret("keep_zabbix_api_key")})
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read(1024)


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
    sev = SEV_NAMES[min(max(d["severity"], 0), 5)]
    return {"id": eid, "triggerId": d["objectid"], "name": d["name"], "service": d["host"], "hostName": d["hostname"],
            "hostIp": d["ip"], "severity": sev, "zabbixSeverity": sev, "status": status,
            "lastReceived": _utc(when), "tags": json.dumps(d["tags"]), "url": ENV("ZABBIX_WEB_URL", ""),
            # Keep only knows "acknowledged" and "...suppressed" (it reads "unsuppressed" as suppressed)
            "update_action": status if status in ("acknowledged", "suppressed") else "",
            "hydraAction": f"hydra sync: {action}" if action else "hydra sync", "event_ack": "Yes" if ack else "No",
            "ackUser": "", "description": "", "message": "", "time": "", "value": "0" if status == "RESOLVED" else "1"}


def zabbix_sync(trigger: str) -> dict[str, Any]:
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
    now = time.time()
    n_res = n_add = n_upd = 0
    for eid in todo:
        d = details.get(eid)
        if d is None:                      # event deleted in Zabbix (housekeeping): close it in Hydra
            if eid not in resolved:
                continue
            d = {"objectid": "", "name": "", "severity": 0, "clock": now, "host": "", "hostname": "", "ip": "", "tags": [], "rclock": 0}
        if eid in resolved:
            _keep_send(_sync_payload(eid, d, "RESOLVED", "", False, d["rclock"] or now))
            n_res += 1
            continue
        p = zopen[eid]
        supp, ack = p.get("suppressed") == "1", p.get("acknowledged") == "1"
        if eid in added:
            status, action = ("suppressed", "suppressed") if supp else ("PROBLEM", "")
            _keep_send(_sync_payload(eid, d, status, action, ack, d["clock"]))
            n_add += 1
        else:
            k = known[eid]
            if supp:
                action = "suppressed"
            elif k["st"] == "suppressed":
                action = "unsuppressed"
            else:
                action = "acknowledged" if ack else "unacknowledged"
            _keep_send(_sync_payload(eid, d, "suppressed" if supp else "acknowledged", action, ack, now))
            n_upd += 1
    msg = (f"{len(zopen)} open in Zabbix; added {n_add}, resolved {n_res}, updated {n_upd}"
           + (f" (first {SYNC_MAX_SEND}, the rest next time)" if len(resolved + added + changed) > SYNC_MAX_SEND else ""))
    return {"ok": True, "msg": msg, "added": n_add, "resolved": n_res, "updated": n_upd}


def sync_loop() -> None:
    time.sleep(60)                     # first sync one minute after start (Keep/ClickHouse are up)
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


def backup_status() -> dict[str, Any]:
    """Status written by backup.sh (runtime/backup/status.json, no secrets)."""
    try:
        with open("/hydra/backup/status.json", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def settings_view(admin: bool = False) -> dict[str, Any]:
    groups = []
    for g in SETTINGS_GROUPS:
        items = [{"key": k, "label": label, "value": ENV(k, "")} for k, label in g["keys"]]
        configured = any(i["value"] for i in items)
        if g["id"] == "siem":
            configured = SIEM_ENABLED
        elif g["id"] == "logsrc":
            configured = _silent_minutes() > 0 or log_anomaly.settings()["on"]
        groups.append({"id": g["id"], "title": g["title"], "how": g["how"], "items": items,
                       "configured": configured})
    # HolmesGPT skills are shown in the AI / LLM card
    webhook = {"url": keep_webhook_url(), "admin": admin,
               "key_set": bool(read_secret("keep_zabbix_api_key")), "script": os.path.exists(ZBX_SCRIPT_PATH)}
    return {"read_only": True, "groups": groups, "skills": list_skills(), "webhook": webhook,
            "backup": backup_status()}


# Admin-only paths, checked HERE as well (defence in depth; Authelia checks first)
# -----------------------------------------------------------------------------
# Inventory: a pipeline stage between the alert and the AI.
# Settings → Inventory imports an RVTools export or a device list (Excel/CSV) into
# ClickHouse; the portal keeps the latest import per scope in memory and adds a short
# "Inventory" block (where the host lives, neighbours with open alerts) to every AI question.
# -----------------------------------------------------------------------------
INVENTORY_MAX_AGE_DAYS = max(1, int(ENV("INVENTORY_MAX_AGE_DAYS", "14") or 14))
INVENTORY_MAX_UPLOAD = 80 * 1024 * 1024
INVENTORY_RELOAD_S = 600
_INV_LOCK = threading.Lock()
_INV: dict[str, Any] = {"index": inv_mod.Index([], []), "loaded": 0.0, "error": "not loaded yet", "history": []}
_INV_ORDER = "(imported_at, import_id)"


def _ch_insert(table: str, rows: list[dict[str, Any]]) -> str:
    """INSERT … FORMAT JSONEachRow with the portal's INSERT-only account. '' = OK, else the error."""
    pw, host_ch = read_secret("ch_rating_password"), ENV("CLICKHOUSE_HOST", "")
    if not pw or not host_ch:
        return "ClickHouse or the portal account is not set up (hydra update)"
    query = urllib.parse.urlencode({"query": f"INSERT INTO {table} FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    for n in range(0, len(rows), 5000):
        data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[n:n + 5000]).encode()
        req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                     data=data, method="POST",
                                     headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60, context=SSL_VERIFY) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            return (f"{table}: table or permission missing — run hydra update "
                    f"(external ClickHouse: re-run out/clickhouse_init.sql). {detail}")
        except (urllib.error.URLError, OSError) as exc:
            return f"ClickHouse is not reachable: {exc}"
    return ""


def inventory_load() -> None:
    """Latest import per scope from ClickHouse into memory (start, every 10 min, after an import)."""
    # aliases differ from the column names (an alias equal to a column breaks the next argMax)
    imps = _ch_query(f"""SELECT scope AS sc, argMax(import_id, {_INV_ORDER}) AS cur_id, argMax(source, {_INV_ORDER}) AS src,
        argMax(filename, {_INV_ORDER}) AS fname, argMax(imported_by, {_INV_ORDER}) AS who,
        toUnixTimestamp(max(imported_at)) AS ts, argMax(records, {_INV_ORDER}) AS n,
        argMax(warnings, {_INV_ORDER}) AS warn
        FROM hydra.inventory_imports GROUP BY scope ORDER BY scope FORMAT JSON""")
    if imps is None:
        with _INV_LOCK:
            _INV["error"] = "ClickHouse or the inventory tables are not available (hydra update)"
        return
    now = time.time()
    imports = [{"scope": r["sc"], "import_id": r["cur_id"], "source": r["src"], "filename": r["fname"],
                "imported_by": r["who"], "ts": int(r["ts"]), "age_days": int((now - int(r["ts"])) // 86400),
                "records": int(r["n"]), "warnings": r["warn"]}
               for r in imps if r.get("src") != "removed" and int(r.get("n") or 0) > 0]
    records: list[dict[str, Any]] = []
    ids = [i["import_id"] for i in imports if re.fullmatch(r"[0-9A-Za-z_-]{1,64}", i["import_id"])]
    if ids:
        cols = ", ".join(inv_mod.FIELDS)
        rows = _ch_query(f"SELECT scope, {cols} FROM hydra.inventory WHERE import_id IN "
                         f"({','.join(repr(i) for i in ids)}) FORMAT JSON")
        if rows is None:
            with _INV_LOCK:
                _INV["error"] = "cannot read hydra.inventory"
            return
        for r in rows:
            for f in inv_mod.INT_FIELDS:
                r[f] = int(r.get(f) or 0)
            records.append(r)
    history = _ch_query("""SELECT toUnixTimestamp(imported_at) AS ts, scope, source, filename, imported_by, records
        FROM hydra.inventory_imports ORDER BY imported_at DESC LIMIT 10 FORMAT JSON""") or []
    index = inv_mod.Index(records, imports)
    with _INV_LOCK:
        _INV.update(index=index, loaded=now, error="", history=history)


def inventory_loop() -> None:
    time.sleep(5)
    while True:
        try:
            inventory_load()
        except Exception as exc:  # noqa: BLE001 — the loader must never stop
            print(f"[hydra-portal] inventory load failed: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(INVENTORY_RELOAD_S)


def inventory_index() -> Any:
    with _INV_LOCK:
        return _INV["index"]


def inventory_import(data: bytes, filename: str, who: str) -> tuple[int, dict[str, Any]]:
    try:
        parsed = inv_mod.parse(data, filename)
    except inv_mod.InventoryError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a broken file must give a message, not a crash
        return 400, {"error": f"cannot read the file ({type(exc).__name__}): save it again as .xlsx or CSV"}
    import_id = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + secrets.token_hex(4)
    rows = [dict(r, import_id=import_id, scope=parsed["scope"]) for r in parsed["records"]]
    err = _ch_insert("hydra.inventory", rows) or _ch_insert("hydra.inventory_imports", [{
        "import_id": import_id, "scope": parsed["scope"], "source": parsed["source"], "filename": filename[:200],
        "imported_by": who[:64] or "unknown", "records": len(rows), "warnings": "; ".join(parsed["warnings"])[:1000]}])
    if err:
        return 503, {"error": err}
    inventory_load()
    c = inv_mod.Index(parsed["records"], []).counts()
    what = ", ".join(f"{n} {label if n != 1 else label[:-1]}" for n, label in (
        (c["vm"], "VMs"), (c["esxi"], "ESXi hosts"), (c["datastore"], "datastores"), (c["device"], "devices")) if n)
    print(f"[hydra-portal] inventory import by {who}: {filename} → {parsed['scope']} ({what})", flush=True)
    return 200, {"ok": True, "msg": f"Imported {what} from {filename} (scope {parsed['scope']}). "
                                    "The AI uses it from the next alert on.", "warnings": parsed["warnings"]}


def inventory_remove(scope: str, who: str) -> tuple[int, dict[str, Any]]:
    idx = inventory_index()
    if not any(i["scope"] == scope for i in idx.imports):
        return 404, {"error": f"no current import with scope {scope}"}
    err = _ch_insert("hydra.inventory_imports", [{
        "import_id": time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-removed", "scope": scope, "source": "removed",
        "filename": "", "imported_by": who[:64] or "unknown", "records": 0, "warnings": ""}])
    if err:
        return 503, {"error": err}
    inventory_load()
    return 200, {"ok": True, "msg": f"{scope} removed from the current inventory (history is kept)"}


def inventory_summary() -> dict[str, Any]:
    with _INV_LOCK:
        idx, err, loaded, history = _INV["index"], _INV["error"], _INV["loaded"], _INV["history"]
    return {"error": err, "loaded_ts": int(loaded), "max_age_days": INVENTORY_MAX_AGE_DAYS, "imports": idx.imports,
            "counts": idx.counts(), "total": len(idx.records), "history": history,
            "max_upload_mb": INVENTORY_MAX_UPLOAD // (1024 * 1024)}


def probe_inventory() -> dict[str, Any]:
    with _INV_LOCK:
        idx, err = _INV["index"], _INV["error"]
    if not idx.imports:
        return result("disabled", "no import yet (Settings → Inventory)" if not err or err == "not loaded yet" else err)
    c = idx.counts()
    what = " · ".join(f"{n} {label}" for n, label in ((c["vm"], "VMs"), (c["esxi"], "ESXi"),
                                                       (c["device"], "devices")) if n) or f"{len(idx.records)} records"
    oldest = max(i["age_days"] for i in idx.imports)
    if oldest > INVENTORY_MAX_AGE_DAYS:
        return result("warn", f"import {oldest} d old — upload a new one (Settings)")
    return result("ok", f"{what} · {oldest} d old")


def inventory_context(host: str, ip: str) -> str:
    idx = inventory_index()
    if not idx.records or not (host or ip):
        return ""
    open_hosts = {str(i.get("host") or "") for i in snapshot().get("incidents") or []}
    return idx.context(host, ip, open_hosts, INVENTORY_MAX_AGE_DAYS)


def with_inventory(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    idx = inventory_index()
    if not idx.records:
        return incidents
    return [dict(x, inv=idx.card_line(str(x.get("host") or ""), str(x.get("host_ip") or ""))) for x in incidents]


# -----------------------------------------------------------------------------
# Memory of earlier cases: analyses of the same (or the same kind of) alert that engineers rated.
# Correct ones (4–5 stars) go into the AI question as hints, wrong ones (1–2) as a warning, and the
# engineer's note ("what was really wrong / what fixed it") with them. Nothing is trained: it is
# a lookup in hydra.ai_reports + hydra.ai_ratings. AI_MEMORY=off turns it off.
# -----------------------------------------------------------------------------
MEMORY_DAYS = 365
_MEMORY_SQL = """
SELECT r.ev AS ev, r.h AS host, r.nm AS name, toUnixTimestamp(r.made) AS at, r.txt AS analysis,
       rt.stars AS rating, rt.note AS comment, rt.who AS rated_by, toUnixTimestamp(rt.last_rated) AS rated_at
FROM
(
    SELECT zabbix_event_id AS ev, argMax(rating, rated_at) AS stars, argMax(comment, rated_at) AS note,
           argMax(rated_by, rated_at) AS who, max(rated_at) AS last_rated
    FROM hydra.ai_ratings WHERE rated_at > now() - INTERVAL {days:UInt16} DAY AND zabbix_event_id != {event:String}
    GROUP BY zabbix_event_id
) AS rt
INNER JOIN
(
    SELECT zabbix_event_id AS ev, argMax(host, created_at) AS h, argMax(alert_name, created_at) AS nm,
           max(created_at) AS made, substring(argMax(ai_analysis, created_at), 1, 3000) AS txt
    FROM hydra.ai_reports
    WHERE created_at > now() - INTERVAL {days:UInt16} DAY AND zabbix_event_id != {event:String}
      AND replaceRegexpAll(lower(alert_name), '\\\\d+', '#') = replaceRegexpAll(lower({name:String}), '\\\\d+', '#')
    GROUP BY zabbix_event_id
) AS r ON r.ev = rt.ev
ORDER BY (lower(r.h) = lower({host:String})) DESC, rt.last_rated DESC
LIMIT 30
FORMAT JSON
"""


def memory_on() -> bool:
    return (ENV("AI_MEMORY", "on") or "on").strip().lower() not in ("off", "0", "false", "no")


def _conclusion(text: str, n: int = 420) -> str:
    """The first lines of an analysis as one short line (headings and Hydra notes left out)."""
    lines = [ln.strip(" -*•#_") + (":" if ln.lstrip().startswith("#") else "") for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if ln and not ln.lower().startswith(("verdict:", "ai analysis", "the same host was"))]
    out = " ".join(lines)
    return out if len(out) <= n else out[: n - 1] + "…"


_SEMANTIC_SQL = """
SELECT zabbix_event_id AS ev, argMax(host, updated_at) AS h, argMax(alert_name, updated_at) AS nm,
       argMax(rating, updated_at) AS stars, argMax(comment, updated_at) AS note, argMax(conclusion, updated_at) AS concl,
       toUnixTimestamp(argMax(alert_at, updated_at)) AS at, argMax(vec, updated_at) AS v,
       1 - cosineDistance(v, {q:Array(Float32)}) AS sim
FROM hydra.case_vectors
WHERE zabbix_event_id != {event:String} AND model = {model:String}
GROUP BY zabbix_event_id
HAVING length(v) = {dim:UInt32}
ORDER BY sim DESC
LIMIT 12
FORMAT JSON
"""


def semantic_rows(event: str, host: str, alert_name: str) -> list[dict[str, Any]]:
    """Earlier rated cases that MEAN the same (vectors), best first; [] when the model is not available."""
    if not semantic.enabled():
        return []
    inv = ""
    try:
        inv = inventory_index().card_line(host, "") or ""
    except Exception:  # noqa: BLE001 — the inventory is only extra context
        inv = ""
    vec = semantic.embed([semantic.query_text(alert_name, host, inv)], timeout=15)
    if not vec:
        return []
    q = "[" + ",".join(f"{x:.6f}" for x in vec[0]) + "]"
    rows = _ch_query(_SEMANTIC_SQL, {"q": q, "event": event or "-", "model": semantic.model(), "dim": len(vec[0])}) or []
    return [r for r in rows if float(r.get("sim") or 0) >= semantic.min_similarity()]


def similar_cases(event: str, host: str, alert_name: str) -> list[dict[str, Any]]:
    """Up to 3 confirmed and 2 wrong earlier analyses: first the same kind of alert (same name, numbers
    ignored; same host first), then cases that mean the same (semantic memory, if the model is there)."""
    if not memory_on() or not alert_name.strip():
        return []
    rows = _ch_query(_MEMORY_SQL, {"days": MEMORY_DAYS, "event": event or "-", "name": alert_name[:500], "host": host[:255]}) or []
    good: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    seen: set[str] = set()

    def take(case: dict[str, Any]) -> None:
        if case["event"] in seen:
            return
        rating = case["rating"]
        if rating >= 4 and len(good) < 3:
            good.append(case)
        elif rating <= 2 and len(bad) < 2:
            bad.append(case)
        elif rating == 3 and case["comment"] and len(notes) < 1:
            notes.append(case)
        else:
            return
        seen.add(case["event"])

    for r in rows:
        take({"event": str(r.get("ev") or ""), "host": str(r.get("host") or ""), "name": str(r.get("name") or ""),
              "at": int(r.get("at") or 0), "rating": int(r.get("rating") or 0), "comment": str(r.get("comment") or "").strip(),
              "rated_by": str(r.get("rated_by") or ""), "same_host": str(r.get("host") or "").lower() == host.lower(),
              "conclusion": _conclusion(r.get("analysis") or ""), "match": "name", "similarity": 1.0})
    if len(good) < 3 or len(bad) < 2:
        for r in semantic_rows(event, host, alert_name):
            take({"event": str(r.get("ev") or ""), "host": str(r.get("h") or ""), "name": str(r.get("nm") or ""),
                  "at": int(r.get("at") or 0), "rating": int(r.get("stars") or 0), "comment": str(r.get("note") or "").strip(),
                  "rated_by": "", "same_host": str(r.get("h") or "").lower() == host.lower(),
                  "conclusion": str(r.get("concl") or ""), "match": "meaning", "similarity": round(float(r.get("sim") or 0), 3)})
    return good + bad + notes


# Semantic memory: every rated analysis becomes a vector (hydra.case_vectors), again when the
# rating or the note changes or the embedding model is another one. Runs in the background.
_VECTOR_TODO_SQL = """
SELECT rt.ev AS ev, rt.stars AS rating, rt.note AS comment, toString(rt.last_rated) AS rated_at,
       r.h AS host, r.nm AS name, toString(r.made) AS alert_at, r.txt AS analysis
FROM
(
    SELECT zabbix_event_id AS ev, argMax(rating, rated_at) AS stars, argMax(comment, rated_at) AS note, max(rated_at) AS last_rated
    FROM hydra.ai_ratings GROUP BY zabbix_event_id
) AS rt
INNER JOIN
(
    SELECT zabbix_event_id AS ev, argMax(host, created_at) AS h, argMax(alert_name, created_at) AS nm,
           max(created_at) AS made, substring(argMax(ai_analysis, created_at), 1, 3000) AS txt
    FROM hydra.ai_reports WHERE zabbix_event_id != '' GROUP BY zabbix_event_id
) AS r ON r.ev = rt.ev
LEFT JOIN
(
    SELECT zabbix_event_id AS ev, argMax(rated_at, updated_at) AS vr, argMax(model, updated_at) AS vm
    FROM hydra.case_vectors GROUP BY zabbix_event_id
) AS v ON v.ev = rt.ev
WHERE v.ev = '' OR v.vr != rt.last_rated OR v.vm != {model:String}
LIMIT 32
FORMAT JSON
"""


def vectors_once() -> int:
    """Embeds up to 32 rated cases that have no (current) vector. → how many were written."""
    if not semantic.enabled():
        return 0
    rows = _ch_query(_VECTOR_TODO_SQL, {"model": semantic.model()})
    if not rows:
        return 0
    texts, cases = [], []
    for r in rows:
        concl = _conclusion(r.get("analysis") or "")
        cases.append((r, concl))
        texts.append(semantic.case_text(str(r.get("name") or ""), str(r.get("host") or ""), concl, str(r.get("comment") or "")))
    vecs = semantic.embed(texts, timeout=120)
    if not vecs:
        return 0
    out = [{"zabbix_event_id": str(r["ev"]), "rated_at": str(r["rated_at"]), "alert_at": str(r["alert_at"]),
            "host": str(r.get("host") or ""), "alert_name": str(r.get("name") or "")[:500], "rating": int(r.get("rating") or 0),
            "comment": str(r.get("comment") or "")[:2000], "conclusion": concl, "model": semantic.model(), "vec": v}
           for (r, concl), v in zip(cases, vecs, strict=True)]
    ok, msg = ch_insert_portal("hydra.case_vectors", out)
    if not ok:
        print(f"[hydra-portal] semantic memory: vectors not saved: {msg}", flush=True)
        return 0
    print(f"[hydra-portal] semantic memory: {len(out)} rated case(s) remembered ({semantic.model()})", flush=True)
    return len(out)


def vector_loop() -> None:
    time.sleep(60)
    while True:
        try:
            while vectors_once() == 32:   # a backlog: keep going
                time.sleep(2)
        except Exception as exc:  # noqa: BLE001 — must never stop
            print(f"[hydra-portal] semantic memory failed: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(600)


def memory_context(cases: list[dict[str, Any]]) -> str:
    if not cases:
        return ""
    out = ["## Earlier similar cases (Hydra memory: analyses rated by engineers)",
           "Hints, not proof: use one only if today's evidence shows the same; say which one you used."]
    for c in cases:
        when = time.strftime("%Y-%m-%d", time.gmtime(c["at"])) if c["at"] else "?"
        where = f"{c['host']} (same host)" if c["same_host"] else c["host"]
        verdict = {5: "correct", 4: "mostly correct", 3: "partly correct", 2: "mostly WRONG", 1: "WRONG"}.get(c["rating"], "")
        how = "" if c.get("match") != "meaning" else f", a different alert with a similar meaning ({round(c['similarity'] * 100)} % similar): {c['name']}"
        out.append(f"- {when}, {where}, event {c['event']} — rated {c['rating']}/5 ({verdict}){how}")
        if c["rating"] <= 2:
            out.append(f"  That conclusion was wrong — do not repeat it without new evidence: {c['conclusion']}")
        else:
            out.append(f"  Conclusion then: {c['conclusion']}")
        if c["comment"]:
            out.append(f"  Engineer's note (what was really wrong / what fixed it): {c['comment'][:400]}")
    return "\n".join(out)


def memory_for(event: str, host: str, alert_name: str) -> str:
    try:
        cases = similar_cases(event, host, alert_name)
    except Exception as exc:  # noqa: BLE001 — memory must never break an analysis
        print(f"[hydra-portal] memory failed: {type(exc).__name__}: {exc}", flush=True)
        return ""
    if cases:
        print(f"[hydra-portal] memory: {len(cases)} earlier case(s) for event {event or '?'} ({host}): " +
              ", ".join(f"{c['event']} {c['rating']}/5" + (f" ~{round(c['similarity'] * 100)}%" if c.get("match") == "meaning" else "")
                        for c in cases), flush=True)
    return memory_context(cases)


# -----------------------------------------------------------------------------
# Skill editor (Settings → Skills) and deterministic skill choice.
# Facts about the alert (Zabbix host groups, templates, tags, alert name; inventory kind,
# role, OS) are matched against the rules of each skill; matching skills are named in
# the AI question ("Skills for this alert"), the model still decides with the evidence.
# -----------------------------------------------------------------------------
_FACTS_CACHE: dict[str, tuple[float, dict[str, list[str]]]] = {}
_FACTS_LOCK = threading.Lock()


def _zbx_host_facts(hostid: str) -> dict[str, list[str]]:
    with _FACTS_LOCK:
        hit = _FACTS_CACHE.get(hostid)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
    res = zbx_api("host.get", {"hostids": [hostid], "output": ["host", "name"],
                               "selectHostGroups": ["name"], "selectParentTemplates": ["name"],
                               "selectTags": ["tag", "value"], "selectInventory": ["os", "type"]})
    facts: dict[str, list[str]] = {"zabbix_groups": [], "zabbix_templates": [], "zabbix_tags": [], "os_words": []}
    if res:
        h = res[0]
        facts["zabbix_groups"] = [g.get("name", "") for g in h.get("hostgroups") or []]
        facts["zabbix_templates"] = [t.get("name", "") for t in h.get("parentTemplates") or []]
        for t in h.get("tags") or []:
            facts["zabbix_tags"] += [t.get("tag", ""), f"{t.get('tag', '')}:{t.get('value', '')}"]
        inv = h.get("inventory") if isinstance(h.get("inventory"), dict) else {}
        facts["os_words"] = [v for v in (inv.get("os"), inv.get("type")) if v]
    with _FACTS_LOCK:
        if len(_FACTS_CACHE) > 2000:
            _FACTS_CACHE.clear()
        _FACTS_CACHE[hostid] = (time.time(), facts)
    return facts


def alert_facts(host: str, ip: str, event: str = "", alert_name: str = "") -> dict[str, list[str]]:
    """Everything the skill rules can match on. Never raises: missing data = fewer facts."""
    facts: dict[str, list[str]] = {k: [] for k in skills_store.RULE_FIELDS}
    if alert_name:
        facts["alert_words"].append(alert_name)
    notes: list[str] = []
    try:
        hostid = ""
        if event.isdigit():
            ev = zbx_api("event.get", {"eventids": [event], "output": ["name"], "selectTags": ["tag", "value"],
                                       "selectHosts": ["hostid", "host"]})
            if ev:
                e = ev[0]
                if e.get("name") and e["name"] not in facts["alert_words"]:
                    facts["alert_words"].append(e["name"])
                for t in e.get("tags") or []:
                    facts["zabbix_tags"] += [t.get("tag", ""), f"{t.get('tag', '')}:{t.get('value', '')}"]
                hostid = str((e.get("hosts") or [{}])[0].get("hostid") or "")
        if not hostid and host:
            hs = zbx_api("host.get", {"output": ["hostid"], "filter": {"host": [host]}}) or \
                zbx_api("host.get", {"output": ["hostid"], "filter": {"name": [host]}})
            hostid = str(hs[0]["hostid"]) if hs else ""
        if hostid:
            for k, v in _zbx_host_facts(hostid).items():
                facts[k] = facts.get(k, []) + v
        else:
            notes.append("host not found in Zabbix")
    except Exception as exc:  # noqa: BLE001 — Zabbix down must not stop the analysis
        notes.append(f"Zabbix: {type(exc).__name__}")
    rec = inventory_index().find(host, ip) if (host or ip) else None
    if rec:
        facts["inventory_kind"] = [rec.get("kind", "")]
        facts["inventory_role"] = [rec["role"]] if rec.get("role") else []
        if rec.get("os"):
            facts["os_words"].append(rec["os"])
    facts["_notes"] = notes
    return facts


def skill_hint(facts: dict[str, list[str]], forced: str = "") -> tuple[str, list[dict[str, Any]]]:
    """→ (text for the AI question, [{name, reasons}] for the editor test)."""
    try:
        matches = SKILLS.matching(facts)
    except OSError:
        matches = []
    found = [{"name": n, "reasons": r} for n, r in matches]
    lines = []
    if forced:
        lines.append(f"- `{skills_store.holmes_name(forced)}` — chosen by an engineer for this test: use THIS skill")
    for m in found:
        if m["name"] != forced:
            lines.append(f"- `{skills_store.holmes_name(m['name'])}` — matches {', '.join(m['reasons'][:3])}")
    if not lines:
        return "", found
    return ("## Skills for this alert (Hydra rules)\n" + "\n".join(lines) +
            "\nLoad these first (fetch_skill) and follow their checklist; if the evidence points elsewhere, say so."), found


def skills_loop() -> None:
    """Keep runtime/skills/active in step with the standard skills (hydra update) and the editor."""
    while True:
        try:
            if SKILLS.writable() and SKILLS.sync_active():
                print("[hydra-portal] skills: active folder updated", flush=True)
        except OSError as exc:
            print(f"[hydra-portal] skills: cannot update the active folder: {exc}", flush=True)
        time.sleep(60)


def skills_admin_view() -> dict[str, Any]:
    incidents = [{"id": str(i.get("event_id") or i.get("id") or ""), "name": i.get("name", ""), "host": i.get("host", "")}
                 for i in (snapshot().get("incidents") or [])][:40]
    return {"writable": SKILLS.writable(), "skills": SKILLS.list(), "rule_fields": skills_store.RULE_FIELDS,
            "incidents": [i for i in incidents if i["id"]], "template": SKILLS.template()}


def skills_admin_post(body: dict[str, Any], who: str) -> tuple[int, dict[str, Any]]:
    action = str(body.get("action") or "")
    name = str(body.get("name") or "").strip()
    if action not in ("test",) and not SKILLS.writable():
        return 503, {"error": "runtime/skills is not writable — run hydra update"}
    try:
        if action in ("save", "new"):
            msg = SKILLS.save(name, str(body.get("description") or ""), str(body.get("body") or ""),
                              body.get("rules") or {}, who, new=action == "new")
        elif action in ("enable", "disable"):
            msg = SKILLS.set_enabled(name, action == "enable", who)
        elif action == "delete":
            msg = SKILLS.delete(name, who)
        elif action == "restore":
            msg = SKILLS.restore(name, str(body.get("version") or ""), who)
        elif action == "test":
            event = str(body.get("event") or "").strip()
            d = incident_details(event) if event.isdigit() else None
            if d is None:
                return 404, {"error": f"event {event or '?'} is not in Hydra — pick one from the list"}
            facts = alert_facts(d["host"], d["ip"], event, d["name"])
            _txt, found = skill_hint(facts)
            me = SKILLS.get(name) if name else {"rules": {}}
            mine = skills_store.match_rules(me.get("rules") or {}, facts)
            shown = {k: v[:12] for k, v in facts.items() if v and not k.startswith("_")}
            res: dict[str, Any] = {"ok": True, "facts": shown, "notes": facts.get("_notes", []), "matches": found,
                                   "this_skill": mine, "event": event, "host": d["host"], "alert": d["name"]}
            if body.get("run"):
                r = reanalyze(event, who, skill=name)
                res["msg"] = r["msg"]
                res["ok"] = r["ok"]
            else:
                res["msg"] = (f"{name}: rules match ({'; '.join(mine)})" if mine else
                              f"{name}: rules do not match this alert" if (me.get("rules") or {}) else
                              f"{name} has no rules — the AI picks it only by its description")
            print(f"[hydra-portal] skill test {name} on event {event} by {who}: {res['msg']}", flush=True)
            return 200, res
        else:
            return 400, {"error": "unknown action"}
    except skills_store.SkillError as exc:
        return 400, {"error": str(exc)}
    except OSError as exc:
        return 503, {"error": f"cannot write runtime/skills: {exc}"}
    print(f"[hydra-portal] skills: {action} {name} by {who}", flush=True)
    return 200, {"ok": True, "msg": msg}


# -----------------------------------------------------------------------------
# LOGS tab and the incident search (read-only, hydra_ro; typed text only as query parameters)
# -----------------------------------------------------------------------------
LOG_COLS = ("toUnixTimestamp64Milli(timestamp) AS ts, host, source_ip, app, severity, severity_name, "
            "substring(message, 1, 4000) AS message")


def _qs(path: str) -> dict[str, str]:
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).items() if v}


# One "record" (kind of log line) = the message with the changing parts replaced:
# IP addresses, long hex/ids and standalone numbers -> placeholders. 1,000 identical lines = 1 record.
LOG_PATTERN = (r"concat(app, ': ', trim(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll("
               r"substring(message, 1, 300), '\\b\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?\\b', '‹ip›'), "
               r"'\\b(0x)?[0-9a-fA-F]*\\d[0-9a-fA-F]{7,}\\b', '‹id›'), '\\b\\d+\\b', '‹n›'), '\\s+', ' ')))")
_LOG_HOSTS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}


def logs_hosts() -> tuple[int, dict[str, Any]]:
    """LOGS tab: one entry per machine — records (kinds), lines, errors, warnings in the last hour; silent ones."""
    if _LOG_HOSTS_CACHE["data"] is not None and time.time() - _LOG_HOSTS_CACHE["at"] < 15:
        return 200, _LOG_HOSTS_CACHE["data"]
    hour = _ch_query(f"""SELECT host AS h, count() AS lines, countIf(severity <= 3) AS err, countIf(severity = 4) AS warn,
        uniqExact({LOG_PATTERN}) AS kinds, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
        FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR GROUP BY h LIMIT 5000 FORMAT JSON""")
    if hour is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    day = _ch_query("""SELECT host AS h, any(source_ip) AS ip, toUnixTimestamp(max(minute)) AS last_min
        FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY h LIMIT 5000 FORMAT JSON""") or []
    # per machine the record to look at first: errors before warnings, then the most frequent; how many, first and last time
    tops = _ch_query(f"""SELECT h, t.1 AS rec, t.2 AS n, t.3 AS sev, t.4 AS first_ts, t.5 AS last_ts
        FROM (SELECT h, argMax((pat, n, sev, f, l), (sev <= 3, n)) AS t
              FROM (SELECT host AS h, {LOG_PATTERN} AS pat, count() AS n, min(severity) AS sev,
                           toUnixTimestamp(min(timestamp)) AS f, toUnixTimestamp(max(timestamp)) AS l
                    FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR AND severity <= 4
                    GROUP BY h, pat)
              GROUP BY h LIMIT 5000)
        FORMAT JSON""") or []
    silent_s = int(ENV("SILENT_LOG_MINUTES", "60") or 60) * 60
    now_ms = int(time.time() * 1000)
    hosts: dict[str, dict[str, Any]] = {}
    for r in day:
        hosts[r["h"]] = {"host": r["h"], "ip": r["ip"], "lines": 0, "err": 0, "warn": 0, "kinds": 0, "top": None,
                         "last_ts": int(r["last_min"]) * 1000}
    for r in hour:
        e = hosts.setdefault(r["h"], {"host": r["h"], "ip": "", "top": None})  # not in log_sources yet
        e.update(lines=int(r["lines"]), err=int(r["err"]), warn=int(r["warn"]), kinds=int(r["kinds"]),
                 last_ts=int(r["last_ts"]))
    for r in tops:
        if r["h"] in hosts:
            hosts[r["h"]]["top"] = {"record": str(r["rec"])[:300], "n": int(r["n"]), "severity": int(r["sev"]),
                                    "first_ts": int(r["first_ts"]), "last_ts": int(r["last_ts"])}
    unusual: dict[str, int] = {}
    first: dict[str, dict[str, Any]] = {}
    for f in anomaly_findings():
        unusual[f["host"]] = unusual.get(f["host"], 0) + 1
        first.setdefault(f["host"], f)
    for e in hosts.values():
        e["unusual"] = unusual.get(e["host"], 0)
        if e["host"] in first:  # the detector's most serious finding on this machine
            f = first[e["host"]]
            e["finding"] = {"kind": f.get("kind", ""), "template": str(f.get("template", ""))[:300],
                            "severity": int(f.get("severity", 7)), "recent": int(f.get("recent", 0)),
                            "per_hour_now": f.get("per_hour_now", 0), "per_hour_usual": f.get("per_hour_usual", 0),
                            "first_ts": int(f.get("first_ts") or 0), "days": f.get("days", 7)}
        e["silent"] = now_ms - e["last_ts"] > silent_s * 1000
        e["state"] = "silent" if e["silent"] else "err" if e["err"] else "warn" if e["warn"] else "ok"
    data = {"hosts": sorted(hosts.values(), key=lambda x: x["host"]), "silent_minutes": silent_s // 60}
    _LOG_HOSTS_CACHE.update(at=time.time(), data=data)
    return 200, data


def logs_host(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Quick summary of one machine (no AI): totals and the top records, problems first."""
    host = (q.get("host") or "").strip()[:255]
    if not host:
        return 400, {"error": "host is required"}
    for window in ("1 HOUR", "1 DAY"):
        tot = _ch_query(f"""SELECT count() AS lines, countIf(severity <= 3) AS err, countIf(severity = 4) AS warn,
            uniqExact({LOG_PATTERN}) AS kinds, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
            FROM hydra.logs WHERE host = {{host:String}} AND timestamp > now() - INTERVAL {window} FORMAT JSON""", {"host": host})
        if tot is None:
            return 503, {"error": "ClickHouse is not available (hydra.logs)"}
        if tot and int(tot[0]["lines"]):
            break
    t = tot[0] if tot else {"lines": 0, "err": 0, "warn": 0, "kinds": 0, "last_ts": 0}
    rows = _ch_query(f"""SELECT {LOG_PATTERN} AS rec, count() AS n, min(severity) AS sev,
        toUnixTimestamp64Milli(max(timestamp)) AS last_ts, any(substring(message, 1, 300)) AS sample
        FROM hydra.logs WHERE host = {{host:String}} AND timestamp > now() - INTERVAL {window}
        GROUP BY rec ORDER BY sev, n DESC LIMIT 400 FORMAT JSON""", {"host": host}) or []
    top = merge_records(rows)
    unusual = [{k: f[k] for k in ("kind", "template", "severity_name", "recent", "per_hour_now", "per_hour_usual",
                                  "variants", "days")} for f in anomaly_findings() if f["host"] == host]
    return 200, {"host": host, "window": window.lower(), "lines": int(t["lines"]), "err": int(t["err"]),
                 "warn": int(t["warn"]), "kinds": int(t["kinds"]),
                 "last_ts": int(t["last_ts"] or 0), "top": top[:12], "unusual": unusual}


def merge_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drain3: records that differ only in a word (disk sda0/sda1, user, interface) become one record."""
    miner = log_anomaly._drain()
    groups: dict[int, dict[str, Any]] = {}
    for r in rows:
        cluster, _ = miner.add_log_message(str(r["rec"]))
        g = groups.setdefault(cluster.cluster_id, {"cluster": cluster, "n": 0, "severity": 7, "last_ts": 0,
                                                   "sample": r["sample"], "variants": 0})
        g["n"] += int(r["n"])
        g["variants"] += 1
        g["severity"] = min(g["severity"], int(r["sev"]))
        g["last_ts"] = max(g["last_ts"], int(r["last_ts"]))
    out = [{"record": g["cluster"].get_template(), "n": g["n"], "severity": g["severity"], "last_ts": g["last_ts"],
            "sample": g["sample"], "variants": g["variants"]} for g in groups.values()]
    return sorted(out, key=lambda x: (x["severity"], -x["n"]))


def logs_list(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Newest logs; filters: text (90 days), host, lowest severity, since (ms, for the live view)."""
    where, params = [], {}
    text = (q.get("q") or "").strip()[:200]
    since = q.get("since", "")
    if text:
        where.append("timestamp > now() - INTERVAL 90 DAY")
        where.append("positionCaseInsensitiveUTF8(concat(host, ' ', app, ' ', source_ip, ' ', message), {q:String}) > 0")
        params["q"] = text
    else:
        where.append("timestamp > now() - INTERVAL 1 DAY")
    if since.isdigit():
        where.append("timestamp > fromUnixTimestamp64Milli({since:Int64})")
        params["since"] = since
    if q.get("host"):
        where.append("host = {host:String}")
        params["host"] = q["host"][:255]
    sev = q.get("sev", "")
    if sev.isdigit() and int(sev) <= 7:
        where.append("severity <= {sev:UInt8}")
        params["sev"] = sev
    try:
        limit = max(1, min(500, int(q.get("limit") or 200)))
    except ValueError:
        limit = 200
    rows = _ch_query(f"SELECT {LOG_COLS} FROM hydra.logs WHERE {' AND '.join(where)} "
                     f"ORDER BY timestamp DESC LIMIT {limit} FORMAT JSON", params)
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    for r in rows:
        r["ts"] = int(r["ts"])
        r["severity"] = int(r["severity"])
    return 200, {"logs": rows, "searched_days": 90 if text else 1}


def logs_sources() -> tuple[int, dict[str, Any]]:
    """Who sends logs: last message (exact, last hour) and messages per minute (log_sources)."""
    rates = _ch_query("""SELECT host, any(source_ip) AS ip, toUnixTimestamp(max(minute)) AS last_min,
        sumIf(events, minute >= now() - INTERVAL 5 MINUTE) AS last5, sum(events) AS day
        FROM hydra.log_sources WHERE minute > now() - INTERVAL 1 DAY GROUP BY host ORDER BY last_min DESC LIMIT 300 FORMAT JSON""")
    if rates is None:
        return 503, {"error": "ClickHouse is not available (hydra.log_sources)"}
    exact = _ch_query("""SELECT host, toUnixTimestamp64Milli(max(timestamp)) AS last_ts
        FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR GROUP BY host FORMAT JSON""") or []
    last = {r["host"]: int(r["last_ts"]) for r in exact}
    out = [{"host": r["host"], "ip": r["ip"], "per_min": round(int(r["last5"]) / 5, 1), "day": int(r["day"]),
            "last_ts": last.get(r["host"]) or int(r["last_min"]) * 1000} for r in rates]
    out.sort(key=lambda x: -x["last_ts"])
    return 200, {"sources": out}


def logs_context(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The same host, 5 minutes before and after one log line."""
    ts, host = q.get("ts", ""), (q.get("host") or "")[:255]
    if not ts.isdigit() or not host:
        return 400, {"error": "host and ts are required"}
    rows = _ch_query(f"""SELECT {LOG_COLS} FROM hydra.logs WHERE host = {{host:String}}
        AND timestamp BETWEEN fromUnixTimestamp64Milli({{ts:Int64}}) - INTERVAL 5 MINUTE
                          AND fromUnixTimestamp64Milli({{ts:Int64}}) + INTERVAL 5 MINUTE
        ORDER BY timestamp LIMIT 300 FORMAT JSON""", {"host": host, "ts": ts})
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.logs)"}
    for r in rows:
        r["ts"] = int(r["ts"])
        r["severity"] = int(r["severity"])
    return 200, {"logs": rows}


def incidents_search(q: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Open, resolved and closed incidents of the last 90 days (hydra.alert_events) + whether an AI report exists."""
    text = (q.get("q") or "").strip()[:200]
    if len(text) < 2:
        return 400, {"error": "type at least 2 characters"}
    k = "(received_at, event_time)"
    # aliases differ from the column names (an alias equal to a column would turn WHERE into an aggregate)
    rows = _ch_query(f"""SELECT zabbix_event_id AS ev, argMax(alert_name, {k}) AS nm, argMax(host, {k}) AS hst,
        argMax(host_ip, {k}) AS ipa, argMax(zabbix_severity, {k}) AS zsev, argMax(severity, {k}) AS ksev,
        argMax(status, {k}) AS st, toUnixTimestamp(min(event_time)) AS started,
        toUnixTimestamp(max(event_time)) AS last
        FROM hydra.alert_events
        WHERE received_at > now() - INTERVAL 90 DAY AND match(zabbix_event_id, '^[0-9]+$')
          AND (positionCaseInsensitiveUTF8(alert_name, {{q:String}}) > 0 OR positionCaseInsensitiveUTF8(host, {{q:String}}) > 0
               OR zabbix_event_id = {{q:String}} OR host_ip = {{q:String}})
        GROUP BY zabbix_event_id ORDER BY last DESC LIMIT 100 FORMAT JSON""", {"q": text})
    if rows is None:
        return 503, {"error": "ClickHouse is not available (hydra.alert_events)"}
    rows = [{"id": r["ev"], "name": r["nm"], "host": r["hst"], "ip": r["ipa"], "zsev": r["zsev"], "ksev": r["ksev"],
             "status": r["st"], "started": r["started"], "last": r["last"]} for r in rows]
    ids = [r["id"] for r in rows if str(r["id"]).isdigit()]
    reports: dict[str, int] = {}
    if ids:
        rep_rows = _ch_query(f"""SELECT zabbix_event_id AS id, toUnixTimestamp(max(created_at)) AS at FROM hydra.ai_reports
            WHERE zabbix_event_id IN ({','.join(repr(i) for i in ids)}) GROUP BY zabbix_event_id FORMAT JSON""") or []
        reports = {r["id"]: int(r["at"]) for r in rep_rows}
    open_ids = {str(i.get("id")) for i in snapshot().get("incidents") or []}
    sev_map = {"critical": "disaster", "high": "high", "warning": "warning", "info": "information", "low": "information"}
    out = []
    for r in rows:
        zsev = (r.get("zsev") or "").strip().lower() or sev_map.get((r.get("ksev") or "").lower(), "information")
        state = "open" if r["id"] in open_ids else ("resolved" if r["status"] in ("resolved", "ok") else
                                                    "closed" if r["status"] in ("suppressed", "acknowledged", "dismissed") else r["status"])
        out.append({"id": r["id"], "name": r["name"], "host": r["host"], "ip": r["ip"], "severity": zsev,
                    "state": state, "started": int(r["started"]), "last": int(r["last"]),
                    "report_at": reports.get(r["id"], 0)})
    return 200, {"results": out}


def incident_report(event: str) -> tuple[int, dict[str, Any]]:
    if not event.isdigit():
        return 400, {"error": "event id is a number"}
    rows = _ch_query("""SELECT argMax(ai_analysis, created_at) AS analysis, toUnixTimestamp(max(created_at)) AS at
        FROM hydra.ai_reports WHERE zabbix_event_id = {id:String} FORMAT JSON""", {"id": event})
    if rows is None:
        return 503, {"error": "ClickHouse is not available"}
    r = rows[0] if rows else {}
    return 200, {"analysis": r.get("analysis", ""), "at": int(r.get("at") or 0)}


ADMIN_PATHS = {"/settings", "/settings.html", "/api/settings", "/api/users",
               "/downloads/zabbix-hydra-keep.yaml", "/api/inventory", "/api/inventory/template.csv"}   # super admins only (Authelia checks it too)

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    # The portal app (Svelte; source: ui/, built with: cd ui && npm ci && npm run build). Settings,
    # demo data and all tabs are in it; the data itself comes only from the /api/ routes (roles checked there).
    "/ui/hydra-ui.js": ("ui/hydra-ui.js", "text/javascript; charset=utf-8"),
    "/ui/hydra-ui.css": ("ui/hydra-ui.css", "text/css; charset=utf-8"),
}

SECURITY_HEADERS = {
    # Strict CSP: own files only, no inline scripts and no external resources
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                "connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "HydraPortal"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter log: errors only
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _path(self) -> str:
        """Request path exactly as Authelia sees it: urlsplit keeps ';…' in the path
        (urlparse would cut it off and open a way around the access rules), and
        '//x' is not treated as a host name."""
        raw = self.path or ""
        if not raw.startswith("/") or raw.startswith("//"):
            return ""
        return urllib.parse.urlsplit(raw).path

    def do_GET(self) -> None:  # noqa: N802
        path = self._path()
        if (path in ADMIN_PATHS or path.startswith("/api/settings/")) and not is_superadmin(self.headers):
            self._json(403, {"error": "super admins only"})
            return
        if path in ("/settings", "/settings.html"):   # /settings opens the SETTINGS tab
            self.send_response(302)
            self.send_header("Location", "/#settings")
            self.send_header("Content-Length", "0")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            return
        if path == "/api/settings/skills":
            self._json(200, skills_admin_view())
            return
        if path == "/api/settings/anomaly":
            self._json(200, anomaly_admin_view())
            return
        if path in ("/api/settings/skill", "/api/settings/skill/versions", "/api/settings/skill/version"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            name, vid = (q.get("name") or [""])[0], (q.get("id") or [""])[0]
            try:
                if path == "/api/settings/skill":
                    self._json(200, SKILLS.get(name) if name else {"name": "", "description": "", "rules": {},
                                                                 "body": SKILLS.template(), "origin": "new"})
                elif path.endswith("/versions"):
                    self._json(200, {"versions": SKILLS.version_list(name)})
                else:
                    self._json(200, SKILLS.version_get(name, vid))
            except skills_store.SkillError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/users":
            try:
                self._json(200, users_list((self.headers.get("Remote-User") or "").strip()))
            except (OSError, RuntimeError) as exc:
                self._json(503, {"error": f"cannot read the users file: {exc}"})
            return
        if path == "/healthz":
            self._send(200, b"ok\n", "text/plain")
            return
        if path == "/internal/ai":
            self._internal_ai(stop=False)
            return
        if path in ("/api/logs", "/api/logs/sources", "/api/logs/context", "/api/incidents/search", "/api/incident/report",
                    "/api/logs/hosts", "/api/logs/host"):
            q = _qs(self.path)
            code, res = (logs_hosts() if path == "/api/logs/hosts" else logs_host(q) if path == "/api/logs/host"
                         else logs_list(q) if path == "/api/logs" else logs_sources() if path == "/api/logs/sources"
                         else logs_context(q) if path == "/api/logs/context" else incidents_search(q)
                         if path == "/api/incidents/search" else incident_report((q.get("id") or "").strip()))
            self._json(code, res)
            return
        if path == "/api/incident":
            event = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("id") or [""])[0].strip()
            info = incident_info(event) if event.isdigit() else None
            if info is None:
                self._json(404, {"error": f"event {event or '?'} is not in Hydra"})
            else:
                self._json(200, info)
            return
        if path == "/api/incident/memory":
            # Earlier rated cases of the same kind of alert (the incident card shows them; no AI)
            event = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("id") or [""])[0].strip()
            with _LOCK:
                known = next((i for i in snapshot().get("incidents") or [] if i.get("id") == event), None)
            if known is None or not event.isdigit():
                self._json(404, {"error": "unknown incident"})
                return
            self._json(200, {"on": memory_on(), "semantic": semantic.status(),
                             "cases": similar_cases(event, str(known.get("host") or ""), str(known.get("name") or ""))})
            return
        if path == "/api/settings":
            self._json(200, settings_view(True))
            return
        if path == "/api/inventory":
            self._json(200, inventory_summary())
            return
        if path == "/api/inventory/template.csv":
            body = inv_mod.TEMPLATE_CSV.encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="hydra_inventory_template.csv"')
            self.send_header("Content-Length", str(len(body)))
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        if path == "/downloads/zabbix-hydra-keep.yaml":
            try:
                body = zabbix_mediatype_yaml().encode("utf-8")
            except OSError:
                self._send(404, b"webhook script not found\n", "text/plain")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-yaml; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="zabbix_mediatype_hydra_keep.yaml"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        if path == "/api/skills":
            self._json(200, {"skills": list_skills()})
            return
        if path == "/api/status":
            with _LOCK:
                snap = dict(snapshot())
            snap["age_s"] = max(0, int(time.time()) - int(snap.get("generated_at", 0)))
            snap["holmes_queue"] = ask_queue_state()
            snap["incidents"] = with_inventory(with_ai_state(snap.get("incidents") or []))
            snap["is_admin"] = is_admin(self.headers)
            snap["is_superadmin"] = is_superadmin(self.headers)
            snap["user"] = (self.headers.get("Remote-User") or "").strip()[:64]
            snap["local_accounts"] = users_local()
            self._send(200, json.dumps(snap, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            try:
                with open(os.path.join(STATIC_DIR, name), "rb") as handle:
                    body = handle.read()
            except OSError:
                self._send(404, b"not found\n", "text/plain")
                return
            self._send(200, body, ctype, cache="no-cache")
            return
        self._send(404, b"not found\n", "text/plain")

    def _json(self, code: int, obj: dict[str, Any]) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _same_origin(self) -> bool:
        """CSRF protection: POST only from the portal's own page."""
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
        origin = self.headers.get("Origin") or ""
        if not origin:
            referer = self.headers.get("Referer") or ""
            origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(referer)) if referer else ""
        return bool(host) and urllib.parse.urlparse(origin).netloc == host

    def _read_ask(self) -> tuple[str, list[Any] | None, str] | None:
        """Shared checks for /api/ask/stream; None = the answer was already sent."""
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return None
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._json(415, {"error": "application/json expected"})
            return None
        body = self._read_json(ASK_MAX_BODY)
        if body is None:
            return None
        question = str(body.get("ask") or "").strip()
        history = body.get("history")
        mode = str(body.get("mode") or "")
        if mode not in ("fast", "deep"):
            mode = ""
        if not question or len(question) > ASK_MAX_CHARS:
            self._json(400, {"error": f"the question must have 1–{ASK_MAX_CHARS} characters"})
            return None
        if history is not None and not isinstance(history, list):
            history = None
        return question, history, mode

    def do_POST(self) -> None:  # noqa: N802
        path = self._path()
        if path == "/api/ask/stream":
            self._ask_stream()
            return
        if path == "/api/rating":
            self._rating()
            return
        if path == "/internal/ask":
            self._internal_ask()
            return
        if path == "/internal/ai/stop":
            self._internal_ai(stop=True)
            return
        if path == "/internal/zabbix/sync":
            if self._api_key_ok():
                self._json(200, zabbix_sync("cli"))
            return
        if path in ("/api/users", "/api/me/password"):
            self._users_post(path)
            return
        if path in ("/api/inventory/upload", "/api/inventory/remove"):
            self._inventory_post(path)
            return
        if path == "/api/settings/anomaly":
            if not self._same_origin():
                self._json(403, {"error": "request is not from the Hydra portal"})
                return
            if not is_superadmin(self.headers):
                self._json(403, {"error": "super admins only"})
                return
            body = self._read_json(64 * 1024)
            if body is not None:
                code, res = anomaly_admin_post(body, (self.headers.get("Remote-User") or "").strip()[:64] or "unknown")
                self._json(code, res)
            return
        if path == "/api/settings/skills":
            if not self._same_origin():
                self._json(403, {"error": "request is not from the Hydra portal"})
                return
            if not is_superadmin(self.headers):
                self._json(403, {"error": "super admins only"})
                return
            body = self._read_json(256 * 1024)
            if body is not None:
                code, res = skills_admin_post(body, (self.headers.get("Remote-User") or "").strip()[:64] or "unknown")
                self._json(code, res)
            return
        if path in ("/api/ai/reanalyze", "/api/ai/stop", "/api/incident/dismiss"):
            self._incident_action(path)
            return
        if path == "/api/zabbix/sync":
            if not self._same_origin():
                self._json(403, {"error": "request is not from the Hydra portal"})
                return
            who = (self.headers.get("Remote-User") or "").strip() or "portal"
            self._json(200, zabbix_sync(f"button ({who[:40]})"))
            return
        self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")

    def _read_json(self, max_bytes: int) -> dict[str, Any] | None:
        """Body as a JSON object; None = an error answer was already sent."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > max_bytes:
            self._json(413, {"error": "request is empty or too large"})
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self._json(400, {"error": "invalid JSON"})
            return None
        return body

    def _internal_ask(self) -> None:
        """Keep workflow -> HolmesGPT (same queue as the chat). Needs the HolmesGPT API key."""
        key = read_secret("holmes_api_key")
        given = self.headers.get("X-API-Key") or ""
        if not key or not hmac.compare_digest(given.encode(), key.encode()):
            self._json(401, {"error": "API key required"})
            return
        body = self._read_json(ASK_MAX_BODY)
        if body is None:
            return
        dedup = str(body.pop("hydra_dedup", "") or "").strip().lower()[:255]
        kind = "test" if body.pop("hydra_kind", "") == "test" else "alert"
        event = str(body.pop("hydra_event", "") or "").strip()
        inv_host = str(body.pop("hydra_host", "") or "").strip()[:255] or dedup
        inv_ip = str(body.pop("hydra_ip", "") or "").strip()[:64]
        body.pop("stream", None)
        if not str(body.get("ask") or "").strip():
            self._json(400, {"error": "ask is required"})
            return
        if kind == "alert":
            # Pipeline stage "Inventory": where the host lives, neighbours with open alerts
            ctx = inventory_context(inv_host, inv_ip)
            if ctx:
                body["ask"] = str(body["ask"]).rstrip() + "\n\n" + ctx
                print(f"[hydra-portal] inventory: {inv_host or inv_ip}: "
                      f"{inventory_index().card_line(inv_host, inv_ip) or 'not in the inventory'}", flush=True)
            # Pipeline stage "Skills": rules from the skill editor (Zabbix groups/templates/tags, inventory)
            alert_name = str(body.pop("hydra_alert", "") or "")
            hint, found = skill_hint(alert_facts(inv_host, inv_ip, event, alert_name))
            if hint:
                body["ask"] = str(body["ask"]).rstrip() + "\n\n" + hint
                print(f"[hydra-portal] skills for {inv_host or event}: {', '.join(m['name'] for m in found)}", flush=True)
            # Pipeline stage "Memory": earlier rated analyses of the same kind of alert
            mem = memory_for(event, inv_host, alert_name)
            if mem:
                body["ask"] = str(body["ask"]).rstrip() + "\n\n" + mem
        if "behavior_controls" not in body and alert_behavior():
            body["behavior_controls"] = alert_behavior()
        ctl = new_ctl()
        sock = self.connection
        threading.Thread(target=watchdog, args=(ctl, lambda: socket_closed(sock)), name="alert-guard", daemon=True).start()
        code, result = ask_for_alert(body, dedup, ctl, kind, event if event.isdigit() else "")
        ctl["done"].set()
        try:
            self._json(code, result)
        except OSError:
            pass  # the caller already left

    def _inventory_post(self, path: str) -> None:
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        if not is_superadmin(self.headers):
            self._json(403, {"error": "super admins only"})
            return
        if path in ("/settings", "/settings.html"):   # /settings opens the SETTINGS tab
            self.send_response(302)
            self.send_header("Location", "/#settings")
            self.send_header("Content-Length", "0")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            return
        who = (self.headers.get("Remote-User") or "").strip()[:64] or "unknown"
        if path == "/api/inventory/remove":
            body = self._read_json(4096)
            if body is not None:
                code, res = inventory_remove(str(body.get("scope") or ""), who)
                self._json(code, res)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > INVENTORY_MAX_UPLOAD:
            self._json(413, {"error": f"the file is empty or larger than {INVENTORY_MAX_UPLOAD // (1024 * 1024)} MB"})
            return
        name = urllib.parse.unquote(self.headers.get("X-File-Name") or "inventory.xlsx")[:200]
        data = self.rfile.read(length)
        code, res = inventory_import(data, name, who)
        self._json(code, res)

    def _users_post(self, path: str) -> None:
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        body = self._read_json(8192)
        if body is None:
            return
        who = (self.headers.get("Remote-User") or "").strip()[:64]
        if path == "/api/users":
            if not is_superadmin(self.headers):
                self._json(403, {"error": "super admins only"})
                return
            code, res = users_action(body, who or "unknown")
        else:
            if not who:
                self._json(403, {"error": "not signed in"})
                return
            code, res = change_own_password(who.lower(), str(body.get("old") or ""), str(body.get("new") or ""))
        self._json(code, res)

    def _incident_action(self, path: str) -> None:
        """Buttons and chat commands on one incident. Dismiss: administrators only."""
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        body = self._read_json(8192)
        if body is None:
            return
        event = str(body.get("event") or "").strip()
        if not event.isdigit():
            self._json(400, {"error": "event (Zabbix event ID) is required"})
            return
        who = (self.headers.get("Remote-User") or "").strip()[:64] or "unknown"
        if path == "/api/ai/reanalyze":
            res = reanalyze(event, who)
            self._json(200 if res["ok"] else 409, res)
        elif path == "/api/ai/stop":
            res = stop_event(event, who)
            self._json(200 if res["ok"] else 404, res)
        else:
            if not is_admin(self.headers):
                self._json(403, {"error": "only administrators can dismiss incidents"})
                return
            reason = str(body.get("reason") or "dismissed").strip().lower()
            if reason not in DISMISS_REASONS:
                self._json(400, {"error": f"reason must be one of: {', '.join(DISMISS_REASONS)}"})
                return
            code, res = dismiss(event, who, reason, str(body.get("comment") or ""))
            self._json(code, res)

    def _api_key_ok(self) -> bool:
        """Internal calls (Keep, CLI): the HolmesGPT API key; sends 401 itself."""
        key = read_secret("holmes_api_key")
        given = self.headers.get("X-API-Key") or ""
        if not key or not hmac.compare_digest(given.encode(), key.encode()):
            self._json(401, {"error": "API key required"})
            return False
        return True

    def _internal_ai(self, stop: bool) -> None:
        """CLI (hydra ai / restart / update): list the AI investigations, or stop them all."""
        if not self._api_key_ok():
            return
        if not stop:
            self._json(200, {"investigations": ai_list(), "max_run_minutes": AI_MAX_RUN_S // 60})
            return
        body = self._read_json(8192)
        if body is None:
            return
        reason = str(body.get("reason") or "stopped by an administrator")[:120]
        self._json(200, {"stopped": ai_stop_all(reason)})

    def _rating(self) -> None:
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        body = self._read_json(8192)
        if body is None:
            return
        event_id = str(body.get("id") or "").strip()
        try:
            rating = int(body.get("rating"))
        except (TypeError, ValueError):
            rating = 0
        if not event_id or not 1 <= rating <= 5:
            self._json(400, {"error": "id and rating 1-5 are required"})
            return
        # Host and alert name come from the portal's own incident list, not from the browser
        with _LOCK:
            known = next((i for i in snapshot().get("incidents") or [] if i.get("id") == event_id), None)
        if known is None:
            self._json(404, {"error": "unknown incident (it may have been resolved) — reload the page"})
            return
        user = (self.headers.get("Remote-User") or "").strip()
        code, result = save_rating(event_id, rating, str(known.get("host") or ""), str(known.get("name") or ""),
                                   user, str(body.get("comment") or ""))
        self._json(code, result)

    def _ask_stream(self) -> None:
        """NDJSON: one JSON object per line (queue, tool_start, tool_end, thought, info, done, error)."""
        parsed = self._read_ask()
        if parsed is None:
            return
        question, history, mode = parsed
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        self.close_connection = True

        ctl = new_ctl()

        def emit(obj: dict[str, Any]) -> None:
            if ctl["gone"].is_set():
                raise ClientGone()
            try:
                with ctl["wlock"]:
                    self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
                    ctl["last"] = time.time()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                ctl["gone"].set()
                raise ClientGone() from exc

        def guard() -> None:
            """Every 15 s of silence sends a "tick"; if the user is gone, it stops HolmesGPT.
            Also stops an investigation that runs longer than AI_MAX_RUN_MINUTES."""
            while not ctl["done"].wait(1):
                if ctl.get("t_run") and time.time() - ctl["t_run"] > AI_MAX_RUN_S:
                    stop_ctl(ctl, f"time limit {AI_MAX_RUN_S // 60} min (AI_MAX_RUN_MINUTES)")
                if time.time() - ctl["last"] < 15:
                    continue
                try:
                    emit({"type": "tick"})
                except ClientGone:
                    if ctl["resp"] is not None:
                        _shutdown_resp(ctl["resp"])
                    return

        threading.Thread(target=guard, name="ask-guard", daemon=True).start()

        me = ask_register("chat", (self.headers.get("Remote-User") or "").strip(), ctl)
        got = False
        try:
            t_wait = time.time()
            while not _HOLMES_SLOTS.acquire(timeout=3):
                if ctl.get("stopped"):
                    emit({"type": "error", "error": f"Stopped while waiting: {ctl['stopped']}"})
                    return
                waited = int(time.time() - t_wait)
                if waited > ASK_QUEUE_MAX_S:
                    emit({"type": "error", "error": "HolmesGPT has been busy too long — try again later"})
                    return
                emit({"type": "queue", "waited_s": waited, **ask_queue_state()})
            got = True
            if ctl.get("stopped"):
                emit({"type": "error", "error": f"Stopped while waiting: {ctl['stopped']}"})
                return
            ask_running(me, ctl)
            emit({"type": "start", "slots": HOLMES_MAX_PARALLEL})
            ask_holmes_stream(question, history, mode, emit, ctl)
        except ClientGone:
            pass  # the user stopped; the connection to HolmesGPT is closed in ask_holmes_stream
        finally:
            ctl["done"].set()
            ask_finished(me)
            if got:
                _HOLMES_SLOTS.release()

    def _method_not_allowed(self) -> None:
        self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")

    do_PUT = do_DELETE = do_PATCH = _method_not_allowed  # noqa: N815


def main() -> None:
    threading.Thread(target=refresher, name="refresher", daemon=True).start()
    threading.Thread(target=sync_loop, name="zabbix-sync", daemon=True).start()
    threading.Thread(target=inventory_loop, name="inventory", daemon=True).start()
    threading.Thread(target=skills_loop, name="skills", daemon=True).start()
    threading.Thread(target=anomaly_loop, name="unusual-logs", daemon=True).start()
    threading.Thread(target=vector_loop, name="semantic-memory", daemon=True).start()
    httpd = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), Handler)
    httpd.daemon_threads = True
    print(f"[hydra-portal] listening on :{LISTEN_PORT}, refresh every {REFRESH_SECONDS}s, modules: {sorted(MODULES) or '—'}",
          flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
