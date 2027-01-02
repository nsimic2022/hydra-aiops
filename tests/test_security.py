"""Security as agreed: read-only AI, secrets only as Docker secrets, isolated networks, SSO in front of
everything, a strict CSP, typed SQL parameters, least-privilege ClickHouse accounts — checked in the
files AND against a running portal (a real HTTP server on a free port, no ClickHouse needed)."""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from _common import (
    PORTAL,
    ROOT,
    can_read_compose,
    free_port,
    load_yaml,
    portal_code,
    read,
)

DB_SERVICES = {"postgres", "redis", "clickhouse"}
INTERNAL_NETS = {"hydra_internal", "hydra_data"}


@unittest.skipUnless(can_read_compose(), "PyYAML not installed (apt install python3-yaml)")
class Compose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = load_yaml("docker-compose.yml")

    def test_internal_networks_have_no_way_out(self):
        for name in INTERNAL_NETS:
            with self.subTest(net=name):
                self.assertTrue(self.c["networks"][name].get("internal"), f"{name} must be internal: true")

    def test_databases_only_on_internal_networks(self):
        for name in DB_SERVICES:
            nets = set(self.c["services"][name].get("networks") or [])
            with self.subTest(service=name):
                self.assertTrue(nets, "no network")
                self.assertLessEqual(nets, INTERNAL_NETS, f"{name} is on {nets - INTERNAL_NETS}")

    def test_what_runs_commands_shares_no_network_with_header_trusting_services(self):
        """R3 (docs/modules.md): the load test (the only thing that writes to a Zabbix, a test one) never shares
        a network with the services that trust Authelia's identity headers."""
        svc = self.c["services"]
        nets = {n: set(s.get("networks") or []) for n, s in svc.items()}
        trusting = {"portal", "intake", "netbox", "netbox-worker", "superset", "authelia"}
        runners = [n for n, ns in nets.items() if ns & {"hydra_loadtest"}]
        self.assertEqual(runners, ["loadtest"])
        for r in runners:
            for t in trusting - {r}:
                with self.subTest(runner=r, service=t):
                    self.assertEqual(nets[r] & nets[t], set())

    def test_nothing_in_hydra_can_change_the_infrastructure(self):
        """Hydra collects, analyses and notifies; people fix. No automation tool (Rundeck, StackStorm or
        alike), no network for jobs that go out to devices."""
        svc = self.c["services"]
        for name, s in svc.items():
            with self.subTest(service=name):
                image = str(s.get("image") or "")
                self.assertFalse(any(x in image.lower() for x in ("rundeck", "stackstorm", "ansible", "awx", "saltstack")),
                                 f"{name} runs an automation tool: {image}")
        self.assertFalse(set(self.c.get("networks") or {}) & {"hydra_jobs", "hydra_st2jobs", "hydra_rundeck", "hydra_automation"})

    def test_no_privileged_no_docker_socket_no_host_network(self):
        for name, s in self.c["services"].items():
            with self.subTest(service=name):
                self.assertFalse(s.get("privileged"), "privileged")
                self.assertNotEqual(s.get("network_mode"), "host")
                self.assertNotEqual(s.get("pid"), "host")
                vols = " ".join(v if isinstance(v, str) else str(v.get("source", "")) for v in s.get("volumes") or [])
                self.assertNotIn("docker.sock", vols)
                self.assertLessEqual(set(s.get("cap_add") or []), {"NET_BIND_SERVICE", "SYS_NICE"})

    def test_only_the_edge_publishes_ports(self):
        published = {n: s.get("ports") for n, s in self.c["services"].items() if s.get("ports")}
        self.assertEqual(set(published), {"traefik", "vector", "llm-tunnel"})
        self.assertEqual(sorted(published["traefik"]), ["443:443", "80:80"])
        # the tunnel (optional, profile llmtunnel): one port, on which the AI server's client connects in
        self.assertEqual(published["llm-tunnel"], ["${LLM_TUNNEL_PORT:-2222}:2222"])
        self.assertEqual(sorted(published["vector"]), ["514:514/tcp", "514:514/udp", "8687:8687/tcp"])

    def test_secrets_are_files_from_secrets_dir(self):
        for name, sec in self.c["secrets"].items():
            with self.subTest(secret=name):
                self.assertTrue(str(sec.get("file", "")).startswith("./secrets/"), sec)

    def test_no_password_values_in_environment(self):
        bad = []
        for name, s in self.c["services"].items():
            env = s.get("environment") or {}
            for k, v in (env.items() if isinstance(env, dict) else [tuple((e.split("=", 1) + [""])[:2]) for e in env]):
                if re.search(r"(PASSWORD|SECRET|TOKEN|API_KEY)$", str(k)) and v and not re.match(r"^\$\{|^/run/secrets/", str(v)):
                    bad.append(f"{name}: {k}={v}")
        self.assertEqual(bad, [])

    def test_portal_runs_unprivileged_and_read_only(self):
        p = self.c["services"]["portal"]
        self.assertTrue(p.get("read_only"))
        self.assertTrue(p.get("user"))
        self.assertIn("no-new-privileges:true", p.get("security_opt") or [])
        rw = [v for v in p["volumes"] if isinstance(v, str) and not v.endswith(":ro")]
        # the only writable mounts: skill editor, portal settings, the local users file (Settings → Users)
        self.assertEqual(sorted(x.split(":")[0] for x in rw),
                         ["./runtime/authelia/users.yml", "./runtime/portal", "./runtime/skills"])

    def test_holmes_and_intake_get_config_read_only(self):
        for svc in ("holmes", "intake"):
            for v in self.c["services"][svc].get("volumes") or []:
                if isinstance(v, str) and v.startswith("./config"):
                    with self.subTest(service=svc, volume=v):
                        self.assertTrue(v.endswith(":ro"))


class EdgeAndSso(unittest.TestCase):
    def test_every_browser_route_strips_identity_and_uses_authelia(self):
        dyn = read("config/traefik/dynamic.yml")
        routers = re.findall(r"(?ms)^    ([a-z0-9-]+):\n      rule: .*?\n      middlewares: \[([^\]]*)\]", dyn)
        self.assertGreater(len(routers), 4)
        for name, mws in routers:
            with self.subTest(router=name):
                self.assertIn("strip-identity-headers", mws)
                if name not in ("legacy-zabbix-webhook", "zabbix-webhook", "authelia", "netbox-api-internal"):  # the last: internal API door, own test
                    self.assertIn("authelia", mws)
        self.assertRegex(dyn, r'Remote-User: ""')
        self.assertRegex(dyn, r'Remote-Groups: ""')

    def test_no_route_to_holmes_or_internal_ports(self):
        dyn = read("config/traefik/dynamic.yml")
        self.assertNotRegex(dyn, r"url: \"http://holmes")
        self.assertNotRegex(dyn, r"url: \"http://vector")

    def test_webhook_only_from_zabbix_and_only_its_path(self):
        dyn = read("config/traefik/dynamic.yml")
        self.assertRegex(dyn, r"legacy-zabbix-webhook:\n\s+rule: .*PathPrefix\(`/alerts/event/zabbix`\) && Method\(`POST`\)")
        self.assertRegex(dyn, r"\n    zabbix-webhook:\n\s+rule: .*\(Path\(`/alerts/zabbix`\) \|\| Path\(`/webhook/zabbix`\)\) && Method\(`POST`\)")
        for router in ("legacy-zabbix-webhook", "\n    zabbix-webhook"):
            block = dyn.split(router + ":", 1)[1].split("tls:", 1)[0]
            with self.subTest(router=router):
                self.assertIn("zabbix-only", block)
                self.assertNotIn("authelia", block)
                self.assertIn("service: intake", block, "every Zabbix webhook address goes to hydra-intake")

    def test_intake_is_locked_down(self):
        """hydra-intake: no root, no capabilities, read-only file system, no published port, no database
        network, only the secrets it needs (receives Zabbix, writes to Vector and the portal)."""
        import yaml
        svc = yaml.safe_load(read("docker-compose.yml"))["services"]["intake"]
        self.assertTrue(svc["read_only"])
        self.assertEqual(svc["user"], "65534:65534")
        self.assertEqual(svc["cap_drop"], ["ALL"])
        self.assertIn("no-new-privileges:true", svc["security_opt"])
        self.assertNotIn("ports", svc)
        self.assertEqual(svc["networks"], ["hydra_edge"])
        self.assertEqual(sorted(svc["secrets"]), ["holmes_api_key", "smtp_password", "vector_ingest_password",
                                                  "zabbix_webhook_key"])
        self.assertIn("./config/portal:/portal:ro", svc["volumes"])
        self.assertIn("./config/intake:/app:ro", svc["volumes"])
        self.assertIn("healthcheck", svc)
        self.assertIn("mem_limit", svc)

    def test_authelia_denies_by_default_and_protects_admin_paths(self):
        a = read("config/authelia/configuration.yml")
        self.assertIn("default_policy: 'deny'", a)
        self.assertRegex(a, r"(?s)'\^/\+internal\.\*\$'\s+policy: 'deny'")
        for path in ("settings", "api/+settings", "api/+users", "api/+inventory", "downloads/"):
            self.assertIn(path, a)


class PortalCode(unittest.TestCase):
    def setUp(self):
        import server
        self.s = server

    def test_csp_is_strict(self):
        csp = self.s.SECURITY_HEADERS["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp.split("style-src")[0])
        self.assertNotIn("unsafe-eval", csp)
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertIn("base-uri 'none'", csp)
        self.assertEqual(self.s.SECURITY_HEADERS["X-Content-Type-Options"], "nosniff")

    def test_sql_never_formats_request_values(self):
        """f-string SQL may only use known constants / validated fragments; values are {name:Type} parameters."""
        allowed = {"LOG_PATTERN", "window", "k", "upd", "ack", "where", "cols", "_INV_ORDER"}
        src = portal_code()
        bad = []
        for m in re.finditer(r'_ch_query\(\s*f("""|")(.*?)\1', src, re.S):
            body = m.group(2).replace("{{", "").replace("}}", "")
            for name in re.findall(r"\{([^{}:!]+)", body):
                if name.strip() == "','.join(repr(i) for i in ids)":
                    continue   # import ids, checked by a regex first
                root = re.split(r"[\[\.\(\s]", name.strip())[0]
                if root not in allowed:
                    bad.append(f"line {src[:m.start()].count(chr(10)) + 1}: {{{name}}}")
        self.assertEqual(bad, [])

    def test_hydra_only_reads_zabbix(self):
        methods = set()
        for text in (portal_code(), read("install.sh"), read("hydra"), read("diag.sh"), read("testlinks.sh")):
            methods |= set(re.findall(r'"method"\s*:\s*"([a-z]+\.[a-zA-Z]+)"', text))
            methods |= set(re.findall(r'\(\s*"([a-z]+\.(?:get|create|update|delete|acknowledge|massupdate|execute))"', text))
        self.assertTrue(methods)
        self.assertEqual({m for m in methods if not (m.endswith(".get") or m == "apiinfo.version")}, set())

    def test_holmes_tools_are_read_only(self):
        t = read("config/holmes/custom_toolsets.yaml")
        self.assertRegex(t, r'(?s)netbox_request.*?methods: \["GET"\]')
        self.assertIn("ONLY methods ending in \".get\" are allowed", t)
        self.assertIn("hydra_ro:", read("config/holmes/holmes-entrypoint.sh"))

    def test_internal_endpoints_compare_keys_in_constant_time(self):
        src = portal_code()
        self.assertGreaterEqual(src.count("hmac.compare_digest(given.encode(), key.encode())"), 2)


class ClickHouseGrants(unittest.TestCase):
    def setUp(self):
        self.sql = read("config/clickhouse/init_schema.sql")

    def grants(self, user):
        return re.findall(rf"GRANT\s+([A-Z ,()a-z_]+?)\s+ON\s+([a-z_.*]+)\s+TO\s+{user}\b", self.sql)

    def test_writer_may_only_insert(self):
        g = self.grants("hydra_writer")
        self.assertTrue(g)
        self.assertEqual({p.strip() for p, _ in g}, {"INSERT"})

    def test_reader_may_only_select_and_is_read_only(self):
        g = self.grants("hydra_ro")
        self.assertEqual({p.strip() for p, _ in g}, {"SELECT"})
        self.assertRegex(self.sql, r"(?s)CREATE USER IF NOT EXISTS hydra_ro.*?readonly")

    def test_portal_account_inserts_into_its_tables_only(self):
        g = self.grants("hydra_rating")
        self.assertEqual({p.strip() for p, _ in g}, {"INSERT"})
        self.assertEqual({t for _, t in g}, {"hydra.ai_ratings", "hydra.incident_dismissals", "hydra.inventory",
                                             "hydra.inventory_imports", "hydra.case_vectors"})

    def test_no_dangerous_grants(self):
        self.assertNotRegex(self.sql, r"GRANT\s+(ALL|ALTER|DROP|TRUNCATE|CREATE|SYSTEM)")

    def test_pattern_view_runs_as_definer(self):
        """Without it, Vector's insert-only account would need SELECT and every log insert would fail."""
        self.assertRegex(self.sql, r"mv_log_patterns_hourly TO hydra\.log_patterns_hourly\s+DEFINER = CURRENT_USER SQL SECURITY DEFINER")


class HolmesToolsets(unittest.TestCase):
    """Read-only AI: every built-in HolmesGPT toolset that runs commands or reaches the network is OFF in
    full mode (config.yaml), not only in light mode. Audit P3-02: connectivity_check is on upstream by default."""

    MUST_BE_OFF = ("bash", "internet", "connectivity_check", "robusta")

    def test_network_and_shell_toolsets_are_off(self):
        import yaml
        cfg = yaml.safe_load((ROOT / "config/holmes/config.yaml").read_text(encoding="utf-8"))
        ts = cfg.get("toolsets") or {}
        for name in self.MUST_BE_OFF:
            self.assertIn(name, ts, f"{name} must be listed (an unlisted toolset keeps its upstream default)")
            self.assertIs(ts[name].get("enabled"), False, f"{name} must be enabled: false")


class SignedUpdates(unittest.TestCase):
    """Audit P4-07/P4-08: hydra update and hydra paste run code from git as root. Once a key is trusted on the
    server (/etc/hydra/allowed_signers), only commits signed with it are installed or run."""

    def check(self, repo, rev, signers):
        r = subprocess.run(["bash", "-c", f'. "{ROOT}/lib/common.sh"; hydra_check_signature "$1" "$2"', "x", repo, rev],
                           env=dict(os.environ, HYDRA_SIGNERS_FILE=signers), capture_output=True, text=True)
        return r.returncode

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen (openssh-client)")
    def test_signed_unsigned_and_foreign_commits(self):
        with tempfile.TemporaryDirectory() as t:
            for k in ("release", "other"):
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", k, "-f", f"{t}/{k}"], check=True)
            repo = f"{t}/repo"
            g = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.lan", "-c", "gpg.format=ssh",
                 "-c", "gpg.ssh.program=ssh-keygen", "-c", "commit.gpgsign=false"]
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "unsigned"], check=True)
            subprocess.run(g + ["-c", f"user.signingkey={t}/other", "commit", "-q", "-S", "--allow-empty", "-m", "foreign"], check=True)
            subprocess.run(g + ["-c", f"user.signingkey={t}/release", "commit", "-q", "-S", "--allow-empty", "-m", "signed"], check=True)
            signers = f"{t}/allowed_signers"
            Path(signers).write_text(f'hydra-release namespaces="git" {Path(t, "release.pub").read_text().strip()}\n')
            self.assertEqual(self.check(repo, "HEAD", signers), 0, "signed with the trusted key")
            self.assertEqual(self.check(repo, "HEAD~1", signers), 1, "signed with another key: refused")
            self.assertEqual(self.check(repo, "HEAD~2", signers), 1, "unsigned: refused")
            self.assertEqual(self.check(repo, "HEAD~2", f"{t}/none"), 2, "no trusted key on the server: not checked")

    def test_update_and_paste_check_before_they_run(self):
        inst = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertLess(inst.index('hydra_check_signature "${SCRIPT_DIR}" FETCH_HEAD'), inst.index("_git merge --ff-only"))
        self.assertLess(inst.index('hydra_check_signature "${SCRIPT_DIR}" FETCH_HEAD'), inst.index("_git reset --hard --quiet FETCH_HEAD"))
        self.assertNotIn("pull --ff-only", inst, "no git pull: fetch, check, then move")
        cli = (ROOT / "hydra").read_text(encoding="utf-8")
        paste = cli[cli.index("cmd_paste() {"):cli.index("\n}\n", cli.index("cmd_paste() {"))]
        self.assertLess(paste.index("hydra_check_signature"), paste.index('bash -c "${src}"'))
        self.assertLess(paste.index("--- commands ---"), paste.index("Run them?"), "the commands are shown before the question")
        common = (ROOT / "lib/common.sh").read_text(encoding="utf-8")
        self.assertIn("/etc/hydra/allowed_signers", common, "the trusted keys live outside the repository")


class Licences(unittest.TestCase):
    def test_bundled_code_is_credited(self):
        notice = read("NOTICE")
        self.assertIn("Drain3", notice)
        self.assertIn("Svelte", notice)
        self.assertTrue((ROOT / "config/portal/vendor/drain3/LICENSE.txt").is_file())
        self.assertTrue((ROOT / "ui/THIRD_PARTY_LICENSES.md").is_file())


class RunningPortal(unittest.TestCase):
    """A real portal process: who may call what, CSRF, internal keys, static files, headers."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = cls.tmp.name
        secrets = os.path.join(t, "secrets")
        os.makedirs(secrets)
        with open(os.path.join(secrets, "holmes_api_key"), "w") as fh:
            fh.write("test-internal-key-123")
        for name, value in getattr(cls, "EXTRA_SECRETS", {}).items():
            with open(os.path.join(secrets, name), "w") as fh:
                fh.write(value)
        cls.port = free_port()
        env = dict(os.environ, PORTAL_PORT=str(cls.port), PORTAL_DATA_DIR=os.path.join(t, "pd"),
                   HYDRA_SKILLS_DIR=str(ROOT / "config/holmes/skills"),
                   HYDRA_SKILLS_DATA=os.path.join(t, "sk"), HYDRA_SECRETS_DIR=secrets, HYDRA_USERS_FILE=os.path.join(t, "users.yml"),
                   CLICKHOUSE_HOST="", HYDRA_DOMAIN="hydra.test")
        cls.proc = subprocess.Popen([sys.executable, str(PORTAL / "server.py")], cwd=str(PORTAL), env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                cls.req("GET", "/healthz")
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("portal did not start: " + cls.proc.stdout.read(3000).decode(errors="replace"))

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.tmp.cleanup()

    @classmethod
    def req(cls, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        h = {"Host": "portal.hydra.test"}
        h.update(headers or {})
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        if data is not None:
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        c.close()
        return out

    SUPER = {"Remote-User": "admin", "Remote-Groups": "Hydra-SuperAdmins"}
    USER = {"Remote-User": "u1", "Remote-Groups": "Hydra-Users"}
    ORIGIN = {"Origin": "https://portal.hydra.test"}

    def test_security_headers_on_every_answer(self):
        for path in ("/", "/healthz", "/api/status", "/nope", "/ui/hydra-ui.js"):
            st, h, _ = self.req("GET", path, self.USER)
            with self.subTest(path=path, status=st):
                self.assertIn("script-src 'self'", h.get("Content-Security-Policy", ""))
                self.assertEqual(h.get("X-Content-Type-Options"), "nosniff")

    def test_admin_reads_need_a_super_admin(self):
        paths = ["/api/settings", "/api/settings/skills", "/api/settings/anomaly", "/api/settings/skill?name=disk_space",
                 "/api/users", "/api/inventory", "/api/inventory/template.csv", "/downloads/zabbix-hydra.yaml",
                 "/api/settings/x/../skills"]
        for p in paths:
            with self.subTest(path=p):
                self.assertEqual(self.req("GET", p, self.USER)[0], 403)
                self.assertEqual(self.req("GET", p)[0], 403)
                self.assertNotEqual(self.req("GET", p, self.SUPER)[0], 403)

    def test_admin_writes_need_super_admin_and_the_portal_origin(self):
        for p, body in (("/api/settings/anomaly", {"action": "run"}), ("/api/settings/skills", {"action": "enable", "name": "x"}),
                        ("/api/users", {"action": "disable", "username": "x"}), ("/api/inventory/remove", {"scope": "x"})):
            with self.subTest(path=p):
                self.assertEqual(self.req("POST", p, {**self.SUPER}, body)[0], 403, "no Origin must be refused")
                self.assertEqual(self.req("POST", p, {**self.SUPER, "Origin": "https://evil.example"}, body)[0], 403)
                self.assertEqual(self.req("POST", p, {**self.USER, **self.ORIGIN}, body)[0], 403)

    def test_user_actions_need_the_portal_origin(self):
        for p, body in (("/api/ask/stream", {"ask": "hi"}), ("/api/rating", {"id": "1", "rating": 5}),
                        ("/api/ai/reanalyze", {"event": "1"}), ("/api/incident/dismiss", {"event": "1"}),
                        ("/api/zabbix/sync", {}), ("/api/me/password", {"old": "a", "new": "b"})):
            with self.subTest(path=p):
                self.assertEqual(self.req("POST", p, {**self.USER, "Origin": "https://evil.example"}, body)[0], 403)

    def test_internal_endpoints_need_the_key(self):
        for method, p in (("POST", "/internal/ask"), ("POST", "/internal/ai/stop"), ("POST", "/internal/zabbix/sync"),
                          ("GET", "/internal/ai"), ("GET", "/internal/llm/v1/models"),
                          ("POST", "/internal/llm/v1/chat/completions")):
            with self.subTest(path=p):
                self.assertEqual(self.req(method, p, {**self.SUPER}, {} if method == "POST" else None)[0], 401)
                self.assertEqual(self.req(method, p, {"X-API-KEY": "wrong"}, {} if method == "POST" else None)[0], 401)

    def test_the_portal_no_longer_takes_the_zabbix_webhook(self):
        """The Zabbix webhook goes to hydra-intake (Traefik); the portal has no such route any more."""
        self.assertIn(self.req("POST", "/webhook/zabbix", {}, {"id": "1"})[0], (403, 404, 405))

    def test_alert_questions_are_accepted_at_once(self):
        """hydra_async: the portal answers 202 at once (hydra-intake never waits for the AI)."""
        t = time.time()
        code = self.req("POST", "/internal/ask", {"X-API-Key": "test-internal-key-123"},
                        {"ask": "Investigate", "hydra_async": "yes", "hydra_event": "x", "hydra_r_name": "n"})[0]
        self.assertEqual(code, 202)
        self.assertLess(time.time() - t, 5)

    def test_cloud_relay_needs_the_key_as_bearer(self):
        """The relay takes the HolmesGPT key only as 'Authorization: Bearer' (what LiteLLM sends), and is off by default."""
        for auth in ("Bearer wrong", "wrong", ""):
            with self.subTest(auth=auth):
                self.assertEqual(self.req("GET", "/internal/llm/v1/models", {"Authorization": auth})[0], 401)

    def test_only_listed_files_are_served(self):
        for p in ("/server.py", "/../server.py", "/static/index.html", "/%2e%2e/server.py", "/ui/../../server.py",
                  "//etc/passwd", "/vendor/drain3/drain.py", "/index.html;/../server.py"):
            with self.subTest(path=p):
                st, _, body = self.req("GET", p, self.SUPER)
                self.assertIn(st, (403, 404), p)
                self.assertNotIn(b"def ", body)

    def test_page_and_bundle_are_served(self):
        st, h, body = self.req("GET", "/", self.USER)
        self.assertEqual(st, 200)
        self.assertIn(b'<script src="/ui/hydra-ui.js"></script>', body)
        st, h, _ = self.req("GET", "/ui/hydra-ui.js", self.USER)
        self.assertEqual(st, 200)
        self.assertIn("javascript", h["Content-Type"])

    def test_old_settings_page_redirects(self):
        st, h, _ = self.req("GET", "/settings", self.SUPER)
        self.assertEqual((st, h.get("Location")), (302, "/#settings"))

    def test_unknown_methods_refused(self):
        self.assertIn(self.req("PUT", "/api/status", self.SUPER, {})[0], (405, 501))
        self.assertEqual(self.req("POST", "/api/status", {**self.SUPER, **self.ORIGIN}, {})[0], 405)

    def test_bad_input_is_rejected_not_crashing(self):
        st, _, body = self.req("POST", "/api/settings/anomaly", {**self.SUPER, **self.ORIGIN}, {"action": "save", "values": {"days": 999}})
        self.assertEqual(st, 400)
        self.assertIn(b"between 2 and 28", body)
        st, _, _ = self.req("POST", "/api/settings/anomaly", {**self.SUPER, **self.ORIGIN}, b"{not json")
        self.assertEqual(st, 400)
        st, _, _ = self.req("GET", "/api/incident/memory?id=1;DROP", self.USER)
        self.assertEqual(st, 404)


class OnlyThroughTraefik(RunningPortal):
    """Audit P1-04: another container on the Docker network could call portal:8080 directly with a forged
    Remote-Groups: Hydra-SuperAdmins. With proxy_key set, only requests carrying Traefik's X-Hydra-Proxy count."""

    EXTRA_SECRETS = {"proxy_key": "0123456789abcdef0123456789abcdef"}
    PROXY = {"X-Hydra-Proxy": "0123456789abcdef0123456789abcdef"}

    def test_direct_calls_are_refused(self):
        for method, path, body in (("GET", "/api/users", None), ("GET", "/api/status", None), ("GET", "/", None),
                                   ("POST", "/api/users", {"user": "evil", "role": "super"})):
            code, _, raw = self.req(method, path, dict(self.SUPER, **self.ORIGIN), body)
            self.assertEqual(code, 403, f"{method} {path} without Traefik's header")
            self.assertIn(b"through Traefik", raw)
            code, _, _ = self.req(method, path, dict(self.SUPER, **self.ORIGIN, **{"X-Hydra-Proxy": "guess"}), body)
            self.assertEqual(code, 403, f"{method} {path} with a wrong header")

    def test_through_traefik_works(self):
        code, _, raw = self.req("GET", "/api/users", dict(self.SUPER, **self.PROXY))
        self.assertNotIn(b"through Traefik", raw)
        self.assertEqual(self.req("GET", "/api/users", dict(self.USER, **self.PROXY))[0], 403,
                         "through Traefik the role check still applies")
        for path in ("/", "/api/status"):            # no data here: any answer but the proxy refusal
            code, _, raw = self.req("GET", path, dict(self.USER, **self.PROXY))
            self.assertNotIn(b"through Traefik", raw, path)

    def test_health_and_internal_keep_their_own_check(self):
        self.assertEqual(self.req("GET", "/healthz")[0], 200)
        self.assertEqual(self.req("GET", "/internal/ai")[0], 401, "internal: the API key, not the proxy header")
        self.assertEqual(self.req("GET", "/internal/ai", {"X-API-Key": "test-internal-key-123"})[0], 200)

    def setUp(self):
        # the parent's tests assume no proxy key: they run in RunningPortal itself
        if self._testMethodName not in type(self).__dict__:
            self.skipTest("covered by RunningPortal")


class TraefikProxyKey(unittest.TestCase):
    """The pieces of P1-04 outside the portal: Traefik adds the header on every portal route."""

    def test_traefik_keeps_the_portal_csp(self):
        """Audit P2-02: Traefik's headers middleware SETS Content-Security-Policy, so the portal's strict policy
        was replaced by "frame-ancestors …" alone. The portal route uses a middleware without a CSP."""
        import yaml
        text = (ROOT / "config/traefik/dynamic.yml").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("{{")]
        cfg = yaml.safe_load(re.sub(r"\{\{[^}]*\}\}", "x", "\n".join(lines)))
        mw = cfg["http"]["middlewares"]
        portal = mw["security-headers-portal"]["headers"]
        self.assertNotIn("contentSecurityPolicy", portal)
        others = dict(mw["security-headers"]["headers"])
        others.pop("contentSecurityPolicy")
        self.assertEqual(portal, others, "everything else the same")
        for name, r in cfg["http"]["routers"].items():
            if r.get("service") == "portal":
                self.assertIn("security-headers-portal", r["middlewares"], name)
                self.assertNotIn("security-headers", r["middlewares"], name)
        csp = (ROOT / "config/portal/http_app.py").read_text(encoding="utf-8")
        self.assertIn("frame-ancestors 'self'", csp, "the portal's own CSP keeps the anti-framing rule")

    def test_superset_and_netbox_are_reachable_only_from_traefik_and_the_portal(self):
        import yaml
        d = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        who = sorted(n for n, svc in d["services"].items() if "hydra_web" in (svc.get("networks") or []))
        self.assertEqual(who, ["netbox", "netbox-worker", "portal", "superset", "superset-init", "traefik"])
        for name in ("superset", "netbox", "netbox-worker"):
            self.assertNotIn("hydra_edge", d["services"][name]["networks"], name)

    def test_holmes_reads_netbox_only_through_the_get_only_door(self):
        """NetBox part of P1-04: HolmesGPT is not on hydra_web; it reads the NetBox API through Traefik, which
        lets only GET /api/ through and removes identity headers, so it can never act as a NetBox user."""
        import yaml
        d = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        self.assertNotIn("hydra_web", d["services"]["holmes"]["networks"])
        self.assertEqual(d["services"]["traefik"]["networks"]["hydra_edge"]["aliases"], ["netbox-api"])
        self.assertNotIn("8083", " ".join(d["services"]["traefik"]["ports"]), "the door is not published on the host")
        self.assertEqual(d["services"]["holmes"]["environment"]["NETBOX_URL"], "${NETBOX_URL:-http://netbox-api:8083}")
        text = (ROOT / "config/traefik/dynamic.yml").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("{{")]
        cfg = yaml.safe_load(re.sub(r"\{\{[^}]*\}\}", "x", "\n".join(lines)))
        r = cfg["http"]["routers"]["netbox-api-internal"]
        self.assertEqual(r["entryPoints"], ["netbox-api"])
        self.assertEqual(r["rule"], "PathPrefix(`/api/`) && Method(`GET`)")
        self.assertEqual(r["middlewares"], ["strip-identity-headers"])
        self.assertIs(cfg["http"]["services"]["netbox-api"]["loadBalancer"]["passHostHeader"], False)
        static = yaml.safe_load((ROOT / "config/traefik/traefik.yml").read_text(encoding="utf-8"))
        self.assertEqual(static["entryPoints"]["netbox-api"]["address"], ":8083")
        inst = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("s|^NETBOX_URL=http://netbox:8080$|NETBOX_URL=http://netbox-api:8083|", inst, "old .env moves on update")

    def test_every_portal_route_adds_the_header(self):
        import yaml
        text = (ROOT / "config/traefik/dynamic.yml").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("{{")]   # {{- if …}} / {{ $x := … }}
        cfg = yaml.safe_load(re.sub(r"\{\{[^}]*\}\}", "x", "\n".join(lines)))
        routers = {n: r for n, r in cfg["http"]["routers"].items() if r.get("service") == "portal"}
        self.assertTrue(routers)
        for name, r in routers.items():
            mw = r["middlewares"]
            self.assertIn("hydra-proxy-key", mw, name)
            self.assertLess(mw.index("strip-identity-headers"), mw.index("hydra-proxy-key"), name)
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("./runtime/traefik/proxy-key.yml:/etc/traefik/dynamic/proxy-key.yml:ro", compose)
        inst = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("  proxy_key\n)", inst, "generated like every other secret")
        self.assertEqual(inst.count("  ensure_proxy_key\n"), 2, "written at install and at every update")
        self.assertIn("umask 077", inst[inst.index("ensure_proxy_key() {"):])


class CaKeyStaysOut(unittest.TestCase):
    """Audit P1-08: Traefik had the whole certs/ folder, with the private key of a root CA that every engineer's
    PC trusts and that could sign ANY name. Now Traefik gets only its certificate, and a new CA can sign only
    names under HYDRA_DOMAIN."""

    def test_traefik_mounts_only_the_server_certificate(self):
        import yaml
        d = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        vols = d["services"]["traefik"]["volumes"]
        certs = [v for v in vols if v.startswith("./certs")]
        self.assertEqual(sorted(certs), ["./certs/hydra.crt:/certs/hydra.crt:ro", "./certs/hydra.key:/certs/hydra.key:ro"])
        for name, svc in d["services"].items():
            for v in svc.get("volumes") or []:
                if isinstance(v, str):
                    self.assertFalse(v.split(":")[0].rstrip("/") in ("./certs", "./certs/ca"), f"{name}: {v}")

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    def test_a_new_ca_signs_only_hydra_names(self):
        with tempfile.TemporaryDirectory() as t:
            def sh(cmd):
                return subprocess.run(["bash", "-c", cmd], cwd=t, capture_output=True, text=True)
            r = sh(f'. "{ROOT}/lib/common.sh"; hydra_make_ca ca.key ca.crt hydra.example.lan')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(oct(os.stat(f"{t}/ca.key").st_mode & 0o777), "0o600")
            text = sh("openssl x509 -in ca.crt -noout -text").stdout
            self.assertIn("Name Constraints: critical", text)
            self.assertIn("DNS:hydra.example.lan", text)
            for name in ("portal.hydra.example.lan", "login.bank.example.com"):
                sh(f"openssl req -new -newkey rsa:2048 -nodes -keyout {name}.key -subj /CN={name} -out {name}.csr 2>/dev/null")
                open(f"{t}/{name}.ext", "w").write(f"subjectAltName=DNS:{name}\n")
                sh(f"openssl x509 -req -in {name}.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out {name}.crt "
                   f"-days 30 -extfile {name}.ext 2>/dev/null")
            self.assertEqual(sh("openssl verify -CAfile ca.crt portal.hydra.example.lan.crt").returncode, 0)
            bad = sh("openssl verify -CAfile ca.crt login.bank.example.com.crt")
            self.assertNotEqual(bad.returncode, 0, "a certificate for another site is not trusted")
            self.assertIn("permitted subtree violation", bad.stdout + bad.stderr)


if __name__ == "__main__":
    unittest.main()
