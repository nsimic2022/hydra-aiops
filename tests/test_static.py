"""Static checks: syntax of every script/config, no lab-specific values, no committed secrets,
links in the docs, files the page loads, API routes the UI calls, skills, documented settings."""
from __future__ import annotations

import json
import os
import py_compile
import re
import sys
import shutil
import subprocess
import tempfile
import unittest

from _common import (
    PORTAL,
    can_read_compose,
    load_yaml,
    ROOT,
    portal_code,
    read,
    shell_scripts,
    text_files,
    tracked_files,
    yaml,
)


class Syntax(unittest.TestCase):
    def test_shell_scripts_parse(self):
        bad = []
        for f in shell_scripts():
            r = subprocess.run(["bash", "-n", str(ROOT / f)], capture_output=True, text=True)
            if r.returncode:
                bad.append(f"{f}: {r.stderr.strip()}")
        self.assertEqual(bad, [])

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed")
    def test_shellcheck_warnings(self):
        r = subprocess.run(["shellcheck", "-S", "warning", *[str(ROOT / f) for f in shell_scripts()]],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])

    def test_python_compiles(self):
        bad = []
        with tempfile.TemporaryDirectory() as tmp:
            for f in tracked_files():
                if f.endswith(".py"):
                    try:
                        py_compile.compile(str(ROOT / f), cfile=f"{tmp}/x.pyc", doraise=True)
                    except py_compile.PyCompileError as exc:
                        bad.append(str(exc))
        self.assertEqual(bad, [])

    def test_json_files_parse(self):
        for f in tracked_files():
            if f.endswith(".json"):
                with self.subTest(f=f):
                    json.loads(read(f))

    def test_toml_files_parse(self):
        try:
            import tomllib
        except ImportError:
            self.skipTest("Python < 3.11 (no tomllib)")
        for f in tracked_files():
            if f.endswith(".toml"):
                with self.subTest(f=f):
                    tomllib.loads(read(f))

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_yaml_files_parse(self):
        for f in tracked_files():
            if not f.endswith((".yml", ".yaml")):
                continue
            text = read(f)
            if "{{" in text and f.startswith(("config/traefik", "config/authelia")):
                # Go templates (rendered by Traefik/Authelia): drop control lines, fill values
                text = "\n".join(ln for ln in text.splitlines()
                                 if not re.fullmatch(r"\s*\{\{.*\}\}\s*", ln))
                text = re.sub(r"\{\{-?.*?-?\}\}", "x", text)
            with self.subTest(f=f):
                yaml.safe_load(text)

    def test_vector_secrets_are_references(self):
        """Vector reads passwords from the secret backend, never as text."""
        for m in re.finditer(r'password\s*=\s*"([^"]*)"', read("config/vector/vector.toml")):
            self.assertTrue(m.group(1).startswith("SECRET["), m.group(0))


class NothingLocalOrSecret(unittest.TestCase):
    # Values of the lab this was developed in must not be in code, help texts, demo data or docs
    # Example addresses used in docs and demo data; any other private address looks like a real site.
    EXAMPLE_NETS = ("10.0.", "10.10.", "10.20.", "10.30.", "192.168.252.", "172.17.", "172.31.")
    PRIVATE = re.compile(r"\b(10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")

    def test_no_lab_values(self):
        """Only example addresses. Words of a real site (hosts, domains) can be listed, one per line,
        in tests/.local-words: that file is in .gitignore, so nothing of the site goes to git."""
        local = ROOT / "tests" / ".local-words"
        words = [w.strip() for w in local.read_text(encoding="utf-8").splitlines() if w.strip()] if local.exists() else []
        rx_words = re.compile("|".join(rf"\b{re.escape(w)}\b" for w in words), re.I) if words else None
        hits = []
        for f, text in text_files().items():
            for i, line in enumerate(text.splitlines(), 1):
                ips = [m.group(0) for m in self.PRIVATE.finditer(line)]
                if any(not ip.startswith(self.EXAMPLE_NETS) for ip in ips) or (rx_words and rx_words.search(line)):
                    hits.append(f"{f}:{i}")
        self.assertEqual(hits, [], "use example values (10.20.x.x, example.lan, app-linux-01)")

    def test_no_secret_files_tracked(self):
        bad = [f for f in tracked_files()
               if re.match(r"(secrets/(?!\.gitkeep)|certs/(?!\.gitkeep)|\.env$|runtime/|out/|models/)", f)]
        self.assertEqual(bad, [])

    def test_no_private_keys_or_tokens(self):
        rx = re.compile(r"-----BEGIN (RSA |EC |OPENSSH |)PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}|xox[bp]-[0-9A-Za-z-]{20,}"
                        r"|AKIA[0-9A-Z]{16}")
        self.assertEqual([f for f, t in text_files().items() if rx.search(t)], [])

    def test_gitignore_protects_secrets(self):
        gi = read(".gitignore")
        for entry in (".env", "secrets/*", "certs/*", "runtime/", "out/", "models/"):
            self.assertIn(entry, gi.splitlines())

    def test_no_password_literals_in_code(self):
        rx = re.compile(r"(?i)(password|passwd|secret|api_key|token)\s*[:=]\s*['\"]([^'\"$<{\s]{6,})['\"]")
        hits = []
        for f, text in text_files().items():
            if f.endswith((".md", ".example")) or f.startswith("tests/") or f.endswith(".svelte") or f.startswith("ui/"):
                continue
            for m in rx.finditer(text):
                val = m.group(2)
                if val.startswith("SECRET[") or "example" in val.lower() or val.isupper() or "\\" in val:
                    continue
                hits.append(f"{f}: {m.group(0)[:80]}")
        self.assertEqual(hits, [])


class AgreedRules(unittest.TestCase):
    def test_everything_is_in_english(self):
        """Agreed: code, UI and docs in English (people's names in demo data may keep their letters)."""
        rx = re.compile("[\u010d\u0107\u0161\u017e\u0111\u010c\u0106\u0160\u017d\u0110]")  # Serbian Latin letters
        hits = [f"{f}:{i}" for f, t in text_files().items() for i, line in enumerate(t.splitlines(), 1)
                if rx.search(line.replace("GREŠKA", "")) and "Petrović" not in line]
        # (GREŠKA is one of the three audit statuses [OK] / [RIZIK] / [GREŠKA] the owner asked for in AUDIT/)
        self.assertEqual(hits, [])
        # Serbian words without the letters above (inventory.py accepts Serbian column names on purpose)
        words = re.compile(r"\b(korelacija|podesavanj\w*|greska|uputstvo|masin[ae]|nije|treba|mrez[ae]|korisni[ck]\w*|lozink[ae]|"
                           r"pokreni|sacuvaj|obrisi|upozorenje|izvestaj\w*|pitanje|odgovor)\b", re.I)
        hits = [f"{f}:{i}" for f, t in text_files().items() if f != "config/portal/inventory.py"
                for i, line in enumerate(t.splitlines(), 1) if words.search(line) and "tests/test_static.py" != f]
        self.assertEqual(hits, [])

    def test_the_page_loads_nothing_from_outside(self):
        """Air-gapped: no fonts, scripts or styles from the internet."""
        for f in ("config/portal/static/index.html", "config/portal/static/app.css", "config/portal/static/ui/hydra-ui.css"):
            with self.subTest(file=f):
                self.assertNotRegex(read(f), r"(url\(|@import|src=|href=)[\"']?https?://")
        js = (ROOT / "config/portal/static/ui/hydra-ui.js").read_text(encoding="utf-8")
        self.assertNotRegex(js, r"fetch\(\s*[\"'`]https?://")


class Links(unittest.TestCase):
    LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")

    @staticmethod
    def anchors(md: str) -> set[str]:
        out = set()
        for line in md.splitlines():
            m = re.match(r"^#{1,6}\s+(.*)$", line)
            if m:
                a = m.group(1).strip().lower()
                a = re.sub(r"[`*~]", "", a)
                a = re.sub(r"[^\w\- ]", "", a, flags=re.UNICODE).replace(" ", "-")
                out.add(a)
        return out

    def test_contents_lists_every_section(self):
        """A doc with a numbered Contents list must list every numbered ### section."""
        for rel in ("docs/troubleshooting.md",):
            md = read(rel)
            heads = re.findall(r"^### (\d+)\. ", md, re.M)
            toc = re.findall(r"^(\d+)\. \[", md.split("\n---\n", 2)[1] if md.count("\n---\n") >= 2 else md, re.M)
            with self.subTest(doc=rel):
                self.assertEqual(sorted(set(heads) - set(toc), key=int), [], "missing from Contents")

    def test_markdown_links_and_anchors(self):
        bad = []
        mds = [f for f in tracked_files() if f.endswith(".md") and not f.startswith("ui/node_modules")]
        for f in mds:
            base = (ROOT / f).parent
            text = read(f)
            for target in self.LINK.findall(text):
                if target.startswith(("http://", "https://", "mailto:", "computer://")):
                    continue
                path, _, anchor = target.partition("#")
                dest = (base / path).resolve() if path else (ROOT / f).resolve()
                if not dest.exists():
                    bad.append(f"{f}: missing {target}")
                    continue
                if anchor and dest.suffix == ".md" and anchor.lower() not in self.anchors(dest.read_text(encoding="utf-8")):
                    bad.append(f"{f}: no heading #{anchor} in {path or f}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_docs_mention_only_existing_repo_files(self):
        """`config/...`, `docs/...`, `ui/...` paths written in the docs exist."""
        bad = []
        rx = re.compile(r"`((?:config|docs|ui|tests|lib|loadtest)/[A-Za-z0-9_./-]+\.[a-z]{1,5})`")
        for f in tracked_files():
            if not f.endswith(".md"):
                continue
            for p in rx.findall(read(f)):
                if "<" in p or "*" in p:
                    continue
                if not (ROOT / p).exists():
                    bad.append(f"{f}: {p}")
        self.assertEqual(bad, [], "\n".join(bad))


class BackupCoversEveryTable(unittest.TestCase):
    def test_every_hydra_table_is_in_the_backup(self):
        """backup.sh saves every table of init_schema.sql (logs only when asked, the Drain3 kinds when the logs are not)."""
        tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS hydra\.(\w+)", read("config/clickhouse/init_schema.sql")))
        m = re.search(r"^CH_TABLES=\(([^)]*)\)", read("backup.sh"), re.M)
        self.assertTrue(m)
        saved = set(m.group(1).split()) | {"logs", "log_patterns_hourly"}
        self.assertEqual(sorted(tables - saved), [], "add these tables to CH_TABLES in backup.sh")
        self.assertEqual(sorted(set(m.group(1).split()) - tables), [], "CH_TABLES names a table that does not exist")


class ModulesAreDocumented(unittest.TestCase):
    """docs/modules.md and docs/modules/ keep up with the code: a new service or portal file needs a page."""

    def pages(self) -> str:
        return "\n".join(read(f) for f in tracked_files() if f.startswith("docs/modules/") and f.endswith(".md"))

    @unittest.skipUnless(can_read_compose(), "PyYAML not installed (apt install python3-yaml)")
    def test_every_compose_service_has_a_module_page(self):
        services = load_yaml("docker-compose.yml")["services"]
        text = self.pages()
        missing = [s for s in services if f"`{s}`" not in text]
        self.assertEqual(missing, [], "add these services to a page in docs/modules/")

    def test_every_portal_file_has_a_module_page(self):
        text = self.pages()
        files = sorted(p.name for p in (ROOT / "config/portal").glob("*.py"))
        self.assertEqual([f for f in files if f"`{f}`" not in text and f"config/portal/{f}" not in text], [],
                         "mention these portal files on their module page")

    def test_index_lists_every_page(self):
        index = read("docs/modules.md")
        pages = sorted(f.split("/")[-1] for f in tracked_files() if f.startswith("docs/modules/") and f.endswith(".md"))
        self.assertTrue(pages)
        self.assertEqual([p for p in pages if f"(modules/{p})" not in index], [], "list these pages in docs/modules.md")

    def test_every_page_has_the_template(self):
        for f in tracked_files():
            if f.startswith("docs/modules/") and f.endswith(".md"):
                with self.subTest(page=f):
                    heads = re.findall(r"^## (.+)$", read(f), re.M)
                    for h in ("What it does", "Where it lives", "Rules", "Maintenance"):
                        self.assertIn(h, heads)


class PortalFiles(unittest.TestCase):
    def setUp(self):
        import server  # noqa: F401 — imported for its tables only
        self.server = server

    def test_static_allow_list_files_exist(self):
        for url, (name, _ctype) in self.server.STATIC_FILES.items():
            with self.subTest(url=url):
                self.assertTrue((PORTAL / "static" / name).is_file(), name)

    def test_golden_walk_visits_every_route(self):
        """tests/golden/portal_api.json must have an answer for every route in the portal's route tables."""
        import json
        sys.path.insert(0, str(PORTAL))
        import http_app
        walked = {tuple(s["step"].split()[:2]) for s in json.loads(read("tests/golden/portal_api.json"))["steps"]}
        walked = {(m, p.split("?")[0]) for m, p in walked}
        missing = [f"{m} {p}" for m, table in (("GET", http_app.Handler.GET_ROUTES), ("POST", http_app.Handler.POST_ROUTES))
                   for p in table if (m, p) not in walked]
        self.assertEqual(missing, [], "add the route to the walk in test_golden.py and record again")

    def test_code_map_is_up_to_date(self):
        """docs/code-map.md is generated from the code (tests/code_map.py) and must match it."""
        r = subprocess.run([sys.executable, str(ROOT / "tests" / "code_map.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + "run: python3 tests/code_map.py")
        self.assertNotIn("(no description)", read("docs/code-map.md"), "a function or file has no description")

    def test_every_portal_function_says_what_it_does(self):
        """Every function, class and method of the portal (not the small nested helpers) has a docstring."""
        import ast
        bad = []
        for p in sorted(PORTAL.glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for n in tree.body:
                nodes = [n] + ([m for m in n.body if isinstance(m, ast.FunctionDef)] if isinstance(n, ast.ClassDef) else [])
                bad += [f"{p.name}:{x.name}" for x in nodes if isinstance(x, (ast.FunctionDef, ast.ClassDef))
                        and not x.name.startswith("__") and not ast.get_docstring(x)]
        self.assertEqual(bad, [])

    def test_tests_do_not_patch_the_server_facade(self):
        """server.py only re-exports the portal modules: patching server.X does not change what a function in
        memory.py or holmes.py uses, so such a test would silently check nothing. Patch the module itself."""
        bad = [f"{p.name}:{i}" for p in (ROOT / "tests").glob("test_*.py")
               for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
               if re.search(r"patch(?:\.object)?\(\s*(?:self\.s|server)\s*,|patch\(\s*[\"']server\.", line)]
        self.assertEqual(bad, [])

    def test_every_css_class_is_used(self):
        """No leftovers in app.css: every class it styles appears in the UI source (also as the start of a name the
        code builds, e.g. md-h{level}, st-{state}). A class used only in a style sheet is dead code."""
        css = re.sub(r"/\*.*?\*/", "", read("config/portal/static/app.css"), flags=re.S)
        classes = set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"url\([^)]*\)", "", css)))
        src = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "ui" / "src").rglob("*") if p.is_file())
        src += read("config/portal/static/index.html") + read("config/portal/static/theme.js")
        words = set(re.findall(r"[\w-]+", src))
        built = set(re.findall(r"([a-z][\w-]*-)\{", src)) | set(re.findall(r"([a-z][\w-]*-)\$\{", src)) | {"md-h"}
        unused = sorted(c for c in classes if c not in words and not any(c.startswith(b) for b in built))
        self.assertEqual(unused, [], "styles for classes no page element can have")

    def test_index_loads_only_allowed_files_and_no_inline_code(self):
        html = read("config/portal/static/index.html")
        for ref in re.findall(r'(?:src|href)="(/[^"]*)"', html):
            self.assertIn(ref, self.server.STATIC_FILES, ref)
        self.assertNotRegex(html, r"<script>(?!\s*</script>)|<script(?![^>]*\bsrc=)[^>]*>\s*\S", "inline script")
        self.assertNotIn("style=", html)
        self.assertNotRegex(html, r"\son[a-z]+=", "inline event handler")

    def test_ui_calls_only_existing_api_routes(self):
        src = portal_code()
        used = set()
        call = re.compile(r"(?:getJSON|postJSON|act|fetch)\(\s*[\"'`](/(?:api|downloads)/[a-z0-9_./-]+)")
        link = re.compile(r"href=\{?[^\"'`]*[\"'`](/(?:api|downloads)/[a-z0-9_./-]+)")
        for f in tracked_files():
            if f.startswith("ui/src/") and f.endswith((".js", ".svelte")):
                text = read(f)
                used |= set(call.findall(text)) | set(link.findall(text))
        self.assertGreater(len(used), 15, "the scan found too few routes — the pattern is broken")
        missing = sorted(u for u in used if f'"{u}"' not in src)
        self.assertEqual(missing, [])

    def test_svelte_templates_have_no_static_style_or_html(self):
        bad = []
        for f in tracked_files():
            if f.startswith("ui/src/") and f.endswith(".svelte"):
                text = read(f)
                tpl = re.sub(r"<script.*?</script>|<style.*?</style>", "", text, flags=re.S)
                if re.search(r'\sstyle="', tpl):
                    bad.append(f"{f}: style=\"…\" (blocked by the CSP — use style:prop)")
                if "{@html" in tpl and not f.endswith("Icon.svelte"):
                    bad.append(f"{f}: {{@html}} (only the static icons may use it)")
        self.assertEqual(bad, [])

    def test_built_bundle_present_with_licence_banner(self):
        js = (PORTAL / "static" / "ui" / "hydra-ui.js").read_text(encoding="utf-8")
        self.assertTrue(js.startswith("/*! Hydra AIOps UI (Apache-2.0). Includes Svelte (MIT"))
        self.assertTrue((PORTAL / "static" / "ui" / "hydra-ui.css").is_file())

    @unittest.skipUnless((ROOT / "ui" / "node_modules" / ".bin" / "vite").exists() and shutil.which("node"),
                         "ui/node_modules not installed (cd ui && npm ci)")
    def test_built_bundle_matches_the_source(self):
        """The committed hydra-ui.js/css are exactly what ui/src builds to (nobody forgot npm run build)."""
        with tempfile.TemporaryDirectory() as out:
            r = subprocess.run(["node", "node_modules/.bin/vite", "build", "--outDir", out, "--emptyOutDir", "--logLevel", "error"],
                               cwd=ROOT / "ui", capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            for name in ("hydra-ui.js", "hydra-ui.css"):
                with self.subTest(file=name):
                    built = (ROOT / "ui" / out / name) if not out.startswith("/") else __import__("pathlib").Path(out) / name
                    self.assertEqual(built.read_bytes(), (PORTAL / "static" / "ui" / name).read_bytes(),
                                     f"{name} is stale: run cd ui && npm run build and commit config/portal/static/ui/")


class Skills(unittest.TestCase):
    SKILLS = ROOT / "config" / "holmes" / "skills"

    def test_every_skill_has_the_agreed_structure(self):
        for d in sorted(p for p in self.SKILLS.iterdir() if p.is_dir()):
            text = (d / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(skill=d.name):
                m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
                self.assertIsNotNone(m, "frontmatter")
                head = m.group(1)
                self.assertRegex(head, rf"(?m)^name:\s*{re.escape(d.name)}\s*$")
                self.assertRegex(head, r"(?m)^description:\s*\S")
                if d.name != "hydra_reports":
                    for section in ("## 1. Goal", "## 2. Workflow", "## 3. Synthesize Findings",
                                    "## 4. Recommended Remediation", "## What you never do", "Verdict: conclusive"):
                        self.assertIn(section, text)
                    self.assertIn("Step 0", text)

    def test_default_rules_point_to_existing_skills(self):
        import skills_store
        rules = json.loads((self.SKILLS / "rules.default.json").read_text(encoding="utf-8"))
        names = {p.name for p in self.SKILLS.iterdir() if p.is_dir()}
        for name, r in rules.items():
            if name.startswith("_"):
                continue
            with self.subTest(skill=name):
                self.assertIn(name, names)
                self.assertEqual(set(r) - set(skills_store.RULE_FIELDS), set())


class SettingsAreDocumented(unittest.TestCase):
    def test_env_names_used_by_code_are_documented(self):
        """Every .env setting the portal/installer reads is in .env.example or docs/configuration.md."""
        code = portal_code()
        names = set(re.findall(r'ENV\("([A-Z][A-Z0-9_]+)"', code)) | set(re.findall(r'_env\("([A-Z][A-Z0-9_]+)"', code))
        names |= {v[0] for v in __import__("log_anomaly").FIELDS.values()}
        docs = read(".env.example") + read("docs/configuration.md")
        # set by docker-compose.yml for the container (wiring, not a user setting)
        compose = read("docker-compose.yml")
        internal = {n for n in names if re.search(rf"(?m)^\s+-?\s*{n}[:=]", compose)} | {
            "HYDRA_USERS_FILE", "HYDRA_ZABBIX_SCRIPT", "HYDRA_BACKUP_STATUS", "HYDRA_STANDBY_STATUS", "HYDRA_NOTIFY_CONF", "PORTAL_DATA_DIR", "SKILLS_DIR", "SKILLS_DATA_DIR", "HYDRA_SKILLS_DATA",
            # addresses between containers with correct defaults (only for development overrides)
            "HOLMES_URL", "INTAKE_URL", "VECTOR_REPORTS_URL", "VECTOR_EVENTS_URL", "HYDRA_ALERT_QUESTION"}
        missing = sorted(n for n in names if n not in docs and n not in internal)
        self.assertEqual(missing, [], "not documented: " + ", ".join(missing))


if __name__ == "__main__":
    unittest.main()


class RetiredAutomationCleanup(unittest.TestCase):
    """The one-time cleanup of Rundeck / StackStorm (install.sh) deletes only what is provably Hydra's,
    and only after the last archive is written. Runs the real function against a fake docker."""

    FAKE_DOCKER = r'''#!/bin/bash
echo "docker $*" >> "$CALLS"
case "$1 $2" in
  "volume inspect") v="${@: -1}"; case "$v" in hydra-aiops_rundeck_data|hydra-aiops_stackstorm_keys) echo "hydra-aiops/${v#hydra-aiops_}";; hydra-aiops_stackstorm_ssh) echo "other/stackstorm_ssh";; *) exit 1;; esac ;;
  "compose --env-file") shift 3; case "$*" in *"SELECT 1 FROM pg_database"*) echo 1;; *pg_dump*) echo "-- dump";; *) :;; esac ;;
  "run --rm") out=$(printf '%s\n' "$@" | grep ':/out$' | cut -d: -f1); echo tar > "$out/volumes.tar.gz" ;;
  "network inspect") case "${@: -1}" in hydra_jobs) echo hydra-aiops;; hydra_rundeck) echo someoneelse;; *) exit 1;; esac ;;
  "image inspect") case "${@: -1}" in docker.io/rundeck/rundeck:5.20.1) exit 0;; *) exit 1;; esac ;;
  *) : ;;
esac
'''

    def test_cleanup_keeps_what_is_not_hydras_and_archives_first(self):
        import shutil
        if not shutil.which("bash"):
            self.skipTest("bash not available")
        src = read("install.sh")
        fn = re.search(r"(?ms)^retire_automation_leftovers\(\) \{.*?^\}", src).group(0)
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(f"{t}/bin"); os.makedirs(f"{t}/h/secrets"); os.makedirs(f"{t}/b")
            for d in ("runtime/rundeck", "runtime/stackstorm", "runtime/keep"):
                os.makedirs(f"{t}/h/{d}")
            for f in ("pg_rundeck_password", "st2_admin_password", "llm_tunnel_key", "holmes_api_key"):
                open(f"{t}/h/secrets/{f}", "w").close()
            with open(f"{t}/bin/docker", "w") as fh:
                fh.write(self.FAKE_DOCKER)
            os.chmod(f"{t}/bin/docker", 0o755)
            script = ('ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; info(){ :; }\n'
                      f'env_get(){{ case "$1" in BACKUP_DIR) echo {t}/b;; *) echo "${{2:-}}";; esac; }}\n'
                      f'SCRIPT_DIR={t}/h; SECRETS_DIR={t}/h/secrets; BUNDLE_DIR={t}/h/ob; ENV_FILE={t}/h/.env; PG_LOCAL=true\n'
                      + fn + "\nretire_automation_leftovers\n")
            env = dict(os.environ, PATH=f"{t}/bin:" + os.environ.get("PATH", ""), CALLS=f"{t}/calls.log")
            out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            calls = open(f"{t}/calls.log").read().splitlines()
            deleted = [c for c in calls if " rm " in f" {c} " or "DROP" in c]
            first_delete = min(i for i, c in enumerate(calls) if c in deleted)
            first_archive = min(i for i, c in enumerate(calls) if " run --rm " in c or "pg_dump" in c)
            self.assertLess(first_archive, first_delete, "the archive is written before anything is deleted")
            self.assertTrue(os.listdir(f"{t}/b"), "the last archive exists")
            self.assertIn("docker volume rm hydra-aiops_rundeck_data", deleted)
            self.assertNotIn("docker volume rm hydra-aiops_stackstorm_ssh", deleted, "a volume of another project stays")
            self.assertNotIn("docker network rm hydra_rundeck", deleted, "a network of another project stays")
            self.assertEqual(sorted(os.listdir(f"{t}/h/runtime")), ["keep"])
            self.assertEqual(sorted(os.listdir(f"{t}/h/secrets")), ["holmes_api_key", "llm_tunnel_key"])


class RetiredZammadCleanup(unittest.TestCase):
    """The one-time cleanup of Zammad (install.sh): archive first, then only what is provably Hydra's."""

    FAKE_DOCKER = r'''#!/bin/bash
echo "docker $*" >> "$CALLS"
case "$1 $2" in
  "volume inspect") v="${@: -1}"; case "$v" in hydra-aiops_zammad_storage) echo "hydra-aiops/zammad_storage";; hydra-aiops_zammad_es) echo "other/zammad_es";; *) exit 1;; esac ;;
  "compose --env-file") shift 3; case "$*" in *"SELECT 1 FROM pg_database"*) echo 1;; *pg_dump*) echo "-- dump";; *) :;; esac ;;
  "run --rm") out=$(printf '%s\n' "$@" | grep ':/out$' | cut -d: -f1); echo tar > "$out/volumes.tar.gz" ;;
  "image inspect") case "${@: -1}" in ghcr.io/zammad/zammad:7.3.1-0066) exit 0;; *) exit 1;; esac ;;
  *) : ;;
esac
'''

    def test_archive_first_and_only_hydras(self):
        import shutil
        if not shutil.which("bash"):
            self.skipTest("bash not available")
        fn = re.search(r"(?ms)^retire_zammad_leftovers\(\) \{.*?^\}", read("install.sh")).group(0)
        with tempfile.TemporaryDirectory() as t:
            for d in ("bin", "h/secrets", "b", "sysctl"):
                os.makedirs(f"{t}/{d}")
            for f in ("pg_zammad_password", "zammad_admin_password", "zammad_hydra_password", "holmes_api_key"):
                open(f"{t}/h/secrets/{f}", "w").close()
            with open(f"{t}/sysctl/99-hydra-zammad.conf", "w") as fh:
                fh.write("vm.max_map_count=262144\n")
            with open(f"{t}/sysctl/99-other.conf", "w") as fh:
                fh.write("vm.max_map_count=262144\n")
            with open(f"{t}/bin/docker", "w") as fh:
                fh.write(self.FAKE_DOCKER)
            os.chmod(f"{t}/bin/docker", 0o755)
            script = ('ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; info(){ :; }\n'
                      f'env_get(){{ case "$1" in BACKUP_DIR) echo {t}/b;; *) echo "${{2:-}}";; esac; }}\n'
                      f'SECRETS_DIR={t}/h/secrets; ENV_FILE={t}/h/.env; PG_LOCAL=true; SYSCTL_DIR={t}/sysctl\n'
                      + fn + "\nretire_zammad_leftovers\n")
            env = dict(os.environ, PATH=f"{t}/bin:" + os.environ.get("PATH", ""), CALLS=f"{t}/calls.log")
            out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            calls = open(f"{t}/calls.log").read().splitlines()
            deleted = [c for c in calls if " rm " in f" {c} " or "DROP" in c or "FLUSHDB" in c]
            first_delete = min(i for i, c in enumerate(calls) if c in deleted)
            first_archive = min(i for i, c in enumerate(calls) if " run --rm " in c or "pg_dump" in c)
            self.assertLess(first_archive, first_delete, "the archive is written before anything is deleted")
            self.assertTrue(any(n.startswith("retired-zammad-") for n in os.listdir(f"{t}/b")))
            self.assertIn("docker volume rm hydra-aiops_zammad_storage", deleted)
            self.assertNotIn("docker volume rm hydra-aiops_zammad_es", deleted, "a volume of another project stays")
            self.assertIn("docker image rm ghcr.io/zammad/zammad:7.3.1-0066", deleted)
            self.assertTrue(any("redis-cli -n 5 FLUSHDB" in c for c in deleted))
            self.assertEqual(os.listdir(f"{t}/h/secrets"), ["holmes_api_key"])
            self.assertEqual(os.listdir(f"{t}/sysctl"), ["99-other.conf"])


class UpdateFromAnOldEnv(unittest.TestCase):
    """hydra update on an .env from before 2.0: Zammad and the module list leave .env (with their comment
    lines), the profile goes, the sync level comes down to the AI level, nothing else changes."""

    OLD = """# Base domain
HYDRA_DOMAIN=hydra.example.lan

# Optional modules: zammad (empty = none)
HYDRA_MODULES=zammad

# Container profiles: localdb, localnetbox, zammad
# zammad = Zammad helpdesk
COMPOSE_PROFILES=localdb,zammad,localnetbox

# Zammad helpdesk (optional module "zammad"): tickets for Zabbix problems at or above this level
# (information | warning | average | high | disaster)
ZAMMAD_TICKET_SEVERITY=high
ZAMMAD_TIMEZONE=Europe/Belgrade

# Lowest level the sync reads
ZABBIX_SYNC_SEVERITY=high
AI_MIN_SEVERITY=warning
"""

    def test_old_env(self):
        src = read("install.sh")
        fns = "\n".join(re.search(rf"(?ms)^{n}\(\) \{{.*?^\}}", src).group(0) for n in ("retire_automation_modules", "_align_sync_level"))
        with tempfile.TemporaryDirectory() as t:
            env = f"{t}/.env"
            with open(env, "w") as fh:
                fh.write(self.OLD)
            script = ('ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; info(){ :; }; UPD_ENV_ADDED=0\n'
                      f'ENV_FILE={env}\n'
                      'env_get(){ v=$(grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2-); printf "%s" "${v:-$2}"; }\n'
                      + fns + "\nretire_automation_modules\n_align_sync_level\n")
            out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            new = open(env).read()
        self.assertNotIn("zammad", new.lower())
        self.assertNotIn("HYDRA_MODULES", new)
        self.assertIn("COMPOSE_PROFILES=localdb,localnetbox\n", new)
        self.assertIn("ZABBIX_SYNC_SEVERITY=warning\n", new)
        self.assertIn("HYDRA_DOMAIN=hydra.example.lan\n# ", new.replace("\n\n", "\n"))
        self.assertIn("# Lowest level the sync reads\n", new)
        self.assertIn("(the AI analyses warning and above", out.stdout)


class BackupVerify(unittest.TestCase):
    """hydra backup verify: a good backup passes; a damaged or incomplete one is reported (read-only)."""

    def test_a_partial_backup_is_not_usable(self):
        """Audit P4-12: a ClickHouse table that failed was only "skipped" and the backup was called OK."""
        with tempfile.TemporaryDirectory() as t:
            self.make(t, manifest_extra="failed=\nch_tables=ai_reports alert_events\n", ch=("ai_reports", "alert_events"))
            self.assertEqual(self.run_verify(t).returncode, 0, "every table there: usable")
        with tempfile.TemporaryDirectory() as t:
            self.make(t, manifest_extra="failed=\nch_tables=ai_reports alert_events\n", ch=("ai_reports",))
            out = self.run_verify(t)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("ClickHouse table alert_events is missing", out.stdout)
        with tempfile.TemporaryDirectory() as t:
            self.make(t, manifest_extra="failed=ClickHouse table alert_events\nch_tables=\n")
            out = self.run_verify(t)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("PARTIAL", out.stdout)

    def test_restore_reports_errors_and_keeps_tables(self):
        body = (ROOT / "backup.sh").read_text(encoding="utf-8")
        restore = body[body.index("do_restore() {"):body.index("\n}\n", body.index("do_restore() {"))]
        self.assertNotIn("TRUNCATE", restore, "a failed load must not leave the table empty")
        self.assertIn("EXCHANGE TABLES hydra.${t}__restore AND hydra.${t}", restore)
        self.assertIn("grep -vc 'already exists'", restore, "PostgreSQL errors are counted")
        self.assertIn("return 3", restore, "a restore with errors does not end with OK")
        self.assertIn('write_status partial', body)

    def test_rotation_only_after_a_good_backup(self):
        """Audit P4-11: old backups were rotated out before the new one was checked, so failing nightly
        backups could push out every good one."""
        body = (ROOT / "backup.sh").read_text(encoding="utf-8")
        do_backup = body[body.index("do_backup() {"):body.index("\n}\n", body.index("do_backup() {"))]
        self.assertLess(do_backup.index('do_verify "${plain}"'), do_backup.index("xargs -r rm -f"),
                        "verify the new backup first, rotate afterwards")

    def make(self, t, pg=True, damage=False, manifest_extra="", ch=None):
        import tarfile, gzip
        w = f"{t}/w"
        os.makedirs(f"{w}/in/secrets")
        open(f"{w}/in/.env", "w").write("HYDRA_DOMAIN=example.lan\n")
        open(f"{w}/in/secrets/holmes_api_key", "w").write("x")
        with tarfile.open(f"{w}/files.tar.gz", "w:gz") as tf:
            tf.add(f"{w}/in/.env", ".env")
            tf.add(f"{w}/in/secrets", "secrets")
        if pg:
            with gzip.open(f"{w}/postgres.sql.gz", "wt") as fh:
                fh.write("--\n-- PostgreSQL database cluster dump\n--\n")
        open(f"{w}/MANIFEST", "w").write("created=2026-12-31T00:00:00Z\nhydra_version=abc\nskipped=\n" + manifest_extra)
        for name in ch or ():
            os.makedirs(f"{w}/clickhouse", exist_ok=True)
            with gzip.open(f"{w}/clickhouse/{name}.native.gz", "wb") as fh:
                fh.write(b"native")
        out = f"{t}/b/hydra-backup-20261231-000000.tar.gz"
        os.makedirs(f"{t}/b", exist_ok=True)
        with tarfile.open(out, "w:gz") as tf:
            for n in ("files.tar.gz", "MANIFEST") + (("postgres.sql.gz",) if pg else ()):
                tf.add(f"{w}/{n}", n)
            if ch:
                tf.add(f"{w}/clickhouse", "clickhouse")
        if damage:
            with open(out, "r+b") as fh:
                fh.seek(40)
                fh.write(b"\0" * 64)
        return out

    def run_verify(self, t):
        body = read("backup.sh")
        # do_verify and the small helpers it uses (which backups exist, plain or encrypted)
        fn = "\n".join(re.search(rf"(?ms)^{name}\(\) \{{.*?^\}}", body).group(0)
                       for name in ("backups", "is_plain", "encrypted_for_us", "do_verify"))
        fn = 'RECIPIENT=/nonexistent KEY_FILE=""\n' + fn
        script = ('say(){ echo "$*"; }; ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; die(){ echo "DIE $*"; exit 1; }\n'
                  f'BACKUP_DIR={t}/b\n' + fn + "\ndo_verify\n")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)

    def test_good_backup(self):
        with tempfile.TemporaryDirectory() as t:
            self.make(t)
            out = self.run_verify(t)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Usable for a restore", out.stdout)

    def test_missing_postgres_and_damage(self):
        with tempfile.TemporaryDirectory() as t:
            self.make(t, pg=False)
            out = self.run_verify(t)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("no PostgreSQL dump", out.stdout)
        with tempfile.TemporaryDirectory() as t:
            self.make(t, damage=True)
            out = self.run_verify(t)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("WARN", out.stdout)


class RetiredKeepCleanup(unittest.TestCase):
    """The one-time cleanup of Keep (install.sh): archive first, then only what is provably Hydra's;
    the old webhook key goes only when zabbix_webhook_key holds the same value."""

    FAKE_DOCKER = r'''#!/bin/bash
echo "docker $*" >> "$CALLS"
case "$1 $2" in
  "volume inspect") case "${@: -1}" in hydra-aiops_keep_state) echo "hydra-aiops/keep_state";; *) exit 1;; esac ;;
  "compose --env-file") shift 3; case "$*" in *"SELECT 1 FROM pg_database"*) echo 1;; *pg_dump*) echo "-- dump";; *) :;; esac ;;
  "run --rm") out=$(printf '%s\n' "$@" | grep ':/out$' | cut -d: -f1); echo tar > "$out/volumes.tar.gz" ;;
  "image inspect") case "${@: -1}" in us-central1-docker.pkg.dev/keephq/keep/keep-api:0.55.0) exit 0;; *) exit 1;; esac ;;
  *) : ;;
esac
'''

    def run_cleanup(self, same_key: bool):
        import shutil
        if not shutil.which("bash"):
            self.skipTest("bash not available")
        fn = re.search(r"(?ms)^retire_keep_leftovers\(\) \{.*?^\}", read("install.sh")).group(0)
        t = tempfile.mkdtemp()
        for d in ("bin", "h/secrets", "b", "h/runtime/keep/workflows", "h/runtime/intake"):
            os.makedirs(f"{t}/{d}")
        open(f"{t}/h/runtime/keep/workflows/a.yaml", "w").close()
        for f, v in (("pg_keep_password", "x"), ("keep_nextauth_secret", "x"), ("keep_zabbix_api_key", "K1"),
                     ("zabbix_webhook_key", "K1" if same_key else "K2"), ("holmes_api_key", "x")):
            with open(f"{t}/h/secrets/{f}", "w") as fh:
                fh.write(v)
        with open(f"{t}/bin/docker", "w") as fh:
            fh.write(self.FAKE_DOCKER)
        os.chmod(f"{t}/bin/docker", 0o755)
        script = ('ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; info(){ :; }\n'
                  f'env_get(){{ case "$1" in BACKUP_DIR) echo {t}/b;; *) echo "${{2:-}}";; esac; }}\n'
                  f'SCRIPT_DIR={t}/h; SECRETS_DIR={t}/h/secrets; ENV_FILE={t}/h/.env; PG_LOCAL=true\n'
                  + fn + "\nretire_keep_leftovers\n")
        env = dict(os.environ, PATH=f"{t}/bin:" + os.environ.get("PATH", ""), CALLS=f"{t}/calls.log")
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return t, open(f"{t}/calls.log").read().splitlines()

    def test_archive_first_and_only_hydras(self):
        t, calls = self.run_cleanup(same_key=True)
        deleted = [c for c in calls if " rm " in f" {c} " or "DROP" in c]
        first_delete = min(i for i, c in enumerate(calls) if c in deleted)
        first_archive = min(i for i, c in enumerate(calls) if " run --rm " in c or "pg_dump" in c)
        self.assertLess(first_archive, first_delete, "the archive is written before anything is deleted")
        arch = [n for n in os.listdir(f"{t}/b") if n.startswith("retired-keep-")]
        self.assertEqual(len(arch), 1)
        import tarfile
        names = tarfile.open(f"{t}/b/{arch[0]}").getnames()
        self.assertTrue({"./keep-db.sql.gz", "./volumes.tar.gz", "./runtime-keep.tar.gz"} <= set(names), names)
        self.assertIn("docker volume rm hydra-aiops_keep_state", deleted)
        self.assertIn("docker image rm us-central1-docker.pkg.dev/keephq/keep/keep-api:0.55.0", deleted)
        self.assertEqual(sorted(os.listdir(f"{t}/h/secrets")), ["holmes_api_key", "zabbix_webhook_key"])
        self.assertEqual(os.listdir(f"{t}/h/runtime"), ["intake"])

    def test_old_key_stays_when_it_differs(self):
        t, _calls = self.run_cleanup(same_key=False)
        self.assertIn("keep_zabbix_api_key", os.listdir(f"{t}/h/secrets"))


class HelpCoversEveryCommand(unittest.TestCase):
    """hydra help: every command the dispatcher knows is in a help topic; the short help fits one screen."""

    ALIASES = {"--help", "--version", "-h", "help", "down", "err", "health", "log", "menu", "post", "proba", "totp",
               "up", "upgrade", "url"}

    def test_topics(self):
        src = read("hydra")
        main = re.search(r"^main\(\) \{.*?^\}", src, re.S | re.M).group(0)
        cmds = {c for line in re.findall(r"^    ([a-z0-9|-]+)\)", main, re.M) for c in line.split("|")}
        topics = re.search(r"^usage_topic\(\) \{.*?^\}", src, re.S | re.M).group(0)
        missing = sorted(c for c in cmds - self.ALIASES if f"  hydra {c}" not in topics)
        self.assertEqual(missing, [], "add these commands to a topic in usage_topic()")
        short = re.search(r"^usage\(\) \{.*?cat <<EOF\n(.*?)\nEOF", src, re.S | re.M).group(1)
        self.assertLessEqual(len(short.splitlines()), 24, "the short help must fit one screen")
        for t in re.search(r"^HELP_TOPICS=\((.*?)\)", src, re.M).group(1).split():
            self.assertIn(f"\n  {t} ", short)

    def test_every_loadtest_command_in_both_helps(self):
        src = read("hydra")
        body = re.search(r"^cmd_loadtest\(\) \{.*?^\}", src, re.S | re.M).group(0)
        subs = {c for line in re.findall(r"^    ([a-z|*]+)\)", body, re.M) for c in line.split("|")} - {"*", "start", "help"}
        own = re.search(r"help\|\*\)\n      cat <<EOF\n(.*?)\nEOF", body, re.S).group(1)
        topic = re.search(r"    loadtest\) cat <<EOF\n(.*?)\nEOF", src, re.S).group(1)
        for name, text in (("hydra loadtest help", own), ("hydra help loadtest", topic)):
            missing = sorted(c for c in subs if f"hydra loadtest {c}" not in text and not (c == "plan" and "plan" in text))
            self.assertEqual(missing, [], f"{name} must list these")
