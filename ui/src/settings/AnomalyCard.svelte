<script>
  // Unusual logs (Drain3): how sensitive the check is, words to skip, check now, and a try on one machine
  import { tick } from "svelte";
  import { DEMO, getJSON, postJSON } from "../lib/api.js";
  import { durEn, fmt, fmtLocal } from "../lib/format.js";
  import { app } from "../lib/state.svelte.js";
  import { demoAnomaly, demoPreview } from "./demo.js";
  import ConfirmButton from "../ConfirmButton.svelte";

  const SEVS = [[2, "crit and worse"], [3, "err and worse"], [4, "warning and worse"], [5, "notice and worse"]];
  let view = $state(null);
  let f = $state(null);           // the form (a copy of the settings)
  let word = $state("");
  let note = $state({ text: "", ok: true });
  let pv = $state({ host: "", sim: 0.5, busy: false, out: null });
  let cardEl = $state(null);

  async function refresh() {
    view = DEMO ? demoAnomaly() : await getJSON("/api/settings/anomaly");
    if (view && !view.error) {
      f = JSON.parse(JSON.stringify(view.settings));
      pv.sim = f.sim_th;
      if (!pv.host && view.hosts?.length) pv.host = view.hosts[0].host;
    }
  }
  refresh();
  // opened from the PIPELINE map (block Drain3 → Settings)
  $effect(() => {
    if (app.focus === "anomaly" && cardEl) { app.focus = ""; tick().then(() => cardEl.scrollIntoView({ behavior: "smooth", block: "start" })); }
  });

  const say = (text, ok) => (note = { text: text || "", ok });
  let dirty = $derived(!!f && !!view?.settings && JSON.stringify(f) !== JSON.stringify(view.settings));
  const isDefault = (k) => !view || JSON.stringify(f?.[k]) === JSON.stringify(view.defaults[k]);

  async function post(body) {
    if (DEMO) return { ok: true, msg: "Demo: nothing is changed." };
    return postJSON("/api/settings/anomaly", body);
  }
  async function save() {
    const r = await post({ action: "save", values: f });
    say(r.msg, r.ok);
    if (r.ok) refresh();
  }
  async function reset() {
    const r = await post({ action: "reset" });
    say(r.msg, r.ok);
    if (r.ok) refresh();
  }
  async function runNow() {
    const r = await post({ action: "run" });
    say(r.msg, r.ok);
    setTimeout(refresh, 4000);
  }
  function addWord(ev) {
    ev.preventDefault();
    for (const w of word.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean)) if (!f.ignore.includes(w)) f.ignore.push(w);
    word = "";
  }
  async function preview() {
    if (!pv.host) return;
    pv.busy = true;
    pv.out = DEMO ? demoPreview(pv.host, pv.sim) : await postJSON("/api/settings/anomaly", { action: "preview", host: pv.host, sim_th: pv.sim });
    pv.busy = false;
  }
  let sum = $derived(view?.summary);
  let chip = $derived(!view ? "…" : view.error ? "UNAVAILABLE" : !view.settings.on ? "OFF"
    : sum?.error ? "ERROR" : `${sum?.findings ?? 0} UNUSUAL NOW`);
</script>

<section class="set-card users-card anomaly-card" id="anomaly" bind:this={cardEl}>
  <div class="set-head">
    <h2 class="set-title">Unusual logs (Drain3)</h2>
    <span class={["set-chip", { ok: view && !view.error && view.settings.on && !sum?.error }]}>{chip}</span>
  </div>
  <div class="set-body">
    {#if view?.error}
      <p class="set-hint bad">{view.error}</p>
    {:else if view && f}
      <p class="set-hint">Every device is compared with its own last days. A <b>new kind of record</b>, a <b>surge</b> or a regular
        record that <b>stopped</b> becomes a Log Pattern Alert in INCIDENTS. Drain3 merges records that differ only in a word
        (another disk, port or user). Changes work from the next check — no update needed.</p>
      <p class="set-hint mono">
        {#if sum?.error}<span class="bad">Last check failed: {sum.error}</span>
        {:else if sum?.at}Last check {durEn(sum.at)} ago ({sum.ms} ms): {fmt(sum.stats?.hosts ?? 0)} devices, {sum.findings} unusual,
          {fmt(sum.stats?.variants ?? 0)} only variants of known records.
        {:else}No check yet.{/if}
      </p>

      <div class="an-grid">
        <label class="an-field an-wide"><span class="sk-label">Check</span>
          <button type="button" class={["act-btn sk-toggle", { on: f.on }]} aria-pressed={f.on} onclick={() => (f.on = !f.on)}>{f.on ? "● On" : "○ Off"}</button>
          {#if !isDefault("on")}<span class="an-def">default: {view.defaults.on ? "on" : "off"}</span>{/if}
        </label>
        <label class="an-field"><span class="sk-label">Compare with the last (days)</span>
          <input type="number" min="2" max="28" bind:value={f.days}>
          {#if !isDefault("days")}<span class="an-def">default {view.defaults.days}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">Check every (minutes)</span>
          <input type="number" min="2" max="120" bind:value={f.every_min}>
          {#if !isDefault("every_min")}<span class="an-def">default {view.defaults.every_min}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">New kind of record: report</span>
          <select bind:value={f.new_sev}>{#each SEVS as [v, l]}<option value={v}>{l}</option>{/each}</select>
          {#if !isDefault("new_sev")}<span class="an-def">default {SEVS.find((x) => x[0] === view.defaults.new_sev)?.[1]}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">Surge: at least × usual</span>
          <input type="number" min="2" max="1000" step="0.5" bind:value={f.surge_ratio}>
          {#if !isDefault("surge_ratio")}<span class="an-def">default {view.defaults.surge_ratio}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">Surge: at least lines (1–2 h)</span>
          <input type="number" min="1" bind:value={f.surge_min}>
          {#if !isDefault("surge_min")}<span class="an-def">default {view.defaults.surge_min}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">Stopped: came in at least (hours)</span>
          <input type="number" min="6" max="672" bind:value={f.stop_hours}>
          {#if !isDefault("stop_hours")}<span class="an-def">default {view.defaults.stop_hours}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">Stopped: at least per hour</span>
          <input type="number" min="1" step="0.5" bind:value={f.stop_min}>
          {#if !isDefault("stop_min")}<span class="an-def">default {view.defaults.stop_min}</span>{/if}</label>
        <label class="an-field"><span class="sk-label">At most per device / in total</span>
          <span class="an-pair"><input type="number" min="1" max="50" aria-label="At most per device" bind:value={f.max_per_host}>
            <input type="number" min="1" max="500" aria-label="At most in total" bind:value={f.max_total}></span></label>
        <label class="an-field an-wide"><span class="sk-label">Drain3: how alike records must be to count as one (0.2 = merge a lot · 0.95 = almost never)</span>
          <span class="an-pair"><input type="range" min="0.2" max="0.95" step="0.05" bind:value={f.sim_th}><b class="mono">{Number(f.sim_th).toFixed(2)}</b></span>
          {#if !isDefault("sim_th")}<span class="an-def">default {view.defaults.sim_th}</span>{/if}</label>
      </div>

      <div class="an-ignore">
        <span class="sk-label">Never report records containing</span>
        <div class="an-chips">
          {#each f.ignore as w, i (w)}
            <span class="an-chip mono">{w}<button type="button" aria-label="Remove {w}" onclick={() => f.ignore.splice(i, 1)}>×</button></span>
          {:else}<span class="set-hint">— nothing</span>{/each}
        </div>
        <form class="user-add" onsubmit={addWord}>
          <input placeholder="a word or text, e.g. CRON, session opened (comma = several)" aria-label="Word to ignore" bind:value={word}>
          <button type="submit" class="act-btn" disabled={!word.trim()}>+ Add</button>
        </form>
      </div>

      <div class="sk-bar">
        <button type="button" class="act-btn primary" disabled={!dirty} onclick={save}>✓ Save</button>
        <button type="button" class="act-btn" title="Run the check now instead of waiting" onclick={runNow}>⟳ Check now</button>
        {#if view.custom.length}
          <ConfirmButton label="Back to defaults" confirm="Confirm: back to .env defaults?" title="Forget the values saved here; use the .env values"
                         onconfirm={reset} />
        {/if}
        {#if dirty}<span class="set-hint warn">Not saved yet</span>{/if}
      </div>
      <p class={["set-hint", { bad: !note.ok }]} aria-live="polite">{note.text}</p>
      {#if view.updated_by}
        <p class="set-hint">Changed in the portal: {view.custom.join(", ") || "nothing (defaults)"} · last by {view.updated_by}, {fmtLocal(view.updated_at)}</p>
      {/if}

      <fieldset class="sk-rules an-try">
        <legend>Try Drain3 on a machine (its records of the last 24 h; nothing is saved)</legend>
        <div class="an-pair">
          <select aria-label="Machine" bind:value={pv.host}>
            {#each view.hosts as h (h.host)}<option value={h.host}>{h.host} · {fmt(h.lines)} lines</option>
            {:else}<option value="">no machines with logs in the last 24 h</option>{/each}
          </select>
          <input type="range" min="0.2" max="0.95" step="0.05" aria-label="Drain3 similarity for the try" bind:value={pv.sim}>
          <b class="mono">{Number(pv.sim).toFixed(2)}</b>
          <button type="button" class="act-btn" disabled={!pv.host || pv.busy} onclick={preview}>{pv.busy ? "…" : "▶ Try"}</button>
        </div>
        {#if pv.out}
          {#if !pv.out.ok}<p class="set-hint bad">{pv.out.msg}</p>{:else}
            <p class="set-hint">{pv.out.host}: {fmt(pv.out.records)} kinds of records → <b>{fmt(pv.out.templates)} templates</b> at {Number(pv.out.sim_th).toFixed(2)}
              {#if pv.out.records}({Math.round((1 - pv.out.templates / pv.out.records) * 100)} % merged){/if}. Templates with the most variants first;
              <code>&lt;*&gt;</code> = the word that differs.</p>
            <table class="users-tbl an-tbl">
              <tbody>
                <tr><th>Template</th><th>Variants</th><th>Lines</th><th>Level</th></tr>
                {#each pv.out.items as it}
                  <tr title={it.examples.join("\n")}><td class="mono">{it.template}</td><td>{it.variants}</td><td>{fmt(it.n)}</td><td>{it.severity_name}</td></tr>
                {/each}
              </tbody>
            </table>
            {#if pv.sim !== f.sim_th}
              <button type="button" class="act-btn" onclick={() => (f.sim_th = pv.sim)}>Use {Number(pv.sim).toFixed(2)} for the check (then Save)</button>
            {/if}
          {/if}
        {/if}
      </fieldset>
    {/if}
  </div>
  <div class="set-how"><span>Defaults in .env:</span><code>LOG_ANOMALY, LOG_ANOMALY_DAYS, LOG_ANOMALY_SURGE_RATIO, LOG_ANOMALY_IGNORE, LOG_ANOMALY_DRAIN_SIMILARITY …</code></div>
</section>

<style>
  .an-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px 16px; margin: 12px 0; }
  .an-field { display: flex; flex-direction: column; gap: 5px; }
  .an-wide { grid-column: 1 / -1; }
  .an-field input[type="number"], .an-field select, .an-try select { padding: 6px 9px; border-radius: 8px; border: 1px solid var(--line-d);
    background: var(--card-3); color: var(--text); font: 13.5px var(--sans); max-width: 260px; }
  .an-pair { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .an-pair input[type="number"] { width: 90px; }
  .an-pair input[type="range"] { flex: 0 1 260px; accent-color: var(--accent); }
  .an-def { font-size: 11.5px; color: #fbbf24; }
  .an-ignore { margin: 6px 0 12px; display: flex; flex-direction: column; gap: 8px; }
  .an-chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .an-chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 4px 3px 10px; border-radius: 999px;
    border: 1px solid var(--line-d); font-size: 12.5px; }
  .an-chip button { border: 0; background: transparent; color: var(--text-3); cursor: pointer; font-size: 15px; line-height: 1; padding: 0 4px; }
  .an-chip button:hover { color: var(--text); }
  .an-field :global(.sk-toggle) { align-self: flex-start; min-width: 90px; }
  .an-try { display: block; margin-top: 14px; }
  .an-try > :global(* + *) { margin-top: 10px; }
  .an-tbl td.mono { font-size: 12.5px; word-break: break-word; }
</style>
