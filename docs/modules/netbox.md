# NetBox (source of truth, optional)

[← Modules](../MODULES.md)

## What it does

NetBox is the source of truth for the data center: devices, interfaces, IP addresses, VLANs and cabling.
HolmesGPT reads it during an investigation, for example to find what is on the other end of a link that went down,
or which devices share a rack.

There are two ways to run it, chosen in `install.sh`:

| `NETBOX_MODE` | What |
|---|---|
| `local` | containers `netbox` + `netbox-worker` on the Hydra server (profile `localnetbox`), page `netbox.<domain>` |
| `external` | an existing NetBox (`NETBOX_URL`); Hydra only reads it with a token |

Without a filled NetBox (or without a token for HolmesGPT), the inventory ([inventory.md](inventory.md)) covers where
a host is and what it runs.

## Where it lives

| | |
|---|---|
| Containers | `netbox` (port 8080), `netbox-worker` (`rqworker`), image `NETBOX_IMAGE` (NetBox 4.7, netbox-docker) |
| Networks | `hydra_edge`, `hydra_internal` |
| Files | `config/netbox/extra.py` (login required, everyone signed in may read, only admins may change) |
| Data | PostgreSQL database `netbox`; Redis (queue, cache); volumes `netbox_media`, `netbox_reports`, `netbox_scripts` |
| Secrets | `pg_netbox_password`, `redis_password`, `netbox_secret_key`, `netbox_api_token_pepper`; for HolmesGPT `netbox_ro_token` |

## How it talks to the rest

| Direction | Peer | How | Auth |
|---|---|---|---|
| in | browsers (local) | through Traefik | Authelia headers (`REMOTE_AUTH_BACKEND`); admins = `REMOTE_AUTH_SUPERUSER_GROUPS` |
| in | holmes | `GET <NETBOX_URL>/api/*` | `netbox_ro_token` (v2 token of `hydra-holmes`, "Write enabled" off, "Can view" only) |
| in | portal | status probe | — |
| out | postgres, redis | TCP | its passwords |

## Rules

* **Read-only for the AI** ([R4](../MODULES.md#2-rules-that-hold-for-every-module)): `GET` only in the HolmesGPT
  tool, a token without write rights, and the tool forces its own `Authorization` header.
* **Login required** for the page and the API. Signed-in users may read everything; changes only by admins or
  users an admin gives permissions.

## Configuration

`NETBOX_MODE`, `NETBOX_URL`, `NETBOX_WEB_URL`, `NETBOX_VERIFY_SSL` ([CONFIGURATION.md](../CONFIGURATION.md),
"NetBox"). The token for HolmesGPT is entered in option 4.

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; the first start takes 5–10 minutes (migrations) |
| Unhealthy / worker does not start | TROUBLESHOOTING 6 |
| Backup | local NetBox: PostgreSQL `netbox` and the media volume are in `hydra backup` |

## Tests

* **security:** the HolmesGPT NetBox tool allows only `GET`; every browser route goes through Authelia.
