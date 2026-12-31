"""Hydra portal — alert_notify: the report and the email of a Keep alert, once its AI analysis is done.

Keep's AI workflow hands an alert to the portal and gets "accepted" at once (hydra_async), so
none of Keep's 4 workflow places waits for the AI. The analysis runs in the portal's AI queue;
when it ends, this module does what Keep's workflow used to do after the analysis:
  * archives the report in hydra.ai_reports (Vector 8688, the same fields as before);
  * emails it to the L2/L3 list (MAIL_TO), or for load test hosts to LOADTEST_EMAIL only;
  * when the analysis failed: the "AI analysis FAILED" email with the alert alone.
The texts are the same as Keep's templates, so the team sees no difference.
"""
from __future__ import annotations

import base64
import json
import re
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage
from typing import Any

from core import ENV, read_secret
import zammad_tickets

# The answer Hydra gives when Zabbix closed the problem while the AI was still working (holmes.py)
_CLOSED = re.compile(r"_?AI analysis (stopped|skipped):")

# The fields Keep's workflow sends with an asynchronous question (flat: Keep renders every value)
FIELDS = ("name", "host", "ip", "severity", "time", "event", "trigger", "environment", "description", "fingerprint")


def report_info(body: dict[str, Any]) -> dict[str, str]:
    """Takes the hydra_r_* fields out of Keep's question (they must not reach HolmesGPT)."""
    return {f: str(body.pop(f"hydra_r_{f}", "") or "")[:4000] for f in FIELDS}


def recipients(loadtest: bool) -> list[str]:
    """Who gets the email: MAIL_TO, or LOADTEST_EMAIL only for a load test host (empty = nobody)."""
    raw = ENV("LOADTEST_EMAIL", "") if loadtest else ENV("MAIL_TO", "")
    return [a.strip() for a in raw.split(",") if "@" in a.strip()]


def archive(info: dict[str, str], result: dict[str, Any], loadtest: bool) -> None:
    """The report into hydra.ai_reports, with the same fields Keep's archive action used."""
    calls = "".join(f"{t.get('tool_name', '')} — {t.get('description', '')}\n" for t in result.get("tool_calls") or [])
    body = {"alert_fingerprint": info["fingerprint"], "alert_name": info["name"], "alert_source": "zabbix",
            "zabbix_event_id": info["event"], "zabbix_trigger_id": info["trigger"], "host": info["host"],
            "host_ip": info["ip"], "severity": info["severity"], "environment": info["environment"],
            "alert_started_at": info["time"], "alert_description": info["description"],
            "ai_analysis": str(result.get("analysis") or ""), "ai_model": _model(), "ai_tool_calls": calls,
            "notified_to": ",".join(recipients(loadtest))}
    auth = base64.b64encode(f"keep:{read_secret('vector_ingest_password')}".encode()).decode()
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
    """Subject and text of the email (result None = the analysis failed), as Keep's templates."""
    tag = " LOAD TEST" if loadtest else ""
    head = f"{info['severity']} | {info['host']} | {info['name']}"
    domain = ENV("HYDRA_DOMAIN", "")
    links = f"Keep:   https://keep.{domain}\nZabbix: {ENV('ZABBIX_WEB_URL', '')}\n"
    ticket = zammad_tickets.ticket_for(info["event"])
    if ticket:
        links = f"Ticket: #{ticket['number']}  {ticket['url']}\n" + links
    if result is None:
        return (f"[Hydra{tag}] {head} (AI analysis FAILED)",
                "The AI analysis for this alert failed (the AI server or a data source is unavailable).\n"
                "The alert was still received and processed in Keep — please triage it manually.\n\n"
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


def send_email(to: list[str], subject: str, text: str) -> None:
    """One email with Hydra's SMTP settings (the same ones Keep uses); nothing when SMTP is not set up."""
    host = ENV("SMTP_HOST", "")
    if not host or not to:
        return
    port = int(ENV("SMTP_PORT", "587") or 587)
    enc = (ENV("SMTP_ENCRYPTION", "TLS") or "TLS").upper()
    user = ENV("SMTP_USER", "")
    msg = EmailMessage()
    msg["Subject"] = subject.replace("\n", " ")[:900]
    msg["From"] = f"Hydra AIOps <{ENV('MAIL_FROM', '') or user}>"
    msg["To"] = ", ".join(to)
    msg.set_content(text)
    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx) if enc == "SSL" else smtplib.SMTP(host, port, timeout=30)
    with smtp:
        if enc == "TLS":
            smtp.starttls(context=ctx)
        if user:
            smtp.login(user, read_secret("smtp_password"))
        smtp.send_message(msg)


def finish(info: dict[str, str], code: int, result: dict[str, Any], loadtest: bool) -> None:
    """After the analysis: archive + email (or the FAILED email). Never raises: problems go to the portal log."""
    ok = code == 200
    try:
        if ok:
            archive(info, result, loadtest)
    except OSError as exc:
        print(f"[hydra-portal] report of event {info['event']} not archived: {exc}", flush=True)
    if not (ok and result.get("mail") == "no"):
        # optional helpdesk: the analysis (or the failure) as an internal note on the incident's ticket
        zammad_tickets.on_analysis(info["event"], str(result.get("analysis") or result.get("error") or ""), ok)
    if ok and result.get("mail") == "no":
        return                              # load test: an alarm kind that was already analysed
    if ok and _CLOSED.match(str(result.get("analysis") or "")):
        return                              # closed in Zabbix before the AI finished: nothing to tell anyone
    try:
        subject, text = message(info, result if ok else None, loadtest)
        send_email(recipients(loadtest), subject, text)
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        print(f"[hydra-portal] email for event {info['event']} not sent: {type(exc).__name__}: {exc}", flush=True)
