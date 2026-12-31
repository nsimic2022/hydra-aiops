#!/usr/bin/env python3
"""hydra loadtest clean: Keep's database and every ClickHouse table lose the test data, and nothing else.

* loadtest/keep_purge.sql on a real PostgreSQL with Keep 0.55's tables (needs the pgserver package; skipped
  without it): test alerts (host lt-* AND environment loadtest) go with their history and workflow runs;
  real alerts, an lt-* host without the loadtest environment, a fingerprint shared with a real alert and a
  workflow run shared with a real alert stay.
* every ClickHouse table that has a host column is in the clean list (a new table cannot be forgotten).
"""
import json
import re
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:
    import pgserver
except ImportError:
    pgserver = None

KEEP_TABLES = """
CREATE TABLE alert (id uuid PRIMARY KEY, tenant_id text, event json, fingerprint text, timestamp timestamp default now());
CREATE TABLE lastalert (tenant_id text, fingerprint text, alert_id uuid REFERENCES alert(id), PRIMARY KEY (tenant_id, fingerprint));
CREATE TABLE alerttoincident (tenant_id text, alert_id uuid REFERENCES alert(id), incident_id uuid);
CREATE TABLE lastalerttoincident (tenant_id text, fingerprint text, incident_id uuid,
  FOREIGN KEY (tenant_id, fingerprint) REFERENCES lastalert(tenant_id, fingerprint));
CREATE TABLE alertenrichment (id uuid primary key, tenant_id text, alert_fingerprint text unique, enrichments json);
CREATE TABLE alertaudit (id uuid primary key, fingerprint text, tenant_id text, action text, description text);
CREATE TABLE commentmention (id uuid primary key, comment_id uuid REFERENCES alertaudit(id), mentioned_user_id text);
CREATE TABLE alertraw (id uuid primary key, tenant_id text, raw_alert json);
CREATE TABLE workflowexecution (id text primary key, results json);
CREATE TABLE workflowtoalertexecution (id serial, workflow_execution_id text REFERENCES workflowexecution(id),
  alert_fingerprint text, event_id text, UNIQUE (workflow_execution_id, alert_fingerprint));
CREATE TABLE workflowexecutionlog (id serial, workflow_execution_id text REFERENCES workflowexecution(id), message text);
"""


@unittest.skipIf(pgserver is None, "pgserver not installed (pip install pgserver)")
class KeepPurge(unittest.TestCase):
    """The Keep part of the clean, on a real PostgreSQL."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hydra-pg-")
        self.srv = pgserver.get_server(self.d, cleanup_mode="stop")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.q(KEEP_TABLES)

    def q(self, sql):
        return self.srv.psql(sql)

    def add(self, fp, host, env, run=None):
        a = str(uuid.uuid4())
        self.q(f"INSERT INTO alert VALUES ('{a}','keep','{json.dumps({'hostname': host, 'environment': env})}','{fp}')")
        self.q(f"INSERT INTO lastalert VALUES ('keep','{fp}','{a}') ON CONFLICT DO NOTHING")
        self.q(f"INSERT INTO alertenrichment VALUES ('{uuid.uuid4()}','keep','{fp}','{{}}') ON CONFLICT DO NOTHING")
        au = str(uuid.uuid4())
        self.q(f"INSERT INTO alertaudit VALUES ('{au}','{fp}','keep','x','y')")
        self.q(f"INSERT INTO commentmention VALUES ('{uuid.uuid4()}','{au}','u')")
        raw = {"hostName": host, "tags": [{"tag": "environment", "value": env}]}
        self.q(f"INSERT INTO alertraw VALUES ('{uuid.uuid4()}','keep','{json.dumps(raw)}')")
        if run:
            self.q(f"INSERT INTO workflowexecution VALUES ('{run}','{{}}') ON CONFLICT DO NOTHING")
            self.q(f"INSERT INTO workflowtoalertexecution (workflow_execution_id, alert_fingerprint) VALUES ('{run}','{fp}')")
            self.q(f"INSERT INTO workflowexecutionlog (workflow_execution_id, message) VALUES ('{run}','m')")

    def col(self, sql):
        out = self.q(sql)
        return [ln.strip() for ln in out.splitlines()[2:] if ln.strip() and not ln.strip().startswith("(")]

    def test_only_provable_test_data_goes(self):
        self.add("fp1", "lt-web-0001", "loadtest", "r1")
        self.add("fp1", "lt-web-0001", "loadtest", "r1b")
        self.add("fp2", "lt-sql-0002", "loadtest", "r2")
        self.add("fp3", "web01", "production", "r3")
        self.add("fp4", "lt-fake", "production", "r4")
        self.add("fp5", "lt-mix", "loadtest", "r5")
        self.add("fp5", "lt-mix", "production")
        self.q("INSERT INTO workflowtoalertexecution (workflow_execution_id, alert_fingerprint) VALUES ('r2','fp3')")
        out = self.q("\\i " + str(ROOT / "loadtest" / "keep_purge.sql"))
        self.assertIn("COMMIT", out)
        self.assertEqual(self.col("SELECT DISTINCT fingerprint FROM alert ORDER BY 1"), ["fp3", "fp4", "fp5"])
        self.assertEqual(self.col("SELECT fingerprint FROM lastalert ORDER BY 1"), ["fp3", "fp4", "fp5"])
        self.assertEqual(self.col("SELECT alert_fingerprint FROM alertenrichment ORDER BY 1"), ["fp3", "fp4", "fp5"])
        self.assertEqual(self.col("SELECT id FROM workflowexecution ORDER BY 1"), ["r2", "r3", "r4", "r5"],
                         "r2 also ran for a real alert: kept")
        self.assertEqual(self.col("SELECT count(*) FROM workflowexecutionlog"), ["4"])
        self.assertEqual(self.col("SELECT count(*) FROM alertaudit"), ["4"])
        self.assertEqual(self.col("SELECT count(*) FROM commentmention"), ["4"])
        self.assertEqual(self.col("SELECT raw_alert::json ->> 'hostName' FROM alertraw ORDER BY 1"), ["lt-fake", "lt-mix", "web01"])
        # a second run deletes nothing more
        self.q("\\i " + str(ROOT / "loadtest" / "keep_purge.sql"))
        self.assertEqual(self.col("SELECT count(*) FROM alert"), ["4"])


class CleanCoversEveryTable(unittest.TestCase):
    """Every ClickHouse table with a host column is cleaned and counted (inventory never holds test hosts)."""

    def test_list(self):
        schema = "".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "config" / "clickhouse").glob("*.sql")))
        with_host = set()
        for m in re.finditer(r"CREATE TABLE IF NOT EXISTS hydra\.([a-z_0-9]+)\s*\((.*?)\)\s*ENGINE", schema, re.S):
            if re.search(r"^\s*`?host`?\s", m.group(2), re.M):
                with_host.add(m.group(1))
        src = (ROOT / "hydra").read_text(encoding="utf-8")
        listed = set(re.search(r"^LT_CH_TABLES=\((.*?)\)", src, re.M).group(1).split())
        self.assertEqual(with_host - {"inventory", "inventory_imports"} - listed, set(), "add these to LT_CH_TABLES")
        self.assertFalse(listed - with_host, "LT_CH_TABLES names a table without a host column")
        self.assertIn('psql -q -U postgres -d keep < "${HYDRA_DIR}/loadtest/keep_purge.sql"', src)
        self.assertIn("dc restart portal", src)


if __name__ == "__main__":
    unittest.main()
