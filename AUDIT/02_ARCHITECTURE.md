# 02 — Architecture and consistency

Checked: README ↔ CHANGELOG ↔ code, docker-compose ↔ modules, installer ↔ compose, CLI ↔ docs, API ↔ frontend,
docs ↔ current features, removed modules, stale files and references. Read-only analysis of `646006e`.

Status: **[OK]** consistent · **[RIZIK]** inconsistent in a way that can mislead · **[GREŠKA]** a document or code states something false.

## Summary

- The architecture in the code matches the documented one in its main lines. That covers the Zabbix → intake →
  portal queue → HolmesGPT → LLM chain, Vector → ClickHouse → Drain3, the three Docker networks, read-only AI
  accounts and Authelia in front of everything.
- Removed modules (Keep, Zammad, Rundeck, StackStorm) are gone from compose, code and UI. Only the retirement code
  (archives first) and the history in the docs mention them.
- Every API route the frontend calls exists, and no portal route is orphaned.
- Two statements in the docs are false today. They are marked [GREŠKA] below: "a restart of the portal loses
  nothing" and "shell and internet tools are off" / "only 443 and Vector publish ports".
- The docs lag the last three releases: `hydra notify`, `hydra standby` and INTEGRATIONS are missing in README and
  reference.md, and the tour GIF still shows the WEB tab.

## Findings

### A-01 Removed modules are really removed
- **Status:** [OK]
- **Location:** `docker-compose.yml` (no keep/zammad/rundeck/stackstorm service), `install.sh:1936-2000` (`retire_automation_modules`, `retire_zammad_leftovers`, `retire_keep_leftovers`: archive first, then delete only items with Hydra's exact names/labels)
- **Evidence:** `rg -n "keep-api|Zammad|Rundeck|StackStorm"` outside CHANGELOG/tests/retirement code finds only docs history, `paste/cmd.sh` (a one-off check) and the legacy Traefik route (A-06).
- **Fix:** none.

### A-02 Compose ↔ installer ↔ modules
- **Status:** [OK]
- **Location:** `docker-compose.yml` profiles `localdb, localch, localnetbox, localvllm, localollama, localollamacpu, llmtunnel, loadtest`; `install.sh` writes exactly these to `COMPOSE_PROFILES`
- **Evidence:** `docker compose config` passes for the default profiles and for all profiles at once, on a copy with `.env.example` + `versions.env` + placeholder secrets. It fails on `.env.example` alone, as expected, because the `*_IMAGE` values live in `versions.env`, which install.sh appends.
- **Fix:** none. Optionally document that `docker compose config` needs `versions.env`.

### A-03 API routes ↔ frontend calls
- **Status:** [OK]
- **Location:** `config/portal/http_app.py` route tables; `ui/src/**`
- **Evidence:** all 28 paths called by the UI exist. `/api/logs/hosts` and `/api/logs/host` are built from template strings. Routes not called by the UI are used by other services: `/internal/ask`, `/internal/ai`, `/internal/ai/stop`, `/internal/zabbix/sync` (intake, CLI), `/internal/llm/v1/*` (HolmesGPT through the cloud relay), `/healthz` (Docker).
- **Fix:** none.

### A-04 docs/modules/intake.md claims a portal restart loses nothing
- **Status:** [GREŠKA]
- **Location:** `docs/modules/intake.md:19`; code `config/portal/http_app.py:686-702`, `config/intake/intake.py:213,241`
- **Evidence:** intake deletes the job when the portal answers 202. The portal then runs the analysis in a daemon thread from memory, so a portal restart loses the queued analyses and their emails (03_SECURITY P5-05).
- **Fix:** done. Intake now keeps the job until the portal reports it finished (P5-05), and the sentence describes that.

### A-05 README security table overstates two measures
- **Status:** [GREŠKA]
- **Location:** `README.md:179` ("shell and internet tools are off"), `README.md:181` ("Only Traefik (443) and Vector (514, 8687) publish ports")
- **Evidence:** HolmesGPT `connectivity_check` stays on in full mode (`config/holmes/config.yaml:23-40`). Traefik also publishes 80 (a redirect to 443), and `llm-tunnel` publishes 2222 when its profile is on (`docker-compose.yml`).
- **Fix:** disable `connectivity_check` (code). Then reword the ports line: "443 (80 redirects), Vector 514/8687, 2222 only with the llmtunnel profile".

### A-06 Legacy Zabbix webhook route on `keep-api.<domain>`
- **Status:** [RIZIK] low
- **Location:** `config/traefik/dynamic.yml` router `legacy-zabbix-webhook` (`keep-api.<domain>/alerts/event/zabbix`); `docs/zabbix-integration.md:92-94`
- **Evidence:** it keeps old "Hydra Keep" media types working. It has the same key, IP allowlist and rate limit as the new route.
- **Fix:** keep it for 2.0. Add a deprecation note with a release in which it goes, and count its use (intake log).

### A-07 CLI reference is incomplete
- **Status:** [GREŠKA] low
- **Location:** `docs/reference.md:215ff` (CLI table); `hydra` dispatch in `main()`
- **Evidence:** the dispatch has `notify`, `standby`, `start`, `stop`, `up`, `down`, `upgrade`, `url`, `version`, `menu`, `post`, `health`, `log`, `err` and `proba`; the reference table has none of them. `notify` and `standby` are documented in `configuration.md` §15a and `install.md` §17 only. The others are aliases.
- **Fix:** add `hydra notify …` and `hydra standby …` rows, and one line listing the aliases.

### A-08 README and pictures lag the last releases
- **Status:** [GREŠKA] low
- **Location:** `README.md` (pictures section, feature list); `docs/img/tour.gif`
- **Evidence:** no mention of the INTEGRATIONS tab, of `docs/img/integrations.png`, of the standby server or of `hydra notify`. `tour.gif` still shows the WEB tab, which was merged into PIPELINE.
- **Fix:** add the INTEGRATIONS picture and two feature lines, and regenerate the tour (`tests/screenshots.py`).

### A-09 Stale Keep references in the golden test
- **Status:** [RIZIK] low
- **Location:** `tests/test_golden.py:2,5,88,116,227` (docstrings, the fake `/keep` endpoint, `KEEP_API_URL=` in the env)
- **Evidence:** no code reads `KEEP_API_URL` (`rg KEEP_API_URL config hydra install.sh` → nothing).
- **Fix:** remove the fake endpoint and the variable, fix the docstrings, re-record golden if the walk changes.

### A-10 CHANGELOG ↔ VERSION
- **Status:** [RIZIK] low
- **Location:** `VERSION` = `2.0.0`; `CHANGELOG.md:3` "## Unreleased" with steps 8–10, standby, INTEGRATIONS and fixes
- **Evidence:** a large unreleased block. `hydra update` users run code that is not versioned.
- **Fix:** cut a version (e.g. 2.1.0) with a signed tag once the P1 fixes are in (this also serves 03 P4-08).

### A-11 Changes in the AI queue (step 8) vs docs
- **Status:** [OK] for order and parallelism; [GREŠKA] for storm grouping (code bug, 03 P5-06)
- **Location:** `config/portal/ai_queue.py` (PrioritySlots), `config/portal/holmes.py:205-260` (group_join/group_done), `docs/configuration.md` (HOLMES_PORTAL_PARALLEL, AI_GROUP_SECONDS)
- **Evidence:** the docs describe the grouping correctly, but the code orphans waiting alerts when the leading analysis runs longer than `AI_GROUP_SECONDS` (reproduced).
- **Fix:** see 03 P5-06.

### A-12 Zabbix webhook process after Keep
- **Status:** [OK]
- **Location:** `config/zabbix/hydra-webhook-mediatype.js`, `config/intake/intake.py`, `config/portal/zabbix_sync.py`
- **Evidence:**
  - The media type posts to intake. Intake archives every state to Vector 8689 and sends levels ≥ `AI_MIN_SEVERITY` to the AI once per event.
  - The sync (`*.get` only) delivers what the webhook missed.
  - Nothing writes to Zabbix, except the load test, which writes to its TEST group only (`loadtest/zabbix.py` gates).
- **Fix:** none.

### A-13 Unused or one-off files
- **Status:** [RIZIK] low
- **Location:** `paste/cmd.sh` (a one-off check after the Keep removal), `offline-bundle/` (verify the contents still match `versions.env`)
- **Evidence:** `paste/cmd.sh` is executed as root by `hydra paste` (03 P4-07).
- **Fix:** keep `paste/` empty when not in use, and sign it (P4-07).

### A-14 Service startup order and dependencies
- **Status:** [OK] (static); live behaviour NOT TESTED
- **Location:** `docker-compose.yml` `depends_on` with `condition:` (10 uses)
- **Evidence:**
  - Databases start before their clients, with `service_healthy` conditions.
  - Optional local services are behind profiles.
  - Intake keeps alerts on disk while the portal is away.
  - Vector buffers on disk while ClickHouse is away (`config/vector/vector.toml`).
- **Fix:** none here. A restart drill on a test machine is in the FINAL_REPORT test table as BLOCKED.
