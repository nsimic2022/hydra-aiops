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
    return { read_only: true, skills: [
      { name: "hydra-reports", description: "Izveštaji iz Hydra arhive (ClickHouse) — alarmi po danu, najbučniji uređaji, MTTR; SQL za Superset." },
      { name: "l2-network-triage", description: "L2/L3 trijaža mrežnih alarma (link down, flapping, CRC, STP, VLAN, LACP, BGP/OSPF)." }],
      groups: [
      g("general", "General", "sudo ./install.sh 1", [["Base domain", "hydra.firma.lan"], ["Server IP", "10.0.0.81"],
        ["Time zone", "Europe/Belgrade"], ["Optional modules", "rundeck,stackstorm"]]),
      g("ai", "AI / LLM (HolmesGPT)", "sudo ./install.sh 1", [["Mode (external / local)", "local"], ["Engine (vllm / ollama)", "ollama"],
        ["Model", "qwen3.5:4b"], ["Max context (tokens)", "16384"]]),
      g("zabbix", "Zabbix", "sudo ./install.sh 1  (API token: Opcija 4)", [["Web URL", ""], ["API URL", ""]]),
      g("email", "Email (SMTP)", "sudo ./install.sh 1", [["SMTP server", ""], ["L2/L3 recipients", ""]]),
    ] };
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
    }
  }
  load();
})();
