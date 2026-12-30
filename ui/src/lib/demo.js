// Demo data for ?demo=1 (no server needed; clearly marked DEMO DATA in the top bar).

const demo = { firing: 120, high: 14, reports: 9, t: 0 };
const T0 = Math.floor(Date.now() / 1000);   // fixed times, like the real server
export function demoStatus() {
  demo.t += 1;
  if (demo.t % 2 === 0) demo.firing += 1 + Math.floor(Math.random() * 2);
  if (demo.t % 5 === 0) { demo.high += 1; demo.lastHigh = Date.now() / 1000; }
  if (demo.t % 7 === 0) { demo.reports += 1; demo.lastAi = Date.now() / 1000; }
  const svc = (state, detail, latency_ms) => ({ state, detail, latency_ms });
  return {
    overall: "warn", problems: 1, age_s: 2, domain: "hydra.example.lan",
    modules: ["zammad"], k8s_enabled: true, siem_enabled: false, netbox_mode: "local", model: "Qwen/Qwen3.6-35B-A3B",
    urls: { zabbix: "#", keep: "#", netbox: "#", superset: "#", zammad: "#" },
    services: {
      zabbix: svc("ok", "Zabbix 7.0.2", 18), keep: svc("ok", "API running", 9), holmes: svc("ok", "ready", 4),
      vllm: svc("ok", "Qwen3.6-35B-A3B", 41), email: svc("ok", "SMTP reachable", 3), netbox: svc("ok", "local NetBox", 12),
      k8s: svc("ok", "read-only access"), devices: svc("ok", "340 logs/min"), vector: svc("ok", "receiving logs", 1),
      clickhouse: svc("ok", "22 ms query", 6), superset: svc("ok", "running", 15), authelia: svc("ok", "SSO running", 3),
      zammad: svc("ok", "running", 9), siem: svc("disabled", "not configured (optional)"), inventory: svc("ok", "412 VMs · 18 ESXi · 96 devices · 3 d old"),
      drain3: svc("warn", "1 unusual · 24 devices", 84),
    },
    anomaly: { on: true, at: Math.floor(Date.now() / 1000) - 120, findings: 1, error: "", ms: 84, every_min: 10, runs: 3 + Math.floor(demo.t / 6),
      hosts_with_findings: 1, stats: { hosts: 24, candidates: 9, known: 1840, templates: 212, variants: 5 } },
    zabbix_configured: true,
    incidents: demoIncidents(),
    severity_counts: { "disaster": 1, "high": 1, "average": 2, "warning": 2, "information": 1, "not classified": 0 },
    resolved_minutes: 60,
    recently_resolved: [
      { id: "48211", name: "Interface Gi1/0/24 down", host: "sw-core-02", ip: "10.20.0.3", severity: "high", state: "resolved",
        started: Math.floor(Date.now() / 1000) - 2400, last: Math.floor(Date.now() / 1000) - 600, report_at: Math.floor(Date.now() / 1000) - 2200 },
    ],
    metrics: {
      logs_per_min: 300 + Math.floor(Math.random() * 80), alerts_15m: 17, alerts_active: 6,
      alerts_firing_total: demo.firing, alerts_high_total: demo.high, ai_reports_today: demo.reports,
      ai_reports_total: 400 + demo.reports, last_ai_report_ts: demo.lastAi || Date.now() / 1000 - 760,
      last_high_alert_ts: demo.lastHigh || Date.now() / 1000 - 900,
    },
  };
}

function demoIncidents() {
  const now = T0;
  const D = 86400;
  return [
    { id: "48213", ai_status: "finished", trigger_id: "23011", severity: "disaster", name: "Interface Gi1/0/24(Uplink to core-sw-02): Link down",
      host: "access-sw-17", host_ip: "10.20.14.17", environment: "production", inv: "access switch · DC1 R14 · Cisco C9300-48P",
      started_ts: now - 420, last_ts: now - 35, occurrences: 3, history: [now - 420, now - 12 * D, now - 41 * D + 600].slice(0, 3),
      ai_ts: now - 180,
      ai_analysis: "Most likely cause: physical failure on uplink port Gi1/0/24.\n\n" +
        "Evidence:\n• Syslog 07:41:12 — LINK-3-UPDOWN Gi1/0/24 down, no CRC errors before.\n" +
        "• NetBox: Gi1/0/24 is connected by cable #A-1182 to core-sw-02 Te1/1/7 (rack R14).\n" +
        "• Zabbix: core-sw-02 Te1/1/7 went down at the same moment → cable or optic problem, not configuration.\n" +
        "• Same trigger fired 12 days ago; it was resolved after SFP replacement (ticket in comment).\n\n" +
        "Suggestion for L2: check the SFP and cable #A-1182 in rack R14; redundant uplink Gi1/0/23 is up, traffic is not interrupted.\n" +
        "Check the optic levels on the switch (show interface transceiver) before replacing the SFP." },
    { id: "48207", ai_status: "analyzing", ai_secs: 245, ai_step: 5, ai_max: 15, ai_phase: "tools", ai_tool: "zabbix_request", ai_idle: 12,
      ai_stages: [{ name: "alert", text: "Zabbix alert received" }, { name: "history", text: "first time in 24 h" }],
      ai_steps: [{ kind: "think", round: 1, secs: 31 }, { kind: "tool", tool: "zabbix_request", status: "success", secs: 1.2, desc: "event.get 48207" },
        { kind: "think", round: 2, secs: 40 }, { kind: "tool", tool: "zabbix_request", status: "running", secs: 0 }], trigger_id: "19876", severity: "high", name: "High CPU utilization (over 90% for 10m)", host: "fw-edge-01",
      host_ip: "10.0.0.1", environment: "production", started_ts: now - 95, last_ts: now - 20, occurrences: 1, history: [],
      ai_ts: 0, ai_analysis: "" },
    { id: "48190", ai_status: "queued", ai_pos: 1, trigger_id: "20441", severity: "average", name: "/var: Disk space is low (used > 85%)", host: "app-srv-04.linux", inv: "VM on esx03 · PROD · DS-07 94%",
      host_ip: "10.30.2.4", environment: "staging", started_ts: now - 3600 * 3, last_ts: now - 300, occurrences: 5, ack: true, ack_user: "Ana Petrovic",
      history: [now - 3600 * 3, now - 2 * D, now - 6 * D, now - 13 * D, now - 27 * D], ai_ts: 0, ai_analysis: "" },
    { id: "48177", ai_status: "failed", ai_msg: "HolmesGPT is not responding (timeout)", trigger_id: "18002", severity: "warning", name: "MSSQLSERVER service is not running", host: "backup-proxy-01",
      host_ip: "10.20.7.18", environment: "production", started_ts: now - 3600 * 5, last_ts: now - 3600 * 5, occurrences: 1,
      history: [], ai_ts: 0, ai_analysis: "" },
    { id: "silent:core-fw-02", kind: "silent", severity: "warning", name: "No logs received from core-fw-02 for 95 min",
      host: "core-fw-02", host_ip: "10.0.0.2", environment: "", trigger_id: "", started_ts: now - 35 * 60, last_ts: now - 95 * 60,
      occurrences: 1, history: [], ai_ts: 0, ai_analysis: "", silent_min: 95, events_24h: 18240 },
    { id: "logx:access-sw-17:1a2b3c", kind: "logx", severity: "average", host: "access-sw-17", host_ip: "10.20.14.17",
      name: "New kind of log record on access-sw-17: %PLATFORM-2-PS_FAIL: Power supply <*> failed",
      logx: { kind: "new", template: "%PLATFORM-2-PS_FAIL: Power supply <*> failed", examples: ["%PLATFORM-2-PS_FAIL: Power supply 2 failed"],
        variants: 1, severity_name: "crit", recent: 3, per_hour_now: 2.6, per_hour_usual: 0, days: 7 },
      environment: "", trigger_id: "", started_ts: now - 1500, last_ts: now - 60, occurrences: 1, history: [], ai_ts: 0, ai_analysis: "" },
    { id: "48150", ai_status: "none", trigger_id: "17550", severity: "information", name: "Configuration changed (SNMP trap)", host: "dist-sw-03",
      host_ip: "10.20.0.3", environment: "production", started_ts: now - 3600 * 7, last_ts: now - 3600 * 7, occurrences: 2,
      history: [now - 3600 * 7, now - 9 * D], ai_ts: 0, ai_analysis: "" },
  ];
}

export function demoHosts() {
  const now = Date.now();
  const s = Math.floor(now / 1000);
  const top = (record, n, severity, from, to) => ({ record, n, severity, first_ts: s - from, last_ts: s - to });
  const base = [
    { host: "app-linux-01", ip: "10.20.31.12", lines: 98000, err: 3, warn: 12, kinds: 100, last_ts: now - 3000, unusual: 1,
      finding: { kind: "surge", template: "systemd: node_exporter.service: Failed with result 'exit-code'", severity: 4,
        recent: 2410, per_hour_now: 2190, per_hour_usual: 4, first_ts: s - 66 * 60, days: 7 },
      top: top("node_exporter: listen tcp: address ;‹n›: missing port in address", 2410, 3, 3960, 3) },
    { host: "access-sw-17", ip: "10.20.14.17", lines: 5120, err: 3, warn: 40, kinds: 41, last_ts: now - 60000, unusual: 2,
      finding: { kind: "new", template: "%PLATFORM-2-PS_FAIL: Power supply <*> failed", severity: 2, recent: 3,
        per_hour_now: 2.6, per_hour_usual: 0, first_ts: s - 25 * 60, days: 7 },
      top: top("%PLATFORM-2-PS_FAIL: Power supply ‹n› failed", 3, 2, 1500, 60) },
    { host: "db-app-02", ip: "10.20.40.2", lines: 1400, err: 0, warn: 0, kinds: 22, last_ts: now - 20000, unusual: 1,
      finding: { kind: "stop", template: "postgres: checkpoint complete: wrote <*> buffers", severity: 6, recent: 0,
        per_hour_now: 0, per_hour_usual: 12, first_ts: s - 2 * 3600, days: 7 } },
    { host: "app-win-01", ip: "10.20.32.13", lines: 6100, err: 0, warn: 5, kinds: 42, last_ts: now - 41000,
      top: top("Service Control Manager: The Windows Update service terminated unexpectedly", 5, 4, 2900, 41) },
    { host: "esx07", ip: "10.20.5.7", lines: 0, err: 0, warn: 0, kinds: 0, last_ts: now - 102 * 60000, silent: true },
    { host: "hydra-ops", ip: "10.20.0.11", lines: 2100, err: 0, warn: 0, kinds: 17, last_ts: now - 9000 },
  ];
  for (let i = 1; i <= 30; i++) {
    const err = i % 11 === 0 ? 2 : 0, warn = i % 4 === 0 ? 3 : 0;
    base.push({ host: `app-srv-${String(i).padStart(2, "0")}`, ip: `10.20.31.${i}`, lines: 800 + i * 37, err, warn,
      kinds: 9 + (i % 13), last_ts: now - i * 4000,
      top: err ? top("kernel: EXT4-fs error (device sda‹n›): ext4_find_entry: reading directory lblock ‹n›", err, 3, 1800, 300)
        : warn ? top("sshd: Failed password for invalid user ‹n› from ‹ip› port ‹n› ssh2", warn, 4, 2400, 600) : null });
  }
  for (const x of base) x.state = x.silent ? "silent" : x.err ? "err" : x.warn ? "warn" : "ok";
  return { hosts: base, silent_minutes: 60 };
}

export function demoHost(host) {
  return { host, window: "1 hour", lines: 98000, err: 3, warn: 12, kinds: 100,
    unusual: [{ kind: "surge", template: "systemd: node_exporter.service: Failed with result 'exit-code'", severity_name: "warning",
      recent: 2410, per_hour_now: 2190, per_hour_usual: 4, variants: 1, days: 7 }], top: [
    { record: "node_exporter: listen tcp: address ;‹n›: missing port in address", n: 2410, severity: 3 },
    { record: "systemd: node_exporter.service: Failed with result 'exit-code'", n: 2410, severity: 4 },
    { record: "kernel: eth0: Link is Up - ‹n›Gbps/Full", n: 12, severity: 6 },
    { record: "sshd: Accepted publickey for root from ‹ip› port ‹n› ssh2", n: 860, severity: 6 },
    { record: "CRON[‹n›]: (root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)", n: 92000, severity: 6 },
  ] };
}

export function demoArchive(q) {
  const now = Date.now() / 1000;
  const rows = [
    { id: "48190", name: "/var: Disk space is low (used > 85%)", host: "app-srv-04.linux", ip: "10.20.31.4", severity: "high", state: "open", started: now - 5400, last: now - 60, report_at: now - 5000 },
    { id: "47911", name: "Interface Gi1/0/24(): Link down", host: "access-sw-17", ip: "10.20.14.17", severity: "disaster", state: "resolved", started: now - 86400 * 2, last: now - 86400 * 2 + 1260, report_at: now - 86400 * 2 },
    { id: "46420", name: "High CPU utilization (over 90% for 5m)", host: "db-app-02", ip: "10.20.40.2", severity: "warning", state: "closed", started: now - 86400 * 9, last: now - 86400 * 9 + 3600, report_at: 0 },
  ];
  const w = q.toLowerCase();
  return { results: rows.filter((r) => [r.id, r.name, r.host, r.ip].join(" ").toLowerCase().includes(w)) };
}

/** Streamed AI answer for the demo chat (same events as /api/ask/stream) */
export const DEMO_STREAM = [
  [0, { type: "start" }],
  [700, { type: "thought", content: "Checking the host state in Zabbix and the latest logs." }],
  [500, { type: "tool_start", id: "1", tool: "zabbix_problem_get" }],
  [1200, { type: "tool_end", id: "1", tool: "zabbix_problem_get", description: "Active problems for host core-sw-01", status: "success",
    params: '{"hostids": ["10501"], "recent": true}', preview: '[{"eventid": "48211", "name": "Interface Gi1/0/24: Link down", "severity": "4"}]' }],
  [400, { type: "tool_start", id: "2", tool: "clickhouse_query" }],
  [1100, { type: "tool_end", id: "2", tool: "clickhouse_query", description: "Syslog for core-sw-01, last 60 min", status: "success",
    params: "SELECT timestamp, message FROM hydra.logs WHERE host = 'core-sw-01' ORDER BY timestamp DESC LIMIT 50",
    preview: "07:41:12  %LINK-3-UPDOWN: Interface GigabitEthernet1/0/24, changed state to down" }],
  [400, { type: "info", text: "Compacting a long conversation history…" }],
  [900, { type: "done", analysis: "## Most likely cause\n\nPhysical failure on uplink port **Gi1/0/24**.\n\n| Source | Finding |\n|---|---|\n| Zabbix | Link down at 07:41 |\n| Syslog | `%LINK-3-UPDOWN` with no CRC errors before |\n\n- Check the SFP and cable in rack R14\n- Redundant uplink Gi1/0/23 is up\n\n```\nshow interfaces Gi1/0/24 transceiver\n```",
    conversation_history: [{ role: "demo" }], tool_calls: [], meta: { model: "demo" } }],
];

/** Earlier rated cases (?demo=1) */
/** Demo: what the AI did for a saved analysis (the AI timeline) */
export function demoAiWork(id) {
  return { event: id, from: "portal", secs: 131, model: "qwen3.6-35b-a3b",
    stages: [{ name: "alert", text: "Zabbix alert received" }, { name: "inventory", text: "VM on esx03 · PROD · DS-07 94%" },
      { name: "history", text: "3rd time in 24 h, flapping; earlier analysis 48120; 17 other hosts at the same time" },
      { name: "skills", text: "l2-network, cross-correlation" }],
    steps: [{ kind: "think", round: 1, secs: 14 },
      { kind: "tool", tool: "zabbix_request", status: "success", secs: 1.4, desc: "event.get 48213 and problems on core-sw-01" },
      { kind: "tool", tool: "hydra_clickhouse_query", status: "success", secs: 0.6, desc: "syslog of core-sw-01, 30 min before the alert" },
      { kind: "think", round: 2, secs: 22 },
      { kind: "tool", tool: "netbox_request", status: "no_data", secs: 0.9, desc: "cable trace of Gi1/0/24" },
      { kind: "answer", secs: 38 }] };
}

export function demoMemory(id) {
  if (id !== "48213") return { cases: [] };
  const now = Date.now() / 1000;
  return { cases: [
    { event: "47911", host: "access-sw-17", same_host: true, at: now - 12 * 86400, rating: 5, rated_by: "ana.p",
      conclusion: "Most likely cause: faulty SFP on uplink Gi1/0/24; no CRC errors before the link went down.",
      comment: "SFP replaced in rack R14, link stable since." },
    { event: "45120", host: "access-sw-09", same_host: false, at: now - 41 * 86400, rating: 1, rated_by: "marko",
      conclusion: "Spanning-tree reconvergence after a configuration change.", comment: "Wrong — the patch cable was unplugged during works." },
    { event: "44012", host: "core-sw-02", same_host: false, at: now - 60 * 86400, rating: 4, match: "meaning", similarity: 0.81,
      name: "Interface Te1/1/7: high error rate", conclusion: "Dirty fibre connector on the uplink between core-sw-02 and access-sw-17.",
      comment: "Cleaned the connector, errors stopped." },
  ] };
}
