<script>
  // SETTINGS (super admins): what is configured (read-only, no passwords) + users, inventory, skills, theme, backups
  import { DEMO, getJSON } from "../lib/api.js";
  import { demoSettings } from "./demo.js";
  import UsersCard from "./UsersCard.svelte";
  import InventoryCard from "./InventoryCard.svelte";
  import SkillsCard from "./SkillsCard.svelte";
  import AnomalyCard from "./AnomalyCard.svelte";
  import GroupCard from "./GroupCard.svelte";
  import WebhookCard from "./WebhookCard.svelte";
  import ThemeCard from "./ThemeCard.svelte";
  import BackupCard from "./BackupCard.svelte";

  let data = $state(null);
  (async () => { data = DEMO ? demoSettings() : await getJSON("/api/settings"); })();
</script>

<div class="set-grid" id="set-grid" aria-live="polite">
  <UsersCard />
  <InventoryCard />
  <SkillsCard />
  <AnomalyCard />
  {#if data && data.error}
    <div class="inc-empty">Settings are not available (portal API): {data.error}</div>
  {:else if data}
    {#each data.groups || [] as g (g.id)}
      <GroupCard {g} />
      {#if g.id === "zabbix"}<WebhookCard w={data.webhook} />{/if}
      {#if g.id === "general"}<ThemeCard />{/if}
    {/each}
    <BackupCard b={data.backup} s={data.standby} />
  {/if}
</div>
