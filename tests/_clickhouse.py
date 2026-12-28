"""Shared test fixture: a real ClickHouse server in a temp folder with Hydra's schema and accounts.
Used by test_integration and test_golden; needs HYDRA_TEST_CLICKHOUSE (or `clickhouse` on PATH)."""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from _common import ROOT, free_port

CH_BIN = os.environ.get("HYDRA_TEST_CLICKHOUSE") or shutil.which("clickhouse") or ""
PW = {"writer": "w-pass-1", "ro": "r-pass-1", "rating": "p-pass-1"}


def fake_embedding(text: str) -> list[float]:
    """Bag of words into 64 numbers (only to test the plumbing, not a real model)."""
    syn = {"terminated": "stop", "stopped": "stop", "crashed": "stop", "patching": "patch", "update": "patch"}
    v = [0.0] * 64
    for w in re.findall(r"[a-z0-9]+", text.lower().replace("search_document:", "").replace("search_query:", "")):
        v[hash(syn.get(w, w)) % 64] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


HAVE_CH = bool(CH_BIN and os.access(CH_BIN, os.X_OK))


class ClickHouseFixture:
    """A real ClickHouse in a temp folder with the Hydra schema and accounts (mixin for TestCase)."""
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
<query_log><database>system</database><table>query_log</table><flush_interval_milliseconds>500</flush_interval_milliseconds></query_log>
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
