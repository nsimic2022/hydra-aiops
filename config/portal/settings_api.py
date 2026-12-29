"""Hydra portal — settings_api: Settings that are only viewed here (values from .env, no passwords), the backup card, the ready Zabbix
media type 'Hydra Keep', and the skill editor card (Settings → Skills)."""
from __future__ import annotations

import json
import os
from typing import Any
import skills_store           # skills_store.py: skill editor (Settings → Skills)
import log_anomaly            # log_anomaly.py: unusual logs per device (new, surge, stopped; Drain3)

from checks import (
    SIEM_ENABLED,
)
from core import (
    DOMAIN,
    ENV,
    read_secret,
    snapshot,
)
from incident_actions import (
    incident_details,
    list_skills,
    reanalyze,
)
from incidents import (
    _silent_minutes,
)
from skills_api import (
    SKILLS,
    alert_facts,
    skill_hint,
)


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
              ("OLLAMA_NUM_PARALLEL", "Ollama parallel requests"), ("VLLM_HF_REPO", "Local vLLM model (HF)"),
              ("AI_CLOUD", "Cloud AI, test only (on / off: hydra ai cloud / local)"), ("AI_CLOUD_URL", "Cloud AI URL"),
              ("AI_CLOUD_MODEL", "Cloud AI model"), ("AI_CLOUD_RPM", "Cloud AI requests a minute"),
              ("AI_CLOUD_RPD", "Cloud AI requests a day")]},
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
ZBX_SCRIPT_PATH = ENV("HYDRA_ZABBIX_SCRIPT", "/hydra/zabbix/keep-webhook-mediatype.js")   # mounted ./config/zabbix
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


def keep_webhook_url() -> str:
    """The address Zabbix sends alerts to (Keep's webhook through Traefik)."""
    return f"https://keep-api.{DOMAIN}/alerts/event/zabbix"


def hydra_webhook_url() -> str:
    """The direct webhook into INCIDENTS (the portal through Traefik; Zabbix IPs only)."""
    return f"https://portal.{DOMAIN}/webhook/zabbix"


def zabbix_mediatype_yaml() -> str:
    """The ready Zabbix media type 'Hydra Keep' for this Hydra (URL and API key filled in, the webhook script)."""
    def q(v: str) -> str:
        return "'" + v.replace("'", "''") + "'"
    with open(ZBX_SCRIPT_PATH, encoding="utf-8") as handle:
        script = handle.read().replace("\t", "  ").rstrip("\n")
    params = ZBX_PARAMS + [("keepApiKey", read_secret("keep_zabbix_api_key")), ("keepApiUrl", keep_webhook_url()),
                           ("hydraUrl", hydra_webhook_url())]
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


def backup_status() -> dict[str, Any]:
    """Status written by backup.sh (runtime/backup/status.json, no secrets)."""
    try:
        with open(ENV("HYDRA_BACKUP_STATUS", "/hydra/backup/status.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def settings_view(admin: bool = False) -> dict[str, Any]:
    """Settings page: the values from .env by group (no passwords), webhook state, skills, backups."""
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


def skills_admin_view() -> dict[str, Any]:
    """Settings → Skills: every skill with its state and rules, and incidents to test on."""
    incidents = [{"id": str(i.get("event_id") or i.get("id") or ""), "name": i.get("name", ""), "host": i.get("host", "")}
                 for i in (snapshot().get("incidents") or [])][:40]
    return {"writable": SKILLS.writable(), "skills": SKILLS.list(), "rule_fields": skills_store.RULE_FIELDS,
            "incidents": [i for i in incidents if i["id"]], "template": SKILLS.template()}


def skills_admin_post(body: dict[str, Any], who: str) -> tuple[int, dict[str, Any]]:
    """Settings → Skills actions: save, new, on/off, delete, versions, restore, test rules or run the AI with a skill."""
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
