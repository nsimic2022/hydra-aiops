# Skills (investigation procedures)

[← Modules](../modules.md)

## What it does

A skill is a written procedure for one kind of alert, for example L2/L3 network triage, a full disk, a Linux
server, PostgreSQL or power and cooling. It tells HolmesGPT:

- which steps to take, in which order;
- which read-only queries to use;
- what a complete answer must contain.

There are 16 standard skills. Super admins can edit them, add new ones or turn them off in **Settings → Skills**,
and every save is kept as a version.

For every alert the portal chooses the matching skills by **rules**: Zabbix host groups, templates, tags, words
in the alert name and the inventory. It names them in the AI question ("load these first"). HolmesGPT also sees
the whole list and may pick another one when the evidence points elsewhere.

## Where it lives

| Path | What | Written by |
|---|---|---|
| `config/holmes/skills/<name>/SKILL.md` | standard skills (from git, replaced by `hydra update`) | git |
| `config/holmes/skills/rules.default.json` | default matching rules of the standard skills | git |
| `runtime/skills/user/<name>/SKILL.md` | skills made or edited in the portal (kept by `hydra update`) | portal |
| `runtime/skills/versions/<name>/*.json` | every saved version: who, when, what | portal |
| `runtime/skills/state.json` | which skills are off; the rules per skill (they win over the defaults) | portal |
| `runtime/skills/active/<name>/SKILL.md` | what HolmesGPT reads: standard + user, minus the ones turned off | portal |

Code: `config/portal/skills_store.py` (storage, versions, active folder) and `config/portal/skills_api.py` (facts
about an alert, rule matching, the background loop). HolmesGPT mounts `runtime/skills/active` read-only at
`/etc/holmes/skills`.

## How it talks to the rest

```
Zabbix alert ─► intake ─► portal: alert_facts(host, ip, event, name)
                 ├─ Zabbix (read-only): host groups, templates, tags of the host
                 └─ inventory: role, OS, cluster, application
              skill_hint(facts) ─► "## Skills for this alert" in the AI question
HolmesGPT ─► reads runtime/skills/active/<name>/SKILL.md when it uses a skill (fetch_skill)
```

HolmesGPT builds its skill list for every question, so a change is live without a restart. The portal's
`skills` loop rebuilds the active folder within a minute after `hydra update` or an edit.

## Rules

* **One structure for every skill** (checked by a static test): front matter `name` + `description`, then Goal,
  Input, Workflow (Step 0 first), checklist and the Verdict line.
* **Skills are read-only procedures.** They may only name the read-only tools (`zabbix_request` with `*.get`,
  `netbox_request` with GET, `hydra-clickhouse` with SELECT). They never propose an automatic change.
* **Only the portal writes `runtime/skills`.** HolmesGPT only reads the active folder.
* **Rules are whole words, case-insensitive.** `*` means any text. Every default rule must point to an existing
  skill (static test).
* **Size:** a skill is about 2,000 tokens. With a small context (`AI_MAX_CONTEXT=16384`) two skills plus the alert
  fill most of it. Keep skills short, or raise the context.

## Configuration

Settings → Skills has the editor, the rules, versions and restore, a dry run ("which skills would this alert
get?") and turning a skill off. There are no `.env` keys.

## Maintenance

| Task | How |
|---|---|
| Change a standard skill | in the portal (kept as your version), or in git (`config/holmes/skills/`) for everyone |
| Back to the standard | Settings → Skills → restore the standard version |
| A change has no effect | TROUBLESHOOTING 56; check that the skill is on and that the dry run matches |
| Backup | `runtime/` is in `hydra backup` |

## Tests

* **static:** every skill has the agreed structure, and the default rules point to existing skills.
* **logic:** whole words, wildcards and tags; the default rules pick the right skill; save, versions and restore; a
  wildcard rule cannot hang the matcher (ReDoS).
* **golden:** the skill routes of Settings.
