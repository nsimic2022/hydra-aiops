"""Hydra portal — memory: Ratings and the memory of earlier cases: stars and notes go to hydra.ai_ratings; for a new alert the
rated analyses of the same kind (and, with vectors, of a similar meaning) become hints or warnings for the AI."""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
import semantic               # semantic.py: embedding model client (semantic memory of earlier cases)

from core import (
    ENV,
    SSL_VERIFY,
    _ch_query,
    ch_insert_portal,
    ch_scheme,
    read_secret,
)
from inventory_api import (
    inventory_index,
)


def save_rating(event_id: str, rating: int, host: str, alert_name: str, user: str, comment: str = "") -> tuple[int, dict[str, Any]]:
    """Writes a rating into hydra.ai_ratings with the hydra_rating account (may ONLY INSERT into that table)."""
    host_ch = ENV("CLICKHOUSE_HOST", "")
    if not host_ch:
        return 503, {"error": "ClickHouse is not configured"}
    pw = read_secret("ch_rating_password")
    if not pw:
        return 503, {"error": "rating account is not set up yet (hydra update)"}
    row = {"zabbix_event_id": event_id[:64], "host": host[:255], "alert_name": alert_name[:500],
           "rating": rating, "comment": comment[:2000], "rated_by": user[:128] or "unknown",
           "ai_model": ENV("AI_LLM_MODEL", "")[:128]}
    query = urllib.parse.urlencode({"query": "INSERT INTO hydra.ai_ratings (zabbix_event_id, host, alert_name, rating, comment, rated_by, ai_model) FORMAT JSONEachRow"})
    auth = base64.b64encode(f"hydra_rating:{pw}".encode()).decode()
    req = urllib.request.Request(f"{ch_scheme()}://{host_ch}:{ENV('CLICKHOUSE_HTTP_PORT', '8123')}/?{query}",
                                 data=json.dumps(row, ensure_ascii=False).encode("utf-8"),
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10, context=SSL_VERIFY) as resp:
            resp.read()
        return 200, {"saved": True, "rating": rating}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403, 516) or "UNKNOWN_TABLE" in detail or "ACCESS_DENIED" in detail or "AUTHENTICATION_FAILED" in detail:
            return 503, {"error": "ratings table or account missing — run hydra update (external ClickHouse: re-run out/clickhouse_init.sql)", "detail": detail}
        return 502, {"error": f"ClickHouse returned HTTP {exc.code}", "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, {"error": "ClickHouse is not reachable", "detail": str(exc)[:200]}


# -----------------------------------------------------------------------------
# Memory of earlier cases: analyses of the same (or the same kind of) alert that engineers rated.
# Correct ones (4–5 stars) go into the AI question as hints, wrong ones (1–2) as a warning, and the
# engineer's note ("what was really wrong / what fixed it") with them. Nothing is trained: it is
# a lookup in hydra.ai_reports + hydra.ai_ratings. AI_MEMORY=off turns it off.
# -----------------------------------------------------------------------------
MEMORY_DAYS = 365
_MEMORY_SQL = """
SELECT r.ev AS ev, r.h AS host, r.nm AS name, toUnixTimestamp(r.made) AS at, r.txt AS analysis,
       rt.stars AS rating, rt.note AS comment, rt.who AS rated_by, toUnixTimestamp(rt.last_rated) AS rated_at
FROM
(
    SELECT zabbix_event_id AS ev, argMax(rating, rated_at) AS stars, argMax(comment, rated_at) AS note,
           argMax(rated_by, rated_at) AS who, max(rated_at) AS last_rated
    FROM hydra.ai_ratings WHERE rated_at > now() - INTERVAL {days:UInt16} DAY AND zabbix_event_id != {event:String}
    GROUP BY zabbix_event_id
) AS rt
INNER JOIN
(
    SELECT zabbix_event_id AS ev, argMax(host, created_at) AS h, argMax(alert_name, created_at) AS nm,
           max(created_at) AS made, substring(argMax(ai_analysis, created_at), 1, 3000) AS txt
    FROM hydra.ai_reports
    WHERE created_at > now() - INTERVAL {days:UInt16} DAY AND zabbix_event_id != {event:String}
      AND replaceRegexpAll(lower(alert_name), '\\\\d+', '#') = replaceRegexpAll(lower({name:String}), '\\\\d+', '#')
    GROUP BY zabbix_event_id
) AS r ON r.ev = rt.ev
ORDER BY (lower(r.h) = lower({host:String})) DESC, rt.last_rated DESC
LIMIT 30
FORMAT JSON
"""


def memory_on() -> bool:
    """Memory of earlier cases on? (AI_MEMORY)."""
    return (ENV("AI_MEMORY", "on") or "on").strip().lower() not in ("off", "0", "false", "no")


def _conclusion(text: str, n: int = 420) -> str:
    """The first lines of an analysis as one short line (headings and Hydra notes left out)."""
    lines = [ln.strip(" -*•#_") + (":" if ln.lstrip().startswith("#") else "") for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if ln and not ln.lower().startswith(("verdict:", "ai analysis", "the same host was"))]
    out = " ".join(lines)
    return out if len(out) <= n else out[: n - 1] + "…"


_SEMANTIC_SQL = """
SELECT zabbix_event_id AS ev, argMax(host, updated_at) AS h, argMax(alert_name, updated_at) AS nm,
       argMax(rating, updated_at) AS stars, argMax(comment, updated_at) AS note, argMax(conclusion, updated_at) AS concl,
       toUnixTimestamp(argMax(alert_at, updated_at)) AS at, argMax(vec, updated_at) AS v,
       1 - cosineDistance(v, {q:Array(Float32)}) AS sim
FROM hydra.case_vectors
WHERE zabbix_event_id != {event:String} AND model = {model:String}
GROUP BY zabbix_event_id
HAVING length(v) = {dim:UInt32}
ORDER BY sim DESC
LIMIT 12
FORMAT JSON
"""


def semantic_rows(event: str, host: str, alert_name: str) -> list[dict[str, Any]]:
    """Earlier rated cases that MEAN the same (vectors), best first; [] when the model is not available."""
    if not semantic.enabled():
        return []
    inv = ""
    try:
        inv = inventory_index().card_line(host, "") or ""
    except Exception:  # noqa: BLE001 — the inventory is only extra context
        inv = ""
    vec = semantic.embed([semantic.query_text(alert_name, host, inv)], timeout=15)
    if not vec:
        return []
    q = "[" + ",".join(f"{x:.6f}" for x in vec[0]) + "]"
    rows = _ch_query(_SEMANTIC_SQL, {"q": q, "event": event or "-", "model": semantic.model(), "dim": len(vec[0])}) or []
    return [r for r in rows if float(r.get("sim") or 0) >= semantic.min_similarity()]


def similar_cases(event: str, host: str, alert_name: str) -> list[dict[str, Any]]:
    """Up to 3 confirmed and 2 wrong earlier analyses: first the same kind of alert (same name, numbers
    ignored; same host first), then cases that mean the same (semantic memory, if the model is there)."""
    if not memory_on() or not alert_name.strip():
        return []
    rows = _ch_query(_MEMORY_SQL, {"days": MEMORY_DAYS, "event": event or "-", "name": alert_name[:500], "host": host[:255]}) or []
    good: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    seen: set[str] = set()

    def take(case: dict[str, Any]) -> None:
        if case["event"] in seen:
            return
        rating = case["rating"]
        if rating >= 4 and len(good) < 3:
            good.append(case)
        elif rating <= 2 and len(bad) < 2:
            bad.append(case)
        elif rating == 3 and case["comment"] and len(notes) < 1:
            notes.append(case)
        else:
            return
        seen.add(case["event"])

    for r in rows:
        take({"event": str(r.get("ev") or ""), "host": str(r.get("host") or ""), "name": str(r.get("name") or ""),
              "at": int(r.get("at") or 0), "rating": int(r.get("rating") or 0), "comment": str(r.get("comment") or "").strip(),
              "rated_by": str(r.get("rated_by") or ""), "same_host": str(r.get("host") or "").lower() == host.lower(),
              "conclusion": _conclusion(r.get("analysis") or ""), "match": "name", "similarity": 1.0})
    if len(good) < 3 or len(bad) < 2:
        for r in semantic_rows(event, host, alert_name):
            take({"event": str(r.get("ev") or ""), "host": str(r.get("h") or ""), "name": str(r.get("nm") or ""),
                  "at": int(r.get("at") or 0), "rating": int(r.get("stars") or 0), "comment": str(r.get("note") or "").strip(),
                  "rated_by": "", "same_host": str(r.get("h") or "").lower() == host.lower(),
                  "conclusion": str(r.get("concl") or ""), "match": "meaning", "similarity": round(float(r.get("sim") or 0), 3)})
    return good + bad + notes


# Semantic memory: every rated analysis becomes a vector (hydra.case_vectors), again when the
# rating or the note changes or the embedding model is another one. Runs in the background.
_VECTOR_TODO_SQL = """
SELECT rt.ev AS ev, rt.stars AS rating, rt.note AS comment, toString(rt.last_rated) AS rated_at,
       r.h AS host, r.nm AS name, toString(r.made) AS alert_at, r.txt AS analysis
FROM
(
    SELECT zabbix_event_id AS ev, argMax(rating, rated_at) AS stars, argMax(comment, rated_at) AS note, max(rated_at) AS last_rated
    FROM hydra.ai_ratings GROUP BY zabbix_event_id
) AS rt
INNER JOIN
(
    SELECT zabbix_event_id AS ev, argMax(host, created_at) AS h, argMax(alert_name, created_at) AS nm,
           max(created_at) AS made, substring(argMax(ai_analysis, created_at), 1, 3000) AS txt
    FROM hydra.ai_reports WHERE zabbix_event_id != '' GROUP BY zabbix_event_id
) AS r ON r.ev = rt.ev
LEFT JOIN
(
    SELECT zabbix_event_id AS ev, argMax(rated_at, updated_at) AS vr, argMax(model, updated_at) AS vm
    FROM hydra.case_vectors GROUP BY zabbix_event_id
) AS v ON v.ev = rt.ev
WHERE v.ev = '' OR v.vr != rt.last_rated OR v.vm != {model:String}
LIMIT 32
FORMAT JSON
"""


def vectors_once() -> int:
    """Embeds up to 32 rated cases that have no (current) vector. → how many were written."""
    if not semantic.enabled():
        return 0
    rows = _ch_query(_VECTOR_TODO_SQL, {"model": semantic.model()})
    if not rows:
        return 0
    texts, cases = [], []
    for r in rows:
        concl = _conclusion(r.get("analysis") or "")
        cases.append((r, concl))
        texts.append(semantic.case_text(str(r.get("name") or ""), str(r.get("host") or ""), concl, str(r.get("comment") or "")))
    vecs = semantic.embed(texts, timeout=120)
    if not vecs:
        return 0
    out = [{"zabbix_event_id": str(r["ev"]), "rated_at": str(r["rated_at"]), "alert_at": str(r["alert_at"]),
            "host": str(r.get("host") or ""), "alert_name": str(r.get("name") or "")[:500], "rating": int(r.get("rating") or 0),
            "comment": str(r.get("comment") or "")[:2000], "conclusion": concl, "model": semantic.model(), "vec": v}
           for (r, concl), v in zip(cases, vecs, strict=True)]
    ok, msg = ch_insert_portal("hydra.case_vectors", out)
    if not ok:
        print(f"[hydra-portal] semantic memory: vectors not saved: {msg}", flush=True)
        return 0
    print(f"[hydra-portal] semantic memory: {len(out)} rated case(s) remembered ({semantic.model()})", flush=True)
    return len(out)


def vector_loop() -> None:
    """Background loop: turns rated analyses into vectors (semantic memory), again when the rating changes."""
    time.sleep(60)
    while True:
        try:
            while vectors_once() == 32:   # a backlog: keep going
                time.sleep(2)
        except Exception as exc:  # noqa: BLE001 — must never stop
            print(f"[hydra-portal] semantic memory failed: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(600)


def memory_context(cases: list[dict[str, Any]]) -> str:
    """Earlier rated cases as text for the AI question: good ones as hints, wrong ones as a warning."""
    if not cases:
        return ""
    out = ["## Earlier similar cases (Hydra memory: analyses rated by engineers)",
           "Hints, not proof: use one only if today's evidence shows the same; say which one you used."]
    for c in cases:
        when = time.strftime("%Y-%m-%d", time.gmtime(c["at"])) if c["at"] else "?"
        where = f"{c['host']} (same host)" if c["same_host"] else c["host"]
        verdict = {5: "correct", 4: "mostly correct", 3: "partly correct", 2: "mostly WRONG", 1: "WRONG"}.get(c["rating"], "")
        how = "" if c.get("match") != "meaning" else f", a different alert with a similar meaning ({round(c['similarity'] * 100)} % similar): {c['name']}"
        out.append(f"- {when}, {where}, event {c['event']} — rated {c['rating']}/5 ({verdict}){how}")
        if c["rating"] <= 2:
            out.append(f"  That conclusion was wrong — do not repeat it without new evidence: {c['conclusion']}")
        else:
            out.append(f"  Conclusion then: {c['conclusion']}")
        if c["comment"]:
            out.append(f"  Engineer's note (what was really wrong / what fixed it): {c['comment'][:400]}")
    return "\n".join(out)


def memory_for(event: str, host: str, alert_name: str) -> str:
    """Memory section for one alert (never fails the analysis: an error gives no section)."""
    try:
        cases = similar_cases(event, host, alert_name)
    except Exception as exc:  # noqa: BLE001 — memory must never break an analysis
        print(f"[hydra-portal] memory failed: {type(exc).__name__}: {exc}", flush=True)
        return ""
    if cases:
        print(f"[hydra-portal] memory: {len(cases)} earlier case(s) for event {event or '?'} ({host}): " +
              ", ".join(f"{c['event']} {c['rating']}/5" + (f" ~{round(c['similarity'] * 100)}%" if c.get("match") == "meaning" else "")
                        for c in cases), flush=True)
    return memory_context(cases)
