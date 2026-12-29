// The system map: components (boxes), links and the tool cards of the WEB tab.
export const COLORS = { src: "#22d3ee", alert: "#f472b6", ai: "#a78bfa", data: "#60a5fa", auto: "#fbbf24" };
export const RO_COLOR = "#7c6bbd";
export const W = 178, H = 66;
// Regular grid: 5 columns × 3 rows (box centers)
export const C0 = 120, C1 = 385, C2 = 650, C3 = 915, C4 = 1180;
export const MAP_W = 1300;
const RA = 112, RB = 232, RC = 352, RD = 472;
export const LANE = 54;   // "lane" above the first row for the links HolmesGPT → Zabbix / Kubernetes

export const NODES = [
  { id: "zabbix", code: "H/01", name: "Zabbix", group: "src", x: C0, y: RA,
    role: "Monitors network, servers and Kubernetes. When it detects a problem, it sends an alert to Keep via webhook.",
    where: "Separate server (existing)", ports: "443 (web, API)" },
  { id: "keep", code: "H/02", name: "Keep", group: "alert", x: C1, y: RA,
    role: "Alert hub: merges duplicates, groups related alerts into incidents and runs workflows — AI investigation, email and archive.",
    where: "Hydra server (container)", ports: "8080 API, 3000 UI" },
  { id: "holmes", code: "H/03", name: "HolmesGPT", group: "ai", x: C2, y: RA,
    role: "AI investigator. For every High/Disaster alert it only READS Zabbix, NetBox, ClickHouse and Kubernetes and looks for the most likely root cause. It never changes anything. No web UI of its own: it runs in the background, and its analyses appear under INCIDENTS, in email and in Superset.",
    where: "Hydra server (container, no external route)", ports: "5050 (internal only)" },
  { id: "vllm", code: "H/04", name: "vLLM", group: "ai", x: C3, y: RA,
    role: "Language model (vLLM or Ollama). HolmesGPT asks it what to check and how to interpret the data. No web UI (API for HolmesGPT only).",
    where: "AI server", ports: "8000 (/v1)" },
  { id: "email", code: "H/05", name: "Email L2/L3", group: "alert", x: C0, y: RB,
    role: "Keep sends the alert and the finished AI analysis to on-call engineers via the internal SMTP server. No web UI — just an output to your mail server.",
    where: "Internal SMTP (existing)", ports: "587 / 25" },
  { id: "netbox", code: "H/06", name: "NetBox", group: "data", x: C3, y: RB,
    role: "Network map (source of truth): devices, ports, cables, VLANs, IP addresses and racks. HolmesGPT reads it with GET requests only.",
    where: "", ports: "" },
  { id: "k8s", code: "H/07", name: "Kubernetes", group: "src", x: C4, y: RA,
    role: "Cluster HolmesGPT can inspect through a ServiceAccount with ClusterRole \"view\" (no access to secrets).",
    where: "Kubernetes API (existing)", ports: "6443" },
  { id: "devices", code: "H/08", name: "Syslog", group: "src", x: C0, y: RC,
    role: "Devices that SEND logs (syslog): switches, routers, firewalls, servers. Not the same as NetBox: NetBox is the inventory, these are the devices themselves and their logs arriving at Vector on port 514.",
    where: "Data center", ports: "514 udp/tcp → Hydra" },
  { id: "vector", code: "H/09", name: "Vector", group: "data", x: C1, y: RC,
    role: "Receives logs, drops noise (INFO/DEBUG), buffers them on disk and writes them to ClickHouse in batches. Also records which device sent logs when (to detect silent sources) and receives AI reports from Keep. No web UI (runs in the background).",
    where: "Hydra server (container)", ports: "514, 8687 (external) · 8688/8689 (internal)" },
  { id: "clickhouse", code: "H/10", name: "ClickHouse", group: "data", x: C2, y: RC,
    role: "Archive: logs (90 days), AI reports and alert history (2 years). Old data is deleted automatically. No web UI of its own: data is explored in Superset (SQL Lab, dashboards).",
    where: "Storage server", ports: "8123 HTTP, 9000 native" },
  { id: "superset", code: "H/11", name: "Superset", group: "data", x: C3, y: RC,
    role: "Reports and charts: failure trends, MTTR, noisy devices and the AI analysis archive.",
    where: "Hydra server (container)", ports: "8088 (via Traefik)" },
  { id: "rundeck", code: "H/12", name: "Rundeck", group: "auto", x: C4, y: RB, module: "rundeck",
    role: "Push-button runbooks: an admin creates a job, L2/L3 run it deliberately, everything is logged (who, when, what).",
    where: "Hydra server (optional module)", ports: "4440 (via Traefik)" },
  { id: "stackstorm", code: "H/13", name: "StackStorm", group: "auto", x: C4, y: RC, module: "stackstorm",
    role: "Event-driven automation (rules, workflows, packs). Infrastructure actions only with human approval.",
    where: "Hydra server (optional module)", ports: "80 st2web (via Traefik)" },
  { id: "zammad", code: "H/17", name: "Zammad", group: "alert", x: C4, y: RD, module: "zammad",
    role: "Helpdesk for NOC, L1, L2, L3 and customers. Hydra opens one ticket per High/Disaster incident and adds the AI analysis as an internal note; Zammad's SLAs, escalations and rules decide who gets which email. Customers with a contract get a short notice (and, if allowed, the AI summary).",
    where: "Hydra server (optional module)", ports: "8080 nginx (via Traefik)" },
  { id: "siem", code: "H/14", name: "SIEM", group: "data", x: C1, y: RD,
    role: "Optional: Vector sends a copy of all logs (before the noise filter) to the security team's SIEM (one JSON per line, TCP or TLS). Nothing in Hydra depends on it: if it is unreachable, copies wait in a separate buffer, and when that fills up the newest are dropped.",
    where: "Security team SIEM (existing)", ports: "SIEM_ENDPOINT (.env)" },
  { id: "drain3", code: "H/16", name: "Drain3", group: "data", x: C2, y: RD,
    role: "Unusual logs: every few minutes Hydra compares each device with its own last days (ClickHouse counts every kind of record per hour) and Drain3 (open source, IBM) merges records that differ only in a word — another disk, port or user. New kinds of records, surges and records that stopped become Log Pattern Alerts in INCIDENTS. Settings → Unusual logs (Drain3) changes how sensitive it is.",
    where: "Inside the portal (no container of its own)", ports: "— (reads ClickHouse)" },
  { id: "inventory", code: "H/15", name: "Inventory", group: "data", x: C3, y: RD,
    role: "Where every machine lives: RVTools export from vCenter (VMs, ESXi hosts, datastores, snapshots) and device lists (Excel/CSV: switches, storage, UPS…). Imported in Settings → Inventory into ClickHouse. Before every AI question Hydra adds what this host is, where it runs and which neighbours also have an open alert.",
    where: "ClickHouse (hydra.inventory), imported in Settings", ports: "upload .xlsx / .csv" },
];
export const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));

// kind = flow (data flow) | ro (AI only reads)
// r: h = horizontal (same row) | v = vertical (same column) | dh = down then horizontal | up = up over the lane
export const EDGES = [
  { id: "zabbix-keep", from: "zabbix", to: "keep", kind: "flow", label: "webhook", r: "h" },
  { id: "keep-holmes", from: "keep", to: "holmes", kind: "flow", label: "/api/chat", r: "h" },
  { id: "holmes-vllm", from: "holmes", to: "vllm", kind: "flow", label: "LLM", r: "h" },
  { id: "keep-email", from: "keep", to: "email", kind: "flow", label: "report", r: "dh", off: -40 },
  { id: "keep-vector", from: "keep", to: "vector", kind: "flow", label: "archive", r: "v", off: 30 },
  { id: "devices-vector", from: "devices", to: "vector", kind: "flow", label: "syslog :514", r: "h" },
  { id: "vector-clickhouse", from: "vector", to: "clickhouse", kind: "flow", label: "batch 10 s", r: "h" },
  { id: "clickhouse-superset", from: "clickhouse", to: "superset", kind: "flow", label: "SELECT", r: "h" },
  { id: "holmes-zabbix", from: "holmes", to: "zabbix", kind: "ro", label: "R/O · Zabbix API", r: "up", off: -40, boff: 30 },
  { id: "holmes-netbox", from: "holmes", to: "netbox", kind: "ro", label: "R/O · GET", r: "dh", off: 40 },
  { id: "holmes-clickhouse", from: "holmes", to: "clickhouse", kind: "ro", label: "R/O · SELECT", r: "v", off: -10 },
  { id: "holmes-k8s", from: "holmes", to: "k8s", kind: "ro", label: "R/O · view", r: "up", off: 40, boff: -30 },
  { id: "vector-siem", from: "vector", to: "siem", kind: "flow", label: "log copy", r: "v", off: -30 },
  { id: "inventory-clickhouse", from: "inventory", to: "clickhouse", kind: "flow", label: "xlsx import",
    pts: [[C3, RD - H / 2], [C3, RD - 60], [C2 + 50, RD - 60], [C2 + 50, RC + H / 2 + 6]] },
  { id: "clickhouse-drain3", from: "clickhouse", to: "drain3", kind: "flow", label: "patterns / h", r: "v", off: -30 },
];

export const CARDS = [
  { id: "zabbix", code: "H/01", name: "ZABBIX", desc: "Network & server monitoring", color: COLORS.src },
  { id: "keep", code: "H/02", name: "KEEP", desc: "Alerts, incidents, AI triage", color: COLORS.alert },
  { id: "netbox", code: "H/06", name: "NETBOX", desc: "Ports, cables, VLANs, IPs", color: COLORS.data },
  { id: "rundeck", code: "H/12", name: "RUNDECK", desc: "Push-button runbooks", color: COLORS.auto, module: "rundeck" },
  { id: "stackstorm", code: "H/13", name: "STACKSTORM", desc: "Automation with approval", color: COLORS.auto, module: "stackstorm" },
  { id: "zammad", code: "H/17", name: "ZAMMAD", desc: "Tickets, SLAs, NOC queues", color: COLORS.alert, module: "zammad" },
  { id: "superset", code: "H/11", name: "SUPERSET", desc: "Trends, MTTR, AI archive", color: COLORS.data },
];

export const STATE_TEXT = { ok: "running", warn: "warning", down: "down", disabled: "disabled", unknown: "unknown" };
export const GROUP_NAME = { src: "SOURCE", alert: "ALERTS", ai: "AI", data: "DATA", auto: "AUTOMATION" };

export function visibleNode(n, s) {
  if (n.module) return (s?.modules || []).includes(n.module);
  if (n.id === "k8s") return Boolean(s?.k8s_enabled);
  return true;   // the SIEM box is always visible: grey ("not configured") until SIEM is enabled
}

// ---- geometry: broken lines (horizontal and vertical parts only) ----
function edgePoints(e) {
  if (e.pts) return e.pts;   // drawn by hand where the grid is full
  const a = NODE[e.from], b = NODE[e.to];
  const o = e.off || 0, bo = e.boff || 0, gap = 6;   // gap: the arrow stops a little before the box
  const dir = Math.sign(b.x - a.x) || 1;
  switch (e.r) {
    case "h": return [[a.x + dir * W / 2, a.y], [b.x - dir * (W / 2 + gap), b.y]];
    case "v": return b.y > a.y
      ? [[a.x + o, a.y + H / 2], [b.x + o, b.y - H / 2 - gap]]
      : [[a.x + o, a.y - H / 2], [b.x + o, b.y + H / 2 + gap]];   // upwards (Inventory → ClickHouse)
    case "dh": return [[a.x + o, a.y + H / 2], [a.x + o, b.y], [b.x - dir * (W / 2 + gap), b.y]];
    default:   // "up": up to the lane, horizontal, down onto the top of the target
      return [[a.x + o, a.y - H / 2], [a.x + o, LANE], [b.x + bo, LANE], [b.x + bo, b.y - H / 2 - gap]];
  }
}
export function edgePath(e) {
  const pts = edgePoints(e), R = 10;
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) {
    const [x, y] = pts[i];
    if (i === pts.length - 1) { d += ` L${x},${y}`; break; }
    const [px, py] = pts[i - 1], [nx, ny] = pts[i + 1];
    const r = Math.min(R, Math.hypot(x - px, y - py) / 2, Math.hypot(nx - x, ny - y) / 2);
    const ax = x - Math.sign(x - px) * r, ay = y - Math.sign(y - py) * r;
    const bx = x + Math.sign(nx - x) * r, by = y + Math.sign(ny - y) * r;
    d += ` L${ax},${ay} Q${x},${y} ${bx},${by}`;
  }
  return d;
}
/** label: in the middle of the longest part of the line */
export function edgeLabelPos(e) {
  const pts = edgePoints(e);
  let best = 0, at = [pts[0][0], pts[0][1]], vert = false;
  for (let i = 1; i < pts.length; i++) {
    const [px, py] = pts[i - 1], [x, y] = pts[i];
    const len = Math.hypot(x - px, y - py);
    if (len > best) { best = len; at = [(x + px) / 2, (y + py) / 2]; vert = px === x; }
  }
  return { x: at[0], y: at[1], vert };
}
