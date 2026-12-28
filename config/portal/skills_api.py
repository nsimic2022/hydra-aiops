"""Hydra portal — skills_api: Rule-based skill choice: facts about an alert (Zabbix host groups, templates, tags, alert name, inventory)
matched with the skill rules; the editor's files are turned into the active folder HolmesGPT reads."""
from __future__ import annotations

import os
import threading
import time
from typing import Any
import skills_store           # skills_store.py: skill editor (Settings → Skills)

from inventory_api import (
    inventory_index,
)
from zabbix_sync import (
    zbx_api,
)
SKILLS_DIR = os.environ.get("HYDRA_SKILLS_DIR", "/hydra/skills")              # standard skills (git, read-only)
SKILLS_DATA_DIR = os.environ.get("HYDRA_SKILLS_DATA", "/hydra/skills-data")   # runtime/skills (editor, rw)
SKILLS = skills_store.SkillStore(SKILLS_DIR, SKILLS_DATA_DIR)


# -----------------------------------------------------------------------------
# Skill editor (Settings → Skills) and deterministic skill choice.
# Facts about the alert (Zabbix host groups, templates, tags, alert name; inventory kind,
# role, OS) are matched against the rules of each skill; matching skills are named in
# the AI question ("Skills for this alert"), the model still decides with the evidence.
# -----------------------------------------------------------------------------
_FACTS_CACHE: dict[str, tuple[float, dict[str, list[str]]]] = {}
_FACTS_LOCK = threading.Lock()


def _zbx_host_facts(hostid: str) -> dict[str, list[str]]:
    """Host groups, templates and tags of a Zabbix host (read-only API, cached 5 min) for the skill rules."""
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
