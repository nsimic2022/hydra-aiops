"""Writes docs/CODE_MAP.md from the code itself: every portal file and function with its one-line description
(the docstring) and where it is used; the HTTP routes; the UI files; the scripts; the config folders.

    python3 tests/code_map.py            # rewrite docs/CODE_MAP.md
    python3 tests/code_map.py --check    # exit 1 when docs/CODE_MAP.md is not up to date (hydra selftest runs this)

The map is never edited by hand: a function without a docstring, or a file without a first-line description,
is listed as "(no description)" and the static test fails."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORTAL = ROOT / "config" / "portal"
OUT = ROOT / "docs" / "CODE_MAP.md"

# Portal files in the order a request goes through them (server.py starts everything)
ORDER = ["server", "http_app", "core", "checks", "incidents", "incident_actions", "ai_queue", "holmes", "memory", "semantic",
         "skills_api", "skills_store", "inventory_api", "inventory", "unusual", "log_anomaly", "logs_api", "zabbix_sync",
         "zabbix_events", "alert_notify", "zammad_tickets",
         "users", "settings_api", "loadtest_gate", "llm_relay"]
CONFIG = {
    "authelia": "Sign-in (Active Directory or local accounts, optional 2FA) and the access rules per address",
    "clickhouse": "Schema: logs, alerts, AI reports, ratings, inventory, vectors, the pattern view; accounts and grants",
    "holmes": "HolmesGPT: model settings, the read-only tools (Zabbix, NetBox, ClickHouse, K8s) and the skills",
    "keep": "Keep: the workflows (AI triage through the portal, archive of alert states) and its start script",
    "llm": "The optional local AI server (vLLM or Ollama) settings",
    "netbox": "The optional local NetBox settings",
    "portal": "The Hydra portal (this map, above): Python standard library only, static/ and the built UI",
    "postgres": "PostgreSQL: databases and users for Keep, NetBox, Superset, Authelia, Rundeck",
    "zammad": "The optional Zammad helpdesk: the start wrapper (passwords from Docker Secrets) and Hydra's starter settings",
    "rundeck": "The optional Rundeck module: ACL (admins create jobs, L2/L3 run them, no ad-hoc commands)",
    "stackstorm": "The optional StackStorm module: configuration templates",
    "superset": "Superset: sign-in through Authelia, the ClickHouse connection and the dashboards",
    "traefik": "Traefik: the only HTTPS entry, routes, Authelia in front of every tool, security headers, TLS",
    "vector": "Vector: syslog / JSON in, noise filter, sender allowlist and rate limit, batches into ClickHouse, SIEM copy",
    "zabbix": "The Zabbix webhook script for the 'Hydra Keep' media type",
}
SCRIPTS = ["install.sh", "hydra", "lib/common.sh", "diag.sh", "testlinks.sh", "backup.sh", "paste/cmd.sh", "tests/run.sh"]
NONE = "(no description)"


def first_line(doc: str | None) -> str:
    if not doc:
        return NONE
    text = " ".join(doc.strip().split("\n\n")[0].split())
    return text.replace("|", "\\|")


def module_doc(tree: ast.Module, name: str) -> str:
    d = ast.get_docstring(tree) or ""
    d = re.sub(r"^Hydra portal — " + re.escape(name) + r": ", "", d.strip())
    return first_line(d)


def defined(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    out = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.append((n.name, n))
            if isinstance(n, ast.ClassDef):
                out += [(f"{n.name}.{m.name}", m) for m in n.body if isinstance(m, ast.FunctionDef) and not m.name.startswith("__")]
    return out


def main() -> int:
    trees = {m: ast.parse((PORTAL / f"{m}.py").read_text(encoding="utf-8")) for m in ORDER}
    missing_files = sorted(p.stem for p in PORTAL.glob("*.py") if p.stem not in ORDER)
    names_in = {m: {x.id for x in ast.walk(t) if isinstance(x, ast.Name)} | {x.attr for x in ast.walk(t) if isinstance(x, ast.Attribute)}
                for m, t in trees.items()}
    imports = {m: sorted({n.module for n in t.body if isinstance(n, ast.ImportFrom) and n.module in trees} |
                         {a.name for n in t.body if isinstance(n, ast.Import) for a in n.names if a.name in trees})
               for m, t in trees.items()}
    used_by = {m: sorted(o for o in trees if m in imports[o]) for m in trees}
    lines = ["# Hydra AIOps — code map", "",
             "What every part of the code does and where it is used. **Generated** from the code by `tests/code_map.py`",
             "(docstrings and first-line comments); `hydra selftest` fails when it is out of date, so it never goes stale.",
             "Do not edit it by hand: change the description in the code and run `python3 tests/code_map.py`.", "",
             "## Contents", "", "1. [How a request goes through the portal](#1-how-a-request-goes-through-the-portal)",
             "2. [Portal files](#2-portal-files)", "3. [HTTP routes](#3-http-routes)", "4. [Portal functions, file by file](#4-portal-functions-file-by-file)",
             "5. [Portal page (UI)](#5-portal-page-ui)", "6. [Scripts](#6-scripts)", "7. [Configuration folders](#7-configuration-folders)",
             "8. [Tests](#8-tests)", "",
             "## 1. How a request goes through the portal", "",
             "```",
             "browser ──HTTPS──► Traefik ──► Authelia (who, which groups) ──► portal :8080",
             "  server.py          starts the background loops and the HTTP server",
             "  http_app.py        GET_ROUTES / POST_ROUTES: path → method; role and Origin checks; static files",
             "  core.py            settings, secrets, ClickHouse with {name:Type} parameters, roles, snapshot()",
             "  checks.py          every REFRESH_SECONDS: component checks + incidents → snapshot() → /api/status",
             "  ai_queue.py        every AI question waits here for a HolmesGPT slot (chat, Keep alert, Re-analyze)",
             "  holmes.py          HolmesGPT stream → steps, progress, answer; one analysis per host for Keep alerts",
             "  memory / skills_api / inventory_api   add earlier cases, matching skills and the inventory to an alert question",
             "Keep ──/internal/ask (API key)──► portal ──► HolmesGPT ──► LLM;  Zabbix ◄──*.get only── zabbix_sync.py",
             "```", "",
             "## 2. Portal files", "", "| File | Lines | What it does | Uses | Used by |", "|---|---|---|---|---|"]
    for m in ORDER:
        n = len((PORTAL / f"{m}.py").read_text(encoding="utf-8").splitlines())
        lines.append(f"| `{m}.py` | {n} | {module_doc(trees[m], m)} | {', '.join(imports[m]) or '—'} | {', '.join(used_by[m]) or '—'} |")
    if missing_files:
        lines.append(f"| {', '.join(missing_files)} | | {NONE} — not in ORDER of tests/code_map.py | | |")
    # routes
    sys.path.insert(0, str(PORTAL))
    handler = next(n for n in trees["http_app"].body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    meth = {m.name: first_line(ast.get_docstring(m)) for m in handler.body if isinstance(m, ast.FunctionDef)}
    tables = {}
    for n in handler.body:
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id.endswith("_ROUTES"):
            tables[n.target.id] = ast.literal_eval(n.value)
    lines += ["", "## 3. HTTP routes", "",
              "Every route of the portal (`http_app.py`). `/internal/*` need the HolmesGPT API key (Keep, `hydra` commands);",
              "Authelia also blocks them from browsers. Super-admin paths are checked by Authelia and again here.", "",
              "| Method | Path | Answered by | What it does |", "|---|---|---|---|"]
    for method, key in (("GET", "GET_ROUTES"), ("POST", "POST_ROUTES")):
        for path, fn in tables.get(key, {}).items():
            body = next((m for m in handler.body if isinstance(m, ast.FunctionDef) and m.name == fn), None)
            calls = sorted({c.func.id for c in ast.walk(body) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)} if body else [])
            calls = [c for c in calls if any(c == nm for mm in trees for nm, _ in defined(trees[mm]))]
            what = ", ".join(f"`{c}()`" for c in calls[:4]) or "—"
            lines.append(f"| {method} | `{path}` | {what} | {meth.get(fn, NONE)} |")
    # functions
    lines += ["", "## 4. Portal functions, file by file", "",
              "Each table: the function (or class / method), what it does, and which other files use it.", ""]
    for m in ORDER:
        lines += [f"### `{m}.py`", "", module_doc(trees[m], m), "", "| Name | What it does | Used in |", "|---|---|---|"]
        for name, node in defined(trees[m]):
            short = name.split(".")[-1]
            users = [o for o in ORDER if o != m and short in names_in[o]] if "." not in name else []
            lines.append(f"| `{name}` | {first_line(ast.get_docstring(node))} | {', '.join(users) or '—'} |")
        lines.append("")
    # UI
    lines += ["## 5. Portal page (UI)", "",
              "Svelte 5 source in `ui/src/`, built into `config/portal/static/ui/hydra-ui.{js,css}` (see `ui/README.md`).", "",
              "| File | What it does |", "|---|---|"]
    for p in sorted((ROOT / "ui" / "src").rglob("*")):
        if p.suffix not in (".svelte", ".js") or not p.is_file():
            continue
        desc = NONE
        for line in p.read_text(encoding="utf-8").splitlines()[:15]:
            mm = re.match(r"\s*(?://|<!--|/\*+)\s*(.+?)\s*(?:-->|\*/)?$", line)
            if mm and mm.group(1):
                desc = mm.group(1).replace("|", "\\|")
                break
        lines.append(f"| `{p.relative_to(ROOT)}` | {desc} |")
    # scripts
    lines += ["", "## 6. Scripts", "", "| File | What it does |", "|---|---|"]
    for s in SCRIPTS:
        desc = NONE
        for line in (ROOT / s).read_text(encoding="utf-8").splitlines()[1:12]:
            mm = re.match(r"#\s+(\S.+)$", line)
            if mm and not set(mm.group(1)) <= set("=-# "):
                desc = mm.group(1).strip().replace("|", "\\|")
                break
        lines.append(f"| `{s}` | {desc} |")
    lines += ["", "`hydra help` lists every command; [REFERENCE.md](REFERENCE.md) explains them.", "",
              "## 7. Configuration folders", "", "| Folder | What it holds |", "|---|---|"]
    for d in sorted(p.name for p in (ROOT / "config").iterdir() if p.is_dir()):
        lines.append(f"| `config/{d}/` | {CONFIG.get(d, NONE)} |")
    lines += ["", "## 8. Tests", "", "See [TESTING.md](TESTING.md).", "", "| File | What it checks |", "|---|---|"]
    for p in sorted((ROOT / "tests").glob("*.py")):
        lines.append(f"| `tests/{p.name}` | {first_line(ast.get_docstring(ast.parse(p.read_text(encoding='utf-8'))))} |")
    text = "\n".join(lines).rstrip() + "\n"
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print("docs/CODE_MAP.md is out of date: run  python3 tests/code_map.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(lines)} lines, {text.count(NONE)} without a description")
    return 0


if __name__ == "__main__":
    sys.exit(main())
