<script>
  // One incident: type, title and level · cause and device · IDs and times · AI analysis. Click = details + chat.
  import Icon from "../Icon.svelte";
  import IncidentMore from "./IncidentMore.svelte";
  import { app } from "../lib/state.svelte.js";
  import { fmtTime, durEn } from "../lib/format.js";
  import { sevOf, incType, incCause, aiChip, aiProgress, aiWaitText, zabbixEventUrl, cleanAi, isHydraCheck, logxText } from "../lib/incidents.js";

  let { x, open = false, ontoggle } = $props();
  let sev = $derived(sevOf(x.severity));
  let type = $derived(incType(x));
  let silent = $derived(isHydraCheck(x));   // Hydra check: silent source or unusual logs
  let occ = $derived(x.occurrences || 1);
  let silentText = $derived(`This device sent logs regularly (${x.events_24h || 0} events in the last 24 h), but nothing for ${x.silent_min} min. ` +
    "Check the device, its syslog configuration and the network path to Hydra (UDP/TCP 514). " +
    "Under DORA/NBS rules a stopped log source must be noticed and explained.");
  let chip = $derived(silent ? null : aiChip(x));
  let prog = $derived(x.ai_status === "analyzing" ? aiProgress(x) : null);
  let zurl = $derived(zabbixEventUrl(app.status?.urls?.zabbix, x));
  let prevs = $derived((x.history || []).filter((t) => t !== x.started_ts).slice(0, 5));
  let meta = $derived([
    ["alert", "Event ID:", silent ? "— (Hydra check)" : (x.id || "—")],
    open && !silent ? ["alert", "Trigger ID:", x.trigger_id || "—"] : null,
    ["clock", x.kind === "silent" ? "Last Log:" : x.kind === "logx" ? "Checked:" : "Last Seen:", fmtTime(x.last_ts || x.started_ts)],
    ["clock", x.kind === "silent" ? "Alert Since:" : x.kind === "logx" ? "Seen Since:" : "First Seen:", fmtTime(x.started_ts)],
    open ? ["clock", "Duration:", durEn(x.started_ts) || "—"] : null,
    x.kind === "logx" ? null : ["repeat", "Occurrences:", occ > 1 ? `${occ} in 30 days` : "1 (first time in 30 days)", occ > 1 ? "warn" : ""],
    ["group", "Environment:", x.environment || "—"],
    x.inv ? ["network", "Runs on:", x.inv, "wrap"] : null,
    open ? ["network", "Source:", silent ? "Hydra (Vector → ClickHouse)" : "Zabbix → Hydra"] : null,
  ].filter(Boolean));

  function headClick() {
    if (window.getSelection && String(window.getSelection()).length > 0) return;   // selecting text ≠ click
    ontoggle();
  }
  const stop = (ev) => ev.stopPropagation();
</script>

<article class={["inc", sev.cls, { open }]}>
  <!-- A mouse click anywhere on the head opens the card; for the keyboard and screen readers the title is the button
       (the links and buttons inside the head are then not nested in another button). -->
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="inc-head" onclick={headClick}>
    <!-- 1) type, title, level (+ link to Zabbix when expanded) -->
    <div class="inc-col">
      <div class="inc-type"><span class="inc-ico"><Icon name={type.icon} /></span><span>{type.label}</span></div>
      <button type="button" class="inc-title" title={x.name || ""} aria-expanded={open}>{x.name || "(no name)"}</button>
      <div class="inc-badges">
        <span class="sev-badge">{sev.label}</span>
        {#if x.environment === "loadtest"}<span class="lt-badge" title="A test host of hydra loadtest (TEST Zabbix), not a real device">LOAD TEST</span>{/if}
        {#if x.ack}<span class="ack-badge" title="Acknowledged in Zabbix — someone is working on it">{x.ack_user ? `✓ ACK · ${x.ack_user}` : "✓ ACK"}</span>{/if}
      </div>
      {#if open && zurl}<a class="mini-btn zlink" href={zurl} target="_blank" rel="noopener noreferrer" onclick={stop}>Open in Zabbix ↗</a>{/if}
    </div>
    <!-- 2) cause and affected device -->
    <div class="inc-col">
      <p class="inc-k">Cause</p>
      <div class="inc-v link"><Icon name="cause" />{incCause(x)}</div>
      <p class="inc-k">Assets Affected</p>
      <div class="inc-v link"><Icon name="asset" />{x.host || "—"}</div>
      <div class="inc-ip">{x.host_ip || "IP —"}</div>
    </div>
    <!-- 3) ID, times, repeats, environment -->
    <div class="inc-col">
      <dl class="inc-meta">
        {#each meta as [icon, label, value, cls]}
          <dt><Icon name={icon} />{label}</dt><dd class={cls || ""} title={value}>{value}</dd>
        {/each}
      </dl>
      {#if open && occ > 1 && prevs.length}
        <p class="inc-k prev-k">Earlier occurrences</p>
        <ul class="hist" aria-label="Earlier occurrences">{#each prevs as t}<li>{fmtTime(t)}</li>{/each}</ul>
      {/if}
    </div>
    <!-- 4) analysis (at most 6 lines, scroll) -->
    <div class="inc-col ana">
      <div class="ana-head">
        <span>Analysis</span>
        {#if chip}<span class="ai-chip {chip.cls}" title={chip.title}>{chip.text}</span>{/if}
        {#if x.ai_analysis}<span>· {durEn(x.ai_ts)} ago</span>{/if}
      </div>
      {#if x.ai_analysis && open}
        <p class="ana-wait">Full analysis and AI chat below ↓</p>
      {:else if x.ai_analysis}
        <!-- scrolling or selecting the text does not expand the card -->
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
        <p class="ana-text" onclick={stop}>{cleanAi(x.ai_analysis)}</p>
      {:else if x.kind === "logx"}
        <p class="ana-text">{logxText(x)} Open the card and ask the AI to explain it.</p>
      {:else if silent}
        <p class="ana-text">{silentText}</p>
      {:else if prog}
        <div class="ai-prog">
          <div class="ai-bar" role="img" aria-label={prog.label}><div class="ai-fill" style:width="{prog.pct}%"></div></div>
          <p class="ai-line"><span class={["ai-dot", { live: prog.live }]} aria-hidden="true"></span>{prog.text}</p>
        </div>
      {:else}
        <p class="ana-wait">{aiWaitText(x)}</p>
      {/if}
    </div>
    <div class="inc-caret"><span>▸</span></div>
  </div>

  {#if open}<IncidentMore {x} />{/if}
</article>
