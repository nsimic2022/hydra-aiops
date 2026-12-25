<script>
  // HolmesGPT chat: log, example questions, composer (round send ↑ that becomes stop ■), skills on the side.
  import { tick } from "svelte";
  import Message from "./Message.svelte";
  import { MODES } from "../lib/chat.svelte.js";
  import { app, setAskMode } from "../lib/state.svelte.js";
  let { chat } = $props();
  let logEl = $state(null);
  let inputEl = $state(null);
  let hasUser = $derived(chat.messages.some((m) => m.kind === "user"));
  let showSugg = $derived(chat.suggestions.length > 0 && (chat.keepSuggestions ? !hasUser : chat.messages.length === 0));

  function grow() {
    if (!inputEl) return;
    inputEl.style.height = "auto";
    inputEl.style.height = `${Math.min(inputEl.scrollHeight, 240)}px`;
  }
  // follow the answer while it streams (the first view starts at the top)
  let first = true;
  $effect(() => {
    chat.rev;
    if (!logEl) return;
    if (first) { first = false; logEl.scrollTop = 0; return; }
    tick().then(() => { if (logEl) logEl.scrollTop = logEl.scrollHeight; });
  });
  $effect(() => { chat.draft; tick().then(grow); });

  async function send(ev) {
    ev?.preventDefault();
    const q = chat.draft.trim();
    if (!q || chat.busy) return;
    chat.draft = "";
    await chat.ask(q);
    inputEl?.focus();
  }
  function onKey(ev) {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send(); }
  }
  function useSugg(q) { chat.draft = q; inputEl?.focus(); }
  function useSkill(sk) {
    // in an incident the skill is sent at once (the incident is the context); in INVESTIGATION it is written in the box
    if (chat.context && !chat.busy) { chat.ask(`Use the ${sk.name} skill to investigate this incident.`); return; }
    chat.draft = `Use the ${sk.name} skill: `;
    tick().then(() => { inputEl?.focus(); inputEl?.setSelectionRange(chat.draft.length, chat.draft.length); });
  }
  function newChat() { chat.reset(); inputEl?.focus(); }
</script>

<div class="chat">
  <div class="chat-main">
    <div class="ask-log" aria-live="polite" bind:this={logEl}>
      {#each chat.messages as m (m.uid)}<Message {m} />{/each}
    </div>
    {#if showSugg}
      <div class={["chat-empty", { keep: chat.keepSuggestions }]}>
        {#if !chat.keepSuggestions}<p class="chat-empty-title">What do you want to know?</p>{/if}
        <div class="chat-sugg">
          {#each chat.suggestions as q}<button type="button" class="sugg" onclick={() => useSugg(q)}>{q}</button>{/each}
        </div>
      </div>
    {/if}
    <form class="ask-form" autocomplete="off" onsubmit={send}>
      <div class="composer">
        <textarea rows="1" maxlength="4000" aria-label="Question for the AI" placeholder={chat.placeholder}
                  bind:this={inputEl} bind:value={chat.draft} onkeydown={onKey}></textarea>
        {#if chat.busy}
          <button type="button" class="ask-stop" aria-label="Stop" title="Stop the AI" onclick={() => chat.stop()}>■</button>
        {:else}
          <button type="submit" class="ask-send" aria-label="Send" title="Send (Enter)">↑</button>
        {/if}
      </div>
      <div class="composer-bar">
        <button type="button" class="ask-new mono" onclick={newChat}>＋ NEW CHAT</button>
        <button type="button" class={["ask-mode mono", { deep: app.askMode === "deep" }]}
                title={app.askMode === "fast" ? "Fast: the AI answers directly (for simple questions). Click = Deep."
                  : "Deep: the AI plans the investigation first (slower, more thorough). Click = Fast."}
                onclick={() => setAskMode(app.askMode === "fast" ? "deep" : "fast")}>MODE: {MODES[app.askMode]}</button>
        <span class="composer-hint">Enter = send · Shift+Enter = new line</span>
      </div>
    </form>
  </div>
  <div class="ask-skills">
    <p class="skills-title mono">SKILLS</p>
    <div class="skill-list">
      {#each app.skills as sk (sk.name)}
        <button type="button" class="skill" title={sk.description} onclick={() => useSkill(sk)}><span class="sk-name">{sk.name}</span></button>
      {:else}
        <div class="skill-empty">No skills (config/holmes/skills/).</div>
      {/each}
    </div>
  </div>
</div>
