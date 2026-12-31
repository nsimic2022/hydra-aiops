<script>
  // LOGS tab: TABLE (default) or CARDS, one entry per machine — what is suspicious, when, how many. Only suspicious
  // machines by default; a tile in the top row (NEW KIND … OK) shows only that state. A click opens the details under the
  // entry: Hydra's own count first, then a chat to investigate that machine's logs.
  import { onMount, tick } from "svelte";
  import Pager from "../Pager.svelte";
  import Chat from "../chat/Chat.svelte";
  import { ChatModel } from "../lib/chat.svelte.js";
  import { DEMO, getJSON, store } from "../lib/api.js";
  import { app } from "../lib/state.svelte.js";
  import { nfmt, LOG_SEV } from "../lib/format.js";
  import { logRows, isSuspicious, clock, LOG_TILES } from "../lib/logrows.js";
  import { demoHosts, demoHost } from "../lib/demo.js";

  let { visible = false } = $props();
  const chats = new Map();

  let hosts = $derived(app.logHosts);
  // TABLE (default) or CARDS, remembered in this browser only
  const VIEW_KEY = "hydra.logs.view";
  let view = $state(store.get(VIEW_KEY, "table") === "cards" ? "cards" : "table");
  function setView(v) { view = v; store.set(VIEW_KEY, v); }
  let q = $state("");
  let sort = $state("prio");
  let only = $state("all");
  let page = $state(0);
  let pageSize = $state(10);
  let sel = $state("");
  let error = $state("");
  let loaded = $state(false);
  let chat = $state(null);
  let chatMsg = $state("");

  let tile = $derived(LOG_TILES.find((t) => t.k === app.logTile) || null);
  let rows = $derived(logRows(hosts, { q, only: tile ? tile.k : only, sort }));
  let nSusp = $derived(hosts.filter(isSuspicious).length);
  let pages = $derived(Math.max(1, Math.ceil(rows.length / pageSize)));
  let shown = $derived(rows.slice(Math.min(page, pages - 1) * pageSize, (Math.min(page, pages - 1) + 1) * pageSize));
  function setOnly(v) { only = v; app.logTile = null; }
  // A click on the LOGS tab: every machine again (ALL, no tile, no search text, page 1)
  let seenAll = app.showAll;
  $effect(() => {
    if (app.showAll === seenAll) return;
    seenAll = app.showAll;
    only = "all"; q = ""; page = 0;
  });
  let emptyText = $derived(hosts.length === 0
    ? "No machine has sent logs in the last 24 h. Devices send syslog to Hydra on port 514 (docs: Sending logs from devices)."
    : q ? `No machine matches “${q}”.` : tile ? `No machine is ${tile.label} now.` : "Nothing suspicious in the last hour. ALL shows every machine.");

  async function load() {
    const d = DEMO ? demoHosts() : await getJSON("/api/logs/hosts");
    if (d.error) { error = d.error; return; }
    error = "";
    app.logHosts = d.hosts || [];
    loaded = true;
  }

  function summaryText(d) {
    if (!d.lines) return `**${d.host}**: no logs in the last 24 h.`;
    const head = `**${d.host}**, last ${d.window}: **${nfmt(d.kinds)}** kinds of records, **${nfmt(d.lines)}** lines` +
      `${d.err ? `, **${d.err}** errors` : ""}${d.warn ? `, **${d.warn}** warnings` : ""}.`;
    const rows = (d.top || []).slice(0, 6).map((r) => `- ${LOG_SEV[r.severity] || r.severity} ×${nfmt(r.n)} — \`${r.record.slice(0, 140)}\`` +
      (r.variants > 1 ? ` (${r.variants} variants)` : ""));
    const KIND = { new: "new kind of record", surge: "surge", stop: "stopped" };
    const odd = (d.unusual || []).map((u) => `- **${KIND[u.kind] || u.kind}** — \`${u.template.slice(0, 140)}\`` +
      (u.kind === "surge" ? ` (${u.per_hour_now}/h, usually ${u.per_hour_usual}/h)` : u.kind === "stop" ? ` (usually ${u.per_hour_usual}/h)` : ""));
    return `${head}\n\nMost frequent records (problems first):\n${rows.join("\n")}` +
      (odd.length ? `\n\n**Unusual compared with the last ${d.unusual[0].days} days:**\n${odd.join("\n")}` : "");
  }

  async function pick(x) {
    if (sel === x.host) { sel = ""; chat = null; return; }
    sel = x.host;
    let c = chats.get(x.host);
    if (!c) {
      chat = null;
      chatMsg = `Reading the logs of ${x.host}…`;
      const d = DEMO ? demoHost(x.host) : await getJSON(`/api/logs/host?host=${encodeURIComponent(x.host)}`);
      if (sel !== x.host) return;
      if (d.error) { chatMsg = d.error; return; }
      const summary = summaryText(d);
      const ctx = `Context — the logs of machine ${x.host}${x.ip ? ` (${x.ip})` : ""} in hydra.logs (host = '${x.host}'). ` +
        `Hydra's count of the last ${d.window}:\n${summary.replace(/\*\*/g, "")}\n` +
        "To group duplicates yourself: GROUP BY the message with numbers, IPs and ids replaced. " +
        "When summarising: merge duplicates into one line with a count, leave out routine noise, list the real problems " +
        "(what, how many times, since when, how serious), say if they match an open Zabbix alert on this host, and the next safe checks.\n\nQuestion: ";
      c = new ChatModel({
        context: ctx, keepSuggestions: true, placeholder: `Ask about the logs of ${x.host}…`,
        seed: [{ kind: "auto", who: "HYDRA · COUNTED, NOT AI", text: summary }],
        suggestions: [`Summarize the logs of ${x.host}: group the duplicates, leave out the unimportant, list the problems`,
          `Is any of this linked to an open alert on ${x.host}?`, "What changed in the last hour?"],
      });
      chats.set(x.host, c);
    }
    chatMsg = "";
    chat = c;
    await tick();
    document.getElementById(`log-detail-${x.host}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  onMount(() => {
    // poll only while the LOGS tab is open and the browser tab is visible
    const timer = setInterval(() => { if (visible && !document.hidden) load(); }, 15000);
    return () => clearInterval(timer);
  });
  $effect(() => { if (visible && !loaded) load(); });
  $effect(() => { q; sort; only; app.logTile; page = 0; });
  const COLS = [["host", "Machine"], ["", "What is suspicious"], ["", "When"], ["", "How many"], ["err", "Err · warn (1 h)"], ["last", "Last log"]];
  const sortBy = (k) => { if (k) sort = sort === k ? "prio" : k; };
  const onKey = (ev) => { if (ev.key === "Escape") q = ""; };
</script>

<div class="tools mono">
  <input type="search" class="search-box" placeholder="Find a machine or IP…" aria-label="Find a machine" autocomplete="off"
         bind:value={q} onkeydown={onKey}>
  <div class="seg mono" role="group" aria-label="Which machines">
    <button type="button" class={["seg-btn", { on: !tile && only === "suspicious" }]} aria-pressed={!tile && only === "suspicious"}
            title="Unusual records, errors, warnings and machines that went silent" onclick={() => setOnly("suspicious")}>SUSPICIOUS · {nSusp}</button>
    <button type="button" class={["seg-btn", { on: !tile && only === "all" }]} aria-pressed={!tile && only === "all"} onclick={() => setOnly("all")}>ALL · {hosts.length}</button>
  </div>
  {#if tile}
    <button type="button" class="seg-btn on tile-chip" id="logs-tile-chip" title="Show every machine again (or click the LOGS tab)"
            onclick={() => (app.logTile = null)}>{tile.label} · {rows.length} ✕</button>
  {/if}
  <div class="seg mono" role="group" aria-label="View">
    <button type="button" class={["seg-btn", { on: view === "table" }]} id="logs-view-table" aria-pressed={view === "table"}
            title="One row per machine" onclick={() => setView("table")}>TABLE</button>
    <button type="button" class={["seg-btn", { on: view === "cards" }]} id="logs-view-cards" aria-pressed={view === "cards"}
            title="One card per machine (click a card for the details)" onclick={() => setView("cards")}>CARDS</button>
  </div>
  <span class={["info", { bad: !!error }]} aria-live="polite">
    {#if error}{error}{:else if loaded}last hour · unusual = compared with each machine's own last days · click a row to investigate{/if}
  </span>
</div>

{#snippet detail(x)}
  <section class="chatbox" aria-label="Logs of {x.host}: details and investigation">
    <header>
      <span class="title mono">{x.host} · logs</span>
      <button type="button" class="mini-btn" onclick={() => { sel = ""; chat = null; }}>✕ Close</button>
    </header>
    {#if chat}<div class="chat-host"><Chat {chat} /></div>{:else}<p class="empty">{chatMsg}</p>{/if}
  </section>
{/snippet}

{#if view === "cards"}
<div class="log-cards" id="log-cards">
  {#each shown as { x, s } (x.host)}
    <article class={["lcard", `t-${s.tone}`, { on: sel === x.host }]}>
      <button type="button" class="lcard-btn" aria-expanded={sel === x.host} onclick={() => pick(x)}>
        <span class="lcard-top">
          <span class="host mono"><span class="dot" aria-hidden="true"></span>{x.host}</span>
          {#if s.label}<span class="badge mono">{s.label}</span>{/if}
        </span>
        {#if x.ip}<span class="sub mono">{x.ip}</span>{/if}
        {#if s.text}<code class="rec" title={s.text}>{s.text}</code>{:else}<span class="sub">nothing unusual</span>{/if}
        <span class="lcard-facts mono">
          <span><b>{s.count || "—"}</b>{#if s.note} · {s.note}{/if}</span>
          <span>{s.when || "—"}{#if s.whenNote} · {s.whenNote}{/if}</span>
          <span>err <b class={{ bad: x.err }}>{nfmt(x.err)}</b> · warn <b class={{ warn: x.warn }}>{nfmt(x.warn)}</b> · {nfmt(x.lines)} lines</span>
          <span class={{ silent: x.silent }}>last log {x.last_ts ? clock(x.last_ts / 1000) : "—"}{x.silent ? " · silent" : ""}</span>
        </span>
      </button>
    </article>
    {#if sel === x.host}<div class="lcard-detail" id="log-detail-{x.host}">{@render detail(x)}</div>{/if}
  {:else}
    {#if loaded}<p class="empty">{emptyText}</p>{/if}
  {/each}
</div>
{:else}
<div class="tbl-wrap">
  <table class="log-tbl">
    <thead>
      <tr>
        {#each COLS as [k, label] (label)}
          <th scope="col" aria-sort={k && sort === k ? "descending" : undefined}>
            {#if k}<button type="button" class={["th-btn", { on: sort === k }]} title="Sort (click again: most suspicious first)"
                           onclick={() => sortBy(k)}>{label}{sort === k ? " ▾" : ""}</button>{:else}{label}{/if}
          </th>
        {/each}
      </tr>
    </thead>
    <tbody>
      {#each shown as { x, s } (x.host)}
        <tr class={["row", `t-${s.tone}`, { on: sel === x.host }]} onclick={() => pick(x)}>
          <td class="m">
            <button type="button" class="host mono" aria-expanded={sel === x.host} onclick={(e) => { e.stopPropagation(); pick(x); }}>
              <span class="dot" aria-hidden="true"></span>{x.host}</button>
            {#if x.ip}<span class="sub mono">{x.ip}</span>{/if}
          </td>
          <td class="what">
            {#if s.label}<span class="badge mono">{s.label}</span>{/if}
            {#if s.text}<code class="rec" title={s.text}>{s.text}</code>{:else}<span class="sub">nothing unusual</span>{/if}
            {#if x.unusual > 1}<span class="sub">+{x.unusual - 1} more unusual</span>{/if}
          </td>
          <td class="when"><span>{s.when || "—"}</span>{#if s.whenNote}<span class="sub">{s.whenNote}</span>{/if}</td>
          <td class="cnt"><span class="mono">{s.count || "—"}</span>{#if s.note}<span class="sub">{s.note}</span>{/if}</td>
          <td class="ew mono"><span class={{ bad: x.err }}>{nfmt(x.err)}</span> · <span class={{ warn: x.warn }}>{nfmt(x.warn)}</span>
            <span class="sub">{nfmt(x.lines)} lines · {nfmt(x.kinds)} kinds</span></td>
          <td class={["last", "mono", { silent: x.silent }]}>{x.last_ts ? clock(x.last_ts / 1000) : "—"}{#if x.silent}<span class="sub">silent</span>{/if}</td>
        </tr>
        {#if sel === x.host}
          <tr class="detail" id="log-detail-{x.host}">
            <td colspan="6">
              {@render detail(x)}
            </td>
          </tr>
        {/if}
      {:else}
        {#if loaded}
          <tr><td colspan="6" class="empty">{emptyText}</td></tr>
        {/if}
      {/each}
    </tbody>
  </table>
</div>

{/if}

<Pager bind:page bind:size={pageSize} total={rows.length} id="logs-pager" what="machines" />

<style>
  .tools { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 0 0 12px; }
  .info { flex: 1 1 260px; min-width: 240px; font-size: 12px; color: var(--text-3); }
  .info.bad { color: #f87171; }
  .tbl-wrap { border: 1px solid var(--line-d); border-radius: 12px; overflow-x: auto; margin: 0 0 12px; }
  .log-tbl { width: 100%; border-collapse: collapse; font-size: 13px; table-layout: fixed; }
  .log-tbl th { text-align: left; font-size: 11px; letter-spacing: .1em; text-transform: uppercase; color: var(--text-3);
    padding: 9px 10px; border-bottom: 1px solid var(--line-d); background: var(--card-3); font-weight: 600; }
  .log-tbl th:nth-child(1) { width: 17%; } .log-tbl th:nth-child(2) { width: 39%; } .log-tbl th:nth-child(3) { width: 13%; }
  .log-tbl th:nth-child(4) { width: 11%; } .log-tbl th:nth-child(5) { width: 12%; } .log-tbl th:nth-child(6) { width: 8%; }
  .th-btn { font: inherit; letter-spacing: inherit; text-transform: inherit; color: inherit; background: none; border: 0; padding: 0; cursor: pointer; }
  .th-btn.on, .th-btn:hover { color: var(--accent-2); }
  .row td { padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
  .row { cursor: pointer; --tone: #4b5563; }
  .row.t-bad { --tone: #f87171; } .row.t-warn { --tone: #fbbf24; }
  .row:hover td, .row.on td { background: var(--card-2); }
  .host { font: inherit; font-weight: 700; font-size: 13px; color: var(--text); background: none; border: 0; padding: 0; cursor: pointer;
    display: flex; align-items: center; gap: 7px; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .host:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 3px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--tone); flex: none; }
  .sub { display: block; font-size: 11.5px; color: var(--text-3); margin-top: 2px; }
  .badge { display: inline-block; font-size: 10.5px; font-weight: 700; letter-spacing: .08em; padding: 1px 6px; margin: 0 6px 3px 0;
    border-radius: 4px; color: color-mix(in srgb, var(--tone) 55%, var(--text)); border: 1px solid color-mix(in srgb, var(--tone) 55%, transparent); }
  :global(:root[data-theme="day"]) .badge { color: color-mix(in srgb, var(--tone) 35%, #111827); }
  .rec { display: block; font-size: 12px; color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .cnt .mono, .when > span:first-child { font-weight: 600; }
  .ew .bad { color: #f87171; font-weight: 700; } .ew .warn { color: #fbbf24; font-weight: 700; }
  .last { font-size: 12.5px; } .last.silent { color: #fbbf24; }
  .detail > td { padding: 0 10px 12px; border-bottom: 1px solid var(--line-d); background: color-mix(in srgb, var(--accent) 4%, transparent); }
  .empty { margin: 8px 2px; padding: 12px; color: var(--text-3); font-size: 13.5px; }
  .chatbox { margin-top: 8px; border: 1px solid var(--line-d); border-radius: 12px; overflow: hidden; background: var(--bg, transparent); }
  .chatbox header { display: flex; justify-content: space-between; align-items: center; padding: 8px 14px; border-bottom: 1px solid var(--line-2); }
  .title { font-size: 12px; letter-spacing: .14em; color: var(--accent-2); font-weight: 700; }
  .chat-host :global(.chat) { grid-template-columns: minmax(0, 1fr) var(--side-w); }
  @media (max-width: 900px) { .log-tbl { min-width: 860px; } }
  .tile-chip { border-radius: 8px; }
  .log-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 10px; margin: 0 0 12px; }
  .lcard { --tone: #4b5563; border: 1px solid var(--line-d); border-left: 3px solid var(--tone); border-radius: 10px; background: var(--card); min-width: 0; }
  .lcard.t-bad { --tone: #f87171; } .lcard.t-warn { --tone: #fbbf24; }
  .lcard.on, .lcard:hover { background: var(--card-2); }
  .lcard-btn { all: unset; box-sizing: border-box; display: flex; flex-direction: column; gap: 4px; width: 100%; padding: 10px 12px; cursor: pointer; }
  .lcard-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; border-radius: 10px; }
  .lcard-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; min-width: 0; }
  .lcard .host { cursor: inherit; }
  .lcard-facts { display: flex; flex-direction: column; gap: 2px; font-size: 11.5px; color: var(--text-3); margin-top: 4px; }
  .lcard-facts b { color: var(--text-2); }
  .lcard-facts b.bad { color: #f87171; } .lcard-facts b.warn { color: #fbbf24; } .lcard-facts .silent { color: #fbbf24; }
  .lcard-detail { grid-column: 1 / -1; }
</style>
