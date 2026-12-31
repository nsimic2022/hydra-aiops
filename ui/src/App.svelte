<script>
  // The whole portal page: top bar, hero, problems per Zabbix level, tabs and their pages.
  // Pages stay mounted when you switch tabs (chats, searches and typed text are kept); Settings is drawn on first use.
  import { onMount } from "svelte";
  import { app, startPolling, loadSkills } from "./lib/state.svelte.js";
  import { DEMO, store } from "./lib/api.js";
  import { SEV, SEV_ORDER } from "./lib/incidents.js";
  import { durShort } from "./lib/format.js";
  import { LOG_TILES, logCounts } from "./lib/logrows.js";
  import IncidentsTab from "./incidents/IncidentsTab.svelte";
  import InvestigationTab from "./InvestigationTab.svelte";
  import LogsTab from "./logs/LogsTab.svelte";
  import WebTab from "./WebTab.svelte";
  import PipelineTab from "./pipeline/PipelineTab.svelte";
  import IntegrationsTab from "./integrations/IntegrationsTab.svelte";
  import SettingsTab from "./settings/SettingsTab.svelte";

  const TABS = [
    { id: "incidents", label: "INCIDENTS", panel: "side-incidents" },
    { id: "investigation", label: "INVESTIGATION", panel: "panel-ask" },
    { id: "logs", label: "LOGS", panel: "panel-logs" },
    { id: "pipeline", label: "PIPELINE", panel: "panel-pipeline" },
    { id: "integrations", label: "INTEGRATIONS", panel: "panel-integrations" },
    { id: "settings", label: "SETTINGS", panel: "panel-settings" },
  ];
  let isSuper = $derived(DEMO || !!app.status?.is_superadmin);
  let shownTabs = $derived(TABS.filter((t) => t.id !== "settings" || isSuper));
  let settingsSeen = $state(false);
  let tabEls = {};
  let q = $derived(app.status?.holmes_queue);
  let aiTitle = $derived(q && q.active ? `AI is working · ${durShort(q.oldest_s)}${q.waiting ? ` · ${q.waiting} waiting` : ""}` : "AI is free");
  let counts = $derived(app.status?.severity_counts || {});
  let haveCounts = $derived(Object.keys(counts).length > 0);
  let logoutHref = $derived(`https://auth.${app.status?.domain || location.hostname.replace(/^portal\./, "")}/logout`);

  const OLD_TABS = { web: "pipeline" };   // WEB is now the top of PIPELINE: old links and saved choices still work
  function wanted() {
    const t = location.hash.slice(1) || store.get("hydra.tab", "") || "incidents";
    return OLD_TABS[t] || t;
  }
  function show(name, focus = false) {
    const t = shownTabs.find((x) => x.id === name) || TABS[0];
    app.tab = t.id;
    if (t.id === "settings") settingsSeen = true;
    store.set("hydra.tab", t.id);
    if (location.hash.slice(1) !== t.id) history.replaceState(null, "", `#${t.id}`);
    if (focus) tabEls[t.id]?.focus();
  }
  function tabKey(ev, t) {
    const i = shownTabs.indexOf(t), n = shownTabs.length;
    const next = { ArrowRight: shownTabs[(i + 1) % n], ArrowLeft: shownTabs[(i - 1 + n) % n], Home: shownTabs[0], End: shownTabs[n - 1] }[ev.key];
    if (next) { ev.preventDefault(); show(next.id, true); }
  }
  // While LOGS is open the top row counts machines by log state instead of problems by Zabbix level
  let logsTop = $derived(app.tab === "logs");
  let logC = $derived(logCounts(app.logHosts));
  let haveLogs = $derived(app.logHosts.length > 0);
  // A tile shows only that level / log state; clicking it again keeps it. The INCIDENTS or LOGS tab shows everything again.
  function logTileClick(k) { app.logTile = k; }
  function sevClick(k) {
    app.sevFilter = k;
    show("incidents");
  }
  function tabClick(id) {
    if (id === "incidents") app.sevFilter = null;
    if (id === "logs") app.logTile = null;
    if (id === "incidents" || id === "logs") app.showAll++;
    show(id);
  }

  // Settings is known only after the first status (super admins); until then open what was asked, or Incidents
  let pending = wanted();
  show(pending === "settings" ? "incidents" : pending);
  $effect(() => {
    if (pending === "settings" && app.status) {
      if (isSuper) show("settings");
      pending = null;
    }
  });
  $effect(() => {   // Settings disappears for someone who is not a super admin
    if (app.tab === "settings" && app.status && !isSuper) show("incidents");
  });

  onMount(() => {
    const onHash = () => { const h = location.hash.slice(1); show(OLD_TABS[h] || h); };
    window.addEventListener("hashchange", onHash);
    startPolling();
    loadSkills();
    return () => window.removeEventListener("hashchange", onHash);
  });
</script>

<header class="topbar">
  <div class="topbar-left">
    <a href={logoutHref} class="logout mono" id="logout-link" title="Log out (Authelia)">⏻ LOGOUT</a>
    <nav class="shortcuts" id="shortcuts" aria-label="Shortcuts"></nav>
  </div>
  <div class="topbar-right">
    {#if DEMO}<span class="demo-flag mono">DEMO DATA</span>{/if}
    {#if app.offline}<span class="demo-flag mono" title={app.liveText}>PORTAL OFFLINE</span>{/if}
    {#if app.status?.ai_paused}<span class="demo-flag mono" title="hydra ai pause: new alerts are stored and shown, but not analysed. Resume: hydra ai start">AI PAUSED</span>{/if}
    {#if app.status?.ai_cloud?.on}<span class="demo-flag mono" title={`The AI model is in the cloud (${app.status.ai_cloud.model}): alerts, Zabbix data and logs the AI reads leave the data center. Test phase only — back: hydra ai local. Requests: ${app.status.ai_cloud.minute}/${app.status.ai_cloud.rpm} this minute, ${app.status.ai_cloud.day}/${app.status.ai_cloud.rpd} today.`}>CLOUD AI · TEST ONLY</span>{/if}
  </div>
</header>

<div class="layout">
  <main class="main">
    <section class="hero" aria-labelledby="hero-title">
      <div class="halo" aria-hidden="true"></div>
      <h1 id="hero-title" class="hero-title" data-text="HYDRA">HYDRA</h1>
    </section>

    <!-- Active problems per Zabbix level (click = filter the Incidents list); on LOGS: machines per log state -->
    <section class="sev-wrap" aria-label={logsTop ? "Machines by log state" : "Active problems by severity"}>
      {#if logsTop}
      <div class="sevbar" id="logbar" role="group" aria-label="Filter machines by log state">
        {#each LOG_TILES as t (t.k)}
          <button type="button" class={["sev-tile", t.cls, { zero: haveLogs && !logC[t.k], active: app.logTile === t.k }]} data-tile={t.k}
                  aria-pressed={app.logTile === t.k} title={`${t.title} — click: only these (the LOGS tab shows every machine again)`}
                  onclick={() => logTileClick(t.k)}>
            <span class="sev-tile-k mono">{t.label}</span>
            <span class="sev-tile-v">{haveLogs ? logC[t.k] : "—"}</span>
          </button>
        {/each}
      </div>
      {:else}
      <div class="sevbar" id="sevbar" role="group" aria-label="Filter incidents by level" title={app.liveText}>
        {#each SEV_ORDER as k}
          <button type="button" class={["sev-tile", SEV[k].cls, { zero: haveCounts && !counts[k], active: app.sevFilter === k }]}
                  aria-pressed={app.sevFilter === k} title={`Show only ${SEV[k].label} (the INCIDENTS tab shows every level again)`}
                  onclick={() => sevClick(k)}>
            <span class="sev-tile-k mono">{SEV[k].label}</span>
            <span class="sev-tile-v">{haveCounts ? counts[k] || 0 : "—"}</span>
          </button>
        {/each}
      </div>
      {/if}
    </section>

    <!-- Tabs: one sixth each, like the tiles above; the chosen page opens below -->
    <div class="tabbar mono" role="tablist" aria-label="Control panel">
      {#each shownTabs as t (t.id)}
        <button type="button" role="tab" class={["tab", { active: app.tab === t.id }]} id="tab-{t.id}" aria-controls={t.panel}
                aria-selected={app.tab === t.id} tabindex={app.tab === t.id ? 0 : -1} bind:this={tabEls[t.id]}
                title={t.id === "investigation" ? aiTitle : undefined}
                onclick={() => tabClick(t.id)} onkeydown={(ev) => tabKey(ev, t)}>
          {t.label}{#if t.id === "investigation" && q && q.active}<span class="tab-dot" id="ai-dot"></span>{/if}
        </button>
      {/each}
    </div>

    <div class={["incidents tabpanel", { off: app.tab !== "incidents" }]} id="side-incidents" role="tabpanel" aria-labelledby="tab-incidents">
      <IncidentsTab />
    </div>
    <div class={["ask tabpanel", { off: app.tab !== "investigation" }]} id="panel-ask" role="tabpanel" aria-labelledby="tab-investigation">
      <InvestigationTab />
    </div>
    <div class={["logs tabpanel", { off: app.tab !== "logs" }]} id="panel-logs" role="tabpanel" aria-labelledby="tab-logs">
      <LogsTab visible={app.tab === "logs"} />
    </div>
    <!-- PIPELINE: the tools with a web page on top (as the WEB tab had them), a line, then the map of Hydra -->
    <div class={["tabpanel pipeline-tab", { off: app.tab !== "pipeline" }]} id="panel-pipeline" role="tabpanel" aria-labelledby="tab-pipeline">
      <div class="quick" id="panel-web"><WebTab /></div>
      <hr class="pipe-sep" />
      <div class="panel pipe" id="pipe"><PipelineTab visible={app.tab === "pipeline"} /></div>
    </div>
    <div class={["tabpanel integrations-tab", { off: app.tab !== "integrations" }]} id="panel-integrations" role="tabpanel" aria-labelledby="tab-integrations">
      <IntegrationsTab visible={app.tab === "integrations"} />
    </div>
    {#if isSuper}
      <div class={["tabpanel settings-tab", { off: app.tab !== "settings" }]} id="panel-settings" role="tabpanel" aria-labelledby="tab-settings">
        {#if settingsSeen}<SettingsTab />{/if}
      </div>
    {/if}
  </main>
</div>

<footer class="footer mono">
  <span><span class="dot ok"></span> SSO · AUTHELIA</span>
  <span class="sep">·</span>
  <span>READ-ONLY AI</span>
  <span class="sep">·</span>
  <span>AIR-GAPPED</span>
</footer>
