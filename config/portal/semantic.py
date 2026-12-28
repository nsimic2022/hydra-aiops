"""Hydra AIOps — semantic memory: turns texts into vectors with a small embedding model.

The model runs in Ollama (default: the local one, `http://llm:11434`, model `nomic-embed-text`);
EMBED_URL can point to another Ollama (`http://host:11434`) or an OpenAI-compatible server
(`http://host:8000/v1`). Read-only and optional: when it does not answer, the memory of earlier
cases searches by the alert name only. Standard library only.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

_STATE: dict[str, Any] = {"ok": None, "msg": "", "at": 0.0, "warned": 0.0}


def _env(name: str, default: str = "") -> str:
    """A setting from the environment, stripped."""
    return (os.environ.get(name, "") or default).strip()


def enabled() -> bool:
    """Semantic memory on? (AI_MEMORY and AI_MEMORY_SEMANTIC on, and an embedding address known)."""
    if _env("AI_MEMORY", "on").lower() in ("off", "0", "false", "no"):
        return False
    return _env("AI_MEMORY_SEMANTIC", "on").lower() not in ("off", "0", "false", "no") and bool(url())


def url() -> str:
    """EMBED_URL, else the local Ollama when Hydra runs one, else nothing (semantic memory off)."""
    u = _env("EMBED_URL")
    if u:
        return u.rstrip("/")
    if _env("AI_MODE") == "local" and _env("AI_ENGINE") == "ollama":
        base = _env("AI_LLM_BASE_URL", "http://llm:11434/v1").rstrip("/")
        return base[:-3] if base.endswith("/v1") else base
    return ""


def model() -> str:
    """The embedding model (EMBED_MODEL, default nomic-embed-text)."""
    return _env("EMBED_MODEL", "nomic-embed-text")


def min_similarity() -> float:
    """Lowest similarity for a case to count as similar (AI_MEMORY_MIN_SIMILARITY, default 0.72)."""
    try:
        return min(0.99, max(0.3, float(_env("AI_MEMORY_MIN_SIMILARITY", "0.72"))))
    except ValueError:
        return 0.72


def _prefix(kind: str) -> str:
    """The task prefix nomic-embed-text expects (search_document / search_query); none for other models."""
    # nomic-embed-text expects a task prefix; other models do not need one
    if "nomic" in model().lower():
        return "search_document: " if kind == "doc" else "search_query: "
    return ""


def case_text(name: str, host: str, conclusion: str, comment: str) -> str:
    """What a rated case is remembered as (the conclusion and the engineer's note carry the meaning)."""
    parts = [f"Alert: {name}.", f"Host: {host}."]
    if conclusion:
        parts.append(f"Cause found: {conclusion}")
    if comment:
        parts.append(f"Engineer's note: {comment}")
    return _prefix("doc") + " ".join(parts)[:2000]


def query_text(name: str, host: str, inventory: str = "") -> str:
    """What a new alert looks like before any analysis."""
    return _prefix("query") + f"Alert: {name}. Host: {host}." + (f" {inventory}" if inventory else "")


def embed(texts: list[str], timeout: float = 20.0) -> list[list[float]] | None:
    """Vectors for texts, or None (server down, model missing). Never raises."""
    base = url()
    if not base or not texts:
        return None
    openai = base.endswith("/v1")
    endpoint = f"{base}/embeddings" if openai else f"{base}/api/embed"
    body = json.dumps({"model": model(), "input": texts}).encode()
    req = urllib.request.Request(endpoint, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(50_000_000))
        vecs = [d["embedding"] for d in data["data"]] if openai else data["embeddings"]
        if len(vecs) != len(texts) or not vecs or not vecs[0]:
            raise ValueError("unexpected answer")
        _STATE.update(ok=True, msg=f"{model()} · {len(vecs[0])} dimensions", at=time.time())
        return [[round(float(x), 6) for x in v] for v in vecs]
    except urllib.error.HTTPError as exc:
        detail = exc.read(300).decode("utf-8", "replace")
        msg = f"HTTP {exc.code}: {detail}"
        if exc.code == 404 or "not found" in detail.lower():
            msg = f"model {model()} is not in Ollama (hydra update downloads it; offline: bring models/ollama/)"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
        msg = f"{type(exc).__name__}: {str(exc)[:200]}"
    _STATE.update(ok=False, msg=msg, at=time.time())
    if time.time() - _STATE["warned"] > 3600:   # say it once an hour, not on every alert
        _STATE["warned"] = time.time()
        print(f"[hydra-portal] semantic memory unavailable ({base}): {msg} — memory searches by alert name only", flush=True)
    return None


def status() -> dict[str, Any]:
    """State of the embedding client for the portal (on, address, model, last result)."""
    return {"enabled": enabled(), "url": url(), "model": model(), "ok": _STATE["ok"], "msg": _STATE["msg"],
            "checked_at": int(_STATE["at"])}
