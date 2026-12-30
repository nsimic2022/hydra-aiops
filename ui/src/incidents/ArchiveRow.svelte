<script module>
  import { ChatModel, chatCache } from "../lib/chat.svelte.js";
  const chats = chatCache();
</script>

<script>
  // One incident from the 90-day archive; a click opens its saved AI report as the start of a chat
  import { untrack } from "svelte";
  import Chat from "../chat/Chat.svelte";
  import { DEMO, getJSON } from "../lib/api.js";
  import { fmtTime, durShort } from "../lib/format.js";
  import { sevOf, SEV, STATE_LABEL, archiveChat } from "../lib/incidents.js";
  import { attachWork } from "../lib/aiwork.js";
  import { demoAiWork } from "../lib/demo.js";
  let { r } = $props();
  let open = $state(false);
  let chat = $state(untrack(() => chats.peek(r.id)) || null);   // one row per id (keyed list)
  let dur = $derived(r.last > r.started ? durShort(r.last - r.started) : "");

  async function toggle() {
    open = !open;
    if (!open || chat) return;
    let rep = { analysis: "" };
    if (r.report_at) {
      rep = DEMO ? { analysis: "## Most likely cause\nDemo report." } : await getJSON(`/api/incident/report?id=${encodeURIComponent(r.id)}`);
      if (rep.error) rep = { analysis: "" };
    }
    chat = chats.get(r.id, () => new ChatModel(archiveChat(r, rep)));
    if (rep.analysis) attachWork(chat, DEMO ? demoAiWork(r.id) : await getJSON(`/api/incident/ai?id=${encodeURIComponent(r.id)}`));
  }
</script>

<div class={["arch", sevOf(r.severity).cls, { open }]}>
  <button type="button" class="arch-head" aria-expanded={open} onclick={toggle}>
    <span class="arch-state st-{r.state}">{STATE_LABEL[r.state] || r.state.toUpperCase()}</span>
    <span class="arch-sev mono">{(SEV[r.severity]?.label || r.severity).toUpperCase()}</span>
    <span class="arch-host mono">{r.host}</span>
    <span class="arch-name">{r.name}</span>
    <span class="arch-time mono">{fmtTime(r.started)}{dur && r.state !== "open" ? ` · ${dur}` : ""}</span>
    <span class="arch-ai mono">{r.report_at ? "AI REPORT" : ""}</span>
  </button>
  {#if open && chat}<div class="arch-more"><Chat {chat} /></div>{/if}
</div>
