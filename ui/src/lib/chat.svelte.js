// One HolmesGPT conversation (main chat, one per incident, per archived incident, per machine in LOGS).
// The model lives outside the components, so closing a card or switching tabs keeps the conversation,
// the text being typed and a running answer.
import { DEMO, act, getJSON } from "./api.js";
import { DEMO_STREAM } from "./demo.js";
import { durShort } from "./format.js";
import { app, refreshSoon } from "./state.svelte.js";

export const MODES = { fast: "FAST", deep: "DEEP" };
let uid = 0;

// Quick commands in any chat — answered by the portal at once, the model is not used:
//   inc <event>   everything Hydra knows about the incident     an <event>    new AI analysis
//   stop <event>  stop its analysis                             help          this list
const CMD_RE = /^\s*(inc|an|stop|help)\s*#?\s*(\d*)\s*$/i;
const CHIP_WORD = { analyzing: "analyzing", queued: "queued", finished: "finished", nonconclusive: "non-conclusive",
  failed: "failed", stopped: "stopped", skipped: "skipped (load test limit)", paused: "not analysed (AI paused)", starting: "starting", none: "no analysis" };

async function runCommand(cmd, id) {
  if (cmd === "help" || !id) {
    return "**Quick commands** (answered by Hydra at once, without the AI model)\n" +
      "- `inc 180` — everything about the incident with Zabbix event ID 180\n" +
      "- `an 180` — run a new AI analysis of event 180 (it goes into the AI queue)\n" +
      "- `stop 180` — stop the AI analysis of event 180\n" +
      "- `help` — this list\n\nThe number is the **Event ID** shown on the incident card.";
  }
  if (cmd === "an") return (await act("/api/ai/reanalyze", { event: id })).msg;
  if (cmd === "stop") return (await act("/api/ai/stop", { event: id })).msg;
  if (DEMO) return `Demo: event ${id} — no data in demo mode.`;
  const d = await getJSON(`/api/incident?id=${encodeURIComponent(id)}`);
  if (d.error) return d.error;
  const L = [`**Event ${d.id} — ${d.name || "?"}**`,
    `- Host: ${d.host || "?"}${d.ip ? ` (${d.ip})` : ""} · severity **${(d.severity || "?").toUpperCase()}** · state: ${d.status}`,
    ...(d.inv ? [`- Inventory: ${d.inv}`] : []),
    `- First seen: ${d.first} UTC · last change: ${d.last} UTC${d.env ? ` · environment: ${d.env}` : ""}`,
    `- Same trigger in 30 days: ${d.occurrences_30d ?? "?"}× · trigger ${d.trigger || "—"}`,
    `- AI: **${CHIP_WORD[d.ai_status] || d.ai_status}**${d.ai_status === "analyzing" ? ` (${Math.floor((d.ai_secs || 0) / 60)} min)` : ""}${d.ai_pos ? ` (#${d.ai_pos} in the queue)` : ""}`];
  if (d.dismissed) L.push(`- Dismissed in Hydra ${d.dismissed.t} by ${d.dismissed.dismissed_by}: ${d.dismissed.reason}${d.dismissed.comment ? ` — ${d.dismissed.comment}` : ""}`);
  if (d.timeline && d.timeline.length) {
    L.push("", "**History**");
    for (const t of d.timeline) L.push(`- ${t.t} ${t.status}${t.update_action ? ` (${t.update_action})` : ""}${t.ack_user ? ` · ${t.ack_user}` : ""}`);
  }
  if (d.ai_msg) L.push("", `**Why the last analysis did not finish:** ${d.ai_msg}`);
  if (d.ai_log && d.ai_log.length) {
    L.push("", "**AI log** (steps, tools, time, context)");
    for (const l of d.ai_log.slice(-25)) L.push(`- ${l}`);
  }
  if (d.report) {
    L.push("", `**Last AI analysis** — ${d.report.t}, ${d.report.ai_model || "model ?"}${d.report.verdict ? `, ${d.report.verdict === "conclusive" ? "conclusive" : "non-conclusive"}` : ""}`, "", d.report.text);
  } else {
    L.push("", `No AI analysis saved for this event yet. Start one with \`an ${d.id}\`.`);
  }
  if (d.zabbix_url && d.trigger) L.push("", `Zabbix: ${d.zabbix_url.replace(/\/+$/, "")}/tr_events.php?triggerid=${d.trigger}&eventid=${d.id}`);
  if (d.ticket) L.push("", `Ticket: #${d.ticket.number} — ${d.ticket.url}`);
  return L.join("\n");
}

/** Lines of the streamed answer (NDJSON) as events */
async function* streamEvents(body, signal) {
  const resp = await fetch("/api/ask/stream", {
    method: "POST", credentials: "same-origin", signal,
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!resp.ok || !resp.body) {
    const data = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
    throw new Error(data.error ? `${data.error}${data.detail ? ` — ${data.detail}` : ""}` : `HTTP ${resp.status}`);
  }
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line) continue;
      let ev = null;
      try { ev = JSON.parse(line); } catch (err) { /* incomplete line */ }
      if (ev) yield ev;
    }
  }
}

async function* demoEvents(signal) {
  for (const [ms, ev] of DEMO_STREAM) {
    await new Promise((resolve, reject) => {
      const t = setTimeout(resolve, ms);
      signal.addEventListener("abort", () => { clearTimeout(t); reject(new DOMException("stopped", "AbortError")); }, { once: true });
    });
    yield ev;
  }
}

export class ChatModel {
  messages = $state([]);
  busy = $state(false);
  draft = $state("");
  rev = $state(0);          // grows with every change in the log (the view scrolls down)
  asked = $state(false);    // the engineer asked something (incident chats are then not rebuilt)

  constructor({ context = "", placeholder = "", seed = [], seedKey = null, suggestions = [], keepSuggestions = false } = {}) {
    this.context = context;
    this.placeholder = placeholder || "Ask about an alert, a host or a log…";
    this.seed = seed;
    this.seedKey = seedKey;
    this.suggestions = suggestions;
    this.keepSuggestions = keepSuggestions;
    this.history = null;
    this.ctrl = null;
    this.reset();
  }

  add(kind, text, extra = {}) {
    this.messages.push({ uid: ++uid, kind, text, ...extra });
    this.rev++;
    return this.messages[this.messages.length - 1];   // the reactive copy
  }

  reset() {
    if (this.busy) return;
    this.history = null;
    this.asked = false;
    this.messages = [];
    for (const m of this.seed) this.add(m.kind, m.text, m);
  }

  stop() { this.ctrl?.abort(); }

  /** A Hydra message that belongs to the start of the chat (kept by NEW CHAT), e.g. earlier cases */
  addIntro(kind, text, extra = {}, context = "") {
    const m = { kind, text, ...extra };
    this.seed = [...this.seed, m];
    if (context && this.context) this.context = this.context.replace(/\n\nQuestion: $/, `\n${context}\n\nQuestion: `);
    if (this.asked) { this.add(kind, text, extra); return; }
    this.messages.splice(this.seed.length - 1, 0, { uid: ++uid, ...m });
    this.rev++;
  }

  async command(question) {
    const m = question.match(CMD_RE);
    if (!m) return false;
    const cmd = m[1].toLowerCase();
    this.asked = true;
    this.add("user", question.trim());
    const wait = this.add("cmd", "…");
    wait.text = await runCommand(cmd, m[2]);
    this.rev++;
    if (cmd !== "inc" && cmd !== "help") refreshSoon();
    return true;
  }

  async ask(question) {
    if (this.busy || !question.trim()) return;
    if (await this.command(question)) return;
    this.busy = true;
    this.asked = true;
    this.add("user", question);
    // Live answer: state line, tool steps while they run, then the answer
    const live = this.add("ai", "", { live: true, label: "", steps: [] });
    const t0 = Date.now();
    let phase = "Sending question…", queued = null, done = null, failed = "";
    const tick = () => {
      const s0 = (Date.now() - t0) / 1000;
      live.label = queued
        ? `Queued: the AI is answering another question (busy for ${durShort(queued.oldest_s)}${queued.waiting > 1 ? `, ${queued.waiting - 1} ahead of you` : ""}) · ${durShort(s0)}`
        : `${phase} · ${durShort(s0)}`;
    };
    // Times for the timeline: how long the model thought before each round of tools, how long each tool took
    let lastT = Date.now(), round = 0, inTools = false;
    const stepOf = (id, tool) => {
      let s = live.steps.find((x) => x.kind === "tool" && x.id === id);
      if (!s) {
        if (!inTools) { round++; live.steps.push({ kind: "think", round, secs: Math.round((Date.now() - lastT) / 1000) }); inTools = true; }
        live.steps.push({ kind: "tool", id, tool: tool || "tool", done: false, t0: Date.now() });
        s = live.steps[live.steps.length - 1];
      }
      return s;
    };
    const toolDone = (s) => {
      s.secs = Math.round((Date.now() - (s.t0 || Date.now())) / 100) / 10;
      lastT = Date.now();
      if (!live.steps.some((x) => x.kind === "tool" && !x.done)) inTools = false;
    };
    const handle = (ev) => {
      switch (ev.type) {
        case "queue": queued = ev; break;
        case "start": queued = null; phase = "AI is investigating…"; break;
        case "tool_start": phase = `Using tool: ${ev.tool}`; stepOf(ev.id, ev.tool); break;
        case "tool_end": { phase = "AI is thinking…"; const s = stepOf(ev.id, ev.tool);
          Object.assign(s, { done: true, status: ev.status, description: ev.description || "", params: ev.params || "", preview: ev.preview || "" });
          toolDone(s); break; }
        case "thought": live.steps.push({ kind: "thought", text: ev.content }); break;
        case "info": live.steps.push({ kind: "info", text: ev.text }); break;
        case "done": done = ev; break;
        case "error": failed = `${ev.error}${ev.detail ? ` — ${ev.detail}` : ""}`; break;
        default: break;
      }
      tick();
      this.rev++;
    };
    tick();
    const timer = setInterval(tick, 1000);
    const ctrl = new AbortController();
    this.ctrl = ctrl;
    const mode = app.askMode;
    // The context (incident) goes only with the first question in the conversation
    const full = (!this.history && this.context ? this.context + question : question).slice(0, 4000);
    try {
      const events = DEMO ? demoEvents(ctrl.signal) : streamEvents({ ask: full, history: this.history, mode }, ctrl.signal);
      for await (const ev of events) handle(ev);
      if (DEMO && done) done.meta = { ...done.meta, duration_s: Math.round((Date.now() - t0) / 1000), mode };
      if (!done && !failed) failed = "connection to the portal was lost before the answer finished";
    } catch (err) {
      // A cut stream is a TypeError with a browser-specific text — say what it means instead
      failed = err && err.name === "AbortError" ? "__abort"
        : err && err.name === "TypeError"
          ? `the connection to the portal was cut after ${durShort((Date.now() - t0) / 1000)} — ask again`
          : (err.message || String(err));
    } finally {
      clearInterval(timer);
      live.live = false;
      if (done) {
        if (Array.isArray(done.conversation_history) && done.conversation_history.length) this.history = done.conversation_history;
        live.text = done.analysis || "(empty answer)";
        if (!live.steps.some((s) => s.kind === "tool") && Array.isArray(done.tool_calls)) {
          for (const [k, t] of done.tool_calls.entries()) live.steps.push({ kind: "tool", id: `t${k}`, tool: t.tool, description: t.description, done: true, status: "success" });
        }
        const meta = done.meta || {};
        live.secs = meta.duration_s || Math.round((Date.now() - t0) / 1000);
        if (live.steps.some((s) => s.kind === "tool")) live.steps.push({ kind: "answer", secs: Math.round((Date.now() - lastT) / 1000) });
        live.model = meta.model || "";
        live.meta = [meta.model, meta.duration_s !== undefined ? durShort(meta.duration_s) : "",
          MODES[meta.mode] ? `${MODES[meta.mode].toLowerCase()} mode` : ""].filter(Boolean).join(" · ");
      } else if (failed === "__abort") {
        live.note = `STOPPED after ${durShort((Date.now() - t0) / 1000)}`;
      } else {
        live.kind = "err";
        live.text = `Question not processed: ${failed || "unknown error"}`;
      }
      this.rev++;
      this.busy = false;
      this.ctrl = null;
    }
  }
}

/** chats kept by key (incident id, archive id, host) */
export function chatCache() {
  const map = new Map();
  return {
    get: (key, make) => {
      let c = map.get(key);
      if (!c) { c = make(); map.set(key, c); }
      return c;
    },
    set: (key, c) => map.set(key, c),
    peek: (key) => map.get(key),
  };
}
