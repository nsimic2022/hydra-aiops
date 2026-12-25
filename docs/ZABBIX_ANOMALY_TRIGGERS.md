# Unusual metrics in Zabbix (baseline and anomaly triggers)

Hydra finds **unusual logs** by itself (*Log Pattern Alert*, see CONFIGURATION → "Unusual logs").
For **metrics** (CPU, memory, traffic, response time) the right place is Zabbix: it already stores
hourly trends and has functions that compare a value with **its own history**. Nothing is installed
on Hydra — these triggers send normal alerts to Hydra, and the AI has a skill for them (`metric_anomaly`).

A fixed limit ("CPU > 90 %") misses two things this catches:
- a value that is normal in general but **not for this hour** (CPU 60 % at 03:00 when it is usually 10 %);
- a value that **dropped** (core uplink traffic falls to 5 % of the usual for a Tuesday 10:00).

---

## 1. The three functions (Zabbix 6.0 and later; 7.4 checked)

All three read **trends** (hourly averages), so:
- the trigger is evaluated **once per hour** (the smallest unit of the time shift, `now/h`); an alert can come up to an hour after the change;
- the item needs history: at least the number of seasons you compare with (e.g. 14 days, 4 weeks);
  a new host or item has no baseline yet — the trigger stays OK or Unknown until it has;
- items must keep trends (the default *Trend storage period* of 365 days is fine).

| Function | Returns | Use it for |
|---|---|---|
| `baselinewma(/host/key,1h:now/h,"d",7)` | the **usual value** for the last full hour: the weighted average of the same hour on the 7 days before (`"w"` = same hour of the same weekday, previous weeks) | rises and drops with a clear factor (2× more, 70 % less) |
| `baselinedev(/host/key,1h:now/h,"d",14)` | **how many standard deviations** the last full hour is from the same hour of the 14 days before | "statistically unusual", either direction |
| `trendstl(/host/key,7d:now/h,6h,1d,3,"mad")` | the **share (0–1) of unusual hours** in the last 6 h, after removing the daily pattern of the last 7 days (3 deviations, MAD) | a changed **shape** over several hours, noisy metrics |

`trendavg(/host/key,1h:now/h)` (the average of the last full hour) is used next to them to compare and
to set a floor, so tiny values do not alarm (1 % → 3 % CPU is "3×" but not a problem).

---

## 2. Hydra convention (please keep it)

| What | Value | Why |
|---|---|---|
| Name | starts with **`Unusual:`** | Hydra and the AI recognise it (skill rule) |
| Tag | **`hydra` = `anomaly`** | the skill `metric_anomaly` is chosen by this tag |
| Severity | **Warning** (Average for important services) | Hydra shows Warning and up; the AI analyses High/Disaster by itself — for these, open the card and use **Re-analyze**, or give the most important ones **High** |
| Manual close | allowed | an engineer can close a known/expected one |

---

## 3. Ready recipes

In the expressions below, `TEMPLATE` is the template name (e.g. `Linux by Zabbix agent`) and `KEY`
the item key. Each expression is one line: copy it whole, replace TEMPLATE and KEY, done.

Example (recipe A, CPU on all Linux hosts):
```
trendavg(/Linux by Zabbix agent/system.cpu.util,1h:now/h) > 2 * baselinewma(/Linux by Zabbix agent/system.cpu.util,1h:now/h,"d",7) and trendavg(/Linux by Zabbix agent/system.cpu.util,1h:now/h) > 50
```

### A. Far above the usual for this hour (CPU, memory, connections)
```
trendavg(/TEMPLATE/KEY,1h:now/h) > 2 * baselinewma(/TEMPLATE/KEY,1h:now/h,"d",7) and trendavg(/TEMPLATE/KEY,1h:now/h) > 50
```
Name: `Unusual: CPU far above usual for this hour on {HOST.NAME}` — 2× the usual and at least 50 (%).

### B. Far below the usual for this weekday and hour (traffic, transactions)
```
trendavg(/TEMPLATE/KEY,1h:now/h) < 0.3 * baselinewma(/TEMPLATE/KEY,1h:now/h,"w",4) and baselinewma(/TEMPLATE/KEY,1h:now/h,"w",4) > 10000000
```
Name: `Unusual: traffic dropped on {HOST.NAME} {#IFNAME}` — below 30 % of the usual for this weekday
and hour over 4 weeks, only where the usual is above 10 Mbit/s (traffic items are in bps).

### C. Statistically unusual (either direction)
```
baselinedev(/TEMPLATE/KEY,1h:now/h,"d",14) > 4
```
Name: `Unusual: {ITEM.NAME1} far from its usual value on {HOST.NAME}` — 4 standard deviations from the
same hour of the last 14 days. Start with 4; 3 alarms more often.

### D. Unusual shape over hours (noisy metrics, response times)
```
trendstl(/TEMPLATE/KEY,7d:now/h,6h,1d,3,"mad") >= 0.5
```
Name: `Unusual: {ITEM.NAME1} pattern changed on {HOST.NAME}` — at least half of the last 6 hours are
unusual compared with the daily pattern of the last week.

### Which key, which recipe

| Metric | Typical key (standard templates) | Recipe |
|---|---|---|
| CPU (Linux, Windows) | `system.cpu.util` | A |
| Memory (Linux) | `vm.memory.utilization` | A (floor 70) |
| Ping response time | `icmppingsec` | D |
| Interface traffic, Linux agent | `net.if.in["{#IFNAME}"]` (trigger **prototype**) | B |
| Interface traffic, SNMP devices | `net.if.in[ifHCInOctets.{#SNMPINDEX}]` (trigger **prototype**) | B |
| Web scenario response time | `web.test.time[<scenario>,<step>,resp]` | D |
| Anything else (sessions, queue length, DB connections) | from *Monitoring → Latest data* | A or C |

Keys differ between template versions: open **Monitoring → Latest data**, filter the host, and copy the
key from the item you want. For items created by discovery (interfaces, disks) the trigger goes into
the discovery rule as a **trigger prototype**, with the `{#…}` macro in the key.

---

## 4. Adding one (Zabbix 7.4)

1. **Data collection → Templates** → open the template (e.g. *Linux by Zabbix agent*).
   For discovered items: **Discovery** → the rule (e.g. *Network interface discovery*) → **Trigger prototypes**.
2. **Create trigger** (or *Create trigger prototype*):
   - **Name:** `Unusual: …` (section 3)
   - **Severity:** Warning
   - **Expression:** paste the recipe, with your template name and key
   - **Tags** tab: `hydra` = `anomaly`
   - optional **Allow manual close**
3. **Add**. The hosts with this template get it at once; the first evaluation is at the next full hour.

Only a few important hosts? Add the trigger on the **host** instead (*Data collection → Hosts → Triggers*),
with `/hostname/KEY` in the expression.

**Template updates:** when you later import a newer version of an official template with *Delete missing*
for triggers, your added triggers are removed — import without *Delete missing*, or keep this page and
add them again.

---

## 5. What happens in Hydra

1. The trigger fires → the Zabbix action "Hydra AI triage" (condition ≥ Warning) sends it to Hydra.
2. **INCIDENTS** shows it like any alert. The question for the AI names the skill `metric_anomaly`
   (rule: tag `hydra:anomaly` or the word *Unusual* in the name): the AI compares the value with the
   same hours on earlier days and weeks, looks for planned work, other problems and log records that
   started at the same time, and says whether it is a real problem, an expected job or a weak baseline.
3. Warning/Average are not analysed automatically — open the card and press **Re-analyze** (or ask in the chat).
4. Rate the analysis with the stars and a short note: the next unusual alert of the same kind gets it
   (memory of earlier cases).

---

## 6. Tuning

| Too many | Do |
|---|---|
| alarms every night at the same hour | a regular job (backup, batch): use the weekly season (`"w"`, 4) or a maintenance window |
| alarms on tiny values | raise the floor (`and trendavg(...) > N`) |
| statistical recipe too sensitive | `baselinedev … > 4` → `> 5`, or 14 → 28 days |
| holidays, migrations | a maintenance period in Zabbix (the AI also checks maintenance first) |

| Too few | Do |
|---|---|
| a real drop was not caught | factor 0.3 → 0.5 (recipe B), fewer weeks (4 → 3) |
| it came too late | trend functions are hourly by design; for minutes use a normal trigger on history (`avg(/host/key,10m)`) |

References: Zabbix manual → *Trigger functions → Trend functions* (baselinedev, baselinewma, trendstl, trendavg).
