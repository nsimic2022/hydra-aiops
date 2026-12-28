<script>
  // One icon from lib/icons.js (static SVG paths, never data from the server).
  import { ICONS } from "./lib/icons.js";
  let { name } = $props();
</script>

<svg viewBox="0 0 24 24" aria-hidden="true">{@html ICONS[name] || ""}</svg>
