// UI logic without a browser: Markdown (AI text is never HTML), incident logic, formatting.
// Run: cd ui && npm test   (node --test, no extra packages)
import { test } from "node:test";
import assert from "node:assert/strict";
import { parse, inline } from "../src/lib/markdown.js";
import { incType, incCause, skillFor, aiWaitText, setAiFloor, autoQuestion, incidentChat, archiveChat, zabbixEventUrl,
  aiChip, aiProgress, logxText, isHydraCheck, sevOf } from "../src/lib/incidents.js";
import { durShort, ageText, nfmt, kTok } from "../src/lib/format.js";

test("markdown: AI text with HTML stays text", () => {
  const b = parse('<script>alert(1)</script>\n<img src=x onerror=alert(1)> **bold** `code`');
  assert.equal(b.length, 1);
  assert.equal(b[0].t, "p");
  const flat = b[0].lines.flat().map((p) => p.v).join("");
  assert.ok(flat.includes("<script>alert(1)</script>"), "kept as plain text, drawn as a text node");
  assert.deepEqual(inline("a **b** `c`").map((p) => p.t), ["text", "bold", "text", "code"]);
});

test("markdown: headings, lists, tables, code", () => {
  const b = parse("## Cause\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```\nshow run\n```\n1. first");
  assert.deepEqual(b.map((x) => x.t), ["h", "list", "table", "pre", "list"]);
  assert.equal(b[2].rows[0][1][0].v, "2");
  assert.equal(b[3].code, "show run");
  assert.equal(b[4].ordered, true);
});

test("incident type, cause and skill follow the alert text", () => {
  const sw = { host: "access-sw-17", name: "Interface Gi1/0/24(): Link down", severity: "disaster" };
  assert.equal(incType(sw).label, "Network Alert");
  assert.equal(incCause(sw), "Interface / link down");
  assert.equal(skillFor(sw), "l2_network");
  assert.equal(skillFor({ host: "db-01", name: "Unusual: CPU far above usual for this hour" }), "metric_anomaly");
  assert.equal(skillFor({ host: "ups-a1", name: "UPS on battery" }), "power_cooling");
  assert.equal(skillFor({ host: "app-01", name: "/var: Disk space is low" }), "disk_space");
  assert.deepEqual(autoQuestion(sw).skills, ["l2_network", "cross_correlation"]);
});

test("Hydra checks: silent source and unusual logs", () => {
  const lx = { kind: "logx", host: "sw01", name: "New kind…", logx: { kind: "new", template: "PS <*> failed", days: 7,
    severity_name: "crit", examples: ["PS 2 failed"], variants: 1 } };
  assert.ok(isHydraCheck(lx) && isHydraCheck({ kind: "silent" }) && !isHydraCheck({ kind: "" }));
  assert.equal(incType(lx).label, "Log Pattern Alert");
  assert.equal(incCause(lx), "New kind of log record");
  assert.match(logxText(lx), /did not send in the last 7 days/);
  const chat = incidentChat(lx);
  assert.equal(chat.suggestions.length, 3);
  assert.ok(chat.keepSuggestions);
  assert.match(chat.context, /hydra\.log_patterns_hourly/);
  assert.equal(aiChip({ ...lx, ai_status: undefined }), null);
});

test("AI state texts tell the truth", () => {
  assert.match(aiWaitText({ ai_status: "queued", ai_pos: 2 }), /#2/);
  assert.match(aiWaitText({ ai_status: "failed", ai_msg: "timeout" }), /timeout/);
  assert.match(aiWaitText({ severity: "warning" }), /No AI analysis is running/);
  assert.match(aiWaitText({ severity: "information" }), /runs from Warning up/);
  setAiFloor("high");
  assert.match(aiWaitText({ severity: "average" }), /runs from High up/);
  setAiFloor("warning");
  const p = aiProgress({ ai_step: 3, ai_max: 15, ai_idle: 700, ai_phase: "tools", ai_tool: "zabbix_request" });
  assert.equal(p.pct, 20);
  assert.equal(p.live, false);
  assert.match(p.text, /reading Zabbix/);
  assert.equal(sevOf("nonsense").label, "NOT CLASSIFIED");
});

test("chat context: incident first, earlier analysis shortened", () => {
  const x = { id: "48213", host: "sw", name: "Link down", severity: "high", started_ts: 1, ai_analysis: "x".repeat(5000), ai_ts: 5 };
  const c = incidentChat(x);
  assert.match(c.context, /event 48213/);
  assert.ok(c.context.length < 2200, "the earlier analysis is shortened");
  assert.equal(c.seed[1].kind, "ai");
  const a = archiveChat({ id: "1", host: "h", name: "n", state: "resolved", started: 1, last: 99 }, { analysis: "" });
  assert.equal(a.seed[1].kind, "wait");
});

test("Zabbix link only with a trigger, values encoded", () => {
  assert.equal(zabbixEventUrl("https://z/zabbix/", { id: "5", trigger_id: "" }), "");
  assert.equal(zabbixEventUrl("https://z/zabbix/", { id: "5&x", trigger_id: "7" }), "https://z/zabbix/tr_events.php?triggerid=7&eventid=5%26x");
});

test("formatting", () => {
  assert.equal(durShort(42), "42 s");
  assert.equal(durShort(187), "3 min 07 s");
  assert.equal(ageText(7300), "2 h 1 min");
  assert.equal(nfmt(1_240_000), "1.2 M");
  assert.equal(nfmt(98_000), "98k");
  assert.equal(kTok(12345), "12.3K");
});
