<script>
  // INCIDENTS as a compact table (the TABLE view): one row per open incident, the same data as the cards.
  // A click on a row opens the same lower part as a card (IncidentMore: actions, live AI timeline, chat).
  import IncidentMore from "./IncidentMore.svelte";
  import { sevOf, incType, aiChip, aiWaitText, isHydraCheck } from "../lib/incidents.js";
  import { durEn, fmtTime } from "../lib/format.js";

  let { rows = [], openIds, ontoggle } = $props();

  const hhmm = (ts) => {
    if (!ts) return "—";
    const age = Date.now() / 1000 - ts;
    if (age > 86400) return `${Math.floor(age / 86400)} d ago`;
    return new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
  };
  function aiCell(x) {
    if (isHydraCheck(x)) return { cls: "", text: incType(x).label.toUpperCase(), title: "A Hydra check (no Zabbix event)" };
    return aiChip(x) || { cls: "", text: aiWaitText(x) || "—", title: "" };
  }
  function rowClick(x) {
    if (window.getSelection && String(window.getSelection()).length > 0) return;   // selecting text ≠ click
    ontoggle(x.id);
  }
  function rowKey(ev, x) {
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ontoggle(x.id); }
  }
</script>

<div class="itbl-wrap">
  <table class="itbl">
    <caption class="sr-only">Open incidents — select a row for the details, actions and the AI chat</caption>
    <thead>
      <tr>
        <th scope="col" class="c-time">Time</th>
        <th scope="col" class="c-sev">Severity</th>
        <th scope="col" class="c-host">Host</th>
        <th scope="col">Problem</th>
        <th scope="col" class="c-dur">Duration</th>
        <th scope="col" class="c-ack">ACK</th>
        <th scope="col" class="c-ai">AI</th>
        <th scope="col" class="c-env">Environment</th>
      </tr>
    </thead>
    <tbody>
      {#each rows as x (x.id)}
        {@const sev = sevOf(x.severity)}
        {@const ai = aiCell(x)}
        {@const open = openIds.has(x.id)}
        <tr class={["irow", sev.cls, { open }]} tabindex="0" aria-expanded={open}
            onclick={() => rowClick(x)} onkeydown={(ev) => rowKey(ev, x)}>
          <td class="mono c-time" title={fmtTime(x.started_ts)}>{hhmm(x.started_ts)}</td>
          <td class="c-sev"><span class="sev-badge">{sev.label}</span></td>
          <td class="c-host" title={x.host_ip || ""}>
            <span class="ihost">{x.host || "—"}</span>
            {#if x.environment === "loadtest"}<span class="lt-badge">LOAD TEST</span>{/if}
          </td>
          <td class="c-prob" title={x.name || ""}>
            <span class="caret" aria-hidden="true">{open ? "▾" : "▸"}</span>{x.name || "(no name)"}
            {#if (x.occurrences || 1) > 1}<span class="irep" title="Times in the last 30 days">↻ {x.occurrences}×</span>{/if}
          </td>
          <td class="mono c-dur">{durEn(x.started_ts) || "—"}</td>
          <td class="c-ack">{#if x.ack}<span class="iack" title={x.ack_user ? `Acknowledged by ${x.ack_user}` : "Acknowledged in Zabbix"}>✓</span>{:else}<span class="dim">—</span>{/if}</td>
          <td class="c-ai"><span class="ai-chip {ai.cls}" title={ai.title}>{ai.text}</span></td>
          <td class="c-env"><span class="ienv">{x.environment || "—"}</span></td>
        </tr>
        {#if open}
          <tr class="idetail"><td colspan="8"><IncidentMore {x} /></td></tr>
        {/if}
      {/each}
    </tbody>
  </table>
</div>

<style>
  .itbl-wrap { border: 1px solid var(--line-c); border-radius: 10px; overflow-x: auto; background: var(--card); }
  .itbl { width: 100%; min-width: 980px; border-collapse: collapse; font-size: 13.5px; table-layout: fixed; }
  .itbl th { text-align: left; font: 600 11px var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--text-3);
    padding: 9px 10px; border-bottom: 1px solid var(--line-d); background: var(--card-3); }
  .c-time { width: 96px; } .c-sev { width: 108px; } .c-host { width: 19%; } .c-dur { width: 86px; }
  .c-ack { width: 52px; } .c-ai { width: 168px; } .c-env { width: 120px; }
  .irow td { padding: 8px 10px; border-bottom: 1px solid var(--line); color: var(--text); white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis; vertical-align: middle; }
  .irow { cursor: pointer; }
  .irow:hover td, .irow.open td { background: var(--card-2); }
  .irow:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .c-time { color: var(--text-2); }
  .c-sev :global(.sev-badge) { display: inline-block; min-width: 84px; text-align: center; padding: 2px 8px;
    background: color-mix(in srgb, var(--sev-c) 16%, var(--card)); }
  .ihost { font-weight: 600; }
  .caret { display: inline-block; width: 14px; color: var(--text-3); }
  .irep { margin-left: 8px; font: 700 10.5px var(--mono); color: var(--text-2); }
  .iack { color: #4ade80; font-weight: 700; }
  .dim { color: var(--text-3); }
  .ienv { font: 11.5px var(--mono); padding: 2px 6px; border-radius: 4px; background: var(--card-3); color: var(--text-2); }
  .c-ai .ai-chip { white-space: nowrap; }
  .idetail > td { padding: 0 0 6px; border-bottom: 1px solid var(--line-d); background: var(--card); }
  .idetail :global(.inc-more) { margin: 0 16px; }
  .sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
