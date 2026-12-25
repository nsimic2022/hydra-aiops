<script>
  // WEB: quick access to the tools that have a web interface
  import Icon from "./Icon.svelte";
  import { app } from "./lib/state.svelte.js";
  import { CARDS } from "./pipeline/nodes.js";
  let s = $derived(app.status);
  let cards = $derived(CARDS.filter((c) => (!c.module || (s?.modules || []).includes(c.module)) && s?.urls?.[c.id]));
  const dot = (st) => (["ok", "warn", "down"].includes(st) ? st : "");
</script>

<div class="cards" id="cards">
  {#each cards as c (c.id)}
    <a class="card" data-id={c.id} href={s.urls[c.id]} target="_blank" rel="noopener noreferrer" title={c.desc} style:--card-c={c.color}>
      <span class="dot {dot(s.services?.[c.id]?.state)}"></span>
      <span class="icon"><Icon name={c.id} /></span>
      <span class="code">{c.code}</span>
      <span class="name">{c.name}</span>
    </a>
  {/each}
</div>
