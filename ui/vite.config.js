// Hydra UI build: one classic script + one CSS file with fixed names, so the portal can
// serve them from its allow-list and keep its strict CSP (no inline styles or scripts).
import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

const BANNER = "/*! Hydra AIOps UI (Apache-2.0). Includes Svelte (MIT, Svelte contributors) - see ui/THIRD_PARTY_LICENSES.md */\n";

// The licence line goes on top after minification (the minifier would drop it).
const banner = {
  name: "hydra-banner",
  generateBundle(_opts, bundle) {
    for (const f of Object.values(bundle)) if (f.type === "chunk") f.code = BANNER + f.code;
  },
};

export default defineConfig({
  plugins: [svelte({ compilerOptions: { css: "external" } }), banner],
  build: {
    outDir: "../config/portal/static/ui",
    emptyOutDir: true,
    target: "es2020",
    sourcemap: false,
    lib: {
      entry: "src/main.js",
      name: "HydraUI",
      formats: ["iife"],
      fileName: () => "hydra-ui.js",
      cssFileName: "hydra-ui",
    },
  },
});
