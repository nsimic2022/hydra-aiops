"""Against a REAL ClickHouse (started here in a temp folder) and a real portal process:
schema (twice), account rights, the pattern view filled by Vector's insert-only account,
unusual-log detection, memory of earlier cases, semantic vectors (with a small fake embedding
server), and the portal APIs on top of it.

Needs the ClickHouse binary: set HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse (or have `clickhouse`
on PATH). Without it the whole module is skipped (the Hydra server does not need it)."""
from __future__ import annotations

import http.client
import http.server
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from unittest import mock

from _common import PORTAL, ROOT, free_port

CH_BIN = os.environ.get("HYDRA_TEST_CLICKHOUSE") or shutil.which("clickhouse") or ""
PW = {"writer": "w-pass-1", "ro": "r-pass-1", "rating": "p-pass-1"}


def _fake_embedding(text: str) -> list[float]:
    """Bag of words into 64 numbers (only to test the plumbing, not a real model)."""
    syn = {"terminated": "stop", "stopped": "stop", "crashed": "stop", "patching": "patch", "update": "patch"}
    v = [0.0] * 64
    for w in re.findall(r"[a-z0-9]+", text.lower().replace("search_document:", "").replace("search_query:", "")):
        v[hash(syn.get(w, w)) % 64] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


@unittest.skipUnless(CH_BIN and os.access(CH_BIN, os.X_OK), "ClickHouse binary not available (HYDRA_TEST_CLICKHOUSE)")
class RealClickHouse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="hydra-ch-")
        t = cls.tmp
        cls.http_port, cls.tcp_port = free_port(), free_port()
        for d in ("data", "tmp", "access"):
            os.makedirs(f"{t}/{d}")
        with open(f"{t}/users.xml", "w") as fh:
            fh.write("<clickhouse><profiles><default/></profiles><quotas><default/></quotas><users><default><password></password>"
                     "<networks><ip>127.0.0.1</ip></networks><profile>default</profile><quota>default</quota>"
                     "<access_management>1</access_management></default></users></clickhouse>")
        with open(f"{t}/config.xml", "w") as fh:
            fh.write(f"""<clickhouse><logger><level>warning</level><log>{t}/log.txt</log><errorlog>{t}/err.txt</errorlog></logger>
<http_port>{cls.http_port}</http_port><tcp_port>{cls.tcp_port}</tcp_port><listen_host>127.0.0.1</listen_host>
<path>{t}/data/</path><tmp_path>{t}/tmp/</tmp_path><mark_cache_size>53687091</mark_cache_size>
<user_directories><users_xml><path>{t}/users.xml</path></users_xml><local_directory><path>{t}/access/</path></local_directory></user_directories>
</clickhouse>""")
        cls.ch = subprocess.Popen([CH_BIN, "server", f"--config-file={t}/config.xml"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(240):
            try:
                if cls.sql("SELECT 1").strip() == "1":
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("ClickHouse did not start")
        schema = (ROOT / "config/clickhouse/init_schema.sql").read_text()
        schema = (schema.replace("__CH_HOST_CLAUSE__", "HOST ANY").replace("__CH_WRITER_PASSWORD__", PW["writer"])
                  .replace("__CH_RO_PASSWORD__", PW["ro"]).replace("__CH_RATING_PASSWORD__", PW["rating"]))
        cls.schema = schema
        cls.apply_schema()
        # secrets for the portal code (read through HYDRA_SECRETS_DIR)
        cls.secrets = f"{t}/secrets"
        os.makedirs(cls.secrets)
        for name, val in (("ch_ro_password", PW["ro"]), ("ch_rating_password", PW["rating"]), ("holmes_api_key", "k")):
            with open(f"{cls.secrets}/{name}", "w") as fh:
                fh.write(val)
        cls.env = mock.patch.dict(os.environ, {"CLICKHOUSE_HOST": "127.0.0.1", "CLICKHOUSE_HTTP_PORT": str(cls.http_port),
                                               "HYDRA_SECRETS_DIR": cls.secrets, "PORTAL_DATA_DIR": f"{t}/pd"})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.ch.terminate()
        try:
            cls.ch.wait(20)
        except subprocess.TimeoutExpired:
            cls.ch.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def apply_schema(cls):
        r = subprocess.run([CH_BIN, "client", "--port", str(cls.tcp_port), "--multiquery"], input=cls.schema,
                           capture_output=True, text=True, timeout=180)
        if r.returncode:
            raise RuntimeError("schema failed: " + r.stderr[-2000:])

    @classmethod
    def sql(cls, query, user="default", password="", data=None):
        url = f"http://127.0.0.1:{cls.http_port}/?" + urllib.parse.urlencode({"user": user, "password": password} if password else {"user": user})
        body = (query + ("\n" + data if data else "")).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=60) as r:
            return r.read().decode()

    def expect_denied(self, query, user, password):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.sql(query, user, password)
        self.assertIn(ctx.exception.code, (403, 500, 516))

    # ------------------------------------------------------------------ schema and rights
    def test_01_schema_is_idempotent(self):
        before = self.sql("SELECT count() FROM system.tables WHERE database = 'hydra'")
        self.apply_schema()
        self.assertEqual(self.sql("SELECT count() FROM system.tables WHERE database = 'hydra'"), before)
        for table in ("logs", "ai_reports", "ai_ratings", "log_patterns_hourly", "case_vectors", "mv_log_patterns_hourly"):
            self.assertEqual(self.sql(f"EXISTS TABLE hydra.{table}").strip(), "1", table)

    def test_02_vectors_insert_logs_and_the_view_counts_them(self):
        rows = "\n".join(json.dumps({"timestamp": "2026-01-01 00:00:00.000", "host": "itest-sw", "source_ip": "10.0.0.7",
                                     "app": "kernel", "severity": 3, "severity_name": "err", "source_type": "syslog",
                                     "message": f"EXT4-fs error (device sda{i % 3}): bad block {i}"}) for i in range(30))
        self.sql("INSERT INTO hydra.logs FORMAT JSONEachRow", "hydra_writer", PW["writer"], rows)
        out = self.sql("SELECT sum(n), uniqExact(phash) FROM hydra.log_patterns_hourly WHERE host = 'itest-sw' FORMAT TSV")
        self.assertEqual(out.split(), ["30", "3"], "30 lines, 3 kinds (sda0/1/2) — the view uses arrival time and masks numbers")

    def test_03_accounts_have_only_their_rights(self):
        self.expect_denied("SELECT count() FROM hydra.logs", "hydra_writer", PW["writer"])
        self.expect_denied("DROP TABLE hydra.logs", "hydra_writer", PW["writer"])
        self.expect_denied("INSERT INTO hydra.ai_ratings (zabbix_event_id, rating) VALUES ('1', 5)", "hydra_ro", PW["ro"])
        self.expect_denied("ALTER TABLE hydra.logs DELETE WHERE 1", "hydra_ro", PW["ro"])
        self.expect_denied("INSERT INTO hydra.logs (host, message) VALUES ('x', 'y')", "hydra_rating", PW["rating"])
        self.expect_denied("SELECT * FROM hydra.ai_reports", "hydra_rating", PW["rating"])
        self.assertTrue(self.sql("SELECT count() FROM hydra.logs", "hydra_ro", PW["ro"]).strip().isdigit())
        self.sql("INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, rated_by) VALUES ('0', 'h', 'n', 3, 't')",
                 "hydra_rating", PW["rating"])

    # ------------------------------------------------------------------ portal logic on real data
    def test_04_unusual_log_detection(self):
        import log_anomaly
        import server
        hour = "toStartOfHour(now())"
        # 3 days of history for sw-a: a heartbeat every hour and a known link-down for Gi1/0/5
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour} - INTERVAL (number + 2) HOUR, 'sw-a', cityHash64('lldp: heartbeat ok'), 6, 'lldp: heartbeat ok', 12 FROM numbers(72)")
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour} - INTERVAL (number + 2) HOUR, 'sw-a', cityHash64('%LINK-3-UPDOWN: Interface Gi1/0/5, changed state to down'), 3, '%LINK-3-UPDOWN: Interface Gi1/0/5, changed state to down', 1 FROM numbers(72) WHERE number % 24 = 0")
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour} - INTERVAL (number + 2) HOUR, 'sw-a', cityHash64('sshd: Accepted password for admin from ‹ip›'), 6, 'sshd: Accepted password for admin from ‹ip›', 3 FROM numbers(72)")
        # now: a really new error, a variant of the known link-down, a surge, and the heartbeat stopped
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour}, 'sw-a', cityHash64('%PLATFORM-2-PS_FAIL: Power supply ‹n› failed'), 2, '%PLATFORM-2-PS_FAIL: Power supply ‹n› failed', 3")
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour}, 'sw-a', cityHash64('%LINK-3-UPDOWN: Interface Gi1/0/7, changed state to down'), 3, '%LINK-3-UPDOWN: Interface Gi1/0/7, changed state to down', 2")
        self.sql(f"INSERT INTO hydra.log_patterns_hourly SELECT {hour} - INTERVAL 1 HOUR, 'sw-a', cityHash64('sshd: Accepted password for admin from ‹ip›'), 6, 'sshd: Accepted password for admin from ‹ip›', 500")
        res = log_anomaly.detect(server._ch_query)
        self.assertEqual(res["error"], "")
        got = {(f["kind"], f["template"].split(":")[0]) for f in res["findings"] if f["host"] == "sw-a"}
        self.assertIn(("new", "%PLATFORM-2-PS_FAIL"), got)
        self.assertIn(("surge", "sshd"), got)
        self.assertIn(("stop", "lldp"), got)
        self.assertNotIn(("new", "%LINK-3-UPDOWN"), got, "a variant of a known record is not new (Drain3)")
        preview = log_anomaly.preview(server._ch_query, "itest-sw", 0.5)
        self.assertEqual((preview["records"], preview["templates"]), (3, 1), "Drain3 merges sda0/sda1/sda2")

    def test_05_memory_of_earlier_cases(self):
        import server
        reports = [("401", "Disk space is low on /var (used > 85%)", "h1", "## Cause\nLog rotation stopped."),
                   ("402", "Disk space is low on /var (used > 90%)", "h1", "## Cause\nA big core dump."),
                   ("403", "Interface down", "h1", "unrelated")]
        for ev, name, host, text in reports:
            self.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                     " alert_started_at, ai_analysis, ai_model, created_at) VALUES "
                     f"('{ev}', '{name}', 'zabbix', '{ev}', '{host}', 'high', now64(3), '{text}', 'm', now64(3) - 86400)")
        for ev, stars, note in (("401", 5, "logrotate fixed"), ("402", 1, "wrong: it was the backup job"), ("403", 5, "")):
            self.sql("INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, comment, rated_by) VALUES "
                     f"('{ev}', 'h1', 'x', {stars}, '{note}', 'ana')", "hydra_rating", PW["rating"])
        with mock.patch.dict(os.environ, {"AI_MEMORY_SEMANTIC": "off"}):
            cases = server.similar_cases("999", "h1", "Disk space is low on /var (used > 95%)")
        self.assertEqual({c["event"]: c["rating"] for c in cases}, {"401": 5, "402": 1}, "numbers ignored, other alerts left out")
        ctx = server.memory_context(cases)
        self.assertIn("logrotate fixed", ctx)
        self.assertIn("That conclusion was wrong", ctx)

    def test_06_semantic_memory_end_to_end(self):
        import server

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                data = json.dumps({"embeddings": [_fake_embedding(t) for t in body["input"]]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                 " alert_started_at, ai_analysis, ai_model, created_at) VALUES ('e', 'Windows Update service terminated unexpectedly',"
                 " 'zabbix', '405', 'win-a', 'high', now64(3), '## Cause\nwuauserv crashed during patching', 'm', now64(3))")
        self.sql("INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, comment, rated_by) VALUES "
                 "('405', 'win-a', 'x', 5, 'reboot after patch', 'ana')", "hydra_rating", PW["rating"])
        with mock.patch.dict(os.environ, {"EMBED_URL": f"http://127.0.0.1:{srv.server_address[1]}", "AI_MEMORY_MIN_SIMILARITY": "0.3"}):
            written = server.vectors_once()
            self.assertGreaterEqual(written, 4, "every rated case becomes a vector")
            self.assertEqual(server.vectors_once(), 0, "nothing to do the second time")
            cases = server.similar_cases("998", "win-a", "Windows service stopped after patching")
        meaning = [c for c in cases if c["match"] == "meaning"]
        self.assertTrue(meaning, cases)
        self.assertEqual(meaning[0]["event"], "405")
        self.assertGreater(meaning[0]["similarity"], 0.3)

    # ------------------------------------------------------------------ the portal APIs on this database
    def test_07_portal_end_to_end(self):
        """An alert in the database → INCIDENTS → memory → rating saved → search; inventory import; logs."""
        self.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                 " host, host_ip, severity, zabbix_severity, status, environment) VALUES (now64(3), 'f7001', '7001', '55',"
                 " 'Disk space is low on /var (used > 92%)', 'itest-host', '10.0.0.70', 'high', 'High', 'firing', 'test')",
                 "hydra_writer", PW["writer"])
        port = free_port()
        env = dict(os.environ, PORTAL_PORT=str(port), HYDRA_SKILLS_DATA=f"{self.tmp}/sk", AI_MEMORY_SEMANTIC="off")
        proc = subprocess.Popen([sys.executable, str(PORTAL / "server.py")], cwd=str(PORTAL), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(5)))
        hdr = {"Host": "portal.t", "Remote-User": "admin", "Remote-Groups": "Hydra-SuperAdmins", "Origin": "https://portal.t"}

        def call(method, path, body=None, extra=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            h = {**hdr, **(extra or {})}
            data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
            if data is not None and "Content-Type" not in h:
                h["Content-Type"] = "application/json"
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw or b"{}")
            except ValueError:
                return r.status, raw
        for _ in range(100):
            try:
                if call("GET", "/healthz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        incident = None
        for _ in range(40):   # the portal reads ClickHouse every 10 s
            st, status = call("GET", "/api/status")
            incident = next((i for i in status.get("incidents", []) if i["id"] == "7001"), None)
            if incident:
                break
            time.sleep(1)
        self.assertIsNotNone(incident, "the alert did not reach INCIDENTS")
        self.assertEqual((incident["host"], incident["severity"]), ("itest-host", "high"))
        self.assertIn("drain3", status["services"])

        st, mem = call("GET", "/api/incident/memory?id=7001")
        self.assertEqual(st, 200)
        self.assertEqual({c["event"] for c in mem["cases"]}, {"401", "402"}, "earlier rated cases of the same kind")

        st, res = call("POST", "/api/rating", {"id": "7001", "rating": 4, "host": "itest-host", "name": "x", "comment": "cleaned /var/log"})
        self.assertEqual(st, 200, res)
        self.assertEqual(self.sql("SELECT rating, comment FROM hydra.ai_ratings WHERE zabbix_event_id = '7001' FORMAT TSV").split("\t"),
                         ["4", "cleaned /var/log\n"])

        st, found = call("GET", "/api/incidents/search?q=itest-host")
        self.assertEqual(st, 200)
        self.assertIn("7001", [r["id"] for r in found["results"]])

        csv = b"name,ip,role,site\nitest-host,10.0.0.70,file server,DC1\n"
        st, res = call("POST", "/api/inventory/upload", csv, {"Content-Type": "application/octet-stream", "X-File-Name": "itest.csv"})
        self.assertEqual(st, 200, res)
        st, inv = call("GET", "/api/inventory")
        self.assertGreaterEqual(inv.get("total", 0), 1)

        fresh = "\n".join(json.dumps({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S.000", time.gmtime()), "host": "itest-sw",
                                      "source_ip": "10.0.0.7", "app": "kernel", "severity": 3, "severity_name": "err",
                                      "source_type": "syslog", "message": f"EXT4-fs error (device sda{i % 3}): bad block {i}"})
                           for i in range(9))
        self.sql("INSERT INTO hydra.logs FORMAT JSONEachRow", "hydra_writer", PW["writer"], fresh)
        st, logs = call("GET", "/api/logs?host=itest-sw&limit=5")
        self.assertEqual(st, 200)
        st, table = call("GET", "/api/logs/hosts")
        self.assertEqual(st, 200, table)
        row = next(h for h in table["hosts"] if h["host"] == "itest-sw")
        self.assertEqual((row["err"], row["top"]["n"], row["top"]["severity"]), (9, 3, 3), "LOGS table: 3 records (sda0/1/2) × 3")
        self.assertIn("EXT4-fs error", row["top"]["record"])
        self.assertLessEqual(row["top"]["first_ts"], row["top"]["last_ts"])
        st, host = call("GET", "/api/logs/host?host=itest-sw")
        self.assertEqual(st, 200)
        self.assertEqual(host["top"][0]["variants"], 3, "Drain3 merged sda0/1/2 in the LOGS summary")

        st, adm = call("GET", "/api/settings/anomaly")
        self.assertIn("itest-sw", [h["host"] for h in adm["hosts"]])
        st, res = call("POST", "/api/settings/anomaly", {"action": "preview", "host": "itest-sw", "sim_th": 0.5})
        self.assertEqual((st, res["templates"]), (200, 1))

if __name__ == "__main__":
    unittest.main()
