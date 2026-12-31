// LOGS tab: one row per machine — what is suspicious, when, how many. Pure functions (tested in ui/tests).
import { nfmt, ageText } from "./format.js";

const two = (n) => String(n).padStart(2, "0");

/** unix seconds → "14:05" today, "24 Dec 14:05" on another day */
export function clock(ts, now = Date.now()) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const hm = `${two(d.getHours())}:${two(d.getMinutes())}`;
  return d.toDateString() === new Date(now).toDateString() ? hm
    : `${d.getDate()} ${d.toLocaleString("en-GB", { month: "short" })} ${hm}`;
}

const FINDING = { new: "NEW KIND", surge: "SURGE", stop: "STOPPED" };

/** The one thing to look at on this machine, with when and how many. rank: lower = higher in the list. */
export function suspect(x, now = Date.now()) {
  const f = x.finding;
  if (f && FINDING[f.kind]) {
    const serious = f.severity <= 3;
    const base = { label: FINDING[f.kind], tone: serious ? "bad" : "warn", text: f.template, rank: serious ? 0 : 1 };
    if (f.kind === "surge")
      return { ...base, count: `${nfmt(f.per_hour_now)}/h`, note: `usually ${nfmt(f.per_hour_usual)}/h`,
        when: `since ${clock(f.first_ts, now)}`, whenNote: ageText(now / 1000 - f.first_ts) };
    if (f.kind === "stop")
      return { ...base, count: "0", note: `usually ${nfmt(f.per_hour_usual)}/h`,
        when: `missing since ${clock(f.first_ts, now)}`, whenNote: `seen the last ${f.days} days` };
    return { ...base, count: `${nfmt(f.recent)}×`, note: `never in the last ${f.days} days`,
      when: `since ${clock(f.first_ts, now)}`, whenNote: ageText(now / 1000 - f.first_ts) };
  }
  if (x.silent)
    return { label: "SILENT", tone: "warn", rank: 3, text: "No logs from this machine (it sent logs before).",
      count: "0", note: "", when: `last log ${clock(x.last_ts / 1000, now)}`, whenNote: `${ageText((now - x.last_ts) / 1000)} ago` };
  const t = x.top;
  if (t && (x.err || x.warn)) {
    const err = t.severity <= 3;
    return { label: err ? "ERRORS" : "WARNINGS", tone: err ? "bad" : "warn", rank: err ? 2 : 4, text: t.record,
      count: `${nfmt(t.n)}×`, note: "last hour",
      when: t.first_ts === t.last_ts ? clock(t.first_ts, now) : `${clock(t.first_ts, now)} – ${clock(t.last_ts, now)}`,
      whenNote: `last ${ageText(now / 1000 - t.last_ts)} ago` };
  }
  return { label: "", tone: "ok", rank: 9, text: "", count: "", note: "", when: "", whenNote: "" };
}

/** The six tiles on top while LOGS is open: machines per state (each machine in one tile, by what suspect() shows). */
export const LOG_TILES = [
  { k: "new", label: "NEW KIND", cls: "sev-high", title: "A kind of record the machine did not send in its last days" },
  { k: "surge", label: "SURGE", cls: "sev-average", title: "A record comes much more often than usual" },
  { k: "stop", label: "STOPPED", cls: "sev-warning", title: "A regular record stopped" },
  { k: "errors", label: "ERRORS · WARN", cls: "sev-disaster", title: "Errors or warnings in the last hour" },
  { k: "silent", label: "SILENT", cls: "sev-info", title: "The machine sent logs before and is silent now" },
  { k: "ok", label: "OK", cls: "sev-low", title: "Sends logs, nothing unusual" },
];
const TILE_OF = { "NEW KIND": "new", SURGE: "surge", STOPPED: "stop", ERRORS: "errors", WARNINGS: "errors", SILENT: "silent", "": "ok" };

/** Which tile a machine counts in. */
export const tileOf = (x, now = Date.now()) => TILE_OF[suspect(x, now).label] || "ok";

/** Machines per tile: { new, surge, stop, errors, silent, ok }. */
export function logCounts(hosts, now = Date.now()) {
  const c = Object.fromEntries(LOG_TILES.map((t) => [t.k, 0]));
  for (const x of hosts || []) c[tileOf(x, now)]++;
  return c;
}

/** Is the machine worth a row in the default (SUSPICIOUS) view? */
export const isSuspicious = (x) => suspect(x).rank < 9;

const BY = {
  prio: (a, b) => a.s.rank - b.s.rank || b.x.err - a.x.err || b.x.warn - a.x.warn || a.x.host.localeCompare(b.x.host),
  host: (a, b) => a.x.host.localeCompare(b.x.host),
  err: (a, b) => b.x.err - a.x.err || b.x.warn - a.x.warn || a.x.host.localeCompare(b.x.host),
  last: (a, b) => b.x.last_ts - a.x.last_ts,
};

/** filter + sort for the table: words match host and IP; only = "suspicious" | "all" | a tile (new, surge, stop, errors, silent, ok) */
export function logRows(hosts, { q = "", only = "suspicious", sort = "prio", now = Date.now() } = {}) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  return hosts
    .map((x) => ({ x, s: suspect(x, now) }))
    .filter((r) => (only === "all" || (TILE_OF[r.s.label] === only) || (only === "suspicious" && r.s.rank < 9)) &&
      (!words.length || words.every((w) => `${r.x.host} ${r.x.ip || ""}`.toLowerCase().includes(w))))
    .sort(BY[sort] || BY.prio);
}
