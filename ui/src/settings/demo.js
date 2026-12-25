// Demo data of the Settings tab (?demo=1)
const now = () => Date.now() / 1000;

export function demoSettings() {
  const g = (id, title, how, items) => ({ id, title, how, configured: items.some((i) => i[1]),
    items: items.map(([label, value, key]) => ({ label, value, key: key || label })) });
  return { read_only: true,
    backup: { state: "ok", time: Math.floor(now()) - 3600 * 5, file: "hydra-backup-20261221-021700.tar.gz",
      size: 48234496, count: 7, keep: 7, dir: "/var/backups/hydra", daily: "true", message: "" },
    webhook: { url: "https://keep-api.hydra.example.lan/alerts/event/zabbix", admin: true, key_set: true, script: true },
    groups: [
      g("general", "General", "sudo ./install.sh 1", [["Base domain", "hydra.example.lan"], ["Server IP", "10.0.0.81"],
        ["Time zone", "Europe/Belgrade"], ["Optional modules", "rundeck,stackstorm"]]),
      g("ai", "AI / LLM", "sudo ./install.sh 1", [["Mode (external / local)", "local"], ["Engine (vllm / ollama)", "ollama"],
        ["Model", "qwen3.5:4b"], ["Max context (tokens)", "16384"]]),
      g("zabbix", "Zabbix", "hydra install  (asks the URL and the API token; Enter keeps the rest)", [["Web URL", ""], ["API URL", ""]]),
      g("email", "Email (SMTP)", "sudo ./install.sh 1", [["SMTP server", ""], ["L2/L3 recipients", ""]]),
    ] };
}

export const demoUsers = () => ({ mode: "local", me: "admin", users: [
  { username: "admin", displayname: "Hydra administrator", role: "superadmin", builtin: true, disabled: false },
  { username: "ana.p", displayname: "Ana Petrović", role: "admin", builtin: false, disabled: false },
  { username: "marko", displayname: "Marko M.", role: "admin", builtin: false, disabled: true }] });

export const demoInventory = () => ({ max_age_days: 14, max_upload_mb: 80, total: 526, counts: { vm: 412, esxi: 18, datastore: 22, device: 74 },
  imports: [
    { scope: "rvtools:vc01.example.lan", source: "rvtools", filename: "RVTools_export_all.xlsx", imported_by: "admin", ts: now() - 3 * 86400, age_days: 3, records: 452, warnings: "" },
    { scope: "devices:network", source: "sheet", filename: "network.xlsx", imported_by: "ana.p", ts: now() - 20 * 86400, age_days: 20, records: 74, warnings: "" }],
  history: [] });

export const demoSkills = () => ({ writable: true, incidents: [{ id: "48190", host: "app-srv-04.linux", name: "/var: Disk space is low" }],
  template: "# New skill\n\n## Goal\n…",
  rule_fields: { zabbix_groups: "Zabbix host group", zabbix_templates: "Zabbix template", zabbix_tags: "Zabbix tag",
    alert_words: "Alert name", inventory_kind: "Inventory kind", inventory_role: "Inventory role", os_words: "Operating system" },
  skills: [["cross_correlation", "standard"], ["disk_space", "standard"], ["hardware_oob", "standard"], ["postgresql", "edited"],
    ["oracle_db", "user"], ["storage", "standard"], ["vmware", "standard"], ["windows_server", "standard"]].map(([n, o], i) => ({
    name: n, origin: o, enabled: n !== "storage", description: `Demo description of ${n}.`,
    rules: n === "postgresql" ? { zabbix_templates: ["PostgreSQL by Zabbix agent 2"] } : n === "oracle_db" ? { zabbix_templates: ["Oracle*"], alert_words: ["ORA-"] } : {},
    rules_default: n === "disk_space",
    updated_by: o === "standard" ? "" : "admin", updated_at: now() - i * 86400, lines: 60 })) });

export const demoAnomaly = () => {
  const d = { on: true, every_min: 10, days: 7, new_sev: 4, surge_ratio: 10, surge_min: 50, stop_hours: 48, stop_min: 5,
    max_per_host: 5, max_total: 50, sim_th: 0.5, ignore: [] };
  return { settings: { ...d, ignore: ["cron", "session opened"] }, defaults: d, custom: ["ignore"], updated_by: "admin",
    updated_at: now() - 7200, history: [{ at: now() - 7200, by: "admin", action: "save", changed: ["ignore"] }],
    summary: { on: true, at: now() - 120, findings: 1, error: "", ms: 84, every_min: 10, runs: 12, hosts_with_findings: 1,
      stats: { hosts: 24, candidates: 9, known: 1840, templates: 212, variants: 5 } },
    hosts: [{ host: "access-sw-17", lines: 5120 }, { host: "app-srv-04.linux", lines: 98000 }, { host: "app-linux-01", lines: 1500 }] };
};

export const demoPreview = (host, sim) => ({ ok: true, host, sim_th: sim, records: 41, templates: sim >= 0.7 ? 14 : 9, items: [
  { template: "%LINK-3-UPDOWN: Interface <*> changed state to <*>", n: 64, severity_name: "err", variants: sim >= 0.7 ? 2 : 6,
    examples: ["%LINK-3-UPDOWN: Interface Gi1/0/5, changed state to down", "%LINK-3-UPDOWN: Interface Gi1/0/7, changed state to up"] },
  { template: "sshd: Accepted password for <*> from ‹ip› port ‹n› ssh2", n: 310, severity_name: "info", variants: 4,
    examples: ["sshd: Accepted password for admin from ‹ip› port ‹n› ssh2", "sshd: Accepted password for ana from ‹ip› port ‹n› ssh2"] },
  { template: "%PLATFORM-2-PS_FAIL: Power supply ‹n› failed", n: 3, severity_name: "crit", variants: 1,
    examples: ["%PLATFORM-2-PS_FAIL: Power supply ‹n› failed"] },
] });
