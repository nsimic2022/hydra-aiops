"""Zammad module: the portal's connector against a fake Zammad (real HTTP, recorded calls).

What must hold: one ticket per new High/Disaster problem, never for load test hosts, test messages
or lower levels; the right group and customer from the Zabbix tags; the AI analysis as an INTERNAL
note; customers only with a contract, and the AI text only as the summary without IP addresses;
Zammad being down never breaks Hydra. Plus the module's wiring (compose, Traefik, setup script).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "config" / "portal"))

TMP = tempfile.mkdtemp(prefix="hydra-zammad-")
os.makedirs(f"{TMP}/secrets")
with open(f"{TMP}/secrets/zammad_hydra_password", "w", encoding="utf-8") as fh:
    fh.write("hydra-zammad-test-pw")
os.environ.update(HYDRA_SECRETS_DIR=f"{TMP}/secrets", PORTAL_DATA_DIR=f"{TMP}/pd", HYDRA_DOMAIN="hydra.test",
                  HYDRA_MODULES="netbox,zammad", ZABBIX_WEB_URL="https://zabbix.example.lan/zabbix")

import zammad_tickets as zt  # noqa: E402

ORGS = [
    {"id": 1, "name": "Internal", "member_ids": [], "hydra_contract": "none", "hydra_customer_summary": False},
    {"id": 7, "name": "Acme", "member_ids": [40], "hydra_contract": "24x7", "hydra_customer_summary": True},
    {"id": 8, "name": "Beta", "member_ids": [41], "hydra_contract": "license_only", "hydra_customer_summary": False},
    {"id": 9, "name": "Gamma", "member_ids": [42], "hydra_contract": "none", "hydra_customer_summary": True},
]
USERS = {40: {"id": 40, "email": "ops@acme.example", "active": True},
         41: {"id": 41, "email": "it@beta.example", "active": True},
         42: {"id": 42, "email": "x@gamma.example", "active": True}}


class FakeZammad(BaseHTTPRequestHandler):
    """Answers the few API calls Hydra makes and records them."""
    calls: list[tuple[str, str, dict, str]] = []
    down = False
    next_id = [100]

    def log_message(self, *_a):  # quiet
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self, method):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        FakeZammad.calls.append((method, self.path, body, self.headers.get("Authorization", "")))
        if FakeZammad.down:
            return self._send(503, {"error": "maintenance"})
        p = self.path.split("?")[0]
        if p == "/api/v1/groups":
            return self._send(200, [{"name": g, "active": True} for g in ("NOC", "L1", "L2", "L3")])
        if p == "/api/v1/organizations":
            return self._send(200, ORGS if "page=1" in self.path else [])
        m = re.fullmatch(r"/api/v1/users/(\d+)", p)
        if m:
            return self._send(200, USERS[int(m.group(1))])
        if p == "/api/v1/tickets" and method == "POST":
            FakeZammad.next_id[0] += 1
            return self._send(201, {"id": FakeZammad.next_id[0], "number": f"2026{FakeZammad.next_id[0]}"})
        if p in ("/api/v1/tags/add", "/api/v1/ticket_articles") and method == "POST":
            return self._send(201, {"id": 1})
        return self._send(404, {"error": "not found"})

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")


def msg(eid="5001", sev="High", tags=None, status="PROBLEM", **kw):
    """A Zabbix message as the media type sends it."""
    p = {"id": eid, "triggerId": "77", "name": "Disk full", "service": "app-linux-01", "hostName": "App 1",
         "hostIp": "10.20.0.7", "severity": sev, "zabbixSeverity": sev, "status": status,
         "lastReceived": "2026.12.29 10:15:00", "tags": json.dumps(tags or []), "update_action": "",
         "hydraAction": "", "event_ack": "No", "ackUser": "", "description": "Free space below 5 %"}
    p.update(kw)
    return p


class Connector(unittest.TestCase):
    """Hydra → Zammad through the hooks the portal calls."""

    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeZammad)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["ZAMMAD_URL"] = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        FakeZammad.calls.clear()
        FakeZammad.down = False
        zt._CACHE.clear()
        shutil.rmtree(f"{TMP}/pd", ignore_errors=True)
        for k in ("opened", "notes", "customer_mails", "errors", "dropped"):
            zt.STATS[k] = 0

    def hook(self, p):
        from zabbix_events import alert_row
        zt.on_zabbix(p, alert_row(p))
        zt._JOBS.join()

    def posts(self, path):
        return [c[2] for c in FakeZammad.calls if c[0] == "POST" and c[1].startswith(path)]

    def test_new_high_problem_opens_one_ticket_in_noc_with_an_internal_note(self):
        self.hook(msg())
        self.hook(msg())                                    # the same event again (webhook + sync)
        tickets = self.posts("/api/v1/tickets")
        self.assertEqual(len(tickets), 1)
        t = tickets[0]
        self.assertEqual((t["group"], t["priority"], t["customer"]), ("NOC", "3 high", "monitoring@hydra.test"))
        self.assertTrue(t["article"]["internal"])
        self.assertIn("app-linux-01 (10.20.0.7)", t["article"]["body"])
        self.assertIn("tr_events.php?triggerid=77&eventid=5001", t["article"]["body"])
        self.assertEqual(sorted(x["item"] for x in self.posts("/api/v1/tags/add")), ["hydra", "zabbix-5001"])
        auth = base64.b64decode(FakeZammad.calls[0][3].split()[1]).decode()
        self.assertEqual(auth, "hydra@hydra.test:hydra-zammad-test-pw")
        info = zt.ticket_for("5001")
        self.assertEqual(info["url"], f"https://zammad.hydra.test/#ticket/zoom/{info['id']}")
        self.assertEqual(zt.with_tickets([{"id": "5001"}, {"id": "9"}])[0]["ticket"]["number"], info["number"])
        self.assertNotIn("ticket", zt.with_tickets([{"id": "9"}])[0])

    def test_no_ticket_below_the_level_for_load_tests_tests_and_updates(self):
        self.hook(msg(eid="5002", sev="Average"))
        self.hook(msg(eid="5003", tags=[{"tag": "environment", "value": "loadtest"}]))
        self.hook(msg(eid="{EVENT.ID}"))
        self.hook(msg(eid="5004", status="RESOLVED"))       # a recovery of an event without ticket
        self.hook(msg(eid="5005", update_action="acknowledged"))
        self.assertEqual(self.posts("/api/v1/tickets"), [])
        self.assertEqual(self.posts("/api/v1/ticket_articles"), [])

    def test_level_setting(self):
        os.environ["ZAMMAD_TICKET_SEVERITY"] = "average"
        try:
            self.hook(msg(eid="5006", sev="Average"))
        finally:
            del os.environ["ZAMMAD_TICKET_SEVERITY"]
        self.assertEqual(self.posts("/api/v1/tickets")[0]["priority"], "2 normal")

    def test_team_and_customer_tags_and_a_contract_customer(self):
        self.hook(msg(eid="5010", sev="Disaster", tags=[{"tag": "team", "value": "l2"}, {"tag": "customer", "value": "acme"}]))
        t = self.posts("/api/v1/tickets")[0]
        self.assertEqual((t["group"], t["customer_id"], t["organization_id"]), ("L2", 40, 7))
        mails = [a for a in self.posts("/api/v1/ticket_articles") if a["type"] == "email"]
        self.assertEqual(len(mails), 1)
        self.assertEqual((mails[0]["to"], mails[0]["internal"]), ("ops@acme.example", False))
        self.assertNotIn("10.20.0.7", mails[0]["body"])

    def test_unknown_team_and_customer_fall_back(self):
        self.hook(msg(eid="5011", tags=[{"tag": "team", "value": "nobody"}, {"tag": "customer", "value": "Unknown Ltd"}]))
        t = self.posts("/api/v1/tickets")[0]
        self.assertEqual((t["group"], t["customer"]), ("NOC", "monitoring@hydra.test"))

    def test_ai_analysis_is_an_internal_note_and_only_the_summary_reaches_the_customer(self):
        self.hook(msg(eid="5020", tags=[{"tag": "customer", "value": "Acme"}]))
        FakeZammad.calls.clear()
        analysis = ("## Summary\nThe disk of app-linux-01 (10.20.0.7) filled with old logs.\n\n"
                    "## Evidence\nsecret internal detail 10.20.0.99\n")
        zt.on_analysis("5020", analysis, True)
        zt._JOBS.join()
        arts = self.posts("/api/v1/ticket_articles")
        note, mail = arts[0], arts[1]
        self.assertEqual((note["type"], note["internal"]), ("note", True))
        self.assertIn("secret internal detail", note["body"])
        self.assertEqual((mail["type"], mail["internal"], mail["to"]), ("email", False, "ops@acme.example"))
        self.assertIn("filled with old logs", mail["body"])
        self.assertNotIn("10.20.0.7", mail["body"])
        self.assertNotIn("secret internal detail", mail["body"])

    def test_a_re_analysis_never_emails_the_customer_again(self):
        self.hook(msg(eid="5023", tags=[{"tag": "customer", "value": "Acme"}]))
        for _ in range(3):
            zt.on_analysis("5023", "## Summary\nOld logs filled the disk.\n", True)
        zt._JOBS.join()
        mails = [a for a in self.posts("/api/v1/ticket_articles") if a["type"] == "email"]
        notes = [a for a in self.posts("/api/v1/ticket_articles") if a["type"] == "note"]
        self.assertEqual(len(mails), 2, "the first notice and ONE summary")
        self.assertEqual(len(notes), 3, "every analysis is a note for the team")

    def test_customer_without_ai_summary_permission_gets_only_the_first_notice(self):
        self.hook(msg(eid="5021", tags=[{"tag": "customer", "value": "Beta"}]))   # license only, no summary
        zt.on_analysis("5021", "## Summary\nSomething.\n", True)
        zt._JOBS.join()
        mails = [a for a in self.posts("/api/v1/ticket_articles") if a["type"] == "email"]
        self.assertEqual([m["to"] for m in mails], ["it@beta.example"])
        self.assertIn("We detected a problem", mails[0]["subject"])

    def test_no_contract_no_customer_email_even_with_summary_flag(self):
        self.hook(msg(eid="5022", tags=[{"tag": "customer", "value": "Gamma"}]))
        zt.on_analysis("5022", "## Summary\nSomething.\n", True)
        zt._JOBS.join()
        self.assertEqual([a for a in self.posts("/api/v1/ticket_articles") if a["type"] == "email"], [])

    def test_failed_analysis_and_resolution_are_notes(self):
        self.hook(msg(eid="5030"))
        zt.on_analysis("5030", "HolmesGPT timeout", False)
        self.hook(msg(eid="5030", status="RESOLVED"))
        subjects = [a["subject"] for a in self.posts("/api/v1/ticket_articles")]
        self.assertEqual(subjects, ["Hydra AI analysis failed", "Resolved in Zabbix"])

    def test_zammad_down_never_breaks_hydra(self):
        FakeZammad.down = True
        self.hook(msg(eid="5040"))
        zt.on_analysis("5040", "x", True)
        zt._JOBS.join()
        self.assertGreaterEqual(zt.STATS["errors"], 1)
        self.assertIsNone(zt.ticket_for("5040"))

    def test_module_off_does_nothing(self):
        os.environ["HYDRA_MODULES"] = "netbox"
        try:
            self.hook(msg(eid="5050"))
            self.assertIsNone(zt.ticket_for("5050"))
            self.assertEqual(zt.with_tickets([{"id": "1"}]), [{"id": "1"}])
        finally:
            os.environ["HYDRA_MODULES"] = "netbox,zammad"
        self.assertEqual(FakeZammad.calls, [])

    def test_email_from_hydra_names_the_ticket(self):
        import alert_notify
        self.hook(msg(eid="5060"))
        info = {f: "" for f in alert_notify.FIELDS}
        info.update(event="5060", name="Disk full", host="app-linux-01", severity="High")
        _subject, text = alert_notify.message(info, {"analysis": "ok"}, False)
        self.assertIn(f"Ticket: #{zt.ticket_for('5060')['number']}", text)

    def test_summary_extraction(self):
        self.assertEqual(zt.customer_summary("## Summary\nA 10.20.2.3/24 b.\n## Cause\nc"), "A [address] b.")
        self.assertEqual(zt.customer_summary("no headings"), "")


class Wiring(unittest.TestCase):
    """The module is optional, isolated and complete."""

    def test_compose_services_are_optional_and_isolated(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        d = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        svcs = {k: v for k, v in d["services"].items() if k.startswith("zammad")}
        self.assertEqual(sorted(svcs), ["zammad-elasticsearch", "zammad-hydra-setup", "zammad-init", "zammad-memcached",
                                        "zammad-nginx", "zammad-railsserver", "zammad-scheduler", "zammad-websocket"])
        for name, s in svcs.items():
            with self.subTest(service=name):
                self.assertEqual(s.get("profiles"), ["zammad"])
                self.assertFalse(s.get("ports"), "no published port: only Traefik reaches Zammad")
                nets = set(s.get("networks") or [])
                self.assertLessEqual(nets, {"hydra_internal", "hydra_edge"})
        for name in ("zammad-elasticsearch", "zammad-memcached"):
            self.assertEqual(set(svcs[name]["networks"]), {"hydra_internal"})
        self.assertEqual(set(svcs["zammad-nginx"]["networks"]), {"hydra_edge"})
        env = svcs["zammad-init"]["environment"]
        self.assertNotIn("POSTGRESQL_PASS", env, "passwords come from Docker Secrets, not the environment")
        self.assertIn("zammad_hydra_password", d["services"]["portal"]["secrets"], "the portal signs in to Zammad")

    def test_traefik_route_needs_the_hydra_sign_in(self):
        text = (ROOT / "config/traefik/dynamic.yml").read_text(encoding="utf-8")
        block = text[text.index("    zammad:\n      rule:"):]
        block = block[:block.index("tls:")]
        self.assertIn("authelia", block)
        self.assertIn("strip-identity-headers", block)

    def test_setup_script_is_valid_ruby_and_never_fails_the_start(self):
        src = (ROOT / "config/zammad/hydra_setup.rb").read_text(encoding="utf-8")
        self.assertTrue(src.rstrip().endswith("exit 0"))
        self.assertNotIn("password: '", src, "no password in the script")
        ruby = shutil.which("ruby")
        if not ruby:
            self.skipTest("ruby not installed")
        out = subprocess.run([ruby, "-c", str(ROOT / "config/zammad/hydra_setup.rb")], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_admin_password_reset_command(self):
        """hydra zammad admin: a new secret, set on the existing admin only when asked (never on a normal start)."""
        cli = (ROOT / "hydra").read_text(encoding="utf-8")
        self.assertIn("zammad)         cmd_zammad", cli)
        body = cli[cli.index("cmd_zammad() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("HYDRA_RESET_ADMIN_PASSWORD=yes", body)
        self.assertNotIn("cat \"${f}\"", body, "the password is never printed")
        rb = (ROOT / "config/zammad/hydra_setup.rb").read_text(encoding="utf-8")
        self.assertIn("admin.nil? || ENV['HYDRA_RESET_ADMIN_PASSWORD'] == 'yes'", rb)

    def test_database_backup_and_secrets(self):
        self.assertIn("zammad", (ROOT / "config/postgres/init/10-create-databases.sh").read_text(encoding="utf-8"))
        self.assertIn("zammad_storage", (ROOT / "backup.sh").read_text(encoding="utf-8"))
        inst = (ROOT / "install.sh").read_text(encoding="utf-8")
        for s in ("pg_zammad_password", "zammad_admin_password", "zammad_hydra_password"):
            self.assertIn(f"  {s}\n", inst)


if __name__ == "__main__":
    unittest.main()
