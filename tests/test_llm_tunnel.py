#!/usr/bin/env python3
"""Hydra AIOps — the tunnel to an AI server at another site (service llm-tunnel, lib/tunnel_client.py).

Checks, without Docker and without network:
  * the service is optional (profile llmtunnel), unprivileged, read-only and publishes one port;
  * install.sh creates a key chisel accepts and an account that may open ONLY 0.0.0.0:18000
    (a valid users.json — a wrong backslash would stop the tunnel from starting);
  * the fingerprint has chisel's form (with HYDRA_TEST_CHISEL: equal to what chisel itself prints);
  * the script for the AI server pins the fingerprint, the chisel checksum and takes every address
    and port from .env (Hydra can move: a new .env gives a new script), and refuses bad values.
If the real chisel binary is available (HYDRA_TEST_CHISEL=/path/to/chisel), also an end-to-end run.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import tunnel_client as tc  # noqa: E402

def make_secrets(d: str) -> None:
    """Run install.sh's ensure_llm_tunnel_secrets in a scratch folder (the real function, extracted)."""
    src = (ROOT / "install.sh").read_text(encoding="utf-8")
    fn = re.search(r"^ensure_llm_tunnel_secrets\(\) \{.*?^\}", src, re.S | re.M).group(0)
    script = f'SECRETS_DIR="{d}/secrets"; ok(){{ :; }}; die(){{ echo "$*" >&2; exit 1; }}\n{fn}\nensure_llm_tunnel_secrets\n'
    os.makedirs(f"{d}/secrets", exist_ok=True)
    subprocess.run(["bash", "-c", script], check=True)


def write_env(d: str, **kv: str) -> None:
    """A minimal .env."""
    with open(f"{d}/.env", "w", encoding="utf-8") as fh:
        for k, v in kv.items():
            fh.write(f"{k}={v}\n")


class Service(unittest.TestCase):
    """docker-compose.yml: llm-tunnel is optional, small and locked down."""

    @classmethod
    def setUpClass(cls):
        try:
            import yaml
        except ImportError:
            raise unittest.SkipTest("PyYAML not installed")
        cls.c = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        cls.s = cls.c["services"]["llm-tunnel"]

    def test_optional_unprivileged_read_only(self):
        s = self.s
        self.assertEqual(s["profiles"], ["llmtunnel"])
        self.assertEqual(s["user"], "65534:65534")
        self.assertTrue(s["read_only"])
        self.assertEqual(s["cap_drop"], ["ALL"])
        self.assertEqual(s["networks"], ["hydra_edge"], "never on the database network")
        self.assertEqual(s["ports"], ["${LLM_TUNNEL_PORT:-2222}:2222"])

    def test_server_only_accepts_reverse_with_authfile(self):
        cmd = self.s["command"]
        self.assertEqual(cmd[0], "server")
        self.assertIn("--reverse", cmd)
        self.assertEqual(cmd[cmd.index("--authfile") + 1], "/run/secrets/llm_tunnel_users")
        self.assertNotIn("--socks5", cmd)
        self.assertEqual(self.s["environment"]["CHISEL_KEY_FILE"], "/run/secrets/llm_tunnel_key")
        for sec in ("llm_tunnel_key", "llm_tunnel_users"):
            self.assertEqual(self.c["secrets"][sec]["file"], f"./secrets/{sec}")

    def test_image_pinned(self):
        vers = (ROOT / "versions.env").read_text(encoding="utf-8")
        self.assertIn(f"LLM_TUNNEL_IMAGE=docker.io/jpillora/chisel:{tc.CHISEL_VERSION}\n", vers)


class Secrets(unittest.TestCase):
    """install.sh makes the key and the account; it never overwrites existing ones."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hydra-tunnel-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_users_json_allows_only_the_model_listener(self):
        make_secrets(self.d)
        users = json.loads(Path(f"{self.d}/secrets/llm_tunnel_users").read_text(encoding="utf-8"))
        self.assertEqual(len(users), 1)
        (acc, rules), = users.items()
        self.assertRegex(acc, r"^llm:[0-9a-f]{64}$")
        self.assertEqual(rules, [r"^R:0\.0\.0\.0:18000$"])
        rule = re.compile(rules[0])
        self.assertTrue(rule.match("R:0.0.0.0:18000"))
        for bad in ("R:0.0.0.0:18001", "R:0x0x0x0:18000", "0.0.0.0:18000", "R:0.0.0.0:180000", "R:127.0.0.1:22"):
            self.assertIsNone(rule.match(bad), bad)

    def test_key_is_ec_p256_and_kept(self):
        make_secrets(self.d)
        key = Path(f"{self.d}/secrets/llm_tunnel_key")
        self.assertIn("BEGIN EC PRIVATE KEY", key.read_text())
        before = key.read_text() + Path(f"{self.d}/secrets/llm_tunnel_users").read_text()
        fp = tc.fingerprint(str(key))
        self.assertRegex(fp, r"^[A-Za-z0-9+/]{43}=$")
        make_secrets(self.d)                       # a second run (update) changes nothing
        self.assertEqual(key.read_text() + Path(f"{self.d}/secrets/llm_tunnel_users").read_text(), before)
        self.assertEqual(tc.fingerprint(str(key)), fp)

    def test_called_in_install_and_update(self):
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertEqual(src.count("  generate_secrets\n  ensure_llm_tunnel_secrets\n"), 2)


class ClientScript(unittest.TestCase):
    """hydra tunnel client: everything from .env, the server key pinned, the download checked."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hydra-tunnel-")
        self.addCleanup(shutil.rmtree, self.d, True)
        make_secrets(self.d)

    def script(self, **kv):
        write_env(self.d, **kv)
        return tc.client_script(self.d)

    def test_values_come_from_env(self):
        s = self.script(LLM_TUNNEL_PUBLIC_HOST="198.51.100.7", LLM_TUNNEL_PORT="4443", LLM_TUNNEL_TARGET="10.20.0.5:8001")
        fp = tc.fingerprint(f"{self.d}/secrets/llm_tunnel_key")
        exec_line = next(line for line in s.splitlines() if line.startswith("ExecStart="))
        self.assertEqual(exec_line, f"ExecStart=/usr/local/bin/chisel client --fingerprint {fp} --keepalive 25s "
                                    "--max-retry-interval 30s 198.51.100.7:4443 R:0.0.0.0:18000:10.20.0.5:8001")
        self.assertNotIn("AUTH=llm", exec_line, "the password is never on the command line")
        # moved: a new .env gives a new script
        s2 = self.script(LLM_TUNNEL_PUBLIC_HOST="hydra.example.lan", LLM_TUNNEL_PORT="2222")
        self.assertIn(" hydra.example.lan:2222 R:0.0.0.0:18000:127.0.0.1:8000\n", s2)

    def test_password_only_in_root_file_and_checksum_pinned(self):
        s = self.script(LLM_TUNNEL_PUBLIC_HOST="198.51.100.7")
        acc = next(iter(json.loads(Path(f"{self.d}/secrets/llm_tunnel_users").read_text(encoding="utf-8"))))
        self.assertEqual(s.count(acc), 1)
        self.assertIn(f"printf 'AUTH=%s\\n' {acc} > /etc/hydra-tunnel/auth.env", s)
        self.assertIn("umask 077", s)
        self.assertIn("install -d -m 700 /etc/hydra-tunnel", s)
        self.assertIn(f"SHA={tc.CHISEL_SHA256['amd64']}", s)
        self.assertIn("sha256sum -c", s)
        self.assertIn("DynamicUser=yes", s)
        subprocess.run(["bash", "-n"], input=s, text=True, check=True)

    def test_bad_values_refused(self):
        for kv in ({"LLM_TUNNEL_PUBLIC_HOST": ""},
                   {"LLM_TUNNEL_PUBLIC_HOST": "1.2.3.4; rm -rf /"},
                   {"LLM_TUNNEL_PUBLIC_HOST": "198.51.100.7", "LLM_TUNNEL_PORT": "22x"},
                   {"LLM_TUNNEL_PUBLIC_HOST": "198.51.100.7", "LLM_TUNNEL_TARGET": "127.0.0.1"}):
            with self.subTest(env=kv), self.assertRaises(ValueError):
                self.script(**kv)


class Wiring(unittest.TestCase):
    """install.sh, hydra and the docs know the tunnel."""

    def test_install_and_cli(self):
        inst = (ROOT / "install.sh").read_text(encoding="utf-8")
        for needle in ("|tunnel-vllm\"", 'AI_LLM_BASE_URL="http://llm-tunnel:18000/v1"', 'profiles+=("llmtunnel")',
                       "LLM_TUNNEL_PUBLIC_HOST=${LLM_TUNNEL_PUBLIC_HOST:-}", "_env_add_missing LLM_TUNNEL_PORT",
                       '"${LLM_TUNNEL_IMAGE}"', "LLM_TUNNEL_|"):
            self.assertIn(needle, inst)
        cli = (ROOT / "hydra").read_text(encoding="utf-8")
        self.assertIn("tunnel)         cmd_tunnel", cli)
        self.assertIn("lib/tunnel_client.py\" client", cli)
        self.assertTrue((ROOT / "docs" / "modules" / "llm-tunnel.md").is_file())


class _Model(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b'{"data":[{"id":"test-model"}]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(os.environ.get("HYDRA_TEST_CHISEL"), "HYDRA_TEST_CHISEL (path to chisel) not set")
class EndToEnd(unittest.TestCase):
    """Real chisel: the generated client line connects, the model answers, other forwards are refused."""

    def test_tunnel(self):
        chisel = os.environ["HYDRA_TEST_CHISEL"]
        d = tempfile.mkdtemp(prefix="hydra-tunnel-")
        self.addCleanup(shutil.rmtree, d, True)
        make_secrets(d)
        model = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
        threading.Thread(target=model.serve_forever, daemon=True).start()
        self.addCleanup(model.server_close)
        self.addCleanup(model.shutdown)
        port = _free_port()
        write_env(d, LLM_TUNNEL_PUBLIC_HOST="127.0.0.1", LLM_TUNNEL_PORT=str(port),
                  LLM_TUNNEL_TARGET=f"127.0.0.1:{model.server_address[1]}")
        procs = []
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in procs])
        log = open(f"{d}/server.log", "w+", encoding="utf-8")
        self.addCleanup(log.close)
        procs.append(subprocess.Popen([chisel, "server", "--port", str(port), "--reverse", "--authfile",
                                       f"{d}/secrets/llm_tunnel_users"], env={"CHISEL_KEY_FILE": f"{d}/secrets/llm_tunnel_key"},
                                      stdout=log, stderr=log))
        time.sleep(1)
        printed = re.search(r"Fingerprint (\S+)", Path(f"{d}/server.log").read_text()).group(1)
        self.assertEqual(printed, tc.fingerprint(f"{d}/secrets/llm_tunnel_key"))
        line = next(x for x in tc.client_script(d).splitlines() if x.startswith("ExecStart="))
        args = line.split(" ")[1:]
        acc = next(iter(json.loads(Path(f"{d}/secrets/llm_tunnel_users").read_text(encoding="utf-8"))))
        procs.append(subprocess.Popen([chisel, *args], env={"AUTH": acc},
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        deadline = time.time() + 10
        while True:
            try:
                with urllib.request.urlopen("http://127.0.0.1:18000/v1/models", timeout=2) as r:
                    d_ = json.load(r)
                break
            except OSError:
                if time.time() > deadline:
                    self.fail("no answer through the tunnel")
                time.sleep(0.5)
        self.assertEqual(d_["data"][0]["id"], "test-model")
        # another listener is refused for this account
        bad = subprocess.run([chisel, "client", "--max-retry-count", "0", f"127.0.0.1:{port}", "R:0.0.0.0:18001:127.0.0.1:22"],
                             env={"AUTH": acc}, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
