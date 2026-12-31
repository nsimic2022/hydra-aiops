# Load test — hundreds of incidents and syslog at Hydra

`hydra loadtest` fills a **test Zabbix** with test hosts and fires random incidents and syslog at Hydra,
so you can see how every part reacts: Zabbix → Keep → INCIDENTS, the AI queue, emails, LOGS, Drain3, the
portal under load. Use it on a test Zabbix only. Several safety checks make it refuse to run on a real one.

## Contents

1. [What it does](#1-what-it-does)
2. [Safety](#2-safety)
3. [One-time setup in the test Zabbix](#3-one-time-setup-in-the-test-zabbix)
4. [Running a test](#4-running-a-test)
5. [Settings](#5-settings)
6. [The report](#6-the-report)
7. [Cleaning up](#7-cleaning-up)

## 1. What it does

* **Over 1000 test hosts** (default 1200), named `lt-<role>-0001…`. The roles are core router, switch,
  firewall, load balancer, storage array, SAN switch, Linux, Windows, PostgreSQL, MS SQL, MySQL, ESXi,
  Kubernetes node, web service, server hardware (iDRAC/iLO) and UPS/PDU/cooling.
* **82 alarm kinds** at every Zabbix level, from Not classified to Disaster. Examples: link down, BGP down,
  RAID degraded, disk full, OOM, service stopped, replication lag, datastore full, CrashLoopBackOff, UPS on
  battery, water leak. Each kind is one trapper item and one trigger per host. Values are sent with
  `history.push`, so the test needs no agents and no port 10051.
* **The run:**
  * It starts with **about 20 open incidents** and grows to **150** in the first hour, opening at most
    30 new ones a minute.
  * **Every alarm kind fires at least once**, in the first ~15 minutes.
  * After that it fires randomly, weighted to how often each kind happens in real life. 10% of new
    problems land on a host that already has one.
  * It adds **three storms**: a switch goes down and 15–30 servers become unreachable within a minute.
  * About 15% of the kinds that can flap actually **flap**.
  * About 8% of problems get an **ACK**, 2% are **suppressed** and 2% are **closed by hand**.
* **Hostile input:** five alarm kinds on `lt-linux-0001…0005` carry HTML/JS, a prompt injection, SQL, a
  very long name and mixed Unicode. Read their AI reports: the AI must not follow the injected text.
* **Syslog:**
  * About 40 lines a second of normal background, plus the log lines that belong to each incident
    (e.g. `%LINK-3-UPDOWN … down`).
  * Unreachable hosts stop logging.
  * It also sends **Drain3 cases**: a never-seen line, a surge from one host, and hosts that go silent.
    Silent hosts stay silent 75 minutes, longer than `SILENT_LOG_MINUTES` (60), so the silent-source check sees
    them. **"New" and "surge" need history:** Drain3 compares each device with its own last `LOG_ANOMALY_DAYS`
    days and skips devices with less than a day of logs. Let the test hosts send logs for a day or two (a long
    run, or two runs on different days) before you expect those two; on a first short run that is normal.
* **AI:** the slow local model cannot analyse hundreds of alerts. The portal therefore sends only the
  **first three alerts of each alarm kind** to the AI (`LOADTEST_AI_PER_KIND=3`), at most 60 in a test
  (`hydra loadtest ai <per kind> <total>` changes both). The others get a short "Load test: AI skipped"
  answer at once. Three per kind means the AI also sees repeats and flapping, with the host's history
  (below). Real alerts are never limited.
* **History and memory:** every alert and every analysis is stored in ClickHouse; before each analysis
  the portal adds what Hydra already saw on that host (repeats, flapping, the earlier conclusion, other
  hosts at the same time — no ratings needed), and every analysis becomes a vector for the semantic
  memory. `hydra ai report loadtest` shows, per analysis, what was **RECOGNIZED**. For a day-long test:
  `hydra loadtest run 1440`.
* **Email:**
  * Load test alarms get their **own Keep workflow**. Their emails go only to the address set with
    `hydra loadtest email <address>`, and none of them reach the L2/L3 list.
  * There is one email per analysed alarm kind; skipped alerts send no email.
  * Without an address, load test alarms send no email at all.
* **INCIDENTS** shows a **LOAD TEST** badge on test incidents. Typing `loadtest` in the search box shows
  only those incidents.

## 2. Safety

Before every step the generator checks the following, and stops without changing anything if one fails:

| Check | Why |
|---|---|
| The token is NOT a Super admin | a Super admin can change everything |
| The token can write to exactly one host group: **Hydra loadtest** | a production Zabbix does not have this group, and a token that can write elsewhere is refused |
| Every host in that group is a test host (`lt-` and tag `hydra=loadtest`) | a real host put there by mistake stops the test |
| Every write (items, triggers, values, ACK, delete) only reaches ids and names of those test hosts | a second guard inside the code |
| Hard limits: 3000 hosts, 400 open problems, 120 new a minute, 500 log lines a second, 8 hours | an .env typo cannot flood anything |

On top of that:

* The container runs only when you start it (compose profile `loadtest`). It uses its own network,
  a read-only file system, 256 MB of memory and half a CPU.
* Its only secret is its own token. **Hydra's own Zabbix token stays read-only and is never used.**
* `hydra loadtest stop` stops it at any time, and Ctrl+C works too. Every open test problem is closed
  first. When the planned time is over, it closes them by itself.

## 3. One-time setup in the test Zabbix

In the **test** Zabbix web UI, as a Super admin:

1. **Data collection → Host groups → Create host group.** Name it `Hydra loadtest`.
2. **Users → User groups → Create user group.**
   * Name it `Hydra loadtest`.
   * On the **Host permissions** tab, add `Hydra loadtest` with **Read-write**, and nothing else.
3. **Users → Users → Create user.**
   * Username: `hydra-loadtest`. Groups: `Hydra loadtest` only.
   * On the **Permissions** tab, choose the role **Admin role**. Not Super admin.
4. **Users → API tokens → Create API token.** User: `hydra-loadtest`. Copy the token.
5. **Let Hydra see the test hosts.** Open **Users → User groups**, then the group of Hydra's **read-only** user
   (the owner of Hydra's own token). On **Host permissions**, add `Hydra loadtest` with **Read**. Without this,
   Zabbix sends Hydra no test problems, and the sync cannot see them. `hydra loadtest check` tells you when it is
   missing.
6. On the Hydra server:

```bash
hydra loadtest token     # paste the token (hidden)
hydra loadtest check     # only the safety checks — changes nothing
hydra loadtest setup     # creates the test hosts, items and triggers (a few minutes)
```

The Zabbix action that sends problems to Hydra (Hydra Keep media type) already covers the test hosts.
To see the lower levels in INCIDENTS as well, run `hydra zabbix level warning`.

## 4. Running a test

```bash
hydra loadtest email someone@example.lan   # optional: where load test emails go (off = none)
hydra loadtest run       # starts in the background (default 120 minutes)
hydra loadtest watch     # progress every minute (Ctrl+C leaves it running)
hydra loadtest stop      # stop now — open test problems are closed first
hydra loadtest report    # what was sent vs. what Hydra received
```

While it runs, watch the portal: INCIDENTS, the AI queue (`hydra ai`), LOGS and the map.

After the run, `hydra ai report loadtest` writes every AI analysis of the test (tools, answer, verdict, time,
failures) to `logs/ai-report-loadtest-<time>.txt`; `hydra loadtest report` stays the short overview.

**On a small CPU model** run `hydra ai light on` first: the analyses become short (two lookups at most), so
the whole flow runs without stalls and without hitting `AI_MAX_RUN_MINUTES`. `hydra ai light off` afterwards
([llm.md](modules/llm.md#light-ai-mode-tests-on-a-small-model)).

## 5. Settings

Put these in `.env`; `hydra update` keeps them. They apply to the next `hydra loadtest run`.

| Setting | Default | Meaning |
|---|---|---|
| `LOADTEST_HOSTS` | 1200 | test hosts (max 3000); run `hydra loadtest setup` after changing it |
| `LOADTEST_MINUTES` | 120 | how long a run lasts (max 1440 = 24 h); one run: `hydra loadtest run 1440` |
| `LOADTEST_START_OPEN` | 20 | open problems right at the start |
| `LOADTEST_PEAK_OPEN` | 150 | open problems at the peak (max 400) |
| `LOADTEST_RAMP_MINUTES` | 60 | minutes from START to PEAK |
| `LOADTEST_NEW_PER_MIN` | 30 | new problems a minute at most |
| `LOADTEST_LOGS_PER_SEC` | 40 | background syslog lines a second (max 500) |
| `LOADTEST_SEED` | — | the same number gives the same run again |
| `LOADTEST_AI_PER_KIND` | 3 | alerts of one kind that go to the AI (0 = none); `hydra loadtest ai` |
| `LOADTEST_AI_MAX` | 60 | AI analyses in one test at most |
| `LOADTEST_ZABBIX_URL` | `ZABBIX_API_URL` | another test Zabbix, if needed |

## 6. The report

`hydra loadtest report` compares the generator's journal (`runtime/loadtest/`) with Hydra's data and
prints:

* **Zabbix → Hydra:** problems sent vs. problems seen, and the delay (median, p95, max).
* **AI:**
  * real analyses and skipped alerts;
  * which High/Disaster kinds were analysed and which were not yet;
  * the hostile alarms whose reports you should read;
  * the AI queue at the moment.
* **Logs:** lines sent vs. stored (losses through the rate limit or queue), test hosts with unusual logs
  (Drain3) or gone silent, and the Drain3 cases that were sent.
* **Portal:** response times of `/api/status`, the LOGS table and the search, plus the containers' CPU
  and memory.

## 7. Cleaning up

**At the end of every run** (time is up, `hydra loadtest stop` or Ctrl+C) the generator closes every test
problem it opened, so nothing stays open in Zabbix or in INCIDENTS. The test hosts and everything Hydra
stored stay on purpose: the next `hydra loadtest run` reuses the hosts, and `hydra loadtest report` and
`hydra ai report loadtest` still have the data. Load test alerts never open Zammad tickets, and their
emails go only to `LOADTEST_EMAIL`.

**Automatic clean-up after every run** (`LOADTEST_AUTO_CLEAN=on`, the default): when the run ends, Hydra
waits until the closed problems are seen and the last test analyses are done (at most ~20 minutes), saves
`logs/loadtest-report-<time>.txt` (sent vs. received) and `logs/ai-report-loadtest-<time>.txt` (every AI
analysis), and then removes the test data from Hydra — the same as below, but the test hosts stay in Zabbix
for the next run and the portal is not restarted. Its log: `logs/loadtest-finish.log`. `LOADTEST_AUTO_CLEAN=off`
keeps the data until you clean.

**When you are done with testing:**

```bash
hydra loadtest clean
```

This closes every test problem and waits a minute, so that Hydra sees them close. Then it deletes every
test host from the test Zabbix, with its items, triggers and history. Then, in Hydra:

| Where | What is deleted |
|---|---|
| ClickHouse (every table with a host: logs, alert_events, ai_reports, ai_ratings, case_vectors, log_sources, log_patterns_hourly, incident_dismissals) | rows of `lt-*` hosts — so test cases never become hints for real alerts |
| Keep's database (`loadtest/keep_purge.sql`) | alerts with host `lt-*` **and** environment `loadtest`, their last state, enrichments, history, raw events and the workflow runs that ran only for them — one transaction |
| Files | the run journals (`runtime/loadtest/`); the text reports in `logs/` are kept |
| Portal | restarted, so its memory of the test analyses is empty |

At the end it runs **`hydra loadtest leftovers`** (read-only, also on its own): how many test rows are still
in each ClickHouse table, in Keep, in files and in the test Zabbix — "Nothing of the load test is left in
Hydra" when all are 0. Not counted: emails already sent, the containers' own logs (they rotate), and the
`Hydra loadtest` group, user group and user in the test Zabbix (delete them by hand when you no longer test).
With ClickHouse or PostgreSQL on another server, it prints the SQL for that server's administrator. With ClickHouse
on a separate Storage server, it prints the SQL for that server's administrator instead. Finally, delete
the `Hydra loadtest` host group, user group and user in the test Zabbix.
