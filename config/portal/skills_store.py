"""Hydra AIOps — skill editor storage (Settings → Skills, super admins).

Layout (only the portal writes it, HolmesGPT reads the active folder):

  config/holmes/skills/<name>/SKILL.md     standard skills (git, replaced by hydra update)
  runtime/skills/user/<name>/SKILL.md      skills made or edited in the portal (kept by hydra update)
  runtime/skills/versions/<name>/*.json    every saved version (who, when, what) — restore any of them
  runtime/skills/state.json                which skills are off + matching rules per skill
  runtime/skills/active/<name>/SKILL.md    what HolmesGPT uses = standard + user, minus the ones turned off

HolmesGPT 0.49 builds its skill list for every question and reads a skill from disk when it
uses it, so a change here is live without a restart.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import time
from typing import Any

NAME_RE = re.compile(r"[a-z][a-z0-9_]{1,40}")
MAX_BODY = 64 * 1024
MAX_DESC = 600
KEEP_VERSIONS = 50
RULE_FIELDS = {
    "zabbix_groups": "Zabbix host group",
    "zabbix_templates": "Zabbix template",
    "zabbix_tags": "Zabbix tag",
    "alert_words": "Alert name",
    "inventory_kind": "Inventory kind",
    "inventory_role": "Inventory role",
    "os_words": "Operating system",
}

NEW_SKILL_BODY = """# {title} (Hydra AIOps)

## 1. Goal
- **Primary objective:** what kind of alert this skill handles and what the answer must find.
- **Scope:** which systems, vendors and Zabbix templates it covers.
- **Agent mandate:** follow the workflow steps in order, Step 0 first; answer every checklist point
  before the conclusion; strictly read-only (Zabbix *.get, NetBox GET, ClickHouse SELECT); never invent data.
- **Expected outcome:** most likely cause, scope of impact, evidence, next safe checks, escalation, Verdict.

## Checklist — answer every point before the conclusion
1. Planned work (maintenance) on this host right now?
2. Since when — first problem, and what changed around that time?
3. One host or many (same group, same ESXi host, same rack)?
4. Evidence for the cause (values, log lines) — numbers, not guesses.

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` with `maintenance_status`; if 1, `maintenance.get`.
- **Interpretation:** IF in maintenance → say so in the first line. ELSE continue.

### Step 1 — Confirm in Zabbix
- **Action:** `event.get` / `problem.get` for the host; `item.get` (search by part of the key) and `history.get`.
- **Look at:** …
- **Interpretation:** IF … THEN … ELSE …

### Step 2 — Where it lives
- **Action:** the "Inventory" section of the question; NetBox if connected.
- **Interpretation:** IF neighbours also alert → `cross_correlation`.

### Step 3 — Logs
- **Action:** `hydra.logs` for the host, 30 min before to 10 min after the alert.
- **Interpretation:** IF <pattern> → <meaning>.

## 3. Synthesize Findings
| Signal | Likely cause |
|---|---|
| … | … |

- **Prioritization:** which cause to check first.
- **Evidence required:** what must be seen before calling it confirmed.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:** …
- **Permanent solution:** …
- **Verification:** …
- **Escalation:** when and to whom.

## Answer
End with `Verdict: conclusive` only when the cause is supported by evidence, otherwise `Verdict: non-conclusive`.
"""


class SkillError(ValueError):
    """Shown to the user as is."""


def holmes_name(name: str) -> str:
    """HolmesGPT normalizes names: lower case, '_' and spaces → '-'."""
    return re.sub(r"[\s_]+", "-", name.strip().lower())


def split_skill(text: str) -> tuple[dict[str, str], str]:
    """SKILL.md → ({name, description}, body). Tolerant: no YAML library needed."""
    head: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            body = parts[2].lstrip("\n")
            for line in parts[1].splitlines():
                key, sep, val = line.partition(":")
                if not sep:
                    continue
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    if val[0] == '"':
                        try:
                            val = json.loads(val)
                        except ValueError:
                            val = val[1:-1]
                    else:
                        val = val[1:-1].replace("''", "'")
                head[key.strip()] = val
    return head, body


def make_skill(name: str, description: str, body: str) -> str:
    """SKILL.md text from a name, a description and the body (the header HolmesGPT reads)."""
    # json.dumps gives a valid YAML double-quoted string (escapes quotes, backslashes, newlines)
    return f"---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n{body.strip()}\n"


def _norm_list(value: Any) -> list[str]:
    """A rule value as a clean list of words (comma-separated text or a list; at most 30)."""
    if isinstance(value, str):
        value = re.split(r"[,\n;]+", value)
    out = []
    for v in value or []:
        v = str(v).strip()
        if v and v.lower() not in (x.lower() for x in out):
            out.append(v[:120])
    return out[:30]


def clean_rules(rules: Any) -> dict[str, list[str]]:
    """Rules with only the known fields and clean values."""
    rules = rules if isinstance(rules, dict) else {}
    return {k: _norm_list(rules.get(k)) for k in RULE_FIELDS if _norm_list(rules.get(k))}


def _pattern_hits(pattern: str, values: list[str]) -> str:
    """Case-insensitive: '*' and '?' as wildcards over the whole value, otherwise the pattern as
    WHOLE WORDS anywhere in the value ('UPS' does not hit 'Backups', 'ping' not 'Swapping')."""
    p = pattern.lower()
    wild = "*" in p or "?" in p
    word = re.compile(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])") if not wild else None
    for v in values:
        lv = str(v).lower()
        if wild and fnmatch.fnmatchcase(lv, p):
            return str(v)
        if word is not None and word.search(lv):
            return str(v)
    return ""


def match_rules(rules: dict[str, list[str]], facts: dict[str, list[str]]) -> list[str]:
    """→ reasons (empty = no match). A skill matches when ANY pattern of ANY field hits."""
    reasons = []
    for field, patterns in (rules or {}).items():
        for p in patterns:
            hit = _pattern_hits(p, facts.get(field) or [])
            if hit:
                reasons.append(f'{RULE_FIELDS.get(field, field)} "{hit}"')
                break
    return reasons


class SkillStore:
    """Skills: the standard ones (git, read-only) plus edits and new ones (runtime/skills, with versions); builds the active folder HolmesGPT reads."""
    def __init__(self, standard_dir: str, data_dir: str) -> None:
        self.std = standard_dir
        self.data = data_dir
        self.user = os.path.join(data_dir, "user")
        self.versions = os.path.join(data_dir, "versions")
        self.active = os.path.join(data_dir, "active")
        self.state_file = os.path.join(data_dir, "state.json")
        self._fingerprint = ""

    # ---- files --------------------------------------------------------------
    def writable(self) -> bool:
        """Can the editor save? (runtime/skills is writable)."""
        return os.path.isdir(self.data) and os.access(self.data, os.W_OK)

    @staticmethod
    def _write(path: str, text: str) -> None:
        """Writes a file atomically."""
        os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
        tmp = f"{path}.tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)

    @staticmethod
    def _read(path: str) -> str:
        """Reads a file ('' when missing)."""
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read(MAX_BODY * 2)
        except OSError:
            return ""

    def _names(self, base: str) -> set[str]:
        """Skill folders (with a SKILL.md) under a base folder."""
        try:
            return {n for n in os.listdir(base) if NAME_RE.fullmatch(n) and os.path.isfile(os.path.join(base, n, "SKILL.md"))}
        except OSError:
            return set()

    def default_rules(self) -> dict[str, dict[str, list[str]]]:
        """config/holmes/skills/rules.default.json — rules shipped with the standard skills."""
        try:
            with open(os.path.join(self.std, "rules.default.json"), encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return {}
        return {k: clean_rules(v) for k, v in raw.items() if NAME_RE.fullmatch(k) and isinstance(v, dict)}

    def _raw_state(self) -> dict[str, Any]:
        """The editor state file (on/off, rules, deleted standard skills)."""
        try:
            with open(self.state_file, encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            st = {}
        st.setdefault("disabled", [])
        st.setdefault("rules", {})
        st.setdefault("meta", {})
        return st

    def state(self) -> dict[str, Any]:
        """state.json with the default rules filled in where you have not set your own
        (an empty set saved in the editor means 'no rules' and is kept)."""
        st = self._raw_state()
        mine = st["rules"]
        rules = {k: v for k, v in self.default_rules().items() if k not in mine}
        rules.update(mine)
        st["rules"] = {k: v for k, v in rules.items() if v}
        st["rules_custom"] = sorted(mine)
        return st

    def _save_state(self, st: dict[str, Any]) -> None:
        """Saves the editor state."""
        self._write(self.state_file, json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True))

    def _edit_state(self) -> dict[str, Any]:
        """The editor state, for a change."""
        return self._raw_state()      # only your own rules are written back, never the defaults

    def _source(self, name: str) -> str:
        """Path of the SKILL.md in use: the user copy wins over the standard one."""
        u = os.path.join(self.user, name, "SKILL.md")
        return u if os.path.isfile(u) else os.path.join(self.std, name, "SKILL.md")

    # ---- active folder for HolmesGPT --------------------------------------------
    def sync_active(self, force: bool = False) -> bool:
        """Rebuild runtime/skills/active when something changed. → True if files changed."""
        std, user = self._names(self.std), self._names(self.user)
        st = self.state()
        disabled = set(st["disabled"])
        want = {n: self._source(n) for n in (std | user) - disabled}
        fp = json.dumps(sorted((n, p, os.path.getmtime(p) if os.path.exists(p) else 0) for n, p in want.items()))
        if fp == self._fingerprint and not force and os.path.isdir(self.active):
            return False
        changed = False
        os.makedirs(self.active, mode=0o755, exist_ok=True)
        for n, src in want.items():
            dst = os.path.join(self.active, n, "SKILL.md")
            text = self._read(src)
            if text and self._read(dst) != text:
                self._write(dst, text)
                changed = True
        for n in os.listdir(self.active):
            if n not in want:
                shutil.rmtree(os.path.join(self.active, n), ignore_errors=True)
                changed = True
        self._fingerprint = fp
        return changed

    # ---- listing ---------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        """Every skill with origin (standard / edited / yours), on/off, rules and size."""
        std, user = self._names(self.std), self._names(self.user)
        st = self.state()
        out = []
        for n in sorted(std | user):
            head, body = split_skill(self._read(self._source(n)))
            meta = st["meta"].get(n, {})
            out.append({
                "name": n, "holmes_name": holmes_name(n),
                "description": head.get("description", ""),
                "origin": "edited" if n in std and n in user else ("standard" if n in std else "user"),
                "enabled": n not in st["disabled"],
                "rules": st["rules"].get(n, {}),
                "rules_default": n not in st["rules_custom"] and bool(st["rules"].get(n)),
                "updated_at": meta.get("at", 0), "updated_by": meta.get("by", ""),
                "lines": body.count("\n") + 1,
            })
        return out

    def get(self, name: str) -> dict[str, Any]:
        """One skill for the editor: description, body, rules, origin."""
        self._check_name(name)
        src = self._source(name)
        if not os.path.isfile(src):
            raise SkillError(f"skill {name} does not exist")
        head, body = split_skill(self._read(src))
        st = self.state()
        std_text = self._read(os.path.join(self.std, name, "SKILL.md"))
        return {"name": name, "holmes_name": holmes_name(name), "description": head.get("description", ""),
                "body": body, "rules": st["rules"].get(name, {}), "enabled": name not in st["disabled"],
                "rules_default": name not in st["rules_custom"] and bool(st["rules"].get(name)),
                "origin": ("edited" if std_text and os.path.isfile(os.path.join(self.user, name, "SKILL.md"))
                           else "standard" if std_text else "user")}

    def template(self, name: str = "new_skill") -> str:
        """The body of a new skill (HolmesGPT skill structure)."""
        return NEW_SKILL_BODY.format(title=name.replace("_", " ").capitalize())

    # ---- changes ---------------------------------------------------------------
    def _check_name(self, name: str) -> None:
        """A skill name is lower case letters, digits and _ (no paths)."""
        if not NAME_RE.fullmatch(name or ""):
            raise SkillError("name: small letters, digits and _ only, 2–41 characters, starting with a letter (e.g. oracle_db)")

    def _version(self, name: str, action: str, who: str, description: str, body: str, rules: dict[str, Any]) -> None:
        """Keeps a version of a skill before a change (the last KEEP_VERSIONS)."""
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        vdir = os.path.join(self.versions, name)
        path = os.path.join(vdir, f"{stamp}-{action}.json")
        n = 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(vdir, f"{stamp}-{action}-{n}.json")
        self._write(path, json.dumps({"at": int(time.time()), "by": who, "action": action, "description": description,
                                      "body": body, "rules": rules}, ensure_ascii=False, indent=1))
        files = sorted(os.listdir(vdir))
        for old in files[:-KEEP_VERSIONS]:
            try:
                os.remove(os.path.join(vdir, old))
            except OSError:
                pass

    def save(self, name: str, description: str, body: str, rules: Any, who: str, new: bool = False) -> str:
        """Saves an edited or a new skill (checked: name, size, structure)."""
        self._check_name(name)
        description = " ".join(str(description or "").split())
        body = str(body or "").replace("\r\n", "\n")
        if body.lstrip().startswith("---"):
            _h, body = split_skill(body.lstrip())     # a pasted whole SKILL.md: keep only the text
        if not description:
            raise SkillError("description is required — the AI chooses skills by it (what alerts, what it checks)")
        if len(description) > MAX_DESC:
            raise SkillError(f"description is longer than {MAX_DESC} characters")
        if len(body.strip()) < 40:
            raise SkillError("the steps are too short — write what the AI should check, step by step")
        if len(body.encode()) > MAX_BODY:
            raise SkillError("the text is longer than 64 KB — a local model reads every word, keep it short")
        exists = os.path.isfile(self._source(name))
        if new and exists:
            raise SkillError(f"skill {name} already exists — open it with Edit")
        if not new and not exists:
            raise SkillError(f"skill {name} does not exist")
        rules_c = clean_rules(rules)
        self._write(os.path.join(self.user, name, "SKILL.md"), make_skill(name, description, body))
        st = self._edit_state()
        st["rules"][name] = rules_c          # also an empty set: "no rules" (stops the defaults)
        st["meta"][name] = {"at": int(time.time()), "by": who}
        self._save_state(st)
        self._version(name, "new" if new else "save", who, description, body, rules_c)
        self.sync_active(force=True)
        return f"skill {name} saved — the AI uses it from the next question"

    def set_enabled(self, name: str, enabled: bool, who: str) -> str:
        """Turns a skill on or off."""
        self._check_name(name)
        if not os.path.isfile(self._source(name)):
            raise SkillError(f"skill {name} does not exist")
        st = self._edit_state()
        dis = [d for d in st["disabled"] if d != name] + ([] if enabled else [name])
        st["disabled"] = sorted(set(dis))
        st["meta"][name] = {"at": int(time.time()), "by": who}
        self._save_state(st)
        self.sync_active(force=True)
        return f"skill {name} {'turned on' if enabled else 'turned off — the AI does not see it any more'}"

    def delete(self, name: str, who: str) -> str:
        """User skill → deleted; edited standard skill → back to the standard text. Versions stay."""
        self._check_name(name)
        upath = os.path.join(self.user, name, "SKILL.md")
        if not os.path.isfile(upath):
            raise SkillError(f"{name} is a standard skill — turn it off instead (it comes back with hydra update)")
        head, body = split_skill(self._read(upath))
        self._version(name, "delete", who, head.get("description", ""), body, self.state()["rules"].get(name, {}))
        st = self._edit_state()
        shutil.rmtree(os.path.join(self.user, name), ignore_errors=True)
        is_std = os.path.isfile(os.path.join(self.std, name, "SKILL.md"))
        st["rules"].pop(name, None)           # standard: back to the default rules too
        if not is_std:
            st["disabled"] = [d for d in st["disabled"] if d != name]
        st["meta"][name] = {"at": int(time.time()), "by": who}
        self._save_state(st)
        self.sync_active(force=True)
        return (f"{name}: your changes removed, the standard version is back (your text is kept in Versions)"
                if is_std else f"skill {name} deleted (it can be brought back from Versions)")

    def version_list(self, name: str) -> list[dict[str, Any]]:
        """Saved versions of a skill, newest first."""
        self._check_name(name)
        vdir = os.path.join(self.versions, name)
        out = []
        try:
            files = sorted(os.listdir(vdir), reverse=True)
        except OSError:
            files = []
        for f in files:
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(vdir, f), encoding="utf-8") as fh:
                    v = json.load(fh)
            except (OSError, ValueError):
                continue
            out.append({"id": f[:-5], "at": v.get("at", 0), "by": v.get("by", ""), "action": v.get("action", ""),
                        "lines": str(v.get("body", "")).count("\n") + 1})
        return out

    def version_get(self, name: str, vid: str) -> dict[str, Any]:
        """One saved version of a skill."""
        self._check_name(name)
        if not re.fullmatch(r"[0-9TZ]{16}-[a-z]+(-\d+)?", vid or ""):
            raise SkillError("unknown version")
        try:
            with open(os.path.join(self.versions, name, vid + ".json"), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError) as exc:
            raise SkillError("unknown version") from exc

    def restore(self, name: str, vid: str, who: str) -> str:
        """Brings a saved version back (the current one is kept as a version too)."""
        v = self.version_get(name, vid)
        exists = os.path.isfile(self._source(name))
        self.save(name, v.get("description", ""), v.get("body", ""), v.get("rules", {}), who, new=not exists)
        return f"skill {name}: version {vid[:15]} restored (saved as a new version)"

    def matching(self, facts: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
        """Skills that are on and whose rules match the alert → [(name, reasons)]."""
        st = self.state()
        out = []
        for name, rules in sorted(st["rules"].items()):
            if name in st["disabled"] or not os.path.isfile(self._source(name)):
                continue
            reasons = match_rules(rules, facts)
            if reasons:
                out.append((name, reasons))
        return out
