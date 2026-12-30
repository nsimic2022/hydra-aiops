#!/usr/bin/env python3
# Hydra AIOps — the tunnel to an AI server at another site: the key fingerprint and the AI server's script (hydra tunnel)
"""Hydra AIOps — the tunnel to an AI server at another site ("hydra tunnel").

Hydra runs the chisel SERVER (service llm-tunnel, port LLM_TUNNEL_PORT); the AI server runs the
chisel CLIENT, which connects OUT to Hydra and offers its model (LLM_TUNNEL_TARGET, e.g.
127.0.0.1:8000) inside Hydra as llm-tunnel:18000. This file:

  * fingerprint  — the SHA256 fingerprint of Hydra's chisel key (secrets/llm_tunnel_key), exactly as
                   chisel computes it; the client refuses any server with another key;
  * client       — prints the script to run once on the AI server: it downloads chisel (checksum
                   pinned), stores the account in /etc/hydra-tunnel/auth.env (root only) and installs
                   the systemd service hydra-tunnel, which reconnects by itself.

Everything that depends on where Hydra runs comes from .env (LLM_TUNNEL_PUBLIC_HOST,
LLM_TUNNEL_PORT, LLM_TUNNEL_TARGET): after a move, run "hydra tunnel client" again and run the new
script on the AI server.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import struct
import subprocess
import sys

CHISEL_VERSION = "1.12.0"
# sha256 of the official release archives (github.com/jpillora/chisel/releases, checksums.txt)
CHISEL_SHA256 = {
    "amd64": "f3f180f1d93aa72cce4e6386f98cc06569a0146fbd65eb4423cf83e6434bcfe6",
    "arm64": "2ec6152cd2c74fe0146d4d79e4e7aa174521368c56e433d55e023a92ea404ec3",
}
LISTEN = "0.0.0.0:18000"          # inside the llm-tunnel container; the only listener the account may open


def env_file(hydra_dir: str) -> dict[str, str]:
    """KEY=value lines of .env (the last one wins)."""
    out: dict[str, str] = {}
    try:
        with open(os.path.join(hydra_dir, ".env"), encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.rstrip("\n"))
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def fingerprint(key_path: str) -> str:
    """base64(sha256(SSH public key)) of the EC P-256 key, the form chisel prints and --fingerprint wants."""
    der = subprocess.run(["openssl", "ec", "-in", key_path, "-pubout", "-outform", "DER"],
                         capture_output=True, check=True).stdout
    point = der[-65:]                                   # uncompressed point 04||X||Y at the end of the SPKI
    if len(point) != 65 or point[0] != 4:
        raise ValueError("secrets/llm_tunnel_key is not an EC P-256 key")

    def s(b: bytes) -> bytes:
        return struct.pack(">I", len(b)) + b
    blob = s(b"ecdsa-sha2-nistp256") + s(b"nistp256") + s(point)
    return base64.b64encode(hashlib.sha256(blob).digest()).decode()


def account(users_path: str) -> str:
    """The one "user:password" of secrets/llm_tunnel_users."""
    with open(users_path, encoding="utf-8") as fh:
        users = json.load(fh)
    if len(users) != 1:
        raise ValueError("secrets/llm_tunnel_users must hold exactly one account")
    return next(iter(users))


def client_script(hydra_dir: str) -> str:
    """The script for the AI server (contains the account password: show it only on this terminal)."""
    env = env_file(hydra_dir)
    host = env.get("LLM_TUNNEL_PUBLIC_HOST", "").strip()
    port = env.get("LLM_TUNNEL_PORT", "2222").strip() or "2222"
    target = env.get("LLM_TUNNEL_TARGET", "127.0.0.1:8000").strip() or "127.0.0.1:8000"
    if not host:
        raise ValueError("LLM_TUNNEL_PUBLIC_HOST is empty: ./install.sh → option 1 → AI model → tunnel")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host) or not port.isdigit() or not re.fullmatch(r"[A-Za-z0-9.-]+:\d+", target):
        raise ValueError("LLM_TUNNEL_PUBLIC_HOST, LLM_TUNNEL_PORT or LLM_TUNNEL_TARGET is not valid")
    secrets = os.path.join(hydra_dir, "secrets")
    fp = fingerprint(os.path.join(secrets, "llm_tunnel_key"))
    auth = account(os.path.join(secrets, "llm_tunnel_users"))
    remote = f"R:{LISTEN}:{target}"
    return f"""#!/bin/bash
# =============================================================================
#  Hydra AIOps — tunnel client for the AI server (made by "hydra tunnel client")
# =============================================================================
#  Run once as root ON THE AI SERVER. It connects OUT to Hydra ({host}:{port}) and offers this
#  server's model ({target}) to Hydra through an encrypted tunnel. Safe to run again (e.g. after
#  Hydra moved or got a new password): it replaces the old settings.
# =============================================================================
set -euo pipefail
[[ "$(id -u)" -eq 0 ]] || {{ echo "Run it as root (sudo -i)"; exit 1; }}
case "$(uname -m)" in x86_64) ARCH=amd64; SHA={CHISEL_SHA256['amd64']} ;;
                      aarch64) ARCH=arm64; SHA={CHISEL_SHA256['arm64']} ;;
                      *) echo "Unsupported CPU: $(uname -m)"; exit 1 ;; esac
VER={CHISEL_VERSION}
echo "== 1/4 chisel $VER"
if ! /usr/local/bin/chisel --version 2>/dev/null | grep -qx "$VER"; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/chisel.gz" "https://github.com/jpillora/chisel/releases/download/v$VER/chisel_${{VER}}_linux_$ARCH.gz"
  echo "$SHA  $tmp/chisel.gz" | sha256sum -c --quiet - || {{ echo "WRONG CHECKSUM — not installed"; rm -rf "$tmp"; exit 1; }}
  gunzip -c "$tmp/chisel.gz" > /usr/local/bin/chisel.new && chmod 755 /usr/local/bin/chisel.new
  mv -f /usr/local/bin/chisel.new /usr/local/bin/chisel && rm -rf "$tmp"
fi
/usr/local/bin/chisel --version
echo "== 2/4 account (root only)"
install -d -m 700 /etc/hydra-tunnel
( umask 077; printf 'AUTH=%s\\n' {shlex.quote(auth)} > /etc/hydra-tunnel/auth.env )
echo "== 3/4 service hydra-tunnel"
cat > /etc/systemd/system/hydra-tunnel.service <<'UNIT'
[Unit]
Description=Hydra AIOps tunnel: offers {target} to Hydra ({host}:{port})
After=network-online.target
Wants=network-online.target

[Service]
EnvironmentFile=/etc/hydra-tunnel/auth.env
ExecStart=/usr/local/bin/chisel client --fingerprint {fp} --keepalive 25s --max-retry-interval 30s {host}:{port} {remote}
Restart=always
RestartSec=10
DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable hydra-tunnel >/dev/null 2>&1
systemctl restart hydra-tunnel
echo "== 4/4 status (wait 5 s)"
sleep 5
journalctl -u hydra-tunnel -n 6 --no-pager | sed 's/^/  /'
systemctl is-active hydra-tunnel && echo "OK — now on Hydra: hydra tunnel"
"""


def main(argv: list[str]) -> int:
    """hydra tunnel fingerprint | client (the Hydra folder comes from HYDRA_DIR)."""
    hydra_dir = os.environ.get("HYDRA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "fingerprint":
            print(fingerprint(os.path.join(hydra_dir, "secrets", "llm_tunnel_key")))
        elif cmd == "client":
            sys.stdout.write(client_script(hydra_dir))
        else:
            print("usage: tunnel_client.py fingerprint|client", file=sys.stderr)
            return 2
    except (OSError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"hydra tunnel: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
