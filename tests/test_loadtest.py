"""Load test generator (loadtest/) against a fake Zabbix: the safety gates refuse every unsafe
token or group, only lt- hosts are ever touched, setup is repeatable, the scenario covers every alarm
kind, starts small and closes everything on stop; plus the portal's per-kind AI limit."""
from __future__ import annotations

import http.server
import json
import os
import random
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from _common import ROOT

sys.path.insert(0, str(ROOT / "loadtest"))
import catalog  # noqa: E402
import loadtest  # noqa: E402
import logs  # noqa: E402
import zabbix  # noqa: E402
from zabbix import Refused, Zabbix  # noqa: E402

import loadtest_gate  # noqa: E402  (config/portal)


class FakeZabbix:
    """A tiny Zabbix 7 API: one user, host groups, hosts, items, triggers, values, problems."""

    def __init__(self):
        self.user_type = "1"                     # 1 user, 2 admin, 3 super admin
        self.groups = {"10": "Hydra loadtest", "11": "Linux servers"}
        self.editable = {"10"}
        self.hosts: dict[str, dict] = {"500": {"host": "prod-db-01", "group": "11", "tags": []}}
        self.items: dict[str, dict] = {}
        self.triggers: list[dict] = []
        self.values: dict[tuple[str, str], str] = {}
        self.acks: list[dict] = []
        self.calls: list[str] = []
        self._id = 1000

    def nid(self) -> str:
        self._id += 1
        return str(self._id)

    def handle(self, method: str, p, auth: str):
        self.calls.append(method)
        if method == "apiinfo.version":
            return "7.4.6"
        if method == "user.checkAuthentication":
            return {"userid": "7", "username": "hydra-loadtest", "type": self.user_type}
        if auth != "Bearer test-token":
            raise PermissionError("Not authorised.")
        if method == "hostgroup.get":
            ids = self.editable if p.get("editable") else self.groups
            return [{"groupid": g, "name": self.groups[g]} for g in ids]
        if method == "host.get":
            return [{"hostid": i, "host": h["host"], "tags": h["tags"]} for i, h in self.hosts.items()
                    if h["group"] in p.get("groupids", [h["group"]])]
        if method == "host.create":
            ids = []
            for h in p:
                if h["groups"][0]["groupid"] not in self.editable:
                    raise PermissionError("No permissions to referred object or it does not exist!")
                i = self.nid()
                self.hosts[i] = {"host": h["host"], "group": h["groups"][0]["groupid"], "tags": h["tags"]}
                ids.append(i)
            return {"hostids": ids}
        if method == "item.get":
            return [{"key_": it["key_"], "hostid": it["hostid"]} for it in self.items.values()
                    if it["hostid"] in p["hostids"]]
        if method == "item.create":
            for it in p:
                self.items[self.nid()] = it
            return {"itemids": []}
        if method == "trigger.create":
            self.triggers += p
            return {"triggerids": []}
        if method == "history.push":
            names = {h["host"] for h in self.hosts.values()}
            for v in p:
                assert v["host"] in names, v
                self.values[(v["host"], v["key"])] = v["value"]
            return {"response": "success", "data": [{"itemid": "1"} for _ in p]}
        if method == "problem.get":
            return [{"eventid": f"e{hk[0]}", "objectid": "1", "name": hk[1], "acknowledged": "0", "suppressed": "0"}
                    for hk, v in self.values.items() if v == "1"]
        if method == "event.acknowledge":
            self.acks.append(p)
            return {"eventids": p["eventids"]}
        if method == "host.delete":
            for i in p:
                assert self.hosts[i]["host"].startswith("lt-"), "deleted a real host"
                del self.hosts[i]
            return {"hostids": p}
        raise ValueError(method)


def serve(fake: FakeZabbix):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                out = {"jsonrpc": "2.0", "result": fake.handle(req["method"], req["params"],
                                                               self.headers.get("Authorization", "")), "id": 1}
            except (PermissionError, ValueError) as exc:
                out = {"jsonrpc": "2.0", "error": {"code": -32500, "message": "Application error.", "data": str(exc)}, "id": 1}
            body = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Gates(unittest.TestCase):
    def setUp(self):
        self.fake = FakeZabbix()
        self.srv = serve(self.fake)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/api_jsonrpc.php"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def zbx(self) -> Zabbix:
        return Zabbix(self.url, "test-token", "Hydra loadtest", verify=False)

    def assert_refused(self, text: str):
        z = self.zbx()
        with self.assertRaises(Refused) as cm:
            z.check()
        self.assertIn(text, str(cm.exception))
        self.assertFalse({"host.create", "item.create", "history.push", "host.delete"} & set(self.fake.calls))

    def test_super_admin_is_refused(self):
        self.fake.user_type = "3"
        self.assert_refused("Super admin")

    def test_token_that_can_write_elsewhere_is_refused(self):
        self.fake.editable = {"10", "11"}
        self.assert_refused("also change other host groups: Linux servers")

    def test_missing_test_group_is_refused(self):
        self.fake.editable = set()
        self.assert_refused("does not exist or this user cannot write")

    def test_foreign_host_in_the_test_group_is_refused(self):
        self.fake.hosts["501"] = {"host": "prod-web-01", "group": "10", "tags": []}
        self.assert_refused("prod-web-01")

    def test_lt_host_without_the_tag_is_refused(self):
        self.fake.hosts["502"] = {"host": "lt-fake", "group": "10", "tags": []}
        self.assert_refused("lt-fake")

    def test_writes_only_reach_test_hosts(self):
        z = self.zbx()
        z.check()
        with self.assertRaises(Refused):
            z.push([("prod-db-01", "lt.cpu_high", 1)])
        with self.assertRaises(Refused):
            z._own(["500"])
        with self.assertRaises(Refused):
            z.create_hosts([{"host": "prod-x", "ip": "198.18.0.1", "role": "linux"}])
        z.events = {"eLT"}
        z.act(["e-real-1", "eLT"], 2, "ack")
        self.assertEqual(self.fake.acks[-1]["eventids"], ["eLT"])

    def test_setup_run_clean_end_to_end(self):
        env = {"LOADTEST_HOSTS": "60", "LOADTEST_ZABBIX_URL": self.url, "ZABBIX_VERIFY_SSL": "false"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env), mock.patch.object(loadtest, "say"):
            tok = Path(tmp) / "token"
            tok.write_text("test-token\n")
            os.environ["LOADTEST_TOKEN_FILE"] = str(tok)
            z = loadtest.connect()
            loadtest.cmd_setup(z)
            hosts = loadtest.plan(60)
            self.assertEqual(len([h for h in self.fake.hosts.values() if h["host"].startswith("lt-")]), 60)
            checks = sum(len(h.kinds) for h in hosts)
            self.assertEqual(len(self.fake.items), checks)
            self.assertEqual(len(self.fake.triggers), checks)
            self.assertTrue(all(t["expression"].startswith("last(/lt-") for t in self.fake.triggers))
            loadtest.cmd_setup(loadtest.connect())            # again: nothing new
            self.assertEqual(len(self.fake.items), checks)
            self.assertEqual(self.fake.calls.count("host.create"), 1)
            # every lt host gets the environment=loadtest tag (Keep → Hydra's load test path)
            for h in self.fake.hosts.values():
                if h["host"].startswith("lt-"):
                    self.assertIn({"tag": "environment", "value": "loadtest"}, h["tags"])
            # a 3-minute run on a fake clock: journal, values, syslog (to a closed port: dropped, not fatal)
            clock = {"t": 1_000_000.0}
            fake_time = mock.Mock(time=lambda: clock["t"], sleep=lambda s: clock.__setitem__("t", clock["t"] + max(s, 1)),
                                  strftime=__import__("time").strftime, gmtime=__import__("time").gmtime)
            run_env = {"LOADTEST_MINUTES": "3", "LOADTEST_SYSLOG_HOST": "127.0.0.1", "LOADTEST_SYSLOG_PORT": "9",
                       "LOADTEST_SEED": "3"}
            with mock.patch.dict(os.environ, run_env), mock.patch.object(loadtest, "time", fake_time), \
                    mock.patch.object(loadtest, "STATE", Path(tmp)), mock.patch.object(logs, "time", fake_time):
                loadtest.cmd_setup(z := loadtest.connect())
                loadtest.cmd_run(z)
            run = (Path(tmp) / "last-run").read_text().strip()
            ev = [json.loads(x) for x in (Path(tmp) / run).read_text().splitlines()]
            self.assertEqual(ev[0]["a"], "start")
            self.assertEqual(ev[-1]["a"], "end")
            self.assertEqual(ev[-1]["why"], "finished")
            self.assertGreaterEqual(ev[-1]["opened"], 20)
            left = ev[-1]["left_open"]
            self.assertGreater(left, 0, "the test problems stay open at the end, for review")
            self.assertEqual(sum(1 for v in self.fake.values.values() if v != "0"), left)
            loadtest.cmd_resolve(z)        # what "hydra loadtest clean" does first
            self.assertTrue(all(v == "0" for v in self.fake.values.values()), "resolve left a test problem open")
            os.environ["LOADTEST_CLEAN_WAIT"] = "0"
            loadtest.cmd_clean(loadtest.connect())
            self.assertEqual([h["host"] for h in self.fake.hosts.values()], ["prod-db-01"])
            self.assertTrue(all(v == "0" for v in self.fake.values.values()))


class ScenarioRun(unittest.TestCase):
    def run_minutes(self, minutes: int, hosts: int = 1200, **kw):
        t = [1000.0]
        pushed, lines, journal = [], [], []
        args = dict(minutes=minutes, start_open=20, peak_open=150, ramp_minutes=60, new_per_min=30, logs_per_sec=40)
        args.update(kw)
        sc = loadtest.Scenario(loadtest.plan(hosts), lambda v: pushed.extend(v) or 0, lambda b: lines.append(b) or True,
                               journal.append, rng=random.Random(7), clock=lambda: t[0], **args)
        first = None
        peak = 0
        for s in range(minutes * 60):
            sc.tick()
            if s == 0:
                first = len(sc.open)
            peak = max(peak, len(sc.open))
            t[0] += 1
        sc.stop()
        return sc, first, peak, pushed, lines, journal

    def test_starts_small_covers_every_kind_and_closes_everything(self):
        sc, first, peak, pushed, lines, journal = self.run_minutes(90)
        self.assertEqual(first, 20)
        self.assertLessEqual(peak, 150 + 2 * 32)          # the peak plus at most one storm on top
        self.assertEqual(sc.stats.kinds_seen, {k.id for k in catalog.ALL_KINDS})
        self.assertEqual(sc.open, {})
        last = {}
        for h, k, v in pushed:
            last[(h, k)] = v
        self.assertTrue(all(v == 0 for v in last.values()), "a test problem was left open")
        self.assertTrue(all(h.startswith("lt-") for h, _k, _v in pushed))
        self.assertTrue(all(b" lt-" in ln for ln in lines))
        acts = {e["a"] for e in journal}
        self.assertTrue({"open", "close", "flip", "storm", "drain3"} <= acts)

    def test_new_incidents_per_minute_are_capped(self):
        sc, *_r, journal = self.run_minutes(20, start_open=5, peak_open=400, ramp_minutes=1, new_per_min=10)
        opens = [e for e in journal if e["a"] == "open" and not e["storm"]]
        per_min: dict[int, int] = {}
        for e in opens[5:]:
            m = int((e["t"] - 1000) // 60)
            per_min[m] = per_min.get(m, 0) + 1
        self.assertLessEqual(max(per_min.values()), 11)

    def test_hard_caps(self):
        with mock.patch.dict(os.environ, {"LOADTEST_HOSTS": "99999", "LOADTEST_PEAK_OPEN": "5000",
                                          "LOADTEST_LOGS_PER_SEC": "abc"}):
            self.assertEqual(loadtest.setting("LOADTEST_HOSTS"), 3000)
            self.assertEqual(loadtest.setting("LOADTEST_PEAK_OPEN"), 400)
            self.assertEqual(loadtest.setting("LOADTEST_LOGS_PER_SEC"), 40)

    def test_catalog(self):
        names = [k.name for k in catalog.ALL_KINDS]
        self.assertTrue(all(len(n) <= 255 for n in names))
        self.assertEqual({k.sev for k in catalog.ALL_KINDS}, {0, 1, 2, 3, 4, 5})
        self.assertEqual(sum(catalog.role_counts(1234).values()), 1234)
        self.assertEqual(len({h.name for h in loadtest.plan(3000)}), 3000)
        self.assertEqual(len({h.ip for h in loadtest.plan(3000)}), 3000)


class Syslog(unittest.TestCase):
    def test_line_format_and_rate_cap(self):
        b = logs.line("lt-linux-0001", "nginx svc", "a\nb", "err", now=0)
        self.assertEqual(b, b"<131>1 1970-01-01T00:00:00.000Z lt-linux-0001 nginxsvc - - - a b\n")
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        got = []

        def accept():
            c, _ = srv.accept()
            while d := c.recv(65536):
                got.append(d)
        threading.Thread(target=accept, daemon=True).start()
        s = logs.Syslog("127.0.0.1", srv.getsockname()[1], per_sec=5)
        ok = sum(s.send(logs.line("lt-x", "app", f"m{i}")) for i in range(50))
        s.close()
        self.assertLessEqual(ok, 10)                       # at most 5 a second (the loop may cross one second)
        self.assertEqual(s.sent + s.dropped, 50)
        srv.close()


class PortalGate(unittest.TestCase):
    def setUp(self):
        loadtest_gate._TAKEN.clear()
        loadtest_gate._STATE.update(total=0, last=0.0)

    def test_per_kind_default_three_so_repeats_are_analysed(self):
        for n in range(3):
            self.assertTrue(loadtest_gate.take(f"Interface Gi1/0/{n}: Link down", now=90 + n))
        self.assertFalse(loadtest_gate.take("Interface Gi1/0/9: Link down", now=95))      # 4th of the kind

    def test_one_per_kind(self):
        os.environ["LOADTEST_AI_PER_KIND"] = "1"
        self.addCleanup(os.environ.pop, "LOADTEST_AI_PER_KIND", None)
        self.assertTrue(loadtest_gate.take("Interface Gi1/0/24: Link down", now=100))
        self.assertFalse(loadtest_gate.take("Interface Gi1/0/7: Link down", now=101))     # same kind
        self.assertTrue(loadtest_gate.take("Service nginx is not running", now=102))
        loadtest_gate.give_back("Service nginx is not running")                           # failed → retry allowed
        self.assertTrue(loadtest_gate.take("Service nginx is not running", now=103))

    def test_total_limit_and_new_test(self):
        with mock.patch.dict(os.environ, {"LOADTEST_AI_MAX": "2"}):
            self.assertTrue(loadtest_gate.take("a", now=10))
            self.assertTrue(loadtest_gate.take("b", now=11))
            self.assertFalse(loadtest_gate.take("c", now=12))
            self.assertTrue(loadtest_gate.take("a", now=12 + 31 * 60))                    # 30 min quiet = new test

    def test_only_loadtest_environment(self):
        self.assertTrue(loadtest_gate.is_loadtest(" LoadTest "))
        self.assertFalse(loadtest_gate.is_loadtest("production"))
        self.assertFalse(loadtest_gate.is_loadtest(""))
        ans = loadtest_gate.skipped_answer("x")
        self.assertEqual(ans["mail"], "no")
        self.assertTrue(ans["analysis"].startswith(loadtest_gate.SKIPPED))


class Wiring(unittest.TestCase):
    def test_keep_workflow_and_compose(self):
        wf = (ROOT / "config/keep/workflows/ai_incident_triage.yaml").read_text()
        self.assertIn('environment __HYDRA_ENV_OP__ "loadtest"', wf)
        self.assertIn('hydra_env: "{{ alert.environment }}"', wf)
        dc = (ROOT / "docker-compose.yml").read_text()
        block = dc[dc.index("\n  loadtest:\n"):dc.index("\n  # ====", dc.index("\n  loadtest:\n"))]
        self.assertIn('profiles: ["loadtest"]', block)
        self.assertIn("- loadtest_zabbix_token", block)
        self.assertNotIn("zabbix_api_token", block)        # never Hydra's own token
        self.assertNotIn("hydra_edge", block)
        self.assertNotIn("hydra_data", block)
        self.assertIn("read_only: true", block)
        self.assertIn('restart: "no"', block)
        # the report reads the portal's report script, the portal reads no secret of the generator
        portal = dc[dc.index("\n  portal:\n"):dc.index("\n  # ====", dc.index("\n  portal:\n"))]
        self.assertNotIn("loadtest_zabbix_token", portal)
        self.assertEqual(zabbix.PREFIX, "lt-")


if __name__ == "__main__":
    unittest.main()


class SkippedAnswer(unittest.TestCase):
    """A skipped load test alert says why, which alerts of its kind the AI analysed, and the host's history."""

    def setUp(self):
        loadtest_gate._TAKEN.clear()
        loadtest_gate._WHO.clear()
        loadtest_gate._STATE.update(total=0, last=0.0)

    def test_names_the_analysed_alarms_and_same_host(self):
        with mock.patch.dict(os.environ, {"LOADTEST_AI_PER_KIND": "2"}):
            self.assertTrue(loadtest_gate.take("Kubernetes node is NotReady", now=1000, event="11", host="lt-k8s-0001"))
            self.assertTrue(loadtest_gate.take("Kubernetes node is NotReady", now=1060, event="12", host="lt-k8s-0011"))
            self.assertFalse(loadtest_gate.take("Kubernetes node is NotReady", now=1120, event="13", host="lt-k8s-0011"))
            a = loadtest_gate.skipped_answer("Kubernetes node is NotReady", "lt-k8s-0011",
                                             "## History (Hydra's records, facts — not rated)\n- This alert on lt-k8s-0011: 1 earlier time"
                                             "\nSay in the Summary whether this is a repeat")["analysis"]
        self.assertTrue(a.startswith("Load test: AI skipped — the AI already analysed 2 alarm(s) of this kind"))
        self.assertIn("- event 11 on lt-k8s-0001, 00:16 UTC\n", a)
        self.assertIn("- event 12 on lt-k8s-0011, 00:17 UTC — SAME HOST", a)
        self.assertIn("Hydra's history of this host:\n- This alert on lt-k8s-0011: 1 earlier time", a)
        self.assertNotIn("Say in the Summary", a)
        self.assertIn("Re-analyze runs it now.", a)

    def test_failed_analysis_frees_its_place(self):
        self.assertTrue(loadtest_gate.take("Ping", now=10, event="1", host="h1"))
        loadtest_gate.give_back("Ping", "1")
        self.assertEqual(loadtest_gate._WHO["ping"], [])
