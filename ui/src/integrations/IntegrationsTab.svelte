<script>
  // INTEGRATIONS: who is told about an analysed alert (notify.conf on the server), the webhooks to other tools,
  // what was sent (delivery log) and a CSV export. Read-only here: changes are made on the server (hydra notify …).
  import Pager from "../Pager.svelte";
  import { DEMO, getJSON } from "../lib/api.js";
  import { clock } from "../lib/logrows.js";
  import { demoIntegrations } from "./demo.js";

  let { visible = false } = $props();
  let d = $state(null);
  let only = $state("all");          // all | failed | email | webhook
  let page = $state(0);
  let size = $state(10);
  let days = $state("7");

  async function load() { d = DEMO ? demoIntegrations() : await getJSON("/api/integrations"); }
  $effect(() => {
    if (!visible) return;
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  });

  let emailRules = $derived((d?.rules || []).filter((r) => r.kind === "email"));
  let hookRules = $derived((d?.rules || []).filter((r) => r.kind === "webhook"));
  let log = $derived((d?.deliveries || []).filter((x) => only === "all" || (only === "failed" ? !x.ok : x.channel === only)));
  let shown = $derived(log.slice(page * size, (page + 1) * size));
  let nFailed = $derived((d?.deliveries || []).filter((x) => !x.ok).length);
</script>

<div class="set-grid integ" id="integ">
  {#if d && d.error}
    <div class="inc-empty">Integrations are not available (portal API): {d.error}</div>
  {:else if d}
    <section class="set-card" id="integ-email">
      <div class="set-head">
        <h2 class="set-title">Email rules</h2>
        <span class={["set-chip", { ok: d.smtp && !d.errors.length }]}>{!d.smtp ? "SMTP NOT SET UP" : d.errors.length ? `${d.errors.length} LINE(S) WRONG` : `${emailRules.length} RULE(S)`}</span>
      </div>
      <div class="set-body">
        {#if emailRules.length}
          <table class="users-tbl integ-tbl">
            <thead><tr><th>Line</th><th>From level</th><th>Host group</th><th>Host</th><th>When</th><th>To</th></tr></thead>
            <tbody>
              {#each emailRules as r (r.line)}
                <tr><td class="mono">{r.line}</td><td>{r.level}</td><td>{r.group}</td><td>{r.host}</td><td>{r.when}</td><td class="mono">{r.to.join(", ")}</td></tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="set-hint">No email rules yet: every analysed alert goes to MAIL_TO.</p>
        {/if}
        {#each d.errors as e}<p class="set-hint bad">! {e} — this line is left out, the others count.</p>{/each}
        <dl class="set-dl">
          <div class="set-item"><dt>When no rule matches (MAIL_TO)</dt><dd class={d.mail_to.length ? "" : "empty"}>{d.mail_to.join(", ") || "nobody — set MAIL_TO"}</dd></div>
          <div class="set-item"><dt>Load test alerts (LOADTEST_EMAIL)</dt><dd class={d.loadtest_email.length ? "" : "empty"}>{d.loadtest_email.join(", ") || "nobody"}</dd></div>
        </dl>
        <p class="set-hint">Every rule that matches an alert counts: the email goes to all their addresses together.</p>
      </div>
      <div class="set-how"><span>On the server:</span><code>hydra notify edit</code><code>hydra notify plan high web01</code><span>{d.file}</span></div>
    </section>

    <section class="set-card" id="integ-webhooks">
      <div class="set-head">
        <h2 class="set-title">Webhooks</h2>
        <span class={["set-chip", { ok: d.webhooks.length && !hookRules.some((r) => r.missing) }]}>{d.webhooks.length ? `${d.webhooks.length} WEBHOOK(S)` : "NONE"}</span>
      </div>
      <div class="set-body">
        {#if d.webhooks.length || hookRules.length}
          <table class="users-tbl integ-tbl">
            <thead><tr><th>Name</th><th>Server</th><th>Format</th><th>Rules</th></tr></thead>
            <tbody>
              {#each d.webhooks as w (w.name)}
                <tr><td class="mono">{w.name}</td><td class="mono">{w.server}</td><td>{w.format}</td>
                  <td>{hookRules.filter((r) => r.name === w.name).map((r) => `from ${r.level}, ${r.group}, ${r.when}`).join(" · ") || "not used in a rule"}</td></tr>
              {/each}
              {#each hookRules.filter((r) => r.missing) as r (r.line)}
                <tr class="stale"><td class="mono">{r.name}</td><td colspan="3">line {r.line} uses it, but it is not added: hydra notify webhook add {r.name}</td></tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="set-hint">No webhooks. A webhook sends every matching analysed alert to another tool: a chat channel (Mattermost, Slack, Rocket.Chat, Teams), a ticket system, a SIEM.</p>
        {/if}
        <p class="set-hint">The addresses are kept as a secret on the server (they often carry a token); only the server name is shown.</p>
      </div>
      <div class="set-how"><span>On the server:</span><code>hydra notify webhook add &lt;name&gt;</code><code>hydra notify test &lt;name&gt;</code></div>
    </section>

    <section class="set-card" id="integ-log">
      <div class="set-head">
        <h2 class="set-title">Delivery log</h2>
        <span class={["set-chip", { ok: !nFailed }]}>{nFailed ? `${nFailed} NOT SENT` : "ALL SENT"}</span>
        <div class="integ-filter" role="group" aria-label="Show">
          {#each [["all", "All"], ["failed", "Not sent"], ["email", "Email"], ["webhook", "Webhook"]] as [k, label]}
            <button type="button" class={["pg-btn", { on: only === k }]} aria-pressed={only === k} onclick={() => { only = k; page = 0; }}>{label}</button>
          {/each}
        </div>
      </div>
      <div class="set-body">
        {#if shown.length}
          <table class="users-tbl integ-tbl" id="integ-log-tbl">
            <thead><tr><th>Time</th><th>Channel</th><th>To</th><th>Alert</th><th>Result</th></tr></thead>
            <tbody>
              {#each shown as x, i (`${x.t}-${x.channel}-${x.to}-${i}`)}
                <tr class={{ stale: !x.ok }}>
                  <td class="mono">{clock(x.t)}</td><td>{x.channel}</td><td class="mono">{x.to || "—"}</td>
                  <td>{x.severity ? `${x.severity} · ` : ""}{x.host}{x.event ? ` · event ${x.event}` : ""}</td>
                  <td>{x.ok ? "✓" : "✗"} {x.detail}</td>
                </tr>
              {/each}
            </tbody>
          </table>
          <Pager bind:page bind:size total={log.length} id="integ-pager" what="deliveries" />
        {:else}
          <p class="set-hint">Nothing {only === "all" ? "sent yet" : "of this kind"}.</p>
        {/if}
        <p class="set-hint">Email "accepted by the SMTP server" = the mail server took it; whether it reached the inbox only the mail server knows.</p>
      </div>
      <div class="set-how"><span>Test:</span><code>hydra test email &lt;address&gt;</code><code>hydra notify test &lt;webhook&gt;</code></div>
    </section>

    <section class="set-card" id="integ-export">
      <div class="set-head"><h2 class="set-title">Export</h2></div>
      <div class="set-body">
        <div class="integ-export">
          <label for="integ-days">Incidents of the last</label>
          <select id="integ-days" bind:value={days}>
            {#each ["1", "7", "30", "90"] as n}<option value={n}>{n} {n === "1" ? "day" : "days"}</option>{/each}
          </select>
          <a class="act-btn" id="integ-csv" href={`/api/export/incidents.csv?days=${days}`} download>Download CSV</a>
        </div>
        <p class="set-hint">One row per Zabbix event: times (UTC), status, level, host, problem and the newest AI analysis. Opens in Excel.</p>
      </div>
      <div class="set-how"><span>Read-only:</span><span>nothing is changed in Hydra or Zabbix</span></div>
    </section>
  {/if}
</div>
