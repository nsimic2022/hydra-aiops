# Changelog

## 2.0.0 — 2026-12-25

First published version of Hydra AIOps: a local, read-only AIOps platform for air-gapped data centers.

**Alerts and AI investigation**
- Zabbix → Keep → HolmesGPT → email to L2/L3, every report archived in ClickHouse.
- One shared AI queue for alerts and chat, one investigation per host (`ALERT_DEDUP_MINUTES`), works with a local model on CPU or an external OpenAI-compatible server.
- 16 investigation skills (network, hardware, power/cooling, storage, Linux, Windows, databases, web, VMware, Kubernetes, correlation, unusual metrics …), editable in Settings with versions and rules.
- Memory of earlier cases: rated analyses (1–5 stars + note) of the same kind of alert go to the AI as hints or warnings; optional semantic search by meaning with a local embedding model.

**Logs**
- Syslog / JSON through Vector into ClickHouse, with a sender allowlist and per-sender rate limit.
- Silent log sources and unusual logs (Drain3): a new kind of record, a surge, or a regular record that stopped → card in INCIDENTS, no AI needed.

**Portal**
- One page: system map (PIPELINE) with live state, INCIDENTS, LOGS, AI chat, inventory (RVTools / CSV), Settings.
- Sign-in with Active Directory through Authelia (optional 2FA), admin pages for the admin group only, strict CSP.

**Operations**
- Installer with offline bundle, `hydra` command (update, status, diag, test, backup/restore, selftest), nightly backups.
- `hydra selftest`: Hydra's own tests for scripts, configs, docs links, security rules and logic ([docs/TESTING.md](docs/TESTING.md)).

### Known limits

| Item | Status |
|---|---|
| HolmesGPT API key is visible inside the Keep workflow definition | open — HolmesGPT is not reachable from a browser, so the risk is small |
| `hydra update` and `hydra paste` run code from GitHub as root | recommendation — enable 2FA on the GitHub account; signed commits later |
| Some containers still run as root (Traefik, Vector, the portal and HolmesGPT do not) | partly done — the rest step by step, with a test on the server |
| Docker images pinned by tag, not by `sha256` digest | recommendation — the offline bundle already checks `sha256` |
| Semantic memory threshold `AI_MEMORY_MIN_SIMILARITY` (0.72) | to be checked on real rated cases |
| Zabbix anomaly trigger recipes ([docs/ZABBIX_ANOMALY_TRIGGERS.md](docs/ZABBIX_ANOMALY_TRIGGERS.md)) | to be checked on a live Zabbix |
