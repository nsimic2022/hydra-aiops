"""Hydra portal — inventory_api: Inventory pipeline stage: RVTools exports and device lists (Settings → Inventory) stored in ClickHouse,
kept in memory as an index, added to the incident cards and to every AI question about an alert."""
from __future__ import annotations

import base64
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
import inventory as inv_mod   # inventory.py next to this file (RVTools / device lists)

from core import (
    ENV,
    SSL_VERIFY,
    _ch_query,
    ch_scheme,
    read_secret,
    result,
    snapshot,
)


# Admin-only paths, checked HERE as well (defence in depth; Authelia checks first)
# -----------------------------------------------------------------------------
# Inventory: a pipeline stage between the alert and the AI.
# Settings → Inventory imports an RVTools export or a device list (Excel/CSV) into
# ClickHouse; the portal keeps the latest import per scope in memory and adds a short
# "Inventory" block (where the host lives, neighbours with open alerts) to every AI question.
# -----------------------------------------------------------------------------
INVENTORY_MAX_AGE_DAYS = max(1, int(ENV("INVENTORY_MAX_AGE_DAYS", "14") or 14))
INVENTORY_MAX_UPLOAD = 80 * 1024 * 1024
INVENTORY_RELOAD_S = 600
_INV_LOCK = threading.Lock()
_INV: dict[str, Any] = {"index": inv_mod.Index([], []), "loaded": 0.0, "error": "not loaded yet", "history": []}
_INV_ORDER = "(imported_at, import_id)"


def _ch_insert(table: str, rows: list[dict[str, Any]]) -> str:
    """INSERT … FORMAT JSONEachRow with the portal's INSERT-only account. '' = OK, else the error."""
    pw, host_ch = read_secret("ch_rating_password"), ENV("CLICKHOUSE_HOST", "")
    if not pw or not host_ch:
        return "ClickHouse or the portal account is not set up (hydra update)"
    query = urllib.parse.urlencode({"query": f"INSERT INTO {table} FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    for n in range(0, len(rows), 5000):
        data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[n:n + 5000]).encode()
        req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                     data=data, method="POST",
                                     headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60, context=SSL_VERIFY) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            return (f"{table}: table or permission missing — run hydra update "
                    f"(external ClickHouse: re-run out/clickhouse_init.sql). {detail}")
        except (urllib.error.URLError, OSError) as exc:
            return f"ClickHouse is not reachable: {exc}"
    return ""


def inventory_load() -> None:
    """Latest import per scope from ClickHouse into memory (start, every 10 min, after an import)."""
    # aliases differ from the column names (an alias equal to a column breaks the next argMax)
    imps = _ch_query(f"""SELECT scope AS sc, argMax(import_id, {_INV_ORDER}) AS cur_id, argMax(source, {_INV_ORDER}) AS src,
        argMax(filename, {_INV_ORDER}) AS fname, argMax(imported_by, {_INV_ORDER}) AS who,
        toUnixTimestamp(max(imported_at)) AS ts, argMax(records, {_INV_ORDER}) AS n,
        argMax(warnings, {_INV_ORDER}) AS warn
        FROM hydra.inventory_imports GROUP BY scope ORDER BY scope FORMAT JSON""")
    if imps is None:
        with _INV_LOCK:
            _INV["error"] = "ClickHouse or the inventory tables are not available (hydra update)"
        return
    now = time.time()
    imports = [{"scope": r["sc"], "import_id": r["cur_id"], "source": r["src"], "filename": r["fname"],
                "imported_by": r["who"], "ts": int(r["ts"]), "age_days": int((now - int(r["ts"])) // 86400),
                "records": int(r["n"]), "warnings": r["warn"]}
               for r in imps if r.get("src") != "removed" and int(r.get("n") or 0) > 0]
    records: list[dict[str, Any]] = []
    ids = [i["import_id"] for i in imports if re.fullmatch(r"[0-9A-Za-z_-]{1,64}", i["import_id"])]
    if ids:
        cols = ", ".join(inv_mod.FIELDS)
        rows = _ch_query(f"SELECT scope, {cols} FROM hydra.inventory WHERE import_id IN "
                         f"({','.join(repr(i) for i in ids)}) FORMAT JSON")
        if rows is None:
            with _INV_LOCK:
                _INV["error"] = "cannot read hydra.inventory"
            return
        for r in rows:
            for f in inv_mod.INT_FIELDS:
                r[f] = int(r.get(f) or 0)
            records.append(r)
    history = _ch_query("""SELECT toUnixTimestamp(imported_at) AS ts, scope, source, filename, imported_by, records
        FROM hydra.inventory_imports ORDER BY imported_at DESC LIMIT 10 FORMAT JSON""") or []
    index = inv_mod.Index(records, imports)
    with _INV_LOCK:
        _INV.update(index=index, loaded=now, error="", history=history)


def inventory_loop() -> None:
    """Background loop: reloads the inventory from ClickHouse every INVENTORY_RELOAD_S."""
    time.sleep(5)
    while True:
        try:
            inventory_load()
        except Exception as exc:  # noqa: BLE001 — the loader must never stop
            print(f"[hydra-portal] inventory load failed: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(INVENTORY_RELOAD_S)


def inventory_index() -> Any:
    """The inventory in memory (an index by host name and IP)."""
    with _INV_LOCK:
        return _INV["index"]


def inventory_import(data: bytes, filename: str, who: str) -> tuple[int, dict[str, Any]]:
    """Imports an uploaded RVTools export or device list into ClickHouse and reloads the index."""
    try:
        parsed = inv_mod.parse(data, filename)
    except inv_mod.InventoryError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a broken file must give a message, not a crash
        return 400, {"error": f"cannot read the file ({type(exc).__name__}): save it again as .xlsx or CSV"}
    import_id = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + secrets.token_hex(4)
    rows = [dict(r, import_id=import_id, scope=parsed["scope"]) for r in parsed["records"]]
    err = _ch_insert("hydra.inventory", rows) or _ch_insert("hydra.inventory_imports", [{
        "import_id": import_id, "scope": parsed["scope"], "source": parsed["source"], "filename": filename[:200],
        "imported_by": who[:64] or "unknown", "records": len(rows), "warnings": "; ".join(parsed["warnings"])[:1000]}])
    if err:
        return 503, {"error": err}
    inventory_load()
    c = inv_mod.Index(parsed["records"], []).counts()
    what = ", ".join(f"{n} {label if n != 1 else label[:-1]}" for n, label in (
        (c["vm"], "VMs"), (c["esxi"], "ESXi hosts"), (c["datastore"], "datastores"), (c["device"], "devices")) if n)
    print(f"[hydra-portal] inventory import by {who}: {filename} → {parsed['scope']} ({what})", flush=True)
    return 200, {"ok": True, "msg": f"Imported {what} from {filename} (scope {parsed['scope']}). "
                                    "The AI uses it from the next alert on.", "warnings": parsed["warnings"]}


def inventory_remove(scope: str, who: str) -> tuple[int, dict[str, Any]]:
    """Removes one import from the current inventory (its history stays in ClickHouse)."""
    idx = inventory_index()
    if not any(i["scope"] == scope for i in idx.imports):
        return 404, {"error": f"no current import with scope {scope}"}
    err = _ch_insert("hydra.inventory_imports", [{
        "import_id": time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-removed", "scope": scope, "source": "removed",
        "filename": "", "imported_by": who[:64] or "unknown", "records": 0, "warnings": ""}])
    if err:
        return 503, {"error": err}
    inventory_load()
    return 200, {"ok": True, "msg": f"{scope} removed from the current inventory (history is kept)"}


def inventory_summary() -> dict[str, Any]:
    """Settings → Inventory: counts, imports, history, limits."""
    with _INV_LOCK:
        idx, err, loaded, history = _INV["index"], _INV["error"], _INV["loaded"], _INV["history"]
    return {"error": err, "loaded_ts": int(loaded), "max_age_days": INVENTORY_MAX_AGE_DAYS, "imports": idx.imports,
            "counts": idx.counts(), "total": len(idx.records), "history": history,
            "max_upload_mb": INVENTORY_MAX_UPLOAD // (1024 * 1024)}


def probe_inventory() -> dict[str, Any]:
    """The INVENTORY block on the map: what is loaded and how old the oldest import is."""
    with _INV_LOCK:
        idx, err = _INV["index"], _INV["error"]
    if not idx.imports:
        return result("disabled", "no import yet (Settings → Inventory)" if not err or err == "not loaded yet" else err)
    c = idx.counts()
    what = " · ".join(f"{n} {label}" for n, label in ((c["vm"], "VMs"), (c["esxi"], "ESXi"),
                                                       (c["device"], "devices")) if n) or f"{len(idx.records)} records"
    oldest = max(i["age_days"] for i in idx.imports)
    if oldest > INVENTORY_MAX_AGE_DAYS:
        return result("warn", f"import {oldest} d old — upload a new one (Settings)")
    return result("ok", f"{what} · {oldest} d old")


def inventory_context(host: str, ip: str) -> str:
    """The 'Inventory' section added to an AI question: where the host runs, neighbours with open alerts."""
    idx = inventory_index()
    if not idx.records or not (host or ip):
        return ""
    open_hosts = {str(i.get("host") or "") for i in snapshot().get("incidents") or []}
    return idx.context(host, ip, open_hosts, INVENTORY_MAX_AGE_DAYS)


def with_inventory(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds the inventory line ('Runs on …') to each incident card."""
    idx = inventory_index()
    if not idx.records:
        return incidents
    return [dict(x, inv=idx.card_line(str(x.get("host") or ""), str(x.get("host_ip") or ""))) for x in incidents]
