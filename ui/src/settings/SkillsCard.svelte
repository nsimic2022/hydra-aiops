<script>
  // Skills (super admins): turn on/off, edit, new, rules, versions, test on an incident
  import { tick } from "svelte";
  import { DEMO, getJSON, postJSON } from "../lib/api.js";
  import { fmtLocal } from "../lib/format.js";
  import { demoSkills } from "./demo.js";
  import ConfirmButton from "../ConfirmButton.svelte";

  const RULE_HELP = {
    zabbix_groups: "e.g. Databases, Linux servers/*",
    zabbix_templates: "e.g. PostgreSQL by Zabbix agent 2, Oracle*",
    zabbix_tags: "e.g. service:postgres, class:database",
    alert_words: "e.g. ORA-, tablespace, replication",
    inventory_kind: "vm, esxi or device",
    inventory_role: "e.g. core switch, storage, UPS",
    os_words: "e.g. Windows, Ubuntu, Red Hat",
  };
  const ORIGIN = { standard: "standard", edited: "standard · edited", user: "yours" };
  const ACTION = { new: "created", save: "saved", delete: "deleted" };

  let view = $state(null);
  let note = $state({ text: "", ok: true });
  let ed = $state(null);        // the editor (edit / new) or the versions list
  let edEl = $state(null);
  let firstEl = $state(null);
  const say = (text, ok) => (note = { text: text || "", ok });

  const api = async (method, path, body) => {
    if (DEMO) return { ok: true, msg: "Demo: nothing is changed." };
    return method === "GET" ? { ok: true, ...(await getJSON(path)) } : postJSON(path, body);
  };
  const rulesText = (r) => Object.entries(r || {}).map(([k, v]) => `${view?.rule_fields[k] || k}: ${v.join(", ")}`).join(" · ");

  async function refresh() {
    if (DEMO) { view = view || demoSkills(); return; }
    const r = await getJSON("/api/settings/skills");
    view = r.error || !r.skills ? { error: r.error || "Skills are not available." } : r;
  }
  refresh();

  async function run(payload, after) {
    const r = await api("POST", "/api/settings/skills", payload);
    say(r.msg, r.ok);
    if (r.ok) { await refresh(); if (after) after(r); }
    return r;
  }

  async function show() {
    await tick();
    edEl?.scrollIntoView({ behavior: "smooth", block: "start" });
    firstEl?.focus();
  }

  // ---- editor ---------------------------------------------------------------------
  async function openEditor(name) {
    let d;
    if (DEMO) d = name ? { ...(view.skills.find((x) => x.name === name) || {}), body: view.template || "# Demo skill\n\nSteps…" }
                       : { name: "", description: "", rules: {}, body: view.template || "", origin: "new" };
    else {
      d = await getJSON(`/api/settings/skill${name ? `?name=${encodeURIComponent(name)}` : ""}`);
      if (d.error) { say(d.error, false); return; }
    }
    const rules = Object.fromEntries(Object.keys(view.rule_fields).map((k) => [k, ((d.rules || {})[k] || []).join(", ")]));
    ed = { mode: name ? "edit" : "new", orig: d, name: d.name || "", description: d.description || "", body: d.body || "",
      rules, origRules: { ...rules }, event: view.incidents?.[0]?.id || "", out: null };
    show();
  }
  let dirty = $derived(!!ed && ed.mode !== "versions" && (ed.description !== (ed.orig.description || "") || ed.body !== (ed.orig.body || "") ||
    Object.keys(ed.rules).some((k) => ed.rules[k].trim() !== ed.origRules[k])));

  function save() {
    const name = ed.name.trim().toLowerCase();
    run({ action: ed.mode === "new" ? "new" : "save", name, description: ed.description, body: ed.body, rules: { ...ed.rules } },
      () => openEditor(name));
  }
  function close() {
    if (dirty && !window.confirm("Close without saving?")) return;
    ed = null;
  }
  async function test(runAi) {
    if (dirty) { say(runAi ? "Save first — the AI uses the saved version." : "Save first — the test uses the saved version.", false); return; }
    if (DEMO) {
      ed.out = { ok: true, msg: `${ed.name}: rules match (Zabbix template "PostgreSQL by Zabbix agent 2")`, this_skill: ["x"], event: "48190", host: "db-01",
        facts: { zabbix_templates: ["PostgreSQL by Zabbix agent 2", "Linux by Zabbix agent"], zabbix_groups: ["Databases"], alert_words: ["Too many connections"] },
        matches: [{ name: ed.name }] };
      return;
    }
    const r = await postJSON("/api/settings/skills", { action: "test", name: ed.name, event: ed.event, ...(runAi ? { run: true } : {}) });
    ed.out = r;
    if (runAi) say(r.msg ? `${r.msg} — the result appears on the incident card.` : "", r.ok);
  }

  // ---- versions --------------------------------------------------------------------
  async function openVersions(name) {
    const r = DEMO ? { versions: [{ id: "20261222T101500Z-save", at: Date.now() / 1000 - 3600, by: "admin", action: "save", lines: 64 }] }
      : await getJSON(`/api/settings/skill/versions?name=${encodeURIComponent(name)}`);
    ed = { mode: "versions", name, versions: r.versions || [], pre: "" };
    show();
  }
  async function viewVersion(v) {
    const x = DEMO ? { description: "demo", body: "# demo" }
      : await getJSON(`/api/settings/skill/version?name=${encodeURIComponent(ed.name)}&id=${encodeURIComponent(v.id)}`);
    ed.pre = `Description: ${x.description || ""}\nRules: ${rulesText(x.rules) || "—"}\n\n${x.body || x.error || ""}`;
  }

  let on = $derived(view?.skills ? view.skills.filter((x) => x.enabled).length : 0);
</script>

<section class="set-card users-card skills-card" id="skills">
  <div class="set-head">
    <h2 class="set-title">Skills</h2>
    <span class={["set-chip", { ok: view?.writable }]}>{!view ? "…" : view.error ? "UNAVAILABLE"
      : `${on} ON${view.skills.length - on ? ` · ${view.skills.length - on} OFF` : ""}`}</span>
  </div>
  <div class="set-body">
    {#if view?.error}
      <p class="set-hint bad">{view.error}</p>
    {:else if view}
      <p class="set-hint">Skills are the AI's procedures for a kind of alert. Changes work from the next question, without a restart. Your skills and edits are kept by hydra update; every save is kept in Versions.</p>
      <div class="sk-bar">
        <button type="button" class="act-btn" title="Write a new skill (starts from a template)" onclick={() => openEditor("")}>+ New skill</button>
        {#if !view.writable}<span class="set-hint bad">runtime/skills is not writable — run hydra update</span>{/if}
      </div>
      <table class="users-tbl sk-tbl">
        <tbody>
          <tr>{#each ["Skill", "Kind", "Rules", "AI uses it", ""] as h}<th>{#if h}{h}{:else}<span class="sr-only">Actions</span>{/if}</th>{/each}</tr>
          {#each view.skills as x (x.name)}
            <tr class={x.enabled ? "" : "off"}>
              <td class="mono" title={x.description}>{x.name}</td>
              <td>{ORIGIN[x.origin] || x.origin}</td>
              <td class="sk-rl">{(rulesText(x.rules) || "— (by description)") + (x.rules_default ? "  · default" : "")}</td>
              <td><button type="button" class={["act-btn sk-toggle", { on: x.enabled }]} aria-pressed={x.enabled}
                          title={x.enabled ? "Turn off: the AI will not see this skill" : "Turn on"}
                          onclick={() => run({ action: x.enabled ? "disable" : "enable", name: x.name })}>{x.enabled ? "● On" : "○ Off"}</button></td>
              <td class="acts">
                <button type="button" class="act-btn" title="Edit text, description and rules; test on an incident" onclick={() => openEditor(x.name)}>Edit</button>
                <button type="button" class="act-btn" title="Earlier versions: view and restore" onclick={() => openVersions(x.name)}>Versions</button>
                {#if x.origin === "user"}
                  <ConfirmButton label="Delete" confirm="Confirm delete?" title="Delete (kept in Versions)" onconfirm={() => run({ action: "delete", name: x.name })} />
                {:else if x.origin === "edited"}
                  <ConfirmButton label="Restore standard" confirm="Confirm restore?" title="Throw away your changes, back to the standard text (yours stays in Versions)"
                                 onconfirm={() => run({ action: "delete", name: x.name })} />
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
      <p class={["set-hint", { bad: !note.ok }]} aria-live="polite">{note.text}</p>

      {#if ed && ed.mode === "versions"}
        <div class="sk-editor" bind:this={edEl}>
          <h3 class="sk-h">Versions: {ed.name}</h3>
          {#if !ed.versions.length}<p class="set-hint">No saved versions yet (the standard text is in git).</p>{/if}
          <table class="users-tbl">
            <tbody>
              {#each ed.versions as v (v.id)}
                <tr>
                  <td>{fmtLocal(v.at)}</td><td>{v.by}</td><td>{ACTION[v.action] || v.action}</td><td>{v.lines} lines</td>
                  <td class="acts">
                    <button type="button" class="act-btn" title="Show this version" onclick={() => viewVersion(v)}>View</button>
                    <ConfirmButton label="Restore" confirm="Confirm restore?" title="Make this version the current one (saved as a new version)"
                                   onconfirm={() => run({ action: "restore", name: ed.name, version: v.id })} />
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
          {#if ed.pre}<pre class="sk-pre">{ed.pre}</pre>{/if}
          <div class="sk-bar"><button type="button" class="act-btn" bind:this={firstEl} onclick={() => (ed = null)}>Close</button></div>
        </div>
      {:else if ed}
        <div class="sk-editor" bind:this={edEl}>
          <h3 class="sk-h">{ed.mode === "new" ? "New skill" : `Edit skill: ${ed.orig.name}`}</h3>
          {#if ed.orig.origin === "standard"}
            <p class="set-hint">This is a standard skill. Saving keeps your copy; hydra update will not overwrite it. "Restore standard" brings the original back.</p>
          {/if}
          {#if ed.mode === "new"}
            <label class="sk-field"><span class="sk-label">Name</span>
              <input placeholder="e.g. oracle_db" autocomplete="off" bind:value={ed.name} bind:this={firstEl}>
              <span class="sk-help">small letters, digits and _ (e.g. oracle_db)</span></label>
          {:else}
            <label class="sk-field"><span class="sk-label">Name</span><input value={ed.name} readonly></label>
          {/if}
          <label class="sk-field"><span class="sk-label">Description (the AI reads this to choose the skill)</span>
            {#if ed.mode === "new"}
              <textarea rows="3" placeholder="Which alerts this skill is for and what it checks. The AI chooses skills by this text." bind:value={ed.description}></textarea>
            {:else}
              <textarea rows="3" placeholder="Which alerts this skill is for and what it checks. The AI chooses skills by this text." bind:value={ed.description} bind:this={firstEl}></textarea>
            {/if}
          </label>
          <fieldset class="sk-rules">
            <legend>Rules — when the skill is named in the AI question (any one is enough; comma-separated; whole words, * = any text; empty all = no rules)</legend>
            {#if ed.orig.rules_default}<p class="sk-help">These are the default rules that come with Hydra. Change them and Save to keep your own.</p>{/if}
            {#each Object.entries(view.rule_fields) as [k, label]}
              <label class="sk-field"><span class="sk-label">{label}</span><input placeholder={RULE_HELP[k] || ""} aria-label={label} bind:value={ed.rules[k]}></label>
            {/each}
          </fieldset>
          <label class="sk-field"><span class="sk-label">Steps for the AI (Markdown: checklist, steps, verdict)</span>
            <textarea class="sk-body" rows="22" spellcheck="false" bind:value={ed.body}></textarea></label>
          <div class="sk-bar">
            <button type="button" class="act-btn primary" title="Save; the AI uses it from the next question" onclick={save}>{ed.mode === "new" ? "✓ Create skill" : "✓ Save"}</button>
            <button type="button" class="act-btn" title="Close the editor (unsaved changes are lost)" onclick={close}>Close</button>
          </div>
          {#if ed.mode !== "new"}
            <fieldset class="sk-rules sk-test">
              <legend>Test on an incident (saved version)</legend>
              <select aria-label="Incident for the test" bind:value={ed.event}>
                {#each view.incidents || [] as i (i.id)}<option value={i.id}>{`${i.id} · ${i.host} · ${i.name}`.slice(0, 110)}</option>
                {:else}<option value="">no open incidents in Hydra</option>{/each}
              </select>
              <button type="button" class="act-btn" title="Instant: does this skill match the alert? No AI." onclick={() => test(false)}>Check rules</button>
              <button type="button" class="act-btn" title="New AI analysis of this incident, told to use this skill (takes minutes on a CPU model)" onclick={() => test(true)}>▶ Run AI with this skill</button>
              {#if ed.out}
                <div class="sk-out">
                  {#if !ed.out.ok && !ed.out.facts}
                    <p class="set-hint bad">{ed.out.msg}</p>
                  {:else}
                    <p class={["set-hint", { warn: !(ed.out.this_skill && ed.out.this_skill.length) }]}>{ed.out.msg}</p>
                    <p class="sk-help">What Hydra knows about event {ed.out.event} ({ed.out.host}):</p>
                    <dl class="set-dl">
                      {#each Object.entries(ed.out.facts || {}) as [k, v]}<div class="set-item"><dt>{view.rule_fields[k] || k}</dt><dd>{v.join(", ")}</dd></div>{/each}
                    </dl>
                    {#if (ed.out.notes || []).length}<p class="sk-help">Note: {ed.out.notes.join("; ")}</p>{/if}
                    <p class="sk-help">{(ed.out.matches || []).length ? `Skills named in the AI question for this alert: ${ed.out.matches.map((m) => m.name).join(", ")}`
                      : "No skill rules match this alert — the AI picks by descriptions."}</p>
                  {/if}
                </div>
              {/if}
            </fieldset>
          {/if}
        </div>
      {/if}
    {/if}
  </div>
  <div class="set-how"><span>How the AI picks:</span>
    <code>1) your rules (Zabbix group, template, tag, inventory) name the skill in the question · 2) otherwise the AI reads the descriptions</code></div>
</section>
