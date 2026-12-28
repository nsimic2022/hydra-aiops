<script module>
  const saved = new Map();   // the rating survives closing the card (one map for the whole page)
</script>

<script>
  // Rate the accuracy of an analysis (1–5): hover highlights, click saves
  import { untrack } from "svelte";
  import { DEMO, postJSON } from "../lib/api.js";
  let { id, meta = {} } = $props();
  const TITLES = ["", "Wrong", "Mostly wrong", "Partly correct", "Mostly correct", "Correct"];
  let d = $state(untrack(() => saved.get(id)) || { v: 0, msg: "", note: "", noteMsg: "" });   // one row per analysis
  let hover = $state(0);
  let lit = $derived(hover || d.v);
  async function rate(i) {
    d.v = i;
    const show = (t) => { d.msg = t; saved.set(id, { ...d }); };
    if (DEMO) { show(`Saved ${i}/5 (demo).`); return; }
    show(`Saving ${i}/5…`);
    const r = await postJSON("/api/rating", { id, rating: i, host: meta.host || "", name: meta.name || "", comment: d.note || "" });
    show(r.ok ? `Saved ${i}/5 ✓` : `Not saved: ${r.msg}`);
  }
  // The note goes with the rating: Hydra shows it (and gives it to the AI) next time the same kind of alert comes
  async function saveNote(ev) {
    ev.preventDefault();
    if (!d.v) return;
    const keep = () => saved.set(id, { ...d });
    if (DEMO) { d.noteMsg = "Note saved (demo)."; keep(); return; }
    d.noteMsg = "Saving…";
    const r = await postJSON("/api/rating", { id, rating: d.v, host: meta.host || "", name: meta.name || "", comment: d.note.trim() });
    d.noteMsg = r.ok ? "Note saved ✓ — used for the next alert of this kind" : `Not saved: ${r.msg}`;
    keep();
  }
</script>

<div class="stars">
  <span class="stars-k">Rate accuracy:</span>
  <div class="stars-row" role="radiogroup" aria-label="Rate the accuracy of this analysis" tabindex="-1" onmouseleave={() => (hover = 0)}>
    {#each [1, 2, 3, 4, 5] as i}
      <button type="button" role="radio" class={["star", { lit: i <= lit }]} title={TITLES[i]} aria-label="{i} / 5 — {TITLES[i]}"
              aria-checked={d.v === i} onmouseenter={() => (hover = i)} onfocus={() => (hover = i)} onblur={() => (hover = 0)}
              onclick={() => rate(i)}>★</button>
    {/each}
  </div>
  <span class="stars-msg">{d.msg}</span>
  {#if d.v}
    <form class="note" onsubmit={saveNote}>
      <input maxlength="2000" aria-label="What was really wrong, or what fixed it"
             placeholder={d.v <= 2 ? "What was really wrong? (helps the AI next time)" : "What fixed it? (optional — helps the AI next time)"}
             bind:value={d.note}>
      <button type="submit" class="act-btn" disabled={!d.note.trim()}>Save note</button>
      <span class="stars-msg">{d.noteMsg}</span>
    </form>
  {/if}
</div>

<style>
  .stars { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin-top: 12px; padding-top: 10px;
    border-top: 1px solid var(--line-2); white-space: normal; }
  .stars-k { font-size: 12.5px; color: var(--text-3); }
  .stars-row { display: inline-flex; gap: 2px; }
  .star { padding: 0 2px; border: 0; background: transparent; cursor: pointer; font-size: 22px; line-height: 1; color: var(--line-d);
    transition: color .1s, transform .1s; }
  .star.lit { color: #fbbf24; }
  .star:hover, .star:focus-visible { transform: scale(1.15); outline: none; }
  .stars-msg { font-size: 12.5px; color: var(--text-2); }
  .note { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; flex-basis: 100%; margin-top: 8px; }
  .note input { flex: 1 1 320px; min-width: 220px; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--line-d);
    background: var(--card-3); color: var(--text); font: 13.5px var(--sans); }
  .note input:focus { outline: none; border-color: var(--accent); }
</style>
