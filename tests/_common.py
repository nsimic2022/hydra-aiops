"""Shared helpers for the Hydra test suite (standard library only; PyYAML is used when present)."""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORTAL = ROOT / "config" / "portal"
sys.path.insert(0, str(PORTAL))

try:
    import yaml  # type: ignore
except ImportError:  # the Hydra server may not have PyYAML: those checks are skipped
    yaml = None


def tracked_files() -> list[str]:
    """Files in git (or every file when this is not a git checkout)."""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [f for f in out.splitlines() if f and (ROOT / f).is_file()]
    except (OSError, subprocess.CalledProcessError):
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
                if p.is_file() and "node_modules" not in p.parts and ".git" not in p.parts]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def text_files(exclude: str = r"(^ui/package-lock\.json$|static/ui/hydra-ui\.js$|vendor/)") -> dict[str, str]:
    rx = re.compile(exclude)
    out = {}
    for f in tracked_files():
        if rx.search(f):
            continue
        try:
            out[f] = (ROOT / f).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
    return out


def load_yaml(rel: str):
    """PyYAML only: the normalized output of `docker compose config` has another shape, so it is not used."""
    if yaml is None:
        return None
    return yaml.safe_load(read(rel))


def can_read_compose() -> bool:
    return load_yaml("docker-compose.yml") is not None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def shell_scripts() -> list[str]:
    out = []
    for f in tracked_files():
        p = ROOT / f
        if f.endswith(".sh"):
            out.append(f)
        elif "/" not in f or f.startswith("paste/"):
            try:
                if p.read_bytes()[:40].startswith(b"#!") and b"bash" in p.read_bytes()[:40]:
                    out.append(f)
            except OSError:
                pass
    return sorted(set(out))


def portal_code() -> str:
    """All of the portal's own Python (not vendor/), as one text — for checks that read the source."""
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(PORTAL.glob("*.py")))
