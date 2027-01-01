# Hydra AIOps — troubleshooting

This document collects the problems that come up most often during installation and daily
operation, with exact steps to fix them. In the examples the values are replaced by
placeholders:

| Placeholder | What it is |
|---|---|
| `<HYDRA-SERVER-IP>` | IP address of the Hydra server (e.g. from `ip -4 addr show`) |
| `hydra.example.lan` | base domain chosen during installation (`HYDRA_DOMAIN` in `.env`) |
| `<user>` | your Linux user on the Hydra server |
| `/opt/hydra` | folder the repository was cloned into |

Always first: **`hydra diag`**, full diagnostics in one command:

| Command | What it does |
|---|---|
| `hydra diag` | all checks + a log flow test (sends 60 test logs to port 514) |
| `hydra diag quick` | all checks, without sending test logs |
| `hydra diag logs` | only the log flow: syslog → Vector → ClickHouse → portal |
| `hydra test` | one log with a random code: shows it from the database and asks HolmesGPT to find it (proof that everything is real) |

It checks, in order: the system (disk, memory, version, Docker networks, permissions of
`secrets/`, unencrypted links), all containers (and restarts / memory kills), web tools through
Traefik (no DNS needed), sign-in (AD or local admin), Superset (500 errors),
hydra-intake and Zabbix, NetBox, HolmesGPT and the LLM, ClickHouse (accounts, tables, schema), the log
flow, what the portal sees, and errors in the logs of all containers in the last 15 minutes.
Each problem comes with a suggestion of what to run. It changes nothing and prints no
passwords. The report is saved in `diag/diag-<date>-<time>.txt`.

Other `hydra` commands for a quick check (they work from any folder):

| Command | What it does |
|---|---|
| `hydra test links` | **every link between tools** with a real call (HolmesGPT → Zabbix/NetBox through its tool, hydra-intake → the portal's AI queue, webhook route, portal, Vector, LLM, SMTP); `--ai`: does the AI answer correctly |
| `hydra test zabbix` | Zabbix: URL, token, visible hosts, whether the token is really read-only |
| `hydra errors [service]` | errors only (30 min), with the whole last Python traceback |
| `hydra paste` | runs commands prepared on git (shows a description and asks first) |
| `hydra status` | option 3: links to other systems (LLM tool calling, Zabbix token, AD, SMTP) |

If the server console has no copy/paste, connect over SSH from a machine that has it
(`ssh <user>@<HYDRA-SERVER-IP>`) and paste the commands there, or use `hydra paste`.

---

## Contents

**Installation**

1. ["Image missing from the bundle"](#1-image-missing-from-the-bundle)
2. [I cannot continue because I do not have Zabbix / an AI server / AD yet](#2-i-cannot-continue-because-i-do-not-have-zabbix--an-ai-server--ad-yet)
3. [The screen shows ♦ or strange characters](#3-the-screen-shows--or-strange-characters)
4. ["Start failed" — a container does not run](#4-start-failed--a-container-does-not-run)
5. [Authelia keeps restarting](#5-authelia-keeps-restarting)
6. [NetBox "unhealthy" / netbox-worker does not start](#6-netbox-unhealthy--netbox-worker-does-not-start)
7. [Option 3 reports an error for `superset-init`](#7-option-3-reports-an-error-for-superset-init)

**Access and sign-in**

8. [How to open Hydra when the server has no GUI](#8-how-to-open-hydra-when-the-server-has-no-gui)
9. [I have no domain / DNS](#9-i-have-no-domain--dns)
10. [The browser warns about the certificate](#10-the-browser-warns-about-the-certificate)
11. [What to type on the sign-in screen](#11-what-to-type-on-the-sign-in-screen)
12. [`sudo: a terminal is required to read the password`](#12-sudo-a-terminal-is-required-to-read-the-password)
13. [The password is right, but sign-in fails](#13-the-password-is-right-but-sign-in-fails)
14. [How to set a shorter password](#14-how-to-set-a-shorter-password)

**Tools**

15. [Rundeck, StackStorm and Zammad are gone after an update](#15-rundeck-stackstorm-and-zammad-are-gone-after-an-update)
16. [Superset: error 500](#16-superset-error-500)
17. [hydra-intake: alerts do not arrive in INCIDENTS](#17-hydra-intake-alerts-do-not-arrive-in-incidents)
18. [HolmesGPT, LLM, Vector, ClickHouse do not open a web page](#18-holmesgpt-llm-vector-clickhouse-do-not-open-a-web-page)
19. [Portal changes are not visible](#19-portal-changes-are-not-visible)

**General**

20. [How to read a log and find the real error](#20-how-to-read-a-log-and-find-the-real-error)
21. [Getting fixes (git pull) and applying them](#21-getting-fixes-git-pull-and-applying-them)
22. [hydra-intake: alerts wait / "AI analysis FAILED" from intake](#22-hydra-intake-alerts-wait--ai-analysis-failed-from-intake)
23. [Hosts in 172.17–172.31 are unreachable from Hydra](#23-hosts-in-1721717231-are-unreachable-from-hydra)

**Zabbix**

24. [Zabbix: "404 Not Found" or the link opens an empty Apache page](#24-zabbix-404-not-found-or-the-link-opens-an-empty-apache-page)
25. [Zabbix does not answer: "Connection timed out"](#25-zabbix-does-not-answer-connection-timed-out)
26. [Zabbix: "Not authorized", although the token is valid](#26-zabbix-not-authorized-although-the-token-is-valid)
27. [The token does not paste or is pasted wrong](#27-the-token-does-not-paste-or-is-pasted-wrong)
28. [Zabbix read-only user: Deny/Allow list, "Permissions: None"](#28-zabbix-read-only-user-denyallow-list-permissions-none)
29. [Zabbix agent: ZBX is grey or red](#29-zabbix-agent-zbx-is-grey-or-red)
30. [Zabbix → Hydra: "ZABBIX_SOURCE_CIDRS is empty"](#30-zabbix--hydra-zabbix_source_cidrs-is-empty)
31. [Zabbix webhook: the Test button fails](#31-zabbix-webhook-the-test-button-fails)

**HolmesGPT and AI**

32. [HolmesGPT says "0 hosts" / Zabbix returns an empty answer](#32-holmesgpt-says-0-hosts--zabbix-returns-an-empty-answer)
33. [HolmesGPT: error 500](#33-holmesgpt-error-500)
34. [Portal: HolmesGPT is busy / question waits in the queue](#34-portal-holmesgpt-is-busy--question-waits-in-the-queue)
35. [The AI is very slow (local model on CPU)](#35-the-ai-is-very-slow-local-model-on-cpu)
36. [Ratings (stars) are not saved](#36-ratings-stars-are-not-saved)

**Hydra server and commands**

37. [A new command runs the old check (e.g. `hydra test links`)](#37-a-new-command-runs-the-old-check-eg-hydra-test-links)
38. [(no longer used)](#38-no-longer-used)
39. [(no longer used)](#39-no-longer-used)
40. [Settings shows only "General"](#40-settings-shows-only-general)
41. [`ip a` shows hundreds of interfaces](#41-ip-a-shows-hundreds-of-interfaces)
42. ["free disk: … less than 10 GB" — growing the disk (vCenter)](#42-free-disk--less-than-10-gb--growing-the-disk-vcenter)

**Security and backups**

43. [Backup and restore (`hydra backup`, `hydra restore`)](#43-backup-and-restore-hydra-backup-hydra-restore)
44. [Two-factor sign-in: registering a phone, lost phone](#44-two-factor-sign-in-registering-a-phone-lost-phone)
45. [Logs from a device do not arrive (allowlist, rate limit)](#45-logs-from-a-device-do-not-arrive-allowlist-rate-limit)
46. [A service restarts: "stopped for using too much memory"](#46-a-service-restarts-stopped-for-using-too-much-memory)
47. [Alert storm: "Same host was investigated … reused" / "HolmesGPT was busy too long"](#47-alert-storm-same-host-was-investigated--reused--holmesgpt-was-busy-too-long)
48. [Settings: "403 administrators only"](#48-settings-403-administrators-only)
49. [An old AI question keeps the model busy ("still working…", queue does not move)](#49-an-old-ai-question-keeps-the-model-busy-still-working-queue-does-not-move)
50. [Incidents in Hydra do not match Zabbix (missed, stuck, already closed)](#50-incidents-in-hydra-do-not-match-zabbix-missed-stuck-already-closed)
51. [AI status of an incident, Re-analyze / Stop / Dismiss, chat commands](#51-ai-status-of-an-incident-re-analyze--stop--dismiss-chat-commands)
52. [AI analysis FAILED after ~10–25 minutes on a CPU model](#52-ai-analysis-failed-after-1025-minutes-on-a-cpu-model)
53. [Why did the AI analysis fail? (flight recorder)](#53-why-did-the-ai-analysis-fail-flight-recorder)
54. [Users: Settings is gone, or a new user cannot sign in](#54-users-settings-is-gone-or-a-new-user-cannot-sign-in)
55. [Inventory: import fails, or the AI does not know where the host is](#55-inventory-import-fails-or-the-ai-does-not-know-where-the-host-is)
56. [Skills: a change has no effect, or the editor cannot save](#56-skills-a-change-has-no-effect-or-the-editor-cannot-save)
57. [Portal: the page is empty, says "Loading Hydra…", or looks old after an update](#57-portal-the-page-is-empty-says-loading-hydra-or-looks-old-after-an-update)
58. [Unusual logs: no Log Pattern Alert, or too many](#58-unusual-logs-no-log-pattern-alert-or-too-many)
59. [Memory: the AI does not use earlier cases](#59-memory-the-ai-does-not-use-earlier-cases)
60. [Settings → Unusual logs (Drain3): "cannot save"](#60-settings--unusual-logs-drain3-cannot-save)
61. [`hydra selftest` reports a failure](#61-hydra-selftest-reports-a-failure)
62. [Email: `hydra test email` fails (Gmail and other SMTP)](#62-email-hydra-test-email-fails-gmail-and-other-smtp)
63. [Load test: `hydra loadtest` refuses, or no LOAD TEST cards arrive](#63-load-test-hydra-loadtest-refuses-or-no-load-test-cards-arrive)
64. [Cloud AI: `hydra ai cloud` fails, or analyses stop with "limit reached"](#64-cloud-ai-hydra-ai-cloud-fails-or-analyses-stop-with-limit-reached)
65. [A password is lost: which command helps](#65-a-password-is-lost-which-command-helps)
66. [Tunnel to the AI server: not connected, or the model does not answer](#66-tunnel-to-the-ai-server-not-connected-or-the-model-does-not-answer)

---

## Installation

### 1. "Image missing from the bundle"

**Symptom:** option 1 stops with a message that an image is missing from the offline bundle
(e.g. `clickhouse-server`), followed by "Unexpected error at line …".

**Cause:** the offline bundle (option 2) was made before a component was chosen (local
ClickHouse, local LLM), so its images are not in the bundle.

**Fix:**
- The current installer downloads images missing from the bundle itself, if the server has
  internet (a progress line per image). Run [hydra update](#21-getting-fixes-git-pull-and-applying-them)
  and repeat option 1.
- Without internet: on a machine with internet make a new bundle (**option 2**) with the same
  choice of components and copy the **whole** folder.
- Before isolating the server always make the bundle again, so it contains everything chosen.

### 2. I cannot continue because I do not have Zabbix / an AI server / AD yet

**Symptom:** the address question repeats when you leave it empty.

**Fix:** an empty field + **Enter** means "skip" (in text mode also `-`). The installation
finishes and lists what was skipped. When the system exists, run **option 1** again: everything
entered so far is offered, and you fill in only what is missing.

While something is skipped:

| Skipped | Behaviour |
|---|---|
| AI server | everything works except the AI analysis |
| Storage server (ClickHouse) | logs wait in the disk buffer (up to 1 GB) |
| Zabbix | webhook closed, no alerts |
| SMTP | no email is sent |
| Active Directory | sign-in with the local admin account ([11](#11-what-to-type-on-the-sign-in-screen)) |

### 3. The screen shows ♦ or strange characters

**Cause:** the server console (TTY) font has no ✔ ✘ ━ characters.

**Fix:** on the console (`TERM=linux`) the installer switches to ASCII by itself (`+` `x`
`!` `#`). Manually: `HYDRA_ASCII=1 sudo ./install.sh`. Over SSH from a modern terminal
everything is shown normally.

### 4. "Start failed" — a container does not run

**Symptom:** option 1 reports "Start failed" or `docker compose up` reports
`dependency failed to start`.

**Fix:** below the error the installer lists the containers that do not run and the last 25
lines of their logs. Manually:

```bash
hydra ps
hydra errors <service>
```

The most common cases are described in [5](#5-authelia-keeps-restarting) and
[6](#6-netbox-unhealthy--netbox-worker-does-not-start).

### 5. Authelia keeps restarting

**Symptom:** `authelia` is `restarting`, sign-in does not work for any tool.

**How to find the cause:**
```bash
hydra logs authelia | tail -30
```
Look for a line with `level=error` and `Configuration:`. It says exactly which value in
`config/authelia/configuration.yml` is wrong.

**Example:** `'session.remember_me' could not decode '-1' to a time.Duration` means that `-1`
was written in quotes. Correct is `remember_me: -1` (no quotes). This is fixed in the
repository, so [hydra update](#21-getting-fixes-git-pull-and-applying-them) is enough.

### 6. NetBox "unhealthy" / netbox-worker does not start

**Symptom:** `netbox` is `unhealthy`, and `netbox-worker` says
`condition "service_healthy" of service "netbox" not met`.

**Cause:** on the first start NetBox creates the database, static files and search index,
which takes 5–10 minutes on a smaller server.

**Fix:** wait, then:
```bash
hydra start
hydra ps
```
NetBox gets up to 15 minutes for its first start. If it is still not `healthy`, see
`hydra errors netbox`. The most common cause is the database (password, or an external DB server
that is not reachable).

### 7. Option 3 reports an error for `superset-init`

This is **not an error**. These containers (`superset-init`, `keep-state-init`) do one job
(Superset preparation) and
exit with code 0. Option 3 shows them
as "finished". It is a real error only if the code is not 0:

```bash
sudo docker compose ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' | grep -E 'superset-init|keep-state-init'
```

---

## Access and sign-in

### 8. How to open Hydra when the server has no GUI

Hydra is opened **from another machine** in the same network (laptop, workstation, jump host
with a browser), not on the server itself.

1. On the Hydra server find the IP address:
   ```bash
   ip -4 addr show | grep inet
   ```
   Take the address of the network card (e.g. `ens192`, `eth0`). `127.0.0.1` and the
   Docker addresses (`HYDRA_DOCKER_NET`, e.g. 192.168.252.x) are internal and not for access.
2. On the machine with the browser check that they see each other:
   ```bash
   ping -c 2 <HYDRA-SERVER-IP>
   ```
3. If the server is a virtual machine with a **NAT** network, another machine cannot reach it.
   Switch the VM network to **Bridged** (or whatever your platform uses for direct access).
4. The firewall between the machines must allow **443** and **80** to the Hydra server.

### 9. I have no domain / DNS

The domain does not have to exist anywhere. It is enough that the machine with the browser
knows the name points to the Hydra server IP, which is what the **hosts** file is for.

Check the domain on the server:
```bash
grep -E "^(HYDRA_DOMAIN|HYDRA_SERVER_IP)=" /opt/hydra/.env
```

On the machine with the browser add one line (with your IP and domain):

- Linux / Mac:
  ```bash
  echo "<HYDRA-SERVER-IP>  portal.hydra.example.lan auth.hydra.example.lan superset.hydra.example.lan netbox.hydra.example.lan" | sudo tee -a /etc/hosts
  ```
- Windows: Notepad **as administrator** → `C:\Windows\System32\drivers\etc\hosts` →
  the same line at the end → save.

Check:
```bash
curl -kI https://portal.hydra.example.lan
```
`HTTP/2 302` with `location: https://auth.hydra.example.lan/...` means everything is connected.

> Why not just the IP address? The sign-in is valid for the whole domain (one sign-in for all
> tools), and browsers do not allow that for a bare IP address.

For the whole team later: one record in the internal DNS, `*.hydra.example.lan → <HYDRA-SERVER-IP>`.

### 10. The browser warns about the certificate

The certificate is issued by Hydra's own CA, which the browser does not know.

- For a test: **Advanced → Accept the Risk and Continue** (Firefox) /
  **Advanced → Proceed** (Chrome/Edge).
- Permanently: import the CA as trusted.
  ```bash
  # on the Hydra server
  sudo cp /opt/hydra/certs/ca/hydra-ca.crt ~ && sudo chown $USER ~/hydra-ca.crt
  # on the machine with the browser
  scp <user>@<HYDRA-SERVER-IP>:hydra-ca.crt .
  ```
  - Firefox: Settings → Privacy & Security → Certificates → View Certificates →
    Authorities → Import → "Trust this CA to identify websites".
  - Windows (Chrome/Edge): double click the `.crt` → Install Certificate → Local Machine
    → "Trusted Root Certification Authorities".

### 11. What to type on the sign-in screen

| Situation | User | Password |
|---|---|---|
| AD not connected (skipped) | `admin` (or `HYDRA_ADMIN_USER` from `.env`) | `sudo cat /opt/hydra/secrets/authelia_local_admin_password; echo` |
| AD connected | your AD account (sAMAccountName) | your AD password |

**Option 4** (`hydra setup`) shows the same.

### 12. `sudo: a terminal is required to read the password`

This happens when you read the password from another machine over SSH. Add `-t`:

```bash
ssh -t <user>@<HYDRA-SERVER-IP> "sudo cat /opt/hydra/secrets/authelia_local_admin_password; echo"
```

Also check the file name: `authelia_local_`**`admin_`**`password`.

### 13. The password is right, but sign-in fails

Generated passwords have **64 characters** (only `0–9` and `a–f`). Most common mistakes:
- a space or part of the next line was copied too (e.g. the `root@...` prompt);
- only part of the string was copied.

Tips:
- always read with `; echo` at the end, so the password is alone on its line;
- in a terminal copy with Ctrl+Shift+C, in the browser paste with Ctrl+V;
- if unsure, paste into a text editor first and check the length.

For easier work: [14](#14-how-to-set-a-shorter-password).

### 14. How to set a shorter password

**Local admin (Hydra sign-in):**
```bash
cd /opt/hydra
printf '%s' 'NewPassword123' | sudo tee secrets/authelia_local_admin_password >/dev/null
sudo ./install.sh 1          # Enter to the end — the script recreates the account
hydra restart authelia
```

Write the password between **single quotes**. Before production go back to long passwords:
delete the file and run option 1, which creates a new random one.

---

## Tools

### 15. Rundeck, StackStorm and Zammad are gone after an update

Hydra collects alerts, analyses them and emails the responsible people; people fix and track the work
in their own tools. Since 2.0 it has no automation tools and no helpdesk any more. The first
`hydra update` (or option 1) after that change:

* takes `rundeck`, `stackstorm` and `zammad` out of `COMPOSE_PROFILES`, deletes `HYDRA_MODULES` and the
  `ZAMMAD_*` settings from `.env` (with their comment lines) and stops their containers;
* saves their data once in `BACKUP_DIR` (only if there was any): `retired-rundeck-stackstorm-<date>.tar.gz`
  and `retired-zammad-<date>.tar.gz` (the `zammad` database with all tickets, and its attachments);
* deletes their volumes, the PostgreSQL databases and accounts `rundeck` and `zammad`, Redis database 5
  (Zammad's), their Docker networks and images, `runtime/rundeck/`, `runtime/stackstorm/`, their secrets
  and `/etc/sysctl.d/99-hydra-zammad.conf` — only items with Hydra's exact names.

**Keep** (replaced by Hydra's own hydra-intake, [modules/intake.md](modules/intake.md)) is retired the same way:
its database `keep`, the volume `keep_state` and `runtime/keep/` go once into `retired-keep-<date>.tar.gz`; then
the database and account `keep`, the volume, the Keep images, `pg_keep_password` and `keep_nextauth_secret` are
deleted. The old webhook key `keep_zabbix_api_key` is deleted only when `zabbix_webhook_key` holds the same value,
so Zabbix keeps working without a change. With the database on a DB server, its administrator drops `keep` there.

Every deleted item is printed. Delete the archive when you no longer need it.

### 16. Superset: error 500

**How to find the cause** (the filter removes health checks that flood the log):
```bash
sudo docker compose logs superset | grep -v "/health" | tail -60
```

**Example:** `KeyError: 'RECAPTCHA_PUBLIC_KEY'` on `/login/`. Superset 6 showed its own sign-in
form instead of recognizing the user from the Hydra sign-in. Fixed in the repository
(`config/superset/superset_config.py`): `hydra update`, and wait until `hydra ps` shows superset `healthy`.

### 17. hydra-intake: alerts do not arrive in INCIDENTS

1. Did Zabbix send it? Zabbix *Reports → Action log* (Sent / Failed and the error; item 31).
2. Did hydra-intake take it?
   ```bash
   hydra logs intake | tail -40
   hydra test links          # Zabbix → Intake (route, key), Intake → AI queue / Vector / SMTP
   ```
3. Is the level high enough? Hydra shows what the Zabbix action sends (condition *Trigger severity ≥ Warning*)
   and what the sync reaches (`ZABBIX_SYNC_SEVERITY`, `hydra zabbix level warning`).
4. Vector or ClickHouse down → hydra-intake keeps the alerts on disk and sends them when they are back.

An empty incident list is normal until Zabbix sends the first alert.

### 18. HolmesGPT, LLM, Vector, ClickHouse do not open a web page

That is correct. These parts **have no web page of their own**; they work in the background.
In the portal clicking them shows details (state, latency, ports), and a description is behind
the ⓘ sign next to the title.

| Component | Where the result is visible |
|---|---|
| HolmesGPT | INCIDENTS and INVESTIGATION in the portal, email, Superset |
| LLM (vLLM / Ollama) | indirectly, through HolmesGPT analyses |
| Vector | the "logs/min" number in the portal |
| ClickHouse | Superset (SQL Lab, dashboards) |

Questions to HolmesGPT are asked in **INVESTIGATION** in the portal. If no answer arrives:
check with option 3 that the LLM works and that "Tool calling works", then `hydra errors holmes`.

The **Syslog** tile stands for the devices that send logs (port 514). It is not NetBox:
NetBox is the list and description of the equipment.

### 19. Portal changes are not visible

The browser keeps the old version in its cache: run `hydra update` (or `hydra restart portal`),
then **Ctrl+F5** in the browser (Mac: Cmd+Shift+R).

---

## General

### 20. How to read a log and find the real error

```bash
hydra ps                                   # who does not run
hydra errors <service>                     # errors only, last 30 min, with the last traceback
hydra logs <service>                       # last 100 lines
hydra logs <service> -f                    # live (Ctrl+C to exit)
sudo docker compose logs <service> | grep -v "/health" | tail -60   # without health checks
```

Tips:
- The real cause is usually the **first** `ERROR` or the last line of a `Traceback`
  (e.g. `KeyError: ...`, `could not decode ...`).
- Repeat the action that causes the error (open the page, sign in), then look at the log **right away**.
- `docker compose logs` works only from the folder `/opt/hydra`; `hydra logs` works from anywhere.

### 21. Getting fixes (git pull) and applying them

One command, no questions (from any folder):
```bash
hydra update                    # the same: sudo ./install.sh update, or option 5 in the menu
```

What it does, in order:
1. checks that files from git were not edited by hand on the server (if they were — it stops and
   lists them; `git stash` or `git checkout -- <file>`, then again);
2. `git pull` (without internet: applies the files already on the server);
3. runs the **new** version of `install.sh` and lists the new changes;
4. makes a **backup** of the current state (`BACKUP_ON_UPDATE`);
5. adds to `.env` only the settings the new version needs (existing ones are kept);
   creates only the missing secrets — **passwords, tokens, `.env` and certificates stay the same**;
6. renders `runtime/` again (Authelia, ClickHouse SQL…);
7. recreates the Docker networks if their layout changed (short stop, data is kept);
8. pulls new Docker images from `versions.env` (or loads them from the offline bundle),
   and rebuilds the Superset image only if its Dockerfile changed;
9. local ClickHouse: applies the schema (`IF NOT EXISTS` — data stays);
   Storage server: prints the commands if the schema changed;
10. `docker compose up -d` (recreates only containers whose definition or image changed) and
    **restarts only the services whose files changed** (e.g. `config/portal/` → portal,
    `config/vector/` → vector);
11. reminds you of manual steps.

If an update stops halfway (e.g. an error in the schema), the next `hydra update` also applies
everything the interrupted one skipped (it remembers the last fully applied version).

Then: Ctrl+F5 in the browser and optionally `hydra diag quick`.

Moving an existing installation to a shorter folder (data, passwords and tokens stay, because
the Docker project has the fixed name `hydra-aiops`):
```bash
hydra move /opt/hydra
```

Secrets (`secrets/`), `.env`, `certs/`, `runtime/` and `models/` are not in git, so `git pull`
never touches them.

### 22. hydra-intake: alerts wait / "AI analysis FAILED" from intake

**Symptom:** PIPELINE → Intake shows "N alert(s) waiting for … min", or an "AI analysis FAILED" email
arrives although the AI server works.

**Cause:** hydra-intake keeps every alert on disk and retries; it waits for Vector (the archive) or for the
portal (the AI queue). When the portal does not take an alert for `INTAKE_ASK_GIVE_UP_MINUTES` (15),
intake emails "AI analysis FAILED" so the alert is not lost.

**Fix:** `hydra logs intake | tail -40` names what it waits for; `hydra ps` (is the portal or Vector down?),
then `hydra restart portal` or `hydra restart vector`. The waiting alerts go out by themselves when it is back.

### 23. Hosts in 172.17–172.31 are unreachable from Hydra

**Symptom:** Hydra cannot reach servers or devices in some 172.x range (Zabbix, NetBox, SIEM),
or the Hydra portal / TCP syslog cannot be opened from those machines.
`ip route get 172.17.X.Y` on Hydra shows `dev docker0` or `dev br-…`.

**Cause:** by default Docker takes 172.17–172.31 for its networks; the route to those ranges
then leads into a Docker bridge instead of the company network.

**Fix:** put a free /24 into `.env` (ask the network team), then `hydra update`:

```
HYDRA_DOCKER_NET=192.168.252
```

`hydra update` stops Hydra, writes `bip` and `default-address-pools` into `/etc/docker/daemon.json`
(backup: `daemon.json.bak`), restarts Docker and creates Hydra's networks in the new range.
Data, passwords and settings stay. Check: `hydra diag` → "Docker networks: 192.168.252.0/24".

---

## Zabbix

> Setup guide for the whole Zabbix ↔ Hydra chain: [zabbix-integration.md](zabbix-integration.md).

### 24. Zabbix: "404 Not Found" or the link opens an empty Apache page

**Symptom:** `hydra test zabbix` step 1 reports an HTML page "404 Not Found", the Zabbix tile
in the portal is red, or clicking Zabbix opens the default Apache page.

**Cause:** packaged Zabbix (Apache) lives under **`/zabbix`**, but the address was entered
without it (`http://10.20.0.10/api_jsonrpc.php` instead of `http://10.20.0.10/zabbix/api_jsonrpc.php`).

**Fix:**
```bash
hydra update
hydra test zabbix        # finds the right path itself and asks "Fix the URL in Hydra? [y/N]" → y
```
The Zabbix web URL (link in the portal and email) is derived from the API URL, so it is fixed too.
Manual check: `curl -sS -o /dev/null -w '%{http_code}\n' http://<zabbix>/zabbix/api_jsonrpc.php`
→ **412** means the address is right (Zabbix only rejects the empty request).

### 25. Zabbix does not answer: "Connection timed out"

**Symptom:** `curl: (28) Connection timed out` (not "Connection refused").

**Cause:** the firewall on the Zabbix server (`ufw`) does not let Hydra through. Timeout = the
packet disappears; "refused" would mean the web server does not run.

**Fix** — on the **Zabbix server**:
```bash
ss -tlnp | grep -E ':(80|443) '            # where the web server listens (apache2/nginx)
sudo ufw status
sudo ufw allow from <HYDRA-SERVER-IP> to any port 80 proto tcp
```
Note: `uvicorn` on 8080 is not Zabbix. For production move the Zabbix web to `https`.

### 26. Zabbix: "Not authorized", although the token is valid

**Symptom:** `hydra test zabbix`, step 2: "Token does NOT work: Invalid params. Not authorized.",
and below it "The token itself IS valid" and "does not pass the Authorization header".

**Cause:** Zabbix on Apache + PHP-FPM does not pass the `Authorization` header to PHP, so the
token "never arrives". With Zabbix 7.2 and newer the web root is `/usr/share/zabbix/ui` (7.0: `/usr/share/zabbix`).

**Fix** (from Hydra, without typing on the Zabbix server):
```bash
hydra fix zabbix          # asks for the user on the Zabbix server (Enter = last one), then the password (SSH, then sudo)
```
It adds `CGIPassAuth On` to Zabbix's Apache configuration (knows 7.0 and 7.2+; if it finds no
block — `SetEnvIf Authorization …`), keeps a backup in `/root/zabbix-apache.conf.bak`, checks
`apache2ctl configtest` (if it fails — restores the old one), runs `reload` and then
`hydra test zabbix`. HolmesGPT needs the same fix.

### 27. The token does not paste or is pasted wrong

**Symptom:** "Not authorized" after pasting the token, or "Got 0 characters".

**Cause:** in the Ubuntu terminal **Ctrl+V does not paste** (it inserts an invisible character);
the token is hidden while typing, so the mistake is not noticed. A Zabbix token has **exactly 64** characters.

**Fix:**
- paste in a terminal with **Ctrl+Shift+V** (or right click → Paste);
- or by hand, with the token visible:
  ```bash
  nano /opt/hydra/secrets/zabbix_api_token     # Ctrl+Shift+V, then Ctrl+O, Enter, Ctrl+X
  hydra restart holmes
  hydra test zabbix
  ```
- replace a token that appeared in a screenshot or message with a new one (Users → API tokens).

### 28. Zabbix read-only user: Deny/Allow list, "Permissions: None"

Correct settings for the user Hydra uses (e.g. `hydra-read`):

| Where | Must be |
|---|---|
| User role → Access to API → **API methods** | **Allow list** (not Deny list!) with `*.get` — the user card shows "Allowed methods: *.get" |
| User role → **Access to actions** | everything off (especially *Execute scripts*, *Close problems*, *Manage API tokens*) |
| User group → **Host permissions** | host groups with **Read** (otherwise "Permissions: None" and 0 hosts) |
| User → Groups / Role | that group and that role |

Check: `hydra test zabbix` — step 3 "Sees N hosts", step 4 "Read-only: Zabbix rejects every change".

### 29. Zabbix agent: ZBX is grey or red

- **Grey** = Zabbix has not checked the agent yet (wait 1–2 min); **red** = it cannot reach it.
- On the monitored machine, `/etc/zabbix/zabbix_agent2.conf`:
  `Server=<zabbix>` (passive, port **10050**), `ServerActive=<zabbix>` (active, port **10051**),
  `Hostname=` **the same** as the Host name in the Zabbix web; after a change `systemctl restart zabbix-agent2`.
- Template: **"Linux by Zabbix agent"** = passive (10050 open on the machine for the Zabbix server),
  **"… agent active"** = active (10051 open on the Zabbix server). Not both.
- Firewall: `ufw allow from <zabbix> to any port 10050 proto tcp` (on the machine) /
  `ufw allow from <machine> to any port 10051 proto tcp` (on the Zabbix server).
- Check from the Zabbix server: `timeout 3 bash -c '</dev/tcp/<machine>/10050' && echo OK`
  and `grep <host> /var/log/zabbix/zabbix_server.log` ("connection restored" = works).
- Messages "not supported … not enough data" for disks at the beginning are normal.

### 30. Zabbix → Hydra: "ZABBIX_SOURCE_CIDRS is empty"

**Symptom:** `hydra test links` → "Zabbix → Intake (IP filter): ZABBIX_SOURCE_CIDRS is empty".

**Cause:** Traefik lets the webhook through only from the addresses in `ZABBIX_SOURCE_CIDRS`;
empty = nobody (except the server itself). Usually the installation was stopped before the value was saved.

**Fix:** `hydra install` (Zabbix part — it offers the Zabbix server IP) or in `.env`
`ZABBIX_SOURCE_CIDRS=10.20.0.10`, then `hydra update`.
Check: the line "Zabbix → Intake (route) … only 10.20.0.10 may send".

### 31. Zabbix webhook: the Test button fails

The "Hydra" media type is imported from the portal (**Settings → Zabbix → Hydra alerts → DOWNLOAD**),
so the URL and key cannot be mistyped. If Test still fails, the message says why:

| Message in Zabbix | Cause | Fix |
|---|---|---|
| `Hydra returned HTTP 403` (old media type: `Keep returned …`) | Traefik IP filter: the Zabbix server is not in `ZABBIX_SOURCE_CIDRS` | item 30 |
| `Hydra returned HTTP 401` | the key is not valid (e.g. a file from another Hydra) | download the file again from **this** Hydra and import (Update existing) |
| `Couldn't resolve host` | the Zabbix server does not know `portal.<domain>` (old media type: `keep-api.<domain>`) | DNS record or `/etc/hosts` on the Zabbix server |
| `SSL certificate problem` | the Zabbix server does not trust the Hydra CA | `certs/ca/hydra-ca.crt` from Hydra into `/usr/local/share/ca-certificates/` + `update-ca-certificates` on the Zabbix server |
| `Timeout` | firewall between Zabbix and Hydra (443) | network team / `ufw` on Hydra |

The file contains the API key — delete it after the import. To switch off: *Alerts → Actions → Hydra AI triage → Disable*.

---

## HolmesGPT and AI

### 32. HolmesGPT says "0 hosts" / Zabbix returns an empty answer

**Symptom:** in the chat HolmesGPT claims there are no hosts in Zabbix, while `hydra test zabbix`
sees hosts; the investigation steps show "got back: {"status_code":200,"body":""}".

**Cause:** the small model added the header `Authorization: Token <token>` (literally) to the
tool call, and HolmesGPT's HTTP tool writes the model's headers **over** the real token.

**Fix (built in):** in `config/holmes/custom_toolsets.yaml` Zabbix and NetBox have
`extra_headers` with the real token — applied **last**, so the model cannot overwrite it; the
model is also told not to send headers and not to use `jq`. Check:
`hydra test links` → "HolmesGPT → Zabbix: N hosts, through the HolmesGPT tool (a wrong header from
the model is ignored)".

### 33. HolmesGPT: error 500

Usually a wrong Zabbix URL or token (items 24–27). See the cause:
```bash
hydra errors holmes          # also shows the whole last Python traceback
hydra test links
```

### 34. Portal: HolmesGPT is busy / question waits in the queue

A local CPU model answers **one question at a time**. Chat questions and Zabbix alerts wait in one
queue ("Queued: HolmesGPT is answering another question …"), and the state is shown in the
INVESTIGATION header (*HOLMESGPT BUSY · 3 min · 1 WAITING*). A long question can be stopped with
**STOP**. Number of parallel questions: `hydra ai parallel <1-8>` (`HOLMES_PORTAL_PARALLEL`).

### 35. The AI is very slow (local model on CPU)

- The first step takes ~5 min: HolmesGPT sends the model ~10,000 tokens of instructions and tool
  descriptions, and a CPU reads them slowly. The following steps take ~1 min.
- In the chat choose **MODE: FAST** for simple questions. `AI_MAX_STEPS` (CPU 15) limits the length.
- Ollama uses too much RAM: context (`AI_MAX_CONTEXT`, CPU: 16384) × `OLLAMA_NUM_PARALLEL` (CPU: 1).
  `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` (default) reduce it.
- On GPU servers (vLLM, a bigger model) the same flow takes seconds — the CPU is only for development and tests.

### 36. Ratings (stars) are not saved

**Symptom:** after clicking a star: "Not saved: ratings table or account missing".

**Cause:** the schema and the `hydra_rating` account (may only INSERT into `hydra.ai_ratings`) are not applied yet.

**Fix:** `hydra update` (local ClickHouse — applied automatically). **Storage server:** run
`out/clickhouse_init.sql` there again (idempotent). Check: `hydra test links` →
"Portal → ClickHouse (ratings): account hydra_rating works". Ratings are in Superset in the
view `hydra.v_ai_ratings` (latest rating per incident).

"Not saved: unknown incident" means the incident was resolved in the meantime — reload the page.

---

## Hydra server and commands

### 37. A new command runs the old check (e.g. `hydra test links`)

If `hydra test links` or `hydra test zabbix` starts "Hydra AIOps — diagnostics … mode: proba",
the server still has the **old** version of the `hydra` command. First `hydra update`, then again.

### 38. (no longer used)

This item was about StackStorm, which is no longer part of Hydra (see [15](#15-rundeck-stackstorm-and-zammad-are-gone-after-an-update)).

### 39. (no longer used)

This item was about StackStorm, which is no longer part of Hydra (see [15](#15-rundeck-stackstorm-and-zammad-are-gone-after-an-update)).

### 40. Settings shows only "General"

The browser has an old version of the page — **Ctrl+F5**; if it stays, `hydra restart portal`.

### 41. `ip a` shows hundreds of interfaces

Normal. These are Docker `veth` interfaces (one for each network of each container) and their
IPv6 link-local addresses (`fe80::…`); the number (e.g. `392:`) only grows after restarts. A clear view:
```bash
ip -br a | grep -v veth                                   # real interfaces and bridges
ip -br link | grep -c veth                                # number of veths …
docker ps -q | xargs docker inspect -f '{{len .NetworkSettings.Networks}}' | paste -sd+ | bc   # … must be the same
```

### 42. "free disk: … less than 10 GB" — growing the disk (vCenter)

**Symptom:** `hydra diag` → `x free disk: 9 GB (less than 10 GB)`. Docker images, ClickHouse logs,
backups and the model fill the disk quickly.

**Fix:**
1. vCenter → VM → *Edit Settings* → Hard disk 1: make it bigger (e.g. 100 → 200 GB). The VM must have no snapshot.
2. On Hydra (no shutdown needed): rescan the disk, grow the partition, LVM and the file system:
   ```bash
   echo 1 | sudo tee /sys/class/block/sda/device/rescan
   sudo growpart /dev/sda 3                                  # number of the LVM partition (lsblk)
   sudo pvresize /dev/sda3
   sudo lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv    # -r grows ext4 too
   df -h /
   ```
   Note: the Ubuntu installer gives LVM only part of the disk by default — `lvextend … +100%FREE`
   takes that remainder too.

---

## Security and backups

### 43. Backup and restore (`hydra backup`, `hydra restore`)

A backup is made **automatically**: before every `hydra update` and every night at 02:17. By hand:
```bash
hydra backup               # now
hydra backup list          # list (newest first)
hydra restore <file>       # restore: asks first, backs up the CURRENT state, stops Hydra briefly
```
It contains: `.env`, `secrets/`, `certs/`, `runtime/`, PostgreSQL (NetBox, Authelia with the
2FA phones, Superset), small Docker volumes (NetBox files, Authelia)
and the local ClickHouse without the logs table
(`BACKUP_CLICKHOUSE_LOGS=true` to include it). Folder: `BACKUP_DIR` (default
`/var/backups/hydra`, root only); the newest `BACKUP_KEEP` are kept. The state is shown in the
portal: **Settings → Backups**.

**The backup contains passwords** (chmod 600). Copy it regularly to another place (another disk
or server), because a backup on the same disk does not survive the loss of that disk:
```bash
scp /var/backups/hydra/hydra-backup-<date>.tar.gz <user>@<backup-server>:
```
If an update says "Backup failed — the update continues": `hydra backup` shows what is wrong.

`hydra backup verify [file]` checks a backup without changing anything (it runs by itself after every backup).

**Standby server** ([install.md §17](install.md#17-moving-reinstalling-upgrading-backup)): `hydra standby status` on
either server shows the last copy. "No copy from …": on the standby `hydra standby pull` shows the SSH error —
usually the firewall (port 22 to the primary), or `allow` not run on the primary. "Host key verification failed":
the primary was reinstalled; run `hydra standby setup <primary>` again on the standby and `allow` on the primary.

### 44. Two-factor sign-in: registering a phone, lost phone

Enable it in `.env`: `HYDRA_2FA=admin` (Settings) or `all` (everything), then
`hydra update`. It works without internet (Google/Microsoft Authenticator, FreeOTP…), but the
server clock must be correct.

1. The user signs in → Authelia asks for the second step → *Register device*.
2. Without SMTP the one-time code is not emailed but written to a file. On the server:
   `hydra 2fa code` → type the code into the browser.
3. Scan the QR code with the app on the phone.

Lost phone: `hydra 2fa reset <user>` — at the next sign-in they register a new one.
The code is not accepted: check the clock (`hydra diag` → "server clock is synchronized") and the phone's clock.

### 45. Logs from a device do not arrive (allowlist, rate limit)

- `LOG_SOURCE_CIDRS` in `.env`: if it is not empty, logs are accepted **only** from those addresses.
  Add the device (e.g. `10.10.0.0/16,10.20.0.10`), then `hydra update`. Check:
  `hydra logs vector | grep "accepted only from"`. Hydra's own test logs are always allowed.
- `LOG_MAX_PER_MIN_PER_SOURCE` (default 30000): a device that sends more messages per minute
  (e.g. a loop or flapping) loses the excess until the end of the minute. Raise the value, or
  `0` = no limit.
- A wrong entry in the list is skipped and logged: "LOG_SOURCE_CIDRS: '…' is not an IP or CIDR".

### 46. A service restarts: "stopped for using too much memory"

Every service has a memory limit, so one service cannot bring the whole server down. `hydra diag`
reports which one was stopped because of memory and which variable to raise, e.g.:
```
MEM_CLICKHOUSE=8g
```
in `.env`, then `hydra update`. The default limits are in `docker-compose.yml` (`mem_limit`).

### 47. Alert storm: "Same host was investigated … reused" / "HolmesGPT was busy too long"

hydra-intake hands alerts to HolmesGPT through the portal, in the **same queue** as chat
questions (a local model does one thing at a time):
- the same host within `ALERT_DEDUP_MINUTES` (15 min) → the same analysis is reused (noted at the top);
- if the queue waits longer than 45 minutes → the portal sends the email "AI analysis FAILED" and the
  alert is triaged by hand.

During an alert storm this is expected. On GPU servers (vLLM) the queue empties much faster.

### 48. Settings: "403 administrators only"

Settings, Users and the Zabbix file download are only for **super admins**
(`HYDRA_SUPERADMINS_GROUP`, default `Hydra-SuperAdmins`; the installation admin is in it). The portal checks this itself, as well as Authelia. Other users do not see the
SETTINGS link.

### 49. An old AI question keeps the model busy ("still working…", queue does not move)

Every AI question (portal chat, Zabbix alert, `hydra test`, `hydra test links --ai`) goes through
the portal queue and is **streamed**, so it can be stopped at any time:
- `hydra ai` — what is running or waiting, and for how long;
- `hydra ai stop` — stops everything, restarts HolmesGPT, the model is free at once;
- a question is stopped automatically after `AI_MAX_RUN_MINUTES` (30), when the browser tab is
  closed, or with Ctrl+C in `hydra test`;
- `hydra restart holmes|portal|llm|all`, `hydra stop` and `hydra update` stop running questions
  **before** the restart, print a warning and write them to `runtime/ai-interrupted.log`.
  A stopped chat question shows "Stopped: …" in the portal — ask it again.

### 50. Incidents in Hydra do not match Zabbix (missed, stuck, already closed)

Zabbix is the source of truth; Hydra only reads it.
- **⟳ SYNC WITH ZABBIX** above INCIDENTS (or `hydra zabbix sync`) catches up at once: problems
  missed while Hydra was down are added (High+ gets the AI analysis), problems resolved or
  closed in Zabbix disappear, ACK and suppress are copied. It also runs every
  `ZABBIX_SYNC_MINUTES` (5).
- "Sync failed: Zabbix API URL or read-only token is not set" → `hydra test zabbix`.
- A problem an analyst marks as unimportant: **close** it or **suppress** it in Zabbix — it
  disappears from Hydra and a running AI analysis of it stops (the email says "AI analysis stopped").
- **Acknowledge** keeps the incident, with "✓ ACK · name".
- ACK/close/suppress appear immediately only if the action "Hydra AI triage" has
  **Update operations → Notify all involved**; otherwise at the next sync.
- Zabbix **Test** messages (`{EVENT.ID}`) are not stored; an old one disappears after `hydra update`.

### 51. AI status of an incident, Re-analyze / Stop / Dismiss, chat commands

Next to **Analysis** every incident shows the REAL state of its AI analysis (from the portal
AI queue, never a guess): **ANALYZING n MIN** (green, slow blink), **QUEUED #n** (blue),
**FINISHED** (orange), **NON-CONCLUSIVE** (white-grey: the AI ends every report with
`Verdict: conclusive|non-conclusive`), **FAILED** (red), **STOPPED** (grey).
FAILED and STOPPED are kept in the portal's memory — after a portal restart only saved reports remain.

Open an incident (click) for three small buttons — they are not on the closed card, so they are not hit by mistake:
- **⟳ Re-analyze** — a new analysis with the same question hydra-intake asks (any level);
  the report is saved like the automatic ones (`notified_to` = "manual re-analysis by <user>").
- **✕ Dismiss** (administrators) — the first click asks "Confirm dismiss?", the second hides the
  incident in Hydra only and stops its analysis; who/when go to `hydra.incident_dismissals`.
- **Close ↗** — opens the problem in Zabbix to close it there (Hydra never writes to Zabbix);
  Hydra sees the close at once, the incident disappears and its analysis stops.

Quick commands in any HolmesGPT chat, answered by the portal at once (no model):
`inc 180` (everything about Zabbix event 180), `an 180` (re-analyze), `stop 180` (stop its analysis), `help`.

### 52. AI analysis FAILED after ~10–25 minutes on a CPU model

On a local CPU model one step (the model reading the alert, tool results and instructions again)
can take more than 10 minutes. Earlier the portal and HolmesGPT gave up after 10 minutes of
silence. Now the only limit is `AI_MAX_RUN_MINUTES` (30) for the whole analysis, and alert
analyses on a CPU model run in **fast** mode (no planning phase: fewer, shorter steps;
`AI_ALERT_MODE`). While it runs, the incident shows the real progress: model step n of
`AI_MAX_STEPS`, what it does now, and the time since the last activity.
For analyses in a few minutes instead of tens of minutes: a GPU or a separate AI server.

### 53. Why did the AI analysis fail? (flight recorder)

Every analysis has a journal: each model step, how long the model thought, each tool with its
result size and time, how full the context is, and when HolmesGPT had to shorten the conversation.
- Running: the incident shows step n of `AI_MAX_STEPS`, what it does now, the last activity and
  the context ("context 11.2K / 16K tokens"); `hydra ai` shows the same per analysis.
- FAILED: the incident says **why** in plain words — context almost full (too much data for the
  model), the conversation had to be shortened, the step limit was reached, the model was thinking
  for N min without an answer (too slow / stuck), a tool did not answer, or the HolmesGPT error.
- Right after a failure Hydra asks the model a one-word question: "model alive: answered in 3 s",
  "did NOT answer — stuck or overloaded", or "NO model in memory (out of RAM?)".
- Chat command `inc <event>` shows the reason and the whole AI log.

### 54. Users: Settings is gone, or a new user cannot sign in

- **SETTINGS tab is not shown** → only super admins see it. Sign in as the installation `admin` (or a user with the Super admin role).
- **New user: "Incorrect username or password"** → wait 5 s (Authelia reloads users.yml) and type the password exactly as shown (copy it). Then: `hydra logs authelia | tail -20`.
- **"users.yml is not writable"** on the Users page → `hydra update` (it sets the file owner), then try again.
- **Forgot the admin password** → if it was changed in Settings → Users: `hydra admin-reset`, then `hydra update`. Then: `sudo cat /opt/hydra-aiops/secrets/authelia_local_admin_password; echo`. Portal users get a new one from **Reset** (Password column).

### 55. Inventory: import fails, or the AI does not know where the host is

- **"old Excel .xls format"** → open the file in Excel, Save As → Excel Workbook (.xlsx) or CSV.
- **"no column with device names"** → the first row must be the header (`name`, `ip`, …). Download the template in Settings → Inventory.
- **"table or permission missing"** → `hydra update` (local ClickHouse gets the new tables). External ClickHouse: re-run `out/clickhouse_init.sql` on the storage server.
- **Imported, but the incident shows no "Runs on:"** → the Zabbix host name must match the VM name, its DNS name, the short name (before the first dot) or its IP. Check: in the chat `inc <event id>` shows the inventory line. Portal log: `hydra logs portal | grep inventory`.
- **INVENTORY tile is yellow** → the import is older than `INVENTORY_MAX_AGE_DAYS` (14 days): upload a fresh RVTools export.

### 56. Skills: a change has no effect, or the editor cannot save

- **"runtime/skills is not writable"** → `hydra update` (it creates the folder and gives it to the portal).
- **The AI did not use my skill** → Settings → Skills → Edit → **Check rules** on that incident: it shows what Hydra knows (groups, templates, tags) and whether the rules match. Without rules the AI chooses only by the description — make the description say which alerts it is for.
- **"host not found in Zabbix"** in the test → the Zabbix host name differs from the name in the alert; use the alert name or inventory rules.
- **The skill is not in the SKILLS list on the right** → it is turned off (○ Off).
- **Logs:** `hydra logs portal | grep skill` (saves, tests, which skills were named for each alert).
- **Back to the original:** an edited standard skill → **Restore standard**; any older text → **Versions → Restore**.

### 57. Portal: the page is empty, says "Loading Hydra…", or looks old after an update

The portal page is one app file (`/ui/hydra-ui.js`, built from `ui/`).
- **Old look or old buttons after `hydra update`** → the browser still has the old files: **Ctrl+F5**.
- **"Loading Hydra…" stays** → JavaScript is off or blocked, or the file is missing on the server:
  `curl -sk -o /dev/null -w "%{http_code}\n" https://portal.<domain>/ui/hydra-ui.js` must give `200`
  (with a signed-in browser cookie it is easier to open the address in the browser). If it is `404`,
  run `hydra update` again (the built files come with the repository).
- **The page is empty and the browser console (F12) shows an error** → send the error text and
  `hydra logs portal | tail -50`. The previous version comes back with `hydra restore <file>`
  (a backup is made before every update: `hydra backup list`).
- **Changed something in `ui/src/` and nothing happened** → the server does not build the UI:
  run `cd ui && npm ci && npm run build` on a computer with Node, commit `config/portal/static/ui/`,
  then `hydra update`.

### 58. Unusual logs: no Log Pattern Alert, or too many

- **Never any card** → `hydra logs portal | grep "unusual logs"`:
  - `hydra.log_patterns_hourly` not available → the schema was not updated: `hydra update` (local ClickHouse) or rerun `clickhouse_init.sql` on the Storage server (it prints the command).
  - nothing printed → `LOG_ANOMALY=off` in `.env`, or no device has a full day of history yet (new devices are checked after 24 h).
- **Too many cards** → routine records: add words to `LOG_ANOMALY_IGNORE` (e.g. `CRON,session opened,Accepted publickey`); fewer surges: `LOG_ANOMALY_SURGE_RATIO=20`; new records only for errors: `LOG_ANOMALY_NEW_SEVERITY=3`. Then `hydra update`.
- **"New" although it is old** → the device did not send it in the last `LOG_ANOMALY_DAYS` days (raise to 14), or it changed its text; the card goes away by itself after about 2 hours.
- **Times look one hour off** → the check uses the arrival time, not the device clock; fix the device time zone (section on sending logs).

### 59. Memory: the AI does not use earlier cases

- **No *HYDRA · MEMORY* message on the card** → there is no earlier analysis of the same kind of alert yet (rated or not; the alert name must be the same apart from numbers). The *History* part (repeats, flapping, other hosts at the same time) needs only stored alerts: `HOST_HISTORY=on`. Stars and notes make the hints better (right vs. wrong).
- **Ratings are not saved** ("Not saved: …") → `hydra update` (the rating account or table is missing); external ClickHouse: rerun `clickhouse_init.sql`.
- **Check what was used:** `hydra logs portal | grep memory` → `memory: 3 earlier case(s) for event 501 (app-win-01): 401 5/5, …`.
- **A wrong hint keeps coming back** → rate that old analysis 1–2 stars with a note; it then goes to the AI as a warning instead of a hint. Off for all: `AI_MEMORY=off`, `hydra update`.
- **Only same-name cases, never "similar meaning"** → `hydra logs portal | grep "semantic memory"`:
  - `model nomic-embed-text is not in Ollama` → `hydra update` with internet (it downloads ~270 MB), or bring `models/ollama/` from an offline bundle;
  - external AI (`AI_MODE=external`) → there is no local Ollama: set `EMBED_URL` to an Ollama or OpenAI-compatible server with an embedding model, or leave it (by name only);
  - `N analysis(es) remembered` never appears → no analyses yet, or the embedding model does not answer (every analysis becomes a vector within a few minutes).
- **Similar-meaning cases that are not similar** → raise `AI_MEMORY_MIN_SIMILARITY` (e.g. `0.8`); too few → lower it (e.g. `0.65`). `hydra update`.

### 60. Settings → Unusual logs (Drain3): "cannot save"

The portal keeps these values in `runtime/portal/`. Created by `hydra update` (folder owned by the
portal user 65534). After the update, Ctrl+F5 and Save again. Check: `ls -ld /opt/hydra-aiops/runtime/portal`.

### 61. `hydra selftest` reports a failure

The line above `✗` names the test and the reason (file and line, or the route). Nothing was changed by the test.
- **After `hydra update`** → run `hydra update` again (a half-finished pull), then `hydra selftest`.
- **`skipped`** levels are not failures (a tool such as Node or a test ClickHouse is not installed — that is expected on the server).
- **A security test fails** → a config file was changed by hand on the server (`git -C /opt/hydra-aiops status`); `git diff` shows what.
- Details and the table of typical messages: [testing.md](testing.md#4-when-a-test-fails).

### 62. Email: `hydra test email` fails (Gmail and other SMTP)

`hydra test email <address>` sends one email from the portal with Hydra's settings and names the problem:
- **"refused the sign-in" (535)**:
  * With Gmail, the password must be the 16-letter **App Password**, not the normal Gmail password.
  * 2-Step Verification must be on before myaccount.google.com/apppasswords offers one.
  * Enter it again in `./install.sh` → 1 → Email. The installer asks for it right after the SMTP user and removes the spaces.
- **"not reachable"**: the firewall or DNS does not let the server reach `SMTP_HOST:SMTP_PORT` (Gmail: `smtp.gmail.com:587`).
- **"TLS problem"**: port and encryption do not match. 587 = STARTTLS (`TLS`), 465 = `SSL`.
- **Sent, but nothing in the inbox**: look in Spam. With Gmail, the sender must be the Gmail address itself.

### 63. Load test: `hydra loadtest` refuses, or no LOAD TEST cards arrive

- **"Load test refused: … Super admin" / "can also change other host groups"**: the token belongs to the wrong
  user. The load test user needs **Admin role** and a user group with Read-write on `Hydra loadtest` only
  ([loadtest.md](loadtest.md#3-one-time-setup-in-the-test-zabbix)).
- **"… hosts that are not load test hosts"**: someone put a real host into `Hydra loadtest`. Move it out.
- **"Pool overlaps with other one on this address space"**: fixed in `hydra update`. The command now picks a free
  network itself.
- **No LOAD TEST cards in INCIDENTS, and SYNC says "… on hosts the read-only token cannot see"**: Hydra's own
  read-only Zabbix user has no Read on `Hydra loadtest`. Zabbix then sends it nothing for those hosts and hides them
  from the sync. Add the group with Read to that user's user group
  ([loadtest.md](loadtest.md#3-one-time-setup-in-the-test-zabbix), step 5). `hydra loadtest check` warns about it.
- **No LOAD TEST cards in INCIDENTS** (the token sees the group): check the Zabbix action "Hydra AI triage" (Alerts → Actions → Trigger
  actions). It must not have a host group condition that leaves out `Hydra loadtest`, and its lowest severity
  decides what reaches Hydra.
- **Logs from test hosts do not arrive**: the firewall on the Hydra server may block port 514 from Docker
  networks. `hydra loadtest report` shows how many were sent and stored.
- **Stuck test problems after a crash**: `hydra loadtest resolve`.

### 64. Cloud AI: `hydra ai cloud` fails, or analyses stop with "limit reached"

- **"The cloud did not answer with models"**: wrong key or URL, or no internet. Create a new key in Google AI
  Studio and run `hydra ai cloud` again.
- **"cloud AI daily limit reached" / "busy: no free request slot"**: the brake (`AI_CLOUD_RPD`, `AI_CLOUD_RPM`)
  protects a free plan. Wait, or lower the load (`LOADTEST_AI_MAX`).
- **"cloud model … is not offered"** on the map: the provider renamed or removed the model. Run `hydra ai cloud` and
  pick one from the list.
- **Back to the local model**: `hydra ai local`. Nothing else changes.

### 65. A password is lost: which command helps

**Tools without a password of their own.** The portal, NetBox and Superset sign people in through
the Hydra sign-in (Authelia), with the same user and password. No separate command is needed.

**Sign-in problems:**

| Problem | Command |
|---|---|
| The installation `admin` forgot the password set in the portal | `hydra admin-reset`, then `hydra update` |
| A portal user forgot the password | Settings → Users → **Reset** (Password column) |
| A lost phone for two-factor sign-in (2FA) | `hydra 2fa reset <user>`; registration code: `hydra 2fa code` |

Show a password on the server (never paste it into a chat):

```bash
sudo cat /opt/hydra-aiops/secrets/authelia_local_admin_password; echo
```

**Keys and passwords you enter yourself:** the Zabbix token, the NetBox token, the LDAP bind password
and the SMTP (Gmail App Password) password. Enter them again with `hydra setup` (option 4) or
`sudo ./install.sh` (option 1).

**Internal passwords: do not touch them.** These are the passwords of the databases, Redis, ClickHouse
and Vector, and the keys between the services (`pg_*`, `ch_*`, `redis_password`, `vector_ingest_password`,
`holmes_api_key`, …). `hydra update` never changes an existing one. If one is
deleted, `hydra update` creates a new one, **but the database still expects the old one**, and those
services stop working. There is no simple command for this: the password must also be changed in the
database itself ([configuration.md §4](configuration.md#4-secrets--all-secrets), "Generated DB password").
Restoring the file from a backup (`hydra backup list`) is the easiest way back.

### 66. Tunnel to the AI server: not connected, or the model does not answer

Start with `hydra tunnel` on Hydra and `journalctl -u hydra-tunnel -n 30 --no-pager` on the AI server
([llm-tunnel.md](modules/llm-tunnel.md)).

| What you see | Cause | Fix |
|---|---|---|
| AI server log: `connection refused` / `i/o timeout` | the forward on Hydra's site firewall is missing, or allows another source | from the AI server: `timeout 10 bash -c '</dev/tcp/<public host>/<port>' && echo OPEN`; ask the network team for `LLM_TUNNEL_PUBLIC_HOST:LLM_TUNNEL_PORT` → this server, same port |
| `hydra tunnel`: container not created / exited | `LLM_TUNNEL` off, or `hydra update` not run after option 1 | `./install.sh` → option 1 → *AI model* → *through a tunnel*; `hydra logs llm-tunnel` |
| AI server log: `Invalid fingerprint` | Hydra's key changed (`secrets/llm_tunnel_key` new) or it reached another server | `hydra tunnel client` and run the new script on the AI server |
| AI server log: `unable to authenticate` | the account changed (`secrets/llm_tunnel_users` new) | the same: a new script from `hydra tunnel client` |
| Hydra log: `access to 'R:…' denied` | the AI server asks for another listener than `0.0.0.0:18000` (an old or hand-made service) | run the script from `hydra tunnel client` again |
| Connected, but *Model does not answer* | vLLM is not running, or `LLM_TUNNEL_TARGET` is wrong | on the AI server: `curl -s http://<target>/v1/models`; fix `LLM_TUNNEL_TARGET` with option 1, new script |
| Model answers, analyses say *model not found* | `AI_LLM_MODEL` differs from the AI server's model id | `hydra tunnel` lists the ids; type the exact one in option 1 |
| Hydra moved (new IP, new site, other port) | the AI server still connects to the old address | option 1 with the new values, the new forward from the network team, `hydra tunnel client` → new script |

## The portal answers "requests must come through Traefik"

The portal believes a request only with Traefik's `X-Hydra-Proxy` header (audit P1-04). In the browser this means
Traefik did not add it: `runtime/traefik/proxy-key.yml` is missing or old. `sudo hydra update` writes it again from
`secrets/proxy_key` (Traefik reads it again by itself). A script or another container that calls `portal:8080`
directly is refused on purpose; `/healthz` and `/internal/*` (with the API key) keep working.

