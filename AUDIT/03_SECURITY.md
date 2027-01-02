# 03 — Security audit: issue register and fix plan

Source: the detailed findings in [03b_SECURITY_FINDINGS_DETAIL.md](03b_SECURITY_FINDINGS_DETAIL.md) (100 entries,
each with `file:line`, evidence and fix), produced by a read-only review of `646006e` in four parts, then
cross-checked against the code. No secret value appears in either file.

Classification: **P0** critical · **P1** high · **P2** medium · **P3** low. No P0 was found.

Two medium findings are raised to P1 here: P3-16 and P5-07. Both silently drop notifications, and getting the alert
to the responsible people is Hydra's core purpose. P1-04 and P2-01 are one problem, seen from two phases.

## What holds (verified)

- **AI is read-only end to end:**
  - ClickHouse `hydra_ro`: SELECT only, `readonly=2 CONST`, no url/file/remote grants (`config/clickhouse/init_schema.sql:408-455`).
  - Zabbix: a role of type User with `*.get` only, and `hydra test zabbix` proves that a write is rejected (`hydra:737-745`).
  - NetBox: GET only, and a token with writes disabled.
  - Kubernetes: the `view` role.
  - HolmesGPT tools: `bash` and `internet` off (`config/holmes/config.yaml:23-40`).
  - No AI answer triggers any action: the portal only stores, shows and sends text.
- **No SQL injection:** user input reaches ClickHouse only as `{name:Type}` parameters. All 23 bandit B608 hits are constants or validated IDs.
- **Secrets:**
  - `openssl rand -hex 32` (256 bit).
  - Passed only as Docker file secrets, never in `environment:`.
  - `.env` 600, `secrets/` 700.
  - Nothing in 70 commits of git history.
- **Isolation:**
  - PostgreSQL and Redis only on `hydra_internal`; ClickHouse and LLMs only on `hydra_data` (both `internal: true`).
  - No privileged container, no `docker.sock`, `no-new-privileges` everywhere.
- **Edge:**
  - TLS 1.2+ with modern ciphers, HSTS.
  - `Remote-*` stripped on every Traefik router.
  - Authelia denies by default.
  - `/internal/*` blocked at Authelia and keyed in the portal (constant-time compare).
  - Zabbix webhook: IP allowlist, key, 50/s rate limit, 256 KiB body cap.
- **Portal:**
  - Every admin route re-checks the role in code.
  - Origin check against CSRF.
  - Body limits, no path traversal.
  - AI output rendered as text (no `{@html}` with server data).
  - Email is plain text; the CSV export is formula-safe.
- **Air-gap:** the UI loads nothing external. Telemetry is off in all containers, except LiteLLM's model price list fetch in HolmesGPT (P2-18, low).

## P1 — high

| ID | Problem | Location | Reproduction | Consequence | Proposed fix | Test that proves the fix | Plan |
|---|---|---|---|---|---|---|---|
| P1-04 / P2-01 | Portal, NetBox and Superset trust `Remote-User`/`Remote-Groups` from any container that reaches them, not only from Traefik | `config/portal/core.py:171-183`, `config/portal/server.py:60`, `docker-compose.yml:105-115`, `config/superset/superset_config.py:75-77` | From any container on `hydra_edge`: `curl -H 'Remote-User: x' -H 'Remote-Groups: Hydra-SuperAdmins' -H 'Origin: https://portal.<domain>' http://portal:8080/api/users` (confirm live) | A compromised container, or a NetBox webhook with custom headers, becomes portal super admin and can create a persistent account in `users.yml` | Traefik adds a secret header (Docker secret) on portal routes; the portal rejects requests without it (constant-time). A separate network for Traefik ↔ portal. Same for NetBox/Superset with `REMOTE_AUTH` trusted proxies | Unit: request without the proxy secret → 403 on every route; live: the reachability matrix in `hydra selftest` | **fixed** (approved): portal — `X-Hydra-Proxy`; Superset and a local NetBox — network `hydra_web` (Traefik and portal only); HolmesGPT reads NetBox through Traefik's internal `netbox-api` door (GET `/api/` only, identity headers removed). Tests `OnlyThroughTraefik`, `TraefikProxyKey`. Live Traefik behaviour NOT TESTED |
| P1-08 | Traefik mounts the whole `certs/`, including the private key of the internal root CA (10 years, no name constraints, trusted by GPO) | `docker-compose.yml:199`, `install.sh:1663-1667` | `docker compose exec traefik ls /certs/ca` | A Traefik compromise can mint trusted certificates for any domain on the engineers' PCs | Mount only the server certificate and key. Keep the CA key outside the Hydra tree (or offline). Add `nameConstraints` to new CAs | Static: compose mounts no `ca/` path; install test: the CA has nameConstraints | **fixed** (approved): `test_security.CaKeyStaysOut` (a certificate for another site fails with "permitted subtree violation"). Existing CAs keep working without constraints until replaced (install.md §4) |
| P3-02 | HolmesGPT `connectivity_check` (tcp_check) is on in full mode: DNS lookups and TCP connects to any host the model chooses | `config/holmes/config.yaml:23-40`, `config/holmes/holmes-entrypoint.sh:146-148` | Upstream default in HolmesGPT 0.49.0 (wheel inspected); a prompt can make the model call it | A data exfiltration channel (DNS/TCP) for prompt injection; contradicts README | `connectivity_check: enabled: false` in config.yaml | Static test: every toolset that can reach the network is listed as disabled | **fixed** (see FINAL_REPORT §4) |
| P4-07 | `hydra paste` runs `paste/cmd.sh` from GitHub `origin/main` as root after one y/N, no signature | `hydra:892-933` | Anyone who can push to `main` (or the GitHub account) runs code as root on the server | Full server compromise through the repository | Verify a signed commit/tag (`git verify-commit` with a pinned key) before running; show the whole script before the question | Static: `cmd_paste` calls `git verify-commit`; unit: an unsigned commit is refused | **fixed** (approved, SSH key): `hydra signing trust`, `test_security.SignedUpdates` |
| P4-13 | Backups and standby copies are not encrypted and contain every secret plus the CA key | `backup.sh:96-99`, `standby.sh:76-89`, `standby.sh:182-183` | `tar -tzf hydra-backup-*.tar.gz` shows `secrets/`, `certs/ca/` | A copied backup = all passwords + the CA | Encrypt with `age` to a recovery public key; the private key stays off the server. Leave the CA key out of the backup | Static + unit: an archive has no plaintext secrets; verify decrypts with a test key | **fixed** (approved): gpg to a recovery key (`hydra backup key`), `test_standby.EncryptedBackups` (fails before). Off until the admin makes the key |
| P5-05 | After the portal answers 202 the analysis and its email live only in portal memory; intake already deleted the job | `config/portal/http_app.py:686-702`, `config/intake/intake.py:213,241` | Send an alert, restart the portal while it waits in the queue: no report, no email, no FAILED email | Alerts are lost without any notification | Intake keeps the job until the portal reports "finished" (portal callback to intake, or intake polls `/internal/ai`); after N minutes without "finished" intake sends the FAILED email | Intake test with a fake portal that accepts and then "dies" → FAILED email | **fixed** (approved): `test_intake.test_a_taken_alert_waits_until_the_portal_finished_it`, `test_portal_units.AcceptedAlertState` |
| P5-06 | Storm grouping orphans waiting alerts when the leading analysis runs longer than `AI_GROUP_SECONDS` or the leader repeats | `config/portal/holmes.py:209-237` | `/tmp/audit/repro/storm.py`: both waiting alerts get 503 although the leading analysis succeeded | "AI analysis FAILED" emails for alerts that were analysed | Never replace a group that still has waiters; `group_done` finishes the group object it started (returned by `group_join`) | Unit test (no clearing of `_GROUPS`): a long leader and a repeated leader → waiters get the answer | **fixed** (see FINAL_REPORT §4) |
| P3-16 | `\r`, `\x0b`, `\x85`, U+2029 in alert name or host make `EmailMessage` raise `ValueError` | `config/portal/alert_notify.py:164` | `EmailMessage()["Subject"] = "a\rb"` → ValueError (run) | The email is not sent; only a log line | Replace every control and line-separator character in headers | Unit: every such character in the alert name → email built and "sent" | **fixed** (see FINAL_REPORT §4) |
| P5-07 | SMTP failure loses the notification (no retry) | `config/portal/alert_notify.py:155-158,195-203`, `config/intake/intake.py:186-193` | SMTP down at send time → one log line, no email ever | Lost notifications during a mail outage | Retry with backoff (1, 5, 15 min) in the background, every attempt in the delivery log | Unit: SMTP fails twice then works → one email, three log lines | **fixed** (in-memory retry); a disk queue later with P5-05 |

## P2 and P3

"Plan" column: **fix now** = safe, verified, one logical change; **needs approval** = changes deployment,
contracts or key management; **later** = low value now or needs a live system.

### P2 — medium

| ID | Status | Problem | Location | Proposed fix | Plan |
|---|---|---|---|---|---|
| P1-05 | [RIZIK] | Vector HTTP log input 8687 has no authentication and accepts every sender by default | `config/vector/vector.toml:65-70`, `.env.example:140-141`, `config/vector/vector-entrypoint.sh:75-79`, `config/vector/vector-entrypoint.sh:65-68` | Make `LOG_SOURCE_CIDRS` mandatory in install.sh (no "empty = everyone"). Add `auth.username/password` (or a header token) to `http_logs`, as is already done for 8688/8689, or drop 8687 unless an app n | needs approval |
| P1-07 | [RIZIK] | HolmesGPT (LLM agent) runs as root with a writable root filesystem; secrets are exported into its process environment | `docker-compose.yml:423-431`, `config/holmes/holmes-entrypoint.sh:42-47`, `config/holmes/holmes-entrypoint.sh:62-63`, `config/holmes/holmes-entrypoint.sh:91`, ` | Add `read_only: true` (tmpfs `/tmp` already exists), `user: "65534:65534"` or the image's non-root UID, and `pids_limit`. Pass secrets to toolsets as file paths where HolmesGPT supports it. Check that | needs approval |
| P1-10 | [RIZIK] | Portal has write access to Authelia's `users.yml` (auth database), and the file is world-readable on the host with weak  | `docker-compose.yml:352-354`, `docker-compose.yml:254`, `install.sh:1707,1740-1741`, `config/portal/users.py:31` | Set `chmod 600` on users.yml and `chmod 700` on `runtime/authelia/` (owner 65534 can still write; Authelia runs as root and can still read). Move to argon2id hashes (Authelia's default; hashlib has no | later |
| P1-14 | [RIZIK] | One Redis password shared by Authelia, NetBox and Superset (no ACL isolation) | `docker-compose.yml:120-123`, `docker-compose.yml:158`, `docker-compose.yml:241,248`, `docker-compose.yml:847`, `config/authelia/configuration.yml:133-136` | Use Redis 6+ ACLs: one user per app with `~` key patterns, or `SELECT` limited by separate instances. Simplest: run a separate Redis container for Authelia sessions with its own secret, on its own int | needs approval |
| P1-18 | [RIZIK] | Local LLM services have no `mem_limit` | `docker-compose.yml:43-71` (x-ollama anchor, used by `ollama` `:789` and `ollama-cpu` `:800`), `docker-compose.yml:748-787` (vllm, `shm_size: 16gb`) | Add `mem_limit: ${MEM_OLLAMA:-16g}` and `${MEM_VLLM:-32g}` (with a value install.sh derives from host RAM), plus `memswap_limit` equal to the limit. | later |
| P1-23 | [RIZIK] | (cross-phase, for Phase 4) `hydra paste` runs a script from `origin/main` as root with no signature check | `hydra:892-928`, `paste/cmd.sh` (tracked in git) | Require signed commits (`git verify-commit FETCH_HEAD`) before running the script, always show the full script before the prompt, or remove the feature on production servers. | later |
| P2-02 | [GREŠKA] | Traefik `security-headers` overwrites the portal's strict CSP (effective CSP = only frame-ancestors) | `config/traefik/dynamic.yml:120` (and comment at `:109-111`); portal CSP at `config/portal/http_app.py:143-148` | Remove `contentSecurityPolicy` from the shared `security-headers` middleware. Use a separate middleware per router only where the backend sets no CSP (e.g. NetBox), or copy the full portal CSP into a  | **fixed** (static): portal route uses `security-headers-portal` without CSP (`test_traefik_keeps_the_portal_csp`); confirm live with `curl -skI` |
| P2-13 | [RIZIK] | Unauthenticated HTTP log ingestion on :8687, open to everyone by default | `config/vector/vector.toml:64-67`; `config/vector/vector-entrypoint.sh:47-53`; `.env.example:141`; `docker-compose.yml:594-599` | have install.sh require a non-empty `LOG_SOURCE_CIDRS` (or warn loudly in `hydra diag`). Add `auth` (basic/bearer) or TLS to the `http_server` source for :8687. Bind `source_ip` to the stored host, or | needs approval |
| P2-15 | [RIZIK] | Two-factor authentication off by default, including for super admins | `config/authelia/configuration.yml:97`; `docker-compose.yml:230` `HYDRA_2FA: ${HYDRA_2FA:-off}`; `.env.example:92`; `install.sh:1228` | default `HYDRA_2FA=admin`. The TOTP notifier already works offline (filesystem notifier). | needs approval |
| P3-04 | [RIZIK] | The Holmes container is not read-only, has no non-root user, and has unrestricted egress | `docker-compose.yml:423-498` (`cap_drop` at `:429`, `networks` at `:496-498`); compare portal/intake | add `read_only: true` (`/tmp` is already tmpfs) and `user: "65534:65534"` (or the image's non-root UID; check | needs approval |
| P3-14 | [RIZIK] | Prompt injection: raw Zabbix fields go into the full alert question with no delimiters, no "treat as data" rule and no l | `config/intake/alert_question.txt:7-16`, `config/intake/intake.py:112-132`; compare | 1. Apply `_clean()` (single line, cut to about 300 characters) to name, host, ip, trigger and environment in the full | **fixed**: ALERT DATA block + data rule, cleaned fields (`PromptDataFraming`, intake test) |
| P3-15 | [RIZIK] | AI output is forwarded unchanged to chat webhooks, where markdown links and images can carry data out | `config/portal/notify.py:210-226`, `config/portal/alert_notify.py:206-208` | before sending to webhooks and email, remove markdown images and neutralise URLs that are not on an allowlist | **fixed**: `notify.chat_safe`, previews off (`NotifyRules`) |
| P3-22 | [RIZIK] | Security claims about the AI that no automated test covers | `tests/test_security.py:214-218`, `tests/test_portal_units.py:948-961` | add a static test that every upstream built-in toolset with `enabled=True` (`bash`, `internet`, | later |
| P4-08 | [RIZIK] | `hydra update` trusts the git remote and accepts a rewritten history on its own | `install.sh:2512-2524` (pull, then `reset --hard FETCH_HEAD` when the history is unrelated), `install.sh:2529` (exec of the new `install.sh` as root) | update only to signed tags (`git verify-tag`). On a history rewrite, stop and ask for explicit confirmation, showing the new commit and its signer. Mitigations already in place: the dirty-tree abort ( | **fixed** (signed updates, with P4-07) |
| P4-11 | [GREŠKA] | Backup rotation runs BEFORE the new backup is verified, so failing backups can push out every good one | `backup.sh:149-164` | verify `${out}.tmp` first, and rename and rotate only when it passes. Rename a failed archive to `failed-…tar.gz` (outside the rotation pattern), or delete it. Send an email to `MAIL_TO` when the nigh | **fixed** |
| P4-12 | [RIZIK] | Partial backups and restores are reported as success | `backup.sh:131-136` (a ClickHouse table that fails is only "skipped"), `backup.sh:208` (verify counts tables but does not compare them with `CH_TABLES`), `backu | make the backup fail (or report state `partial`) when a table in `CH_TABLES` is missing, and have `do_verify` check that every expected table file exists. Restore ClickHouse into `hydra.${t}_restore`  | **fixed**: PARTIAL state, verify checks every table, restore via EXCHANGE, PostgreSQL errors counted (`BackupVerify`) |
| P4-17 | [RIZIK] | Standby trusts the primary's SSH host key on first use | `standby.sh:138-141`, `standby.sh:151` | make the operator pass the fingerprint (`hydra standby setup <primary> SHA256:…`) and compare it before pinning, or print it and require a typed confirmation. | later |
| P4-18 | [RIZIK] | Split brain: the promote check is one TCP connect, there is no fencing, and the old primary restarts by itself | `standby.sh:60`, `standby.sh:196-199`, `standby.sh:203`; `docker-compose.yml:37,44` (`restart: unless-stopped`) | add a fencing marker. On promote, write a "promoted at T by X" record to a shared place (Zabbix macro or tag, the external ClickHouse, or DNS TXT). Make `hydra start` and the portal refuse to send ema | needs approval |
| P5-08 | [RIZIK] | No email rate limiting or digest in a storm | `config/portal/http_app.py:700` (one `finish` per alert, grouped members included); `config/intake/intake.py:218-220` (one FAILED email per job when the portal  | one email per storm group ("N hosts: …") and a per-minute send budget with a digest for the overflow. | later |
| P5-09 | [RIZIK] | LLM hang/timeout: no circuit breaker, so emails can be delayed up to ~75 min | `config/portal/ai_queue.py:38-50,195-203` (an analysis is stopped only after `AI_MAX_RUN_MINUTES` = 30), `config/portal/holmes.py:131,286-293` (a queued alert g | add a circuit breaker. After N consecutive failures or timeouts, or when `model_health()` fails, answer new alerts at once with the plain email and re-check the model every minute. Better still, alway | later |

### P3 — low

| ID | Status | Problem | Location | Proposed fix | Plan |
|---|---|---|---|---|---|
| P1-03 | [RIZIK] | Published host ports: Traefik 80/443, Vector 514/8687, and llm-tunnel 2222, all bound to 0.0.0.0 | `docker-compose.yml:193-195`, `docker-compose.yml:594-599`, `docker-compose.yml:697-699` | This matches the expected set (Traefik plus Vector). Port 80 only redirects (`config/traefik/traefik.yml:33-40`), and 2222 exists only with the opt-in `llmtunnel` profile. Docker-published ports bypas | later |
| P1-06 | [RIZIK] | Mixed-trust containers on all three networks (Superset bridges edge, internal and data) | `docker-compose.yml:163-166`, `docker-compose.yml:363-365`, `docker-compose.yml:496-498`, `docker-compose.yml:617-619` | This is needed functionally: Superset needs PG/Redis and the local ClickHouse. But Superset (user SQL Lab, large attack surface) can also reach the local LLM and every edge service. Consider `hydra_da | later |
| P1-11 | [RIZIK] | Docker secret files are 0644 (protected only by the 0700 `secrets/` directory) | `install.sh:414-423`, `install.sh:921-922`, `install.sh:2255`, `docker-compose.yml:916-919` | Set group ownership per consumer (e.g. `chgrp 70 pg_*` for postgres, `chgrp 65534` for portal and intake secrets) and use `chmod 640`. Keep the 700 directory check. Phase 4 should verify that backup a | later |
| P1-17 | [RIZIK] | Remaining services without `cap_drop`, without `read_only`, or running as root | `docker-compose.yml:211-260` (authelia), `docker-compose.yml:81-135` (netbox, `user: "netbox:root"`), `docker-compose.yml:138-166` (superset), `docker-compose.y | Add `cap_drop: [ALL]` everywhere, then add back only what is needed: postgres/redis need `CHOWN, SETUID, SETGID, DAC_OVERRIDE, FOWNER` for the entrypoint's privilege drop; Authelia and Superset need n | later |
| P1-19 | [RIZIK] | Images pinned by tag, not digest; several tags float | `versions.env:13` (`python:3.13-alpine`), `versions.env:29` (`postgres:16-alpine`), `versions.env:32` (`redis:7.2-alpine`), `versions.env:38` (`clickhouse-serve | Pin as `image:tag@sha256:<digest>` in `versions.env`. Record `RepoDigests` in the bundle manifest and compare them on import. Optionally verify signatures (cosign/Docker Content Trust) while online. | later |
| P1-24 | [RIZIK] | Missing healthcheck on llm-tunnel | `docker-compose.yml:681-701` | Add a TCP healthcheck (the chisel image is scratch-based, so use `chisel client --help`-style probes, or monitor from holmes/portal `checks.py`). Authelia has no compose healthcheck, but the image's b | next round (small) |
| P2-03 | [RIZIK] | forwardAuth `trustForwardHeader: true` | `config/traefik/dynamic.yml:101`; entrypoint `config/traefik/traefik.yml:42-54` (no `forwardedHeaders`) | Set `trustForwardHeader: false` (Traefik then always sends its own values). Document that `forwardedHeaders.trustedIPs` must never be set on `websecure`. | later |
| P2-10 | [RIZIK] | Single shared `holmes_api_key` for every internal trust boundary | `config/portal/http_app.py:552-558, 797-803, 830-837`; `config/holmes/holmes-entrypoint.sh:47, 54-56`; `docker-compose.yml` secrets of portal/intake/holmes | separate keys per caller (`intake_portal_key`, `holmes_relay_key`, `cli_key`), each accepted only on its own routes. | later |
| P2-16 | [RIZIK] | Local account password storage and policy | `config/portal/users.py:31` (`rounds: int = 5000`), `:259` (`len(new) < 10`), `:153` (non-atomic write), `:255-270` (old-password check without throttling) | raise the rounds (e.g. `rounds=656000`, which Authelia sha2crypt supports), or write argon2id hashes with a vendored/stdlib-compatible implementation. Add a per-user attempt counter. Write to a temp f | later |
| P3-03 | [RIZIK] | `ENABLED_BY_DEFAULT_TOOLSETS` does nothing in HolmesGPT 0.49 and gives false assurance | `docker-compose.yml:457-459` | fix the comment or remove the variable. Make `config.yaml` the single place that decides this, with an | next round (small) |
| P3-05 | [RIZIK] | Kubernetes tools are offered even when `K8S_ENABLED=false` | `config/holmes/config.yaml:36-40`, `config/holmes/holmes-entrypoint.sh:102-108` | when K8s is off, have the entrypoint write `kubernetes/core` and `kubernetes/logs` as `enabled: false` into | later |
| P3-06 | [RIZIK] | Kubernetes RBAC is documented as `view`, but nothing checks it and the token never expires | `docs/install.md:309-343`, `install.sh:1317-1320` | in `hydra test` / selftest, run `kubectl auth can-i --list` with the kubeconfig and fail on any verb other than | later |
| P3-07 | [RIZIK] | Zabbix read-only depends only on the Zabbix role; Hydra does not filter API methods | `config/holmes/custom_toolsets.yaml:23-43`, `:51` (the instruction is text only); mitigations at | run the `hostgroup.create` probe in `hydra selftest` / `diag.sh` and in the periodic portal health checks, and | later |
| P3-08 | [RIZIK] | NetBox: GET only on `/api/*` and a token with writes disabled, but no automated write-probe | `config/holmes/custom_toolsets.yaml:76-95`, `install.sh:3031-3048`, `install.sh:2968-2990` | in `hydra test` / healthcheck, send `POST {NETBOX_URL}/api/dcim/sites/` with an empty body and expect 403 | later |
| P3-10 | [RIZIK] | ClickHouse reader: no limits on read volume or concurrency, memory cap above the container limit, `system.*` access not  | `config/clickhouse/init_schema.sql:412-418`, `config/clickhouse/local-server.xml:5-21`, | add the settings below to `hydra_readonly_profile`, and add to `local-server.xml` (and the external-server | later |
| P3-13 | [RIZIK] | Bash scripts put operator `.env` values into SQL without checking them | `diag.sh:81-85`, `diag.sh:427-429`, `install.sh:1794` | validate before use, e.g. `[[ $silent_min =~ ^[0-9]+$ ]]` and `[[ $TZV =~ ^[A-Za-z0-9_/+-]+$ ]]`. In | later |
| P3-17 | [RIZIK] | Memory poisoning: earlier AI conclusions and any user's free-text rating note come back as trusted "engineer" hints | `config/portal/memory.py:259-279`, `config/portal/http_app.py:855-880`, `config/portal/http_app.py:627-630` | collapse newlines and control characters in `comment` before putting it in the prompt. Label it as | later |
| P3-20 | [RIZIK] | The test-phase cloud AI relay sends prompts and tool data out of the data center | `config/portal/llm_relay.py:1-14`, `config/holmes/holmes-entrypoint.sh:52-59` | refuse `AI_CLOUD=on` when `HYDRA_ROLE` is primary or standby, or when a production marker is set. Show a | later |
| P4-04 | [RIZIK] | Some API tokens and passwords are passed as command-line arguments (seen in `ps` / `/proc/*/cmdline`) | `hydra:641` (Zabbix token), `install.sh:1853` (LLM API key), `install.sh:2934` (Zabbix token), `install.sh:2976` (NetBox token), `install.sh:1773-1775` (ClickHo | use the same pattern as `hydra:425`, `curl -K - <<< "header = \"Authorization: Bearer …\""`, everywhere. Render `clickhouse_init.sql` with a small `python3 -I` that reads the secrets from files, or us | later |
| P4-06 | [RIZIK] | `runtime/authelia/users.yml` (password hashes) can be read by every local user | `install.sh:1741` (file 0644), `install.sh:2647` (`mkdir -p "${RUNTIME_DIR}"` with root umask 022 → 0755) | `chmod 0750 runtime/authelia` (group 65534 or root) and `chmod 0640` the file. Authelia and the portal run as 65534, so they keep access. Any local user can otherwise copy the sha512-crypt hashes and  | later |
| P4-14 | [RIZIK] | Live SQLite (WAL) of hydra-intake is copied with plain `tar` | `backup.sh:97-99` (`runtime/` includes `runtime/intake/intake.db`, `-wal`, `-shm`); `config/intake/intake.py:67-69` | before the tar, run `docker compose exec intake python -c "import sqlite3;sqlite3.connect('/data/intake.db').execute(\"VACUUM INTO '/data/intake.backup.db'\")"` and archive that file, or exclude `runt | later |
| P4-19 | [RIZIK] | Secrets printed to the terminal | `hydra:501-507` (`hydra tunnel client` prints the script that holds the tunnel password; there is a warning) | make `--save` (a 0600 file, `hydra:488-498`) the default and print only on `--print`. Everything else prints only the *command* to read a secret (`hydra:478`, `diag.sh:281`). `ask_password` hides inpu | later |
| P4-20 | [RIZIK] | SMTP "None" together with an SMTP user sends the password in clear text | `install.sh:1167-1173`, `config/portal/alert_notify.py:168-174` | refuse `login()` when `enc` is not TLS/SSL, and refuse the "None" + user combination in the installer. | later |
| P5-03 | [RIZIK] | hydra-intake HTTP server: unbounded threads, no socket timeout | `config/intake/intake.py:271-273`, `:354` | set `Handler.timeout = 15`, limit concurrency (a `BoundedSemaphore`, or `request_queue_size`), and bind to the edge interface only. | later |
| P5-04 | [RIZIK] | SQLite `synchronous=NORMAL`: an alert acknowledged with 202 can be lost on power failure | `config/intake/intake.py:69`, `:156-169` | `PRAGMA synchronous=FULL`. At webhook volumes (≤50/s) the cost does not matter, and Zabbix stops retrying once it gets 202. The Zabbix sync (`zabbix_sync.py:185-245`) would bring back a lost *open* pr | later |
| P5-10 | [RIZIK] | The portal AI queue has no length limit | `config/portal/ai_queue.py:81-108` (heap without a limit), `config/portal/http_app.py:688,701` (2 threads per alert), `ai_queue.py:34` (`ASK_MAX_BODY` 2 MiB) | cap waiting alerts (for example 300). Above the cap, send the plain email at once and record the state `skipped (queue full)`. Grouping (P5-06, once fixed) and per-host dedup reduce the load in practi | later |
| P5-13 | [RIZIK] | Drain3 cost and cardinality with about 1200 noisy hosts | `config/portal/log_anomaly.py:254-259` (one `_KNOWN_SQL` round-trip and up to 5000 `add_log_message` calls per host with a "new" candidate, in the portal proces | run detection in a separate process or container with a time budget. Fetch the known patterns for all candidate hosts in one query. Record `stats["truncated"]` when 3000 is reached. Normalise UUIDs an | later |
| P5-14 | [RIZIK] | The load test does not exercise a real burst or failure modes | `loadtest/loadtest.py:35-41` (defaults 30 new problems/min, cap 120; 150 open at peak; 40 logs/s), `.env` `LOADTEST_AI_PER_KIND=3`, `LOADTEST_AI_MAX=60` (`insta | add a "burst" scenario (for example 1200 problems in 60 s with one alert name, plus 50 distinct names) and chaos steps: `docker restart portal` mid-storm, SMTP down, the LLM hanging (a fake slow model | later |

## Verified [OK] items (41)

- P1-01 Databases are only on `internal: true` networks
- P1-02 No privileged containers, no docker.sock, no host namespaces
- P1-09 TLS and Traefik edge configuration
- P1-12 Secret generation entropy and handling
- P1-13 No secret is passed through compose `environment:`; Authelia secrets use `*_FILE`
- P1-15 PostgreSQL per-app isolation
- P1-16 ClickHouse accounts: least privilege
- P1-20 No hardcoded secrets in the repository; `.gitignore` coverage
- P1-21 Authelia session and policy configuration
- P1-22 Container entrypoints pass shellcheck
- P2-04 Identity-header stripping on every router
- P2-05 Portal route → auth matrix (server-side re-checks)
- P2-06 CSRF protection on state-changing POSTs
- P2-07 Request body limits and slow clients
- P2-08 Path traversal in file-serving and file-writing routes
- P2-09 hydra-intake webhook authentication
- P2-11 TLS configuration
- P2-12 Other security headers
- P2-14 Authelia session, cookie and brute-force settings
- P2-17 Air-gap: UI source and built assets
- P2-18 Air-gap: phone-home / telemetry of other containers
- P2-19 Error messages and information leakage
- P3-01 Shell, internet, Robusta and Prometheus toolsets are explicitly disabled
- P3-09 ClickHouse account `hydra_ro`: SELECT only, readonly locked, no table functions
- P3-11 Portal SQL: user input goes only through ClickHouse query parameters; every f-string interpolation is a constant or vali
- P3-12 intake SQLite: all values bound with placeholders
- P3-18 AI output in the UI is shown as text, never as HTML, under a strict CSP
- P3-19 Chat history from the browser goes to Holmes, but Holmes always replaces the system prompt
- P3-21 No eval, exec, pickle, unsafe YAML or `shell=True` in the Python code; bandit triage
- P4-01 Shellcheck clean, strict mode in every script that changes state
- P4-02 No eval, no curl|sh, guarded rm -rf, temp dirs cleaned
- P4-03 ClickHouse / AI-cloud credentials kept out of the process list
- P4-05 Secret generation: 32 random bytes, never regenerated; `.env` has no secrets
- P4-09 Idempotency of option 1 and `hydra update`
- P4-10 `retire_*` delete only items provably owned by Hydra, after archiving them
- P4-15 Backup file handling and permissions
- P4-16 Standby: SSH forced command, sudo rule, key handling, locks
- P5-01 Redis is not an alert queue
- P5-02 hydra-intake: key check, size limit, durable store before 202, dedup, retry, give-up
- P5-11 Priority, per-host single-flight, dedup window
- P5-12 Drain3 / unusual logs: memory is bounded and nothing persists
