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
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from _common import PORTAL, ROOT, free_port

from _clickhouse import HAVE_CH, PW, ClickHouseFixture, fake_embedding


@unittest.skipUnless(HAVE_CH, "ClickHouse binary not available (HYDRA_TEST_CLICKHOUSE)")
class RealClickHouse(ClickHouseFixture, unittest.TestCase):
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

    def test_05b_memory_and_history_without_ratings(self):
        """No stars needed: an unrated analysis is remembered, and the host's history comes from the stored events."""
        import host_history
        import server
        self.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                 " alert_started_at, ai_analysis, ai_model, created_at) VALUES "
                 "('u1', 'Service sshd is not running', 'zabbix', '601', 'hx', 'high', now64(3), '## Summary\nOOM killed sshd.', 'm', now64(3) - 3600),"
                 "('u2', 'Service sshd is not running', 'zabbix', '602', 'hx', 'high', now64(3),"
                 " 'Load test: AI skipped — kind analysed', 'm', now64(3) - 60)")
        rows = []
        for ev, host, name, ago in (("601", "hx", "Service sshd is not running", 3600), ("603", "hx", "Service sshd is not running", 1500),
                                    ("604", "hx", "Service sshd is not running", 900), ("605", "hx", "Disk /var 91% full", 7000),
                                    ("606", "sw9", "Interface Gi1/0/2 down", 30), ("607", "hy", "Ping loss", 10),
                                    ("608", "hx", "Service sshd is not running", 0)):
            rows.append(f"(now64(3) - {ago}, 'f{ev}', '{ev}', '1', '{name}', '{host}', '', 'high', 'High', 'firing', 'test')")
        self.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                 " host, host_ip, severity, zabbix_severity, status, environment) VALUES " + ",".join(rows), "hydra_writer", PW["writer"])
        with mock.patch.dict(os.environ, {"AI_MEMORY_SEMANTIC": "off"}):
            cases = server.similar_cases("608", "hx", "Service sshd is not running")
        self.assertEqual([(c["event"], c["rating"]) for c in cases], [("601", 0)], "unrated counts; skipped is not an analysis")
        self.assertIn("not rated (an earlier AI conclusion, not confirmed)", server.memory_context(cases))
        f = host_history.facts("608", "hx", "Service sshd is not running")
        self.assertEqual(f["repeats"], 3)
        self.assertTrue(f["flapping"])
        self.assertEqual(f["last_analysis"]["event"], "601")
        self.assertIn("OOM killed sshd", f["last_analysis"]["conclusion"])
        self.assertEqual(sorted(h for h, _ in f["near"]), ["hy", "sw9"])
        self.assertEqual(f["other"], [("Disk /var 91% full", 1)])
        # test and real never mix: a load test analysis is no memory for a real alert, and the reverse
        self.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                 " alert_started_at, ai_analysis, ai_model, created_at) VALUES "
                 "('u3', 'Service sshd is not running', 'zabbix', '609', 'lt-linux-0001', 'high', now64(3), '## Summary\\nTest case.', 'm', now64(3) - 600)")
        with mock.patch.dict(os.environ, {"AI_MEMORY_SEMANTIC": "off"}):
            real = [c["event"] for c in server.similar_cases("608", "hx", "Service sshd is not running")]
            test = [c["event"] for c in server.similar_cases("610", "lt-linux-0002", "Service sshd is not running")]
        self.assertNotIn("609", real)
        self.assertEqual(test, ["609"])
        # hydra ai report: the real SQL, one row per event even when an event was reported twice
        self.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                 " alert_started_at, ai_analysis, ai_model, created_at) VALUES "
                 "('u4', 'Service sshd is not running', 'zabbix', '601', 'hx', 'high', now64(3), '## Summary\\nOOM killed sshd.', 'm', now64(3) - 3500)")
        import ai_report
        with mock.patch.object(ai_report, "portal_results", return_value=[]):
            text = ai_report.build(["24"])
        self.assertNotIn("ClickHouse is not readable", text)
        self.assertEqual(text.count("event 601,"), 1, "event 601 once, though reported twice")
        self.assertEqual(text.count("event 609,"), 1)
        # resolved in Zabbix: listed for RESOLVED_SHOW_MINUTES, with its AI report
        self.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                 " host, host_ip, severity, zabbix_severity, status, environment) VALUES"
                 " (now64(3) + 1, 'f601', '601', '1', 'Service sshd is not running', 'hx', '', 'high', 'High', 'resolved', 'test')",
                 "hydra_writer", PW["writer"])
        import incidents
        res = {r["id"]: r for r in incidents.recently_resolved()}
        self.assertIn("601", res)
        self.assertEqual((res["601"]["state"], res["601"]["severity"]), ("resolved", "high"))
        self.assertGreater(res["601"]["report_at"], 0)
        self.assertNotIn("603", res, "still open")
        with mock.patch.dict(os.environ, {"RESOLVED_SHOW_MINUTES": "0"}):
            self.assertEqual(incidents.recently_resolved(), [])

    def test_06_semantic_memory_end_to_end(self):
        import server

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                data = json.dumps({"embeddings": [fake_embedding(t) for t in body["input"]]}).encode()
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
    def test_06b_incident_list_has_every_level(self):
        """The open list keeps the newest 50 of EACH level: 60 Disaster do not push the one Information out."""
        import incidents
        vals = ",".join(f"(now64(3) - INTERVAL {i} SECOND, 'fl{i}', '{88000 + i}', '{9000 + i}', 'Storm {i}', 'lv-{i}', '',"
                        " 'critical', 'Disaster', 'firing', 'test')" for i in range(60))
        vals += ",(now64(3) - INTERVAL 1 HOUR, 'fl-info', '88999', '9999', 'Config changed', 'lv-info', '', 'info', 'Information', 'firing', 'test')"
        self.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                 " host, host_ip, severity, zabbix_severity, status, environment) VALUES " + vals, "hydra_writer", PW["writer"])
        out = json.loads(self.sql(incidents._incident_sql(incidents._INCIDENTS_SQL), "hydra_ro", PW["ro"]))["data"]
        mine = [r for r in out if str(r["host"]).startswith("lv-")]
        self.assertEqual(sum(1 for r in mine if r["sev"] == "disaster"), 50)
        self.assertIn("88999", {str(r["id"]) for r in mine}, "the Information incident is still listed")
        counts = {r["sev"]: int(r["n"]) for r in json.loads(self.sql(incidents._incident_sql(incidents._COUNTS_SQL), "hydra_ro", PW["ro"]))["data"]}
        self.assertGreaterEqual(counts["disaster"], 60, "the tile still counts all of them")
        self.sql("ALTER TABLE hydra.alert_events DELETE WHERE host LIKE 'lv-%' SETTINGS mutations_sync = 1")

    def test_07_portal_end_to_end(self):
        """An alert in the database → INCIDENTS → memory → rating saved → search; inventory import; logs."""
        self.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                 " host, host_ip, severity, zabbix_severity, status, environment) VALUES (now64(3), 'f7001', '7001', '55',"
                 " 'Disk space is low on /var (used > 92%)', 'itest-host', '10.0.0.70', 'high', 'High', 'firing', 'test')",
                 "hydra_writer", PW["writer"])
        port = free_port()
        env = dict(os.environ, PORTAL_PORT=str(port), HYDRA_SKILLS_DATA=f"{self.tmp}/sk", AI_MEMORY_SEMANTIC="off",
                   HYDRA_SKILLS_DIR=str(ROOT / "config/holmes/skills"))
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
