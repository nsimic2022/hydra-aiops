/* Hydra AIOps — strana "Settings": pregled podešavanja (samo čitanje, bez lozinki) */
(() => {
  "use strict";
  const DEMO = new URLSearchParams(location.search).has("demo");

  const hel = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };

  document.getElementById("logout-link").addEventListener("click", (ev) => {
    ev.preventDefault();
    location.href = `https://auth.${location.hostname.replace(/^portal\./, "")}/logout`;
  });

  function demoData() {
    document.getElementById("demo-flag").hidden = false;
    const g = (id, title, how, items) => ({ id, title, how, configured: items.some((i) => i[1]),
      items: items.map(([label, value, key]) => ({ label, value, key: key || label })) });
    return { read_only: true, webhook: { url: "https://keep-api.hydra.firma.lan/alerts/event/zabbix", admin: true, key_set: true, script: true }, skills: [
      { name: "hydra-reports", description: "Reports from the Hydra archive (ClickHouse) — alerts per day, noisiest devices, MTTR; SQL for Superset." },
      { name: "l2-network-triage", description: "L2/L3 triage of network alerts (link down, flapping, CRC, STP, VLAN, LACP, BGP/OSPF)." }],
      groups: [
      g("general", "General", "sudo ./install.sh 1", [["Base domain", "hydra.firma.lan"], ["Server IP", "10.0.0.81"],
        ["Time zone", "Europe/Belgrade"], ["Optional modules", "rundeck,stackstorm"]]),
      g("ai", "AI / LLM (HolmesGPT)", "sudo ./install.sh 1", [["Mode (external / local)", "local"], ["Engine (vllm / ollama)", "ollama"],
        ["Model", "qwen3.5:4b"], ["Max context (tokens)", "16384"]]),
      g("zabbix", "Zabbix", "sudo ./install.sh 1  (API token: option 4)", [["Web URL", ""], ["API URL", ""]]),
      g("email", "Email (SMTP)", "sudo ./install.sh 1", [["SMTP server", ""], ["L2/L3 recipients", ""]]),
    ] };
  }

  // ---- Theme: izgled portala (samo ovaj pregledač; na server se ništa ne upisuje) ----
  function themeCard() {
    const HT = window.HydraTheme;
    if (!HT) {
      // theme.js nije učitan (portal još radi sa starom verzijom servera)
      const card = hel("section", "set-card off");
      const head = hel("div", "set-head");
      head.append(hel("h2", "set-title", "Theme"), hel("span", "set-chip", "UNAVAILABLE"));
      const body = hel("div", "set-body");
      body.append(hel("p", "set-hint", "Theme files are not loaded yet. Restart the portal on the server: hydra restart portal (then Ctrl+F5)."));
      card.append(head, body, hel("div", "set-how"));
      return card;
    }
    const card = hel("section", "set-card");
    const head = hel("div", "set-head");
    head.append(hel("h2", "set-title", "Theme"), hel("span", "set-chip ok", "THIS BROWSER"));
    const body = hel("div", "set-body");
    const list = hel("div", "theme-list");
    const cur = HT.load();
    const opts = [];
    const pick = (t) => {
      HT.save(t); HT.apply(t);
      opts.forEach(([id, b]) => b.classList.toggle("on", id === t.id));
      sizeBtns.forEach(([k, b]) => b.classList.toggle("on", k === t.size));
    };
    for (const th of HT.THEMES) {
      const b = hel("button", `theme-opt${cur.id === th.id ? " on" : ""}`);
      b.type = "button";
      const prev = hel("span", "theme-prev");
      for (const c of th.sw) { const sp = hel("span"); sp.style.background = c; prev.append(sp); }
      b.append(prev, hel("span", "tn", th.name), hel("span", "td", th.desc));
      b.addEventListener("click", () => pick(Object.assign(HT.load(), { id: th.id })));
      opts.push([th.id, b]);
      list.append(b);
    }
    // Sopstvene boje
    const c0 = cur.custom || { bg: "#13161d", text: "#e5e8ef", accent: "#a78bfa" };
    const customBtn = hel("button", `theme-opt${cur.id === "custom" ? " on" : ""}`);
    customBtn.type = "button";
    const cprev = hel("span", "theme-prev");
    const cs = [hel("span"), hel("span"), hel("span")];
    const paint = (c) => { cs[0].style.background = c.bg; cs[1].style.background = c.text; cs[2].style.background = c.accent; };
    paint(c0);
    cprev.append(...cs);
    customBtn.append(cprev, hel("span", "tn", "Custom"), hel("span", "td", "your own colors (below)"));
    customBtn.addEventListener("click", () => pick(Object.assign(HT.load(), { id: "custom", custom: readCustom() })));
    opts.push(["custom", customBtn]);
    list.append(customBtn);

    const custom = hel("div", "theme-custom");
    const inputs = {};
    for (const [k, label] of [["bg", "Background"], ["text", "Text"], ["accent", "Accent"]]) {
      const lab = hel("label", "", label);
      const inp = hel("input");
      inp.type = "color"; inp.value = c0[k];
      inp.addEventListener("input", () => {
        const c = readCustom(); paint(c);
        pick(Object.assign(HT.load(), { id: "custom", custom: c }));
      });
      inputs[k] = inp;
      lab.append(inp);
      custom.append(lab);
    }
    function readCustom() { return { bg: inputs.bg.value, text: inputs.text.value, accent: inputs.accent.value }; }

    const sz = hel("label", "", "Text size");
    const sizeWrap = hel("span", "size-btns");
    const sizeBtns = [];
    for (const [k, lbl] of [["s", "S"], ["m", "M"], ["l", "L"], ["xl", "XL"]]) {
      const b = hel("button", `pg-btn${(cur.size || "m") === k ? " on" : ""}`, lbl);
      b.type = "button";
      b.addEventListener("click", () => pick(Object.assign(HT.load(), { size: k })));
      sizeBtns.push([k, b]);
      sizeWrap.append(b);
    }
    sz.append(sizeWrap);
    const reset = hel("button", "pg-btn", "Reset");
    reset.type = "button";
    reset.title = "Hydra theme, size M";
    reset.addEventListener("click", () => pick({ id: "hydra", size: "m", custom: HT.load().custom }));
    custom.append(sz, reset);

    body.append(list, custom);
    const how = hel("div", "set-how");
    how.append(hel("span", "", "Saved in this browser only. Severity colors always stay Zabbix colors."));
    card.append(head, body, how);
    return card;
  }


  // Zabbix → Hydra: gotov media type za import + koraci (bez lepljenja skripte)
  function webhookCard(w) {
    w = w || {};
    const card = hel("section", "set-card");
    const head = hel("div", "set-head");
    head.append(hel("h2", "set-title", "Zabbix → Hydra alerts"),
      hel("span", `set-chip${w.admin ? " ok" : ""}`, w.admin ? "WEBHOOK" : "ADMINS ONLY"));
    const body = hel("div", "set-body");
    const url = hel("div", "wh-url");
    url.append(hel("span", "wh-lbl", "Webhook URL"), hel("code", "", w.url || "—"));
    body.append(url);
    if (w.admin && w.key_set && w.script) {
      const a = hel("a", "wh-dl", "⬇ DOWNLOAD MEDIA TYPE FOR ZABBIX");
      a.href = "/downloads/zabbix-hydra-keep.yaml";
      a.setAttribute("download", "zabbix_mediatype_hydra_keep.yaml");
      body.append(a, hel("p", "set-hint", "The file already contains this Hydra's URL and API key — nothing to type in Zabbix. Delete the file after the import."));
    } else if (!w.admin) {
      body.append(hel("p", "set-hint", "Only administrators can download the file (it contains the API key)."));
    } else {
      body.append(hel("p", "set-hint", "Not ready: the webhook key or script is missing on the server (hydra update)."));
    }
    const ol = hel("ol", "wh-steps");
    for (const t of [
      "Zabbix: Alerts → Media types → Import → choose the file → Import. Then click Test on “Hydra Keep” (keep the defaults) — expect “Media type test successful”.",
      "Users → Users → the user who receives alerts (e.g. Admin) → Media → Add: Type “Hydra Keep”, Send to “hydra”, all severities → Add → Update.",
      "Alerts → Actions → Trigger actions → Create action “Hydra AI triage”. Conditions: Host equals hydra (one test host first) AND Trigger severity is greater than or equals High.",
      "Operations: Send to users → that user, Send only to → Hydra Keep. Recovery operations: Notify all involved. → Add.",
      "Check on the Hydra server: hydra test links. Later, widen the action from one host to more host groups.",
    ]) ol.append(hel("li", "", t));
    body.append(ol);
    const how = hel("div", "set-how");
    how.append(hel("span", "", "Off at any time in Zabbix:"), hel("code", "", "Alerts → Actions → Hydra AI triage → Disable"));
    card.append(head, body, how);
    return card;
  }

  async function load() {
    const grid = document.getElementById("set-grid");
    let data;
    try {
      data = DEMO ? demoData() : await (await fetch("/api/settings", { cache: "no-store", credentials: "same-origin" })).json();
    } catch (err) {
      grid.replaceChildren(hel("div", "inc-empty", "Settings are not available (portal API)."));
      return;
    }
    grid.replaceChildren();
    for (const g of data.groups || []) {
      const card = hel("section", `set-card${g.configured ? "" : " off"}`);
      const head = hel("div", "set-head");
      head.append(hel("h2", "set-title", g.title),
        hel("span", `set-chip${g.configured ? " ok" : ""}`, g.configured ? "CONFIGURED" : "NOT CONFIGURED"));
      const dl = hel("dl", "set-dl");
      for (const it of g.items || []) {
        // par naziv/vrednost u jednom bloku, da se u redu slažu jedan pored drugog
        const item = hel("div", "set-item");
        const dt = hel("dt", "", it.label);
        dt.title = it.key;
        const dd = hel("dd", it.value ? "" : "empty", it.value || "— not set");
        dd.title = it.value || "";
        item.append(dt, dd);
        dl.append(item);
      }
      const body = hel("div", "set-body");
      body.append(dl);
      if (g.id === "ai") {
        // HolmesGPT skill-ovi (postupci istrage i izveštaja)
        const sk = hel("div", "set-skills");
        sk.append(hel("p", "set-sub", `HolmesGPT skills (${(data.skills || []).length})`));
        const list = hel("div", "set-skill-list");
        for (const k of data.skills || []) {
          const row = hel("div", "set-skill");
          row.append(hel("span", "sk-name", k.name), hel("span", "sk-desc", k.description || ""));
          row.title = k.description || "";
          list.append(row);
        }
        if (!(data.skills || []).length) list.append(hel("span", "empty", "— no skills"));
        sk.append(list, hel("p", "set-hint", "Add a skill: config/holmes/skills/<name>/SKILL.md, then: sudo docker compose restart holmes portal"));
        body.append(sk);
      }
      const how = hel("div", "set-how");
      how.append(hel("span", "", "Change on the server:"), hel("code", "", g.how));
      card.append(head, body, how);
      grid.append(card);
      if (g.id === "zabbix") {
        try { grid.append(webhookCard(data.webhook)); }
        catch (err) { console.error("[hydra] Webhook:", err); }
      }
      if (g.id === "general") {
        // Greška u kartici Theme ne sme da sakrije ostala podešavanja
        try { grid.append(themeCard()); }
        catch (err) { console.error("[hydra] Theme:", err); }
      }
    }
  }
  load();
})();
