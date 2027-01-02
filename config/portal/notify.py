"""Hydra portal — notify: who is told about an analysed alert (runtime/notify/notify.conf: email rules by level, host group,
host, days and hours; webhooks to other tools), the delivery log of every email and webhook, and the CSV export of the
INTEGRATIONS tab. Read-only in the portal: the rules are edited on the server (hydra notify edit), webhook addresses are
a Docker secret (hydra notify webhook add) because they often carry a token."""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import os
import re
import shlex
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import ENV, _ch_query, build_ssl_context, read_secret

LEVELS = {"not classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4, "disaster": 5}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KEYS = {"level", "group", "host", "days", "hours", "to", "name"}
_LOG_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"mtime": None, "rules": [], "errors": []}


def conf_path() -> str:
    """The rules file (runtime/notify/notify.conf on the server, mounted read-only)."""
    return ENV("HYDRA_NOTIFY_CONF", "/hydra/notify/notify.conf")


def log_path() -> str:
    """The delivery log (JSON lines in the portal's own data folder, newest at the end)."""
    return os.path.join(ENV("PORTAL_DATA_DIR", "/hydra/portal-data"), "deliveries.jsonl")


def level_of(text: str) -> int:
    """A Zabbix level name (any case) as a number; unknown = 0."""
    return LEVELS.get(str(text or "").strip().lower(), 0)


def _days(text: str) -> set[int] | None:
    """mon-fri, sat,sun, mon,wed,fri → weekday numbers (Monday = 0); None = not understood."""
    out: set[int] = set()
    for part in text.lower().split(","):
        a, _, b = part.strip().partition("-")
        if a not in DAYS or (b and b not in DAYS):
            return None
        i, j = DAYS.index(a), DAYS.index(b or a)
        out.update(range(i, j + 1) if i <= j else list(range(i, 7)) + list(range(0, j + 1)))
    return out


def _hours(text: str) -> tuple[int, int] | None:
    """08-16 → (8, 16): from 08:00 up to 15:59; 22-06 runs over midnight. None = not understood."""
    a, _, b = text.partition("-")
    if not (a.isdigit() and b.isdigit()):
        return None
    h1, h2 = int(a), int(b)
    return (h1, h2) if 0 <= h1 <= 24 and 0 <= h2 <= 24 and h1 != h2 else None


def parse(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The rules file → rules and plain-words errors (a wrong line is left out, the others still count)."""
    rules: list[dict[str, Any]] = []
    errors: list[str] = []
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            errors.append(f"line {no}: unclosed quote")
            continue
        kind, opts, bad = words[0].lower(), {}, ""
        for w in words[1:]:
            k, eq, v = w.partition("=")
            k = k.lower()
            if not eq or k not in KEYS:
                bad = f"'{w}' is not key=value ({', '.join(sorted(KEYS))})"
                break
            opts[k] = v.strip()
        if kind not in ("email", "webhook"):
            bad = bad or f"'{words[0]}' — a rule starts with email or webhook"
        rule: dict[str, Any] = {"line": no, "kind": kind, "text": line[:300], "level": 0, "group": opts.get("group", ""),
                                "host": opts.get("host", ""), "days": None, "hours": None, "to": [], "name": ""}
        if not bad and "level" in opts:
            if opts["level"].lower() not in LEVELS:
                bad = f"level '{opts['level']}' (information, warning, average, high, disaster)"
            rule["level"] = level_of(opts["level"])
        if not bad and "days" in opts:
            rule["days"] = _days(opts["days"])
            bad = "" if rule["days"] else f"days '{opts['days']}' (e.g. mon-fri or sat,sun)"
        if not bad and "hours" in opts:
            rule["hours"] = _hours(opts["hours"])
            bad = "" if rule["hours"] else f"hours '{opts['hours']}' (e.g. 08-16 or 22-06)"
        if not bad and kind == "email":
            rule["to"] = [a.strip() for a in opts.get("to", "").split(",") if a.strip()]
            wrong = [a for a in rule["to"] if "@" not in a or any(c in a for c in " <>\"'")]
            bad = ("an email rule needs to=address,address" if not rule["to"]
                   else f"not an email address: {wrong[0]}" if wrong else "")
        if not bad and kind == "webhook":
            rule["name"] = opts.get("name", "")
            bad = "" if rule["name"] else "a webhook rule needs name=<webhook> (hydra notify webhook add <name>)"
        if bad:
            errors.append(f"line {no}: {bad}")
        else:
            rules.append(rule)
    return rules, errors


def rules() -> tuple[list[dict[str, Any]], list[str]]:
    """The rules, read again only when the file changed (hydra notify edit needs no restart)."""
    try:
        mtime = os.stat(conf_path()).st_mtime
    except OSError:
        return [], []
    if _CACHE["mtime"] != mtime:
        try:
            with open(conf_path(), encoding="utf-8") as fh:
                _CACHE["rules"], _CACHE["errors"] = parse(fh.read(200_000))
        except (OSError, UnicodeDecodeError):
            _CACHE["rules"], _CACHE["errors"] = [], ["the file cannot be read"]
        _CACHE["mtime"] = mtime
    return _CACHE["rules"], _CACHE["errors"]


def webhooks() -> dict[str, dict[str, str]]:
    """Webhooks from the secret notify_webhooks: one per line, 'name url [text|json]'."""
    out: dict[str, dict[str, str]] = {}
    for line in read_secret("notify_webhooks").splitlines():
        parts = line.split()
        if len(parts) >= 2 and not parts[0].startswith("#") and parts[1].startswith(("https://", "http://")):
            out[parts[0]] = {"url": parts[1], "format": parts[2] if len(parts) > 2 and parts[2] in ("text", "json") else "text"}
    return out


def matches(rule: dict[str, Any], severity: str, host: str, groups: list[str], now: time.struct_time) -> bool:
    """Does one rule cover this alert at this time (level, host, host group, day, hour)?"""
    if level_of(severity) < rule["level"]:
        return False
    if rule["host"] and not fnmatch.fnmatchcase(host.lower(), rule["host"].lower()):
        return False
    if rule["group"] and not any(fnmatch.fnmatchcase(g.lower(), rule["group"].lower()) for g in groups):
        return False
    if rule["days"] is not None and now.tm_wday not in rule["days"]:
        return False
    if rule["hours"] is not None:
        a, b = rule["hours"]
        inside = a <= now.tm_hour < b if a < b else (now.tm_hour >= a or now.tm_hour < b)
        if not inside:
            return False
    return True


def plan(severity: str, host: str, groups: list[str], now: float | None = None) -> dict[str, Any]:
    """Who is told about one alert: the email addresses (MAIL_TO when no email rule matches) and the webhooks."""
    t = time.localtime(now if now is not None else time.time())
    rs, _ = rules()
    hit = [r for r in rs if matches(r, severity, host, groups, t)]
    to: list[str] = []
    for r in hit:
        to += [a for a in r["to"] if a.lower() not in {x.lower() for x in to}]
    fallback = not any(r["kind"] == "email" for r in hit)
    if fallback:
        to = [a.strip() for a in ENV("MAIL_TO", "").split(",") if "@" in a.strip()]
    hooks = list(dict.fromkeys(r["name"] for r in hit if r["kind"] == "webhook"))
    return {"to": to, "fallback": fallback, "webhooks": hooks, "lines": [r["line"] for r in hit]}


def log(channel: str, target: str, info: dict[str, str], subject: str, ok: bool, detail: str = "") -> None:
    """One line in the delivery log (no message text, no secrets); the log keeps about the last 10 000 lines."""
    row = {"t": int(time.time()), "channel": channel, "to": target[:500], "event": info.get("event", ""),
           "host": info.get("host", ""), "severity": info.get("severity", ""), "subject": subject[:300],
           "ok": ok, "detail": detail[:300]}
    path = log_path()
    try:
        with _LOG_LOCK:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[hydra-portal] delivery log not written: {type(exc).__name__}", flush=True)


def deliveries(limit: int = 300) -> list[dict[str, Any]]:
    """The newest deliveries first."""
    rows: list[dict[str, Any]] = []
    for p in (log_path(), log_path() + ".1"):
        try:
            with open(p, encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
            if len(rows) >= limit:
                return rows
    return rows


_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]*)[^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]*)[^)]*\)")
_URL = re.compile(r"(?i)\b(?:https?|ftp)://[^\s<>()\[\]\"']+")


def chat_safe(text: str) -> str:
    """AI text for a chat or ticket tool (audit P3-15): a chat client loads images and link previews by itself, so
    an injected markdown image or link could carry data out in its address. Images are dropped, markdown links keep
    their words only, and a bare address stays only when it points to Hydra's own domain."""
    domain = ENV("HYDRA_DOMAIN", "").lower().strip(".")

    def own(url: str) -> bool:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return bool(domain) and (host == domain or host.endswith("." + domain))
    out = _MD_IMAGE.sub(lambda m: f"[image removed: {m.group(1)}]" if m.group(1) else "[image removed]", str(text or ""))
    out = _MD_LINK.sub(lambda m: m.group(1) if not own(m.group(2)) else m.group(0), out)
    return _URL.sub(lambda m: m.group(0) if own(m.group(0)) else "[link removed]", out)


def post_webhook(name: str, info: dict[str, str], subject: str, text: str, analysis: str) -> tuple[bool, str]:
    """POST one alert to a webhook: format text = {"text": …} (Mattermost, Slack, Rocket.Chat, Teams incoming
    webhooks), json = every alert field and the analysis. (ok, short answer); never raises."""
    hook = webhooks().get(name)
    if not hook:
        return False, f"no webhook '{name}' (hydra notify webhook add {name})"
    portal = f"https://portal.{ENV('HYDRA_DOMAIN', '')}"
    if hook["format"] == "json":
        body = {"source": "hydra-aiops", "subject": chat_safe(subject), "portal": portal, "analysis": chat_safe(analysis[:20000]),
                **{k: info.get(k, "") for k in ("name", "host", "ip", "severity", "time", "event", "trigger", "environment")}}
    else:
        # no link or media previews either (Slack and Mattermost honour these; others ignore them)
        body = {"text": chat_safe(f"{subject}\n\n{text[:3500]}"), "unfurl_links": False, "unfurl_media": False}
    req = urllib.request.Request(hook["url"], data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "hydra-aiops"})
    try:
        with urllib.request.urlopen(req, timeout=15, context=build_ssl_context(True)) as resp:
            return True, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, f"{type(exc).__name__}: {getattr(exc, 'reason', '') or exc}"[:200]


def _when(rule: dict[str, Any]) -> str:
    """Days and hours of a rule in short words: 'mon,tue,wed,thu,fri 08:00–16:00', or 'always'."""
    parts = []
    if rule["days"] is not None:
        parts.append(",".join(DAYS[d] for d in sorted(rule["days"])))
    if rule["hours"] is not None:
        parts.append(f"{rule['hours'][0]:02d}:00–{rule['hours'][1]:02d}:00")
    return " ".join(parts) or "always"


def view() -> dict[str, Any]:
    """The INTEGRATIONS tab: rules with errors, webhooks (name and server only), the default addresses, the log."""
    rs, errors = rules()
    hooks = webhooks()
    used = {r["name"] for r in rs if r["kind"] == "webhook"}
    return {
        "file": "runtime/notify/notify.conf",
        "rules": [{"line": r["line"], "kind": r["kind"], "text": r["text"],
                   "level": next((k for k, v in LEVELS.items() if v == r["level"] and v), "every"),
                   "group": r["group"] or "every", "host": r["host"] or "every",
                   "when": _when(r),
                   "to": r["to"], "name": r["name"],
                   "missing": r["kind"] == "webhook" and r["name"] not in hooks} for r in rs],
        "errors": errors,
        "webhooks": [{"name": n, "server": urllib.parse.urlsplit(h["url"]).hostname or "", "format": h["format"],
                      "used": n in used} for n, h in sorted(hooks.items())],
        "mail_to": [a.strip() for a in ENV("MAIL_TO", "").split(",") if "@" in a.strip()],
        "loadtest_email": [a.strip() for a in ENV("LOADTEST_EMAIL", "").split(",") if "@" in a.strip()],
        "smtp": bool(ENV("SMTP_HOST", "")),
        "deliveries": deliveries(),
    }


def _cell(v: Any) -> str:
    """A CSV cell that a spreadsheet will not run as a formula."""
    s = str(v if v is not None else "")
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def export_csv(days_text: str) -> tuple[int, bytes | dict[str, Any]]:
    """Incidents of the last N days (1-90) with their newest AI analysis, as CSV (Excel opens it: UTF-8 with BOM)."""
    try:
        days = max(1, min(90, int(days_text or 7)))
    except ValueError:
        return 400, {"error": "days is a number from 1 to 90"}
    k = "(received_at, event_time)"
    rows = _ch_query(f"""SELECT e.ev AS ev, e.nm AS nm, e.hst AS hst, e.ipa AS ipa, e.zsev AS zsev, e.envi AS envi,
        e.st AS st, e.started AS started, e.last AS last, r.analysis AS analysis, r.model AS model
        FROM (SELECT zabbix_event_id AS ev, argMax(alert_name, {k}) AS nm, argMax(host, {k}) AS hst,
                     argMax(host_ip, {k}) AS ipa, argMax(zabbix_severity, {k}) AS zsev, argMax(environment, {k}) AS envi,
                     argMax(status, {k}) AS st, toUnixTimestamp(min(event_time)) AS started,
                     toUnixTimestamp(max(event_time)) AS last
              FROM hydra.alert_events
              WHERE received_at > now() - toIntervalDay({{days:UInt8}}) AND match(zabbix_event_id, '^[0-9]+$')
              GROUP BY zabbix_event_id) AS e
        LEFT JOIN (SELECT zabbix_event_id AS ev, argMax(ai_analysis, created_at) AS analysis,
                          argMax(ai_model, created_at) AS model
                   FROM hydra.ai_reports WHERE created_at > now() - toIntervalDay({{days:UInt8}})
                   GROUP BY zabbix_event_id) AS r ON r.ev = e.ev
        ORDER BY e.last DESC LIMIT 50000 FORMAT JSON""", {"days": str(days)})
    if rows is None:
        return 503, {"error": "ClickHouse is not available"}
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["event", "started_utc", "last_change_utc", "status", "severity", "host", "ip", "problem", "environment",
                "ai_model", "ai_analysis"])
    for r in rows:
        w.writerow([_cell(x) for x in (
            r["ev"], time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(int(r["started"]))),
            time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(int(r["last"]))), r["st"], r["zsev"], r["hst"], r["ipa"],
            r["nm"], r["envi"], r.get("model") or "", (r.get("analysis") or "")[:30000])])
    return 200, out.getvalue().encode("utf-8-sig")


def main(argv: list[str]) -> int:
    """hydra notify (in the portal container): check | plan <level> <host> [group…] | test <webhook>."""
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "check":
        rs, errors = rules()
        print(f"{conf_path()}: {len(rs)} rule(s)")
        for r in rs:
            who = ", ".join(r["to"]) if r["kind"] == "email" else f"webhook {r['name']}"
            print(f"  line {r['line']:>3}  {r['kind']:<7} {_when(r):<22} -> {who}")
        hooks = webhooks()
        for r in rs:
            if r["kind"] == "webhook" and r["name"] not in hooks:
                errors.append(f"line {r['line']}: webhook '{r['name']}' is not added (hydra notify webhook add {r['name']})")
        for e in errors:
            print(f"! {e}")
        mail_to = ENV("MAIL_TO", "")
        print(f"When no email rule matches: MAIL_TO = {mail_to or '(empty — nobody)'}")
        return 1 if errors else 0
    if cmd == "plan" and len(argv) >= 4:
        p = plan(argv[2], argv[3], argv[4:])
        print(f"email to: {', '.join(p['to']) or '(nobody)'}{'  (MAIL_TO: no email rule matched)' if p['fallback'] else ''}")
        print(f"webhooks: {', '.join(p['webhooks']) or '(none)'}   rules used: {p['lines'] or '-'}")
        return 0
    if cmd == "test" and len(argv) >= 3:
        info = {"name": "Hydra test message", "host": "hydra-test", "ip": "", "severity": "Information",
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "", "trigger": "", "environment": ""}
        subject = "[Hydra] test message (hydra notify test)"
        ok, detail = post_webhook(argv[2], info, subject, "This is a test from Hydra AIOps. Nothing is wrong.", "")
        log("webhook", argv[2], info, subject, ok, detail)
        print(("+ sent: " if ok else "x not sent: ") + detail)
        return 0 if ok else 1
    print("Usage: notify.py check | plan <level> <host> [group…] | test <webhook>")
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv))
