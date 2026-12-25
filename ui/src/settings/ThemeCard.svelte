<script>
  // Theme: look of the portal (this browser only; theme.js in <head> applies it before the page is drawn)
  const HT = window.HydraTheme;
  let cur = $state(HT ? HT.load() : null);
  let custom = $state((HT && HT.load().custom) || { bg: "#13161d", text: "#e5e8ef", accent: "#a78bfa" });
  function pick(changes) {
    const t = Object.assign(HT.load(), changes);
    HT.save(t); HT.apply(t);
    cur = t;
  }
  const SIZES = [["s", "S"], ["m", "M"], ["l", "L"], ["xl", "XL"]];
</script>

{#if !HT}
  <section class="set-card off">
    <div class="set-head"><h2 class="set-title">Theme</h2><span class="set-chip">UNAVAILABLE</span></div>
    <div class="set-body"><p class="set-hint">Theme files are not loaded yet. Restart the portal on the server: hydra restart portal (then Ctrl+F5).</p></div>
    <div class="set-how"></div>
  </section>
{:else}
  <section class="set-card">
    <div class="set-head"><h2 class="set-title">Theme</h2><span class="set-chip ok">THIS BROWSER</span></div>
    <div class="set-body">
      <div class="theme-list">
        {#each HT.THEMES as th (th.id)}
          <button type="button" class={["theme-opt", { on: cur.id === th.id }]} onclick={() => pick({ id: th.id })}>
            <span class="theme-prev">{#each th.sw as c}<span style:background={c}></span>{/each}</span>
            <span class="tn">{th.name}</span><span class="td">{th.desc}</span>
          </button>
        {/each}
        <button type="button" class={["theme-opt", { on: cur.id === "custom" }]} onclick={() => pick({ id: "custom", custom: { ...custom } })}>
          <span class="theme-prev"><span style:background={custom.bg}></span><span style:background={custom.text}></span><span style:background={custom.accent}></span></span>
          <span class="tn">Custom</span><span class="td">your own colors (below)</span>
        </button>
      </div>
      <div class="theme-custom">
        {#each [["bg", "Background"], ["text", "Text"], ["accent", "Accent"]] as [k, label]}
          <label>{label}<input type="color" bind:value={custom[k]} oninput={() => pick({ id: "custom", custom: { ...custom } })}></label>
        {/each}
        <label>Text size
          <span class="size-btns">
            {#each SIZES as [k, l]}<button type="button" class={["pg-btn", { on: (cur.size || "m") === k }]} onclick={() => pick({ size: k })}>{l}</button>{/each}
          </span>
        </label>
        <button type="button" class="pg-btn" title="Hydra theme, size M" onclick={() => pick({ id: "hydra", size: "m" })}>Reset</button>
      </div>
    </div>
    <div class="set-how"><span>Saved in this browser only. Severity colors always stay Zabbix colors.</span></div>
  </section>
{/if}
