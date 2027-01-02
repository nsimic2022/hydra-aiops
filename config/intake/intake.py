"""Hydra intake — receives the Zabbix alerts and hands them on.

What it does with every message of the "Hydra" Zabbix media type (problem, update, recovery):
  1. checks the webhook key (Docker secret), answers 202 at once and keeps the message on disk
     (SQLite in /data), so Zabbix never waits and nothing is lost when the portal restarts;
  2. drops exact repeats (the same event in the same state);
  3. archives every state change in hydra.alert_events through Vector 8689 (MTTR, INCIDENTS);
  4. for a NEW problem at AI_MIN_SEVERITY or above (default Warning: Warning, Average, High, Disaster),
     asks the portal for the AI analysis (POST /internal/ask,
     asynchronous: the portal does the analysis, the report and the email); load test hosts
     (Zabbix tag environment=loadtest) go the same way, the portal limits them;
  5. when the portal does not take the question for INTAKE_ASK_GIVE_UP_MINUTES, emails
     "AI analysis FAILED" with the alert, so the alert never goes unnoticed.

Only Python's standard library. The rows and the emails are built by the portal's own code
(zabbix_events.py, alert_notify.py, mounted read-only), so the two never disagree.
Read-only towards everything outside Hydra: it only receives, and writes to Vector and the portal.

Commands (docker compose exec intake python /app/intake.py …):
  serve (default) · purge-loadtest (delete what is stored of load test alerts) · count-loadtest
"""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

sys.path.insert(0, os.environ.get("HYDRA_PORTAL_CODE", "/portal"))
from alert_notify import message, prompt_fields, recipients, send_retrying  # noqa: E402  (the portal's code)
from core import ENV, read_secret  # noqa: E402
from zabbix_events import _LEVELS, alert_row, write_alert_rows  # noqa: E402

PORT = int(ENV("INTAKE_PORT", "8090") or 8090)
DATA = ENV("INTAKE_DATA_DIR", "/data")
PORTAL = ENV("PORTAL_URL", "http://portal:8080").rstrip("/")
GIVE_UP = float(ENV("INTAKE_ASK_GIVE_UP_MINUTES", "15") or 15) * 60
# After the portal took an alert (202): how long intake waits for "done" before the FAILED email. Longer than the
# portal's own limits (queue 45 min + a run of AI_MAX_RUN_MINUTES), so it fires only when something is stuck.
RESULT_WAIT = float(ENV("INTAKE_RESULT_WAIT_MINUTES", "90") or 90) * 60
CHECK_EVERY = 60                      # seconds between two "is it finished?" questions to the portal
ARCHIVE_GIVE_UP = 24 * 3600
KEEP_DAYS = int(ENV("INTAKE_KEEP_DAYS", "30") or 30)
MAX_BODY = 256 * 1024
PATHS = ("/alerts/zabbix", "/alerts/event/zabbix", "/webhook/zabbix")   # the last two: older media types
QUESTION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alert_question.txt")

_DB_LOCK = threading.Lock()
_WAKE = threading.Event()
_DB: sqlite3.Connection | None = None


def log(text: str) -> None:
    print(f"[hydra-intake] {text}", flush=True)


# -----------------------------------------------------------------------------
# Storage: the last state of each event and the jobs still to do (survives restarts)
# -----------------------------------------------------------------------------
def db() -> sqlite3.Connection:
    global _DB
    if _DB is None:
        os.makedirs(DATA, exist_ok=True)
        con = sqlite3.connect(os.path.join(DATA, "intake.db"), check_same_thread=False, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("""CREATE TABLE IF NOT EXISTS events (event_id TEXT PRIMARY KEY, host TEXT, environment TEXT,
                       status TEXT, sig TEXT, asked INTEGER DEFAULT 0, updated REAL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT,
                       event_id TEXT, body TEXT, tries INTEGER DEFAULT 0, due REAL, created REAL)""")
        con.execute("CREATE INDEX IF NOT EXISTS jobs_due ON jobs (kind, due)")
        _DB = con
    return _DB


def is_loadtest(host: str, environment: str) -> bool:
    return environment.strip().lower() == "loadtest" or host.lower().startswith("lt-")


def webhook_key() -> str:
    """The key Zabbix sends (X-API-KEY)."""
    return read_secret("zabbix_webhook_key")


# -----------------------------------------------------------------------------
# The rule: which alerts go to the AI
# -----------------------------------------------------------------------------
def ai_floor() -> int:
    """Lowest Zabbix level the AI analyses (AI_MIN_SEVERITY: information … disaster; default warning)."""
    name = (ENV("AI_MIN_SEVERITY", "warning") or "warning").strip().lower().replace("_", " ")
    return _LEVELS.get({"info": "information", "notclassified": "not classified"}.get(name, name), 2)


def level(row: dict[str, str]) -> int:
    """The Zabbix level (0-5) of a row: the original name the media type sends, else the severity class."""
    name = row["zabbix_severity"].strip().lower()
    if name.isdigit():
        return min(5, int(name))
    if name in _LEVELS:
        return _LEVELS[name]
    return {"low": 0, "info": 1, "warning": 2, "high": 4, "critical": 5}.get(row["severity"], 1)


def wants_ai(row: dict[str, str]) -> bool:
    """A Zabbix problem that is open (firing) at AI_MIN_SEVERITY or above."""
    return row["status"] == "firing" and level(row) >= ai_floor()


def info_of(p: dict[str, Any], row: dict[str, str]) -> dict[str, str]:
    """The alert facts for the question, the report and the email (the portal's hydra_r_* fields)."""
    sev = str(p.get("zabbixSeverity") or p.get("severity") or "")
    t = row["event_time"][:19].replace(" ", "T")
    return {"name": row["alert_name"], "host": row["host"], "ip": row["host_ip"], "severity": sev, "time": t,
            "event": row["zabbix_event_id"], "trigger": row["zabbix_trigger_id"], "environment": row["environment"],
            "description": str(p.get("description") or ""), "fingerprint": row["alert_fingerprint"],
            "message": str(p.get("message") or "")}


class _Safe(dict):
    """Values for the question; a placeholder with no value becomes empty."""

    def __missing__(self, key: str) -> str:
        return ""


def ask_body(info: dict[str, str]) -> dict[str, str]:
    """The portal's /internal/ask body (the alert facts, hydra_r_* for the report, the question)."""
    with open(QUESTION, encoding="utf-8") as fh:
        question = fh.read().format_map(_Safe(prompt_fields(info)))   # fields cleaned: audit P3-14
    body = {"hydra_dedup": info["host"], "hydra_event": info["event"], "hydra_host": info["host"],
            "hydra_ip": info["ip"], "hydra_alert": info["name"], "hydra_env": info["environment"],
            "hydra_async": "yes", "ask": question}
    for f in ("name", "host", "ip", "severity", "time", "event", "trigger", "environment", "description",
              "fingerprint"):
        body[f"hydra_r_{f}"] = info[f]
    return body


def take(p: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """One webhook message → stored jobs. Returns the HTTP answer."""
    row = alert_row(p)
    eid = row["zabbix_event_id"]
    if not eid.isdigit():
        return 200, {"ok": True, "stored": False, "msg": "test message (no event id): not stored"}
    sig = "|".join((row["status"], row["update_action"], row["event_ack"], row["severity"]))
    now = time.time()
    with _DB_LOCK:
        con = db()
        old = con.execute("SELECT sig, asked FROM events WHERE event_id=?", (eid,)).fetchone()
        if old and old[0] == sig:
            return 202, {"ok": True, "duplicate": True}
        ask = wants_ai(row) and not (old and old[1])
        con.execute("BEGIN")
        con.execute("INSERT INTO events (event_id, host, environment, status, sig, asked, updated) VALUES (?,?,?,?,?,?,?) "
                    "ON CONFLICT(event_id) DO UPDATE SET status=excluded.status, sig=excluded.sig, "
                    "asked=MAX(events.asked, excluded.asked), updated=excluded.updated",
                    (eid, row["host"], row["environment"], row["status"], sig, int(ask), now))
        con.execute("INSERT INTO jobs (kind, event_id, body, due, created) VALUES ('archive',?,?,?,?)",
                    (eid, json.dumps(row, ensure_ascii=False), now, now))
        if ask:
            info = info_of(p, row)
            con.execute("INSERT INTO jobs (kind, event_id, body, due, created) VALUES ('ask',?,?,?,?)",
                        (eid, json.dumps({"info": info, "body": ask_body(info)}, ensure_ascii=False), now, now))
        con.execute("COMMIT")
    _WAKE.set()
    return 202, {"ok": True, "stored": True, "ai": ask}


# -----------------------------------------------------------------------------
# Workers: archive (Vector) and ask (portal), each with its own retry, so one never blocks the other
# -----------------------------------------------------------------------------
def post_ask(body: dict[str, str]) -> int:
    req = urllib.request.Request(f"{PORTAL}/internal/ask", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "X-API-Key": read_secret("holmes_api_key")})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read(4096)
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def ask_status(event: str) -> str:
    """The portal's answer for an alert it took: accepted | done | unknown, or "error" when it cannot be asked."""
    req = urllib.request.Request(f"{PORTAL}/internal/ask/status?event={urllib.parse.quote(event)}",
                                 headers={"X-API-Key": read_secret("holmes_api_key")})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return str(json.loads(resp.read(4096) or b"{}").get("state") or "error")
    except (OSError, ValueError):
        return "error"


def failed_email(info: dict[str, str], why: str) -> None:
    loadtest = is_loadtest(info["host"], info["environment"])
    subject, text = message(info, None, loadtest)

    def logged(ok: bool, detail: str) -> None:
        log(f"event {info['event']} ({info['host']}): no AI analysis ({why}) — "
            + ("FAILED email sent" if ok else f"the FAILED email was not sent: {detail}"))
    send_retrying(recipients(loadtest), subject, text, logged)


def run_job(kind: str, body: dict[str, Any], age: float) -> bool:
    """True = done (or given up), False = try again later."""
    if kind == "archive":
        try:
            write_alert_rows([body])
            return True
        except OSError as exc:
            if age > ARCHIVE_GIVE_UP:
                log(f"event {body.get('zabbix_event_id')}: Vector did not take it for a day — dropped ({exc})")
                return True
            return False
    event = str(body.get("body", {}).get("hydra_event") or "")
    if body.get("accepted_at"):
        # the portal took it: the job stays until the portal says "done" (a portal restart loses nothing; audit P5-05)
        state = ask_status(event)
        if state == "done":
            return True
        if state == "unknown":
            log(f"event {event}: the portal no longer knows it (restarted?) — handing it over again")
            body.pop("accepted_at", None)
        else:                                      # accepted (still working) or the portal cannot be asked
            if time.time() - float(body["accepted_at"]) > RESULT_WAIT:
                failed_email(body["info"], f"no result from the portal {int(RESULT_WAIT // 60)} min after it took the alert")
                return True
            body["_due_in"] = CHECK_EVERY
            return False
    try:
        code = post_ask(body["body"])
    except OSError as exc:
        code, why = 0, str(exc)
    else:
        why = f"HTTP {code}"
    if 200 <= code < 300:
        if not event:
            return True
        body["accepted_at"] = time.time()
        body["_due_in"] = CHECK_EVERY
        return False
    if code in (400, 401, 403, 413):
        failed_email(body["info"], why)       # will never work: tell people now
        return True
    if age > GIVE_UP:
        failed_email(body["info"], why)
        return True
    return False


def worker(kind: str) -> None:
    while True:
        with _DB_LOCK:
            job = db().execute("SELECT id, body, tries, created FROM jobs WHERE kind=? AND due<=? ORDER BY id LIMIT 1",
                               (kind, time.time())).fetchone()
        if not job:
            _WAKE.wait(5)
            _WAKE.clear()
            continue
        jid, raw, tries, created = job
        body = json.loads(raw)
        try:
            done = run_job(kind, body, time.time() - created)
        except Exception as exc:  # noqa: BLE001 — a broken job must not stop the worker
            log(f"{kind} job {jid}: {exc!r} — dropped")
            done = True
        with _DB_LOCK:
            if done:
                db().execute("DELETE FROM jobs WHERE id=?", (jid,))
            else:
                wait = body.pop("_due_in", None) or min(60, 5 * 2 ** min(tries, 4))
                db().execute("UPDATE jobs SET tries=tries+1, due=?, body=? WHERE id=?",
                             (time.time() + wait, json.dumps(body, ensure_ascii=False), jid))


def housekeeping() -> None:
    while True:
        time.sleep(3600)
        with _DB_LOCK:
            n = db().execute("DELETE FROM events WHERE updated < ?", (time.time() - KEEP_DAYS * 86400,)).rowcount
        if n:
            log(f"{n} event(s) older than {KEEP_DAYS} days forgotten")


def queue_state() -> dict[str, Any]:
    with _DB_LOCK:
        con = db()
        pend = dict(con.execute("SELECT kind, COUNT(*) FROM jobs GROUP BY kind").fetchall())
        oldest = con.execute("SELECT MIN(created) FROM jobs").fetchone()[0]
        last = con.execute("SELECT MAX(updated) FROM events").fetchone()[0]
        events = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    return {"ok": True, "pending_archive": pend.get("archive", 0), "pending_ai": pend.get("ask", 0),
            "oldest_pending_s": round(time.time() - oldest) if oldest else 0,
            "last_alert_s": round(time.time() - last) if last else None, "events": events}


# -----------------------------------------------------------------------------
# HTTP
# -----------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "hydra-intake"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # the access log stays quiet
        return

    def _json(self, code: int, obj: dict[str, Any]) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._json(200, queue_state())
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] not in PATHS:
            self._json(404, {"error": "not found"})
            return
        key = webhook_key()
        given = self.headers.get("X-API-KEY") or ""
        if not key or not hmac.compare_digest(given.encode(), key.encode()):
            self._json(401, {"error": "API key required"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._json(413, {"error": "request is empty or too large"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self._json(400, {"error": "invalid JSON"})
            return
        try:
            code, res = take(body)
        except sqlite3.Error as exc:
            log(f"could not store event {body.get('id')}: {exc}")
            code, res = 503, {"error": "could not store the alert, Zabbix will send it again"}
        self._json(code, res)


def purge_loadtest(count_only: bool) -> int:
    with _DB_LOCK:
        con = db()
        ids = [r[0] for r in con.execute("SELECT event_id FROM events WHERE environment='loadtest' OR host LIKE 'lt-%'")]
        jobs = 0
        if ids:
            marks = ",".join("?" * len(ids))
            jobs = con.execute(f"SELECT COUNT(*) FROM jobs WHERE event_id IN ({marks})", ids).fetchone()[0]
            if not count_only:
                con.execute("BEGIN")
                con.execute(f"DELETE FROM jobs WHERE event_id IN ({marks})", ids)
                con.execute(f"DELETE FROM events WHERE event_id IN ({marks})", ids)
                con.execute("COMMIT")
    print(f"{'' if count_only else 'deleted: '}{len(ids)} load test event(s), {jobs} pending job(s)")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "serve"
    if cmd in ("purge-loadtest", "count-loadtest"):
        return purge_loadtest(cmd == "count-loadtest")
    if cmd != "serve":
        print(__doc__)
        return 2
    db()
    for kind in ("archive", "ask"):
        threading.Thread(target=worker, args=(kind,), name=f"intake-{kind}", daemon=True).start()
    threading.Thread(target=housekeeping, name="intake-housekeeping", daemon=True).start()
    st = queue_state()
    log(f"listening on :{PORT}; waiting: {st['pending_archive']} archive, {st['pending_ai']} AI")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
