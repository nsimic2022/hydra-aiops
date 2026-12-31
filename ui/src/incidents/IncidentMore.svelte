<script module>
  import { ChatModel, chatCache } from "../lib/chat.svelte.js";
  const chats = chatCache();   // incident id → its chat (kept while the page is open)
</script>

<script>
  // The open part of an incident, the same in CARDS and TABLE: actions (Re-analyze, Dismiss, Close in Zabbix),
  // the live AI timeline, and the incident chat with the saved analysis, the memory and what the AI did.
  import Chat from "../chat/Chat.svelte";
  import AiWork from "../chat/AiWork.svelte";
  import { attachWork, workLabel } from "../lib/aiwork.js";
  import ConfirmButton from "../ConfirmButton.svelte";
  import { app, refreshSoon } from "../lib/state.svelte.js";
  import { DEMO, act, getJSON } from "../lib/api.js";
  import { demoMemory, demoAiWork } from "../lib/demo.js";
  import { aiWaitText, incidentChat, zabbixEventUrl, isHydraCheck } from "../lib/incidents.js";

  let { x } = $props();
  let silent = $derived(isHydraCheck(x));
  let zurl = $derived(zabbixEventUrl(app.status?.urls?.zabbix, x));

  // the chat of this incident; rebuilt when the analysis arrives (or is new) and nobody has asked anything yet
  let chat = $derived.by(() => {
    let c = chats.peek(x.id);
    if (!c || (x.ai_analysis && c.seedKey !== x.ai_ts && !c.asked && !c.busy)) {
      c = new ChatModel(incidentChat(x));
      chats.set(x.id, c);
    }
    return c;
  });

  // Memory: earlier rated cases of the same kind of alert → a Hydra message in the chat and its context
  const loaded = new WeakSet();
  $effect(() => {
    const c = chat;
    if (!c || silent || loaded.has(c) || c.memoryLoaded) return;
    loaded.add(c);
    c.memoryLoaded = true;
    (async () => {
      const d = DEMO ? demoMemory(x.id) : await getJSON(`/api/incident/memory?id=${encodeURIComponent(x.id)}`);
      const cases = d.cases || [];
      if (!cases.length) return;
      const VERDICT = { 5: "correct", 4: "mostly correct", 3: "partly correct", 2: "mostly wrong", 1: "wrong" };
      const lines = cases.map((k) => `- **${k.rating ? `${k.rating}/5 ${VERDICT[k.rating] || ""}` : "not rated"}** · ${new Date(k.at * 1000).toISOString().slice(0, 10)} · ` +
        `${k.host}${k.same_host ? " (same host)" : ""} · event ${k.event}` +
        (k.match === "meaning" ? ` · another alert, ${Math.round(k.similarity * 100)} % similar meaning: \`${k.name}\`` : "") +
        `: ${k.conclusion}` + (k.comment ? ` — **Note:** ${k.comment}` : ""));
      const text = `**Earlier similar cases** (earlier analyses, rated or not; the AI gets them as hints, wrong ones as a warning)\n${lines.join("\n")}`;
      const ctx = "Earlier similar cases (hints, not proof; wrong ones must not be repeated without new evidence; not rated = not confirmed):\n" +
        cases.map((k) => `- ${k.rating ? `${k.rating}/5` : "not rated"}, ${k.host}, event ${k.event}: ${k.conclusion}${k.comment ? ` Engineer's note: ${k.comment}` : ""}`).join("\n");
      c.addIntro("cmd", text, { who: "HYDRA · MEMORY" }, ctx);
    })();
  });

  // What the AI did for the saved analysis: Hydra's stages, the model's steps and tools with times (AI timeline)
  const worked = new WeakSet();
  $effect(() => {
    const c = chat;
    if (!c || silent || !x.ai_analysis || worked.has(c)) return;
    worked.add(c);
    (async () => {
      const w = DEMO ? demoAiWork(x.id) : await getJSON(`/api/incident/ai?id=${encodeURIComponent(x.id)}`);
      attachWork(c, w);
    })();
  });
  let waiting = $derived(!silent && (x.ai_status === "analyzing" || x.ai_status === "queued"));
  let liveLabel = $derived(x.ai_status === "analyzing" ? workLabel(x) : aiWaitText(x));

  let note = $state({ text: "", bad: false });
  async function run(url, body) {
    const r = await act(url, body);
    note = { text: r.msg, bad: !r.ok };
    refreshSoon();
  }
  const stop = (ev) => ev.stopPropagation();
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="inc-more" onclick={stop}>
  {#if !silent && x.id}
    <!-- Re-analyze · Dismiss (admins, second click confirms) · Close in Zabbix (Hydra never writes to Zabbix) -->
    <div class="inc-actions">
      <button type="button" class="act-btn" title="Run a new AI analysis of this incident"
              onclick={() => run("/api/ai/reanalyze", { event: x.id })}>⟳ Re-analyze</button>
      {#if DEMO || app.status?.is_admin}
        <ConfirmButton label="✕ Dismiss" confirm="✕ Confirm dismiss?" title="Hide this incident in Hydra (administrators). Zabbix is not changed."
                       onconfirm={() => run("/api/incident/dismiss", { event: x.id })} />
      {/if}
      {#if zurl}
        <a class="act-btn" href={zurl} target="_blank" rel="noopener"
           title="Close the problem in Zabbix (Hydra sees it at once and the incident disappears)">Close ↗</a>
      {/if}
      <span class={["inc-act-note", { bad: note.bad }]} aria-live="polite">{note.text}</span>
    </div>
  {/if}
  {#if waiting}
    <!-- the automatic analysis running now: the same AI timeline as in the chat, updated every few seconds -->
    <div class="inc-live"><AiWork live steps={x.ai_steps || []} stages={x.ai_stages || []} label={liveLabel} open={true} /></div>
  {/if}
  <Chat {chat} />
</div>
