# Operations (install, update, commands, backup)

[← Modules](../modules.md)

## What it does

The scripts that install, run and look after Hydra on the server:

| Script | What |
|---|---|
| `install.sh` | the guided installer, run as `hydra install`. Options: 1 install / change settings, 2 offline bundle, 3 status, 4 setup after install, `update`. It writes `.env`, generates the secrets, renders configs, applies the ClickHouse schema and starts the containers |
| `hydra` | the everyday command (installed as `/usr/local/bin/hydra`): status, logs, errors, `update`, `ai`, `zabbix`, `test`, `selftest`, `paste`, `backup`, `loadtest`, `2fa` … (`hydra` alone lists them) |
| `backup.sh` | `hydra backup`, `hydra restore`, `hydra backup list`, `hydra backup verify`; nightly at 02:17 with `BACKUP_DAILY=true`, and before every `hydra update` |
| `standby.sh` | `hydra standby`: a second Hydra server that keeps a fresh copy and is started by hand (`setup`, `allow`, `pull`, `promote`, `off`) |
| `diag.sh` | `hydra diag`: full diagnostics with a report in `diag/` (secrets masked) |
| `testlinks.sh` | `hydra test links [--ai]`: every link between the tools with real read-only calls |
| `lib/common.sh` | shared shell helpers (colours, `.env` reading, ClickHouse admin client) |
| `lib/smtp_test.py` | `hydra test email`: one test email from the portal (it sends the real ones) |
| `paste/cmd.sh` | `hydra paste`: prepared long commands from git, shown first and run only after confirmation |
| `versions.env` | every image version, pinned |
| `offline-bundle/` | what `hydra bundle` puts together for an air-gapped server (images, models) |

## Where it lives

The installation is a folder (default `/opt/hydra-aiops`). Everything that is local stays out of git:

| Path | What | In git? |
|---|---|---|
| `.env` | all settings (no passwords) | no |
| `secrets/` | one file per secret (folder 700, files 644 for the containers) | no |
| `certs/` | server certificate; `certs/trusted/` internal CAs | no |
| `runtime/` | rendered configs and data the portal owns (`keep/workflows`, `authelia/users.yml`, `skills`, `portal`, `backup`, `loadtest`) | no |
| `models/` | local models | no |
| `diag/` | diagnostics reports and `hydra paste` logs | no |

## How it talks to the rest

The scripts drive Docker Compose (`docker compose --project-directory <folder> --env-file .env`, project `hydra-aiops`) and use the same keys as the services:

- `hydra ai` calls the portal's `/internal/ai` with `holmes_api_key`;
- `hydra zabbix sync` calls `/internal/zabbix/sync`;
- `hydra test zabbix` calls Zabbix with the read-only token;
- `hydra loadtest report` runs the report script inside the portal container.

## Rules

* **`hydra update` keeps everything local:** `.env` (extra keys too), secrets, certificates, `runtime/`. It makes a
  backup first, pulls git, applies the schema, renders the configs and restarts what changed.
* **Secrets are generated, never typed into `.env`** ([R9](../modules.md#2-rules-that-hold-for-every-module)). The
  installer asks for the ones only a person knows: the Zabbix token, the AD password, the SMTP password. It reads
  them hidden and stores them in `secrets/`.
* **The backup contains passwords.** It is `chmod 600` in a root-only folder (`BACKUP_DIR`). Copy it to a second,
  offline place.
* **`hydra paste` never runs without showing.** It prints the commands from git and asks before running.
* **Nothing is installed on the server without asking.** Tools that are missing are reported, not installed.

## Configuration

`BACKUP_DIR`, `BACKUP_KEEP`, `BACKUP_DAILY`, `BACKUP_CLICKHOUSE_LOGS`, `MEM_*`
([configuration.md](../configuration.md)).

## Maintenance

| Task | How |
|---|---|
| Daily | `hydra status`; `hydra errors` |
| Get fixes | `hydra update`, then `hydra selftest` (TROUBLESHOOTING 21) |
| Backup / restore | `hydra backup`, `hydra backup verify`, `hydra restore <file>` (TROUBLESHOOTING 43) |
| Standby server | `hydra standby` (install.md §17) |
| What is in a backup | `.env`, `secrets/`, `certs/`, `runtime/`; PostgreSQL; small Docker volumes; local ClickHouse: every Hydra table except `logs` (+ `logs` with `BACKUP_CLICKHOUSE_LOGS`) |
| Move the folder | `hydra move <folder>` |
| Report a problem | `hydra diag`, then send the report (secrets are masked) |

## Tests

* **static:** every shell script parses and has no shellcheck warnings; no secret files tracked; `.gitignore`
  protects `secrets/` and `.env`; no password literals; docs mention only existing files.
* **security:** secrets are files from `secrets/`; no password values in the environment.
