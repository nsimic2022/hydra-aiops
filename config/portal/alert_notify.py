"""Hydra portal — alert_notify: the report and the email of a Zabbix alert, once its AI analysis is done.

hydra-intake hands an alert to the portal and gets "accepted" at once (hydra_async), so nothing waits
for the AI. The analysis runs in the portal's AI queue; when it ends, this module archives the report
in hydra.ai_reports (Vector 8688), emails it (or "AI analysis FAILED") to whom notify.conf names (MAIL_TO when no
rule matches; load test: LOADTEST_EMAIL), calls the matching webhooks and logs every delivery (INTEGRATIONS).
hydra-intake uses the same message() and send_email() for its own FAILED email (to MAIL_TO).
"""
from __future__ import annotations

import base64
import json
import re
import smtplib
import ssl
import threading
import time
import urllib.request
from email.message import EmailMessage
from typing import Any

import notify                 # notify.py: who is told (notify.conf rules, webhooks) and the delivery log
from core import ENV, read_secret

# The answer Hydra gives when Zabbix closed the problem while the AI was still working (holmes.py)
_CLOSED = re.compile(r"_?AI analysis (stopped|skipped):")

# The fields hydra-intake sends with an asynchronous question (flat strings)
FIELDS = ("name", "host", "ip", "severity", "time", "event", "trigger", "environment", "description", "fingerprint")


def report_info(body: dict[str, Any]) -> dict[str, str]:
    """Takes the hydra_r_* fields out of the question (they must not reach HolmesGPT)."""
    return {f: str(body.pop(f"hydra_r_{f}", "") or "")[:4000] for f in FIELDS}


def recipients(loadtest: bool) -> list[str]:
    """Who gets the email: MAIL_TO, or LOADTEST_EMAIL only for a load test host (empty = nobody)."""
    raw = ENV("LOADTEST_EMAIL", "") if loadtest else ENV("MAIL_TO", "")
    return [a.strip() for a in raw.split(",") if "@" in a.strip()]


def archive(info: dict[str, str], result: dict[str, Any], loadtest: bool) -> None:
    """The report into hydra.ai_reports."""
    calls = "".join(f"{t.get('tool_name', '')} — {t.get('description', '')}\n" for t in result.get("tool_calls") or [])
    body = {"alert_fingerprint": info["fingerprint"], "alert_name": info["name"], "alert_source": "zabbix",
            "zabbix_event_id": info["event"], "zabbix_trigger_id": info["trigger"], "host": info["host"],
            "host_ip": info["ip"], "severity": info["severity"], "environment": info["environment"],
            "alert_started_at": info["time"], "alert_description": info["description"],
            "ai_analysis": str(result.get("analysis") or ""), "ai_model": _model(), "ai_tool_calls": calls,
            "notified_to": ",".join(recipients(loadtest))}
    auth = base64.b64encode(f"hydra:{read_secret('vector_ingest_password')}".encode()).decode()
    req = urllib.request.Request(ENV("VECTOR_REPORTS_URL", "http://vector:8688/"),
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read(1024)


def _model() -> str:
    """The model that answered (the cloud model while the test-phase cloud AI is on)."""
    if ENV("AI_CLOUD", "off").strip().lower() in ("on", "true", "1", "yes") and ENV("AI_CLOUD_MODEL", ""):
        return ENV("AI_CLOUD_MODEL", "")
    return ENV("AI_LLM_MODEL", "")


def plain(text: str) -> str:
    """The analysis (Markdown) as plain email text: headings in capitals, no _ * ` marks, bullets kept."""
    out = []
    for line in str(text or "").splitlines():
        h = re.match(r"^\s*#{1,6}\s+(.*)$", line)
        if h:
            title = re.sub(r"[*_`]", "", h.group(1)).strip()
            out += ["", title.upper(), "-" * min(60, len(title))]
            continue
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = re.sub(r"(?<![\w/])_(.+?)_(?![\w/])", r"\1", line)
        line = re.sub(r"`([^`]*)`", r"\1", line)
        out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def message(info: dict[str, str], result: dict[str, Any] | None, loadtest: bool) -> tuple[str, str]:
    """Subject and text of the email (result None = the analysis failed)."""
    tag = " LOAD TEST" if loadtest else ""
    head = f"{info['severity']} | {info['host']} | {info['name']}"
    domain = ENV("HYDRA_DOMAIN", "")
    links = f"Hydra:  https://portal.{domain}\nZabbix: {ENV('ZABBIX_WEB_URL', '')}\n"
    if result is None:
        return (f"[Hydra{tag}] {head} (AI analysis FAILED)",
                "The AI analysis for this alert failed (the AI server or a data source is unavailable).\n"
                "The alert was still received and is in Hydra (INCIDENTS) — please triage it manually.\n\n"
                f"Alert:        {info['name']}\nHost:         {info['host']} ({info['ip']})\n"
                f"Severity:     {info['severity']}\nTime:         {info['time']}\nZabbix event: {info['event']}\n"
                f"Description:  {info['description']}\n\n{links}\n-- Hydra AIOps (automatic message)\n")
    line = "=" * 60
    return (f"[Hydra AI{tag}] {head}",
            f"{line}\n HYDRA AIOps — AI incident analysis\n{line}\n"
            f"Alert:        {info['name']}\nHost:         {info['host']} ({info['ip']})\n"
            f"Severity:     {info['severity']}\nTime:         {info['time']}\nZabbix event: {info['event']}\n\n"
            f"{plain(result.get('analysis') or '')}\n\n{'-' * 60}\n{links}Model:  {_model()}\n\n"
            "Note: this analysis was produced by an AI with read-only access.\n"
            "Verify the findings before making any change to the infrastructure.\n\n"
            "-- Hydra AIOps (automatic message)\n")


def standby_copy() -> dict[str, Any]:
    """The last copy the standby server fetched (standby.sh serve writes runtime/backup/standby.json); {} = no standby.
    "stale": no good copy for twice STANDBY_SYNC_MINUTES (the standby would start with old data)."""
    if ENV("HYDRA_ROLE", "single") != "primary":
        return {}
    try:
        with open(ENV("HYDRA_STANDBY_STATUS", "/hydra/backup/standby.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    try:
        minutes = min(60, max(5, int(ENV("STANDBY_SYNC_MINUTES", "15") or 15)))
    except ValueError:
        minutes = 15
    age = int(time.time()) - int(data.get("time") or 0)
    data.update({"peer": data.get("peer") or ENV("STANDBY_PEER", ""), "minutes": minutes,
                 "stale": data.get("state") != "ok" or age > 2 * minutes * 60})
    return data


_STANDBY_TOLD = {"stale": False}


def standby_watch() -> None:
    """One email to MAIL_TO when the standby copy goes stale, one when it is current again (called every round)."""
    info = standby_copy()
    if not info or info["stale"] == _STANDBY_TOLD["stale"]:
        return
    _STANDBY_TOLD["stale"] = info["stale"]
    if info["stale"]:
        subject = f"[Hydra] Standby server {info['peer']}: no current copy"
        text = (f"The standby Hydra server {info['peer']} has not fetched a good copy for over {2 * info['minutes']} minutes.\n"
                f"Last: {info.get('state') or 'never'} — {info.get('message') or ''}\n\n"
                "If the primary is lost now, the standby would start with older data.\n"
                "On the standby: hydra standby pull   (and hydra standby status on both servers)\n\n"
                "-- Hydra AIOps (automatic message)\n")
    else:
        subject = f"[Hydra] Standby server {info['peer']}: copies are current again"
        text = "The standby server fetched a good copy again.\n\n-- Hydra AIOps (automatic message)\n"
    to = recipients(False)
    try:
        send_email(to, subject, text)
        notify.log("email", ", ".join(to), {"host": info["peer"]}, subject, bool(to), "" if to else "MAIL_TO is empty")
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        notify.log("email", ", ".join(to), {"host": info["peer"]}, subject, False, f"{type(exc).__name__}: {exc}")
        print(f"[hydra-portal] standby email not sent: {type(exc).__name__}: {exc}", flush=True)


# Characters a mail header must not hold: Python's email module refuses them (ValueError), so one of them in an
# alert name or host (CR, VT, FF, NEL, U+2028/2029, any C0/C1 control) would stop the whole email.
_HEADER_BAD = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def header_text(value: str) -> str:
    """A text safe for a mail header: every control and line-separator character becomes one space."""
    return " ".join(_HEADER_BAD.sub(" ", str(value or "")).split())


# Alert fields go into the AI question (audit P3-14): one line each, no control characters, no way to close the
# ALERT DATA block early, and a length limit per field (a huge Zabbix message must not push the rules out).
PROMPT_LIMITS = {"name": 255, "host": 255, "ip": 64, "severity": 32, "time": 40, "event": 32, "trigger": 32,
                 "environment": 64, "description": 1000, "message": 2000}


def prompt_text(value: Any, limit: int = 255) -> str:
    """One alert field as safe data for the AI question."""
    text = " ".join(_HEADER_BAD.sub(" ", str(value or "")).split())
    text = text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def prompt_fields(values: dict[str, Any]) -> dict[str, str]:
    """Every field the alert question uses, cleaned by prompt_text with its own limit."""
    return {k: prompt_text(values.get(k, ""), lim) for k, lim in PROMPT_LIMITS.items()}


def send_email(to: list[str], subject: str, text: str) -> None:
    """One email with Hydra's SMTP settings; nothing when SMTP is not set up."""
    host = ENV("SMTP_HOST", "")
    if not host or not to:
        return
    port = int(ENV("SMTP_PORT", "587") or 587)
    enc = (ENV("SMTP_ENCRYPTION", "TLS") or "TLS").upper()
    user = ENV("SMTP_USER", "")
    msg = EmailMessage()
    msg["Subject"] = header_text(subject)[:900]
    msg["From"] = f"Hydra AIOps <{ENV('MAIL_FROM', '') or user}>"
    msg["To"] = ", ".join(to)
    msg.set_content(str(text or "").replace("\x00", ""))
    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx) if enc == "SSL" else smtplib.SMTP(host, port, timeout=30)
    with smtp:
        if enc == "TLS":
            smtp.starttls(context=ctx)
        if user:
            smtp.login(user, read_secret("smtp_password"))
        smtp.send_message(msg)


def retry_minutes() -> list[float]:
    """EMAIL_RETRY_MINUTES (default "1,5,15"): the waits before each new try after an SMTP failure; "" = no retry."""
    out: list[float] = []
    for part in (ENV("EMAIL_RETRY_MINUTES", "1,5,15") or "").split(","):
        try:
            v = float(part)
        except ValueError:
            continue
        if 0 < v <= 240:
            out.append(v)
    return out[:6]


def send_retrying(to: list[str], subject: str, text: str, on_result: Any) -> bool:
    """Sends now; when the SMTP server fails, tries again after EMAIL_RETRY_MINUTES in the background (an SMTP
    outage no longer loses the email; audit P5-07). on_result(ok, detail) is called after every try.
    A message the mail library refuses (ValueError) is not tried again. True = sent on the first try."""
    waits = retry_minutes()

    def attempt(n: int) -> bool | None:
        try:
            send_email(to, subject, text)                  # does nothing when SMTP is not set up
            if not ENV("SMTP_HOST", ""):
                on_result(False, "SMTP is not set up (SMTP_HOST)")
                return None
            on_result(True, "accepted by the SMTP server" + (f" (try {n})" if n > 1 else ""))
            return True
        except ValueError as exc:
            on_result(False, f"ValueError: {exc}")
            return None
        except (OSError, smtplib.SMTPException) as exc:
            nxt = waits[n - 1] if n - 1 < len(waits) else None
            on_result(False, f"{type(exc).__name__}: {exc}" + (f" — next try in {nxt:g} min" if nxt else " — no more tries"))
            return False

    first = attempt(1)
    if first is False and waits:
        def later() -> None:
            for n, wait in enumerate(waits, 2):
                time.sleep(wait * 60)
                if attempt(n) is not False:
                    return
        threading.Thread(target=later, name="email-retry", daemon=True).start()
    return bool(first)


def finish(info: dict[str, str], code: int, result: dict[str, Any], loadtest: bool) -> None:
    """After the analysis: archive + email (or the FAILED email). Never raises: problems go to the portal log."""
    ok = code == 200
    try:
        if ok:
            archive(info, result, loadtest)
    except OSError as exc:
        print(f"[hydra-portal] report of event {info['event']} not archived: {exc}", flush=True)
    if ok and result.get("mail") == "no":
        return                              # load test: an alarm kind that was already analysed
    if ok and _CLOSED.match(str(result.get("analysis") or "")):
        return                              # closed in Zabbix before the AI finished: nothing to tell anyone
    subject, text = message(info, result if ok else None, loadtest)
    if loadtest:
        who = {"to": recipients(True), "webhooks": []}           # load test: LOADTEST_EMAIL only, no webhooks
    else:
        who = notify.plan(info.get("severity", ""), info.get("host", ""), host_groups(info))
    if who["to"]:
        def logged(ok: bool, detail: str) -> None:
            notify.log("email", ", ".join(who["to"]), info, subject, ok, detail)
            if not ok:
                print(f"[hydra-portal] email for event {info['event']} not sent: {detail}", flush=True)
        send_retrying(who["to"], subject, text, logged)
    elif not loadtest:
        notify.log("email", "", info, subject, False, "no address: no rule matched and MAIL_TO is empty")
    for name in who["webhooks"]:
        sent, detail = notify.post_webhook(name, info, subject, text, str((result or {}).get("analysis") or ""))
        notify.log("webhook", name, info, subject, sent, detail)


def host_groups(info: dict[str, str]) -> list[str]:
    """The alert host's Zabbix host groups for the group= rules (read-only API, cached); [] when Zabbix is away."""
    try:
        from skills_api import alert_facts   # here, not at the top: skills_api pulls in much more of the portal
        return alert_facts(info.get("host", ""), info.get("ip", ""), info.get("event", ""), info.get("name", ""))["zabbix_groups"]
    except Exception:  # noqa: BLE001  — an email must never fail because the groups are not known
        return []
