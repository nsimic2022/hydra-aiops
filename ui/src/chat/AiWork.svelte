<script>
  // What the AI did, the same everywhere (chat, automatic analysis, re-analysis, archive), in ONE line:
  //   live pill (what it does now) · a short summary and the sources · the steps as small chips in a row
  //   (Hydra's stages, the model thinking, every tool with its time, the answer) · a click on a chip shows
  //   its details (what was asked, the result, the reasoning). Only real events — nothing planned or simulated.
  import CopyButton from "../CopyButton.svelte";
  import { durShort } from "../lib/format.js";
  import { workSources, workItems } from "../lib/aiwork.js";
  let { steps = [], stages = [], live = false, label = "", secs = 0, model = "" } = $props();

  let items = $derived(workItems(steps, stages));
  let tools = $derived(items.filter((s) => s.kind === "tool"));
  let doneN = $derived(tools.filter((s) => s.state !== "run").length);
  let sources = $derived(workSources(steps, stages));
  let summary = $derived(live
    ? `WORKING${tools.length ? ` · ${doneN}/${tools.length} ${tools.length === 1 ? "tool" : "tools"}` : ""}`
    : `WORKED${secs ? ` ${durShort(secs)}` : ""} · ${tools.length} ${tools.length === 1 ? "tool" : "tools"}${model ? ` · ${model}` : ""}`);
  let sel = $state(-1);
  let cur = $derived(sel >= 0 ? items[sel] : null);
  const time = (t) => (!t ? "" : t < 10 ? `${t} s` : durShort(t));
</script>

<div class="aiw">
  {#if live}
    <div class="aiw-pill" role="status" aria-live="polite"><span class="aiw-dot" aria-hidden="true"></span><span>{label || "AI is working…"}</span></div>
  {/if}
  {#if items.length}
    <div class="aiw-row">
      <span class="aiw-sum mono">{summary}</span>
      {#each sources as s}<span class="src-badge src-{s.id}" title={s.title}>{s.label}</span>{/each}
    </div>
    <ol class="aiw-line" aria-label="What Hydra and the AI did, in order">
      {#each items as it, i}
        <li>
          <button type="button" class={["ch", `ch-${it.kind}`, `is-${it.state}`, { sel: sel === i }]} aria-pressed={sel === i}
                  title={it.desc || it.name} onclick={() => (sel = sel === i ? -1 : i)}>
            <span class="ch-ic" aria-hidden="true">{it.icon}</span>
            <span class="ch-name mono">{it.name}</span>
            {#if it.secs}<span class="ch-time mono">{time(it.secs)}</span>{/if}
          </button>
        </li>
      {/each}
    </ol>
    {#if cur}
      <div class="aiw-detail">
        <div class="det-head"><span class="mono">{cur.name}</span>{#if cur.secs}<span class="ch-time mono">{time(cur.secs)}</span>{/if}</div>
        {#if cur.desc}<p class={["det-text", { reason: cur.kind === "thought" }]}>{cur.desc}</p>{/if}
        {#if cur.params}<div class="st-lbl mono">QUERY <CopyButton text={cur.params} /></div><pre>{cur.params}</pre>{/if}
        {#if cur.preview}<div class="st-lbl mono">{cur.state === "bad" ? "ERROR " : "RESULT (truncated) "}<CopyButton text={cur.preview} /></div><pre>{cur.preview}</pre>{/if}
      </div>
    {/if}
  {/if}
</div>
