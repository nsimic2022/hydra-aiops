<script>
  // LOGS tab: one tile per machine; a click opens only a chat about that machine's logs
  // (Hydra's own count first, then the AI summarises: duplicates merged, noise left out, problems listed).
  import { onMount } from "svelte";
  import HostTile from "./HostTile.svelte";
  import Pager from "./Pager.svelte";
  import Chat from "../chat/Chat.svelte";
  import { ChatModel } from "../lib/chat.svelte.js";
  import { DEMO, getJSON } from "../lib/api.js";
  import { nfmt, LOG_SEV } from "../lib/format.js";
  import { demoHosts, demoHost } from "../lib/demo.js";

  let { visible = false } = $props();
  const PAGE = 24;
  const RANK = { err: 0, warn: 1, silent: 2, ok: 3 };
  const chats = new Map();

  let hosts = $state([]);
  let q = $state("");
  let sort = $state("prob");
  let page = $state(0);
  let sel = $state("");
  let error = $state("");
  let loaded = $state(false);
  let chat = $state(null);
  let chatMsg = $state("");

  let view = $derived.by(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const h = hosts.filter((x) => !words.length || words.every((w) => `${x.host} ${x.ip}`.toLowerCase().includes(w)));
    return h.sort(sort === "az" ? (a, b) => a.host.localeCompare(b.host)
      : (a, b) => RANK[a.state] - RANK[b.state] || b.err - a.err || b.warn - a.warn || b.lines - a.lines || a.host.localeCompare(b.host));
  });
  let pages = $derived(Math.max(1, Math.ceil(view.length / PAGE)));
  let shown = $derived(view.slice(Math.min(page, pages - 1) * PAGE, (Math.min(page, pages - 1) + 1) * PAGE));
  let counts = $derived(hosts.reduce((n, x) => ((n[x.state] = (n[x.state] || 0) + 1), n), {}));

  async function load() {
    const d = DEMO ? demoHosts() : await getJSON("/api/logs/hosts");
    if (d.error) { error = d.error; return; }
    error = "";
    hosts = d.hosts || [];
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
  }

  onMount(() => {
    // poll only while the LOGS tab is open and the browser tab is visible
    const timer = setInterval(() => { if (visible && !document.hidden) load(); }, 15000);
    return () => clearInterval(timer);
  });
  $effect(() => { if (visible && !loaded) load(); });
  $effect(() => { q; sort; page = 0; });
  const onKey = (ev) => { if (ev.key === "Escape") q = ""; };
</script>

<div class="tools mono">
  <input type="search" class="search-box" placeholder="Find a machine…" aria-label="Find a machine" autocomplete="off"
         bind:value={q} onkeydown={onKey}>
  <div class="seg mono" role="group" aria-label="Order of the machines">
    <button type="button" class={["seg-btn", { on: sort === "prob" }]} aria-pressed={sort === "prob"}
            title="Errors first, then warnings, silent machines, quiet ones" onclick={() => (sort = "prob")}>PROBLEMS FIRST</button>
    <button type="button" class={["seg-btn", { on: sort === "az" }]} aria-pressed={sort === "az"} onclick={() => (sort = "az")}>A–Z</button>
  </div>
  <span class={["info", { bad: !!error }]} aria-live="polite">
    {#if error}{error}{:else if loaded}{hosts.length} machines · {counts.err || 0} with errors · {counts.warn || 0} with warnings · {counts.silent || 0} silent · last hour{/if}
  </span>
</div>

<div class="tiles" role="list" aria-label="Machines that send logs">
  {#each shown as x (x.host)}
    <HostTile {x} selected={sel === x.host} onpick={pick} />
  {:else}
    {#if loaded}
      <p class="empty">{hosts.length ? `No machine matches “${q}”.`
        : "No machine has sent logs in the last 24 h. Devices send syslog to Hydra on port 514 (docs: Sending logs from devices)."}</p>
    {/if}
  {/each}
</div>

<Pager bind:page {pages} total={view.length} />

{#if sel}
  <section class="chatbox" aria-label="Chat about the logs of {sel}">
    <header>
      <span class="title mono">{sel} · logs</span>
      <button type="button" class="mini-btn" onclick={() => { sel = ""; chat = null; }}>✕ Close</button>
    </header>
    {#if chat}
      <div class="chat-host"><Chat {chat} /></div>
    {:else}
      <p class="empty">{chatMsg}</p>
    {/if}
  </section>
{/if}

<style>
  .tools { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 0 0 14px; }
  .info { flex: 1 1 260px; min-width: 240px; font-size: 12px; color: var(--text-3); }
  .info.bad { color: #f87171; }
  .tiles { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; margin: 0 0 12px; }
  .empty { grid-column: 1 / -1; margin: 8px 2px; color: var(--text-3); font-size: 13.5px; }
  .chatbox { margin-top: 12px; border: 1px solid var(--line-d); border-radius: 12px; overflow: hidden; }
  .chatbox header { display: flex; justify-content: space-between; align-items: center; padding: 8px 14px; border-bottom: 1px solid var(--line-2); }
  .title { font-size: 12px; letter-spacing: .14em; color: var(--accent-2); font-weight: 700; }
  .chat-host :global(.chat) { grid-template-columns: minmax(0, 1fr) var(--side-w); }
  @media (max-width: 1100px) { .tiles { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
  @media (max-width: 700px) { .tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
