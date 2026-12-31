// LOGS table: what is suspicious on a machine, when, how many; filter and order.
import { test } from "node:test";
import assert from "node:assert/strict";
import { suspect, logRows, isSuspicious, clock, logCounts, tileOf } from "../src/lib/logrows.js";

const now = Date.UTC(2026, 11, 25, 12, 0, 0);
const s = now / 1000;
const quiet = { host: "q-01", ip: "10.20.0.1", err: 0, warn: 0, lines: 10, kinds: 3, last_ts: now - 5000, top: null };

test("logrows: a detector finding comes first and says what, when, how many", () => {
  const x = { ...quiet, host: "sw", err: 1, finding: { kind: "surge", template: "link flap", severity: 3, recent: 900,
    per_hour_now: 800, per_hour_usual: 2, first_ts: s - 1800, days: 7 },
    top: { record: "other", n: 1, severity: 3, first_ts: s - 60, last_ts: s - 60 } };
  const r = suspect(x, now);
  assert.deepEqual([r.label, r.text, r.count, r.note, r.rank, r.tone], ["SURGE", "link flap", "800/h", "usually 2/h", 0, "bad"]);
  assert.match(r.when, /^since \d\d:\d\d$/);
  assert.equal(r.whenNote, "30 min");
  const n = suspect({ ...quiet, finding: { kind: "new", template: "PS fail", severity: 2, recent: 3, first_ts: s - 60, days: 7 } }, now);
  assert.deepEqual([n.label, n.count, n.note], ["NEW KIND", "3×", "never in the last 7 days"]);
  const st = suspect({ ...quiet, finding: { kind: "stop", template: "backup ok", severity: 6, per_hour_usual: 12, first_ts: s - 7200, days: 7 } }, now);
  assert.deepEqual([st.label, st.count, st.note, st.rank, st.tone], ["STOPPED", "0", "usually 12/h", 1, "warn"]);
});

test("logrows: errors, warnings, silent, quiet", () => {
  const e = suspect({ ...quiet, err: 4, top: { record: "disk error", n: 4, severity: 3, first_ts: s - 600, last_ts: s - 120 } }, now);
  assert.deepEqual([e.label, e.text, e.count, e.rank], ["ERRORS", "disk error", "4×", 2]);
  assert.match(e.when, /^\d\d:\d\d – \d\d:\d\d$/);
  assert.equal(e.whenNote, "last 2 min ago");
  const w = suspect({ ...quiet, warn: 2, top: { record: "ssh fail", n: 2, severity: 4, first_ts: s - 60, last_ts: s - 60 } }, now);
  assert.deepEqual([w.label, w.rank], ["WARNINGS", 4]);
  const si = suspect({ ...quiet, silent: true, last_ts: now - 2 * 3600 * 1000 }, now);
  assert.deepEqual([si.label, si.rank, si.whenNote], ["SILENT", 3, "2 h 0 min ago"]);
  assert.equal(suspect(quiet, now).rank, 9);
  assert.equal(isSuspicious(quiet), false);
});

test("logrows: suspicious only by default, most serious first, search by host or IP", () => {
  const hosts = [
    quiet,
    { ...quiet, host: "warn-01", ip: "10.20.0.2", warn: 1, top: { record: "w", n: 1, severity: 4, first_ts: s, last_ts: s } },
    { ...quiet, host: "err-01", ip: "10.20.0.3", err: 1, top: { record: "e", n: 1, severity: 3, first_ts: s, last_ts: s } },
    { ...quiet, host: "new-01", ip: "10.20.0.4", finding: { kind: "new", template: "t", severity: 2, recent: 1, first_ts: s, days: 7 } },
  ];
  assert.deepEqual(logRows(hosts, { now }).map((r) => r.x.host), ["new-01", "err-01", "warn-01"]);
  assert.equal(logRows(hosts, { only: "all", now }).length, 4);
  assert.deepEqual(logRows(hosts, { only: "all", sort: "host", now }).map((r) => r.x.host), ["err-01", "new-01", "q-01", "warn-01"]);
  assert.deepEqual(logRows(hosts, { q: "10.20.0.3", now }).map((r) => r.x.host), ["err-01"]);
  assert.equal(clock(0), "—");
});

test("logrows: the LOGS tiles count every machine once and filter the list", () => {
  const hosts = [
    quiet,
    { ...quiet, host: "warn-01", warn: 1, top: { record: "w", n: 1, severity: 4, first_ts: s, last_ts: s } },
    { ...quiet, host: "err-01", err: 1, top: { record: "e", n: 1, severity: 3, first_ts: s, last_ts: s } },
    { ...quiet, host: "new-01", err: 5, finding: { kind: "new", template: "t", severity: 2, recent: 1, first_ts: s, days: 7 } },
    { ...quiet, host: "sil-01", silent: true },
  ];
  assert.deepEqual(logCounts(hosts, now), { new: 1, surge: 0, stop: 0, errors: 2, silent: 1, ok: 1 });
  assert.equal(tileOf(hosts[3], now), "new", "a finding wins over its errors: one tile per machine");
  assert.deepEqual(logRows(hosts, { only: "errors", now }).map((r) => r.x.host), ["err-01", "warn-01"]);
  assert.deepEqual(logRows(hosts, { only: "ok", now }).map((r) => r.x.host), ["q-01"]);
  assert.deepEqual(logRows(hosts, { only: "silent", now }).map((r) => r.x.host), ["sil-01"]);
  assert.equal(Object.values(logCounts(hosts, now)).reduce((a, b) => a + b), hosts.length);
});
