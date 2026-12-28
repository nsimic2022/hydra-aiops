"""Hydra portal — unusual: Unusual logs in the portal: runs the check of log_anomaly.py (Drain3) every LOG_ANOMALY_EVERY_MIN minutes on
hydra.log_patterns_hourly, keeps the findings for INCIDENTS / LOGS / the map, and serves the Settings card."""
from __future__ import annotations

import threading
import time
from typing import Any
import log_anomaly            # log_anomaly.py: unusual logs per device (new, surge, stopped; Drain3)

from core import (
    _ch_query,
)


# -----------------------------------------------------------------------------
# Unusual logs: a check every LOG_ANOMALY_EVERY_MIN minutes on hydra.log_patterns_hourly (log_anomaly.py)
# -----------------------------------------------------------------------------
_ANOMALY: dict[str, Any] = {"at": 0, "findings": [], "error": "", "ms": 0, "stats": {}, "runs": 0}
_ANOMALY_LOCK = threading.Lock()
_ANOMALY_WAKE = threading.Event()   # Settings → "Check now"


def anomaly_summary() -> dict[str, Any]:
    """For /api/status (PIPELINE block Drain3) and Settings."""
    cfg = log_anomaly.settings()
    with _ANOMALY_LOCK:
        a = dict(_ANOMALY)
    return {"on": bool(cfg["on"]), "at": int(a["at"]), "findings": len(a["findings"]), "error": a["error"],
            "ms": int(a["ms"]), "stats": a.get("stats") or {}, "every_min": int(cfg["every_min"]), "runs": int(a["runs"]),
            "hosts_with_findings": len({f["host"] for f in a["findings"]})}


def anomaly_findings() -> list[dict[str, Any]]:
    """The findings of the last unusual-log check."""
    with _ANOMALY_LOCK:
        return list(_ANOMALY["findings"])


def anomaly_loop() -> None:
    """Background loop: the unusual-log check every LOG_ANOMALY_EVERY_MIN minutes (or at once on 'Check now')."""
    time.sleep(20)
    while True:
        t0 = time.time()
        try:
            res = log_anomaly.detect(_ch_query)
            res["ms"] = int((time.time() - t0) * 1000)
            with _ANOMALY_LOCK:
                prev = {f"{f['host']}|{f['key']}" for f in _ANOMALY["findings"]}
                res["runs"] = int(_ANOMALY.get("runs") or 0) + 1
                _ANOMALY.update(res)
            new = [f for f in res["findings"] if f"{f['host']}|{f['key']}" not in prev]
            if res["error"]:
                print(f"[hydra-portal] unusual logs: {res['error']}", flush=True)
            elif new:
                print(f"[hydra-portal] unusual logs: {len(res['findings'])} finding(s), new: " +
                      "; ".join(f"{f['host']} {f['kind']} {log_anomaly.short(f['template'], 80)}" for f in new[:5]) +
                      f" ({res['ms']} ms)", flush=True)
        except Exception as exc:  # noqa: BLE001 — the check must never stop
            print(f"[hydra-portal] unusual logs failed: {type(exc).__name__}: {exc}", flush=True)
        _ANOMALY_WAKE.wait(log_anomaly.settings()["every_min"] * 60)
        _ANOMALY_WAKE.clear()


def anomaly_admin_view() -> dict[str, Any]:
    """Settings → Unusual logs: current values, defaults, who changed what, devices for the dry run."""
    data = log_anomaly.stored()
    return {"settings": log_anomaly.settings(), "defaults": log_anomaly.env_defaults(),
            "custom": sorted((data.get("values") or {}).keys()), "updated_by": data.get("updated_by", ""),
            "updated_at": int(data.get("updated_at") or 0), "history": (data.get("history") or [])[-8:],
            "env_names": {k: v[0] for k, v in log_anomaly.FIELDS.items()}, "summary": anomaly_summary(),
            "hosts": log_anomaly.preview_hosts(_ch_query)}


def anomaly_admin_post(body: dict[str, Any], user: str) -> tuple[int, dict[str, Any]]:
    """Settings → Unusual logs actions: save, back to defaults, check now, dry run on a device."""
    action = str(body.get("action") or "")
    if action == "save":
        ok, msg = log_anomaly.save(body.get("values") or {}, user)
        if ok:
            print(f"[hydra-portal] unusual logs: settings changed by {user}: {msg}", flush=True)
        return (200 if ok else 400), {"ok": ok, "msg": msg}
    if action == "reset":
        ok, msg = log_anomaly.reset(user)
        return (200 if ok else 400), {"ok": ok, "msg": msg}
    if action == "run":
        _ANOMALY_WAKE.set()
        return 200, {"ok": True, "msg": "Checking now — the result appears in a few seconds."}
    if action == "preview":
        host = str(body.get("host") or "").strip()[:255]
        if not host:
            return 400, {"ok": False, "msg": "choose a machine"}
        try:
            sim = log_anomaly._clean("sim_th", body.get("sim_th", log_anomaly.settings()["sim_th"]))
        except ValueError as exc:
            return 400, {"ok": False, "msg": str(exc)}
        return 200, log_anomaly.preview(_ch_query, host, float(sim))
    return 400, {"ok": False, "msg": "unknown action"}
