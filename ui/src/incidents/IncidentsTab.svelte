<script>
  // INCIDENTS: open Zabbix problems (from /api/status) or, with ALL · 90 D, the archive search.
  import { app } from "../lib/state.svelte.js";
  import { DEMO, getJSON, postJSON } from "../lib/api.js";
  import { demoArchive } from "../lib/demo.js";
  import { agoTs } from "../lib/format.js";
  import { SEV } from "../lib/incidents.js";
  import IncidentCard from "./IncidentCard.svelte";
  import IncidentTable from "./IncidentTable.svelte";
  import Pager from "../Pager.svelte";
  import ArchiveRow from "./ArchiveRow.svelte";

  let q = $state("");
  let scope = $state("open");
  let pageSize = $state(10);
  let page = $state(0);
  let openIds = $state(new Set());
  let arch = $state({ msg: "", bad: false, rows: [] });
  let searchTimer = null;

  // CARDS (default) or TABLE, remembered in this browser only
  const VIEW_KEY = "hydra.incidents.view";
  let view = $state((() => { try { return localStorage.getItem(VIEW_KEY) === "table" ? "table" : "cards"; } catch (_) { return "cards"; } })());
  function setView(v) {
    view = v;
    try { localStorage.setItem(VIEW_KEY, v); } catch (_) { /* private mode: only for this page */ }
  }

  let s = $derived(app.status);
  let all = $derived(Array.isArray(s?.incidents) ? s.incidents : []);
  let words = $derived(q.trim().toLowerCase().split(/\s+/).filter(Boolean));
  // Every open incident, newest first (the order they came in); a level tile narrows it to one level
  let list = $derived([...all]
    .sort((a, b) => (b.started_ts || 0) - (a.started_ts || 0))
    .filter((x) => !app.sevFilter || x.severity === app.sevFilter)
    .filter((x) => !words.length || words.every((w) => [x.id, x.host, x.host_ip, x.name, x.inv, x.environment].join(" ").toLowerCase().includes(w))));
  // A click on a level tile starts again on page 1 (the page number of the whole list means nothing in one level)
  $effect(() => { app.sevFilter; page = 0; });
  // A click on the INCIDENTS tab: everything again — every level, no search text, the open incidents, page 1
  let seenAll = app.showAll;
  $effect(() => {
    if (app.showAll === seenAll) return;
    seenAll = app.showAll;
    q = ""; page = 0;
    if (scope !== "open") scope = "open";
  });
  let counts = $derived(s?.severity_counts || {});
  let sevOpen = $derived(app.sevFilter ? counts[app.sevFilter] || 0 : 0);
  let pages = $derived(Math.max(1, Math.ceil(list.length / pageSize)));
  let pg = $derived(Math.min(page, pages - 1));
  let shown = $derived(list.slice(pg * pageSize, pg * pageSize + pageSize));
  // Problems Zabbix resolved a short while ago (RESOLVED_SHOW_MINUTES): greyed under the open ones, with the AI report
  let resolved = $derived((Array.isArray(s?.recently_resolved) ? s.recently_resolved : [])
    .filter((x) => !app.sevFilter || x.severity === app.sevFilter)
    .filter((x) => !words.length || words.every((w) => [x.id, x.host, x.ip, x.name].join(" ").toLowerCase().includes(w))));

  function toggle(id) {
    const n = new Set(openIds);
    if (n.has(id)) n.delete(id); else n.add(id);
    openIds = n;
  }

  // ---- search ------------------------------------------------------------------
  function onInput() {
    page = 0;
    clearTimeout(searchTimer);
    if (scope === "all") searchTimer = setTimeout(searchArchive, 450);
  }
  function setScope(sc) {
    scope = sc;
    if (sc === "all") searchArchive();
  }
  async function searchArchive() {
    const term = q.trim();
    if (term.length < 2) {
      arch = { msg: "Type at least 2 characters to search open, resolved and closed incidents of the last 90 days.", bad: false, rows: [] };
      return;
    }
    arch = { msg: "Searching…", bad: false, rows: [] };
    const d = DEMO ? demoArchive(term) : await getJSON(`/api/incidents/search?q=${encodeURIComponent(term)}`);
    if (scope !== "all" || term !== q.trim()) return;
    if (d.error) { arch = { msg: d.error, bad: true, rows: [] }; return; }
    const res = d.results || [];
    arch = { msg: `${res.length}${res.length === 100 ? "+" : ""} incident${res.length === 1 ? "" : "s"} in the last 90 days for “${term}”`, bad: false, rows: res };
  }
  function searchKey(ev) {
    if (ev.key === "Escape") { q = ""; onInput(); }
  }

  // ---- sync with Zabbix (Hydra only READS Zabbix) -----------------------------
  let sync = $state({ busy: false, text: "", bad: false });
  let st = $derived(s?.zabbix_sync);
  let syncTitle = $derived(st && st.at ? `Last sync ${agoTs(st.at)}: ${st.msg || ""}${st.every_min ? ` · auto every ${st.every_min} min` : " · auto off"}`
    : "Read the open problems from Zabbix (read-only) and catch up: missed problems, resolved, closed, acknowledged, suppressed");
  // only a failed sync is shown (red); the button tooltip has the last result
  let syncText = $derived(sync.text || (st && st.at && !st.ok ? `Sync failed: ${st.msg || "?"}` : ""));
  let syncBad = $derived(sync.text ? sync.bad : !!(st && st.at && !st.ok));
  async function doSync() {
    if (sync.busy) return;
    sync = { busy: true, text: "Reading Zabbix…", bad: false };
    let r;
    if (DEMO) { await new Promise((ok) => setTimeout(ok, 800)); r = { ok: true, msg: "Demo: 3 open in Zabbix; added 0, resolved 1, updated 1" }; }
    else r = await postJSON("/api/zabbix/sync", {});
    sync = { busy: false, text: r.ok ? `Synced: ${r.msg}` : `Sync failed: ${r.msg}`, bad: !r.ok };
    setTimeout(() => { if (!sync.busy) sync = { busy: false, text: "", bad: false }; }, 15000);   // then back to "Last sync"
  }
</script>

<div class="inc-body" id="inc-body">
  <div class="inc-tools mono">
    {#if DEMO || s?.zabbix_configured}
      <button type="button" class="mini-btn" id="zbx-sync" title={syncTitle} disabled={sync.busy} onclick={doSync}>⟳ SYNC WITH ZABBIX</button>
    {/if}
    <input type="search" class="search-box" id="inc-q" autocomplete="off" aria-label="Search incidents"
           placeholder={scope === "all" ? "Search 90 days: host, alert, event ID, IP… (min. 2 characters)" : "Search incidents: host, alert, event ID, IP…"}
           bind:value={q} oninput={onInput} onkeydown={searchKey}>
    <div class="seg mono" role="group" aria-label="Which incidents to search">
      <button type="button" class={["seg-btn", { on: scope === "open" }]} id="inc-scope-open" aria-pressed={scope === "open"}
              title="Only the open incidents (instant)" onclick={() => setScope("open")}>OPEN</button>
      <button type="button" class={["seg-btn", { on: scope === "all" }]} id="inc-scope-all" aria-pressed={scope === "all"}
              title="Open, resolved and closed incidents of the last 90 days (archive)" onclick={() => setScope("all")}>ALL · 90 D</button>
    </div>
    {#if app.sevFilter}
      <button type="button" class="seg-btn on" id="inc-sev-chip" title="Show every level again (or click the INCIDENTS tab)"
              onclick={() => (app.sevFilter = null)}>{SEV[app.sevFilter]?.label || app.sevFilter} ONLY ✕</button>
    {/if}
    <div class="seg mono" role="group" aria-label="How the open incidents are shown">
      <button type="button" class={["seg-btn", { on: view === "cards" }]} id="inc-view-cards" aria-pressed={view === "cards"}
              title="One card per incident" onclick={() => setView("cards")}>CARDS</button>
      <button type="button" class={["seg-btn", { on: view === "table" }]} id="inc-view-table" aria-pressed={view === "table"}
              title="A compact table, one row per incident (click a row for the details)" onclick={() => setView("table")}>TABLE</button>
    </div>
    <span class={["sync-info", { bad: syncBad }]} id="zbx-sync-info" aria-live="polite">{syncText}</span>
  </div>
  {#if !DEMO && s?.incidents_error}
    <p class="inc-unseen" role="alert">⚠ Hydra cannot see the incidents right now: {s.incidents_error} The list below may be empty or old — check Zabbix directly.</p>
  {/if}

  <div class="inc-list" id="inc-list" aria-live="polite">
    {#if scope === "all"}
      <p class={["empty-note", { bad: arch.bad }]}>{arch.msg}</p>
      {#each arch.rows as r (r.id)}<ArchiveRow {r} />{/each}
    {:else if view === "table" && shown.length}
      <IncidentTable rows={shown} {openIds} ontoggle={toggle} />
    {:else}
      {#each shown as x (x.id)}
        <IncidentCard {x} open={openIds.has(x.id)} ontoggle={() => toggle(x.id)} />
      {:else}
        {#if words.length}<p class="empty-note">No open incident matches “{q.trim()}”. Try ALL · 90 D for closed ones.</p>
        {:else if app.sevFilter}<p class="empty-note" id="inc-sev-empty">No open {SEV[app.sevFilter]?.label || app.sevFilter} incident now. Click the INCIDENTS tab to see every level.</p>{/if}
      {/each}
    {/if}
  </div>

  {#if scope === "open" && resolved.length}
    <section class="resolved-wrap" aria-label="Resolved in Zabbix recently">
      <h3 class="resolved-head mono" title="Zabbix closed these problems; Hydra stopped any analysis still running. Click one for its AI report. Older ones: ALL · 90 D.">
        ✓ RESOLVED IN ZABBIX · LAST {s?.resolved_minutes || 60} MIN · {resolved.length}
      </h3>
      {#each resolved.slice(0, 30) as r (r.id)}<ArchiveRow {r} />{/each}
      {#if resolved.length > 30}<p class="empty-note">… and {resolved.length - 30} more — ALL · 90 D shows them all.</p>{/if}
    </section>
  {/if}

  {#if scope === "open" && app.sevFilter && !words.length && sevOpen > list.length}
    <p class="empty-note" id="inc-sev-more">{sevOpen} {SEV[app.sevFilter]?.label} open in Zabbix; the newest {list.length} are listed here. Search (host, alert) to find an older one.</p>
  {/if}
  {#if scope === "open"}<Pager bind:page bind:size={pageSize} total={list.length} id="inc-pager" />{/if}
</div>
