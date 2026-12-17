#!/usr/bin/env python3
"""
Hydra AIOps — portal i read-only status API
===========================================

* Servira interaktivnu mapu sistema (static/index.html, app.css, app.js).
* /api/status vraća stanje svih komponenti i nekoliko živih brojki.
* Na svakih REFRESH_SECONDS sekundi proverava sve komponente u pozadini;
  zahtevi iz browsera uvek dobijaju poslednji keširani rezultat, pa broj
  otvorenih portala ne povećava opterećenje sistema.

Bezbednost
----------
* Samo GET zahtevi; nijedna provera ništa ne menja.
* ClickHouse se čita nalogom hydra_ro (readonly profil).
* Tajne se čitaju iz /run/secrets (Docker Secrets), nikad iz okruženja.
* Servis je dostupan samo preko Traefik-a, iza Authelia SSO-a.

Zavisnosti: samo Python standardna biblioteka (radi u python:3.13-alpine).
"""

from __future__ import annotations

import base64
import concurrent.futures
import glob
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# -----------------------------------------------------------------------------
# Podešavanja (iz okruženja kontejnera)
# -----------------------------------------------------------------------------
LISTEN_PORT = 8080
REFRESH_SECONDS = 10
PROBE_TIMEOUT = 4.0
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

ENV = os.environ.get
DOMAIN = ENV("HYDRA_DOMAIN", "hydra.local")
MODULES = {m.strip() for m in ENV("HYDRA_MODULES", "").split(",") if m.strip()}
K8S_ENABLED = ENV("K8S_ENABLED", "false").lower() == "true"
NETBOX_MODE = ENV("NETBOX_MODE", "local")
AI_MODE = ENV("AI_MODE", "external")          # external = AI server, local = kontejner
AI_ENGINE = ENV("AI_ENGINE", "vllm")          # vllm | ollama
OLLAMA_GPU = ENV("OLLAMA_GPU", "true").lower() == "true"
CLICKHOUSE_MODE = ENV("CLICKHOUSE_MODE", "external")


def _env_bool(name: str, default: bool = True) -> bool:
    return ENV(name, "true" if default else "false").lower() != "false"


def read_secret(name: str) -> str:
    """Čita Docker secret; prazan string ako ne postoji."""
    try:
        with open(f"/run/secrets/{name}", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


# -----------------------------------------------------------------------------
# TLS: sistemske CA + interne CA iz certs/trusted/ (AD, Zabbix, spoljni NetBox)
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
# Pomoćne funkcije za provere
# -----------------------------------------------------------------------------
def http_probe(url: str, *, ok_codes: tuple[int, ...] = (200,), method: str = "GET",
               data: bytes | None = None, headers: dict[str, str] | None = None,
               verify: bool = True) -> tuple[bool, int, float, bytes]:
    """Vraća (uspeh, http_kod, latencija_ms, telo)."""
    start = time.monotonic()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    ctx = SSL_VERIFY if verify else SSL_NOVERIFY
    try:
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT, context=ctx) as resp:
            body = resp.read(262144)
            code = resp.status
    except urllib.error.HTTPError as exc:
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
# Provere pojedinačnih komponenti (state: ok | warn | down | disabled)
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


# Opcioni spoljni SIEM (kopija logova iz Vector-a). Samo TCP provera dostupnosti.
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
# Brojke iz ClickHouse-a (jedan upit, nalog hydra_ro)
# -----------------------------------------------------------------------------
METRICS_SQL = """
SELECT
  -- received_at (vreme prijema), ne timestamp uređaja: sat na opremi ume da kasni/žuri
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


# Aktuelni incidenti: Zabbix događaji čije je poslednje stanje "firing" (poslednjih 7 dana),
# uz najnoviju HolmesGPT analizu za isti Zabbix event. Najozbiljniji i najnoviji prvi.
#
# Nivo se prikazuje Zabbix nazivom (disaster, high, average, warning, information,
# not classified). Keep spaja Average i Warning, pa se koristi kolona zabbix_severity
# (šalje je Hydra webhook); za starije zapise nivo se izvodi iz Keep nivoa.
_SEV_EXPR = """multiIf(
    lower(zs) IN ('disaster', 'high', 'average', 'warning', 'information', 'not classified'), lower(zs),
    ks = 'critical', 'disaster', ks = 'high', 'high', ks = 'warning', 'warning',
    ks = 'info', 'information', 'not classified')"""

_ACTIVE_SQL = """
  SELECT zabbix_event_id,
         argMax(alert_name, event_time)        AS alert_name,
         argMax(host, event_time)              AS host,
         argMax(host_ip, event_time)           AS host_ip,
         argMax(zabbix_trigger_id, event_time) AS trigger_id,
         argMax(environment, event_time)       AS environment,
         argMax(severity, event_time)          AS ks,
         {zs_col}                              AS zs,
         argMax(status, event_time)            AS last_status,
         minIf(event_time, status = 'firing')  AS started_at,
         max(event_time)                       AS last_seen,
         -- Ključ ponavljanja: isti Zabbix trigger (ili isti host + naziv alarma)
         if(trigger_id != '', trigger_id, concat(host, '|', alert_name)) AS rep_key
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 7 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
  HAVING last_status = 'firing'
"""

_INCIDENTS_SQL = """
SELECT
  e.zabbix_event_id                         AS id,
  e.alert_name                              AS name,
  e.host                                    AS host,
  e.host_ip                                 AS host_ip,
  e.trigger_id                              AS trigger_id,
  e.environment                             AS environment,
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
  -- Koliko puta se isti problem pojavio u poslednjih 30 dana (i kada, najviše 8)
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

# Rezerva: prethodni (jednostavniji) upit, ako prošireni ne uspe na nekoj verziji ClickHouse-a
_ACTIVE_SQL_BASIC = """
  SELECT zabbix_event_id,
         argMax(alert_name, event_time)        AS alert_name,
         argMax(host, event_time)              AS host,
         argMax(severity, event_time)          AS ks,
         {zs_col}                              AS zs,
         argMax(status, event_time)            AS last_status,
         minIf(event_time, status = 'firing')  AS started_at
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 7 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
  HAVING last_status = 'firing'
"""

_INCIDENTS_SQL_BASIC = """
SELECT
  e.zabbix_event_id                         AS id,
  e.alert_name                              AS name,
  e.host                                    AS host,
  {sev}                                     AS sev,
  toUnixTimestamp(e.started_at)             AS started_ts,
  substring(r.ai_analysis, 1, 6000)         AS ai_analysis,
  toUnixTimestamp(r.ai_created_at)          AS ai_ts
FROM ({active}) AS e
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


def _sql_variants(template: str, active_sql: str = "") -> list[str]:
    """Upit sa kolonom zabbix_severity, i rezervni bez nje (ClickHouse šema pre nadogradnje)."""
    out = []
    for zs_col in ("argMax(zabbix_severity, event_time)", "''"):
        active = (active_sql or _ACTIVE_SQL).format(zs_col=zs_col)
        out.append(template.format(active=active, sev=_SEV_EXPR.replace("zs", "e.zs").replace("ks", "e.ks")))
    return out


def _ch_rows(base: str, auth: str, template: str, active_sql: str = "") -> list[dict[str, Any]] | None:
    for sql in _sql_variants(template, active_sql):
        query = urllib.parse.urlencode({"query": sql})
        ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"})
        if ok:
            try:
                return json.loads(body)["data"]
            except (ValueError, KeyError):
                return None
    return None


# Utihnuli izvori logova: uređaj je redovno slao logove (bar 6 od poslednja 24 sata),
# a sada ćuti duže od praga. Podaci: hydra.log_sources (Vector, PRE filtera šuma).
# SILENT_LOG_MINUTES=0 isključuje proveru. Nova tabela ne postoji → tiho preskače.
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
    ok, _code, _ms, body = http_probe(f"{base}/?{query}", headers={"Authorization": f"Basic {auth}"})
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
    rows = _ch_rows(base, auth, _INCIDENTS_SQL)
    if rows is None:   # prošireni upit nije uspeo → osnovni prikaz (bez IP-a i ponavljanja)
        rows = _ch_rows(base, auth, _INCIDENTS_SQL_BASIC, _ACTIVE_SQL_BASIC)
    rows = rows or []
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
            "severity": str(r.get("sev", "not classified")),
            "started_ts": int(r.get("started_ts") or 0),
            "last_ts": int(r.get("last_ts") or 0),
            "occurrences": int(r.get("occurrences") or 1),
            "history": [int(t) for t in (r.get("history") or []) if str(t).isdigit()][:8],
            # Bez analize LEFT JOIN vraća prazan string i 1970 → tretiramo kao "nema"
            "ai_analysis": str(r.get("ai_analysis") or "") if ai_ts > 0 else "",
            "ai_ts": ai_ts if ai_ts > 0 else 0,
        })
    counts = {k: 0 for k in SEVERITIES}
    for r in _ch_rows(base, auth, _COUNTS_SQL, _ACTIVE_SQL_BASIC) or []:
        if r.get("sev") in counts:
            counts[r["sev"]] = int(r.get("n") or 0)
    # Utihnuli izvori logova idu na kraj liste, kao Warning
    silent = fetch_silent_sources(base, auth)
    out.extend(silent)
    counts["warning"] = counts.get("warning", 0) + len(silent)
    return out, counts


def probe_clickhouse() -> tuple[dict[str, Any], dict[str, Any], tuple[list[dict[str, Any]], dict[str, int]]]:
    host = ENV("CLICKHOUSE_HOST", "")
    port = ENV("CLICKHOUSE_HTTP_PORT", "8123")
    if not host:
        return result("disabled", "not configured"), {}, ([], {})
    base = f"http://{host}:{port}"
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
# Spisak komponenti — isti identifikatori koristi i app.js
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
            except Exception as exc:  # noqa: BLE001 — provera nikad ne sme da obori portal
                services[name] = result("down", f"check failed: {type(exc).__name__}")
        try:
            services["clickhouse"], metrics, (incidents, severity_counts) = ch_future.result()
        except Exception as exc:  # noqa: BLE001
            services["clickhouse"] = result("down", f"check failed: {type(exc).__name__}")

    # Komponente bez sopstvene provere — stanje izvedeno iz podataka
    logs_per_min = metrics.get("logs_per_min")
    if logs_per_min is None:
        services["devices"] = result("disabled", "no data (ClickHouse)")
    elif logs_per_min > 0:
        services["devices"] = result("ok", f"{logs_per_min} logs/min")
    else:
        services["devices"] = result("warn", "no syslog messages in the last minute")
    services["k8s"] = result("ok", "read-only access") if K8S_ENABLED else result("disabled", "not configured")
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
    }


# -----------------------------------------------------------------------------
# Pozadinsko osvežavanje
# -----------------------------------------------------------------------------
_SNAPSHOT: dict[str, Any] = {"overall": "unknown", "services": {}, "metrics": {}, "generated_at": 0}
_LOCK = threading.Lock()


def refresher() -> None:
    global _SNAPSHOT
    while True:
        try:
            snap = collect()
        except Exception as exc:  # noqa: BLE001
            snap = {"overall": "unknown", "error": type(exc).__name__, "services": {}, "metrics": {},
                    "generated_at": int(time.time())}
        with _LOCK:
            _SNAPSHOT = snap
        time.sleep(REFRESH_SECONDS)


# -----------------------------------------------------------------------------
# HTTP server
# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# HolmesGPT: pitanja iz portala (jedini deo portala koji prima podatke)
# -----------------------------------------------------------------------------
# HolmesGPT je i dalje STRIKTNO read-only (samo čita Zabbix, NetBox, ClickHouse, K8s).
# Zaštita: samo zahtevi sa sopstvene strane (Origin), ograničena veličina, najviše
# HOLMES_MAX_PARALLEL istovremenih pitanja; ispred svega je Authelia prijava.
HOLMES_URL = ENV("HOLMES_URL", "http://holmes:5050").rstrip("/")
HOLMES_TIMEOUT = 600            # najduža tišina između dva događaja (jedan korak modela na CPU-u)
ASK_MAX_CHARS = 4000
ASK_MAX_BODY = 2 * 1024 * 1024  # istorija razgovora (sa rezultatima alata) ume da bude velika
ASK_QUEUE_MAX_S = 900           # najduže čekanje u redu pre odustajanja
SKILLS_DIR = "/hydra/skills"


def _holmes_parallel() -> int:
    """Koliko pitanja iz portala sme istovremeno. Lokalni CPU model radi jedno po jedno
    (OLLAMA_NUM_PARALLEL), pa portal ostala pitanja drži u redu i to jasno prikazuje."""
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
_ASK_ACTIVE: dict[int, float] = {}    # id pitanja → početak (samo trajanje, bez sadržaja)
_ASK_WAITING: dict[int, float] = {}
_ASK_SEQ = [0]


def _holmes_api_key() -> str:
    try:
        with open("/run/secrets/holmes_api_key", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _holmes_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = _holmes_api_key()
    if key:
        headers["X-API-Key"] = key
    return headers


def ask_queue_state() -> dict[str, Any]:
    now = time.time()
    with _ASK_LOCK:
        active = list(_ASK_ACTIVE.values())
        waiting = len(_ASK_WAITING)
    return {"slots": HOLMES_MAX_PARALLEL, "active": len(active), "waiting": waiting,
            "oldest_s": int(now - min(active)) if active else 0}


def behavior_for(mode: str) -> dict[str, bool] | None:
    """Brzo = bez faze planiranja (TodoWrite); Detaljno = sa planiranjem."""
    if mode == "fast":
        return {"todowrite_instructions": False, "todowrite_reminder": False}
    if mode == "deep":
        return {"todowrite_instructions": True, "todowrite_reminder": True}
    return None


def list_skills() -> list[dict[str, str]]:
    """Skill-ovi iz config/holmes/skills/<ime>/SKILL.md (zaglavlje: name, description)."""
    out = []
    for path in sorted(glob.glob(os.path.join(SKILLS_DIR, "*", "SKILL.md"))):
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


def ask_holmes(question: str, history: list[Any] | None) -> tuple[int, dict[str, Any]]:
    payload: dict[str, Any] = {"ask": question}
    if history:
        payload["conversation_history"] = history
    req = urllib.request.Request(f"{HOLMES_URL}/api/chat", data=json.dumps(payload).encode(),
                                 headers=_holmes_headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HOLMES_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        return 502, {"error": f"HolmesGPT returned HTTP {exc.code}", "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, {"error": "HolmesGPT is not reachable", "detail": str(exc)[:300]}
    except ValueError:
        return 502, {"error": "HolmesGPT returned an unexpected response"}
    tools = []
    for t in data.get("tool_calls") or []:
        if isinstance(t, dict):
            tools.append({"tool": str(t.get("tool_name", "")), "description": str(t.get("description", ""))[:300]})
    return 200, {
        "analysis": str(data.get("analysis") or ""),
        "conversation_history": data.get("conversation_history") or [],
        "tool_calls": tools,
    }


class ClientGone(Exception):
    """Korisnik je prekinuo (dugme PREKINI ili zatvorena stranica)."""


def _short(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + " …"


def _sse_events(resp: Any):
    """Čita SSE (event:/data:) liniju po liniju i vraća (ime, podaci)."""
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
    """Prekida čitanje odgovora iz druge niti (korisnik je kliknuo PREKINI)."""
    try:
        sock = resp.fp.raw._sock  # noqa: SLF001 — http.client nema javni pristup soketu
        sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001
        pass


def ask_holmes_stream(question: str, history: list[Any] | None, mode: str, emit, ctl: dict[str, Any] | None = None) -> None:
    """Pitanje HolmesGPT-u sa stream=true; događaje prevodi u kratke JSON redove za portal."""
    payload: dict[str, Any] = {"ask": question, "stream": True}
    if history:
        payload["conversation_history"] = history
    controls = behavior_for(mode)
    if controls:
        payload["behavior_controls"] = controls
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
        if ctl["gone"].is_set():
            resp.close()
            return
    meta = {"model": ENV("AI_LLM_MODEL", ""), "mode": mode or "default"}
    try:
        ctype = resp.headers.get("Content-Type", "")
        if "event-stream" not in ctype:
            # Starija verzija bez streaming-a: ceo odgovor odjednom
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
        emit({"type": "error", "error": "HolmesGPT ended the answer before it finished"})
    except (TimeoutError, OSError) as exc:
        if ctl is not None and ctl["gone"].is_set():
            raise ClientGone() from exc
        emit({"type": "error", "error": "HolmesGPT is not responding (timeout)", "detail": str(exc)[:200]})
    finally:
        resp.close()


# -----------------------------------------------------------------------------
# Podešavanja (samo PREGLED): vrednosti iz .env, koji NE sadrži lozinke.
# Menjaju se i dalje preko install.sh (Opcija 1 / Opcija 4) na serveru.
# -----------------------------------------------------------------------------
SETTINGS_GROUPS: list[dict[str, Any]] = [
    {"id": "general", "title": "General", "how": "sudo ./install.sh 1",
     "keys": [("HYDRA_DOMAIN", "Base domain"), ("HYDRA_SERVER_IP", "Server IP"), ("TZ", "Time zone"),
              ("HYDRA_MODULES", "Optional modules"), ("COMPOSE_PROFILES", "Compose profiles"),
              ("HYDRA_LOCAL", "Local components")]},
    {"id": "ai", "title": "AI / LLM (HolmesGPT)", "how": "sudo ./install.sh 1",
     "keys": [("AI_MODE", "Mode (external / local)"), ("AI_ENGINE", "Engine (vllm / ollama)"),
              ("AI_LLM_BASE_URL", "LLM API URL"), ("AI_LLM_MODEL", "Model"), ("AI_MAX_CONTEXT", "Max context (tokens)"),
              ("AI_MAX_OUTPUT", "Max answer (tokens)"), ("OLLAMA_MODEL", "Local Ollama model"), ("OLLAMA_GPU", "Ollama on GPU"),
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
              ("HYDRA_ADMIN_USER", "Local admin (without AD)")]},
    {"id": "siem", "title": "SIEM forwarding (optional)", "how": "sudo ./install.sh 1",
     "keys": [("SIEM_ENABLED", "Enabled"), ("SIEM_ENDPOINT", "Endpoint (host:port)"), ("SIEM_PROTOCOL", "Protocol (tcp / tls)"),
              ("SIEM_CA_FILE", "CA file (certs/trusted/)")]},
    {"id": "logsrc", "title": "Log sources", "how": ".env: SILENT_LOG_MINUTES, then hydra restart portal",
     "keys": [("SILENT_LOG_MINUTES", "Silent source alert after (min, 0 = off)")]},
    {"id": "database", "title": "PostgreSQL", "how": "sudo ./install.sh 1",
     "keys": [("PG_HOST", "Host"), ("PG_PORT", "Port")]},
]


# -----------------------------------------------------------------------------
# Zabbix: gotov media type "Hydra Keep" za import (Alerts → Media types → Import)
# -----------------------------------------------------------------------------
# Fajl se pravi za OVU Hydru: adresa i API ključ su već upisani, pa u Zabbix-u ništa
# ne treba kucati ni lepiti. Zato ga dobijaju samo administratori (sadrži ključ).
ZBX_SCRIPT_PATH = "/hydra/zabbix/keep-webhook-mediatype.js"
ZBX_PARAMS = [
    ("description", "{TRIGGER.DESCRIPTION}"), ("event_ack", "{EVENT.ACK.STATUS}"),
    ("hostIp", "{HOST.IP}"), ("hostName", "{HOST.NAME}"), ("HTTPProxy", ""),
    ("id", "{EVENT.ID}"), ("lastReceived", "{DATE} {TIME}"), ("message", "{ALERT.MESSAGE}"),
    ("name", "{EVENT.NAME}"), ("service", "{HOST.HOST}"), ("severity", "{EVENT.SEVERITY}"),
    ("status", "{EVENT.STATUS}"), ("tags", "{EVENT.TAGSJSON}"), ("time", "{EVENT.TIME}"),
    ("triggerId", "{TRIGGER.ID}"), ("update_action", "{EVENT.UPDATE.ACTION}"),
    ("url", "{$ZABBIX.URL}"), ("value", "{EVENT.VALUE}"),
]


def save_rating(event_id: str, rating: int, host: str, alert_name: str, user: str, comment: str = "") -> tuple[int, dict[str, Any]]:
    """Upis ocene u hydra.ai_ratings nalogom hydra_rating (sme SAMO INSERT u tu tabelu)."""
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
    req = urllib.request.Request(f"http://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                 data=json.dumps(row, ensure_ascii=False).encode("utf-8"),
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
        return 200, {"saved": True, "rating": rating}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403, 516) or "UNKNOWN_TABLE" in detail or "ACCESS_DENIED" in detail or "AUTHENTICATION_FAILED" in detail:
            return 503, {"error": "ratings table or account missing — run hydra update (external ClickHouse: re-run out/clickhouse_init.sql)", "detail": detail}
        return 502, {"error": f"ClickHouse returned HTTP {exc.code}", "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, {"error": "ClickHouse is not reachable", "detail": str(exc)[:200]}


def keep_webhook_url() -> str:
    return f"https://keep-api.{DOMAIN}/alerts/event/zabbix"


def is_admin(headers: Any) -> bool:
    """Authelia (preko Traefik-a) šalje grupe korisnika; klijent ih ne može podmetnuti."""
    admins = ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins"
    groups = [g.strip().lower() for g in (headers.get("Remote-Groups") or "").split(",") if g.strip()]
    return admins.lower() in groups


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
    out += ["      max_sessions: '5'", "      attempts: '3'", "      attempt_interval: 10s",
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
        "",
    ]
    return "\n".join(out)


def settings_view(admin: bool = False) -> dict[str, Any]:
    groups = []
    for g in SETTINGS_GROUPS:
        items = [{"key": k, "label": label, "value": ENV(k, "")} for k, label in g["keys"]]
        configured = any(i["value"] for i in items)
        if g["id"] == "siem":
            configured = SIEM_ENABLED
        elif g["id"] == "logsrc":
            configured = _silent_minutes() > 0
        groups.append({"id": g["id"], "title": g["title"], "how": g["how"], "items": items,
                       "configured": configured})
    # HolmesGPT skill-ovi se prikazuju u kartici AI / LLM
    webhook = {"url": keep_webhook_url(), "admin": admin,
               "key_set": bool(read_secret("keep_zabbix_api_key")), "script": os.path.exists(ZBX_SCRIPT_PATH)}
    return {"read_only": True, "groups": groups, "skills": list_skills(), "webhook": webhook}


STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/settings": ("settings.html", "text/html; charset=utf-8"),
    "/settings.html": ("settings.html", "text/html; charset=utf-8"),
    "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
}

SECURITY_HEADERS = {
    # Strogi CSP: samo sopstveni fajlovi, bez inline skripti i spoljnih resursa
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                "connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "HydraPortal"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # tiši log: samo greške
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

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            self._send(200, b"ok\n", "text/plain")
            return
        if path == "/api/settings":
            self._json(200, settings_view(is_admin(self.headers)))
            return
        if path == "/downloads/zabbix-hydra-keep.yaml":
            if not is_admin(self.headers):
                self._json(403, {"error": "administrators only (the file contains the API key)"})
                return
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
                snap = dict(_SNAPSHOT)
            snap["age_s"] = max(0, int(time.time()) - int(snap.get("generated_at", 0)))
            snap["holmes_queue"] = ask_queue_state()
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
        """CSRF zaštita: POST samo sa sopstvene strane portala."""
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
        origin = self.headers.get("Origin") or ""
        if not origin:
            referer = self.headers.get("Referer") or ""
            origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(referer)) if referer else ""
        return bool(host) and urllib.parse.urlparse(origin).netloc == host

    def _read_ask(self) -> tuple[str, list[Any] | None, str] | None:
        """Zajednička provera za /api/ask i /api/ask/stream; None = odgovor je već poslat."""
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return None
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._json(415, {"error": "application/json expected"})
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > ASK_MAX_BODY:
            self._json(413, {"error": "request is empty or too large"})
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON"})
            return None
        if not isinstance(body, dict):
            self._json(400, {"error": "invalid JSON"})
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
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/ask/stream":
            self._ask_stream()
            return
        if path == "/api/rating":
            self._rating()
            return
        if path != "/api/ask":
            self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")
            return
        parsed = self._read_ask()
        if parsed is None:
            return
        question, history, _mode = parsed
        if not _HOLMES_SLOTS.acquire(blocking=False):
            self._json(429, {"error": "HolmesGPT is answering other questions — try again in a minute"})
            return
        try:
            code, result = ask_holmes(question, history)
        finally:
            _HOLMES_SLOTS.release()
        self._json(code, result)

    def _rating(self) -> None:
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 8192:
            self._json(413, {"error": "request is empty or too large"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "invalid JSON"})
            return
        event_id = str(body.get("id") or "").strip()
        try:
            rating = int(body.get("rating"))
        except (TypeError, ValueError):
            rating = 0
        if not event_id or not 1 <= rating <= 5:
            self._json(400, {"error": "id and rating 1-5 are required"})
            return
        user = (self.headers.get("Remote-User") or "").strip()
        code, result = save_rating(event_id, rating, str(body.get("host") or ""), str(body.get("name") or ""),
                                   user, str(body.get("comment") or ""))
        self._json(code, result)

    def _ask_stream(self) -> None:
        """NDJSON: jedan JSON objekat po redu (queue, tool_start, tool_end, thought, info, done, error)."""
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

        ctl: dict[str, Any] = {"resp": None, "gone": threading.Event(), "done": threading.Event(),
                               "last": time.time(), "wlock": threading.Lock()}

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
            """Svakih 15 s tišine pošalje "tick"; ako korisnik više nije tu, prekida HolmesGPT."""
            while not ctl["done"].wait(1):
                if time.time() - ctl["last"] < 15:
                    continue
                try:
                    emit({"type": "tick"})
                except ClientGone:
                    if ctl["resp"] is not None:
                        _shutdown_resp(ctl["resp"])
                    return

        threading.Thread(target=guard, name="ask-guard", daemon=True).start()

        with _ASK_LOCK:
            _ASK_SEQ[0] += 1
            me = _ASK_SEQ[0]
            _ASK_WAITING[me] = time.time()
        got = False
        try:
            t_wait = time.time()
            while not _HOLMES_SLOTS.acquire(timeout=3):
                waited = int(time.time() - t_wait)
                if waited > ASK_QUEUE_MAX_S:
                    emit({"type": "error", "error": "HolmesGPT has been busy too long — try again later"})
                    return
                emit({"type": "queue", "waited_s": waited, **ask_queue_state()})
            got = True
            with _ASK_LOCK:
                _ASK_WAITING.pop(me, None)
                _ASK_ACTIVE[me] = time.time()
            emit({"type": "start", "slots": HOLMES_MAX_PARALLEL})
            ask_holmes_stream(question, history, mode, emit, ctl)
        except ClientGone:
            pass  # korisnik je prekinuo; veza ka HolmesGPT-u se zatvara u ask_holmes_stream
        finally:
            ctl["done"].set()
            with _ASK_LOCK:
                _ASK_WAITING.pop(me, None)
                _ASK_ACTIVE.pop(me, None)
            if got:
                _HOLMES_SLOTS.release()

    def _method_not_allowed(self) -> None:
        self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")

    do_PUT = do_DELETE = do_PATCH = _method_not_allowed  # noqa: N815


def main() -> None:
    threading.Thread(target=refresher, name="refresher", daemon=True).start()
    httpd = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), Handler)
    httpd.daemon_threads = True
    print(f"[hydra-portal] listening on :{LISTEN_PORT}, refresh every {REFRESH_SECONDS}s, modules: {sorted(MODULES) or '—'}",
          flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
