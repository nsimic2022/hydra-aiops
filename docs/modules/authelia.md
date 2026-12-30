# Authelia (sign-in)

[← Modules](../MODULES.md)

## What it does

Authelia signs users in once for every Hydra page (SSO). It checks the password against **Active Directory**
(LDAPS, or LDAP with StartTLS). Without AD, it checks the **local accounts** that super admins manage in Settings →
Users. It knows the user's **groups** and decides who may open what:

| Group (`.env`) | Default | May |
|---|---|---|
| `LDAP_USERS_GROUP` | `Hydra-Users` | the portal, Keep, Superset, NetBox, Zammad |
| `LDAP_ADMINS_GROUP` | `Hydra-Admins` | the above + Settings and the admin tasks |
| `HYDRA_SUPERADMINS_GROUP` | `Hydra-SuperAdmins` | the above + the portal's Settings, Users, inventory import and downloads (the media type with the API key) |

**Two-factor sign-in** (TOTP, e.g. Google Authenticator) is optional: `HYDRA_2FA` = `off`, `admin` (admin paths) or
`all`. Failed sign-ins are rate limited: 5 tries in 2 minutes, then a 15-minute ban.

## Where it lives

| | |
|---|---|
| Container | `authelia` (image `AUTHELIA_IMAGE`), port 9091 (internal) |
| Networks | `hydra_edge` (Traefik, AD), `hydra_internal` (PostgreSQL, Redis) |
| Files | `config/authelia/configuration.yml` (Go templates: `env`, `secret`), `runtime/authelia/users.yml` (local accounts; Authelia reloads it on change) |
| Data | PostgreSQL database `authelia` (2FA devices, encrypted with `authelia_storage_encryption_key`); sessions in Redis |
| Secrets | `authelia_jwt_secret`, `authelia_session_secret`, `authelia_storage_encryption_key`, `pg_authelia_password`, `redis_password`, `ldap_bind_password` |

## How it talks to the rest

| Direction | Peer | How |
|---|---|---|
| in | Traefik | forward-auth for every request: answers OK with `Remote-User`, `Remote-Groups`, `Remote-Name`, `Remote-Email`, or sends the user to `auth.<domain>` |
| in | browsers | the sign-in page `auth.<domain>` |
| out | Active Directory | LDAPS 636 / LDAP + StartTLS, bind with the service account, group lookup every 5 minutes |
| out | PostgreSQL, Redis | its storage and sessions |
| shared file | portal | the portal writes `users.yml` (local accounts, below its marker), and Authelia only reads it |

## Rules

* **Deny by default.** `default_policy: deny`; every domain and path that is allowed is listed.
* **Admin paths are protected twice.** Authelia allows `/settings`, `/api/settings*`, `/api/users*`,
  `/api/inventory*` and `/downloads/*` only to super admins (with 2FA when `HYDRA_2FA` is `admin` or `all`), and
  the portal checks the role again.
* **`/internal/*` is denied for browsers.** Those paths are only for Keep and `hydra` commands, with the API key.
* **Passwords are changed in AD**, not in Hydra (`password_reset: disable`). Local accounts get a one-time password
  from the portal.
* **The session** ends after 1 hour without activity.

## Configuration

`LDAP_*`, `HYDRA_2FA`, `HYDRA_SUPERADMINS_GROUP`, `HYDRA_DOMAIN`
([CONFIGURATION.md](../CONFIGURATION.md#8-authelia-sso-ad-2fa)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; `hydra logs authelia` |
| Lost 2FA phone | `hydra 2fa reset <user>`; registration code: `hydra 2fa code` |
| Local admin locked out | `hydra admin-reset` |
| Any other lost password | [TROUBLESHOOTING.md §65](../TROUBLESHOOTING.md#65-a-password-is-lost-which-command-helps) |
| Backup | the `authelia` database (2FA phones) and `runtime/authelia` are in `hydra backup` |

The usual problems are in [TROUBLESHOOTING.md](../TROUBLESHOOTING.md):

- 5 (keeps restarting);
- 11–14 (sign-in);
- 44 (2FA);
- 54 (local users).

## Tests

* **security:** Authelia denies by default and protects the admin paths; every browser route goes through it; the
  `users.yml` file cannot be injected (logic test).
* **golden:** the Users routes with Authelia's headers.
