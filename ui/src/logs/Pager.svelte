<script>
  // Page arrows under the LOGS table (page n of m, how many machines).
  let { page = $bindable(0), pages = 1, total = 0 } = $props();
</script>

{#if pages > 1}
  <nav class="pager mono" aria-label="Pages">
    <button type="button" class="mini-btn" disabled={page === 0} onclick={() => (page -= 1)}>‹ Prev</button>
    <span>Page {page + 1} / {pages} · {total} machines</span>
    <button type="button" class="mini-btn" disabled={page >= pages - 1} onclick={() => (page += 1)}>Next ›</button>
  </nav>
{/if}

<style>
  .pager { display: flex; justify-content: space-between; align-items: center; margin: 4px 0 0; font-size: 12px; color: var(--text-3); }
</style>
