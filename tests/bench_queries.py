"""Speed of the portal's ClickHouse queries on a realistic hydra.logs (not part of hydra selftest).

20 M lines (ROWS=...), 500 machines, 3 days, inserted as hydra_writer so the pattern view fills too; then the
LOGS table, one open row and the unusual-log check, with time and rows read (system.query_log).
    HYDRA_TEST_CLICKHOUSE=/path/to/clickhouse python3 tests/bench_queries.py
Measured 2026-12-28 (2 CPU): LOGS table 172 ms / 4.4 M rows, open row 14 ms / 16 k, unusual check 176 ms / 4.3 M."""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "config", "portal"))
from _clickhouse import PW, ClickHouseFixture  # noqa: E402

N = int(os.environ.get("ROWS", "20000000"))


class Bench(ClickHouseFixture, unittest.TestCase):
    def test_bench(self):
        t = time.time()
        # Vector writes as hydra_writer; the view fills log_patterns_hourly from the same insert
        self.sql(f"""INSERT INTO hydra.logs (timestamp, received_at, host, source_ip, app, severity, severity_name, source_type, message)
            SELECT now64(3) - toIntervalSecond(number % (3*86400)) AS ts, ts,
                   concat('host-', toString(number % 500)), concat('10.20.', toString(intDiv(number % 500, 250)), '.', toString(number % 250)),
                   ['kernel','sshd','systemd','nginx','cron'][1 + number % 5],
                   [3,4,6,6,6,6,6,6,7,6][1 + number % 10] AS sev, ['','','','err','warning','','info','debug'][sev + 1], 'syslog',
                   concat(['link up port ','Failed password for user ','Started session ','GET /api/v1/items?id=','EXT4-fs error device sda'][1 + number % 5],
                          toString(number % 997))
            FROM numbers({N})""", "hydra_writer", PW["writer"])
        print(f"\ninserted {N:,} lines in {time.time() - t:.1f}s (the materialized view ran on the same insert)")
        self.sql("OPTIMIZE TABLE hydra.logs FINAL")
        before = self.sql("SELECT count() FROM hydra.log_patterns_hourly").strip()
        self.sql("OPTIMIZE TABLE hydra.log_patterns_hourly FINAL")
        print("pattern rows before merge:", before, "after:", self.sql("SELECT count() FROM hydra.log_patterns_hourly").strip())
        import logs_api
        import unusual  # noqa: F401
        import log_anomaly
        from core import _ch_query
        cases = [
            ("LOGS table (every 15 s, cached)", lambda: logs_api.logs_hosts()),
            ("open row of one machine", lambda: logs_api.logs_host({"host": "host-7"})),
            ("unusual-log check (every 10 min)", lambda: log_anomaly.detect(_ch_query)),
        ]
        for name, fn in cases:
            logs_api._LOG_HOSTS_CACHE.update(at=0.0, data=None)
            self.sql("SYSTEM DROP MARK CACHE")
            t = time.time()
            fn()
            ms = (time.time() - t) * 1000
            self.sql("SYSTEM FLUSH LOGS")
            r = self.sql("SELECT sum(read_rows), count() FROM system.query_log WHERE type = 'QueryFinish' "
                         "AND user = 'hydra_ro' AND event_time > now() - 30 AND query NOT LIKE '%system.%' FORMAT TSV").split()
            self.sql("TRUNCATE TABLE system.query_log")
            print(f"{name:36} {ms:8.0f} ms   rows read {int(r[0]):>12,} in {r[1]} queries")


if __name__ == "__main__":
    unittest.main()
