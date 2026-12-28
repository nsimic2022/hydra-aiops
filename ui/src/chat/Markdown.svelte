<script>
  // Draws an AI answer from lib/markdown.js blocks (headings, lists, tables, code) as text nodes — no HTML.
  import { parse } from "../lib/markdown.js";
  import Inline from "./Inline.svelte";
  import CopyButton from "../CopyButton.svelte";
  let { text } = $props();
  let blocks = $derived(parse(text));
</script>

<div class="md">
  {#each blocks as b}
    {#if b.t === "pre"}
      <div class="md-pre"><CopyButton text={b.code} /><pre>{b.code}</pre></div>
    {:else if b.t === "h"}
      <div class="md-h md-h{b.level}"><Inline parts={b.parts} /></div>
    {:else if b.t === "table"}
      <div class="md-table-wrap">
        <table class="md-table">
          <tbody>
            <tr>{#each b.head as c}<th><Inline parts={c} /></th>{/each}</tr>
            {#each b.rows as r}<tr>{#each r as c}<td><Inline parts={c} /></td>{/each}</tr>{/each}
          </tbody>
        </table>
      </div>
    {:else if b.t === "list"}
      {#if b.ordered}
        <ol class="md-list">{#each b.items as it}<li><Inline parts={it} /></li>{/each}</ol>
      {:else}
        <ul class="md-list">{#each b.items as it}<li><Inline parts={it} /></li>{/each}</ul>
      {/if}
    {:else}
      <p class="md-p">{#each b.lines as ln, i}{#if i}<br>{/if}<Inline parts={ln} />{/each}</p>
    {/if}
  {/each}
</div>
