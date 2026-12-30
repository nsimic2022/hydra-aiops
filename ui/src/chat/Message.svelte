<script>
  // One chat message: who and when, what the AI did (AiWork: pill, sources, timeline), the text (Markdown),
  // stars under an AI analysis.
  import Markdown from "./Markdown.svelte";
  import AiWork from "./AiWork.svelte";
  import Stars from "./Stars.svelte";
  import CopyButton from "../CopyButton.svelte";
  import { durEn } from "../lib/format.js";
  let { m } = $props();
  const WHO = { user: "YOU", ai: "AI", auto: "AUTO · AI", wait: "AI", cmd: "HYDRA" };
  let md = $derived(m.kind === "ai" || m.kind === "auto" || m.kind === "cmd");
  let hasWork = $derived((m.steps || []).length > 0 || (m.stages || []).length > 0);
</script>

<div class={["msg", m.kind, { live: m.live }]}>
  <span class="who">{m.who || WHO[m.kind] || "ERROR"}{#if m.when}<span class="when"> · {durEn(m.when)} ago</span>{/if}</span>
  {#if m.skills && m.skills.length}
    <div class="msg-skills">{#each m.skills as sk}<span class="skill-tag">skill: {sk}</span>{/each}</div>
  {/if}
  {#if (m.live || hasWork) && m.kind !== "err"}
    <AiWork steps={m.steps || []} stages={m.stages || []} live={!!m.live} label={m.label || ""} secs={m.secs || 0}
            model={m.model || ""} />
  {/if}
  {#if m.text}
    {#if md}<Markdown text={m.text} />{:else}<span class="txt">{m.text}</span>{/if}
  {/if}
  {#if m.rateId}<Stars id={m.rateId} meta={m.rateMeta} />{/if}
  {#if m.meta !== undefined && !m.live}
    <div class="msg-meta mono"><span>{m.meta}</span><CopyButton text={m.text} label="COPY ANSWER" /></div>
  {/if}
  {#if m.note}<div class="msg-note mono">{m.note}</div>{/if}
</div>

<style>
  /* the layout whitespace of this template must not show; only the message text keeps its line breaks */
  .msg { white-space: normal; }
  .txt { white-space: pre-wrap; }
</style>
