<script>
  // Zabbix → Hydra: ready media type to import + steps (no script to paste)
  let { w: given } = $props();
  let w = $derived(given || {});
  const STEPS = [
    "Zabbix: Alerts → Media types → Import → choose the file → Update existing on → Import. Then click Test on “Hydra Keep” (keep the defaults) — expect “Media type test successful”.",
    "Administration → Macros: {$ZABBIX.URL} = the Zabbix web address (e.g. https://zabbix.example.lan/zabbix) → Update.",
    "Users → Users → the user who receives alerts (e.g. Admin) → Media → Add: Type “Hydra Keep”, Send to “hydra”, all severities → Add → Update.",
    "Alerts → Actions → Trigger actions → Create action “Hydra AI triage”. Conditions: Trigger severity is greater than or equals Warning (Hydra shows Warning and up; the AI analyses High and Disaster by itself). For a first test add Host equals <one test host>, then remove it.",
    "Operations: Send to users → that user, Send only to → Hydra Keep. Recovery operations and Update operations: Notify all involved. → Add.",
    "Check on the Hydra server: hydra test links. Later, widen the action from one host to more host groups.",
  ];
</script>

<section class="set-card">
  <div class="set-head">
    <h2 class="set-title">Zabbix → Hydra alerts</h2>
    <span class={["set-chip", { ok: w.admin }]}>{w.admin ? "WEBHOOK" : "ADMINS ONLY"}</span>
  </div>
  <div class="set-body">
    <div class="wh-url"><span class="wh-lbl">Webhook URL</span><code>{w.url || "—"}</code></div>
    {#if w.admin && w.key_set && w.script}
      <a class="wh-dl" href="/downloads/zabbix-hydra-keep.yaml" download="zabbix_mediatype_hydra_keep.yaml">⬇ DOWNLOAD MEDIA TYPE FOR ZABBIX</a>
      <p class="set-hint">The file already contains this Hydra's URL and API key — nothing to type in Zabbix. Delete the file after the import.</p>
    {:else if !w.admin}
      <p class="set-hint">Only administrators can download the file (it contains the API key).</p>
    {:else}
      <p class="set-hint">Not ready: the webhook key or script is missing on the server (hydra update).</p>
    {/if}
    <ol class="wh-steps">{#each STEPS as t}<li>{t}</li>{/each}</ol>
  </div>
  <div class="set-how"><span>Off at any time in Zabbix:</span><code>Alerts → Actions → Hydra AI triage → Disable</code></div>
</section>
