<script>
  // Inline Markdown parts as text nodes (no HTML from the AI is ever parsed)
  let { parts } = $props();
</script>

{#each parts as p}{#if p.t === "code"}<code class="md-code">{p.v}</code>{:else if p.t === "bold"}<strong>{p.v}</strong>{:else}{p.v}{/if}{/each}
