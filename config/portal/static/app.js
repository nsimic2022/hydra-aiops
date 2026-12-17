/* =============================================================================
   Hydra AIOps — interaktivna mapa sistema
   -----------------------------------------------------------------------------
   * Crta komponente (kocke) i veze između njih u SVG-u.
   * Na 5 s čita /api/status (read-only) i ažurira stanje i brojke.
   * Tačke ("paketi") se kreću SAMO kada se nešto stvarno desi:
       novi Zabbix alarm, nova AI analiza, novi logovi u ClickHouse-u.
   * ?demo=1 u adresi prikazuje izmišljene podatke (jasno označeno).
   Bez spoljnih biblioteka i bez CDN-a (air-gapped).
   ============================================================================= */
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const POLL_MS = 5000;
  const DEMO = new URLSearchParams(location.search).has("demo");
  const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const COLORS = {
    src: "#22d3ee", alert: "#f472b6", ai: "#a78bfa", data: "#60a5fa", auto: "#fbbf24",
  };

  // ---------------------------------------------------------------------------
  // Komponente: položaj (centar), grupa i opis
  // ---------------------------------------------------------------------------
  const W = 178, H = 66;
  // Pravilna mreža: 5 kolona × 3 reda (centri kocki)
  const C0 = 120, C1 = 385, C2 = 650, C3 = 915, C4 = 1180;
  const MAP_W = 1300;     // širina mape (viewBox)
  const RA = 112, RB = 232, RC = 352, RD = 472;
  const LANE = 54;        // "traka" iznad prvog reda za veze HolmesGPT → Zabbix / Kubernetes
  const NODES = [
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
    { id: "siem", code: "H/14", name: "SIEM", group: "data", x: C1, y: RD,
      role: "Optional: Vector sends a copy of all logs (before the noise filter) to the security team's SIEM (one JSON per line, TCP or TLS). Nothing in Hydra depends on it: if it is unreachable, copies wait in a separate buffer, and when that fills up the newest are dropped.",
      where: "Security team SIEM (existing)", ports: "SIEM_ENDPOINT (.env)" },
  ];
  const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));

  // ---------------------------------------------------------------------------
  // Veze: kind = flow (tok podataka) | ro (AI samo čita)
  // a/b = tačke na ivicama kocki ("t" gore, "b" dole, "l" levo, "r" desno, uz pomeraj)
  // ---------------------------------------------------------------------------
  // r: h = vodoravno (isti red) | v = uspravno (ista kolona) | dh = dole pa vodoravno | up = gore preko trake
  const EDGES = [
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
    { id: "holmes-k8s", from: "holmes", to: "k8s", kind: "ro", label: "R/O · view", r: "up", off: 40, boff: -30, k8s: true },
    { id: "vector-siem", from: "vector", to: "siem", kind: "flow", label: "log copy", r: "v", off: -30 },
  ];
  const EDGE = Object.fromEntries(EDGES.map((e) => [e.id, e]));

  // ---------------------------------------------------------------------------
  // Kartice za brzi pristup (samo alati sa web interfejsom)
  // ---------------------------------------------------------------------------
  const ICONS = {
    keep: '<path d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z"/><path d="M9 12l2 2 4-4"/>',
    netbox: '<rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><path d="M7 7h.01M7 17h.01M11 7h6M11 17h6"/>',
    superset: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    zabbix: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    rundeck: '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    stackstorm: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  };
  const CARDS = [
    { id: "zabbix", code: "H/01", name: "ZABBIX", desc: "Network & server monitoring", color: COLORS.src },
    { id: "keep", code: "H/02", name: "KEEP", desc: "Alerts, incidents, AI triage", color: COLORS.alert },
    { id: "netbox", code: "H/06", name: "NETBOX", desc: "Ports, cables, VLANs, IPs", color: COLORS.data },
    { id: "rundeck", code: "H/12", name: "RUNDECK", desc: "Push-button runbooks", color: COLORS.auto, module: "rundeck" },
    { id: "stackstorm", code: "H/13", name: "STACKSTORM", desc: "Automation with approval", color: COLORS.auto, module: "stackstorm" },
    { id: "superset", code: "H/11", name: "SUPERSET", desc: "Trends, MTTR, AI archive", color: COLORS.data },
  ];

  // ---------------------------------------------------------------------------
  // Stanje
  // ---------------------------------------------------------------------------
  let status = null;          // poslednji /api/status
  let prev = null;            // prethodne brojke (za otkrivanje novih događaja)
  let logTimer = null;        // tok logova
  let holmesTimer = null;     // "istraga u toku"
  const edgeEls = {};         // id → <path>
  const nodeEls = {};         // id → <g>
  const edgeActiveUntil = {}; // id → timestamp

  const svg = document.getElementById("map");
  const el = (name, attrs = {}, parent = null) => {
    const node = document.createElementNS(SVG_NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  };

  // ---------------------------------------------------------------------------
  // Geometrija
  // ---------------------------------------------------------------------------
  // Tačke prelomljene linije (samo vodoravni i uspravni delovi)
  function edgePoints(e) {
    const a = NODE[e.from], b = NODE[e.to];
    const o = e.off || 0, bo = e.boff || 0, gap = 6;   // gap: strelica staje malo pre kocke
    const dir = Math.sign(b.x - a.x) || 1;
    switch (e.r) {
      case "h": return [[a.x + dir * W / 2, a.y], [b.x - dir * (W / 2 + gap), b.y]];
      case "v": return [[a.x + o, a.y + H / 2], [b.x + o, b.y - H / 2 - gap]];
      case "dh": return [[a.x + o, a.y + H / 2], [a.x + o, b.y], [b.x - dir * (W / 2 + gap), b.y]];
      default:   // "up": gore do trake, vodoravno, dole na vrh odredišta
        return [[a.x + o, a.y - H / 2], [a.x + o, LANE], [b.x + bo, LANE], [b.x + bo, b.y - H / 2 - gap]];
    }
  }
  function edgePath(e) {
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
  // Natpis veze: na sredini najdužeg dela linije
  function edgeLabelPos(e) {
    const pts = edgePoints(e);
    let best = 0, at = [pts[0][0], pts[0][1]], vert = false;
    for (let i = 1; i < pts.length; i++) {
      const [px, py] = pts[i - 1], [x, y] = pts[i];
      const len = Math.hypot(x - px, y - py);
      if (len > best) { best = len; at = [(x + px) / 2, (y + py) / 2]; vert = px === x; }
    }
    return { x: at[0], y: at[1], vert };
  }

  // ---------------------------------------------------------------------------
  // Crtanje mape
  // ---------------------------------------------------------------------------
  function visibleNode(n, s) {
    if (n.module) return (s?.modules || []).includes(n.module);
    if (n.id === "k8s") return Boolean(s?.k8s_enabled);
    // SIEM kocka se uvek vidi: siva ("nije podešen") dok SIEM nije uključen
    return true;
  }

  function render(s) {
    svg.textContent = "";
    const defs = el("defs", {}, svg);
    const glow = el("filter", { id: "pktGlow", x: "-200%", y: "-200%", width: "500%", height: "500%" }, defs);
    el("feGaussianBlur", { stdDeviation: "2.4", result: "b" }, glow);
    const merge = el("feMerge", {}, glow);
    el("feMergeNode", { in: "b" }, merge);
    el("feMergeNode", { in: "SourceGraphic" }, merge);
    for (const [g, c] of Object.entries({ ...COLORS, ro: "#7c6bbd", idle: "#33404f" })) {
      const m = el("marker", { id: `arr-${g}`, viewBox: "0 0 10 10", refX: "8", refY: "5",
        markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" }, defs);
      el("path", { d: "M0,1 L9,5 L0,9", fill: "none", stroke: c, "stroke-width": "1.6" }, m);
    }

    // Visina mape prema prikazanim kockama (bez praznog prostora ispod)
    const shown = NODES.filter((n) => visibleNode(n, s));
    const bottom = Math.max(...shown.map((n) => n.y + H / 2)) + 22;
    svg.setAttribute("viewBox", `0 0 ${MAP_W} ${Math.round(bottom)}`);

    // Natpisi kolona
    const cols = [[C0, "SOURCES"], [C1, "INTAKE"], [C2, "AI INVESTIGATION"], [C3, "MODEL · DATA"], [C4, "EXTENSIONS"]];
    for (const [x, label] of cols) el("text", { x, y: 18, "text-anchor": "middle", class: "col-label" }, svg).textContent = label;

    // Okvir za opcione module
    const autos = NODES.filter((n) => n.group === "auto" && visibleNode(n, s));
    if (autos.length) {
      const ys = autos.map((n) => n.y);
      const top = Math.min(...ys) - H / 2 - 30, bottom = Math.max(...ys) + H / 2 + 10;
      el("rect", { x: C4 - W / 2 - 12, y: top, width: W + 24, height: bottom - top, rx: 12, class: "group-frame" }, svg);
      el("text", { x: C4, y: top + 17, "text-anchor": "middle", class: "group-label" }, svg).textContent = "OPTIONAL · MANUAL";
    }

    // Veze
    const edgeLayer = el("g", {}, svg);
    const labelLayer = el("g", {}, svg);
    for (const e of EDGES) {
      if (!visibleNode(NODE[e.from], s) || !visibleNode(NODE[e.to], s)) continue;
      const color = e.kind === "ro" ? "#7c6bbd" : COLORS[NODE[e.from].group];
      const path = el("path", { d: edgePath(e), class: `edge ${e.kind}`, "data-id": e.id,
        "marker-end": `url(#arr-${e.kind === "ro" ? "ro" : "idle"})` }, edgeLayer);
      path.style.setProperty("--edge-c", color);
      path.dataset.color = color;
      edgeEls[e.id] = path;

      const mid = edgeLabelPos(e);
      const g = el("g", { class: "edge-label", "data-edge": e.id }, labelLayer);
      // vodoravna linija: natpis iznad; uspravna: natpis na liniji (sa pozadinom)
      const txt = el("text", { x: mid.x, y: mid.vert ? mid.y + 4 : mid.y - 6, "text-anchor": "middle", class: "edge-label" }, g);
      txt.textContent = e.label;
      const bb = txt.getBBox();
      const bg = el("rect", { x: bb.x - 4, y: bb.y - 1, width: bb.width + 8, height: bb.height + 2, rx: 3, class: "edge-label-bg" });
      g.insertBefore(bg, txt);
    }

    // Kocke
    const nodeLayer = el("g", {}, svg);
    for (const n of NODES) {
      if (n.module && !visibleNode(n, s)) continue;
      const g = el("g", { class: "node", tabindex: "0", role: "button", "data-id": n.id,
        transform: `translate(${n.x - W / 2},${n.y - H / 2})` }, nodeLayer);
      g.style.setProperty("--node-c", COLORS[n.group]);
      el("rect", { class: "ring", x: -3, y: -3, width: W + 6, height: H + 6, rx: 14,
        "transform-origin": `${W / 2} ${H / 2}` }, g);
      el("rect", { class: "box-glow", width: W, height: H, rx: 11 }, g);
      el("rect", { class: "box", width: W, height: H, rx: 11 }, g);
      el("text", { class: "code", x: 14, y: 17 }, g).textContent = n.code;
      el("text", { class: "name", x: 14, y: 38, "data-name": "1" }, g).textContent = n.name;
      el("text", { class: "sub", x: 14, y: 55, "data-sub": "1" }, g).textContent = "…";
      el("circle", { class: "status unknown", cx: W - 14, cy: 14, r: 5 }, g);
      const ext = el("text", { class: "ext", x: W - 26, y: 18, "text-anchor": "end" }, g);
      ext.textContent = "";
      nodeEls[n.id] = g;
      g.addEventListener("click", () => activate(n.id));
      g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); activate(n.id); } });
      g.addEventListener("mouseenter", () => highlight(n.id));
      g.addEventListener("mouseleave", () => highlight(null));
      g.addEventListener("focus", () => highlight(n.id));
      g.addEventListener("blur", () => highlight(null));
      const title = el("title", {}, g);
      title.textContent = `${n.name} — ${n.role}`;
    }
  }

  function highlight(id) {
    svg.classList.toggle("map-dim", Boolean(id));
    svg.querySelectorAll(".hl").forEach((x) => x.classList.remove("hl"));
    if (!id) return;
    nodeEls[id]?.classList.add("hl");
    for (const e of EDGES) {
      if (e.from !== id && e.to !== id) continue;
      edgeEls[e.id]?.classList.add("hl");
      svg.querySelector(`g[data-edge="${e.id}"]`)?.classList.add("hl");
      nodeEls[e.from]?.classList.add("hl");
      nodeEls[e.to]?.classList.add("hl");
    }
  }

  // ---------------------------------------------------------------------------
  // Paketi (tačke koje putuju vezom)
  // ---------------------------------------------------------------------------
  function sendPacket(edgeId, { reverse = false, color = null, onDone = null } = {}) {
    const path = edgeEls[edgeId];
    if (!path) { onDone?.(); return; }
    markActive(edgeId);
    if (REDUCED_MOTION || document.hidden) { onDone?.(); return; }
    const len = path.getTotalLength();
    const c = color || path.dataset.color || "#c4b5fd";
    const start = path.getPointAtLength(reverse ? len : 0);
    const dot = el("circle", { r: 4, fill: c, class: "packet", cx: start.x, cy: start.y }, svg);
    const duration = Math.max(650, len * 3.1);
    const t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / duration);
      const eased = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      const pt = path.getPointAtLength((reverse ? 1 - eased : eased) * len);
      dot.setAttribute("cx", pt.x);
      dot.setAttribute("cy", pt.y);
      if (k < 1) requestAnimationFrame(step);
      else { dot.remove(); onDone?.(); }
    };
    requestAnimationFrame(step);
  }

  function chain(steps, delay = 0) {   // steps: [[edgeId, opts], ...]
    setTimeout(() => {
      const run = (i) => { if (i < steps.length) sendPacket(steps[i][0], { ...(steps[i][1] || {}), onDone: () => run(i + 1) }); };
      run(0);
    }, delay);
  }

  function markActive(edgeId) {
    edgeActiveUntil[edgeId] = Date.now() + 20000;
    edgeEls[edgeId]?.classList.add("active");
  }

  setInterval(() => {   // gašenje animacije veza bez saobraćaja
    const now = Date.now();
    for (const [id, until] of Object.entries(edgeActiveUntil)) {
      if (until < now) { edgeEls[id]?.classList.remove("active"); delete edgeActiveUntil[id]; }
    }
  }, 2000);

  // ---------------------------------------------------------------------------
  // Reakcija na stvarne događaje (razlika između dva čitanja statusa)
  // ---------------------------------------------------------------------------
  function onNewData(m) {
    if (!prev) { prev = { ...m }; return; }
    const d = (k) => Math.max(0, (m[k] || 0) - (prev[k] || 0));

    const newAlerts = d("alerts_firing_total");
    const newHigh = d("alerts_high_total");
    const newReports = d("ai_reports_total");

    for (let i = 0; i < Math.min(newAlerts, 6); i++) chain([["zabbix-keep"]], i * 280);
    for (let i = 0; i < Math.min(newHigh, 3); i++) chain([["zabbix-keep"], ["keep-holmes"]], 200 + i * 400);
    for (let i = 0; i < Math.min(newReports, 3); i++) {
      chain([["holmes-vllm", { reverse: true }], ["keep-holmes", { reverse: true }]], i * 500);
      chain([["keep-email"]], 1900 + i * 500);
      chain([["keep-vector"], ["vector-clickhouse"]], 2100 + i * 500);
    }
    prev = { ...m };
  }

  // Tok logova: učestalost prati stvaran broj logova u minutu
  function updateLogStream(perMin) {
    clearInterval(logTimer);
    logTimer = null;
    if (!perMin || perMin <= 0) return;
    const every = Math.max(450, Math.min(8000, 60000 / perMin));
    logTimer = setInterval(() => chain([["devices-vector"], ["vector-clickhouse"]]), every);
  }

  // "Istraga u toku": ozbiljan alarm stigao posle poslednje AI analize (do 10 min)
  function updateHolmesBusy(m) {
    const lastHigh = m.last_high_alert_ts || 0, lastAi = m.last_ai_report_ts || 0;
    const busy = lastHigh > lastAi && Date.now() / 1000 - lastHigh < 600;
    nodeEls.holmes?.classList.toggle("busy", busy);
    clearInterval(holmesTimer);
    holmesTimer = null;
    if (!busy) return;
    const ro = ["holmes-zabbix", "holmes-netbox", "holmes-clickhouse", "holmes-k8s"].filter((e) => edgeEls[e]);
    let i = 0;
    holmesTimer = setInterval(() => {
      sendPacket("holmes-vllm");
      setTimeout(() => sendPacket("holmes-vllm", { reverse: true }), 900);
      if (ro.length) sendPacket(ro[i++ % ro.length]);
    }, 2200);
    return busy;
  }

  // ---------------------------------------------------------------------------
  // Prikaz stanja
  // ---------------------------------------------------------------------------
  const STATE_TEXT = { ok: "running", warn: "warning", down: "down", disabled: "disabled", unknown: "unknown" };
  const fmt = (n) => (n === undefined || n === null ? "—" : Number(n).toLocaleString("sr-RS"));

  function ago(ts) {
    if (!ts) return "—";
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 60) return `${s} s ago`;
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} d ago`;
  }

  function nodeSubtitle(id, svc, m) {
    switch (id) {
      case "zabbix": return m.alerts_15m !== undefined ? `${fmt(m.alerts_15m)} alerts / 15 min` : svc?.detail;
      case "keep": return m.alerts_active !== undefined ? `${fmt(m.alerts_active)} active alerts` : svc?.detail;
      case "holmes":
        if (nodeEls.holmes?.classList.contains("busy")) return "investigating…";
        return m.ai_reports_today !== undefined ? `${fmt(m.ai_reports_today)} analyses today` : svc?.detail;
      case "vllm": return svc?.state === "ok" ? `${svc.detail} · ${svc.latency_ms} ms` : svc?.detail;
      case "devices": case "vector": return m.logs_per_min !== undefined ? `${fmt(m.logs_per_min)} logs/min` : svc?.detail;
      case "clickhouse": return svc?.state === "ok" ? `query ${svc.latency_ms} ms` : svc?.detail;
      default: return svc?.detail || "";
    }
  }

  // Naziv kocke koji zavisi od podešavanja (vLLM ili Ollama)
  function nodeName(n) {
    if (n.id === "vllm") return status?.ai_engine === "ollama" ? "Ollama" : "vLLM";
    return n.name;
  }

  function applyStatus(s) {
    const m = s.metrics || {};
    const llmName = s.ai_engine === "ollama" ? "Ollama" : "vLLM";
    if (nodeEls.vllm) nodeEls.vllm.querySelector("[data-name]").textContent = llmName;
    for (const n of NODES) {
      const g = nodeEls[n.id];
      if (!g) continue;
      const svc = s.services?.[n.id] || { state: "unknown", detail: "no data" };
      g.classList.toggle("disabled", svc.state === "disabled");
      const dot = g.querySelector(".status");
      dot.setAttribute("class", `status ${svc.state}`);
      const url = s.urls?.[n.id];
      g.querySelector(".ext").textContent = url ? "↗" : "ⓘ";
      g.setAttribute("aria-label", `${nodeName(n)}: ${STATE_TEXT[svc.state] || svc.state}. ${url ? "Opens the tool in a new tab." : "Shows details."}`);
      const sub = nodeSubtitle(n.id, svc, m) || "";
      g.querySelector("[data-sub]").textContent = sub.length > 25 ? `${sub.slice(0, 24)}…` : sub;
    }

    // Gornji indikator
    const pill = document.getElementById("overall-pill");
    const dot = document.getElementById("overall-dot");
    const text = document.getElementById("overall-text");
    pill.classList.remove("warn", "down");
    if (s.overall === "ok") { dot.className = "dot ok"; text.textContent = "SYSTEM OK"; }
    else if (s.overall === "warn") { pill.classList.add("warn"); dot.className = "dot warn"; text.textContent = `${s.problems} WARNING${s.problems === 1 ? "" : "S"}`; }
    else if (s.overall === "down") { pill.classList.add("down"); dot.className = "dot down"; text.textContent = `${s.problems} PROBLEM${s.problems === 1 ? "" : "S"}`; }
    else { dot.className = "dot"; text.textContent = "UNKNOWN"; }

    // Statusna traka
    renderSevBar(s);

    // Kartice
    for (const c of CARDS) {
      const card = document.querySelector(`.card[data-id="${c.id}"]`);
      if (!card) continue;
      const svc = s.services?.[c.id];
      card.querySelector(".dot").className = `dot ${svc?.state === "ok" ? "ok" : svc?.state === "warn" ? "warn" : svc?.state === "down" ? "down" : ""}`;
      if (s.urls?.[c.id]) card.href = s.urls[c.id];
    }
  }

  function renderCards(s) {
    const box = document.getElementById("cards");
    box.textContent = "";
    for (const c of CARDS) {
      if (c.module && !(s.modules || []).includes(c.module)) continue;
      const url = s.urls?.[c.id];
      if (!url) continue;
      const a = document.createElement("a");
      a.className = "card";
      a.dataset.id = c.id;
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.style.setProperty("--card-c", c.color);
      const icon = document.createElement("span");
      icon.className = "icon";
      const isvg = document.createElementNS(SVG_NS, "svg");
      isvg.setAttribute("viewBox", "0 0 24 24");
      isvg.innerHTML = ICONS[c.id];   // statične ikonice iz ovog fajla, nikad podaci sa servera
      icon.appendChild(isvg);
      const code = Object.assign(document.createElement("span"), { className: "code", textContent: c.code });
      const name = Object.assign(document.createElement("span"), { className: "name", textContent: c.name });
      const dot = Object.assign(document.createElement("span"), { className: "dot" });
      a.title = c.desc;   // opis samo kao napomena na hover
      a.append(dot, icon, code, name);
      box.appendChild(a);
    }
  }

  // ---------------------------------------------------------------------------
  // Klik: otvori alat ili prikaži detalje
  // ---------------------------------------------------------------------------
  const sideDetail = document.getElementById("side-detail");
  const pipe = document.getElementById("pipe");
  const pipeBody = document.getElementById("pipe-body");
  const pipeToggle = document.getElementById("pipe-toggle");

  // PIPELINE: podrazumevano skupljen; klik na naslov raširi/skupi i pomeri sve ispod
  function setPipe(open) {
    pipe.classList.toggle("collapsed", !open);
    pipeToggle.setAttribute("aria-expanded", open ? "true" : "false");
    pipeToggle.title = open ? "Collapse map" : "Show system map";
  }
  pipeToggle.addEventListener("click", () => setPipe(pipe.classList.contains("collapsed")));
  setPipe(false);

  function activate(id) {
    const url = status?.urls?.[id];
    if (url) { window.open(url, "_blank", "noopener,noreferrer"); return; }
    openDrawer(id);
  }

  function openDrawer(id, refresh = false) {
    const n = NODE[id];
    const svc = status?.services?.[id] || { state: "unknown", detail: "no data" };
    document.getElementById("drawer-code").textContent = `${n.code.replace("/", " / ")} · ${groupName(n.group)}`;
    document.getElementById("drawer-title").textContent = nodeName(n);
    document.getElementById("drawer-role").textContent = n.role;
    document.getElementById("drawer-dot").className = `dot ${["ok", "warn", "down"].includes(svc.state) ? svc.state : ""}`;
    document.getElementById("drawer-state").textContent = STATE_TEXT[svc.state] || svc.state;
    document.getElementById("drawer-detail").textContent = svc.detail || "—";
    document.getElementById("drawer-latency").textContent = svc.latency_ms !== undefined ? `${svc.latency_ms} ms` : "—";
    let where = n.where, ports = n.ports;
    if (id === "netbox") {
      const ext = status?.netbox_mode === "external";
      where = ext ? "Existing NetBox (outside Docker)" : "Hydra server (container)";
      ports = ext ? "443 (API)" : "8080 (preko Traefik-a)";
    }
    if (id === "vllm") {
      const ollama = status?.ai_engine === "ollama";
      const local = status?.ai_mode === "local";
      where = local
        ? `Hydra server (container${ollama && status?.ai_gpu === false ? ", CPU only" : ", GPU"}, no network egress)`
        : "AI server (zaseban)";
      ports = ollama ? "11434 (/v1)" : "8000 (/v1)";
      if (local) ports += " · internal only";
    }
    if (id === "clickhouse" && status?.clickhouse_mode === "local") {
      where = "Hydra server (container, isolated network)";
      ports = "8123 HTTP (internal only)";
    }
    document.getElementById("drawer-where").textContent = where || "—";
    document.getElementById("drawer-ports").textContent = ports || "—";
    const open = document.getElementById("drawer-open");
    const url = status?.urls?.[id];
    open.hidden = !url;
    if (url) open.href = url;
    openDetailId = id;
    sideDetail.hidden = false;
    pipeBody.classList.add("has-detail");
    if (!refresh) document.getElementById("side-back").focus();
  }

  // Povratak na listu incidenata (dugme, Esc)
  function closeDrawer() {
    openDetailId = null;
    sideDetail.hidden = true;
    pipeBody.classList.remove("has-detail");
  }
  let openDetailId = null;
  document.getElementById("side-back").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeDrawer(); });

  // ---------------------------------------------------------------------------
  // Aktuelni incidenti (desni panel) — Zabbix nivoi i boje + HolmesGPT analiza
  // ---------------------------------------------------------------------------
  // Zabbix 7 nivoi i boje (Problems by severity)
  const SEV_ORDER = ["disaster", "high", "average", "warning", "information", "not classified"];
  const SEV = {
    "disaster":       { label: "DISASTER", cls: "sev-disaster" },
    "high":           { label: "HIGH", cls: "sev-high" },
    "average":        { label: "AVERAGE", cls: "sev-average" },
    "warning":        { label: "WARNING", cls: "sev-warning" },
    "information":    { label: "INFORMATION", cls: "sev-info" },
    "not classified": { label: "NOT CLASSIFIED", cls: "sev-low" },
  };
  const sevOf = (s) => SEV[s] || SEV["not classified"];
  let lastIncKey = "";
  let sevFilter = null;           // klik na nivo u gornjem redu filtrira listu Incidents

  // Gornji red: broj aktivnih problema po Zabbix nivou (klik = filter, ponovni klik = svi)
  const sevTiles = {};
  (function buildSevBar() {
    const bar = document.getElementById("sevbar");
    for (const k of SEV_ORDER) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `sev-tile ${SEV[k].cls}`;
      b.setAttribute("role", "listitem");
      const lab = Object.assign(document.createElement("span"), { className: "sev-tile-k mono", textContent: SEV[k].label });
      const val = Object.assign(document.createElement("span"), { className: "sev-tile-v", textContent: "—" });
      b.append(lab, val);
      b.addEventListener("click", () => {
        sevFilter = sevFilter === k ? null : k;
        lastIncKey = "";
        if (status) { renderSevBar(status); renderIncidents(status); }
      });
      bar.appendChild(b);
      sevTiles[k] = { el: b, val };
    }
  })();

  function renderSevBar(s) {
    const c = s.severity_counts || {};
    const have = Object.keys(c).length > 0;
    for (const k of SEV_ORDER) {
      const n = have ? (c[k] || 0) : null;
      sevTiles[k].val.textContent = n === null ? "—" : String(n);
      sevTiles[k].el.classList.toggle("zero", n === 0);
      sevTiles[k].el.classList.toggle("active", sevFilter === k);
      sevTiles[k].el.setAttribute("aria-pressed", sevFilter === k ? "true" : "false");
      sevTiles[k].el.title = sevFilter === k ? "Show all incidents" : `Show only ${SEV[k].label}`;
    }
  }


  // ---------------------------------------------------------------------------
  // INCIDENTS: kartica po incidentu (engleski), klik = više detalja ispod linije
  // ---------------------------------------------------------------------------
  const SVGI = {
    network: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18"/>',
    windows: '<rect x="4" y="4" width="16" height="16" rx="1.5"/><path d="M12 4v16M4 12h16"/>',
    linux: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 10l3 2-3 2M13 15h4"/>',
    server: '<rect x="4" y="4" width="16" height="7" rx="1.5"/><rect x="4" y="13" width="16" height="7" rx="1.5"/><path d="M8 7.5h.01M8 16.5h.01"/>',
    power: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    cause: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    asset: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
    alert: '<path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17h.01"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    repeat: '<path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12"/><path d="M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/>',
    group: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 5.2a3 3 0 0 1 0 5.6M18 14.5a5.5 5.5 0 0 1 3 5.5"/>',
  };
  const svgIcon = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${SVGI[k]}</svg>`;

  // Vrsta opreme po imenu hosta i alarma (kasnije: Zabbix grupa hosta / šablon)
  const TYPE_RULES = [
    ["windows", "Windows Server Alert", /windows|\bwin[-_\d]|\bwin\b|mssql|\biis\b|hyper-v|exchange|active directory|\bdc[-_\d]/],
    ["network", "Network Alert", /\b(sw|switch|rtr|router|fw|firewall|core|dist|access|edge|asa|nexus|wlc|ap|lb)[-_\d]|interface|\b(gi|te|fa|eth|xe|ge)[\d/]|bgp|ospf|vlan|uplink|lacp|spanning|\bport\b|link down|snmp/],
    ["linux", "Linux Server Alert", /linux|ubuntu|debian|centos|rhel|rocky|alma|systemd|\/var|\/etc|\/home|kernel|nginx|apache|docker|ssh/],
    ["power", "Facility Alert", /\b(pdu|ups)[-_\d]|temperatur|humidity|\bfan\b|power supply|\bpsu\b|\brack\b/],
  ];
  function incType(x) {
    if (x.kind === "silent") return { icon: "alert", label: "Log Source Alert" };
    const t = `${x.host} ${x.name}`.toLowerCase();
    for (const [k, label, re] of TYPE_RULES) if (re.test(t)) return { icon: k, label };
    return { icon: "server", label: "Server Alert" };
  }
  // Uzrok (kategorija) po nazivu Zabbix trigera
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
  const incCause = (x) => {
    if (x.kind === "silent") return "No logs received";
    const t = (x.name || "").toLowerCase();
    for (const [re, label] of CAUSE_RULES) if (re.test(t)) return label;
    return "Other";
  };

  const fmtTime = (ts) => {
    if (!ts) return "—";
    try {
      return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZoneName: "shortOffset" })
        .format(new Date(ts * 1000)).replace(" at ", ", ");
    } catch (_) { return new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 19); }
  };
  function durEn(ts) {
    if (!ts) return "";
    const d = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (d < 60) return `${d}s`;
    if (d < 3600) return `${Math.round(d / 60)}m`;
    if (d < 86400) return `${Math.floor(d / 3600)}h ${Math.round((d % 3600) / 60)}m`;
    return `${Math.floor(d / 86400)}d ${Math.floor((d % 86400) / 3600)}h`;
  }
  const hel = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const iconEl = (k, cls = "") => { const s0 = hel("span", cls); s0.innerHTML = svgIcon(k); return s0.firstChild; };

  const openInc = new Set();            // rasklopljeni incidenti
  const rateDraft = new Map();          // ocena + komentar dok se kuca (preživi osvežavanje)
  const incChats = new Map();           // id incidenta → HolmesGPT chat (isti DOM, čuva razgovor)
  let pageSize = 10, page = 0;          // paginacija liste

  // INCIDENTS: skupljanje kao PIPELINE (podrazumevano rašireno)
  const incSec = document.getElementById("side-incidents");
  const incToggle = document.getElementById("inc-toggle");
  function setInc(open) {
    incSec.classList.toggle("collapsed", !open);
    incToggle.setAttribute("aria-expanded", open ? "true" : "false");
    incToggle.title = open ? "Collapse incidents" : "Show incidents";
  }
  incToggle.addEventListener("click", () => setInc(incSec.classList.contains("collapsed")));
  setInc(true);

  function renderIncidents(s) {
    const list = document.getElementById("inc-list");
    const all = Array.isArray(s.incidents) ? s.incidents : [];
    const inc = sevFilter ? all.filter((x) => x.severity === sevFilter) : all;

    // Dok se kuca (ocena ili chat u incidentu), ne crtamo ponovo (ne gubi se fokus)
    if (list.contains(document.activeElement) && document.activeElement.tagName === "TEXTAREA") return;
    const pages = Math.max(1, Math.ceil(inc.length / pageSize));
    if (page >= pages) page = pages - 1;
    const key = JSON.stringify([sevFilter, page, pageSize, inc.map((x) => [x.id, x.severity, x.ai_ts, x.last_ts, x.occurrences]),
      [...openInc], Math.floor(Date.now() / 30000), s.services?.clickhouse?.state, s.zabbix_configured]);
    if (key === lastIncKey) return;
    lastIncKey = key;
    list.replaceChildren();

    if (inc.length === 0) {
      // Nema aktivnih incidenata: ispod naslova INCIDENTS ne prikazuje se ništa
      renderPager(0, 1);
      return;
    }
    for (const x of inc.slice(page * pageSize, page * pageSize + pageSize)) list.appendChild(incCard(x, s));
    renderPager(inc.length, pages);
  }

  // Paginacija: 10 / 20 / 50 po strani
  function renderPager(total, pages) {
    const box = document.getElementById("inc-pager");
    box.replaceChildren();
    if (!total) return;
    const from = page * pageSize + 1, to = Math.min(total, (page + 1) * pageSize);
    const info = hel("span", "pg-info", `${from}–${to} of ${total}`);
    const sizes = hel("div", "pg-sizes");
    sizes.append(hel("span", "", "Per page:"));
    for (const n of [10, 20, 50]) {
      const b = hel("button", `pg-btn${n === pageSize ? " on" : ""}`, String(n));
      b.type = "button";
      b.addEventListener("click", () => { pageSize = n; page = 0; lastIncKey = ""; renderIncidents(status); });
      sizes.append(b);
    }
    const nav = hel("div", "pg-nav");
    const prevB = hel("button", "pg-btn", "‹ Prev"), nextB = hel("button", "pg-btn", "Next ›");
    prevB.type = nextB.type = "button";
    prevB.disabled = page === 0; nextB.disabled = page >= pages - 1;
    prevB.addEventListener("click", () => { page -= 1; lastIncKey = ""; renderIncidents(status); });
    nextB.addEventListener("click", () => { page += 1; lastIncKey = ""; renderIncidents(status); });
    nav.append(prevB, hel("span", "pg-info", `Page ${page + 1} / ${pages}`), nextB);
    box.append(sizes, info, nav);
  }

  function metaRow(dl, icon, label, value, cls = "") {
    const dt = hel("dt");
    dt.append(iconEl(icon), document.createTextNode(label));
    const dd = hel("dd", cls, value);
    dd.title = value;
    dl.append(dt, dd);
  }

  function incCard(x, s) {
    const sev = sevOf(x.severity);
    const type = incType(x);
    const open = openInc.has(x.id);
    const card = hel("article", `inc ${sev.cls}${open ? " open" : ""}`);

    const head = hel("div", "inc-head");
    head.tabIndex = 0;
    head.setAttribute("role", "button");
    head.setAttribute("aria-expanded", open ? "true" : "false");
    const toggle = () => {
      if (window.getSelection && String(window.getSelection()).length > 0) return;  // označavanje teksta ≠ klik
      if (openInc.has(x.id)) openInc.delete(x.id); else openInc.add(x.id);
      lastIncKey = "";
      renderIncidents(status);
    };
    head.addEventListener("click", toggle);
    head.addEventListener("keydown", (ev) => {
      if (ev.target !== head) return;
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggle(); }
    });

    // 1) vrsta, naslov, nivo (+ link na Zabbix kada je otvoren)
    const c1 = hel("div", "inc-col");
    const typeRow = hel("div", "inc-type");
    const ico = hel("span", "inc-ico");
    ico.innerHTML = svgIcon(type.icon);
    typeRow.append(ico, hel("span", "", type.label));
    const title = hel("div", "inc-title", x.name || "(no name)");
    title.title = x.name || "";
    const badges = hel("div", "inc-badges");
    badges.append(hel("span", "sev-badge", sev.label));
    if ((x.occurrences || 1) > 1) {
      const r = hel("span", "rep-badge", `↻ ${x.occurrences}× / 30d`);
      r.title = "Same problem (same Zabbix trigger) in the last 30 days";
      badges.append(r);
    }
    c1.append(typeRow, title, badges);
    const zurl = s.urls?.zabbix;
    if (open && zurl && x.trigger_id) {
      const l = hel("a", "mini-btn zlink", "Open in Zabbix ↗");
      l.href = `${zurl.replace(/\/+$/, "")}/tr_events.php?triggerid=${encodeURIComponent(x.trigger_id)}&eventid=${encodeURIComponent(x.id)}`;
      l.target = "_blank"; l.rel = "noopener noreferrer";
      l.addEventListener("click", (ev) => ev.stopPropagation());
      c1.append(l);
    }

    // 2) uzrok i pogođeni uređaj (+ ranija pojavljivanja kada je otvoren)
    const c2 = hel("div", "inc-col");
    const cause = hel("div", "inc-v link");
    cause.append(iconEl("cause"), document.createTextNode(incCause(x)));
    const asset = hel("div", "inc-v link");
    asset.append(iconEl("asset"), document.createTextNode(x.host || "—"));
    c2.append(hel("p", "inc-k", "Cause"), cause, hel("p", "inc-k", "Assets Affected"), asset,
      hel("div", "inc-ip", x.host_ip || "IP —"));
    if (open) {
      const prevs = (x.history || []).filter((t) => t !== x.started_ts).slice(0, 4);
      c2.append(hel("p", "inc-k prev-k", "Previous occurrences (30 days)"));
      const ul = hel("ul", "hist");
      if (prevs.length) for (const t of prevs) ul.append(hel("li", "", fmtTime(t)));
      else ul.append(hel("li", "none", "none"));
      c2.append(ul);
    }

    // 3) ID, vremena, ponavljanje, okruženje (+ trigger i trajanje kada je otvoren)
    const c3 = hel("div", "inc-col");
    const dl = hel("dl", "inc-meta");
    const silent = x.kind === "silent";
    metaRow(dl, "alert", "Event ID:", silent ? "— (Hydra check)" : (x.id || "—"));
    if (open && !silent) metaRow(dl, "alert", "Trigger ID:", x.trigger_id || "—");
    metaRow(dl, "clock", silent ? "Last Log:" : "Last Seen:", fmtTime(x.last_ts || x.started_ts));
    metaRow(dl, "clock", silent ? "Alert Since:" : "First Seen:", fmtTime(x.started_ts));
    if (open) metaRow(dl, "clock", "Duration:", durEn(x.started_ts) || "—");
    metaRow(dl, "repeat", "Occurrences:", (x.occurrences || 1) > 1 ? `${x.occurrences}× in 30 days` : "First time (30 days)",
      (x.occurrences || 1) > 1 ? "warn" : "");
    metaRow(dl, "group", "Environment:", x.environment || "—");
    if (open) metaRow(dl, "network", "Source:", silent ? "Hydra (Vector → ClickHouse)" : "Zabbix → Keep");
    c3.append(dl);

    // 4) analiza (najviše 6 redova, skrol)
    const c4 = hel("div", "inc-col ana");
    const ah = hel("div", "ana-head");
    ah.append(hel("span", "", "Analysis"));
    if (x.ai_analysis && open) {
      ah.append(hel("span", "", `· ${durEn(x.ai_ts)} ago`));
      c4.append(ah, hel("p", "ana-wait", "Full analysis and HolmesGPT chat below ↓"));
    } else if (x.ai_analysis) {
      ah.append(hel("span", "", `· ${durEn(x.ai_ts)} ago`));
      const t = hel("p", "ana-text", x.ai_analysis);
      t.addEventListener("click", (ev) => ev.stopPropagation());   // skrol/označavanje ne rasklapa karticu
      c4.append(ah, t);
    } else if (x.kind === "silent") {
      c4.append(ah, hel("p", "ana-text",
        `This device sent logs regularly (${x.events_24h || 0} events in the last 24 h), but nothing for ${x.silent_min} min. ` +
        "Check the device, its syslog configuration and the network path to Hydra (UDP/TCP 514). " +
        "Under DORA/NBS rules a stopped log source must be noticed and explained."));
    } else if (x.severity === "disaster" || x.severity === "high") {
      c4.append(ah, hel("p", "ana-wait", "Investigation in progress… (usually 1–5 min)"));
    } else {
      c4.append(ah, hel("p", "ana-wait", "AI analysis runs only for High and Disaster."));
    }

    const caret = hel("div", "inc-caret");
    caret.append(hel("span", "", "▸"));
    head.append(c1, c2, c3, c4, caret);
    card.append(head);
    if (open) card.append(incMore(x));
    return card;
  }

  // Raširen incident: HolmesGPT chat celom širinom. Prvo automatsko pitanje (Keep → HolmesGPT,
  // sa skill-om), zatim odgovor = analiza (sa zvezdicama za ocenu), pa dalja pitanja inženjera.
  function autoQuestion(x) {
    if (x.kind === "silent") {
      return { skills: [], text: `Log source check (Hydra)\n${x.host}${x.host_ip ? ` (${x.host_ip})` : ""} sent logs regularly, ` +
        `but nothing for ${x.silent_min} min. Ask HolmesGPT below to check the device in Zabbix and NetBox and its last logs in ClickHouse.` };
    }
    const skills = incType(x).icon === "network" ? ["l2-network-triage"] : [];
    const text = `Automatic triage (Zabbix → Keep → HolmesGPT)\n` +
      `Investigate the Zabbix alarm "${x.name}" on host ${x.host}${x.host_ip ? ` (${x.host_ip})` : ""} ` +
      `and find the most likely root cause. Check Zabbix (event, related problems), NetBox (device, ports, cables) ` +
      `and syslog in ClickHouse (30 min before – 10 min after). Read-only.`;
    return { text, skills };
  }

  function incMore(x) {
    const more = hel("div", "inc-more");
    let chat = incChats.get(x.id);
    if (!chat) {
      // Kontekst incidenta ide uz PRVO pitanje inženjera (HolmesGPT zatim pamti razgovor)
      const ctx = `Context — active Zabbix incident: "${x.name}" on host ${x.host}${x.host_ip ? ` (${x.host_ip})` : ""}, ` +
        `event ${x.id}${x.trigger_id ? `, trigger ${x.trigger_id}` : ""}, started ${fmtTime(x.started_ts)}, ` +
        `seen ${x.occurrences || 1}× in 30 days.` +
        (x.ai_analysis ? `\nYour earlier analysis (shortened):\n${x.ai_analysis.slice(0, 1600)}` : "") + "\n\nQuestion: ";
      const aq = autoQuestion(x);
      const seed = [{ kind: "auto", text: aq.text, skills: aq.skills }];
      if (x.ai_analysis) seed.push({ kind: "ai", text: x.ai_analysis, when: x.ai_ts, rateId: x.id, rateMeta: { host: x.host, name: x.name } });
      else if (x.kind === "silent") seed.push({ kind: "wait", text: "No automatic AI analysis for silent log sources. Ask a question below, e.g. “Why did this device stop sending logs?”" });
      else seed.push({ kind: "wait", text: (x.severity === "disaster" || x.severity === "high")
        ? "Investigation in progress… the analysis appears here when HolmesGPT finishes (usually 1–5 min)."
        : "Automatic analysis runs only for High and Disaster. You can still ask HolmesGPT below." });
      chat = createChat({ context: ctx, seed, seedKey: x.ai_ts,
        placeholder: `e.g. Why is ${x.host} affected?   (Enter = send, Shift+Enter = new line)` });
      incChats.set(x.id, chat);
    } else if (x.ai_analysis && chat.seedKey !== x.ai_ts && !chat.started()) {
      // analiza je stigla (ili je nova) dok je chat bio otvoren: ponovo napravi uvodne poruke
      incChats.delete(x.id);
      return incMore(x);
    }
    more.append(chat.root);
    more.addEventListener("click", (ev) => ev.stopPropagation());
    return more;
  }

  // Zvezdice za ocenu tačnosti analize (1–5): hover osvetli, klik dodeli ocenu
  function starRow(id, meta = {}) {
    const d = rateDraft.get(id) || { v: 0, msg: "" };
    const box = hel("div", "stars");
    box.append(hel("span", "stars-k", "Rate accuracy:"));
    const row = hel("div", "stars-row");
    row.setAttribute("role", "radiogroup");
    row.setAttribute("aria-label", "Rate the accuracy of this analysis");
    const msg = hel("span", "stars-msg", d.msg);
    const btns = [];
    const paint = (n) => btns.forEach((b, i) => b.classList.toggle("lit", i < n));
    for (let i = 1; i <= 5; i++) {
      const b = hel("button", "star", "★");
      b.type = "button";
      b.title = ["", "Wrong", "Mostly wrong", "Partly correct", "Mostly correct", "Correct"][i];
      b.setAttribute("aria-label", `${i} / 5 — ${b.title}`);
      b.addEventListener("mouseenter", () => paint(i));
      b.addEventListener("focus", () => paint(i));
      b.addEventListener("click", async () => {
        d.v = i;
        paint(i);
        btns.forEach((x2, k) => x2.setAttribute("aria-checked", k + 1 === i ? "true" : "false"));
        const show = (t) => { d.msg = t; rateDraft.set(id, d); msg.textContent = t; };
        if (DEMO) { show(`Saved ${i}/5 (demo).`); return; }
        show(`Saving ${i}/5…`);
        try {
          const resp = await fetch("/api/rating", {
            method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, rating: i, host: meta.host || "", name: meta.name || "" }),
          });
          const r = await resp.json().catch(() => ({}));
          show(resp.ok ? `Saved ${i}/5 ✓` : `Not saved: ${r.error || `HTTP ${resp.status}`}`);
        } catch (err) {
          show(`Not saved: ${err.message || err}`);
        }
      });
      btns.push(b);
      row.append(b);
    }
    row.addEventListener("mouseleave", () => paint(d.v));
    paint(d.v);
    box.append(row, msg);
    return box;
  }

  const groupName = (g) => ({ src: "SOURCE", alert: "ALERTS", ai: "AI", data: "DATA", auto: "AUTOMATION" }[g] || g);

  // ---------------------------------------------------------------------------
  // Čitanje statusa
  // ---------------------------------------------------------------------------
  let lastLayoutKey = "";

  async function poll() {
    const t0 = performance.now();
    let s;
    try {
      s = DEMO ? demoStatus() : await (await fetch("/api/status", { cache: "no-store", credentials: "same-origin" })).json();
    } catch (err) {
      setLive(false, "OFFLINE");
      return;
    }
    const ms = Math.round(performance.now() - t0);
    const layoutKey = JSON.stringify([s.modules, s.k8s_enabled, s.siem_enabled, Object.keys(s.urls || {})]);
    if (layoutKey !== lastLayoutKey) { render(s); renderCards(s); lastLayoutKey = layoutKey; }
    status = s;
    const m = s.metrics || {};
    updateHolmesBusy(m);
    updateAskBusy(s.holmes_queue);
    applyStatus(s);
    renderIncidents(s);
    if (openDetailId) openDrawer(openDetailId, true);   // osveži detalje ako su otvoreni
    onNewData(m);
    updateLogStream(m.logs_per_min);
    const stale = (s.age_s || 0) > 60;
    setLive(!stale, stale ? `STALE · ${s.age_s} s` : `ONLINE · ${ms} ms`);
  }

  function setLive(ok, text) {
    // LIVE stanje: napomena na indikatoru u gornjoj traci
    const pill = document.getElementById("overall-pill");
    if (pill) pill.title = text;
    if (!ok) {
      document.getElementById("overall-dot").className = "dot down";
      document.getElementById("overall-text").textContent = text;
    }
  }

  document.getElementById("logout-link").addEventListener("click", (ev) => {
    ev.preventDefault();
    const domain = status?.domain || location.hostname.replace(/^portal\./, "");
    location.href = `https://auth.${domain}/logout`;
  });

  // ---------------------------------------------------------------------------
  // DEMO podaci (?demo=1) — samo za prikaz, jasno označeno u zaglavlju
  // ---------------------------------------------------------------------------
  const demo = { firing: 120, high: 14, reports: 9, t: 0 };
  function demoStatus() {
    document.getElementById("demo-flag").hidden = false;
    demo.t += 1;
    if (demo.t % 2 === 0) demo.firing += 1 + Math.floor(Math.random() * 2);
    if (demo.t % 5 === 0) { demo.high += 1; demo.lastHigh = Date.now() / 1000; }
    if (demo.t % 7 === 0) { demo.reports += 1; demo.lastAi = Date.now() / 1000; }
    const svc = (state, detail, latency_ms) => ({ state, detail, latency_ms });
    return {
      overall: "warn", problems: 1, age_s: 2, domain: "hydra.firma.lan",
      modules: ["rundeck", "stackstorm"], k8s_enabled: true, siem_enabled: false, netbox_mode: "local", model: "Qwen/Qwen3.6-35B-A3B",
      urls: { zabbix: "#", keep: "#", netbox: "#", superset: "#", rundeck: "#", stackstorm: "#" },
      services: {
        zabbix: svc("ok", "Zabbix 7.0.2", 18), keep: svc("ok", "API running", 9), holmes: svc("ok", "ready", 4),
        vllm: svc("ok", "Qwen3.6-35B-A3B", 41), email: svc("ok", "SMTP reachable", 3), netbox: svc("ok", "local NetBox", 12),
        k8s: svc("ok", "read-only access"), devices: svc("ok", "340 logs/min"), vector: svc("ok", "receiving logs", 1),
        clickhouse: svc("ok", "22 ms query", 6), superset: svc("ok", "running", 15), authelia: svc("ok", "SSO running", 3),
        rundeck: svc("warn", "starting", 0), stackstorm: svc("ok", "running", 11), siem: svc("disabled", "not configured (optional)"),
      },
      zabbix_configured: true,
      incidents: demoIncidents(),
      severity_counts: { "disaster": 1, "high": 1, "average": 1, "warning": 2, "information": 1, "not classified": 0 },
      metrics: {
        logs_per_min: 300 + Math.floor(Math.random() * 80), alerts_15m: 17, alerts_active: 6,
        alerts_firing_total: demo.firing, alerts_high_total: demo.high, ai_reports_today: demo.reports,
        ai_reports_total: 400 + demo.reports, last_ai_report_ts: demo.lastAi || Date.now() / 1000 - 760,
        last_high_alert_ts: demo.lastHigh || Date.now() / 1000 - 900,
      },
    };
  }

  function demoIncidents() {
    const now = Math.floor(Date.now() / 1000);
    const D = 86400;
    return [
      { id: "48213", trigger_id: "23011", severity: "disaster", name: "Interface Gi1/0/24(Uplink to core-sw-02): Link down",
        host: "access-sw-17", host_ip: "10.20.14.17", environment: "production",
        started_ts: now - 420, last_ts: now - 35, occurrences: 3, history: [now - 420, now - 12 * D, now - 41 * D + 600].slice(0, 3),
        ai_ts: now - 180,
        ai_analysis: "Most likely cause: physical failure on uplink port Gi1/0/24.\n\n" +
          "Evidence:\n• Syslog 07:41:12 — LINK-3-UPDOWN Gi1/0/24 down, no CRC errors before.\n" +
          "• NetBox: Gi1/0/24 is connected by cable #A-1182 to core-sw-02 Te1/1/7 (rack R14).\n" +
          "• Zabbix: core-sw-02 Te1/1/7 went down at the same moment → cable or optic problem, not configuration.\n" +
          "• Same trigger fired 12 days ago; it was resolved after SFP replacement (ticket in comment).\n\n" +
          "Suggestion for L2: check the SFP and cable #A-1182 in rack R14; redundant uplink Gi1/0/23 is up, traffic is not interrupted.\n" +
          "Rundeck job: network/show-interface-detail (read-only) can confirm optic levels." },
      { id: "48207", trigger_id: "19876", severity: "high", name: "High CPU utilization (over 90% for 10m)", host: "fw-edge-01",
        host_ip: "10.0.0.1", environment: "production", started_ts: now - 95, last_ts: now - 20, occurrences: 1, history: [],
        ai_ts: 0, ai_analysis: "" },
      { id: "48190", trigger_id: "20441", severity: "average", name: "/var: Disk space is low (used > 85%)", host: "app-srv-04.linux",
        host_ip: "10.30.2.4", environment: "staging", started_ts: now - 3600 * 3, last_ts: now - 300, occurrences: 5,
        history: [now - 3600 * 3, now - 2 * D, now - 6 * D, now - 13 * D, now - 27 * D], ai_ts: 0, ai_analysis: "" },
      { id: "48177", trigger_id: "18002", severity: "warning", name: "MSSQLSERVER service is not running", host: "kg-vb365vprx-01",
        host_ip: "10.254.251.218", environment: "production", started_ts: now - 3600 * 5, last_ts: now - 3600 * 5, occurrences: 1,
        history: [], ai_ts: 0, ai_analysis: "" },
      { id: "silent:core-fw-02", kind: "silent", severity: "warning", name: "No logs received from core-fw-02 for 95 min",
        host: "core-fw-02", host_ip: "10.0.0.2", environment: "", trigger_id: "", started_ts: now - 35 * 60, last_ts: now - 95 * 60,
        occurrences: 1, history: [], ai_ts: 0, ai_analysis: "", silent_min: 95, events_24h: 18240 },
      { id: "48150", trigger_id: "17550", severity: "information", name: "Configuration changed (SNMP trap)", host: "dist-sw-03",
        host_ip: "10.20.0.3", environment: "production", started_ts: now - 3600 * 7, last_ts: now - 3600 * 7, occurrences: 2,
        history: [now - 3600 * 7, now - 9 * D], ai_ts: 0, ai_analysis: "" },
    ];
  }

  // ---------------------------------------------------------------------------
  // HolmesGPT: pitanja direktno iz portala (POST /api/ask → HolmesGPT /api/chat)
  // ---------------------------------------------------------------------------
  let SKILLS = [];                 // učitani skill-ovi (zajednički za sve chat-ove)
  const chats = [];                // svi chat-ovi (glavni + po incidentu)

  // ---------------------------------------------------------------------------
  // Chat pomoćnici: bezbedan Markdown (samo DOM, bez innerHTML), kopiranje,
  // koraci istrage uživo, režim Brzo/Detaljno, stanje reda HolmesGPT-a
  // ---------------------------------------------------------------------------
  function durShort(s) {
    s = Math.max(0, Math.round(s || 0));
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
    return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  }

  function mdInline(parent, text) {
    const re = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) parent.append(document.createTextNode(text.slice(last, m.index)));
      const tok = m[0];
      parent.append(tok[0] === "`" ? hel("code", "md-code", tok.slice(1, -1)) : hel("strong", "", tok.slice(2, -2)));
      last = m.index + tok.length;
    }
    if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
  }

  async function copyText(text, btn) {
    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; }
    } catch (err) { ok = false; }
    if (!ok) {
      const ta = hel("textarea"); ta.value = text; ta.setAttribute("readonly", "");
      ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.append(ta); ta.select();
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      ta.remove();
    }
    const old = btn.textContent;
    btn.textContent = ok ? "COPIED ✓" : "FAILED";
    setTimeout(() => { btn.textContent = old; }, 1500);
  }
  function copyBtn(getText, label = "COPY") {
    const b = hel("button", "copy-btn mono", label);
    b.type = "button";
    b.addEventListener("click", (ev) => { ev.stopPropagation(); copyText(getText(), b); });
    return b;
  }

  const MD_SPECIAL = /^\s*(```|#{1,4}\s|[-*•]\s+|\d+[.)]\s+)/;
  const mdIsSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l || "");
  const mdCells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  function renderMd(text) {
    const box = hel("div", "md");
    const lines = String(text || "").replace(/\r/g, "").split("\n");
    let i = 0;
    const isTable = (k) => lines[k].includes("|") && k + 1 < lines.length && mdIsSep(lines[k + 1]);
    while (i < lines.length) {
      const l = lines[i];
      if (/^\s*```/.test(l)) {
        const buf = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        const code = buf.join("\n");
        const wrap = hel("div", "md-pre");
        wrap.append(copyBtn(() => code), hel("pre", "", code));
        box.append(wrap);
        continue;
      }
      const h = l.match(/^\s*(#{1,4})\s+(.*)$/);
      if (h) { const el = hel("div", `md-h md-h${h[1].length}`); mdInline(el, h[2]); box.append(el); i++; continue; }
      if (isTable(i)) {
        const tbl = hel("table", "md-table");
        const tr = hel("tr");
        for (const c of mdCells(l)) { const th = hel("th"); mdInline(th, c); tr.append(th); }
        tbl.append(tr);
        i += 2;
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          const r = hel("tr");
          for (const c of mdCells(lines[i])) { const td = hel("td"); mdInline(td, c); r.append(td); }
          tbl.append(r);
          i++;
        }
        const wrap = hel("div", "md-table-wrap");
        wrap.append(tbl);
        box.append(wrap);
        continue;
      }
      if (/^\s*[-*•]\s+/.test(l) || /^\s*\d+[.)]\s+/.test(l)) {
        const ordered = /^\s*\d+[.)]\s+/.test(l);
        const re = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*•]\s+/;
        const list = hel(ordered ? "ol" : "ul", "md-list");
        while (i < lines.length && re.test(lines[i])) {
          const li = hel("li");
          mdInline(li, lines[i].replace(re, ""));
          list.append(li);
          i++;
        }
        box.append(list);
        continue;
      }
      if (!l.trim()) { i++; continue; }
      const p = hel("p", "md-p");
      let first = true;
      while (i < lines.length && lines[i].trim() && !MD_SPECIAL.test(lines[i]) && !isTable(i)) {
        if (!first) p.append(hel("br"));
        mdInline(p, lines[i++]);
        first = false;
      }
      box.append(p);
    }
    return box;
  }

  // Koraci istrage: alat → ✓/✗ → klik otvara tačan upit i (skraćeni) rezultat
  function stepsBox(open) {
    const d = hel("details", "steps");
    d.open = open;
    const sum = hel("summary", "mono", "INVESTIGATION STEPS");
    const list = hel("div", "step-list");
    d.append(sum, list);
    const rows = new Map();
    const count = () => {
      const all = [...rows.values()];
      sum.textContent = `INVESTIGATION STEPS · ${all.filter((r) => r.done).length}/${all.length} ${all.length === 1 ? "tool" : "tools"}`;
    };
    function start(id, tool) {
      const row = hel("div", "step run");
      const head = hel("div", "step-head");
      head.append(hel("span", "st-ic", "…"), hel("span", "st-name mono", tool || "tool"));
      row.append(head);
      list.append(row);
      rows.set(id, { row, head, done: false });
      count();
    }
    function end(ev) {
      if (!rows.has(ev.id)) start(ev.id, ev.tool);
      const r = rows.get(ev.id);
      r.done = true;
      const bad = ev.status === "error" || ev.status === "failed";
      const empty = ev.status === "no_data";
      r.row.className = `step ${bad ? "bad" : "ok"}`;
      r.head.querySelector(".st-ic").textContent = bad ? "✗" : (empty ? "○" : "✓");
      if (ev.description) r.head.append(hel("span", "st-desc", ev.description));
      if (empty) r.head.append(hel("span", "st-desc dim", "(no data)"));
      if (ev.params || ev.preview) {
        const more = hel("details", "st-more");
        more.append(hel("summary", "mono", "QUERY & RESULT"));
        if (ev.params) {
          const lb = hel("div", "st-lbl mono", "QUERY ");
          lb.append(copyBtn(() => ev.params));
          more.append(lb, hel("pre", "", ev.params));
        }
        if (ev.preview) {
          const lb = hel("div", "st-lbl mono", bad ? "ERROR " : "RESULT (truncated) ");
          lb.append(copyBtn(() => ev.preview));
          more.append(lb, hel("pre", "", ev.preview));
        }
        r.row.append(more);
      }
      count();
    }
    const note = (cls, text) => list.append(hel("div", `step ${cls}`, text));
    return { el: d, start, end, thought: (t) => note("thought", t), info: (t) => note("info", t), size: () => rows.size };
  }

  // Režim odgovora: Brzo (bez faze planiranja) ili Detaljno (sa planiranjem) — zajednički za sve chat-ove
  const ASK_MODES = { fast: "FAST", deep: "DEEP" };
  function askMode() {
    try { const m = localStorage.getItem("hydra.askMode"); if (m in ASK_MODES) return m; } catch (err) { /* privatni režim */ }
    return "fast";
  }
  function setAskMode(m) {
    try { localStorage.setItem("hydra.askMode", m); } catch (err) { /* privatni režim */ }
    for (const c of chats) c.syncMode();
  }

  // Stanje reda u naslovu INVESTIGATION (iz /api/status)
  function updateAskBusy(q) {
    const pill = document.getElementById("holmes-busy");
    if (!pill) return;
    if (!q || !q.active) { pill.hidden = false; pill.className = "busy-pill free mono"; pill.textContent = "HOLMESGPT IDLE"; return; }
    pill.hidden = false;
    pill.className = "busy-pill run mono";
    pill.textContent = `HOLMESGPT BUSY · ${durShort(q.oldest_s)}${q.waiting ? ` · ${q.waiting} WAITING` : ""}`;
  }

  function createChat({ context = "", placeholder = "", seed = [], seedKey = null } = {}) {
    const root = hel("div", "chat");
    const main = hel("div", "chat-main");
    const log = hel("div", "ask-log");
    log.setAttribute("aria-live", "polite");
    const form = hel("form", "ask-form");
    form.autocomplete = "off";
    const input = hel("textarea");
    input.rows = 2; input.maxLength = 4000;
    input.setAttribute("aria-label", "Question for HolmesGPT");
    input.placeholder = placeholder ||
      "e.g. Why is switch X port Y down?   (Enter = send, Shift+Enter = new line)";
    const acts = hel("div", "ask-actions");
    const newB = hel("button", "ask-new mono", "NEW CHAT");
    const modeB = hel("button", "ask-mode mono");
    const sendB = hel("button", "ask-send mono", "SEND ↵");
    const stopB = hel("button", "ask-stop mono", "STOP ■");
    newB.type = "button"; modeB.type = "button"; sendB.type = "submit"; stopB.type = "button";
    stopB.hidden = true;
    acts.append(newB, modeB, sendB, stopB);
    function syncMode() {
      const m = askMode();
      modeB.textContent = `MODE: ${ASK_MODES[m]}`;
      modeB.title = m === "fast"
        ? "Fast: HolmesGPT answers directly (for simple questions). Click = Deep."
        : "Deep: HolmesGPT plans the investigation first (slower, more thorough). Click = Fast.";
      modeB.classList.toggle("deep", m === "deep");
    }
    modeB.addEventListener("click", () => setAskMode(askMode() === "fast" ? "deep" : "fast"));
    syncMode();
    form.append(input, acts);
    main.append(log, form);
    const side = hel("div", "ask-skills");
    side.append(hel("p", "skills-title mono", "SKILLS"));
    const skillBox = hel("div", "skill-list");
    side.append(skillBox);
    root.append(main, side);

    const st = { history: null, busy: false, asked: false };

    function addMsg(kind, text, tools, extra = {}) {
      const m = hel("div", `msg ${kind}`);
      const who = { user: "YOU", ai: "HOLMESGPT", auto: "AUTO · KEEP", wait: "HOLMESGPT" }[kind] || "ERROR";
      const whoEl = hel("span", "who", who);
      if (extra.when) whoEl.append(hel("span", "when", ` · ${durEn(extra.when)} ago`));
      m.append(whoEl);
      if (extra.skills && extra.skills.length) {
        const tags = hel("div", "msg-skills");
        for (const sk of extra.skills) tags.append(hel("span", "skill-tag", `skill: ${sk}`));
        m.append(tags);
      }
      if (kind === "ai" || kind === "auto") m.append(renderMd(text));
      else m.append(document.createTextNode(text));
      if (extra.rateId) m.append(starRow(extra.rateId, extra.rateMeta));
      if (tools && tools.length) {
        const d = hel("details");
        d.append(hel("summary", "", `Tools used (${tools.length})`));
        const ul = hel("ul");
        for (const t of tools) ul.append(hel("li", "", t.description ? `${t.tool} — ${t.description}` : t.tool));
        d.append(ul);
        m.append(d);
      }
      log.append(m);
      log.scrollTop = log.scrollHeight;
      return m;
    }

    async function ask(question) {
      if (st.busy || !question.trim()) return;
      st.busy = true;
      st.asked = true;
      sendB.disabled = true;
      stopB.hidden = false;
      addMsg("user", question);

      // Živi odgovor: stanje, koraci alata dok rade, pa odgovor na kraju
      const live = hel("div", "msg ai live");
      live.append(hel("span", "who", "HOLMESGPT"));
      const th = hel("div", "thinking");
      const lbl = hel("span");
      th.append(hel("span", "dot"), lbl);
      const steps = stepsBox(true);
      live.append(th, steps.el);
      log.append(live);
      log.scrollTop = log.scrollHeight;

      const t0 = Date.now();
      let phase = "Sending question…", queued = null, done = null, failed = "";
      const tick = () => {
        const s0 = (Date.now() - t0) / 1000;
        lbl.textContent = queued
          ? `Queued: HolmesGPT is answering another question (busy for ${durShort(queued.oldest_s)}${queued.waiting > 1 ? `, ${queued.waiting - 1} ahead of you` : ""}) · ${durShort(s0)}`
          : `${phase} · ${durShort(s0)}`;
      };
      tick();
      const timer = setInterval(tick, 1000);
      const ctrl = new AbortController();
      st.ctrl = ctrl;
      const mode = askMode();
      const handle = (ev) => {
        switch (ev.type) {
          case "queue": queued = ev; break;
          case "start": queued = null; phase = "HolmesGPT is investigating…"; break;
          case "tool_start": phase = `Using tool: ${ev.tool}`; steps.start(ev.id, ev.tool); break;
          case "tool_end": phase = "HolmesGPT is thinking…"; steps.end(ev); break;
          case "thought": steps.thought(ev.content); break;
          case "info": steps.info(ev.text); break;
          case "done": done = ev; break;
          case "error": failed = `${ev.error}${ev.detail ? ` — ${ev.detail}` : ""}`; break;
          default: break;
        }
        tick();
        log.scrollTop = log.scrollHeight;
      };

      // Kontekst (incident) ide samo uz prvo pitanje u razgovoru
      const full = (!st.history && context ? context + question : question).slice(0, 4000);
      try {
        if (DEMO) {
          const wait = (ms) => new Promise((r, j) => { const t = setTimeout(r, ms); ctrl.signal.addEventListener("abort", () => { clearTimeout(t); j(new DOMException("x", "AbortError")); }); });
          handle({ type: "start" });
          await wait(700); handle({ type: "thought", content: "Checking the host state in Zabbix and the latest logs." });
          await wait(500); handle({ type: "tool_start", id: "1", tool: "zabbix_problem_get" });
          await wait(1200); handle({ type: "tool_end", id: "1", tool: "zabbix_problem_get", description: "Active problems for host core-sw-01", status: "success",
            params: '{"hostids": ["10501"], "recent": true}', preview: '[{"eventid": "48211", "name": "Interface Gi1/0/24: Link down", "severity": "4"}]' });
          await wait(400); handle({ type: "tool_start", id: "2", tool: "clickhouse_query" });
          await wait(1100); handle({ type: "tool_end", id: "2", tool: "clickhouse_query", description: "Syslog for core-sw-01, last 60 min", status: "success",
            params: "SELECT timestamp, message FROM hydra.logs WHERE host = 'core-sw-01' ORDER BY timestamp DESC LIMIT 50", preview: "07:41:12  %LINK-3-UPDOWN: Interface GigabitEthernet1/0/24, changed state to down" });
          await wait(900);
          handle({ type: "done", analysis: "## Most likely cause\n\nPhysical failure on uplink port **Gi1/0/24**.\n\n| Source | Finding |\n|---|---|\n| Zabbix | Link down at 07:41 |\n| Syslog | `%LINK-3-UPDOWN` with no CRC errors before |\n\n- Check the SFP and cable in rack R14\n- Redundant uplink Gi1/0/23 is up\n\n```\nshow interfaces Gi1/0/24 transceiver\n```",
            conversation_history: [{ role: "demo" }], tool_calls: [], meta: { model: "demo", duration_s: Math.round((Date.now() - t0) / 1000), mode } });
        } else {
          const resp = await fetch("/api/ask/stream", {
            method: "POST", credentials: "same-origin", signal: ctrl.signal,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ask: full, history: st.history, mode }),
          });
          if (!resp.ok || !resp.body) {
            const data = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
            throw new Error(data.error ? `${data.error}${data.detail ? ` — ${data.detail}` : ""}` : `HTTP ${resp.status}`);
          }
          const reader = resp.body.getReader();
          const dec = new TextDecoder();
          let buf = "";
          for (;;) {
            const { value, done: eof } = await reader.read();
            if (eof) break;
            buf += dec.decode(value, { stream: true });
            let nl;
            while ((nl = buf.indexOf("\n")) >= 0) {
              const line = buf.slice(0, nl).trim();
              buf = buf.slice(nl + 1);
              if (!line) continue;
              try { handle(JSON.parse(line)); } catch (err) { /* nepotpun red */ }
            }
          }
          if (!done && !failed) failed = "connection to the portal was lost before the answer finished";
        }
      } catch (err) {
        failed = err && err.name === "AbortError" ? "__abort" : (err.message || String(err));
      } finally {
        clearInterval(timer);
        th.remove();
        live.classList.remove("live");
        if (done) {
          st.history = Array.isArray(done.conversation_history) && done.conversation_history.length ? done.conversation_history : st.history;
          const answer = done.analysis || "(empty answer)";
          live.insertBefore(renderMd(answer), steps.el);
          if (!steps.size() && Array.isArray(done.tool_calls)) {
            done.tool_calls.forEach((t, k) => steps.end({ id: `t${k}`, tool: t.tool, description: t.description, status: "success" }));
          }
          steps.el.open = false;
          if (!steps.size()) steps.el.remove();
          const meta = done.meta || {};
          const foot = hel("div", "msg-meta mono");
          const parts = [meta.model, meta.duration_s !== undefined ? durShort(meta.duration_s) : "", ASK_MODES[meta.mode] ? `${ASK_MODES[meta.mode].toLowerCase()} mode` : ""].filter(Boolean);
          foot.append(hel("span", "", parts.join(" · ")), copyBtn(() => answer, "COPY ANSWER"));
          live.append(foot);
        } else if (failed === "__abort") {
          steps.el.open = false;
          if (!steps.size()) steps.el.remove();
          live.append(hel("div", "msg-note mono", `STOPPED after ${durShort((Date.now() - t0) / 1000)}`));
        } else {
          live.className = "msg err";
          live.append(document.createTextNode(`Question not processed: ${failed || "unknown error"}`));
          steps.el.open = false;
          if (!steps.size()) steps.el.remove();
        }
        log.scrollTop = log.scrollHeight;
        st.busy = false;
        st.ctrl = null;
        sendB.disabled = false;
        stopB.hidden = true;
        input.focus();
      }
    }
    stopB.addEventListener("click", () => { if (st.ctrl) st.ctrl.abort(); });

    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      input.value = "";
      ask(q);
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); form.requestSubmit(); }
    });
    function addSeed() {
      for (const m of seed) addMsg(m.kind, m.text, null, m);
      log.scrollTop = 0;
    }
    newB.addEventListener("click", () => {
      if (st.busy) return;
      st.history = null;
      st.asked = false;
      log.replaceChildren();
      addSeed();
      input.focus();
    });
    addSeed();

    function renderSkills() {
      skillBox.replaceChildren();
      if (!SKILLS.length) {
        skillBox.append(hel("div", "skill-empty", "No skills (config/holmes/skills/)."));
        return;
      }
      for (const sk of SKILLS) {
        const b = hel("button", "skill");
        b.type = "button"; b.title = sk.description;
        b.append(hel("span", "sk-name", sk.name), hel("span", "sk-desc", sk.description || ""));
        // HolmesGPT sam bira skill po opisu; klik samo predlaže početak pitanja
        b.addEventListener("click", () => {
          input.value = `Use the ${sk.name} procedure: `;
          input.focus();
          input.setSelectionRange(input.value.length, input.value.length);
        });
        skillBox.append(b);
      }
    }
    renderSkills();
    const api = { root, input, renderSkills, syncMode, seedKey, started: () => st.asked };
    chats.push(api);
    return api;
  }

  async function loadSkills() {
    try {
      SKILLS = DEMO
        ? [{ name: "l2-network-triage", description: "L2/L3 triage of network alerts (link down, flapping, CRC, STP, VLAN, LACP, BGP/OSPF)." },
           { name: "hydra-reports", description: "Reports from the Hydra archive (ClickHouse) — alerts per day, noisiest devices, repeats, MTTR, AI ratings; SQL for Superset." }]
        : (await (await fetch("/api/skills", { cache: "no-store", credentials: "same-origin" })).json()).skills || [];
    } catch (err) { SKILLS = []; }
    for (const c of chats) c.renderSkills();
  }

  document.getElementById("main-chat").append(createChat().root);
  // INVESTIGATION: skupljanje kao ostale sekcije (podrazumevano rašireno)
  const askSec = document.querySelector("section.ask");
  const askToggle = document.getElementById("ask-toggle");
  askToggle.addEventListener("click", () => {
    const open = askSec.classList.toggle("collapsed") === false;
    askToggle.setAttribute("aria-expanded", open ? "true" : "false");
    askToggle.title = open ? "Collapse chat" : "Show chat";
  });
  loadSkills();

  // ---------------------------------------------------------------------------
  poll();
  setInterval(poll, POLL_MS);
})();
