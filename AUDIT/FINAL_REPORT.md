# Hydra AIOps 2.0 — Final audit report

| | |
|---|---|
| Repository | `nsimic2022/hydra-aiops`, `main` (audit of `646006e`, fixes on top of it) |
| Date | 2026-12-31 |
| Environment | the build/test workspace only: no running Hydra, no Zabbix, no LLM, no second machine |
| Documents | [01_PROJECT_INVENTORY.md](01_PROJECT_INVENTORY.md) · [02_ARCHITECTURE.md](02_ARCHITECTURE.md) · [03_SECURITY.md](03_SECURITY.md) (register + plan) · [03b_SECURITY_FINDINGS_DETAIL.md](03b_SECURITY_FINDINGS_DETAIL.md) (evidence) · [PROGRESS.md](PROGRESS.md) |

## 1. Overall assessment

**Good design, carefully built; not yet production-ready.** No critical (P0) problem was found. The read-only AI
model holds end to end, there is no SQL injection, secrets are generated and passed correctly, the databases are
isolated, and the edge (Traefik + Authelia) is configured strictly.

All 10 P1 problems found are fixed and tested in this workspace:
- **Fixed:** P3-16, P5-06, P5-07, P3-02 (safe, first round), P5-05, P4-07/P4-08, P1-08, P4-13 (approved), plus
  P4-11 (a P2 bug). P4-07/P4-08 and P4-13 take effect once the admin runs `hydra signing trust` and
  `hydra backup key new` on the server.
- **P1-04/P2-01:** the portal believes identity only with Traefik's proxy header. Superset and a local NetBox sit
  on their own network with Traefik and the portal. HolmesGPT reads NetBox through a GET-only door in Traefik.

Verdict: ready for a **pilot**. Ready for **production** once the live tests in §7 (BLOCKED) have passed on a test
installation: above all Traefik and the new networks (portal, Superset, NetBox through the door), restore on a
second machine and the load test. No P0 or P1 remains open in the code.

## 2. Architecture

The implementation matches the documented architecture. The details are in 02_ARCHITECTURE.md.

- Removed modules (Keep, Zammad, Rundeck, StackStorm) are really gone.
- Every frontend API call has a route.
- Compose validates with every profile.

Four documentation statements were false or out of date. They are corrected in this round:
- the intake restart guarantee;
- the README security table (tools and ports);
- the CLI reference (notify, standby, backup verify);
- the README pictures and the tour GIF.

## 3. Security

Details are in 03_SECURITY.md.

**Strong points:**
- read-only accounts for ClickHouse, Zabbix, NetBox and Kubernetes;
- parameterised SQL;
- 256-bit Docker file secrets;
- `internal: true` database networks;
- no privileged containers and no `docker.sock`;
- client identity headers stripped on every route;
- role checks repeated in the portal;
- CSRF Origin check;
- AI output rendered only as text;
- an air-gapped UI.

**Main open risks:**
- trust in `Remote-*` headers inside the Docker network (P1-04/P2-01);
- the CA private key inside the Traefik container (P1-08);
- unsigned code paths running as root (P4-07 `hydra paste`, P4-08 `hydra update`);
- unencrypted backups and standby copies (P4-13).

## 4. Bugs

| ID | Class | Problem | Status | Test that proves the fix |
|---|---|---|---|---|
| P3-16 | P1 | A control / line-separator character in alert name or host stopped the email | **fixed** (`alert_notify.header_text`) | `test_portal_units.MailHeadersSurviveControlCharacters` (fails before the fix, passes after) |
| P5-06 | P1 | Storm grouping orphaned waiting alerts (503 + FAILED email though analysed) | **fixed** (`group_join` returns the leader's own group; `group_done(led, …)`) | `test_portal_units.AiQueueOrderAndStorms` (2 new cases A and B from the reproduction) |
| P5-07 | P1 | SMTP failure lost the notification | **fixed** (`send_retrying`, `EMAIL_RETRY_MINUTES` 1,5,15; intake too) | `test_portal_units.EmailRetries` |
| P3-02 | P1 | HolmesGPT `connectivity_check` on in full mode | **fixed** (`config/holmes/config.yaml`) | `test_security.HolmesToolsets` (fails before, passes after) |
| P5-05 | P1 | A portal restart lost alerts it had accepted (intake had already forgotten them) | **fixed** (intake keeps the job until `/internal/ask/status` says done; re-hands over on "unknown") | `test_intake.test_a_taken_alert_waits_until_the_portal_finished_it`, `test_portal_units.AcceptedAlertState` (fails before, passes after) |
| P4-07 / P4-08 | P1 / P2 | `hydra paste` and `hydra update` ran unsigned code from git as root | **fixed**: `hydra signing trust` pins a key in `/etc/hydra/allowed_signers`; update = fetch → verify → move; paste verifies and always shows the commands | `test_security.SignedUpdates` (real signed, foreign-key and unsigned commits) |
| P1-04 / P2-01 | P1 | Portal, Superset and NetBox believed `Remote-*` from any container | **fixed**: portal (Traefik's `X-Hydra-Proxy`, secret `proxy_key`); Superset and NetBox on `hydra_web`; HolmesGPT → NetBox through Traefik (GET `/api/` only) | `test_security.OnlyThroughTraefik` (fails before, passes after), `test_security.TraefikProxyKey` |
| P1-08 | P1 | Traefik had the CA private key; the CA could sign any name | **fixed**: Traefik mounts only its certificate and key; new CAs have name constraints for `HYDRA_DOMAIN` | `test_security.CaKeyStaysOut` (mount test fails before the fix) |
| P4-13 | P1 | Backups and standby copies held every secret and the CA key in plain form | **fixed**: encrypted to a recovery key (`hydra backup key new`); checked before encryption; `--key` for verify/restore/promote | `test_standby.EncryptedBackups` (fails before the fix) |
| P4-11 | P2 | Backup rotation before verification | **fixed** (`backup.sh` verifies first) | `test_static.BackupVerify.test_rotation_only_after_a_good_backup` (fails before, passes after) |
| P2-02 | P2 | Traefik headers middleware overwrites the portal's CSP | **fixed** (the portal route has no Traefik CSP); confirm live with `curl -skI https://portal.<domain>/` | `test_security.TraefikProxyKey.test_traefik_keeps_the_portal_csp` |
| P4-12 | P2 | Partial backups/restores reported as success | **fixed**: PARTIAL state; restore via a copy + EXCHANGE; PostgreSQL errors counted | `test_static.BackupVerify` (2 new, fail before) |
| P3-14 | P2 | Raw Zabbix text in the prompt (prompt injection) | **fixed**: ALERT DATA block, data rule, cleaned and limited fields | `test_portal_units.PromptDataFraming`, `test_intake` (fail before) |
| P3-15 | P2 | AI text to chat webhooks could carry data out (images, links) | **fixed**: `chat_safe`, previews off | `test_portal_units.NotifyRules` |
| A-09 | P3 | Stale Keep fake in the golden test | **fixed** | golden re-run PASS |

The other 20 P2 (P4-11 among them, now fixed) and 28 P3 findings are listed with locations and fixes in 03_SECURITY.md.

## 5. Not fixed (and why)

| ID | Why it waits |
|---|---|
| P2/P3 hardening | Holmes non-root/read-only, Vector 8687 auth, 2FA default, digest pinning, split-brain fencing, email digest in storms: planned in 03_SECURITY.md |

## 6. Performance

**NOT TESTED.** This workspace has no Docker daemon with the stack, no Zabbix and no LLM. The 10/100/500/1000-host
scenarios, the syslog flood and parallel AI analyses need a test installation (see PROGRESS.md). No number is
claimed here.

What is known from the code:
- The intake webhook path is bounded: a 256 KiB body, a rate limit of 50/s at Traefik, and a SQLite queue.
- Drain3 state is rebuilt on every run (bounded).
- The AI queue has no length limit (P5-10).

## 7. Tests (run in this workspace on 2026-12-31)

| Test | Result | Note |
|---|---|---|
| `tests/run.sh` static | PASS | after the fixes (code map regenerated) |
| `tests/run.sh` security | PASS | incl. new `HolmesToolsets` |
| `tests/run.sh` logic (portal units) | PASS | incl. new storm, mail-header and retry tests |
| `tests/run.sh` loadtest (unit level) | PASS | generator and report logic only, not a real load |
| `tests/run.sh` intake | PASS | webhook, dedup, repeats, portal away/back/never back, restart survival, purge |
| `tests/run.sh` standby | PASS | two Hydra folders, fake ssh, no Docker |
| `tests/run.sh` tunnel | PASS | |
| `tests/run.sh` ui (node) | PASS | |
| `tests/run.sh` browser (Playwright + axe, 7 themes) | PASS | |
| integration + golden (real ClickHouse binary) | PASS | 10 tests |
| `docker compose config` (default and all profiles) | PASS | on a copy with `.env.example` + `versions.env` + placeholder secrets |
| `shellcheck -x -S warning` (all scripts) | PASS | 0 warnings; style notes only |
| `bandit -r config` | PASS | no high; B608 hits are false positives (see 03b) |
| Zabbix scenarios: normal, duplicate, repeated state, portal down | PASS (simulated) | `test_intake.py` against a fake portal; not against a real Zabbix |
| Zabbix scenarios: real webhook, ACK, recovery, severity change, Zabbix down | BLOCKED | needs a test Zabbix |
| `hydra selftest` | NOT TESTED as a command | the same tests ran through `tests/run.sh`; the CLI needs a server |
| `hydra test links`, `hydra status`, `hydra diag` | BLOCKED | need a running stack |
| Installer: clean, repeated, interrupted, offline | BLOCKED | need a test VM; static installer tests PASS |
| Backup verification (`hydra backup verify`) | PASS (unit) | `test_static.BackupVerify` on built archives |
| Restore on a new machine, RPO/RTO | BLOCKED | need two test machines; no RPO/RTO measured |
| Service restart / full restart recovery | BLOCKED | need a running stack |
| Load / performance (10 → 1000 hosts, syslog flood, parallel AI) | BLOCKED | need a test installation with a GPU or CPU model |
| Live checks: Traefik headers on the wire, CSP, container reachability, real token rights | BLOCKED | need a running stack |

## 8. Docker, databases, AI, backup

- **Docker:** see the service table in 01 §2 and the hardening matrix in 03b. Gaps: Holmes, Vector, Superset,
  NetBox and the databases are not all non-root or read-only; the LLMs have no `mem_limit`; images are pinned by
  tag, not by digest.
- **Databases:** ClickHouse grants are minimal. Vector has INSERT on four tables only; the reader is SELECT with
  `readonly=2 CONST`. PostgreSQL has one role per application. Gaps: no read-volume or concurrency limit for the
  reader (P3-10); one Redis password for three services (P1-14).
- **AI:**
  - Read-only tools only; bash, internet and now connectivity_check are off.
  - Analyses are traceable (tools and model stored).
  - Gaps:
    - raw Zabbix fields in the full prompt without "treat as data" framing (P3-14);
    - AI text sent unfiltered to chat webhooks (P3-15);
    - free-text rating notes reused as trusted examples (P3-17).
- **Backup and DR:**
  - Covered: PostgreSQL (all DBs), ClickHouse tables, volumes, `.env`, `secrets/`, `certs/`, `runtime/`.
  - Each backup is verified, and now before rotation.
  - The standby copy is SSH forced-command only.
  - Gaps: no encryption (P4-13); partial dumps report success (P4-12); a live SQLite file is copied with tar (P4-14).

## 9. Documentation

Corrected in this round: `docs/modules/intake.md` (restart gap), `README.md` (security table, INTEGRATIONS,
standby, notifications), `docs/reference.md` (notify, standby, backup verify, aliases), `docs/configuration.md`
(`EMAIL_RETRY_MINUTES`), the tour GIF and pictures, the golden-test docstrings.

Still open: a deprecation note for the legacy `keep-api` webhook route (A-06), and cutting a version for the
"Unreleased" block (A-10).

## 10. Recommended next steps

1. On the server: `sudo hydra update`, `sudo hydra signing trust`, `sudo hydra backup key new` (and move the
   private key off the server). Check that the portal, Superset and NetBox open, and that AI analyses still show
   NetBox facts.
2. Run the BLOCKED tests of §7 on a test installation: restart drills, Zabbix scenarios, restore on a second
   machine (measure RPO/RTO), and the 10 → 1000-host load test.
3. Live checks: `curl -skI` for the CSP, the container reachability matrix, the real token rights.
4. Work through the P2 hardening in 03_SECURITY.md, then cut 2.1.0 with a signed tag.
