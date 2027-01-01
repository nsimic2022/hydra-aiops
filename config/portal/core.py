"""Hydra portal — core: Shared base of the portal: settings from the environment, Docker secrets, TLS with the internal CAs,
HTTP/TCP probes, ClickHouse queries (always with {name:Type} parameters), user roles from Authelia's headers,
and the status round (read it through snapshot(), never keep a copy)."""
from __future__ import annotations

import base64
import glob
import hmac
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


# -----------------------------------------------------------------------------
# Settings (from the container environment)
# -----------------------------------------------------------------------------
LISTEN_PORT = int(os.environ.get("PORTAL_PORT", "") or 8080)   # tests run the portal on another port
REFRESH_SECONDS = 10
PROBE_TIMEOUT = 4.0
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

ENV = os.environ.get
DOMAIN = ENV("HYDRA_DOMAIN", "hydra.local")
K8S_ENABLED = ENV("K8S_ENABLED", "false").lower() == "true"
NETBOX_MODE = ENV("NETBOX_MODE", "local")
AI_MODE = ENV("AI_MODE", "external")          # external = AI server, local = container
AI_ENGINE = ENV("AI_ENGINE", "vllm")          # vllm | ollama
OLLAMA_GPU = ENV("OLLAMA_GPU", "true").lower() == "true"
CLICKHOUSE_MODE = ENV("CLICKHOUSE_MODE", "external")


def _env_bool(name: str, default: bool = True) -> bool:
    """A true/false setting from the environment; anything but 'false' counts as true."""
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
    """TLS context: the system CAs plus the internal CAs from certs/trusted/; verify=False only when a setting asks for it."""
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
    (up to 50 incidents per level x 6000 characters of AI analysis), so callers pass a bigger max_bytes."""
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
    """Can a TCP connection to host:port be opened? (reachable, milliseconds)."""
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
            return True, (time.monotonic() - start) * 1000
    except OSError:
        return False, (time.monotonic() - start) * 1000


def result(state: str, detail: str, latency: float | None = None) -> dict[str, Any]:
    """The state of one component as /api/status reports it: ok | warn | down | disabled, a short detail, the latency."""
    out: dict[str, Any] = {"state": state, "detail": detail}
    if latency is not None:
        out["latency_ms"] = round(latency)
    return out


CH_MAX_BYTES = 16 * 1024 * 1024   # whole answer must be read, a cut-off JSON cannot be parsed


def ch_scheme() -> str:
    """http or https to ClickHouse (CLICKHOUSE_SECURE)."""
    return "https" if _env_bool("CLICKHOUSE_SECURE", False) else "http"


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


def _short(value: Any, limit: int) -> str:
    """Any value as text, cut to `limit` characters (for logs and the AI step details)."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + " …"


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


def from_proxy(headers: Any) -> bool:
    """Did the request come through Traefik? Traefik adds X-Hydra-Proxy (the Docker secret proxy_key) on the
    portal route, after Authelia; another container that calls portal:8080 directly cannot know it, so it
    cannot fake Remote-User / Remote-Groups either (audit P1-04). No proxy_key (tests, a manual run) = not checked."""
    key = read_secret("proxy_key")
    if not key:
        return True
    return hmac.compare_digest((headers.get("X-Hydra-Proxy") or "").encode(), key.encode())


def _groups(headers: Any) -> list[str]:
    """Authelia (through Traefik) sends the user's groups; the client cannot fake them."""
    return [g.strip().lower() for g in (headers.get("Remote-Groups") or "").split(",") if g.strip()]


def is_superadmin(headers: Any) -> bool:
    """Super admins: Settings and the Users page."""
    return (ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins").lower() in _groups(headers)


def is_admin(headers: Any) -> bool:
    """Administrators (Dismiss …); a super admin is also an administrator."""
    return (ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins").lower() in _groups(headers) or is_superadmin(headers)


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


def _utc(ts: int | float) -> str:
    """lastReceived as the media type sends it (YYYY.MM.DD HH:MM:SS); Hydra stores UTC."""
    return time.strftime("%Y.%m.%d %H:%M:%S", time.gmtime(ts))
