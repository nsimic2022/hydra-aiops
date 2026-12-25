/* Hydra AIOps — portal theme (chosen on Settings → Theme).
   Loaded in <head> before the page is drawn, so the default theme does not "flash".
   The choice is kept only in this browser (localStorage); nothing is sent to the server. */
(() => {
  "use strict";
  const KEY = "hydra.theme";
  const THEMES = [
    { id: "hydra", name: "Hydra", desc: "default", sw: ["#0a0a0a", "#1c1f2a", "#e8ebf1", "#a78bfa"] },
    { id: "graphite", name: "Graphite", desc: "Grafana dark style", sw: ["#111217", "#181b1f", "#ccccdc", "#ff9830"] },
    { id: "steel", name: "Steel", desc: "Zabbix dark style", sw: ["#2b2b2b", "#383838", "#f2f2f2", "#4796c4"] },
    { id: "ink", name: "Ink", desc: "Splunk dark style", sw: ["#171d21", "#22292e", "#e1e6eb", "#5cc05c"] },
    { id: "ocean", name: "Deep ocean", desc: "Kibana dark style", sw: ["#0b1628", "#122238", "#dfe5ef", "#36a2ef"] },
    { id: "wallboard", name: "Wallboard", desc: "high contrast, video wall", sw: ["#000000", "#0e0e0e", "#ffffff", "#00e5ff"] },
    { id: "day", name: "Day", desc: "light, bright rooms", sw: ["#f4f6f9", "#ffffff", "#1d2433", "#2563eb"] },
  ];
  const SIZES = { s: 0.92, m: 1, l: 1.15, xl: 1.3 };
  const CUSTOM_VARS = ["--bg", "--panel", "--panel-2", "--line", "--line-2", "--text", "--text-2", "--text-3", "--muted",
    "--dim", "--card", "--card-2", "--card-3", "--line-c", "--line-d", "--accent", "--accent-2", "--accent-3",
    "--accent-line", "--accent-bg", "--accent-bg-2", "--link", "--dot"];

  function load() {
    try { return Object.assign({ id: "hydra", size: "m", custom: null }, JSON.parse(localStorage.getItem(KEY) || "{}")); }
    catch (_) { return { id: "hydra", size: "m", custom: null }; }
  }
  function save(t) { try { localStorage.setItem(KEY, JSON.stringify(t)); } catch (_) { /* private mode */ } }

  // Custom colors: all other shades are derived from the background, text and accent
  function customVars(c) {
    const mix = (a, b, p) => `color-mix(in srgb, ${a} ${p}%, ${b})`;
    const { bg, text, accent } = c;
    return {
      "--bg": bg, "--panel": mix(bg, text, 96), "--panel-2": mix(bg, text, 93), "--line": mix(bg, text, 86),
      "--line-2": mix(bg, text, 80), "--text": text, "--text-2": mix(text, bg, 88), "--text-3": mix(text, bg, 76),
      "--muted": mix(text, bg, 62), "--dim": mix(text, bg, 42), "--card": mix(bg, text, 91), "--card-2": mix(bg, text, 86),
      "--card-3": mix(bg, text, 95), "--line-c": mix(bg, text, 82), "--line-d": mix(bg, text, 74),
      "--accent": accent, "--accent-2": mix(accent, text, 75), "--accent-3": mix(accent, text, 50),
      "--accent-line": mix(accent, bg, 50), "--accent-bg": mix(accent, bg, 20), "--accent-bg-2": mix(accent, bg, 11),
      "--link": accent, "--dot": mix(bg, text, 93),
    };
  }

  function apply(t) {
    const root = document.documentElement;
    if (t.id && t.id !== "hydra" && t.id !== "custom") root.dataset.theme = t.id; else delete root.dataset.theme;
    for (const v of CUSTOM_VARS) root.style.removeProperty(v);
    if (t.id === "custom" && t.custom) {
      for (const [k, v] of Object.entries(customVars(t.custom))) root.style.setProperty(k, v);
    }
    root.style.setProperty("--ui-zoom", String(SIZES[t.size] || 1));
  }

  apply(load());
  // A change in another tab (e.g. Settings) applies here right away
  window.addEventListener("storage", (ev) => { if (ev.key === KEY) apply(load()); });
  window.HydraTheme = { THEMES, SIZES, load, save, apply };
})();
