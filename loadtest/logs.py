"""Hydra load test — logs: sends syslog lines (RFC 5424) to Hydra's syslog port, with a rate cap."""
from __future__ import annotations

import socket
import time
from datetime import datetime, timezone

SEV = {"emerg": 0, "alert": 1, "crit": 2, "err": 3, "warning": 4, "notice": 5, "info": 6}
ZBX_TO_SYSLOG = {0: "info", 1: "notice", 2: "warning", 3: "err", 4: "crit", 5: "alert"}


def line(host: str, app: str, msg: str, sev: str = "info", now: float | None = None) -> bytes:
    """One RFC 5424 syslog line (facility local0), newline framed; line breaks inside the text become spaces."""
    pri = 16 * 8 + SEV.get(sev, 6)
    ts = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    app = "".join(c for c in app if c.isalnum() or c in "-_.")[:48] or "app"
    text = msg.replace("\r", " ").replace("\n", " ")
    return f"<{pri}>1 {ts} {host} {app} - - - {text}\n".encode("utf-8", "replace")


class Syslog:
    """TCP syslog sender: reconnects on errors, never sends more than `per_sec` lines a second."""

    def __init__(self, host: str, port: int, per_sec: int):
        """host:port = Hydra's syslog (Vector); per_sec = hard cap for this load test."""
        self.addr, self.per_sec = (host, port), max(1, per_sec)
        self.sock: socket.socket | None = None
        self.sent = self.dropped = self.errors = 0
        self._window, self._count = int(time.time()), 0

    def _connect(self) -> socket.socket | None:
        """Opens the TCP connection (None when Hydra's syslog port does not answer)."""
        try:
            s = socket.create_connection(self.addr, timeout=5)
            s.settimeout(5)
            return s
        except OSError:
            self.errors += 1
            return None

    def send(self, data: bytes) -> bool:
        """Sends one line; over the per-second cap or when Hydra is not reachable the line is dropped and counted."""
        now = int(time.time())
        if now != self._window:
            self._window, self._count = now, 0
        if self._count >= self.per_sec:
            self.dropped += 1
            return False
        self._count += 1
        for _ in range(2):
            if self.sock is None:
                self.sock = self._connect()
                if self.sock is None:
                    self.dropped += 1
                    return False
            try:
                self.sock.sendall(data)
                self.sent += 1
                return True
            except OSError:
                self.errors += 1
                self.close()
        self.dropped += 1
        return False

    def close(self) -> None:
        """Closes the connection (reopened by the next send)."""
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
