<script>
  // Backups: status written by backup.sh (no button: the portal has no access to Docker; backups run on the server).
  // On a primary with a standby server: the last copy the standby fetched (standby.sh serve).
  let { b = {}, s = {} } = $props();
  let x = $derived(b || {});
  let sb = $derived(s || {});
  let ok = $derived(x.state === "ok");
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "");
  let rows = $derived([["Last backup", when(x.time)], ["File", x.file || ""],
    ["Size", x.size ? `${(x.size / 1048576).toFixed(1)} MB` : ""], ["Kept / max", x.count !== undefined ? `${x.count} / ${x.keep}` : ""],
    ["Folder (server)", x.dir || ""], ["Nightly (02:17)", x.daily || ""], ["Note", x.message || ""]]);
  let sbRows = $derived([["Standby server", sb.peer || ""], ["Last copy", when(sb.time)],
    ["Size", sb.size ? `${(sb.size / 1048576).toFixed(1)} MB` : ""], ["Every", sb.minutes ? `${sb.minutes} min` : ""],
    ["Note", sb.message || ""]]);
</script>

<section class={["set-card", { off: !x.state }]}>
  <div class="set-head">
    <h2 class="set-title">Backups</h2>
    <span class={["set-chip", { ok }]}>{!x.state ? "NO BACKUP YET" : ok ? "OK" : x.state === "partial" ? "LAST BACKUP PARTIAL" : "LAST BACKUP FAILED"}</span>
  </div>
  <div class="set-body">
    <dl class="set-dl">
      {#each rows as [label, value]}<div class="set-item"><dt>{label}</dt><dd class={value ? "" : "empty"}>{value || "—"}</dd></div>{/each}
    </dl>
    <p class="set-hint">A backup is made automatically before every update and every night. It contains passwords: copy it to a second place regularly.</p>
    {#if sb.peer}
      <div class="set-head" id="standby-copy">
        <h2 class="set-title">Standby server</h2>
        <span class={["set-chip", { ok: !sb.stale }]}>{sb.stale ? "NO CURRENT COPY" : "CURRENT"}</span>
      </div>
      <dl class="set-dl">
        {#each sbRows as [label, value]}<div class="set-item"><dt>{label}</dt><dd class={value ? "" : "empty"}>{value || "—"}</dd></div>{/each}
      </dl>
      <p class="set-hint">The standby keeps Hydra stopped and fetches a copy of this server. When this server is lost: hydra standby promote on the standby.</p>
    {/if}
  </div>
  <div class="set-how"><span>On the server:</span><code>hydra backup · hydra backup verify · hydra restore &lt;file&gt; · hydra standby</code></div>
</section>
