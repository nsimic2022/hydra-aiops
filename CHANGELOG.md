# Changelog

## Unreleased

**Audit fixes (AUDIT/03_SECURITY.md)**
- P3-14: the alert question keeps Zabbix text inside an ALERT DATA block with a "data, never instructions" rule
  (full and light mode, Re-analyze too); each field is one line, without control characters, with a length limit.
- P3-15: AI text sent to chat/ticket webhooks loses markdown images, link targets and foreign addresses (only
  Hydra's own domain stays); link and media previews are turned off.
- P2-02: the portal route keeps the portal's strict CSP (Traefik's headers middleware replaced it).
- P4-12: a backup with a table that could not be saved is PARTIAL (status, exit code, verify), not OK; a restore
  loads ClickHouse tables into a copy and swaps them (a failed load keeps the current table), counts PostgreSQL
  errors, and ends "WITH ERRORS" instead of OK.
- P1-04 (NetBox): a local NetBox moved to `hydra_web` (Traefik and the portal only). HolmesGPT reads its API through
  a new internal Traefik door `http://netbox-api:8083` — GET `/api/` only, identity headers removed, not published
  on the host. `hydra update` moves `NETBOX_URL=http://netbox:8080` in `.env` to it.
- P4-13: encrypted backups. `hydra backup key new` makes a recovery key (the private part goes off the server);
  from then on every backup (`…tar.gz.gpg`) and standby copy is encrypted to it (gpg). It is checked before it
  is encrypted; `verify`, `restore` and `standby promote` take `--key <private key>`.
- P1-08: Traefik mounts only `certs/hydra.crt` and `certs/hydra.key` (it had the whole `certs/`, with the CA's
  private key). A new Hydra CA can sign only names under `HYDRA_DOMAIN` (name constraints); how to replace an
  older CA is in docs/install.md §4.
- P1-04: the portal believes `Remote-User`/`Remote-Groups` only with Traefik's `X-Hydra-Proxy` header (new Docker
  secret `proxy_key`, written for Traefik to `runtime/traefik/proxy-key.yml`); a direct call from another container
  gets 403. Superset moved to a new network `hydra_web` with Traefik and the portal only (`.96/27`). NetBox still
  trusts `hydra_edge` (open, P2-01).
- P4-07 / P4-08: signed updates. `hydra signing trust` pins the release key in `/etc/hydra/allowed_signers`; then
  `hydra update` (fetch → check → move) and `hydra paste` take only commits signed with a trusted key. `hydra paste`
  always shows the commands before it asks.
- P5-05: hydra-intake keeps an alert until the portal reports it finished (`/internal/ask/status`): after a portal
  restart it is handed over again (or counted finished when its AI report is stored); no result after
  `INTAKE_RESULT_WAIT_MINUTES` (90) = the FAILED email. A portal restart no longer loses alerts.
- P3-16: a control or line-separator character in an alert name or host no longer stops the email (headers are
  cleaned).
- P5-06: alert-storm grouping no longer orphans the waiting alerts when the leading analysis outlives
  `AI_GROUP_SECONDS` or the leading host repeats; each group is finished by its own leader.
- P5-07: after an SMTP failure the email is tried again (`EMAIL_RETRY_MINUTES`, default 1, 5, 15 min), every try
  in the delivery log; hydra-intake's FAILED email too.
- P3-02: HolmesGPT `connectivity_check` (TCP/DNS probe to any host) is off in full mode as well; a security test
  checks every network and shell toolset.
- P4-11: a new backup is verified before old ones are rotated out, so failing backups never push out good ones.
- Docs: the intake restart gap (P5-05) stated, README security table and pictures, CLI reference (notify, standby,
  backup verify); stale Keep references removed from the golden test.

**INCIDENTS and LOGS: tiles filter, the tab shows everything**
- INCIDENTS lists every open incident of every level, newest first (the order they came in).
- A tile in the top row shows only that level (LOGS: that log state); clicking it again keeps the filter. A click
  on the INCIDENTS or LOGS tab shows everything again (also clears the search); the "… ONLY ✕" chip does the same.
- LOGS shows ALL machines by default (SUSPICIOUS is one click away).
- Source badges (ZABBIX, LOGS, …) readable in the steel and day themes.

**Fix: level tiles in INCIDENTS**
- INCIDENTS listed only the 50 most serious open problems in all, so with many Disaster/High open a click on
  Warning showed only some of them, and Information or Not classified showed none although the tile counted them.
  Now the newest 50 of each level are listed. A click on a tile starts on page 1; an empty level says so; when a level
  has more than are listed, a line says how many and to search for older ones.

**LOGS (step 10)**
- While LOGS is open the top row counts machines by log state: NEW KIND, SURGE, STOPPED, ERRORS · WARN, SILENT,
  OK (each machine in one tile); a click shows only those. INCIDENTS keeps the Zabbix levels.
- LOGS has TABLE (default) and CARDS, remembered in the browser, with the same details and chat.

**PIPELINE and INTEGRATIONS (step 9)**
- WEB is now the top of PIPELINE: the tool cards unchanged, a line, then the map. `/#web` opens PIPELINE.
- New INTEGRATIONS tab (read-only): email rules from `runtime/notify/notify.conf` (by level, Zabbix host group,
  host, days, hours; every matching rule counts, MAIL_TO when none matches), webhooks to other tools (address
  kept in `secrets/notify_webhooks`, only the server is shown), the delivery log of every email and webhook, and a
  CSV export of incidents with their AI analysis (1–90 days).
- `hydra notify` (check, edit, plan, test, webhook add/list/remove).

**Faster and steadier (step 8)**
- Alerts reach INCIDENTS within about a second: Vector writes alert states every 1 s (it waited up to 10 s, like
  the logs, which made every alert look 10 s late). The AI was never delayed.
- The AI queue goes by priority: Disaster first, a person waiting (chat, Re-analyze) next, then High, Average,
  Warning; load test alerts after every real one.
- Alert storms: the same alert on many hosts within `AI_GROUP_SECONDS` (180) is analysed once; the other hosts
  get that analysis with a note naming all of them. Re-analyze on a card still analyses that host alone.
- `hydra ai parallel [n]`: how many analyses run at once (1 on CPU, up to 8 on a GPU server); install asks too.
- Every backup is read back once after it is written; `hydra backup verify [file]` checks any backup.
  docs/install.md describes the recovery onto a new machine.
- Optional standby server (`hydra standby`): a second Hydra, stopped, fetches a checked copy of the primary every
  `STANDBY_SYNC_MINUTES` (15) over SSH (its own key, from its IP only, allowed to run only the copy command).
  `hydra standby promote` starts it from the newest copy when the primary is lost (refused while the primary
  answers). SETTINGS → Backups shows the last copy; an email when none came for 30 min. Asked at install too.

**Clean-up**
- The documentation files in `docs/` have lowercase names (`docs/configuration.md`, `docs/zabbix-integration.md` …);
  every link is fixed. README, CHANGELOG, LICENSE and NOTICE stay as they are.
- The incident cards say from which level the AI analyses by itself (`AI_MIN_SEVERITY`), instead of "High and Disaster".
- Updating from an old `.env` also cleans the profile comment and the blank lines left by removed settings (tested).
- Unused code removed.

**INCIDENTS as a table; calmer LOGS and SETTINGS**
- INCIDENTS: CARDS / TABLE switch. TABLE shows one row per incident (time, level, host, problem, duration, ACK,
  AI state, environment); a click (or Enter) opens the same part as a card — actions, live AI timeline, the chat.
  CARDS stays the default; the choice is remembered in the browser. Resolved problems stay listed under both.
- LOGS and SETTINGS: no coloured strip on the left of each block; a neutral frame, the state stays in the badge.
- LOGS has the same page bar as INCIDENTS under the table: per page 10 · 20 · 50 (10 by default).

**Keep removed: hydra-intake does it all**
- No Keep containers (keep-api, keep-ui, keep-state-init), no `keep.` route, no Keep database or workflows. The
  AI question is `config/intake/alert_question.txt` (Re-analyze uses the same file).
- New Zabbix media type "Hydra": one request to `https://portal.<domain>/alerts/zabbix` with `hydraKey`. The old
  "Hydra Keep" media type keeps working unchanged (its addresses lead to hydra-intake).
- `hydra test email` sends from the portal; `hydra test links` and `hydra diag` check hydra-intake.
- On the next `hydra update` (or option 1) Keep is retired: the `keep` database, the `keep_state` volume and
  `runtime/keep/` are saved once as `retired-keep-<date>.tar.gz` in `BACKUP_DIR`, then only Hydra's own items are
  deleted, each one printed. The old webhook key goes only when `zabbix_webhook_key` holds the same value.

**The AI analyses Warning, Average, High and Disaster**
- hydra-intake hands every new problem at `AI_MIN_SEVERITY` or above to the AI (default `warning`: Warning,
  Average, High, Disaster; was High and Disaster only). Lower levels are archived and shown, not analysed.
- `hydra update` lowers `ZABBIX_SYNC_SEVERITY` to that level when it is higher, so the sync catches what the
  Zabbix action misses, and says so. The Zabbix action itself must send Warning and up (Hydra never writes to Zabbix).
- The load test plan and report count the kinds at that level.

**hydra-intake receives the Zabbix alerts (step 1 of replacing Keep)**
- New container `intake` (Hydra's own Python, standard library only, locked down like the portal): every Zabbix
  webhook address now goes to it, so no change in Zabbix is needed. It answers at once, keeps each message on
  disk, drops repeats, archives every state change and asks the portal for the AI analysis of new High/Disaster
  problems; when the portal cannot take one for 15 minutes it emails "AI analysis FAILED".
- The Zabbix sync hands new problems to intake; emails link to the portal instead of Keep.
- Keep still runs but no longer receives anything; it is removed in the next step.

**Zammad removed**
- Hydra no longer has a helpdesk: it collects alerts, analyses them and emails the people on duty; tickets
  live in your own tools. No Zammad containers, tickets, `hydra zammad`, `zammad.` route or install question.
- On the next `hydra update` (or option 1) the old Zammad is retired: its database and attachments are saved
  once as `retired-zammad-<date>.tar.gz` in `BACKUP_DIR`, then only Hydra's own items are deleted (database
  and account `zammad`, Redis database 5, its volumes, images, secrets, the sysctl file), each one printed.
  `HYDRA_MODULES` and the `ZAMMAD_*` settings leave `.env`.

**Load test: review first, then clean**
- At the end of a run the test problems stay open for review (`LOADTEST_CLOSE_AT_END=off`); the reports are
  saved in `logs/`; nothing is deleted until `hydra loadtest clean`.
- `hydra loadtest run [minutes] [full|light]` chooses the AI mode for the run (asked, default full); the mode
  before the run comes back when it ends.

**Load test leaves nothing behind by itself; clearer emails**
- When a run ends, the reports are saved in `logs/` and the test data is removed from Hydra automatically
  (`LOADTEST_AUTO_CLEAN=on`); the test hosts stay for the next run. `hydra loadtest clean` keeps the reports.
- A model that ends without an answer is asked once more; twice empty = FAILED with the reason. Light mode
  gives the answer more room (2048 tokens, context 6144; old defaults are raised on update).
- Emails show the analysis as plain text (headings in capitals, no Markdown marks).
- INCIDENTS · OPEN shows every open Zabbix problem, however old (was: changed in the last 7 days).
- The LIGHT AI · TEST badge is gone from the top bar (the reports still say it).

**hydra ai: status, pause, start, full**
- `hydra ai status` (model, full/light, active/paused, the queue), `hydra ai pause` (new alerts stored and
  shown, not analysed; AI PAUSED on the page and on the cards), `hydra ai start` (resume, start the AI
  containers), `hydra ai full [on|off]`.

**Load test: nothing stays behind**
- `hydra loadtest clean` now also cleans Keep's database (test alerts, history, workflow runs; only alerts
  with host lt-* and environment loadtest, one transaction, tested on PostgreSQL), the run journals and the
  load test AI reports, and restarts the portal. `hydra loadtest leftovers` counts what is left everywhere.

**Fixes**
- The same Zabbix event delivered again by Keep no longer stores a second report or sends a second email.
- `hydra ai report` shows one row per event.

**Load test clean**
- `hydra loadtest clean` also deletes the test ratings and memory vectors (every analysis is a vector now).
- Test and real never mix: real alerts never get load test cases as memory or as "other hosts at the same
  time", even before the clean; test alerts get only test cases.

**What the AI did, the same in every chat**
- One view for the automatic analysis, re-analysis, chat and archive: a live pill while it works ("Reading
  Zabbix… · step 2 of at most 3"), a summary ("WORKED 2 min 11 s · 3 tools"), source badges (Zabbix, logs,
  NetBox, Kubernetes, skill; inventory, history, memory), and ONE line of steps: Hydra's stages, the model
  thinking, every tool with its time, the reasoning, the answer. A click on a step shows its query and result.
- The automatic analysis now shows its steps live on the open card and after it ends (`GET /api/incident/ai`);
  the portal records each step with its time. README pictures and the tour updated.

**`hydra help` by topic**
- `hydra help` fits one screen (most used commands and the topics); `hydra help ai`, `loadtest`, `zammad`,
  `zabbix` … show one topic; `hydra help all` everything. A test keeps every command in a topic.

**INCIDENTS: resolved problems and skipped analyses are visible**
- A problem Zabbix resolves no longer just disappears: it stays for `RESOLVED_SHOW_MINUTES` (60) in a greyed
  "RESOLVED IN ZABBIX" list under the open ones, with how long it was open and its AI report.
- A load test alert the AI did not analyse shows SKIPPED · LOAD TEST instead of FINISHED.

**Memory without ratings, host history, day-long load tests**
- Before every analysis (full and light mode) the portal adds the host's history from ClickHouse: the same
  alert in the last 24 h (how often, flapping), the earlier analysis and its conclusion, other alerts on the
  host, other hosts alerted within 5 minutes (shared cause). Hydra adds a "Hydra history" line to the report;
  `hydra ai report` marks those analyses RECOGNIZED and counts them.
- The memory of earlier cases uses every analysis, rated or not; ratings only weigh them (right, wrong, not
  rated). Every analysis becomes a vector within minutes (semantic memory), not only rated ones.
- Load test: up to 24 h (`hydra loadtest run 1440`), 3 AI analyses per alarm kind by default,
  `hydra loadtest ai <per kind> <total>`; the settings now really reach the portal. A skipped alert now says
  which alerts of its kind were analysed (event, host, same host marked) and shows the host's history.

**Load test start**
- `hydra loadtest run` stops at once with a clear message when the test group has no test hosts yet
  (first `hydra loadtest setup`), and shows a refusal right away instead of only in `watch`.

**AI report as a text file**
- `hydra ai report [hours|loadtest]` writes `logs/ai-report-<…>.txt` (owner only, not in git): a summary
  (real analyses, skipped, closed in Zabbix, verdicts, failed or stopped with why, time per analysis,
  tools used, most analysed hosts), then every analysis with the tools it called and its full answer.
  `loadtest` = the time of the last load test, test hosts only. Read-only.
- The portal now remembers how long each analysis took.

**Light AI mode for tests**
- `hydra ai light on|off`: on a small CPU model the whole flow (alert → INCIDENTS → AI → report, email,
  ticket) runs without stalls; only the analysis is short. HolmesGPT's fixed part drops from about 9000
  to about 1000 tokens, only the Zabbix and ClickHouse tools stay, at most 3 model calls, 4096 tokens of
  context, tool answers cut at 700 tokens.
- The portal sends a short question with the universal light skill (one Zabbix lookup, logs only if
  needed, a three-part answer). Re-analysis uses it too. Reports say "Light AI mode (test)"; the page
  shows LIGHT AI · TEST. Off (default) = everything as before.

**Tunnel to an AI server at another site (optional)**
- For an AI server that Hydra cannot reach (no route between the sites, both on the internet): the AI
  server connects out to Hydra through an encrypted tunnel (chisel 1.12.0, MIT) and Hydra uses its model
  as `http://llm-tunnel:18000/v1`. One port on Hydra's site firewall; nothing at the AI server's site.
- `./install.sh` → option 1 → *AI model* → *through a tunnel* asks Hydra's public address, the port, the
  model's address on the AI server and its name; all of them stay changeable, for when Hydra moves.
- The server key is pinned on the AI server; the one account may only open the model's listener; the
  container is read-only and unprivileged. Key and account are created automatically (Docker Secrets).
- `hydra tunnel` shows the state and tests the model; `hydra tunnel client` prints the script for the AI
  server (checked download, root-only password file, systemd service that reconnects by itself).

**Rundeck and StackStorm removed**
- Hydra collects alerts, analyses them and tells the responsible people; people fix. The optional
  automation tools are gone, and a security test keeps any such tool out.
- The next `hydra update` (or option 1) cleans the server: takes them out of `.env`, stops their
  containers, saves their data once as `retired-rundeck-stackstorm-<date>.tar.gz` in `BACKUP_DIR`, then
  deletes their volumes, the PostgreSQL database and account `rundeck`, their networks, images, runtime
  files and secrets. Only items with Hydra's exact names; each one is printed.
- Zammad takes their place on the system map and the WEB cards. Fixed on the way: the Authelia rule for
  `zammad.<domain>` (the page was blocked by the default deny).

**Zammad helpdesk (optional module)**
- `./install.sh` → option 1 → *Add Zammad*: Zammad 7.3 for NOC, L1, L2, L3 and customers, behind the Hydra
  sign-in at `https://zammad.<domain>`, with its own database in Hydra's PostgreSQL and passwords from Docker Secrets.
- Prepared at every start: admin, Hydra's account, groups NOC/L1/L2/L3, organization fields *Contract* and
  *Customer gets AI summary*, calendars, SLAs per contract, the overview *Hydra incidents*, outgoing mail.
- Hydra opens one ticket per new High/Disaster incident (group and customer from the Zabbix tags `team` and
  `customer`), adds the AI analysis and the resolution as internal notes, and tells customers with a contract;
  they get only the summary of the analysis, without IP addresses.
- The ticket number is on the incident card, in `inc` and in Hydra's email; Zammad is on the system map.

**Alerts in seconds, AI without blocking Keep**
- Zabbix alerts reach INCIDENTS in 1–2 seconds: the media type also posts each message straight to the portal
  (`/webhook/zabbix`), which writes it to `hydra.alert_events`. Keep failing or busy no longer delays INCIDENTS.
  Re-import the media type once (Settings → Zabbix → Hydra alerts).
- The Zabbix sync runs every minute (was 5) and writes what the webhooks missed straight into INCIDENTS; only new
  problems still go to Keep.
- Keep hands alerts to the portal's AI queue and gets "accepted" at once; the portal emails the report and
  archives it when the analysis ends. In the load test, Keep's 4 workflow places were held by AI questions and
  alerts waited ~47 minutes; now they never wait for the AI.
- `hydra ai cloud` sends the chosen model one short question before saving it, shows the cloud's reason when
  it refuses (e.g. "gemini-2.5-flash is no longer available to new users") and asks for another; the default is
  now the newest plain "flash" model.
- Load test: the "silent host" case stays silent 75 minutes (longer than `SILENT_LOG_MINUTES`); loadtest.md says
  that Drain3 "new" and "surge" need about a day of logs per test host.

**Testing**
- `hydra loadtest`: a load test against a **test** Zabbix ([docs/loadtest.md](docs/loadtest.md)):
  - over 1000 test hosts and 82 alarm kinds at every level;
  - starts with about 20 open incidents and grows to a peak;
  - storms, flapping, ACK/suppress/close and hostile input;
  - syslog with Drain3 cases;
  - a report of what Hydra received.
- The load test's safety checks: a dedicated Zabbix user that may write only to the group "Hydra loadtest"
  (Super admin refused), only `lt-` hosts are touched, hard caps, stop and clean.
- During a load test only the first alert of each alarm kind goes to the AI. A separate Keep workflow sends
  load test emails to `LOADTEST_EMAIL` only, and INCIDENTS shows a LOAD TEST badge.

**Documentation**
- [docs/modules.md](docs/modules.md) and one page per module in `docs/modules/`: what it does, where it lives, how it
  talks to the rest, its rules, maintenance and tests. It also covers the rules between all modules, who talks to
  whom, the networks and which container gets which secret.
- `hydra selftest` fails when a service or a portal file has no module page. A new security test checks that
  whatever runs commands shares no network with the services that trust identity headers.
- `hydra backup` now saves every Hydra table of a local ClickHouse: also the inventory, the memory vectors,
  dismissals and the Drain3 log kinds. A static test fails when a new table is not in the backup.
- StackStorm runners have their own network `hydra_st2jobs`, apart from Rundeck, which trusts identity headers
  (`hydra_jobs` and `hydra_st2jobs` are two /29s of the old /28; `hydra update` recreates the networks with a
  short stop when Rundeck or StackStorm was in use).
- Fixed in the docs: the default noise filter (`LOG_MIN_SEVERITY=info` keeps INFO), the portal's ClickHouse rights,
  and the LOGS tab described as a table. New troubleshooting entries: test email, load test, cloud AI.

**Zabbix sync**
- The sync no longer closes incidents on hosts that Hydra's read-only token cannot see (no Read permission on the host
  group): it leaves them open and says so. `hydra loadtest check` warns when Hydra's token cannot see the test
  group.

**Email**
- The installer asks for the SMTP password right after the SMTP user (Gmail: App Password, spaces removed).
- `hydra test email [address]` sends one test email from `keep-api`.

**AI**
- `hydra ai cloud` / `hydra ai local` (**test phase only**): HolmesGPT can use an OpenAI-compatible cloud model
  (e.g. Google Gemini) through the portal's relay. The cloud key stays in the portal, a request brake fits
  free plans (`AI_CLOUD_RPM` / `AI_CLOUD_RPD`, 429 retried), and the page shows CLOUD AI · TEST ONLY.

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
- `hydra selftest`: Hydra's own tests for scripts, configs, docs links, security rules and logic ([docs/testing.md](docs/testing.md)).

### Known limits

| Item | Status |
|---|---|
| HolmesGPT API key is visible inside the Keep workflow definition | open — HolmesGPT is not reachable from a browser, so the risk is small |
| `hydra update` and `hydra paste` run code from GitHub as root | recommendation — enable 2FA on the GitHub account; signed commits later |
| Some containers still run as root (Traefik, Vector, the portal and HolmesGPT do not) | partly done — the rest step by step, with a test on the server |
| Docker images pinned by tag, not by `sha256` digest | recommendation — the offline bundle already checks `sha256` |
| Semantic memory threshold `AI_MEMORY_MIN_SIMILARITY` (0.72) | to be checked on real rated cases |
| Zabbix anomaly trigger recipes ([docs/zabbix-anomaly-triggers.md](docs/zabbix-anomaly-triggers.md)) | to be checked on a live Zabbix |
