<script>
  // Users (super admins): local accounts, roles, new and reset passwords (shown ONCE); own password inline
  import { DEMO, getJSON, act } from "../lib/api.js";
  import { demoUsers } from "./demo.js";
  import ConfirmButton from "../ConfirmButton.svelte";

  const ROLES = [["superadmin", "Super admin", "everything + Settings and Users"],
                 ["admin", "Admin", "incidents, AI, Dismiss"],
                 ["user", "User", "incidents and AI, no Dismiss"]];
  let d = $state(null);
  let note = $state({ text: "", ok: true, password: "" });
  let changing = $state(false);
  let pw = $state({ old: "", new: "" });
  let add = $state({ username: "", displayname: "", email: "", role: "admin" });
  let oldEl = $state(null);

  async function refresh() {
    const r = DEMO ? demoUsers() : await getJSON("/api/users");
    d = r;
  }
  refresh();

  function say(r) { note = { text: r.msg || "", ok: r.ok, password: r.password || "" }; }
  async function run(body) {
    const r = DEMO ? { ok: true, msg: "Demo: nothing is changed.", password: body.action === "add" || body.action === "reset" ? "Demo-Pass-123" : undefined }
      : await act("/api/users", body);
    say(r);
    if (r.ok) refresh();
  }
  async function changeOwn(ev) {
    ev.preventDefault();
    const r = DEMO ? { ok: true, msg: "Demo: nothing is changed." } : await act("/api/me/password", { old: pw.old, new: pw.new });
    say(r);
    if (r.ok) { changing = false; pw = { old: "", new: "" }; }
  }
  function addUser(ev) {
    ev.preventDefault();
    run({ action: "add", username: add.username.trim().toLowerCase(), displayname: add.displayname.trim(), email: add.email.trim(), role: add.role });
    add = { username: "", displayname: "", email: "", role: add.role };
  }
  $effect(() => { if (changing && oldEl) oldEl.focus(); });
  let chip = $derived(!d ? "…" : d.error ? "UNAVAILABLE" : d.mode === "ad" ? "ACTIVE DIRECTORY" : `${(d.users || []).length} LOCAL ACCOUNTS`);
</script>

<section class="set-card users-card">
  <div class="set-head">
    <h2 class="set-title">Users</h2>
    <span class={["set-chip", { ok: d && !d.error }]}>{chip}</span>
  </div>
  <div class="set-body">
    {#if d && d.error}
      <p class="set-hint bad">{d.error}</p>
    {:else if d && d.mode === "ad"}
      <p class="set-hint">Users and passwords are managed in Active Directory. Roles come from these AD groups:</p>
      <dl class="set-dl">
        {#each [["superadmin", "Super admins"], ["admin", "Admins"], ["user", "Users"]] as [k, label]}
          <div class="set-item"><dt>{label}</dt><dd>{(d.groups || {})[k] || "—"}</dd></div>
        {/each}
      </dl>
    {:else if d}
      <table class="users-tbl">
        <tbody>
          <tr>{#each ["User", "Name", "Role", "State", "Password", ""] as h}<th>{#if h}{h}{:else}<span class="sr-only">Actions</span>{/if}</th>{/each}</tr>
          {#each d.users || [] as u (u.username)}
            <tr class={u.disabled ? "off" : ""}>
              <td class="mono" title={u.builtin ? "Made by the installer; its first password is in secrets/authelia_local_admin_password" : undefined}>{u.username}</td>
              <td>{u.displayname || ""}</td>
              <td>
                {#if u.builtin}Super admin{:else}
                  <select aria-label="Role of {u.username}" value={u.role || "admin"} onchange={(ev) => run({ action: "role", username: u.username, role: ev.currentTarget.value })}>
                    {#each ROLES as [v, label]}<option value={v}>{label}</option>{/each}
                  </select>
                {/if}
              </td>
              <td>{u.disabled ? "disabled" : "active"}</td>
              <td class="pw-cell" title={u.username !== d.me && u.builtin ? "Only this user can change it (Change, when signed in as this user)" : undefined}>
                {#if u.username === d.me}
                  {#if changing}
                    <form class="pw-inline" onsubmit={changeOwn}>
                      <input type="password" autocomplete="current-password" placeholder="current password" required aria-label="Current password" bind:value={pw.old} bind:this={oldEl}>
                      <input type="password" autocomplete="new-password" placeholder="new password (min. 10)" minlength="10" required aria-label="New password" bind:value={pw.new}>
                      <button type="submit" class="act-btn primary">Save</button>
                      <button type="button" class="act-btn" onclick={() => { changing = false; pw = { old: "", new: "" }; }}>Cancel</button>
                    </form>
                  {:else}
                    <button type="button" class="act-btn" title="Change your password" onclick={() => (changing = true)}>Change</button>
                  {/if}
                {:else if u.builtin}—{:else}
                  <button type="button" class="act-btn" title="Make a new password (shown once)" onclick={() => run({ action: "reset", username: u.username })}>Reset</button>
                {/if}
              </td>
              <td class="acts">
                {#if !u.builtin}
                  <button type="button" class="act-btn" title={u.disabled ? "Allow sign-in again" : "Block sign-in, keep the account"}
                          onclick={() => run({ action: u.disabled ? "enable" : "disable", username: u.username })}>{u.disabled ? "Enable" : "Disable"}</button>
                  <ConfirmButton label="Delete" confirm="Confirm delete?" title="Delete the account (second click confirms)"
                                 onconfirm={() => run({ action: "delete", username: u.username })} />
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
      <form class="user-add" onsubmit={addUser}>
        <input placeholder="username (e.g. ana.p)" required aria-label="Username" bind:value={add.username}>
        <input placeholder="full name" aria-label="Full name" bind:value={add.displayname}>
        <input placeholder="email (optional)" type="email" aria-label="Email" bind:value={add.email}>
        <select aria-label="Role" bind:value={add.role}>{#each ROLES as [v, label]}<option value={v}>{label}</option>{/each}</select>
        <button type="submit" class="act-btn">+ Add user</button>
      </form>
      {#if note.password}
        <div class="pw-once"><span>Password (shown only now — give it to the user; they change it in Settings → Users → Change, or ask you to Reset it):</span><code>{note.password}</code></div>
      {/if}
      <p class={["set-hint", { bad: !note.ok }]} aria-live="polite">{note.text}</p>
    {/if}
  </div>
  <div class="set-how">
    {#if d && d.mode === "ad"}
      <span>Add someone:</span><code>put the AD account into one of the groups (Hydra sees it within 5 min)</code>
    {:else}
      <span>Roles:</span><code>{ROLES.map(([, label, what]) => `${label} — ${what}`).join(" · ")}</code>
    {/if}
  </div>
</section>
