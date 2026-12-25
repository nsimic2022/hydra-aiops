// Formatting helpers (times, durations, numbers) shared by all tabs.

/** 1 234 (sr-RS grouping), "—" for nothing */
export const fmt = (n) => (n === undefined || n === null ? "—" : Number(n).toLocaleString("sr-RS"));

/** compact count: 1.2 M, 98k, 6 100 */
export const nfmt = (n) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e4 ? `${Math.round(n / 1000)}k` : Number(n || 0).toLocaleString("sr-RS");

/** tokens: 12.3K */
export const kTok = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}K` : String(n));

/** "5 min ago" from a unix timestamp in seconds */
export function agoTs(ts) {
  if (!ts) return "—";
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** age in seconds → "3 min", "2 h 5 min", "4 d" */
export function ageText(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  return `${Math.floor(s / 86400)} d`;
}

/** time since a unix timestamp, short: 45s, 12m, 3h 5m, 2d 4h */
export function durEn(ts) {
  if (!ts) return "";
  const d = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (d < 60) return `${d}s`;
  if (d < 3600) return `${Math.round(d / 60)}m`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ${Math.round((d % 3600) / 60)}m`;
  return `${Math.floor(d / 86400)}d ${Math.floor((d % 86400) / 3600)}h`;
}

/** a duration in seconds: 42 s, 3 min 07 s, 1 h 12 min */
export function durShort(s) {
  s = Math.max(0, Math.round(s || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

/** 24 Dec 2026, 10:15:02 GMT+1 */
export function fmtTime(ts) {
  if (!ts) return "—";
  try {
    return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric",
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZoneName: "shortOffset" })
      .format(new Date(ts * 1000)).replace(" at ", ", ");
  } catch (_) {
    return new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 19);
  }
}

/** local date and time (sr-RS) */
export const fmtLocal = (ts) => (ts ? new Date(ts * 1000).toLocaleString("sr-RS") : "—");

export const LOG_SEV = ["EMERG", "ALERT", "CRIT", "ERR", "WARN", "NOTICE", "INFO", "DEBUG"];
