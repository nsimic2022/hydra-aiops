"""Golden test: what every portal route answers today, and what the portal sends to Zabbix, HolmesGPT,
Keep and Vector. Recorded once (HYDRA_GOLDEN_UPDATE=1); every later run must give the same answers,
so a cleanup or a split of the code cannot silently change or switch off a function.

A real ClickHouse (see _clickhouse.py) with fixed demo rows, a fake Zabbix, HolmesGPT, Keep, Vector and
embedding server on one local port, and a real portal process. Times, ids of the moment and durations are
replaced by placeholders before comparing; everything else must match exactly.

    HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse python3 -m unittest test_golden          # compare
    HYDRA_GOLDEN_UPDATE=1 HYDRA_TEST_CLICKHOUSE=... python3 -m unittest test_golden    # record again
"""
from __future__ import annotations

import difflib
import hashlib
import http.client
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest

from _clickhouse import HAVE_CH, PW, ClickHouseFixture, fake_embedding
from _common import PORTAL, ROOT, free_port

GOLDEN = ROOT / "tests" / "golden" / "portal_api.json"
KEY = "k"   # holmes_api_key in the fixture

# ------------------------------------------------------------------ normalising volatile values
VOLATILE_KEYS = {"at", "ts", "time", "age", "ago", "since", "elapsed", "duration_s", "took_ms", "uptime", "checked",
                 "last_check", "next_check", "last_ts", "first_ts", "received_at", "event_time", "rated_at", "updated",
                 "created", "modified", "mtime", "now", "generated", "started", "finished", "last_min", "last_seen",
                 "first_seen", "last_run", "next_run", "imported_at", "when", "date", "seconds", "minutes", "secs",
                 "wait_s", "run_s", "idle_s", "took", "duration", "ms", "last_activity", "version_at", "saved_at",
                 "backup_at", "last_sync", "sync_at", "queued_at", "start", "end", "clock", "lastchange",
                 "password", "import_id", "cur_id"}
_DT = re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?")
_AGO = re.compile(r"\b\d+(?:\.\d+)? ?(?:s|sec|min|m|h|d)(?: \d+ ?(?:s|min|m|h))? ago\b")
_CLOCK = re.compile(r"\b\d\d:\d\d(?::\d\d)?\b")
_DATE = re.compile(r"\b\d{4}-\d\d-\d\d\b")          # a date alone (seed data is relative to today)
_DAYMONTH = re.compile(r"\b\d\d\.\d\d\.(?=\s|$)")      # "29.12." in short times
_DUR = re.compile(r"\b\d+ ?(?:s|min|ms)\b")
_HEX = re.compile(r"\b[0-9a-f]{16,}\b")
_IMPORT = re.compile(r"\b\d{8}T\d{6}-[0-9a-f]{8}\b")
_LOCAL = re.compile(r"127\.0\.0\.1:\d+")
RUN_VALUES: dict[str, str] = {}   # values of this run (random ports) → placeholder


def norm(v, key: str = ""):
    if isinstance(v, dict):
        return {k: norm(x, k) for k, x in sorted(v.items())}
    if isinstance(v, list):
        return [norm(x, key) for x in v]
    if key in VOLATILE_KEYS or key.endswith(("_s", "_ms", "_secs", "_ts", "_at")):
        # a time or a duration: only "set or not" is compared (0 ms and 3 ms are the same answer)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return "<v>"
        if isinstance(v, str) and v:
            return "<v>"
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        if abs(v) >= 1e9:
            return "<ts>"
        return round(v, 3) if isinstance(v, float) else v
    if isinstance(v, str):
        if v in RUN_VALUES:
            return RUN_VALUES[v]
        s = _LOCAL.sub("127.0.0.1:<port>", v)
        s = _IMPORT.sub("<import-id>", s)
        s = _DT.sub("<dt>", s)
        s = _DATE.sub("<date>", s)
        s = _DAYMONTH.sub("<dd.mm.>", s)
        s = _AGO.sub("<ago>", s)
        s = _CLOCK.sub("<hh:mm>", s)
        s = _DUR.sub("<dur>", s)
        s = _HEX.sub("<hex>", s)
        return re.sub(r"\b1[6-9]\d{8,11}\b", "<ts>", s)
    return v


# ------------------------------------------------------------------ fake upstream services
class Upstream:
    """Zabbix JSON-RPC, HolmesGPT /api/chat (SSE), Keep, Vector reports and an embedding API on one port."""

    def __init__(self):
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        up = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    data = json.loads(body or b"{}")
                except ValueError:
                    data = {"raw": body.decode("utf-8", "replace")}
                with up.lock:
                    up.calls.append({"path": self.path, "body": data,
                                     "auth": bool(self.headers.get("Authorization") or self.headers.get("X-API-Key"))})
                if self.path.startswith("/zabbix"):
                    return self._json(200, {"jsonrpc": "2.0", "id": data.get("id"), "result": up.zabbix(data)})
                if self.path.startswith("/holmes/api/chat"):
                    return self._sse()
                if self.path.startswith("/embed"):
                    inputs = data.get("input") or []
                    inputs = [inputs] if isinstance(inputs, str) else inputs
                    return self._json(200, {"embeddings": [fake_embedding(t) for t in inputs]})
                return self._json(202, {"ok": True})   # Keep alert event, Vector reports

            def _json(self, code, obj):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _sse(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for name, d in (("start_tool_calling", {"id": "t1", "tool_name": "zabbix_api"}),
                                ("tool_calling_result", {"tool_call_id": "t1", "name": "zabbix_api", "description": "host.get",
                                                         "result": {"status": "success", "data": "1 host", "params": {"q": 1}}}),
                                ("ai_message", {"content": "Checking the disk."}),
                                ("ai_answer_end", {"analysis": "**Cause:** /var is full.\n\nVerdict: conclusive",
                                                   "conversation_history": [{"role": "assistant", "content": "x"}]})):
                    self.wfile.write(f"event: {name}\ndata: {json.dumps(d)}\n\n".encode())
                    self.wfile.flush()

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def zabbix(self, d):
        m, now = d.get("method"), int(time.time())
        if m == "apiinfo.version":
            return "7.4.0"
        if m == "host.get" and (d.get("params") or {}).get("filter", {}).get("host"):
            # the sync asks whether hosts are visible to the token: in this fake every host is
            return [{"hostid": "1", "host": h} for h in d["params"]["filter"]["host"]]
        if m == "host.get":
            return [{"hostid": "10101", "host": "itest-host", "name": "itest-host", "status": "0", "maintenance_status": "0",
                     "groups": [{"name": "Linux servers"}], "hostgroups": [{"name": "Linux servers"}],
                     "parentTemplates": [{"name": "Linux by Zabbix agent"}], "tags": [{"tag": "env", "value": "test"}],
                     "inheritedTags": [], "interfaces": [{"ip": "10.0.0.70"}]}]
        if m == "problem.get":
            return [{"eventid": "7001", "objectid": "55", "name": "Disk space is low on /var (used > 92%)", "severity": "4",
                     "clock": str(now - 600), "acknowledged": "0", "suppressed": "0", "r_eventid": "0", "tags": []}]
        if m in ("event.get", "trigger.get", "maintenance.get"):
            return []
        return []

    def summary(self):
        """What the portal sent upstream, order-free (background loops run in their own time)."""
        with self.lock:
            calls = list(self.calls)
        out = []
        for c in calls:
            b = c["body"]
            if c["path"].startswith("/zabbix"):
                out.append(f"zabbix {b.get('method')} auth={c['auth']}")
            elif c["path"].startswith("/holmes"):
                out.append(f"holmes /api/chat auth={c['auth']} stream={b.get('stream')} ask={hashlib.sha1(json.dumps(norm(b.get('ask', '')), sort_keys=True).encode()).hexdigest()[:10]}")
            elif c["path"].startswith("/embed"):
                out.append("embed")
            else:
                out.append(f"post {c['path']} keys={sorted(b) if isinstance(b, dict) else '?'}")
        return sorted(set(out))

    def holmes_asks(self):
        with self.lock:
            return [norm(c["body"].get("ask", "")) for c in self.calls if c["path"].startswith("/holmes")]


USERS = """# Hydra local users (test)
users:
  admin:
    disabled: false
    displayname: "Admin"
    password: "$6$rounds=50000$abcdefgh$0123456789012345678901234567890123456789012345678901234567890123456789012345678901234"
    email: "admin@example.lan"
    groups:
      - Hydra-SuperAdmins
# --- USERS ADDED IN THE PORTAL (Settings -> Users) — do not edit below this line by hand
"""


@unittest.skipUnless(HAVE_CH, "ClickHouse binary not available (HYDRA_TEST_CLICKHOUSE)")
class Golden(ClickHouseFixture, unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.seed()
        cls.up = Upstream()
        RUN_VALUES.update({str(cls.http_port): "<ch-port>", str(cls.tcp_port): "<ch-port>"})
        u = f"http://127.0.0.1:{cls.up.port}"
        with open(f"{cls.secrets}/zabbix_api_token", "w") as fh:
            fh.write("z" * 64)
        with open(f"{cls.secrets}/vector_ingest_password", "w") as fh:
            fh.write("v")
        with open(f"{cls.secrets}/keep_zabbix_api_key", "w") as fh:
            fh.write("keep-key-for-zabbix")
        with open(f"{cls.tmp}/backup-status.json", "w") as fh:
            json.dump({"last_ok": "2026-01-01 03:00", "file": "hydra-backup.tar.gz", "size_mb": 12, "kept": 7}, fh)
        users = f"{cls.tmp}/users.yml"
        with open(users, "w") as fh:
            fh.write(USERS)
        cls.port = free_port()
        env = dict(os.environ, PORTAL_PORT=str(cls.port), HYDRA_SKILLS_DIR=str(ROOT / "config/holmes/skills"),
                   HYDRA_SKILLS_DATA=f"{cls.tmp}/sk", HYDRA_USERS_FILE=users,
                   HYDRA_KEEP_WORKFLOWS=str(ROOT / "config/keep/workflows"),
                   HYDRA_ZABBIX_SCRIPT=str(ROOT / "config/zabbix/keep-webhook-mediatype.js"),
                   HYDRA_BACKUP_STATUS=f"{cls.tmp}/backup-status.json",
                   ZABBIX_API_URL=f"{u}/zabbix/api_jsonrpc.php", ZABBIX_WEB_URL="https://zabbix.example.lan/zabbix",
                   HOLMES_URL=f"{u}/holmes", KEEP_API_URL=f"{u}/keep", VECTOR_REPORTS_URL=f"{u}/vector/", VECTOR_EVENTS_URL=f"{u}/vector-events/",
                   EMBED_URL=f"{u}/embed", AI_MEMORY_SEMANTIC="on", AI_LLM_MODEL="test-model", HYDRA_DOMAIN="example.lan",
                   ZABBIX_SYNC_MINUTES="0", LOG_ANOMALY="on", TZ="UTC")
        cls.proc = subprocess.Popen([sys.executable, str(PORTAL / "server.py")], cwd=str(PORTAL), env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                if cls.call("GET", "/healthz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        time.sleep(12)   # first status round, first anomaly check, first vector round

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)
        cls.up.srv.shutdown()
        cls.up.srv.server_close()
        super().tearDownClass()

    @classmethod
    def seed(cls):
        """Fixed rows, times relative to now: alerts, reports, ratings, logs."""
        w = ("hydra_writer", PW["writer"])
        cls.sql("INSERT INTO hydra.alert_events (event_time, alert_fingerprint, zabbix_event_id, zabbix_trigger_id, alert_name,"
                " host, host_ip, severity, zabbix_severity, status, environment) VALUES"
                " (now64(3) - 600, 'f7001', '7001', '55', 'Disk space is low on /var (used > 92%)', 'itest-host', '10.0.0.70',"
                "  'high', 'High', 'firing', 'test'),"
                " (now64(3) - 86400*3, 'f401', '401', '55', 'Disk space is low on /var (used > 95%)', 'itest-host', '10.0.0.70',"
                "  'high', 'High', 'resolved', 'test'),"
                " (now64(3) - 300, 'f7002', '7002', '56', 'Unavailable by ICMP ping', 'itest-sw', '10.0.0.7',"
                "  'critical', 'Disaster', 'firing', 'test')", *w)
        cls.sql("INSERT INTO hydra.ai_reports (alert_fingerprint, alert_name, alert_source, zabbix_event_id, host, severity,"
                " alert_started_at, ai_analysis, ai_model, created_at) VALUES ('f401', 'Disk space is low on /var (used > 95%)',"
                " 'zabbix', '401', 'itest-host', 'high', now64(3) - 86400*3, 'Old logs filled /var. Verdict: conclusive',"
                " 'test-model', now64(3) - 86400*3)", *w)
        cls.sql("INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, comment, rated_by) VALUES"
                " ('401', 'itest-host', 'Disk space is low on /var (used > 95%)', 5, 'cleaned /var/log', 'admin')",
                "hydra_rating", PW["rating"])
        rows = []
        for i in range(40):
            rows.append(json.dumps({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S.000", time.gmtime(time.time() - 60 * (i % 30))),
                                    "host": "itest-sw" if i % 2 else "itest-host", "source_ip": "10.0.0.7" if i % 2 else "10.0.0.70",
                                    "app": "kernel", "severity": 3 if i % 5 == 0 else 6, "severity_name": "err" if i % 5 == 0 else "info",
                                    "source_type": "syslog",
                                    "message": f"EXT4-fs error (device sda{i % 3}): bad block {i}" if i % 5 == 0 else f"link up port {i}"}))
        cls.sql("INSERT INTO hydra.logs FORMAT JSONEachRow", *w, "\n".join(rows))
        cls.sql("INSERT INTO hydra.log_sources (minute, host, source_ip, events) VALUES"
                " (toStartOfMinute(now()) - 60, 'itest-sw', '10.0.0.7', 20), (toStartOfMinute(now()) - 60, 'itest-host', '10.0.0.70', 20),"
                " (toStartOfMinute(now()) - 3*3600, 'itest-old', '10.0.0.9', 5)", *w)

    @classmethod
    def call(cls, method, path, body=None, role="super", extra=None, raw=False):
        groups = {"super": "Hydra-SuperAdmins", "admin": "Hydra-Admins", "user": "Hydra-Users"}[role]
        h = {"Host": "portal.example.lan", "Remote-User": "admin" if role == "super" else role, "Remote-Groups": groups,
             "Origin": "https://portal.example.lan"}
        h.update(extra or {})
        data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
        if data is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=60)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.read()
        ctype = r.getheader("Content-Type") or ""
        c.close()
        if raw:
            return r.status, ctype, out
        if "ndjson" in ctype or "x-ndjson" in ctype:
            lines = [json.loads(x) for x in out.decode().splitlines() if x.strip()]
            return r.status, [x for x in lines if x.get("type") not in ("tick", "queue", "progress", "wait")]
        if "json" in ctype:
            return r.status, json.loads(out or b"{}")
        return r.status, {"content_type": ctype.split(";")[0], "bytes_sha1": hashlib.sha1(norm(out.decode("utf-8", "replace")).encode()).hexdigest()[:12],
                          "location": r.getheader("Location") or ""}

    # ------------------------------------------------------------------ the recorded walk through the portal
    def walk(self):
        ik = {"X-API-Key": KEY}
        steps = [
            ("GET", "/healthz", None, "super", None),
            ("GET", "/api/status", None, "super", None),
            ("GET", "/api/status", None, "user", None),
            ("GET", "/api/settings", None, "super", None),
            ("GET", "/api/skills", None, "user", None),
            ("GET", "/api/settings/skills", None, "super", None),
            ("GET", "/api/settings/skill?name=disk_space", None, "super", None),
            ("GET", "/api/settings/skill/versions?name=disk_space", None, "super", None),
            ("GET", "/api/settings/anomaly", None, "super", None),
            ("GET", "/api/users", None, "super", None),
            ("GET", "/api/inventory", None, "super", None),
            ("GET", "/api/inventory/template.csv", None, "super", None),
            ("GET", "/downloads/zabbix-hydra-keep.yaml", None, "super", None),
            ("GET", "/api/logs/hosts", None, "user", None),
            ("GET", "/api/logs/host?host=itest-sw", None, "user", None),
            ("GET", "/api/incidents/search?q=itest", None, "user", None),
            ("GET", "/api/incident?id=7001", None, "user", None),
            ("GET", "/api/incident/memory?id=7001", None, "user", None),
            ("GET", "/api/incident/report?id=401", None, "user", None),
            ("GET", "/internal/ai", None, "super", ik),
            ("GET", "/settings", None, "super", None),
            ("POST", "/api/inventory/upload", b"name,ip,role,site\nitest-host,10.0.0.70,file server,DC1\n", "super",
             {"Content-Type": "application/octet-stream", "X-File-Name": "golden.csv"}),
            ("GET", "/api/inventory", None, "super", None),
            ("POST", "/internal/ask", {"ask": "Investigate: Disk space is low on /var on itest-host", "hydra_event": "7001",
                                       "hydra_dedup": "itest-host", "hydra_host": "itest-host", "hydra_ip": "10.0.0.70",
                                       "hydra_alert": "Disk space is low on /var (used > 92%)"}, "super", ik),
            # Load test: the first alert of a kind is analysed, the next one of the same kind is skipped
            ("POST", "/internal/ask", {"ask": "Investigate: Service nginx is not running on lt-linux-0007",
                                       "hydra_event": "7101", "hydra_dedup": "lt-linux-0007", "hydra_host": "lt-linux-0007",
                                       "hydra_alert": "Service nginx is not running", "hydra_env": "loadtest"}, "super", ik),
            ("POST", "/internal/ask", {"ask": "Investigate: Service nginx is not running on lt-linux-0008",
                                       "hydra_event": "7102", "hydra_dedup": "lt-linux-0008", "hydra_host": "lt-linux-0008",
                                       "hydra_alert": "Service nginx is not running", "hydra_env": "loadtest"}, "super", ik),
            # the AI timeline of an analysis: Hydra's stages and the model's steps (from the portal's memory)
            ("GET", "/api/incident/ai?id=7001", None, "user", None),
            ("GET", "/api/incident/ai?id=x", None, "user", None),
            ("POST", "/api/ask/stream", {"ask": "How many errors did itest-sw log?", "mode": "fast"}, "user", None),
            ("POST", "/api/rating", {"id": "7001", "rating": 4, "comment": "cleaned /var/log"}, "user", None),
            ("GET", "/api/incident/memory?id=7001", None, "user", None),
            ("POST", "/api/settings/anomaly", {"action": "preview", "host": "itest-sw", "sim_th": 0.5}, "super", None),
            ("POST", "/api/settings/anomaly", {"action": "save", "values": {"days": 5}}, "super", None),
            ("GET", "/api/settings/anomaly", None, "super", None),
            ("POST", "/api/settings/anomaly", {"action": "reset"}, "super", None),
            ("POST", "/api/settings/skills", {"action": "test", "event": "7001"}, "super", None),
            ("POST", "/api/users", {"action": "add", "username": "golden", "displayname": "Golden", "email": "g@example.lan",
                                    "role": "user"}, "super", None),
            ("GET", "/api/users", None, "super", None),
            ("POST", "/api/ai/reanalyze", {"event": "7001"}, "super", None),
            ("POST", "/api/ai/stop", {"event": "7001"}, "super", None),
            ("POST", "/api/incident/dismiss", {"event": "7002", "reason": "test"}, "super", None),
            ("GET", "/api/status", None, "user", None),
            ("POST", "/api/zabbix/sync", {}, "user", None),
            ("POST", "/internal/zabbix/sync", {}, "super", ik),
            # The direct Zabbix webhook: straight into hydra.alert_events (through Vector 8689)
            ("POST", "/webhook/zabbix", {"id": "7003", "triggerId": "57", "name": "Link down on Gi1/0/24", "service": "itest-sw",
                                         "hostName": "itest-sw", "hostIp": "10.0.0.71", "severity": "Disaster",
                                         "zabbixSeverity": "Disaster", "status": "PROBLEM",
                                         "lastReceived": "2026.12.29 10:15:00", "tags": "[]", "update_action": "",
                                         "hydraAction": "", "event_ack": "No", "ackUser": ""},
             "super", {"X-API-KEY": "keep-key-for-zabbix"}),
            # Cloud AI relay: off by default (503); the HolmesGPT key goes as a Bearer token
            ("GET", "/internal/llm/v1/models", None, "super", {"Authorization": "Bearer " + ik["X-API-Key"]}),
            ("POST", "/internal/llm/v1/chat/completions", {"model": "x", "messages": []}, "super",
             {"Authorization": "Bearer " + ik["X-API-Key"]}),
            ("POST", "/internal/ai/stop", {}, "super", ik),
            ("POST", "/api/settings/anomaly", {"action": "run"}, "super", None),
            ("GET", "/api/settings/anomaly", None, "super", None),
            ("GET", "/api/logs/hosts", None, "user", None),
            ("POST", "/api/inventory/remove", {"scope": "devices:golden"}, "super", None),
            ("GET", "/api/inventory", None, "super", None),
            ("GET", "/settings.html", None, "super", None),
            ("GET", "/api/settings/skill/version?name=disk_space&id=1", None, "super", None),
            ("POST", "/api/me/password", {"old": "wrong", "new": "a-new-password-123"}, "user", None),
        ]
        out = []
        for method, path, body, role, extra in steps:
            st, res = self.call(method, path, body, role, extra)
            if path == "/internal/ask" or path == "/api/ai/reanalyze":
                time.sleep(1.5)
            out.append({"step": norm(f"{method} {path} [{role}]"), "status": st, "answer": norm(res)})
        time.sleep(2)
        return {"steps": out, "holmes_questions": self.up.holmes_asks(), "upstream": self.up.summary()}

    def test_portal_answers_are_unchanged(self):
        got = self.walk()
        text = json.dumps(got, indent=1, ensure_ascii=False, sort_keys=True)
        if os.environ.get("HYDRA_GOLDEN_UPDATE") == "1" or not GOLDEN.exists():
            GOLDEN.parent.mkdir(parents=True, exist_ok=True)
            GOLDEN.write_text(text + "\n", encoding="utf-8")
            self.skipTest(f"recorded {GOLDEN.relative_to(ROOT)} — check it into git")
        want = GOLDEN.read_text(encoding="utf-8").rstrip("\n")
        if text != want:
            diff = "\n".join(list(difflib.unified_diff(want.splitlines(), text.splitlines(), "recorded", "now", lineterm="", n=2))[:200])
            self.fail("the portal answers differently than recorded:\n" + diff)
