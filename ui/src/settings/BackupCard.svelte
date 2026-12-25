<script>
  // Backups: status written by backup.sh (no button: the portal has no access to Docker; backups run on the server)
  let { b = {} } = $props();
  let x = $derived(b || {});
  let ok = $derived(x.state === "ok");
  let rows = $derived([["Last backup", x.time ? new Date(x.time * 1000).toLocaleString() : ""], ["File", x.file || ""],
    ["Size", x.size ? `${(x.size / 1048576).toFixed(1)} MB` : ""], ["Kept / max", x.count !== undefined ? `${x.count} / ${x.keep}` : ""],
    ["Folder (server)", x.dir || ""], ["Nightly (02:17)", x.daily || ""], ["Note", x.message || ""]]);
</script>

<section class={["set-card", { off: !x.state }]}>
  <div class="set-head">
    <h2 class="set-title">Backups</h2>
    <span class={["set-chip", { ok }]}>{!x.state ? "NO BACKUP YET" : ok ? "OK" : "LAST BACKUP FAILED"}</span>
  </div>
  <div class="set-body">
    <dl class="set-dl">
      {#each rows as [label, value]}<div class="set-item"><dt>{label}</dt><dd class={value ? "" : "empty"}>{value || "—"}</dd></div>{/each}
    </dl>
    <p class="set-hint">A backup is made automatically before every update and every night. It contains passwords: copy it to a second place regularly.</p>
  </div>
  <div class="set-how"><span>On the server:</span><code>hydra backup · hydra backup list · hydra restore &lt;file&gt;</code></div>
</section>
