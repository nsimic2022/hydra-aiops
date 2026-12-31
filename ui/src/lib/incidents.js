// Incidents: Zabbix levels, device type and cause from the alert text, AI state texts, the skill that fits.
import { fmtTime, kTok } from "./format.js";

// Zabbix 7 levels and colors (Problems by severity)
export const SEV_ORDER = ["disaster", "high", "average", "warning", "information", "not classified"];
export const SEV = {
  "disaster":       { label: "DISASTER", cls: "sev-disaster" },
  "high":           { label: "HIGH", cls: "sev-high" },
  "average":        { label: "AVERAGE", cls: "sev-average" },
  "warning":        { label: "WARNING", cls: "sev-warning" },
  "information":    { label: "INFORMATION", cls: "sev-info" },
  "not classified": { label: "NOT CLASSIFIED", cls: "sev-low" },
};
export const sevOf = (s) => SEV[s] || SEV["not classified"];

// The REAL state of the automatic analysis (from the portal AI queue), never a guess
export const AI_CHIP = {
  analyzing: ["chip-run", (x) => `ANALYZING ${Math.floor((x.ai_secs || 0) / 60)} MIN`, "The AI is working on it now"],
  queued: ["chip-q", (x) => `QUEUED${x.ai_pos ? ` #${x.ai_pos}` : ""}`, "Waiting in the AI queue — another analysis is running"],
  starting: ["chip-q", () => "STARTING", "The alert just arrived — the analysis is being started"],
  finished: ["chip-fin", () => "FINISHED", "The AI analysis is done (text below)"],
  nonconclusive: ["chip-nc", () => "NON-CONCLUSIVE", "The AI did not find enough evidence for a clear cause"],
  failed: ["chip-fail", () => "FAILED", "The AI analysis failed — Re-analyze, or ask the AI below"],
  stopped: ["chip-stop", () => "STOPPED", "Stopped (closed in Zabbix, dismissed or stopped by hand)"],
  paused: ["chip-stop", () => "AI PAUSED", "Not analysed: the AI was paused (hydra ai pause). Re-analyze runs it now; hydra ai start resumes"],
  skipped: ["chip-stop", () => "SKIPPED · LOAD TEST", "Not analysed: the load test limit per alarm kind. The text names the alerts of this kind that were analysed; Re-analyze runs it now"],
};
export function aiChip(x) {
  const c = AI_CHIP[x.ai_status];
  if (!c) return null;
  return { cls: c[0], text: c[1](x), title: x.ai_msg ? `${c[2]}: ${x.ai_msg}` : c[2] };
}

// Progress of a running analysis: model step n of AI_MAX_STEPS, what it does now, time since the last activity
const TOOL_WORDS = { zabbix_request: "reading Zabbix", netbox_request: "reading NetBox", hydra_clickhouse_query: "reading logs (ClickHouse)",
  fetch_skill: "loading a skill", TodoWrite: "planning" };
export function aiProgress(x) {
  const step = x.ai_step || 1, max = x.ai_max || 15;
  const idle = x.ai_idle || 0, idleMin = Math.floor(idle / 60);
  const now = x.ai_phase === "tools"
    ? `now: ${TOOL_WORDS[x.ai_tool] || x.ai_tool || "a tool"}`
    : `the model is thinking${idle >= 60 ? ` (${idleMin} min)` : ""}`;
  return {
    pct: Math.max(4, Math.min(100, Math.round((100 * step) / max))),
    label: `Step ${step} of at most ${max}`,
    live: idle < 60,
    text: `Step ${step} of max ${max} · ${now} · last activity ${idle < 60 ? `${idle} s` : `${idleMin} min`} ago` +
      (x.ai_ctx && x.ai_ctx_max ? ` · context ${kTok(x.ai_ctx)} / ${kTok(x.ai_ctx_max)} tokens` : "") +
      (idle >= 600 ? " — slow on CPU; it is stopped by itself at the time limit" : ""),
  };
}

// Lowest level the AI analyses by itself (AI_MIN_SEVERITY, sent with the status); default warning
const RANK = { "not classified": 0, information: 1, warning: 2, average: 3, high: 4, disaster: 5 };
let aiFloor = "warning";
export function setAiFloor(level) { if (level && level in RANK) aiFloor = level; }
const autoAi = (sev) => (RANK[sev] ?? 0) >= RANK[aiFloor];

export function aiWaitText(x) {
  const min = Math.floor((x.ai_secs || 0) / 60);
  switch (x.ai_status) {
    case "analyzing": return `AI is analyzing… (${min ? `${min} min` : "just started"}; on CPU usually 5–15 min)`;
    case "queued": return `Waiting in the AI queue${x.ai_pos ? ` (#${x.ai_pos})` : ""} — another analysis is running.`;
    case "starting": return "Starting the AI analysis…";
    case "failed": return `The AI analysis failed.${x.ai_msg ? ` Why: ${x.ai_msg}.` : ""} Open the incident and use Re-analyze, or ask the AI below.`;
    case "stopped": return `The AI analysis was stopped${x.ai_msg ? `: ${x.ai_msg}` : ""}.`;
    default:
      return autoAi(x.severity)
        ? "No AI analysis is running for this alert. Open it and use Re-analyze, or check with: hydra ai"
        : `Automatic AI analysis runs from ${aiFloor[0].toUpperCase() + aiFloor.slice(1)} up — open it and use Re-analyze to analyze it now.`;
  }
}

// Device type from the host and alert name (later: Zabbix host group / template)
const TYPE_RULES = [
  ["windows", "Windows Server Alert", /windows|\bwin[-_\d]|\bwin\b|mssql|\biis\b|hyper-v|exchange|active directory|\bdc[-_\d]/],
  ["network", "Network Alert", /\b(sw|switch|rtr|router|fw|firewall|core|dist|access|edge|asa|nexus|wlc|ap|lb)[-_\d]|interface|\b(gi|te|fa|eth|xe|ge)[\d/]|bgp|ospf|vlan|uplink|lacp|spanning|\bport\b|link down|snmp/],
  ["linux", "Linux Server Alert", /linux|ubuntu|debian|centos|rhel|rocky|alma|systemd|\/var|\/etc|\/home|kernel|nginx|apache|docker|ssh/],
  ["power", "Facility Alert", /\b(pdu|ups)[-_\d]|temperatur|humidity|\bfan\b|power supply|\bpsu\b|\brack\b/],
];
/** Hydra's own checks (no Zabbix event): silent log source, unusual logs */
export const isHydraCheck = (x) => x.kind === "silent" || x.kind === "logx";
const LOGX_CAUSE = { new: "New kind of log record", surge: "Log surge", stop: "Regular record stopped" };

/** Unusual logs in plain words (card text and the chat's first message) */
export function logxText(x) {
  const a = x.logx || {};
  const what = { new: `${x.host} sent a kind of log record it did not send in the last ${a.days} days`,
    surge: `${x.host} sends this record about ${a.per_hour_now}/h, usually ${a.per_hour_usual}/h (last ${a.days} days)`,
    stop: `${x.host} sent this record about ${a.per_hour_usual}/h every hour, and nothing in the last hour, while it still sends other logs` }[a.kind] || "";
  return `${what}. Severity of the record: ${a.severity_name}.` +
    (a.variants > 1 ? ` ${a.variants} similar variants are counted as one.` : "");
}

export function incType(x) {
  if (x.kind === "silent") return { icon: "alert", label: "Log Source Alert" };
  if (x.kind === "logx") return { icon: "repeat", label: "Log Pattern Alert" };
  const t = `${x.host} ${x.name}`.toLowerCase();
  for (const [k, label, re] of TYPE_RULES) if (re.test(t)) return { icon: k, label };
  return { icon: "server", label: "Server Alert" };
}

// Cause (category) from the Zabbix trigger name
const CAUSE_RULES = [
  [/interface|link|uplink|\bport\b|lacp|(gi|te|eth|xe)[\d/].*down/, "Interface / link down"],
  [/bgp|ospf|neighbor|neighbour|route|routing/, "Routing protocol"],
  [/unreachable|unavailable|icmp|ping|no data|not available|agent/, "Host unreachable"],
  [/cpu|load average|processor/, "High CPU load"],
  [/memory|\bram\b|swap/, "Memory pressure"],
  [/disk|filesystem|free space|inode|\/var|\/home/, "Disk space"],
  [/temperatur|\bfan\b|power|psu|pdu|\bups\b|humidity/, "Power / environment"],
  [/certificate|\bssl\b|\btls\b|expir/, "Certificate expiry"],
  [/service|process|not running|stopped|restart/, "Service / process"],
  [/config|changed|trap/, "Configuration change"],
  [/crc|error|discard|drop/, "Interface errors"],
];
export function incCause(x) {
  if (x.kind === "silent") return "No logs received";
  if (x.kind === "logx") return LOGX_CAUSE[x.logx?.kind] || "Unusual logs";
  const t = (x.name || "").toLowerCase();
  for (const [re, label] of CAUSE_RULES) if (re.test(t)) return label;
  return "Other";
}

// The skill that fits the incident (the same mapping the AI gets in its instructions)
export function skillFor(x) {
  const t = `${x.host} ${x.name}`.toLowerCase(), cause = incCause(x), type = incType(x).icon;
  if (/^unusual:/i.test(x.name || "")) return "metric_anomaly";   // Zabbix baseline/anomaly trigger (docs/zabbix-anomaly-triggers.md)
  if (/\b(ups|pdu|crac|crah|chiller)[-_\d]|on battery|runtime|humidity|leak|cooling|temperatur.*(room|aisle|rack)/.test(t) || type === "power") return "power_cooling";
  if (/\b(psu|power supply)\b|\bfan\b|raid|\becc\b|idrac|\bilo\b|\bxcc\b|ipmi|redfish|physical disk|virtual disk|predictive fail/.test(t)) return "hardware_oob";
  if (/netapp|pure|ceph|\bosd\b|\bsan\b|\bfc\b|fibre|aggregate|\blun\b|storage|brocade|\bmds\b/.test(t)) return "storage";
  if (/postgres|pgsql/.test(t)) return "postgresql";
  if (/mssql|sql server/.test(t)) return "mssql";
  if (/vmware|esxi|vcenter|datastore|vsphere/.test(t)) return "vmware";
  if (/kubernetes|\bk8s\b|\bpod\b|crashloop|kubelet/.test(t)) return "kubernetes";
  if (/http|web scenario|website|certificate|\bssl\b|nginx|apache|\biis\b|tomcat/.test(t)) return "web_service";
  if (cause === "Host unreachable") return "host_unreachable";
  if (cause === "Disk space") return "disk_space";
  if (type === "network") return "l2_network";
  if (type === "windows") return "windows_server";
  if (type === "linux" || type === "server") return "linux_server";
  return "";
}

/** The first message of an incident chat: what Hydra asked HolmesGPT automatically */
export function autoQuestion(x) {
  if (x.kind === "silent") {
    return { skills: [], text: `Log source check (Hydra)\n${x.host}${x.host_ip ? ` (${x.host_ip})` : ""} sent logs regularly, ` +
      `but nothing for ${x.silent_min} min. Ask the AI below to check the device in Zabbix and NetBox and its last logs in ClickHouse.` };
  }
  const skills = [skillFor(x), x.severity === "disaster" ? "cross_correlation" : ""].filter(Boolean);
  const text = "Automatic triage\n" +
    `Investigate the Zabbix alarm "${x.name}" on host ${x.host}${x.host_ip ? ` (${x.host_ip})` : ""} ` +
    "and find the most likely root cause. Check Zabbix (event, related problems), NetBox (device, ports, cables) " +
    "and syslog in ClickHouse (30 min before – 10 min after). Read-only.";
  return { text, skills };
}

/** Chat settings for one open incident (context goes with the FIRST question only) */
function logxChat(x) {
  const a = x.logx || {};
  const ex = (a.examples || []).map((e) => `- \`${e}\``).join("\n");
  const text = `**Unusual logs on ${x.host}** (Hydra check, not AI)\n${logxText(x)}\n\nRecord: \`${a.template}\`` +
    (ex ? `\n\nAs received:\n${ex}` : "");
  const context = `Context — Hydra found unusual logs on host ${x.host}${x.host_ip ? ` (${x.host_ip})` : ""}: ${logxText(x)}\n` +
    `Record (numbers, IPs and ids replaced): ${a.template}\nExamples: ${(a.examples || []).join(" | ")}\n` +
    `Counts per hour are in hydra.log_patterns_hourly (host = '${x.host}'), the lines in hydra.logs. ` +
    "Explain what this record means, whether it is a problem, what likely caused it (look at the logs " +
    "just before it and at open Zabbix problems on this host) and the next safe checks. Read-only.\n\nQuestion: ";
  return {
    context, seedKey: null, keepSuggestions: true, placeholder: `Ask about these logs of ${x.host}…`,
    seed: [{ kind: "auto", who: "HYDRA · COUNTED, NOT AI", text }],
    suggestions: [`Explain this: what does it mean, is it a problem, what should I check on ${x.host}?`,
      `Show the last 20 of these lines on ${x.host}`, `Did anything else change on ${x.host} at the same time?`],
  };
}

export function incidentChat(x) {
  if (x.kind === "logx") return logxChat(x);
  const context = `Context — active Zabbix incident: "${x.name}" on host ${x.host}${x.host_ip ? ` (${x.host_ip})` : ""}, ` +
    `event ${x.id}${x.trigger_id ? `, trigger ${x.trigger_id}` : ""}, started ${fmtTime(x.started_ts)}, ` +
    `seen ${x.occurrences || 1}× in 30 days.` +
    (x.ai_analysis ? `\nYour earlier analysis (shortened):\n${x.ai_analysis.slice(0, 1600)}` : "") + "\n\nQuestion: ";
  const aq = autoQuestion(x);
  const seed = [{ kind: "auto", text: aq.text, skills: aq.skills }];
  if (x.ai_analysis) seed.push({ kind: "ai", text: x.ai_analysis, when: x.ai_ts, rateId: x.id, rateMeta: { host: x.host, name: x.name } });
  else if (x.kind === "silent") seed.push({ kind: "wait", text: "No automatic AI analysis for silent log sources. Ask a question below, e.g. “Why did this device stop sending logs?”" });
  else seed.push({ kind: "wait", text: aiWaitText(x) });
  return { context, seed, seedKey: x.ai_ts, placeholder: `e.g. Why is ${x.host} affected?` };
}

export const STATE_LABEL = { open: "OPEN", resolved: "RESOLVED", closed: "CLOSED", firing: "OPEN" };

/** Chat settings for an archived incident (with its saved AI report, if any) */
export function archiveChat(r, rep) {
  const ended = r.state !== "open";
  const context = `Context — ${r.state} Zabbix incident from the archive: "${r.name}" on host ${r.host}${r.ip ? ` (${r.ip})` : ""}, ` +
    `event ${r.id}, started ${fmtTime(r.started)}${ended ? `, ended ${fmtTime(r.last)}` : ""}.` +
    (rep.analysis ? `\nThe AI report of that time (shortened):\n${rep.analysis.slice(0, 1600)}` : "") + "\n\nQuestion: ";
  const seed = [{ kind: "auto", text: `Incident ${r.id} · ${r.host} · ${r.name}\nState: ${STATE_LABEL[r.state] || r.state} · started ${fmtTime(r.started)}${ended ? ` · ended ${fmtTime(r.last)}` : ""}` }];
  seed.push(rep.analysis ? { kind: "ai", text: rep.analysis, when: rep.at } : { kind: "wait", text: "No AI report was saved for this incident. Ask a question below." });
  return { context, seed, placeholder: `e.g. Did this happen again on ${r.host}?` };
}

export const zabbixEventUrl = (base, x) =>
  base && x.trigger_id
    ? `${base.replace(/\/+$/, "")}/tr_events.php?triggerid=${encodeURIComponent(x.trigger_id)}&eventid=${encodeURIComponent(x.id)}`
    : "";


// Older Hydra notes in saved reports: "_whole line_" and "(ALERT_DEDUP_MINUTES)" → plain words
export function cleanAi(text) {
  return String(text || "").replace(/^_(.+)_$/gm, "$1").replace(/ ?\(ALERT_DEDUP_MINUTES\)/g, "")
    .replace(/^Same host was investigated (\d+) min ago — that analysis is reused\.?/m, "The same host was analyzed $1 min ago — that analysis is shown again.");
}
