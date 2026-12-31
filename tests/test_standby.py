"""Second Hydra server (standby.sh): two Hydra folders on this machine, a fake ssh between them, no Docker.

The standby fetches a copy (the primary's standby.sh serve makes it with backup.sh), checks it and keeps the
newest two; a failed fetch keeps the last good copy; promote is refused while the primary still answers; allow
takes only an IP and an ed25519 key; the key on the primary can run nothing but "serve"; a standby refuses to
start Hydra. Nothing outside the temporary folders is touched (key folder, cron and sudo files are redirected).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def make_hydra(base: Path, name: str, env: str) -> Path:
    """A minimal Hydra folder: the scripts, a .env, a secret, a certificate folder."""
    d = base / name
    (d / "lib").mkdir(parents=True)
    for f in ("standby.sh", "backup.sh"):
        shutil.copy2(ROOT / f, d / f)
    shutil.copy2(ROOT / "lib" / "common.sh", d / "lib" / "common.sh")
    (d / "secrets").mkdir()
    (d / "secrets" / "holmes_api_key").write_text("example-not-a-secret")
    (d / "certs").mkdir()
    (d / ".env").write_text(env + f"\nBACKUP_DIR={base}/{name}-backups\nPG_HOST=pg.example.lan\n"
                            "CLICKHOUSE_MODE=external\nCOMPOSE_PROJECT_NAME=hydra-test\n")
    return d


@unittest.skipUnless(os.geteuid() == 0 and shutil.which("flock") and shutil.which("gzip"), "needs root, flock, gzip")
class StandbyCopies(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.primary = make_hydra(self.base, "primary", "HYDRA_ROLE=primary\nSTANDBY_PEER=10.20.0.12")
        self.standby = make_hydra(self.base, "standby", "HYDRA_ROLE=standby\nSTANDBY_PEER=127.0.0.1\nSTANDBY_SYNC_MINUTES=15")
        self.bin = self.base / "bin"
        self.bin.mkdir()
        # no Docker here: every docker call fails, as with nothing running
        self.fake("docker", "exit 1")
        self.fake("ssh", f'exec "{self.primary}/standby.sh" serve')    # the forced command on the primary
        self.keys = self.base / "keys"
        self.keys.mkdir()
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                        HYDRA_STANDBY_KEY_DIR=str(self.keys), HYDRA_STANDBY_CRON=str(self.base / "cron"),
                        HYDRA_STANDBY_SUDOERS=str(self.base / "sudoers"), HYDRA_STANDBY_LOCK_DIR=str(self.base))

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name: str, body: str):
        p = self.bin / name
        p.write_text(f"#!/usr/bin/env bash\n{body}\n")
        p.chmod(0o755)

    def run_sb(self, where: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(where / "standby.sh"), *args], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def copies(self) -> Path:
        return self.base / "standby-backups" / "standby"

    def test_pull_keeps_two_checked_copies_and_tells_the_primary(self):
        r = self.run_sb(self.standby, "pull")
        self.assertEqual(r.returncode, 0, r.stderr)
        latest = self.copies() / "latest.tar.gz"
        self.assertTrue(latest.is_file())
        self.assertEqual(stat.S_IMODE(latest.stat().st_mode), 0o600)              # it holds passwords
        st = json.loads((self.copies() / "status.json").read_text())
        self.assertEqual(st["state"], "ok")
        served = json.loads((self.primary / "runtime" / "backup" / "standby.json").read_text())
        self.assertEqual((served["state"], served["peer"]), ("ok", "10.20.0.12"))
        # the primary's backup card is not touched by the copies, and no rotation of real backups
        self.assertFalse((self.primary / "runtime" / "backup" / "status.json").exists())
        self.assertEqual(list((self.base / "primary-backups").glob("hydra-backup-*")), [])
        r = self.run_sb(self.standby, "pull")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.copies() / "previous.tar.gz").is_file())
        r = self.run_sb(self.standby, "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Last copy: ok", r.stderr)

    def test_failed_fetch_keeps_the_last_good_copy(self):
        self.assertEqual(self.run_sb(self.standby, "pull").returncode, 0)
        good = (self.copies() / "latest.tar.gz").read_bytes()
        self.fake("ssh", 'echo "ssh: connect to host 127.0.0.1 port 22: Connection refused" >&2; exit 255')
        r = self.run_sb(self.standby, "pull")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.copies() / "latest.tar.gz").read_bytes(), good)
        st = json.loads((self.copies() / "status.json").read_text())
        self.assertEqual(st["state"], "failed")
        self.assertIn("Connection refused", st["message"])
        self.fake("ssh", "head -c 3000 /dev/urandom")                           # garbage is not a copy
        self.assertNotEqual(self.run_sb(self.standby, "pull").returncode, 0)
        self.assertEqual((self.copies() / "latest.tar.gz").read_bytes(), good)
        self.assertNotEqual(self.run_sb(self.standby, "status").returncode, 0)

    def test_promote_is_refused_while_the_primary_answers(self):
        self.assertEqual(self.run_sb(self.standby, "pull").returncode, 0)
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", 443))
        except OSError:
            self.skipTest("port 443 is in use here")
        srv.listen(1)
        try:
            r = self.run_sb(self.standby, "promote")
        finally:
            srv.close()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("still answers", r.stderr)
        self.assertIn("HYDRA_ROLE=standby", (self.standby / ".env").read_text())   # nothing changed

    def test_roles_are_checked(self):
        self.assertNotEqual(self.run_sb(self.primary, "pull").returncode, 0)
        self.assertNotEqual(self.run_sb(self.standby, "serve").returncode, 0)
        self.assertNotEqual(self.run_sb(self.primary, "promote").returncode, 0)

    def test_allow_takes_only_an_ip_and_an_ed25519_key(self):
        for args in (("allow", "10.20.0.12", "ssh-rsa AAAAB3Nza"),
                     ("allow", "10.20.0.12", 'ssh-ed25519 AAAAC3 x"; rm -rf /'),
                     ("allow", "10.20.0.12/8", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA"),
                     ("allow", "", "")):
            r = self.run_sb(self.primary, *args)
            self.assertNotEqual(r.returncode, 0, args)
        self.assertFalse((self.base / "sudoers").exists())


class StandbyRules(unittest.TestCase):
    """What the code must keep, read from the scripts (works without root)."""

    def test_the_key_runs_only_serve_from_one_ip(self):
        s = (ROOT / "standby.sh").read_text()
        self.assertIn("printf 'restrict,from=\"%s\",command=\"sudo -n %s serve\" %s\\n'", s)
        self.assertIn("NOPASSWD: %s serve\\n", s)
        self.assertIn("passwd -l", s)
        self.assertIn("StrictHostKeyChecking=yes", s)
        self.assertIn("visudo -cqf", s)

    def test_a_standby_never_starts_hydra(self):
        h = (ROOT / "hydra").read_text()
        guard = re.search(r'HYDRA_ROLE\)" == "standby" \]\]; then\n\s+case "\$\{cmd\}" in\n\s+([^)]+)\)', h)
        self.assertIsNotNone(guard)
        for c in ("start", "up", "restart", "update", "ai", "zabbix", "loadtest"):
            self.assertIn(c, guard.group(1).split("|"))
        i = (ROOT / "install.sh").read_text()
        self.assertIn('"$(env_get HYDRA_ROLE single)" != "standby"', i)            # no nightly backup there

    def test_settings_are_known(self):
        ex = (ROOT / ".env.example").read_text()
        for k in ("HYDRA_ROLE=single", "STANDBY_PEER=", "STANDBY_SYNC_MINUTES=15"):
            self.assertIn(k, ex)


if __name__ == "__main__":
    unittest.main()
