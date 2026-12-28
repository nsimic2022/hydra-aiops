<script>
  // Inventory (super admins): RVTools export or device lists → ClickHouse → context for every AI question
  import { DEMO, getJSON, act } from "../lib/api.js";
  import { fmtLocal } from "../lib/format.js";
  import { demoInventory } from "./demo.js";
  import ConfirmButton from "../ConfirmButton.svelte";

  let d = $state(null);
  let note = $state({ text: "", ok: true });
  let fileEl = $state(null);
  async function refresh() { d = DEMO ? demoInventory() : await getJSON("/api/inventory"); }
  refresh();
  const say = (text, ok) => (note = { text, ok });

  async function upload() {
    const file = fileEl?.files?.[0];
    if (!file) { say("Choose a file first.", false); return; }
    if (DEMO) { say(`Demo: ${file.name} would be imported.`, true); return; }
    say(`Importing ${file.name} (${Math.round(file.size / 1024)} KB)… a big RVTools file can take a minute.`, true);
    try {
      const r = await fetch("/api/inventory/upload", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(file.name) }, body: file });
      const x = await r.json().catch(() => ({}));
      say((x.msg || x.error || `HTTP ${r.status}`) + ((x.warnings || []).length ? ` Note: ${x.warnings.join("; ")}.` : ""), r.ok);
      if (r.ok) refresh();
    } catch (err) { say("the portal does not answer", false); }
  }
  async function remove(scope) {
    const r = DEMO ? { ok: true, msg: "Demo: nothing is changed." } : await act("/api/inventory/remove", { scope });
    say(r.msg, r.ok);
    if (r.ok) refresh();
  }
  let imps = $derived(d?.imports || []);
  let stale = $derived(imps.filter((i) => i.age_days > d.max_age_days));
  let c = $derived(d?.counts || {});
  let sum = $derived([[c.vm, "VMs"], [c.esxi, "ESXi hosts"], [c.datastore, "datastores"], [c.device, "devices"]]
    .filter(([n]) => n).map(([n, l]) => `${n} ${l}`).join(" · "));
  let chip = $derived(!d ? "…" : d.error && !d.imports ? "UNAVAILABLE" : !imps.length ? "NOT IMPORTED" : stale.length ? "OUTDATED" : `${d.total} RECORDS`);
  const fmtAge = (n) => (n === 0 ? "today" : `${n} d ago`);
</script>

<section class="set-card users-card inv-card" id="inventory">
  <div class="set-head">
    <h2 class="set-title">Inventory</h2>
    <span class={["set-chip", { ok: imps.length && !stale.length }]}>{chip}</span>
  </div>
  <div class="set-body">
    {#if d}
      <p class="set-hint">{imps.length
        ? `Current inventory: ${sum}. Before every AI question Hydra adds where the host lives and which neighbours also have an open alert.`
        : "No inventory yet. Upload an RVTools export (vCenter) or a list of devices (Excel or CSV). The AI then knows where each host lives."}</p>
      {#if d.error}<p class="set-hint bad">{d.error}</p>{/if}
      {#if imps.length}
        <table class="users-tbl">
          <tbody>
            <tr>{#each ["Scope", "File", "Records", "Imported", ""] as h}<th>{#if h}{h}{:else}<span class="sr-only">Actions</span>{/if}</th>{/each}</tr>
            {#each imps as i (i.scope)}
              <tr class={i.age_days > d.max_age_days ? "stale" : ""}>
                <td class="mono">{i.scope}</td><td>{i.filename || "—"}</td><td>{i.records}</td>
                <td title={fmtLocal(i.ts)}>{fmtAge(i.age_days)} · {i.imported_by}{#if i.age_days > d.max_age_days}<span class="stale-tag"> OUTDATED</span>{/if}</td>
                <td class="acts"><ConfirmButton label="Remove" confirm="Confirm remove?" title="Remove this scope from the current inventory (history is kept; second click confirms)"
                                                onconfirm={() => remove(i.scope)} /></td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
      <div class="user-add inv-up">
        <input type="file" accept=".xlsx,.xlsm,.csv,.txt" aria-label="Inventory file (.xlsx or .csv)" bind:this={fileEl}>
        <button type="button" class="act-btn" onclick={upload}>⇪ Upload and import</button>
        <a class="act-btn" href={DEMO ? "#" : "/api/inventory/template.csv"}>⇩ Device list template (CSV)</a>
      </div>
      <p class="set-hint">RVTools .xlsx is recognised by itself (sheets vInfo, vHost, vDatastore, vNetwork, vSnapshot, vTools).
        Any other Excel/CSV is a device list: first row = column names (name, ip, role, site, rack, vendor, model, serial, os, notes).
        Uploading a file with the same name (or the same vCenter) replaces the old one. Max {d.max_upload_mb || 80} MB.
        Upload a fresh export at least every {d.max_age_days} days.</p>
      <p class={["set-hint", { bad: !note.ok }]} aria-live="polite">{note.text}</p>
    {/if}
  </div>
  <div class="set-how"><span>RVTools:</span><code>File → Export all to xlsx, then upload the file here</code></div>
</section>
