<script>
  // One Settings card of values from .env (read-only, no passwords) and how to change them.
  let { g } = $props();
</script>

<section class={["set-card", { off: !g.configured }]}>
  <div class="set-head">
    <h2 class="set-title">{g.title}</h2>
    <span class={["set-chip", { ok: g.configured }]}>{g.configured ? "CONFIGURED" : "NOT CONFIGURED"}</span>
  </div>
  <div class="set-body">
    <dl class="set-dl">
      {#each g.items || [] as it}
        <div class="set-item"><dt title={it.key}>{it.label}</dt><dd class={it.value ? "" : "empty"} title={it.value || ""}>{it.value || "— not set"}</dd></div>
      {/each}
    </dl>
  </div>
  <div class="set-how"><span>Change on the server:</span><code>{g.how}</code></div>
</section>
