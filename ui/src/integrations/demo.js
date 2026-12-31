// Demo data for the INTEGRATIONS tab (?demo=1): example addresses only.
export function demoIntegrations() {
  const now = Math.floor(Date.now() / 1000);
  const d = (min, channel, to, host, severity, ok, detail) => ({ t: now - min * 60, channel, to, event: String(41000 + min), host, severity,
    subject: `[Hydra AI] ${severity} | ${host} | High CPU utilization`, ok, detail });
  return {
    file: "runtime/notify/notify.conf",
    rules: [
      { line: 21, kind: "email", text: "email level=disaster to=noc@example.lan,l3@example.lan", level: "disaster", group: "every", host: "every",
        when: "always", to: ["noc@example.lan", "l3@example.lan"], name: "", missing: false },
      { line: 22, kind: "email", text: 'email level=high group="Linux servers" to=l2-linux@example.lan', level: "high", group: "Linux servers",
        host: "every", when: "always", to: ["l2-linux@example.lan"], name: "", missing: false },
      { line: 23, kind: "email", text: "email level=warning days=mon-fri hours=08-16 to=noc-day@example.lan", level: "warning", group: "every",
        host: "every", when: "mon,tue,wed,thu,fri 08:00–16:00", to: ["noc-day@example.lan"], name: "", missing: false },
      { line: 25, kind: "webhook", text: "webhook level=high name=mattermost", level: "high", group: "every", host: "every", when: "always",
        to: [], name: "mattermost", missing: false },
    ],
    errors: [],
    webhooks: [{ name: "mattermost", server: "chat.example.lan", format: "text", used: true }],
    mail_to: ["noc@example.lan"],
    loadtest_email: ["loadtest@example.lan"],
    smtp: true,
    deliveries: [
      d(3, "email", "noc@example.lan, l3@example.lan", "db01.example.lan", "Disaster", true, "accepted by the SMTP server"),
      d(3, "webhook", "mattermost", "db01.example.lan", "Disaster", true, "HTTP 200"),
      d(17, "email", "l2-linux@example.lan", "web02.example.lan", "High", true, "accepted by the SMTP server"),
      d(17, "webhook", "mattermost", "web02.example.lan", "High", false, "URLError: timed out"),
      d(42, "email", "noc@example.lan", "sw-core-1.example.lan", "Warning", true, "accepted by the SMTP server"),
    ],
  };
}
