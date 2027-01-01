"""Hydra portal — http_app: The HTTP handler: the route tables (GET_ROUTES / POST_ROUTES), role checks (super admin, admin), the Origin
check on every POST from the page, the API key for /internal/*, static files and the security headers."""
from __future__ import annotations

import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any
import inventory as inv_mod   # inventory.py next to this file (RVTools / device lists)
import skills_store           # skills_store.py: skill editor (Settings → Skills)
import semantic               # semantic.py: embedding model client (semantic memory of earlier cases)
import notify                 # notify.py: INTEGRATIONS (notify.conf rules, webhooks, delivery log, CSV export)
from loadtest_gate import give_back as lt_give_back, is_loadtest, skipped_answer, take as lt_take
from host_history import add_footer as history_footer, facts as history_facts, section as history_section, stages as history_stages
from light_mode import light_on, light_question, mark as light_mark
import llm_relay              # llm_relay.py: cloud AI relay with a request brake (test phase only)
from alert_notify import finish, report_info

from ai_queue import (
    async_mark,
    async_state,
    AI_MAX_RUN_S,
    ASK_MAX_BODY,
    ASK_MAX_CHARS,
    ASK_QUEUE_MAX_S,
    ClientGone,
    HOLMES_MAX_PARALLEL,
    priority,
    _HOLMES_SLOTS,
    _shutdown_resp,
    ai_paused,
    ai_results,
    alert_behavior,
    ask_finished,
    ask_register,
    ask_running,
    new_ctl,
    paused_answer,
    socket_closed,
    stop_ctl,
    watchdog,
)
from core import (
    from_proxy,
    _ch_query,
    STATIC_DIR,
    _LOCK,
    is_admin,
    is_superadmin,
    read_secret,
    snapshot,
)
from holmes import (
    ai_list,
    ai_stop_all,
    ask_for_alert,
    ask_holmes_stream,
    forget_alert,
    group_answer,
    group_done,
    group_join,
    no_answer,
    with_ai_state,
)
from incident_actions import (
    DISMISS_REASONS,
    ask_queue_state,
    dismiss,
    incident_ai_work,
    incident_info,
    list_skills,
    reanalyze,
    stop_event,
)
from incidents import (
    incident_report,
    incidents_search,
)
from inventory_api import (
    INVENTORY_MAX_UPLOAD,
    inventory_context,
    inventory_import,
    inventory_index,
    inventory_remove,
    inventory_summary,
    with_inventory,
)
from logs_api import (
    _qs,
    logs_host,
    logs_hosts,
)
from memory import (
    memory_for,
    memory_on,
    save_rating,
    similar_cases,
)
from settings_api import (
    settings_view,
    skills_admin_post,
    skills_admin_view,
    zabbix_mediatype_yaml,
)
from skills_api import (
    SKILLS,
    alert_facts,
    skill_hint,
)
from unusual import (
    anomaly_admin_post,
    anomaly_admin_view,
)
from users import (
    change_own_password,
    users_action,
    users_list,
    users_local,
)
from zabbix_sync import (
    zabbix_sync,
)


ADMIN_PATHS = {"/settings", "/settings.html", "/api/settings", "/api/users",
               "/downloads/zabbix-hydra.yaml", "/api/inventory", "/api/inventory/template.csv"}   # super admins only (Authelia checks it too)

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


# One model request of HolmesGPT (conversation + tool results) through the cloud relay
LLM_MAX_BODY = 8 * 1024 * 1024



def alert_ask_state(event: str) -> str:
    """accepted | done | unknown for hydra-intake. Not seen since this portal started, but its AI report was stored
    in the last day = done (the analysis finished before a restart), so intake does not ask a second time."""
    state = async_state(event)
    if state == "unknown":
        rows = _ch_query("SELECT count() AS n FROM hydra.ai_reports WHERE zabbix_event_id = {e:String} "
                         "AND created_at > now() - INTERVAL 1 DAY FORMAT JSON", {"e": event})
        if rows and int(rows[0].get("n") or 0) > 0:
            state = "done"
    return state


def _tracked(event: str, fn: Any) -> Any:
    """The background work of an accepted alert; whatever happens, the event is "done" for hydra-intake afterwards
    (the report and the email, or the FAILED email, were sent by fn)."""
    def run(*args: Any) -> None:
        try:
            fn(*args)
        finally:
            async_mark(event, "done")
    return run

class Handler(BaseHTTPRequestHandler):
    """The portal's HTTP handler: route tables, role and Origin checks, static files, security headers."""
    server_version = "HydraPortal"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter log: errors only
        """Access log: only answers with an error (4xx, 5xx)."""
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        """Sends an answer with the security headers (CSP and others) on every response."""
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
        """HEAD = GET without the body."""
        self.do_GET()

    def _path(self) -> str:
        """Request path exactly as Authelia sees it: urlsplit keeps ';…' in the path
        (urlparse would cut it off and open a way around the access rules), and
        '//x' is not treated as a host name."""
        raw = self.path or ""
        if not raw.startswith("/") or raw.startswith("//"):
            return ""
        return urllib.parse.urlsplit(raw).path

    # Every GET route: path → method (each method is the code that answers that path)
    GET_ROUTES: dict[str, str] = {
        "/settings": "_get_settings",
        "/settings.html": "_get_settings",
        "/api/settings/skills": "_get_api_settings_skills",
        "/api/settings/anomaly": "_get_api_settings_anomaly",
        "/api/settings/skill": "_get_api_settings_skill",
        "/api/settings/skill/versions": "_get_api_settings_skill",
        "/api/settings/skill/version": "_get_api_settings_skill",
        "/api/users": "_get_api_users",
        "/healthz": "_get_healthz",
        "/internal/ai": "_get_internal_ai",
        "/internal/ask/status": "_get_internal_ask_status",
        "/internal/llm/v1/models": "_internal_llm",
        "/api/incidents/search": "_get_api_logs",
        "/api/incident/report": "_get_api_logs",
        "/api/logs/hosts": "_get_api_logs",
        "/api/logs/host": "_get_api_logs",
        "/api/incident": "_get_api_incident",
        "/api/incident/memory": "_get_api_incident_memory",
        "/api/incident/ai": "_get_api_incident_ai",
        "/api/settings": "_get_api_settings",
        "/api/inventory": "_get_api_inventory",
        "/api/inventory/template.csv": "_get_api_inventory_template_csv",
        "/downloads/zabbix-hydra.yaml": "_get_downloads_zabbix_hydra_yaml",
        "/api/skills": "_get_api_skills",
        "/api/status": "_get_api_status",
        "/api/integrations": "_get_api_integrations",
        "/api/export/incidents.csv": "_get_api_export_incidents_csv",
    }

    def _direct_refused(self, path: str) -> bool:
        """Every request except /healthz and /internal/* (those carry their own API key) must come through
        Traefik (X-Hydra-Proxy): a container that reaches portal:8080 directly gets 403 (audit P1-04)."""
        if path == "/healthz" or path.startswith("/internal/") or from_proxy(self.headers):
            return False
        self._json(403, {"error": "requests must come through Traefik"})
        return True

    def do_GET(self) -> None:  # noqa: N802
        """GET: through Traefik only, the super-admin check, then the route table, then static files, else 404."""
        path = self._path()
        if self._direct_refused(path):
            return
        if (path in ADMIN_PATHS or path.startswith("/api/settings/")) and not is_superadmin(self.headers):
            self._json(403, {"error": "super admins only"})
            return
        handler = self.GET_ROUTES.get(path)
        if handler is not None:
            getattr(self, handler)(path)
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

    def _get_settings(self, path: str) -> None:
        """The old Settings address: redirects to the SETTINGS tab (/#settings), so old links still work."""
        self.send_response(302)
        self.send_header("Location", "/#settings")
        self.send_header("Content-Length", "0")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()

    def _get_api_settings_skills(self, path: str) -> None:
        """Settings → Skills: every skill with its state and rules (super admins)."""
        self._json(200, skills_admin_view())

    def _get_api_settings_anomaly(self, path: str) -> None:
        """Settings → Unusual logs: current values, defaults, history, devices for the dry run (super admins)."""
        self._json(200, anomaly_admin_view())

    def _get_api_settings_skill(self, path: str) -> None:
        """One skill for the editor, its saved versions, or one version (super admins)."""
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

    def _get_api_users(self, path: str) -> None:
        """Settings → Users: the accounts and their roles (super admins)."""
        try:
            self._json(200, users_list((self.headers.get("Remote-User") or "").strip()))
        except (OSError, RuntimeError) as exc:
            self._json(503, {"error": f"cannot read the users file: {exc}"})

    def _get_healthz(self, path: str) -> None:
        """Liveness check for Docker and diag: 'ok'."""
        self._send(200, b"ok\n", "text/plain")

    def _get_internal_ask_status(self, path: str) -> None:
        """hydra-intake: is the alert it handed over finished? accepted | done | unknown (needs the HolmesGPT API key).
        After a portal restart an event is "unknown" here unless its AI report is already stored (then "done")."""
        key = read_secret("holmes_api_key")
        given = self.headers.get("X-API-Key") or ""
        if not key or not hmac.compare_digest(given.encode(), key.encode()):
            self._json(401, {"error": "API key required"})
            return
        event = (_qs(self.path).get("event") or "").strip()[:32]
        if not event.isdigit():
            self._json(400, {"error": "event is a Zabbix event ID"})
            return
        self._json(200, {"event": event, "state": alert_ask_state(event)})

    def _get_internal_ai(self, path: str) -> None:
        """The AI questions running and waiting (hydra ai; needs the HolmesGPT API key)."""
        self._internal_ai(stop=False)

    def _get_api_logs(self, path: str) -> None:
        """LOGS table and one machine's details, the 90-day incident search, a saved AI report."""
        q = _qs(self.path)
        code, res = (logs_hosts() if path == "/api/logs/hosts" else logs_host(q) if path == "/api/logs/host"
                     else incidents_search(q) if path == "/api/incidents/search"
                     else incident_report((q.get("id") or "").strip()))
        self._json(code, res)

    def _get_api_incident_ai(self, path: str) -> None:
        """What the AI did for one incident: Hydra's stages, the model's steps and tools with times (AI timeline)."""
        code, res = incident_ai_work((_qs(self.path).get("id") or "").strip())
        self._json(code, res)

    def _get_api_incident(self, path: str) -> None:
        """Details of one incident for the chat command 'inc' (state, times, AI state, inventory)."""
        event = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("id") or [""])[0].strip()
        info = incident_info(event) if event.isdigit() else None
        if info is None:
            self._json(404, {"error": f"event {event or '?'} is not in Hydra"})
        else:
            self._json(200, info)

    def _get_api_incident_memory(self, path: str) -> None:
        """Earlier cases of the same kind for an open incident, rated or not (the HYDRA · MEMORY card; no AI)."""
        # Earlier analyses of the same kind of alert, rated or not (the incident card shows them; no AI)
        event = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("id") or [""])[0].strip()
        with _LOCK:
            known = next((i for i in snapshot().get("incidents") or [] if i.get("id") == event), None)
        if known is None or not event.isdigit():
            self._json(404, {"error": "unknown incident"})
            return
        self._json(200, {"on": memory_on(), "semantic": semantic.status(),
                         "cases": similar_cases(event, str(known.get("host") or ""), str(known.get("name") or ""))})

    def _get_api_settings(self, path: str) -> None:
        """Settings page: values from .env by group, webhook state, skills, backups (super admins)."""
        self._json(200, settings_view(True))

    def _get_api_inventory(self, path: str) -> None:
        """Settings → Inventory: what is loaded, imports and their history (super admins)."""
        self._json(200, inventory_summary())

    def _get_api_inventory_template_csv(self, path: str) -> None:
        """A CSV template for a device list (super admins)."""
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

    def _get_api_integrations(self, path: str) -> None:
        """INTEGRATIONS tab: who is told about an alert (notify.conf), the webhooks (no addresses), the delivery log."""
        self._json(200, notify.view())

    def _get_api_export_incidents_csv(self, path: str) -> None:
        """INTEGRATIONS → Export: incidents of the last N days with their AI analysis as CSV (read-only, hydra_ro)."""
        days = (_qs(self.path).get("days") or "7").strip()
        code, body = notify.export_csv(days)
        if code != 200 or not isinstance(body, bytes):
            self._json(code, body if isinstance(body, dict) else {"error": "export failed"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="hydra_incidents_{int(days) if days.isdigit() else 7}d.csv"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _get_downloads_zabbix_hydra_yaml(self, path: str) -> None:
        """The ready Zabbix media type 'Hydra' with this Hydra's URL and key (super admins)."""
        try:
            body = zabbix_mediatype_yaml().encode("utf-8")
        except OSError:
            self._send(404, b"webhook script not found\n", "text/plain")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-yaml; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="zabbix_mediatype_hydra.yaml"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _get_api_skills(self, path: str) -> None:
        """The skills the AI uses (the SKILLS panel of every chat)."""
        self._json(200, {"skills": list_skills()})

    def _get_api_status(self, path: str) -> None:
        """Everything the page shows: components, numbers, incidents with AI state and inventory, the user's role."""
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

    def _json(self, code: int, obj: dict[str, Any]) -> None:
        """Sends a JSON answer."""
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

    # Every POST route: path → method (each method is the code that answers that path)
    POST_ROUTES: dict[str, str] = {
        "/api/ask/stream": "_post_api_ask_stream",
        "/api/rating": "_post_api_rating",
        "/internal/ask": "_post_internal_ask",
        "/internal/ai/stop": "_post_internal_ai_stop",
        "/internal/zabbix/sync": "_post_internal_zabbix_sync",
        "/internal/llm/v1/chat/completions": "_internal_llm",
        "/api/users": "_post_api_users",
        "/api/me/password": "_post_api_users",
        "/api/inventory/upload": "_post_api_inventory_upload",
        "/api/inventory/remove": "_post_api_inventory_upload",
        "/api/settings/anomaly": "_post_api_settings_anomaly",
        "/api/settings/skills": "_post_api_settings_skills",
        "/api/ai/reanalyze": "_post_api_ai_reanalyze",
        "/api/ai/stop": "_post_api_ai_reanalyze",
        "/api/incident/dismiss": "_post_api_ai_reanalyze",
        "/api/zabbix/sync": "_post_api_zabbix_sync",
    }

    def do_POST(self) -> None:  # noqa: N802
        """POST: through Traefik only, the route table (each route checks its own role and Origin), else 405."""
        path = self._path()
        if self._direct_refused(path):
            return
        handler = self.POST_ROUTES.get(path)
        if handler is not None:
            getattr(self, handler)(path)
            return
        self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")

    def _post_api_ask_stream(self, path: str) -> None:
        """A chat question to the AI, answered as a stream of steps and the answer (same Origin)."""
        self._ask_stream()

    def _post_api_rating(self, path: str) -> None:
        """Stars and a note for an AI analysis (same Origin)."""
        self._rating()

    def _post_internal_ask(self, path: str) -> None:
        """hydra-intake's alert question to the AI through the shared queue (needs the HolmesGPT API key)."""
        self._internal_ask()

    def _post_internal_ai_stop(self, path: str) -> None:
        """Stops every AI question (hydra ai stop, restart, update; needs the API key)."""
        self._internal_ai(stop=True)

    def _post_internal_zabbix_sync(self, path: str) -> None:
        """A sync with Zabbix now (hydra zabbix sync; needs the API key)."""
        if self._api_key_ok():
            self._json(200, zabbix_sync("cli"))

    def _post_api_users(self, path: str) -> None:
        """Settings → Users actions (super admins) and changing your own password."""
        self._users_post(path)

    def _post_api_inventory_upload(self, path: str) -> None:
        """Settings → Inventory: upload or remove an import (super admins, same Origin)."""
        self._inventory_post(path)

    def _post_api_settings_anomaly(self, path: str) -> None:
        """Settings → Unusual logs: save, defaults, check now, dry run (super admins, same Origin)."""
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

    def _post_api_settings_skills(self, path: str) -> None:
        """Settings → Skills actions: save, new, on/off, delete, versions, test (super admins, same Origin)."""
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

    def _post_api_ai_reanalyze(self, path: str) -> None:
        """Incident buttons: Re-analyze, Stop analysis, Dismiss (same Origin; Dismiss for admins)."""
        self._incident_action(path)

    def _post_api_zabbix_sync(self, path: str) -> None:
        """The SYNC WITH ZABBIX button (same Origin)."""
        if not self._same_origin():
            self._json(403, {"error": "request is not from the Hydra portal"})
            return
        who = (self.headers.get("Remote-User") or "").strip() or "portal"
        self._json(200, zabbix_sync(f"button ({who[:40]})"))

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
        """hydra-intake -> HolmesGPT (same queue as the chat). Needs the HolmesGPT API key."""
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
        loadtest = kind == "alert" and is_loadtest(str(body.pop("hydra_env", "") or ""))
        body.pop("stream", None)
        # hydra-intake asks asynchronously (hydra_async): "accepted" at once, so nothing
        # waits for the AI; the report and the email are done here when the analysis ends (alert_notify.py)
        run_async = str(body.pop("hydra_async", "") or "") == "yes" and kind == "alert"
        info = report_info(body)
        if not str(body.get("ask") or "").strip():
            self._json(400, {"error": "ask is required"})
            return
        lt_name = str(body.get("hydra_alert") or "")
        if kind == "alert" and ai_paused():
            # hydra ai pause: the alert is stored and shown (INCIDENTS), only not analysed
            if run_async:
                async_mark(event, "accepted")
                threading.Thread(target=_tracked(event, finish), args=(info, 200, paused_answer(), True),
                                 name="hydra-ai-paused", daemon=True).start()
                self._json(202, {"accepted": True, "async": True, "paused": True})
            else:
                self._json(200, paused_answer())
            return
        if loadtest and not lt_take(lt_name, event=event, host=inv_host or dedup):
            # Load test: this alarm kind was already analysed — answer at once, the model stays free
            if run_async:
                async_mark(event, "accepted")
                self._json(202, {"accepted": True, "analysis": "load test: skipped"})
                who = inv_host or dedup

                def report_skipped() -> None:
                    # Hydra's history of the host goes into the skipped answer (no AI; looked up here, not in the request)
                    hs = history_section(history_facts(event, who, lt_name), who, compact=True)
                    finish(info, 200, skipped_answer(lt_name, who, hs), True)
                threading.Thread(target=_tracked(event, report_skipped),
                                 name="alert-report", daemon=True).start()
            else:
                self._json(200, skipped_answer(lt_name, inv_host or dedup))
            return
        light = kind == "alert" and light_on()
        # Pipeline stage "History": what Hydra already saw on this host (no ratings needed; both modes)
        hist = history_facts(event, inv_host or dedup, lt_name) if kind == "alert" else {}
        st_skills: list[str] = []
        st_mem = ""
        if light:
            # Light AI mode (tests): the short question with the light skill instead of the long one;
            # the history in a few lines, no skill catalog (light_mode.py)
            body.pop("hydra_alert", None)
            body["ask"] = light_question(info, inventory_index().card_line(inv_host, inv_ip),
                                         history_section(hist, inv_host or dedup, compact=True))
        elif kind == "alert":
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
                st_skills = [m["name"] for m in found]
            # Pipeline stage "Memory": earlier analyses of the same kind of alert (rated or not)
            mem = memory_for(event, inv_host, alert_name)
            st_mem = mem
            if mem:
                body["ask"] = str(body["ask"]).rstrip() + "\n\n" + mem
            hs = history_section(hist, inv_host or dedup)
            if hs:
                body["ask"] = str(body["ask"]).rstrip() + "\n\n" + hs
        if "behavior_controls" not in body and alert_behavior():
            body["behavior_controls"] = alert_behavior()
        ctl = new_ctl()
        # its place in the AI queue: Disaster first, load test alerts after the real ones
        ctl["prio"] = priority(str(info.get("severity") or ""), loadtest=loadtest) if kind == "alert" else priority(person=True)
        if kind == "alert":
            # What Hydra prepared, for the page's AI timeline (never sent to HolmesGPT)
            ctl["stages"] = history_stages(hist, inventory_index().card_line(inv_host, inv_ip), st_skills, st_mem, light)
        sock = self.connection

        def run() -> tuple[int, dict[str, Any]]:
            # Alert storm: the same alert on another host a moment ago → that analysis, not a new one
            storm = kind == "alert" and not loadtest and bool(lt_name)
            g, led = group_join(lt_name, inv_host or dedup, event) if storm else (None, None)
            if g is not None:
                print(f"[hydra-portal] {inv_host or event}: same alert as on {g['host']} a moment ago "
                      f"(alert storm) — waiting for that analysis", flush=True)
                code, result = group_answer(g, inv_host or dedup, ctl)
                ctl["done"].set()
                return code, (history_footer(result, hist) if code == 200 else result)
            try:
                code, result = run_one()
            except Exception:
                group_done(led, 500, {"error": "the leading analysis failed"})
                raise
            group_done(led, code, result)
            return code, result

        def run_one() -> tuple[int, dict[str, Any]]:
            code, result = ask_for_alert(body, dedup, ctl, kind, event if event.isdigit() else "")
            if code == 200 and no_answer(result) and not ctl.get("stopped") and not result.get("hydra_same_event"):
                # The model stopped without writing anything (small models do): ask once more
                print(f"[hydra-portal] {inv_host or event}: the model gave no answer — asking once more", flush=True)
                forget_alert(dedup)
                code, result = ask_for_alert(body, "", ctl, kind, event if event.isdigit() else "")
                if code == 200 and no_answer(result):
                    code, result = 502, {"error": "the model gave no answer twice (a small model that stopped early, or "
                                                  "too little room for the answer: AI_MAX_OUTPUT / AI_LIGHT_OUTPUT). "
                                                  "Re-analyze, or a larger model."}
            ctl["done"].set()
            if light and code == 200:
                result = light_mark(result)
            if code == 200:
                result = history_footer(result, hist)
            if loadtest:
                if code != 200:
                    lt_give_back(lt_name, event)
                result = dict(result, mail="yes")
            return code, result

        if run_async:
            # Nobody waits on the socket: only AI_MAX_RUN_MINUTES and "closed in Zabbix" stop it
            threading.Thread(target=watchdog, args=(ctl,), name="alert-guard", daemon=True).start()
            async_mark(event, "accepted")
            self._json(202, {"accepted": True, "analysis": "queued in the Hydra AI queue"})
            def run_and_report() -> None:
                try:
                    code, result = run()
                except Exception as exc:  # noqa: BLE001 — the FAILED email must still go out
                    ctl["done"].set()
                    code, result = 500, {"error": f"{type(exc).__name__}: {exc}"}
                if result.pop("hydra_same_event", False):
                    # the same Zabbix event came again: its report and email exist already
                    print(f"[hydra-portal] event {event} came again — already analysed, reported and emailed", flush=True)
                    return
                finish(info, code, result, loadtest)
            threading.Thread(target=_tracked(event, run_and_report), name="alert-ai", daemon=True).start()
            return
        threading.Thread(target=watchdog, args=(ctl, lambda: socket_closed(sock)), name="alert-guard", daemon=True).start()
        code, result = run()
        result.pop("hydra_same_event", None)
        try:
            self._json(code, result)
        except OSError:
            pass  # the caller already left

    def _inventory_post(self, path: str) -> None:
        """Settings → Inventory upload / remove (super admins, same Origin, size limit)."""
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
        """Settings → Users actions (super admins) and changing your own password."""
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

    def _internal_llm(self, path: str) -> None:
        """Cloud AI relay (test phase, AI_CLOUD=on): HolmesGPT's model calls go to the cloud through the request brake."""
        key = read_secret("holmes_api_key")
        given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if not key or not hmac.compare_digest(given.encode(), key.encode()):
            self._json(401, {"error": "API key required"})
            return
        if not llm_relay.cloud_on():
            self._json(503, {"error": {"message": "cloud AI is off (hydra ai cloud)", "code": 503}})
            return
        body = None
        if self.command == "POST":
            data = self._read_json(LLM_MAX_BODY)
            if data is None:
                return
            body = json.dumps(data).encode()

        def head(code: int, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()

        def write(chunk: bytes) -> None:
            self.wfile.write(chunk)
            self.wfile.flush()
        self.close_connection = True
        try:
            llm_relay.forward(path, body, head, write)
        except OSError:
            pass  # HolmesGPT left (the analysis was stopped)

    def _api_key_ok(self) -> bool:
        """Internal calls (hydra-intake, CLI): the HolmesGPT API key; sends 401 itself."""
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
            res: dict[str, Any] = {"investigations": ai_list(), "max_run_minutes": AI_MAX_RUN_S // 60}
            if _qs(self.path).get("results") == "1":     # hydra ai report: how analyses ended, how long
                res["results"] = ai_results()
            self._json(200, res)
            return
        body = self._read_json(8192)
        if body is None:
            return
        reason = str(body.get("reason") or "stopped by an administrator")[:120]
        self._json(200, {"stopped": ai_stop_all(reason)})

    def _rating(self) -> None:
        """Stars and a note for an AI analysis (same Origin; host and alert name from the portal's own list)."""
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
        ticket = _HOLMES_SLOTS.ticket(priority(person=True))
        try:
            t_wait = time.time()
            while not _HOLMES_SLOTS.acquire(ticket, timeout=3):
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
            else:
                _HOLMES_SLOTS.cancel(ticket)

    def _method_not_allowed(self) -> None:
        """PUT, DELETE, PATCH: not used by the portal → 405."""
        self._send(int(HTTPStatus.METHOD_NOT_ALLOWED), b"method not allowed\n", "text/plain")

    do_PUT = do_DELETE = do_PATCH = _method_not_allowed  # noqa: N815
