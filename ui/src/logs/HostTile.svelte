<script>
  // One machine: big number = kinds of log records in the last hour (identical lines = one record).
  import { nfmt, ageText as ago } from "../lib/format.js";
  let { x, selected = false, onpick } = $props();
  const SEV_CLASS = { err: "sev-high", warn: "sev-warning", silent: "sev-average", ok: "sev-low" };
  let age = $derived(Math.max(0, (Date.now() - x.last_ts) / 1000));
  let sub = $derived(x.silent ? `silent ${ago(age)}`
    : `kinds · ${nfmt(x.lines)} lines${x.err ? ` · ${x.err} err` : x.warn ? ` · ${x.warn} warn` : " · ok"}`);
  let unusual = $derived(x.unusual ? `${x.unusual} unusual` : "");
  let title = $derived(`${x.host}${x.ip ? ` (${x.ip})` : ""} — last hour: ${x.kinds} kinds of records, ${x.lines} lines, ` +
    `${x.err} errors, ${x.warn} warnings; last log ${ago(age)} ago.${x.unusual ? ` ${x.unusual} unusual (see INCIDENTS).` : ""} Click: AI chat about its logs.`);
</script>

<div role="listitem">
  <button type="button" class={["tile", SEV_CLASS[x.state], `st-${x.state}`, { on: selected }]}
          aria-pressed={selected} {title} onclick={() => onpick(x)}>
    <span class="host mono">{x.host}</span>
    <span class="num">{x.silent && !x.kinds ? "—" : nfmt(x.kinds)}</span>
    <span class="sub">{sub}</span>
    {#if unusual}<span class="unusual mono">⚑ {unusual}</span>{/if}
  </button>
</div>

<style>
  .tile {
    width: 100%; height: 100%;
    display: flex; flex-direction: column; align-items: flex-start; gap: 2px; min-height: 92px; padding: 12px 14px;
    cursor: pointer; text-align: left; color: var(--text); border-radius: 10px;
    border: 1px solid color-mix(in srgb, var(--sev-c) 45%, transparent); border-top: 4px solid var(--sev-c);
    background: color-mix(in srgb, var(--sev-c) 10%, var(--card-3));
    transition: background .12s, box-shadow .12s;
  }
  .tile:hover, .tile:focus-visible { background: color-mix(in srgb, var(--sev-c) 20%, var(--card-3)); outline: none; }
  .tile:focus-visible { box-shadow: 0 0 0 2px var(--accent); }
  .tile.on { box-shadow: 0 0 0 2px var(--accent); }
  .st-ok { --sev-c: #4b5563; }
  .st-silent { background: var(--card-3); }
  .host { font-size: 13px; font-weight: 700; color: var(--sev-c); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .st-ok .host { color: var(--text-2); }
  .num { font-size: 26px; font-weight: 700; line-height: 1.1; }
  .sub { font-size: 11.5px; color: var(--text-3); }
  .st-err .sub, .st-warn .sub, .st-silent .sub { color: var(--sev-c); }
  .unusual { margin-top: 2px; font-size: 11px; font-weight: 700; letter-spacing: .06em; color: #fbbf24; }
</style>
