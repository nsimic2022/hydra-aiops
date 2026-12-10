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
  const NODES = [
    { id: "zabbix", code: "H/01", name: "Zabbix", group: "src", x: 120, y: 100,
      role: "Monitoring mreže, servera i Kubernetes-a. Kada otkrije problem, šalje alarm Keep-u preko webhook-a.",
      where: "Zaseban server (postoji)", ports: "443 (web, API)" },
    { id: "keep", code: "H/02", name: "Keep", group: "alert", x: 380, y: 100,
      role: "Centrala za alarme: spaja duplikate, grupiše povezane alarme u incident i pokreće workflow — AI istragu, email i arhivu.",
      where: "Hydra server (kontejner)", ports: "8080 API, 3000 UI" },
    { id: "holmes", code: "H/03", name: "HolmesGPT", group: "ai", x: 640, y: 100,
      role: "AI detektiv. Za svaki High/Disaster alarm samo ČITA Zabbix, NetBox, ClickHouse i Kubernetes i traži najverovatniji uzrok. Nikada ništa ne menja. Nema svoj web interfejs: radi u pozadini, a njegove analize su u panelu „Incidents“ desno, u emailu i u Superset-u.",
      where: "Hydra server (kontejner, bez rute spolja)", ports: "5050 (samo interno)" },
    { id: "vllm", code: "H/04", name: "vLLM", group: "ai", x: 900, y: 100,
      role: "Jezički model (vLLM ili Ollama). HolmesGPT ga pita šta da proveri i kako da protumači podatke. Nema web interfejs (samo API za HolmesGPT).",
      where: "AI server", ports: "8000 (/v1)" },
    { id: "email", code: "H/05", name: "Email L2/L3", group: "alert", x: 210, y: 212,
      role: "Keep šalje alarm i gotovu AI analizu dežurnim inženjerima preko internog SMTP servera. Nema web interfejs — to je samo izlaz ka vašem mail serveru.",
      where: "Interni SMTP (postoji)", ports: "587 / 25" },
    { id: "netbox", code: "H/06", name: "NetBox", group: "data", x: 800, y: 212,
      role: "Mapa mreže (Source of Truth): uređaji, portovi, kablovi, VLAN-ovi, IP adrese i rekovi. HolmesGPT ga čita samo GET zahtevima.",
      where: "", ports: "" },
    { id: "k8s", code: "H/07", name: "Kubernetes", group: "src", x: 1060, y: 212,
      role: "Klaster koji HolmesGPT može da pregleda kroz ServiceAccount sa ClusterRole „view“ (bez pristupa tajnama).",
      where: "Kubernetes API (postoji)", ports: "6443" },
    { id: "devices", code: "H/08", name: "Syslog", group: "src", x: 120, y: 324,
      role: "Uređaji koji ŠALJU logove (syslog): switch-evi, ruteri, firewall-i, serveri. Nije isto što i NetBox: NetBox je spisak i opis opreme, a ovo su sami uređaji i njihovi logovi koji stižu u Vector na portu 514.",
      where: "Data centar", ports: "514 udp/tcp → Hydra" },
    { id: "vector", code: "H/09", name: "Vector", group: "data", x: 380, y: 324,
      role: "Prima logove, odbacuje šum (INFO/DEBUG), čuva ih u disk baferu i u paketima upisuje u ClickHouse. Prima i AI izveštaje iz Keep-a. Nema web interfejs (radi u pozadini).",
      where: "Hydra server (kontejner)", ports: "514, 8687 (spolja) · 8688/8689 (interno)" },
    { id: "clickhouse", code: "H/10", name: "ClickHouse", group: "data", x: 640, y: 324,
      role: "Arhiva: logovi (90 dana), AI izveštaji i istorija alarma (2 godine). Stari podaci se brišu automatski. Nema svoj web interfejs: podaci se pregledaju u Superset-u (SQL Lab, dashboard-i).",
      where: "Storage server", ports: "8123 HTTP, 9000 native" },
    { id: "superset", code: "H/11", name: "Superset", group: "data", x: 900, y: 324,
      role: "Izveštaji i grafikoni: trendovi kvarova, MTTR, „bučni“ uređaji i arhiva AI analiza.",
      where: "Hydra server (kontejner)", ports: "8088 (preko Traefik-a)" },
    { id: "rundeck", code: "H/12", name: "Rundeck", group: "auto", x: 1090, y: 324, module: "rundeck",
      role: "Runbook-ovi na dugme: administrator napravi job, L2/L3 ga svesno pokreće, sve se beleži (ko, kada, šta).",
      where: "Hydra server (opcioni modul)", ports: "4440 (preko Traefik-a)" },
    { id: "stackstorm", code: "H/13", name: "StackStorm", group: "auto", x: 1090, y: 422, module: "stackstorm",
      role: "Event-driven automatizacija (pravila, workflow-i, pack-ovi). Radnje na infrastrukturi samo uz ljudsko odobrenje.",
      where: "Hydra server (opcioni modul)", ports: "80 st2web (preko Traefik-a)" },
  ];
  const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));

  // ---------------------------------------------------------------------------
  // Veze: kind = flow (tok podataka) | ro (AI samo čita)
  // a/b = tačke na ivicama kocki ("t" gore, "b" dole, "l" levo, "r" desno, uz pomeraj)
  // ---------------------------------------------------------------------------
  const EDGES = [
    { id: "zabbix-keep", from: "zabbix", to: "keep", kind: "flow", label: "webhook", a: ["r"], b: ["l"] },
    { id: "keep-holmes", from: "keep", to: "holmes", kind: "flow", label: "/api/chat", a: ["r"], b: ["l"] },
    { id: "holmes-vllm", from: "holmes", to: "vllm", kind: "flow", label: "LLM", a: ["r"], b: ["l"] },
    { id: "keep-email", from: "keep", to: "email", kind: "flow", label: "izveštaj", a: ["b", -26], b: ["t", 20] },
    { id: "keep-vector", from: "keep", to: "vector", kind: "flow", label: "arhiva", a: ["b", 18], b: ["t"] },
    { id: "devices-vector", from: "devices", to: "vector", kind: "flow", label: "syslog :514", a: ["r"], b: ["l"] },
    { id: "vector-clickhouse", from: "vector", to: "clickhouse", kind: "flow", label: "batch 10 s", a: ["r"], b: ["l"] },
    { id: "clickhouse-superset", from: "clickhouse", to: "superset", kind: "flow", label: "SELECT", a: ["r"], b: ["l"] },
    { id: "holmes-zabbix", from: "holmes", to: "zabbix", kind: "ro", label: "R/O · Zabbix API", arc: true },
    { id: "holmes-netbox", from: "holmes", to: "netbox", kind: "ro", label: "R/O · GET", a: ["b", 26], b: ["t", -30] },
    { id: "holmes-clickhouse", from: "holmes", to: "clickhouse", kind: "ro", label: "R/O · SELECT", a: ["b", -10], b: ["t", -10] },
    { id: "holmes-k8s", from: "holmes", to: "k8s", kind: "ro", label: "R/O · view", a: ["b", 62], b: ["t", -20], k8s: true },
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
    { id: "keep", code: "H/02", name: "KEEP", desc: "Alarmi, incidenti, AI trijaža", color: COLORS.alert },
    { id: "netbox", code: "H/06", name: "NETBOX", desc: "Portovi, kablovi, VLAN, IP", color: COLORS.data },
    { id: "superset", code: "H/11", name: "SUPERSET", desc: "Trendovi, MTTR, AI arhiva", color: COLORS.data },
    { id: "zabbix", code: "H/01", name: "ZABBIX", desc: "Monitoring mreže i servera", color: COLORS.src },
    { id: "rundeck", code: "H/12", name: "RUNDECK", desc: "Runbook-ovi na dugme", color: COLORS.auto, module: "rundeck" },
    { id: "stackstorm", code: "H/13", name: "STACKSTORM", desc: "Automatizacija uz odobrenje", color: COLORS.auto, module: "stackstorm" },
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
  function anchor(node, spec = ["r"]) {
    const [side, off = 0] = spec;
    switch (side) {
      case "l": return { x: node.x - W / 2, y: node.y + off, dx: -1, dy: 0 };
      case "r": return { x: node.x + W / 2, y: node.y + off, dx: 1, dy: 0 };
      case "t": return { x: node.x + off, y: node.y - H / 2, dx: 0, dy: -1 };
      default:  return { x: node.x + off, y: node.y + H / 2, dx: 0, dy: 1 };
    }
  }

  function edgePath(edge) {
    const a = NODE[edge.from], b = NODE[edge.to];
    if (edge.arc) {   // luk preko vrha: HolmesGPT → Zabbix
      const s = { x: a.x - 20, y: a.y - H / 2 }, t = { x: b.x + 20, y: b.y - H / 2 };
      return `M${s.x},${s.y} C${s.x},${s.y - 48} ${t.x},${t.y - 48} ${t.x},${t.y}`;
    }
    const p = anchor(a, edge.a), q = anchor(b, edge.b);
    if (p.dy === 0 && q.dy === 0 && Math.abs(p.y - q.y) < 1) return `M${p.x},${p.y} L${q.x - 6},${q.y}`;
    const k = Math.max(40, Math.hypot(q.x - p.x, q.y - p.y) * 0.42);
    const c1 = { x: p.x + p.dx * k, y: p.y + p.dy * k };
    const c2 = { x: q.x + q.dx * k, y: q.y + q.dy * k };
    // kraj malo pre ivice, da strelica ne ulazi u kocku
    const qe = { x: q.x + q.dx * 6, y: q.y + q.dy * 6 };
    return `M${p.x},${p.y} C${c1.x},${c1.y} ${c2.x},${c2.y} ${qe.x},${qe.y}`;
  }

  // ---------------------------------------------------------------------------
  // Crtanje mape
  // ---------------------------------------------------------------------------
  function visibleNode(n, s) {
    if (n.module) return (s?.modules || []).includes(n.module);
    if (n.id === "k8s") return Boolean(s?.k8s_enabled);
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
    const bottom = Math.max(...shown.map((n) => n.y + H / 2)) + 14;
    svg.setAttribute("viewBox", `0 0 1200 ${Math.round(bottom)}`);

    // Natpisi kolona
    const cols = [[120, "IZVORI"], [380, "PRIJEM"], [640, "AI ISTRAGA"], [900, "MODEL · ANALITIKA"]];
    for (const [x, label] of cols) el("text", { x, y: 18, "text-anchor": "middle", class: "col-label" }, svg).textContent = label;

    // Okvir za opcione module
    const autos = NODES.filter((n) => n.group === "auto" && visibleNode(n, s));
    if (autos.length) {
      const ys = autos.map((n) => n.y);
      const top = Math.min(...ys) - H / 2 - 30, bottom = Math.max(...ys) + H / 2 + 10;
      el("rect", { x: 990, y: top, width: 200, height: bottom - top, rx: 12, class: "group-frame" }, svg);
      el("text", { x: 1090, y: top + 17, "text-anchor": "middle", class: "group-label" }, svg).textContent = "OPCIONO · RUČNO";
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

      const len = path.getTotalLength();
      const mid = path.getPointAtLength(len * (e.arc ? 0.3 : 0.5));   // luk: natpis bliže HolmesGPT-u
      const g = el("g", { class: "edge-label", "data-edge": e.id }, labelLayer);
      const txt = el("text", { x: mid.x, y: mid.y - 6, "text-anchor": "middle", class: "edge-label" }, g);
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
  const STATE_TEXT = { ok: "radi", warn: "upozorenje", down: "ne radi", disabled: "isključeno", unknown: "nepoznato" };
  const fmt = (n) => (n === undefined || n === null ? "—" : Number(n).toLocaleString("sr-RS"));

  function ago(ts) {
    if (!ts) return "—";
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 60) return `pre ${s} s`;
    if (s < 3600) return `pre ${Math.round(s / 60)} min`;
    if (s < 86400) return `pre ${Math.round(s / 3600)} h`;
    return `pre ${Math.round(s / 86400)} d`;
  }

  function nodeSubtitle(id, svc, m) {
    switch (id) {
      case "zabbix": return m.alerts_15m !== undefined ? `${fmt(m.alerts_15m)} alarma / 15 min` : svc?.detail;
      case "keep": return m.alerts_active !== undefined ? `${fmt(m.alerts_active)} aktivnih alarma` : svc?.detail;
      case "holmes":
        if (nodeEls.holmes?.classList.contains("busy")) return "istraga u toku…";
        return m.ai_reports_today !== undefined ? `${fmt(m.ai_reports_today)} analiza danas` : svc?.detail;
      case "vllm": return svc?.state === "ok" ? `${svc.detail} · ${svc.latency_ms} ms` : svc?.detail;
      case "devices": case "vector": return m.logs_per_min !== undefined ? `${fmt(m.logs_per_min)} logova/min` : svc?.detail;
      case "clickhouse": return svc?.state === "ok" ? `upit ${svc.latency_ms} ms` : svc?.detail;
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
      const svc = s.services?.[n.id] || { state: "unknown", detail: "nema podataka" };
      g.classList.toggle("disabled", svc.state === "disabled");
      const dot = g.querySelector(".status");
      dot.setAttribute("class", `status ${svc.state}`);
      const url = s.urls?.[n.id];
      g.querySelector(".ext").textContent = url ? "↗" : "ⓘ";
      g.setAttribute("aria-label", `${nodeName(n)}: ${STATE_TEXT[svc.state] || svc.state}. ${url ? "Otvara alat u novom tabu." : "Prikazuje detalje."}`);
      const sub = nodeSubtitle(n.id, svc, m) || "";
      g.querySelector("[data-sub]").textContent = sub.length > 25 ? `${sub.slice(0, 24)}…` : sub;
    }

    // Gornji indikator
    const pill = document.getElementById("overall-pill");
    const dot = document.getElementById("overall-dot");
    const text = document.getElementById("overall-text");
    pill.classList.remove("warn", "down");
    if (s.overall === "ok") { dot.className = "dot ok"; text.textContent = "SISTEM RADI"; }
    else if (s.overall === "warn") { pill.classList.add("warn"); dot.className = "dot warn"; text.textContent = `${s.problems} UPOZORENJ${s.problems === 1 ? "E" : "A"}`; }
    else if (s.overall === "down") { pill.classList.add("down"); dot.className = "dot down"; text.textContent = `${s.problems} PROBLEM${s.problems === 1 ? "" : "A"}`; }
    else { dot.className = "dot"; text.textContent = "NEPOZNATO"; }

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
  const sideInc = document.getElementById("side-incidents");
  const sideDetail = document.getElementById("side-detail");

  function activate(id) {
    const url = status?.urls?.[id];
    if (url) { window.open(url, "_blank", "noopener,noreferrer"); return; }
    openDrawer(id);
  }

  function openDrawer(id, refresh = false) {
    const n = NODE[id];
    const svc = status?.services?.[id] || { state: "unknown", detail: "nema podataka" };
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
      where = ext ? "Postojeći NetBox (van Docker-a)" : "Hydra server (kontejner)";
      ports = ext ? "443 (API)" : "8080 (preko Traefik-a)";
    }
    if (id === "vllm") {
      const ollama = status?.ai_engine === "ollama";
      const local = status?.ai_mode === "local";
      where = local
        ? `Hydra server (kontejner${ollama && status?.ai_gpu === false ? ", samo CPU" : ", GPU"}, bez izlaza na mrežu)`
        : "AI server (zaseban)";
      ports = ollama ? "11434 (/v1)" : "8000 (/v1)";
      if (local) ports += " · samo interno";
    }
    if (id === "clickhouse" && status?.clickhouse_mode === "local") {
      where = "Hydra server (kontejner, izolovana mreža)";
      ports = "8123 HTTP (samo interno)";
    }
    document.getElementById("drawer-where").textContent = where || "—";
    document.getElementById("drawer-ports").textContent = ports || "—";
    const open = document.getElementById("drawer-open");
    const url = status?.urls?.[id];
    open.hidden = !url;
    if (url) open.href = url;
    openDetailId = id;
    sideInc.hidden = true;
    sideDetail.hidden = false;
    if (!refresh) {
      document.getElementById("side").scrollTop = 0;
      document.getElementById("side-back").focus();
    }
  }

  // Povratak na listu incidenata (dugme, Esc)
  function closeDrawer() {
    openDetailId = null;
    sideDetail.hidden = true;
    sideInc.hidden = false;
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
  const expanded = new Set();     // incidenti kojima je otvorena cela AI analiza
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
      sevTiles[k].el.title = sevFilter === k ? "Prikaži sve incidente" : `Prikaži samo ${SEV[k].label}`;
    }
  }


  function agoLong(ts) {
    if (!ts) return "";
    const d = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (d < 60) return `pre ${d} s`;
    if (d < 3600) return `pre ${Math.round(d / 60)} min`;
    if (d < 86400) return `pre ${Math.floor(d / 3600)} h ${Math.round((d % 3600) / 60)} min`;
    return `pre ${Math.floor(d / 86400)} d`;
  }

  function renderIncidents(s) {
    const list = document.getElementById("inc-list");
    const all = Array.isArray(s.incidents) ? s.incidents : [];
    const inc = sevFilter ? all.filter((x) => x.severity === sevFilter) : all;
    const count = document.getElementById("inc-count");
    count.textContent = String(inc.length);
    count.classList.toggle("hot", inc.some((x) => x.severity === "disaster" || x.severity === "high"));

    // Ponovo crtamo samo kada se nešto promeni (i na 30 s zbog "pre X min")
    const key = JSON.stringify([sevFilter, inc.map((x) => [x.id, x.severity, x.ai_ts]), [...expanded],
      Math.floor(Date.now() / 30000), s.services?.clickhouse?.state, s.zabbix_configured]);
    if (key === lastIncKey) return;
    lastIncKey = key;
    list.replaceChildren();

    if (inc.length === 0) {
      const empty = document.createElement("div");
      empty.className = "inc-empty";
      const big = Object.assign(document.createElement("span"), { className: "big", textContent: "✓" });
      let msg = sevFilter ? `Nema aktivnih incidenata nivoa ${SEV[sevFilter].label}.` : "Nema aktivnih incidenata.";
      if (s.services?.clickhouse?.state !== "ok" && !DEMO) {
        big.textContent = "…"; big.style.color = "var(--dim)";
        msg = "Incidenti se čitaju iz ClickHouse-a, koji trenutno nije dostupan ili nije podešen.";
      } else if (s.zabbix_configured === false) {
        big.textContent = "…"; big.style.color = "var(--dim)";
        msg = "Zabbix još nije povezan. Incidenti se pojavljuju ovde čim stigne prvi alarm (Zabbix → Keep).";
      }
      empty.append(big, document.createTextNode(msg));
      list.appendChild(empty);
      return;
    }

    for (const x of inc) {
      const sev = sevOf(x.severity);
      const card = document.createElement("article");
      card.className = `inc ${sev.cls}`;

      const top = document.createElement("div");
      top.className = "inc-top";
      top.append(
        Object.assign(document.createElement("span"), { className: "sev-badge", textContent: sev.label }),
        Object.assign(document.createElement("span"), { className: "inc-age", textContent: agoLong(x.started_ts) }),
      );
      const name = Object.assign(document.createElement("div"), { className: "inc-name", textContent: x.name || "(bez naziva)" });
      const host = Object.assign(document.createElement("div"), { className: "inc-host", textContent: x.host || "—" });

      const ai = document.createElement("div");
      ai.className = "inc-ai";
      const tag = document.createElement("div");
      tag.className = "ai-tag";
      const tdot = document.createElement("span");
      tag.append(tdot, document.createTextNode("HOLMESGPT"));
      ai.appendChild(tag);

      if (x.ai_analysis) {
        tdot.className = "dot ok";
        tag.appendChild(Object.assign(document.createElement("span"), { className: "inc-age", textContent: `· ${agoLong(x.ai_ts)}` }));
        const open = expanded.has(x.id);
        const p = Object.assign(document.createElement("p"), { className: `ai-text${open ? "" : " clamp"}`, textContent: x.ai_analysis });
        ai.appendChild(p);
        if (x.ai_analysis.length > 280) {
          const more = Object.assign(document.createElement("button"), {
            type: "button", className: "ai-more", textContent: open ? "▲ skrati" : "▼ cela analiza",
          });
          more.addEventListener("click", () => {
            if (expanded.has(x.id)) expanded.delete(x.id); else expanded.add(x.id);
            lastIncKey = "";
            renderIncidents(status);
          });
          ai.appendChild(more);
        }
      } else if (x.severity === "disaster" || x.severity === "high") {
        tdot.className = "dot warn";
        ai.appendChild(Object.assign(document.createElement("p"), { className: "ai-wait",
          textContent: "Istraga u toku… (analiza obično stiže za 1–5 min)" }));
      } else {
        tdot.className = "dot";
        ai.appendChild(Object.assign(document.createElement("p"), { className: "ai-wait",
          textContent: "AI analiza se pokreće samo za High i Disaster." }));
      }
      card.append(top, name, host, ai);
      list.appendChild(card);
    }
  }

  const groupName = (g) => ({ src: "IZVOR", alert: "ALARMI", ai: "AI", data: "PODACI", auto: "AUTOMATIZACIJA" }[g] || g);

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
    const layoutKey = JSON.stringify([s.modules, s.k8s_enabled, Object.keys(s.urls || {})]);
    if (layoutKey !== lastLayoutKey) { render(s); renderCards(s); lastLayoutKey = layoutKey; }
    status = s;
    const m = s.metrics || {};
    updateHolmesBusy(m);
    applyStatus(s);
    renderIncidents(s);
    if (openDetailId) openDrawer(openDetailId, true);   // osveži detalje ako su otvoreni
    onNewData(m);
    updateLogStream(m.logs_per_min);
    const stale = (s.age_s || 0) > 60;
    setLive(!stale, stale ? `ZASTARELO · ${s.age_s} s` : `ONLINE · ${ms} ms`);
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
      modules: ["rundeck", "stackstorm"], k8s_enabled: true, netbox_mode: "local", model: "Qwen/Qwen3.6-35B-A3B",
      urls: { zabbix: "#", keep: "#", netbox: "#", superset: "#", rundeck: "#", stackstorm: "#" },
      services: {
        zabbix: svc("ok", "Zabbix 7.0.2", 18), keep: svc("ok", "API radi", 9), holmes: svc("ok", "spreman", 4),
        vllm: svc("ok", "Qwen3.6-35B-A3B", 41), email: svc("ok", "SMTP dostupan", 3), netbox: svc("ok", "lokalni NetBox", 12),
        k8s: svc("ok", "read-only pristup"), devices: svc("ok", "340 logova/min"), vector: svc("ok", "prima logove", 1),
        clickhouse: svc("ok", "22 ms upit", 6), superset: svc("ok", "radi", 15), authelia: svc("ok", "SSO radi", 3),
        rundeck: svc("warn", "pokreće se", 0), stackstorm: svc("ok", "radi", 11),
      },
      zabbix_configured: true,
      incidents: demoIncidents(),
      severity_counts: { "disaster": 1, "high": 1, "average": 1, "warning": 1, "information": 1, "not classified": 0 },
      metrics: {
        logs_per_min: 300 + Math.floor(Math.random() * 80), alerts_15m: 17, alerts_active: 6,
        alerts_firing_total: demo.firing, alerts_high_total: demo.high, ai_reports_today: demo.reports,
        ai_reports_total: 400 + demo.reports, last_ai_report_ts: demo.lastAi || Date.now() / 1000 - 760,
        last_high_alert_ts: demo.lastHigh || Date.now() / 1000 - 900,
      },
    };
  }

  function demoIncidents() {
    const now = Date.now() / 1000;
    return [
      { id: "d1", severity: "disaster", name: "Interface Gi1/0/24 down (uplink ka core-sw-02)", host: "access-sw-17",
        started_ts: now - 420, ai_ts: now - 180,
        ai_analysis: "Najverovatniji uzrok: fizički prekid na uplink portu Gi1/0/24.\n\n" +
          "Dokazi:\n• Syslog 07:41:12 — LINK-3-UPDOWN Gi1/0/24 down, bez prethodnih CRC grešaka.\n" +
          "• NetBox: Gi1/0/24 je povezan kablom #A-1182 na core-sw-02 Te1/1/7 (rek R14).\n" +
          "• Zabbix: core-sw-02 Te1/1/7 je takođe down u istom trenutku → problem je na kablu ili optici, ne na konfiguraciji.\n\n" +
          "Predlog za L2: proveriti SFP i kabl #A-1182 u reku R14; redundantni uplink Gi1/0/23 radi, saobraćaj nije prekinut." },
      { id: "d2", severity: "high", name: "Visoko opterećenje CPU (>90 % 10 min)", host: "fw-edge-01",
        started_ts: now - 95, ai_ts: 0, ai_analysis: "" },
      { id: "d3", severity: "average", name: "Disk /var popunjen 85 %", host: "app-srv-04",
        started_ts: now - 3600 * 3, ai_ts: 0, ai_analysis: "" },
      { id: "d5", severity: "warning", name: "Temperatura u reku R14 povišena (32 °C)", host: "pdu-r14",
        started_ts: now - 3600 * 5, ai_ts: 0, ai_analysis: "" },
      { id: "d4", severity: "information", name: "Konfiguracija promenjena (SNMP trap)", host: "dist-sw-03",
        started_ts: now - 3600 * 7, ai_ts: 0, ai_analysis: "" },
    ];
  }

  // ---------------------------------------------------------------------------
  // HolmesGPT: pitanja direktno iz portala (POST /api/ask → HolmesGPT /api/chat)
  // ---------------------------------------------------------------------------
  const askLog = document.getElementById("ask-log");
  const askForm = document.getElementById("ask-form");
  const askInput = document.getElementById("ask-input");
  const askSend = document.getElementById("ask-send");
  let askHistory = null;      // istorija razgovora koju vraća HolmesGPT (za dodatna pitanja)
  let askBusy = false;

  function askEmpty() {
    askLog.replaceChildren(Object.assign(document.createElement("div"), {
      className: "ask-empty",
      textContent: "Postavite pitanje o mreži, serverima ili alarmu. HolmesGPT sam bira šta da proveri " +
        "(Zabbix, NetBox, logovi u ClickHouse-u, Kubernetes) i odgovara sa dokazima. Dodatna pitanja " +
        "nastavljaju isti razgovor; „Novi razgovor“ počinje od početka.",
    }));
  }

  function addMsg(kind, text, tools) {
    if (askLog.querySelector(".ask-empty")) askLog.replaceChildren();
    const m = document.createElement("div");
    m.className = `msg ${kind}`;
    m.appendChild(Object.assign(document.createElement("span"), {
      className: "who", textContent: kind === "user" ? "VI" : kind === "ai" ? "HOLMESGPT" : "GREŠKA",
    }));
    m.appendChild(document.createTextNode(text));
    if (tools && tools.length) {
      const d = document.createElement("details");
      d.appendChild(Object.assign(document.createElement("summary"), { textContent: `Korišćeni alati (${tools.length})` }));
      const ul = document.createElement("ul");
      for (const t of tools) {
        ul.appendChild(Object.assign(document.createElement("li"), { textContent: t.description ? `${t.tool} — ${t.description}` : t.tool }));
      }
      d.appendChild(ul);
      m.appendChild(d);
    }
    askLog.appendChild(m);
    askLog.scrollTop = askLog.scrollHeight;
    return m;
  }

  async function ask(question) {
    if (askBusy || !question.trim()) return;
    askBusy = true;
    askSend.disabled = true;
    addMsg("user", question);
    const wait = document.createElement("div");
    wait.className = "msg ai";
    const th = document.createElement("span");
    th.className = "thinking";
    const dot = Object.assign(document.createElement("span"), { className: "dot" });
    const lbl = document.createElement("span");
    th.append(dot, lbl);
    wait.appendChild(th);
    askLog.appendChild(wait);
    askLog.scrollTop = askLog.scrollHeight;
    const t0 = Date.now();
    const tick = () => { lbl.textContent = `HolmesGPT istražuje… ${Math.round((Date.now() - t0) / 1000)} s`; };
    tick();
    const timer = setInterval(tick, 1000);
    try {
      let data;
      if (DEMO) {
        await new Promise((r) => setTimeout(r, 1800));
        data = { analysis: "DEMO odgovor. U pravom sistemu HolmesGPT ovde proveri Zabbix, NetBox i logove i odgovori sa dokazima.",
          tool_calls: [{ tool: "zabbix_problems", description: "aktivni problemi za host" }, { tool: "netbox_interface", description: "povezanost porta" }],
          conversation_history: [] };
      } else {
        const resp = await fetch("/api/ask", {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ask: question, history: askHistory }),
        });
        data = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        if (!resp.ok) throw new Error(data.error ? `${data.error}${data.detail ? ` — ${data.detail}` : ""}` : `HTTP ${resp.status}`);
      }
      wait.remove();
      askHistory = Array.isArray(data.conversation_history) && data.conversation_history.length ? data.conversation_history : askHistory;
      addMsg("ai", data.analysis || "(prazan odgovor)", data.tool_calls);
    } catch (err) {
      wait.remove();
      addMsg("err", `Pitanje nije obrađeno: ${err.message || err}`);
    } finally {
      clearInterval(timer);
      askBusy = false;
      askSend.disabled = false;
      askInput.focus();
    }
  }

  askForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = askInput.value.trim();
    if (!q) return;
    askInput.value = "";
    ask(q);
  });
  askInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); askForm.requestSubmit(); }
  });
  document.getElementById("ask-new").addEventListener("click", () => {
    if (askBusy) return;
    askHistory = null;
    askEmpty();
    askInput.focus();
  });

  // Skill-ovi: klik predlaže pitanje koje odgovara skill-u (HolmesGPT sam bira skill po opisu)
  async function loadSkills() {
    const box = document.getElementById("skill-list");
    let skills = [];
    try {
      skills = DEMO
        ? [{ name: "l2-network-triage", description: "L2/L3 trijaža mrežnih alarma (link down, flapping, CRC, STP, VLAN, LACP, BGP/OSPF)." }]
        : (await (await fetch("/api/skills", { cache: "no-store", credentials: "same-origin" })).json()).skills || [];
    } catch (err) { skills = []; }
    box.replaceChildren();
    if (!skills.length) {
      box.appendChild(Object.assign(document.createElement("div"), { className: "ask-empty", textContent: "Nema skill-ova (config/holmes/skills/)." }));
      return;
    }
    for (const sk of skills) {
      const b = Object.assign(document.createElement("button"), { type: "button", className: "skill", title: sk.description });
      b.append(
        Object.assign(document.createElement("span"), { className: "sk-name", textContent: sk.name }),
        Object.assign(document.createElement("span"), { className: "sk-desc", textContent: sk.description || "" }),
      );
      b.addEventListener("click", () => {
        askInput.value = `Koristi postupak „${sk.name}“: `;
        askInput.focus();
        askInput.setSelectionRange(askInput.value.length, askInput.value.length);
      });
      box.appendChild(b);
    }
  }
  askEmpty();
  loadSkills();

  // ---------------------------------------------------------------------------
  poll();
  setInterval(poll, POLL_MS);
})();
