"""Hydra portal — checks: Component checks and the status round every REFRESH_SECONDS: what /api/status answers (map, tiles, PIPELINE
cards, incidents). Checks change nothing; checks of other servers run at most once a minute."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ai_queue import ai_paused
from alert_notify import standby_watch
from light_mode import light_on, light_steps
from core import (
    AI_ENGINE,
    AI_MODE,
    CLICKHOUSE_MODE,
    DOMAIN,
    ENV,
    K8S_ENABLED,
    NETBOX_MODE,
    OLLAMA_GPU,
    REFRESH_SECONDS,
    _LOCK,
    _STATE,
    _env_bool,
    ch_scheme,
    http_probe,
    read_secret,
    result,
    tcp_probe,
)
from llm_relay import cloud_on, state as cloud_state
from incidents import (
    INCIDENTS_READ,
    _resolved_minutes,
    fetch_incidents,
    recently_resolved,
)
from inventory_api import (
    probe_inventory,
)
from unusual import (
    anomaly_summary,
)
from zabbix_sync import (
    _SYNC_STATE,
    _sync_minutes,
    stop_closed_alerts,
)


# -----------------------------------------------------------------------------
# Checks of the individual components (state: ok | warn | down | disabled)
# -----------------------------------------------------------------------------
def probe_zabbix() -> dict[str, Any]:
    """Zabbix API reachable? (apiinfo.version, no token needed)."""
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
    """A service answers on its HTTP address with one of the expected codes."""
    ok, code, ms, _ = http_probe(url, ok_codes=ok_codes)
    if ok:
        return result("ok", label or f"HTTP {code}", ms)
    return result("down", f"not responding (HTTP {code or '—'})", ms)


def probe_intake() -> dict[str, Any]:
    """hydra-intake answers and its queue: alerts waiting for Vector or for the AI (the portal)."""
    ok, code, ms, body = http_probe("http://intake:8090/health")
    if not ok:
        return result("down", f"not responding (HTTP {code or '—'})", ms)
    try:
        st = json.loads(body)
    except ValueError:
        st = {}
    wait = int(st.get("pending_archive") or 0) + int(st.get("pending_ai") or 0)
    old = int(st.get("oldest_pending_s") or 0)
    if wait and old > 300:
        return result("warn", f"{wait} alert(s) waiting for {old // 60} min", ms)
    return result("ok", f"receiving · {wait} waiting" if wait else "receiving", ms)


def probe_vllm() -> dict[str, Any]:
    """The AI server answers /v1/models and has the configured model loaded."""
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


def probe_cloud_ai() -> dict[str, Any]:
    """Cloud AI (AI_CLOUD=on, test phase only): the cloud answers /models with the key. Always a warning:
    alerts, Zabbix data and logs that the AI reads leave the data center."""
    base = ENV("AI_CLOUD_URL", "").rstrip("/")
    model = ENV("AI_CLOUD_MODEL", "")
    ok, code, ms, body = http_probe(f"{base}/models", headers={"Authorization": f"Bearer {read_secret('ai_cloud_key')}"})
    if not ok:
        return result("down", f"cloud AI not responding (HTTP {code or '—'})", ms)
    try:
        ids = [str(m.get("id", "")).split("/")[-1] for m in json.loads(body).get("data", [])]
    except (ValueError, AttributeError):
        ids = []
    if model and model.split("/")[-1] not in ids:
        return result("warn", f"cloud model {model} is not offered", ms)
    return result("warn", f"CLOUD {model} — test only, data leaves the data center", ms)


def probe_netbox() -> dict[str, Any]:
    """NetBox answers: the external one by its API, the local container by its login page."""
    if NETBOX_MODE == "external":
        url = ENV("NETBOX_URL", "").rstrip("/") + "/api/status/"
        ok, code, ms, _ = http_probe(url, ok_codes=(200, 401, 403), verify=_env_bool("NETBOX_VERIFY_SSL"))
        return result("ok", "external NetBox", ms) if ok else result("down", f"not responding (HTTP {code or '—'})", ms)
    return probe_http_service("http://netbox:8080/login/", ok_codes=(200, 302), label="local NetBox")


def probe_tcp_service(host: str, port: int, label: str) -> dict[str, Any]:
    """A service accepts TCP connections (for services without an HTTP health page)."""
    ok, ms = tcp_probe(host, port)
    return result("ok", label, ms) if ok else result("down", f"{host}:{port} unreachable", ms)


# Optional external SIEM (copy of the logs from Vector). TCP reachability check only.
SIEM_ENABLED = ENV("SIEM_ENABLED", "false").lower() == "true" and bool(ENV("SIEM_ENDPOINT", ""))


def probe_siem() -> dict[str, Any]:
    """The optional SIEM endpoint accepts connections (Vector keeps the logs in its buffer when not)."""
    endpoint = ENV("SIEM_ENDPOINT", "")
    host, _, port = endpoint.rpartition(":")
    if not host or not port.isdigit():
        return result("warn", "SIEM_ENDPOINT is not host:port")
    ok, ms = tcp_probe(host, int(port))
    proto = ENV("SIEM_PROTOCOL", "tcp").upper()
    return result("ok", f"{proto} {endpoint}", ms) if ok else result("down", f"{endpoint} unreachable (logs wait in the buffer)", ms)


def probe_ldap() -> dict[str, Any]:
    """Active Directory reachable on its LDAP / LDAPS port."""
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


def probe_clickhouse() -> tuple[dict[str, Any], dict[str, Any], tuple[list[dict[str, Any]], dict[str, int]]]:
    """ClickHouse answers and hydra_ro can read: the live numbers and the open incidents in one round."""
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
    """Web addresses of the tools for the PIPELINE cards and the map (only those installed)."""
    netbox_web = ENV("NETBOX_WEB_URL", "") or f"https://netbox.{DOMAIN}"
    urls = {
        "zabbix": ENV("ZABBIX_WEB_URL", ""),
        "netbox": netbox_web,
        "superset": f"https://superset.{DOMAIN}",
    }
    return urls


# Checks of OTHER servers (Zabbix, mail relay, AD, SIEM, AI server) run once a minute,
# not every REFRESH_SECONDS: each check is a new connection in their logs (B2).
EXTERNAL_PROBE_SECONDS = 60
_EXT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _every_minute(name: str, fn):
    """Wraps a check of ANOTHER server so it runs at most once a minute while it is ok."""
    def run() -> dict[str, Any]:
        hit = _EXT_CACHE.get(name)
        if hit and time.monotonic() - hit[0] < EXTERNAL_PROBE_SECONDS and hit[1].get("state") == "ok":
            return hit[1]
        res = fn()
        _EXT_CACHE[name] = (time.monotonic(), res)
        return res
    return run


def incidents_error(ch: dict[str, Any]) -> str:
    """Why Hydra cannot see the incidents now ('' when it can) — shown at the top of INCIDENTS."""
    if ch.get("state") == "disabled":
        return "ClickHouse is not configured (CLICKHOUSE_HOST), so Hydra cannot read the alerts."
    if ch.get("state") != "ok":
        return f"ClickHouse: {ch.get('detail') or ch.get('state') or 'not reachable'}."
    if not INCIDENTS_READ["ok"]:
        return "the query of the open incidents failed (hydra.alert_events) — hydra diag shows why."
    return ""


def collect() -> dict[str, Any]:
    """One status round: every component check in parallel, numbers, incidents, AI queue, sync and Drain3 state."""
    started = time.monotonic()
    probes: dict[str, Any] = {
        "zabbix": probe_zabbix,
        "intake": probe_intake,
        "holmes": lambda: probe_http_service("http://holmes:5050/healthz", label="ready"),
        "vllm": probe_cloud_ai if cloud_on() else probe_vllm,
        "netbox": probe_netbox,
        "vector": lambda: probe_tcp_service("vector", 8688, "receiving logs"),
        "superset": lambda: probe_http_service("http://superset:8088/health", label="running"),
        "authelia": lambda: probe_http_service("http://authelia:9091/api/health", label="SSO running"),
        "email": lambda: (probe_tcp_service(ENV("SMTP_HOST"), int(ENV("SMTP_PORT", "587") or 587), "SMTP reachable")
                          if ENV("SMTP_HOST") else result("disabled", "not configured")),
        "ad": probe_ldap,
    }
    if SIEM_ENABLED:
        probes["siem"] = probe_siem
    for name in ("zabbix", "email", "ad", "siem") + (("vllm",) if AI_MODE != "local" or cloud_on() else ()):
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
    snap = {
        "generated_at": int(time.time()),
        "collect_ms": round((time.monotonic() - started) * 1000),
        "overall": overall,
        "problems": sum(1 for s in states if s != "ok"),
        "domain": DOMAIN,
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
        # Not empty = Hydra cannot see the incidents now (the list may be empty or old); shown on INCIDENTS
        "incidents_error": incidents_error(services.get("clickhouse") or {}),
        "severity_counts": severity_counts,
        "zabbix_configured": bool(ENV("ZABBIX_API_URL", "")),
        "zabbix_sync": dict(_SYNC_STATE, every_min=_sync_minutes()),
        "anomaly": anomaly_summary(),
    }
    # Problems Zabbix resolved a short while ago: INCIDENTS shows them greyed under the open ones
    try:
        snap["recently_resolved"] = recently_resolved()
        snap["resolved_minutes"] = _resolved_minutes()
    except Exception as exc:  # noqa: BLE001 — never break the status round
        print(f"[hydra-portal] recently resolved: {type(exc).__name__}: {exc}", flush=True)
    if ai_paused():  # hydra ai pause: the page says why new alerts are not analysed
        snap["ai_paused"] = True
    # the lowest level hydra-intake hands to the AI (the cards say which alerts are analysed by themselves)
    snap["ai_min_severity"] = (ENV("AI_MIN_SEVERITY", "warning") or "warning").strip().lower()
    if light_on():   # tests: short analyses (light_mode.py) — the page shows it, so nobody takes them as full ones
        snap["ai_light"] = {"on": True, "steps": light_steps()}
    if cloud_on():   # test phase: the model is in the cloud (llm_relay.py) — the page shows a warning
        snap["ai_cloud"] = cloud_state()
    return snap


def refresher() -> None:
    """Background loop: a status round every REFRESH_SECONDS, then stop analyses of alerts closed in Zabbix."""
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
        try:
            standby_watch()
        except Exception as exc:  # noqa: BLE001
            print(f"[hydra-portal] standby check failed: {type(exc).__name__}", flush=True)
        time.sleep(REFRESH_SECONDS)
