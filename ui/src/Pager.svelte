<script>
  // The page bar under INCIDENTS and LOGS (the same in both): per page 10 · 20 · 50, "1–10 of 37", ‹ Prev / Next ›.
  let { page = $bindable(0), size = $bindable(10), total = 0, id = undefined, what = "" } = $props();
  let pages = $derived(Math.max(1, Math.ceil(total / size)));
  let pg = $derived(Math.min(page, pages - 1));
</script>

<div class="inc-pager mono" {id}>
  {#if total}
    <div class="pg-sizes">
      <span>Per page:</span>
      {#each [10, 20, 50] as n}
        <button type="button" class={["pg-btn", { on: n === size }]} aria-pressed={n === size}
                onclick={() => { size = n; page = 0; }}>{n}</button>
      {/each}
    </div>
    <span class="pg-info">{pg * size + 1}–{Math.min(total, (pg + 1) * size)} of {total}{what ? ` ${what}` : ""}</span>
    <div class="pg-nav">
      <button type="button" class="pg-btn" disabled={pg === 0} onclick={() => (page = pg - 1)}>‹ Prev</button>
      <span class="pg-info">Page {pg + 1} / {pages}</span>
      <button type="button" class="pg-btn" disabled={pg >= pages - 1} onclick={() => (page = pg + 1)}>Next ›</button>
    </div>
  {/if}
</div>
