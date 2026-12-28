<script>
  // A COPY button: puts a text (a query, a result, an answer) on the clipboard and says it did.
  import { copyText } from "./lib/api.js";
  let { text, label = "COPY" } = $props();
  let shown = $state("");
  async function copy(ev) {
    ev.stopPropagation();
    const ok = await copyText(typeof text === "function" ? text() : text);
    shown = ok ? "COPIED ✓" : "FAILED";
    setTimeout(() => (shown = ""), 1500);
  }
</script>

<button type="button" class="copy-btn mono" onclick={copy}>{shown || label}</button>
