<script>
  // Investigation steps: tool → ✓/✗ → a click opens the exact query and the (shortened) result
  import CopyButton from "../CopyButton.svelte";
  let { steps, open = $bindable(true) } = $props();
  let tools = $derived(steps.filter((s) => s.kind === "tool"));
  let doneN = $derived(tools.filter((s) => s.done).length);
  const bad = (s) => s.status === "error" || s.status === "failed";
</script>

<details class="steps" bind:open>
  <summary class="mono">INVESTIGATION STEPS{#if tools.length}{" · "}{doneN}/{tools.length} {tools.length === 1 ? "tool" : "tools"}{/if}</summary>
  <div class="step-list">
    {#each steps as s}
      {#if s.kind === "tool"}
        <div class={["step", !s.done ? "run" : bad(s) ? "bad" : "ok"]}>
          <div class="step-head">
            <span class="st-ic">{!s.done ? "…" : bad(s) ? "✗" : s.status === "no_data" ? "○" : "✓"}</span>
            <span class="st-name mono">{s.tool}</span>
            {#if s.description}<span class="st-desc">{s.description}</span>{/if}
            {#if s.status === "no_data"}<span class="st-desc dim">(no data)</span>{/if}
          </div>
          {#if s.params || s.preview}
            <details class="st-more">
              <summary class="mono">QUERY &amp; RESULT</summary>
              {#if s.params}<div class="st-lbl mono">QUERY <CopyButton text={s.params} /></div><pre>{s.params}</pre>{/if}
              {#if s.preview}<div class="st-lbl mono">{bad(s) ? "ERROR " : "RESULT (truncated) "}<CopyButton text={s.preview} /></div><pre>{s.preview}</pre>{/if}
            </details>
          {/if}
        </div>
      {:else}
        <div class="step st-{s.kind}">{s.text}</div>
      {/if}
    {/each}
  </div>
</details>
