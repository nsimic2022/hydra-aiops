// The AI timeline (AiWork.svelte): friendly names of tools and Hydra stages, and the sources a piece of work used.

const TOOLS = [
  [/^zabbix/, "ZABBIX"], [/clickhouse/, "LOGS"], [/^netbox/, "NETBOX"], [/kubectl|kubernetes|^k8s/, "KUBERNETES"],
  [/^fetch_skill$/, "SKILL"], [/^todowrite$/i, "PLAN"],
];
/** A tool's short name for the timeline (zabbix_request → ZABBIX) */
export function toolWord(tool) {
  const t = String(tool || "").toLowerCase();
  for (const [re, w] of TOOLS) if (re.test(t)) return w;
  return String(tool || "TOOL").toUpperCase().slice(0, 24);
}

export const STAGE_WORD = { alert: "ALERT", inventory: "INVENTORY", history: "HISTORY", skills: "SKILLS", memory: "MEMORY", light: "LIGHT MODE" };

const SRC = {
  zabbix: ["ZABBIX", "The AI read Zabbix (events, triggers, items)"],
  logs: ["LOGS", "The AI read the logs in ClickHouse"],
  netbox: ["NETBOX", "The AI read NetBox (devices, ports, cables)"],
  k8s: ["KUBERNETES", "The AI read Kubernetes (read-only)"],
  skill: ["SKILL", "The AI followed a skill (troubleshooting procedure)"],
  inventory: ["INVENTORY", "Hydra added where the host runs (inventory)"],
  history: ["HISTORY", "Hydra added the host's history (repeats, flapping, other hosts)"],
  memory: ["MEMORY", "Hydra added earlier similar cases"],
};
const TOOL_SRC = { ZABBIX: "zabbix", LOGS: "logs", NETBOX: "netbox", KUBERNETES: "k8s", SKILL: "skill" };

/** The sources a piece of work used: the tools the AI called, then what Hydra added — each once */
export function workSources(steps = [], stages = []) {
  const ids = [];
  for (const s of steps) if (s.kind === "tool") { const id = TOOL_SRC[toolWord(s.tool)]; if (id && !ids.includes(id)) ids.push(id); }
  for (const st of stages) if (SRC[st.name] && !ids.includes(st.name)) ids.push(st.name);
  return ids.map((id) => ({ id, label: SRC[id][0], title: SRC[id][1] }));
}

const READ_WORD = { ZABBIX: "Zabbix", LOGS: "the logs", NETBOX: "NetBox", KUBERNETES: "Kubernetes", SKILL: "a skill", PLAN: "its plan" };

/** The pill text of a running automatic analysis (from the portal's status) */
export function workLabel(x) {
  const step = x.ai_step || 1, max = x.ai_max || 15;
  const now = x.ai_phase === "tools" ? `Reading ${READ_WORD[toolWord(x.ai_tool)] || toolWord(x.ai_tool).toLowerCase()}` : "Thinking";
  return `${now}… · step ${step} of at most ${max} · ${Math.floor((x.ai_secs || 0) / 60)} min ${(x.ai_secs || 0) % 60} s`;
}

/** One row of chips: Hydra's stages, then the model's steps, each {kind, name, icon, state, secs, desc, params, preview} */
export function workItems(steps = [], stages = []) {
  const out = stages.map((st) => ({ kind: "hydra", name: STAGE_WORD[st.name] || String(st.name).toUpperCase(), icon: "✓",
    state: "ok", desc: st.text || "" }));
  for (const s of steps) {
    if (s.kind === "tool") {
      const done = s.done || (s.status && s.status !== "running");
      const bad = s.status === "error" || s.status === "failed";
      out.push({ kind: "tool", name: toolWord(s.tool), icon: !done ? "…" : bad ? "✗" : s.status === "no_data" ? "○" : "✓",
        state: !done ? "run" : bad ? "bad" : s.status === "no_data" ? "none" : "ok", secs: s.secs || 0,
        desc: (s.description || s.desc || (done ? s.tool : "running…")) + (s.status === "no_data" ? " (no data)" : ""),
        params: s.params || "", preview: s.preview || "" });
    } else if (s.kind === "think") {
      out.push({ kind: "think", name: "THINK", icon: "◆", state: "ok", secs: s.secs || 0, desc: `The model thought (step ${s.round || "?"})` });
    } else if (s.kind === "thought") {
      out.push({ kind: "thought", name: "REASONING", icon: "≡", state: "ok", desc: s.text || "" });
    } else if (s.kind === "answer") {
      out.push({ kind: "answer", name: "ANSWER", icon: "✓", state: "ok", secs: s.secs || 0, desc: "The model wrote the answer" });
    } else {
      out.push({ kind: "info", name: "INFO", icon: "i", state: "ok", desc: s.text || "" });
    }
  }
  return out;
}

/** Puts the work of an analysis (from /api/incident/ai) on the chat's AI message of that analysis */
export function attachWork(chat, w) {
  if (!chat || !w || w.error) return;
  const m = chat.messages.find((x) => x.kind === "ai" && x.text);
  if (!m) return;
  Object.assign(m, { steps: w.steps || [], stages: w.stages || [], secs: w.secs || 0, model: w.model || "" });
  chat.rev++;
}
