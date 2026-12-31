// Shared state of the whole portal: last /api/status, chosen tab, severity filter, loaded skills, answer mode.
import { DEMO, getJSON, store } from "./api.js";
import { demoStatus } from "./demo.js";
import { setAiFloor } from "./incidents.js";

export const POLL_MS = 10000;

export const app = $state({
  status: null,          // last /api/status
  offline: false,        // the portal did not answer the last poll
  liveText: "",          // ONLINE · 23 ms / STALE · 75 s / OFFLINE (tooltip)
  tab: "incidents",
  sevFilter: null,       // a click on a level in the top row filters INCIDENTS (stays until the INCIDENTS tab is clicked)
  showAll: 0,            // +1 on every click on the INCIDENTS or LOGS tab: that page shows everything again
  logHosts: [],          // LOGS: one entry per machine (the top row counts them while LOGS is open)
  logTile: null,         // a click on a LOGS tile in the top row filters the LOGS list (stays until the LOGS tab is clicked)
  skills: [],            // HolmesGPT skills (side panel of every chat)
  askMode: store.get("hydra.askMode", "fast") === "deep" ? "deep" : "fast",
  focus: "",             // a Settings card to scroll to (e.g. "anomaly" from the PIPELINE map)
});

const listeners = new Set();
/** called with every new status (the pipeline map uses it to start packets) */
export function onStatus(fn) { listeners.add(fn); return () => listeners.delete(fn); }

export async function poll() {
  const t0 = performance.now();
  const s = DEMO ? demoStatus() : await getJSON("/api/status");
  if (!s || (s.error && !s.services)) {
    app.offline = true;
    app.liveText = "OFFLINE";
    return;
  }
  const ms = Math.round(performance.now() - t0);
  app.status = s;
  setAiFloor(s?.ai_min_severity);
  app.offline = false;
  const stale = (s.age_s || 0) > 60;
  app.liveText = stale ? `STALE · ${s.age_s} s` : `ONLINE · ${ms} ms`;
  for (const fn of listeners) {
    try { fn(s); } catch (err) { console.error("[hydra]", err); }
  }
}

let refreshTimer = null;
/** show a new state soon after an action, without waiting for the next 10 s poll */
export function refreshSoon() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(poll, 800);
}

export function startPolling() {
  poll();
  setInterval(() => { if (!document.hidden) poll(); }, POLL_MS);   // nothing is asked while the tab is hidden
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
}

export async function loadSkills() {
  const d = await getJSON("/api/skills");
  app.skills = d.skills || [];
}

export function setAskMode(m) {
  app.askMode = m;
  store.set("hydra.askMode", m);
}
