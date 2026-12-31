<script>
  // PIPELINE: interactive map of the Hydra components. States and numbers come from /api/status (every 10 s).
  // Dots ("packets") move ONLY when something really happens: a new Zabbix alert, a new AI analysis, new logs.
  import { onMount } from "svelte";
  import { app, onStatus } from "../lib/state.svelte.js";
  import { DEMO } from "../lib/api.js";
  import { fmt, durEn } from "../lib/format.js";
  import { NODES, NODE, EDGES, COLORS, RO_COLOR, W, H, C0, C1, C2, C3, C4, MAP_W, STATE_TEXT, GROUP_NAME,
    visibleNode, edgePath, edgeLabelPos } from "./nodes.js";

  let { visible = false } = $props();
  const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const COLS = [[C0, "SOURCES"], [C1, "INTAKE"], [C2, "AI INVESTIGATION"], [C3, "MODEL · DATA"], [C4, "EXTENSIONS"]];
  const MARKERS = Object.entries({ ...COLORS, ro: RO_COLOR, idle: "#33404f" });

  let s = $derived(app.status);
  let m = $derived(s?.metrics || {});
  let shownNodes = $derived(NODES.filter((n) => !n.module || visibleNode(n, s)));
  let shownEdges = $derived(EDGES.filter((e) => visibleNode(NODE[e.from], s) && visibleNode(NODE[e.to], s)));
  let height = $derived(Math.round(Math.max(...NODES.filter((n) => visibleNode(n, s)).map((n) => n.y + H / 2)) + 22));
  let autos = $derived(NODES.filter((n) => n.module && visibleNode(n, s)));   // optional modules, framed
  let frame = $derived.by(() => {
    if (!autos.length) return null;
    const ys = autos.map((n) => n.y);
    const top = Math.min(...ys) - H / 2 - 30, bottom = Math.max(...ys) + H / 2 + 10;
    return { top, h: bottom - top };
  });

  let busy = $state(false);           // HolmesGPT is investigating
  let active = $state({});            // edge id → active until (ms)
  let hl = $state(null);              // highlighted box (mouse or focus)
  let detailId = $state(null);        // details drawer
  const edgeEls = {};
  let pktLayer = $state(null);

  let hlSet = $derived.by(() => {
    if (!hl) return null;
    const nodes = new Set([hl]), edges = new Set();
    for (const e of EDGES) if (e.from === hl || e.to === hl) { edges.add(e.id); nodes.add(e.from); nodes.add(e.to); }
    return { nodes, edges };
  });

  const llmName = () => (s?.ai_engine === "ollama" ? "Ollama" : "vLLM");
  const edgeColor = (e) => (e.kind === "ro" ? RO_COLOR : COLORS[NODE[e.from].group]);
  const nameOf = (n) => (n.id === "vllm" ? llmName() : n.name);
  const svcOf = (id) => s?.services?.[id] || { state: "unknown", detail: "no data" };
  function subtitle(id) {
    const svc = s?.services?.[id];
    let t;
    switch (id) {
      case "zabbix": t = m.alerts_15m !== undefined ? `${fmt(m.alerts_15m)} alerts / 15 min` : svc?.detail; break;
      case "intake": t = svc?.state === "ok" && m.alerts_active !== undefined ? `${fmt(m.alerts_active)} active alerts · ${svc.detail}` : svc?.detail; break;
      case "holmes": t = busy ? "investigating…" : m.ai_reports_today !== undefined ? `${fmt(m.ai_reports_today)} analyses today` : svc?.detail; break;
      case "vllm": t = svc?.state === "ok" ? `${svc.detail} · ${svc.latency_ms} ms` : svc?.detail; break;
      case "devices": case "vector": t = m.logs_per_min !== undefined ? `${fmt(m.logs_per_min)} logs/min` : svc?.detail; break;
      case "clickhouse": t = svc?.state === "ok" ? `query ${svc.latency_ms} ms` : svc?.detail; break;
      case "drain3": {
        const a = s?.anomaly;
        t = !a ? svc?.detail : !a.on ? "turned off" : a.at ? `${a.findings} unusual · ${durEn(a.at)} ago` : "first check soon";
        break;
      }
      default: t = svc?.detail || "";
    }
    t = t || (s ? "" : "…");
    return t.length > 25 ? `${t.slice(0, 24)}…` : t;
  }

  // ---- packets: dots that travel along a link -----------------------------------
  function markActive(id) { active[id] = Date.now() + 20000; }
  function sendPacket(id, { reverse = false, color = null, onDone = null } = {}) {
    const path = edgeEls[id];
    if (!path) { onDone?.(); return; }
    markActive(id);
    if (REDUCED || document.hidden || !visible || !pktLayer) { onDone?.(); return; }
    const len = path.getTotalLength();
    const c = color || path.dataset.color || "#c4b5fd";
    const start = path.getPointAtLength(reverse ? len : 0);
    const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    for (const [k, v] of Object.entries({ r: 4, fill: c, class: "packet", cx: start.x, cy: start.y })) dot.setAttribute(k, v);
    pktLayer.append(dot);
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

  // ---- reacting to real events (difference between two status reads) -----------
  let prev = null, logTimer = null, holmesTimer = null, lastRuns = null;
  function onNewData(mm) {
    if (!prev) { prev = { ...mm }; return; }
    const d = (k) => Math.max(0, (mm[k] || 0) - (prev[k] || 0));
    const newAlerts = d("alerts_firing_total"), newHigh = d("alerts_high_total"), newReports = d("ai_reports_total");
    for (let i = 0; i < Math.min(newAlerts, 6); i++) chain([["zabbix-intake"]], i * 280);
    for (let i = 0; i < Math.min(newHigh, 3); i++) chain([["zabbix-intake"], ["intake-holmes"]], 200 + i * 400);
    for (let i = 0; i < Math.min(newReports, 3); i++) {
      chain([["holmes-vllm", { reverse: true }], ["intake-holmes", { reverse: true }]], i * 500);
      chain([["intake-email"]], 1900 + i * 500);
      chain([["intake-vector"], ["vector-clickhouse"]], 2100 + i * 500);
    }
    prev = { ...mm };
  }
  // log flow: the rate follows the real number of logs per minute
  function updateLogStream(perMin) {
    clearInterval(logTimer);
    logTimer = null;
    if (!perMin || perMin <= 0) return;
    const every = Math.max(450, Math.min(8000, 60000 / perMin));
    logTimer = setInterval(() => chain([["devices-vector"], ["vector-clickhouse"]]), every);
  }
  // "investigation running": the real AI queue when the portal knows it, otherwise the old estimate
  function updateHolmesBusy(mm, q) {
    const lastHigh = mm.last_high_alert_ts || 0, lastAi = mm.last_ai_report_ts || 0;
    const now = q ? (q.active || 0) > 0 : (lastHigh > lastAi && Date.now() / 1000 - lastHigh < 600);
    if (now === busy && (holmesTimer !== null) === now) return;
    busy = now;
    clearInterval(holmesTimer);
    holmesTimer = null;
    if (!now) return;
    let i = 0;
    holmesTimer = setInterval(() => {
      const ro = ["holmes-zabbix", "holmes-netbox", "holmes-clickhouse", "holmes-k8s"].filter((e) => edgeEls[e]);
      sendPacket("holmes-vllm");
      setTimeout(() => sendPacket("holmes-vllm", { reverse: true }), 900);
      if (ro.length) sendPacket(ro[i++ % ro.length]);
    }, 2200);
  }

  onMount(() => {
    const off = onStatus((st) => {
      const mm = st.metrics || {};
      updateHolmesBusy(mm, DEMO ? null : st.holmes_queue);
      onNewData(mm);
      updateLogStream(mm.logs_per_min);
      // a finished unusual-log check: ClickHouse → Drain3 (and on to INCIDENTS when it found something)
      const runs = st.anomaly?.runs;
      if (lastRuns !== null && runs > lastRuns) sendPacket("clickhouse-drain3");
      if (runs !== undefined) lastRuns = runs;
    });
    const sweep = setInterval(() => {   // stop the animation of links without traffic
      const now = Date.now();
      for (const [id, until] of Object.entries(active)) if (until < now) delete active[id];
    }, 2000);
    const esc = (ev) => { if (ev.key === "Escape") detailId = null; };
    document.addEventListener("keydown", esc);
    return () => { off(); clearInterval(sweep); clearInterval(logTimer); clearInterval(holmesTimer); document.removeEventListener("keydown", esc); };
  });

  // a label gets a background the size of its text (measured once the map is visible)
  const labelBg = (shown) => (g) => {
    if (!shown) return;
    const t = g.querySelector("text"), r = g.querySelector("rect");
    const bb = t.getBBox();
    if (!bb.width) return;
    r.setAttribute("x", bb.x - 4); r.setAttribute("y", bb.y - 1);
    r.setAttribute("width", bb.width + 8); r.setAttribute("height", bb.height + 2);
  };

  // ---- click: open the tool or show its details ----------------------------------
  function activateNode(id) {
    const url = s?.urls?.[id];
    if (url) { window.open(url, "_blank", "noopener,noreferrer"); return; }
    detailId = id;
  }
  function nodeKey(ev, id) {
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); activateNode(id); }
  }
  let backEl = $state(null);
  $effect(() => { if (detailId && backEl) backEl.focus(); });

  let det = $derived.by(() => {
    if (!detailId) return null;
    const n = NODE[detailId], svc = svcOf(detailId);
    let where = n.where, ports = n.ports;
    if (n.id === "netbox") {
      const ext = s?.netbox_mode === "external";
      where = ext ? "Existing NetBox (outside Docker)" : "Hydra server (container)";
      ports = ext ? "443 (API)" : "8080 (through Traefik)";
    }
    if (n.id === "vllm") {
      const ollama = s?.ai_engine === "ollama", local = s?.ai_mode === "local";
      where = local ? `Hydra server (container${ollama && s?.ai_gpu === false ? ", CPU only" : ", GPU"}, no network egress)` : "AI server (separate)";
      ports = (ollama ? "11434 (/v1)" : "8000 (/v1)") + (local ? " · internal only" : "");
    }
    if (n.id === "clickhouse" && s?.clickhouse_mode === "local") {
      where = "Hydra server (container, isolated network)";
      ports = "8123 HTTP (internal only)";
    }
    const a = n.id === "drain3" ? s?.anomaly : null;
    const extra = a ? [
      ["LAST CHECK", a.at ? `${durEn(a.at)} ago · every ${a.every_min} min · ${a.ms} ms` : "not yet"],
      ["DEVICES", fmt(a.stats?.hosts ?? 0)],
      ["UNUSUAL NOW", `${a.findings} on ${a.hosts_with_findings} device${a.hosts_with_findings === 1 ? "" : "s"}`],
      ["CANDIDATES", `${fmt(a.stats?.candidates ?? 0)} checked by Drain3 · ${fmt(a.stats?.variants ?? 0)} were only variants of known records`],
      ["TEMPLATES", fmt(a.stats?.templates ?? 0)],
    ] : [];
    return { n, svc, where, ports, url: s?.urls?.[n.id] || "", extra };
  });
</script>

<span class="corner tl" aria-hidden="true"></span><span class="corner tr" aria-hidden="true"></span>
<span class="corner bl" aria-hidden="true"></span><span class="corner br" aria-hidden="true"></span>
<div class={["pipe-body", { "has-detail": !!det }]} id="pipe-body">
  <div class="map-wrap">
    <svg id="map" viewBox="0 0 {MAP_W} {height}" role="group" aria-label="Interactive map of Hydra AIOps components"
         class={{ "map-dim": !!hl }}>
      <defs>
        <filter id="pktGlow" x="-200%" y="-200%" width="500%" height="500%">
          <feGaussianBlur stdDeviation="2.4" result="b" />
          <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
        {#each MARKERS as [g, c]}
          <marker id="arr-{g}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,1 L9,5 L0,9" fill="none" stroke={c} stroke-width="1.6" />
          </marker>
        {/each}
      </defs>

      {#each COLS as [x, label]}<text {x} y="18" text-anchor="middle" class="col-label">{label}</text>{/each}

      {#if frame}
        <rect x={C4 - W / 2 - 12} y={frame.top} width={W + 24} height={frame.h} rx="12" class="group-frame" />
        <text x={C4} y={frame.top + 17} text-anchor="middle" class="group-label">OPTIONAL MODULE</text>
      {/if}

      <g>
        {#each shownEdges as e (e.id)}
          <path d={edgePath(e)} class={["edge", e.kind, { active: !!active[e.id], hl: hlSet?.edges.has(e.id) }]} data-id={e.id}
                data-color={edgeColor(e)} style:--edge-c={edgeColor(e)} marker-end="url(#arr-{e.kind === 'ro' ? 'ro' : 'idle'})"
                bind:this={edgeEls[e.id]} />
        {/each}
      </g>
      <g>
        {#each shownEdges as e (e.id)}
          <g class={["edge-label", { hl: hlSet?.edges.has(e.id) }]} data-edge={e.id} {@attach labelBg(visible)}>
            <rect rx="3" class="edge-label-bg" />
            <text x={edgeLabelPos(e).x} y={edgeLabelPos(e).vert ? edgeLabelPos(e).y + 4 : edgeLabelPos(e).y - 6} text-anchor="middle" class="edge-label">{e.label}</text>
          </g>
        {/each}
      </g>
      <g>
        {#each shownNodes as n (n.id)}
          <g class={["node", { busy: n.id === "holmes" && busy, disabled: svcOf(n.id).state === "disabled", hl: hlSet?.nodes.has(n.id) }]}
             tabindex="0" role="button" data-id={n.id} transform="translate({n.x - W / 2},{n.y - H / 2})" style:--node-c={COLORS[n.group]}
             aria-label="{n.code} {nameOf(n)} {subtitle(n.id)}: {STATE_TEXT[svcOf(n.id).state] || svcOf(n.id).state}. {s?.urls?.[n.id] ? 'Opens the tool in a new tab.' : 'Shows details.'}"
             onclick={() => activateNode(n.id)} onkeydown={(ev) => nodeKey(ev, n.id)}
             onmouseenter={() => (hl = n.id)} onmouseleave={() => (hl = null)} onfocus={() => (hl = n.id)} onblur={() => (hl = null)}>
            <rect class="ring" x="-3" y="-3" width={W + 6} height={H + 6} rx="14" transform-origin="{W / 2} {H / 2}" />
            <rect class="box-glow" width={W} height={H} rx="11" />
            <rect class="box" width={W} height={H} rx="11" />
            <text class="code" x="14" y="17">{n.code}</text>
            <text class="name" x="14" y="38">{nameOf(n)}</text>
            <text class="sub" x="14" y="55">{subtitle(n.id)}</text>
            <circle class="status {svcOf(n.id).state}" cx={W - 14} cy="14" r="5" />
            <text class="ext" x={W - 26} y="18" text-anchor="end" aria-hidden="true">{s ? (s.urls?.[n.id] ? "↗" : "ⓘ") : ""}</text>
            <title>{nameOf(n)} — {n.role}</title>
          </g>
        {/each}
      </g>
      <g bind:this={pktLayer}></g>
    </svg>
  </div>

  {#if det}
    <!-- Component details (click a tile without a web UI) -->
    <aside class="pipe-detail" id="side-detail" aria-labelledby="drawer-title">
      <button class="back mono" id="side-back" type="button" bind:this={backEl} onclick={() => (detailId = null)}>× CLOSE</button>
      <p class="eyebrow mono" id="drawer-code">{det.n.code.replace("/", " / ")} · {GROUP_NAME[det.n.group] || det.n.group}</p>
      <h3 class="side-title">
        <span id="drawer-title">{nameOf(det.n)}</span>
        <!-- tool description: shown only while the mouse is over ⓘ (or keyboard focus) -->
        <span class="info" tabindex="0" role="button" aria-describedby="drawer-role" aria-label="Description">ⓘ
          <span class="info-tip" id="drawer-role" role="tooltip">{det.n.role}</span>
        </span>
      </h3>
      <dl class="drawer-dl mono">
        <dt>STATE</dt><dd><span class="dot {['ok', 'warn', 'down'].includes(det.svc.state) ? det.svc.state : ''}"></span><span>{STATE_TEXT[det.svc.state] || det.svc.state}</span></dd>
        <dt>DETAIL</dt><dd>{det.svc.detail || "—"}</dd>
        <dt>LATENCY</dt><dd>{det.svc.latency_ms !== undefined ? `${det.svc.latency_ms} ms` : "—"}</dd>
        <dt>RUNS ON</dt><dd>{det.where || "—"}</dd>
        <dt>PORTS</dt><dd>{det.ports || "—"}</dd>
      </dl>
      {#if det.extra.length}
        <dl class="drawer-dl mono">{#each det.extra as [k, v]}<dt>{k}</dt><dd>{v}</dd>{/each}</dl>
      {/if}
      {#if det.n.id === "drain3" && (DEMO || s?.is_superadmin)}
        <button type="button" class="btn" onclick={() => { app.focus = "anomaly"; location.hash = "settings"; }}>Settings ⚙</button>
      {/if}
      {#if det.url}<a class="btn" href={det.url} target="_blank" rel="noopener noreferrer">Open tool ↗</a>{/if}
    </aside>
  {/if}
</div>
