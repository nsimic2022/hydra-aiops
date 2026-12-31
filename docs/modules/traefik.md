# Traefik (entry)

[← Modules](../MODULES.md)

## What it does

Traefik is the only way into Hydra from the network for web traffic:

* It terminates **TLS** on 443 and redirects 80 to 443.
* It **routes** by host name: `portal.`, `auth.`, `superset.`, optionally `netbox.`, and `keep-api.` (only the webhook of media types made before 2.0)
  under `HYDRA_DOMAIN`.
* It asks **Authelia** for every page whether the user is signed in, and passes on the user and groups
  (forward-auth).
* It **removes identity headers** (`Remote-*`) that a client sends, so nobody can pretend to be someone else.
* It lets the **Zabbix webhook** through only from Zabbix IPs, only to `/alerts/event/zabbix`, only as POST,
  and with a rate limit.

## Where it lives

| | |
|---|---|
| Container | `traefik` (image `TRAEFIK_IMAGE`, Traefik v3) |
| Published ports | **80, 443** |
| Networks | `hydra_edge` |
| Files | `config/traefik/traefik.yml` (static: entry points, timeouts, no dashboard, no Docker socket), `config/traefik/dynamic.yml` (routes, middlewares, TLS; Go templates with `env "HYDRA_DOMAIN"`) |
| Certificates | `certs/` (server certificate and key; `certs/trusted` for internal CAs) |

## How it talks to the rest

| Direction | Peer | How |
|---|---|---|
| in | browsers | HTTPS 443 (80 → redirect) |
| in | Zabbix | HTTPS 443, `portal.<domain>/alerts/zabbix` (older: `/webhook/zabbix`, `keep-api.<domain>/alerts/event/zabbix`) |
| out | Authelia | `http://authelia:9091/api/authz/forward-auth-session` |
| out | portal, intake, netbox, superset | plain HTTP on internal Docker networks |

## Rules

* **The only web entry** ([R1](../MODULES.md#2-rules-that-hold-for-every-module)). No other service has a route
  or a published web port. HolmesGPT and Vector's internal ports have no route on purpose.
* **Every browser route** has the middlewares `strip-identity-headers`, `authelia` and `security-headers`. The
  sign-in page itself has no `authelia`.
* **The webhook routes** (router `zabbix-webhook`: `portal.<domain>/alerts/zabbix` and `/webhook/zabbix`; router
  `legacy-zabbix-webhook`: `keep-api.<domain>/alerts/event/zabbix`; POST only, all → hydra-intake) have
  `strip-identity-headers`, `zabbix-only` (IP allowlist from `ZABBIX_SOURCE_CIDRS`; empty = closed except for the
  host itself) and `webhook-ratelimit`, no `authelia`: the key `zabbix_webhook_key` is checked by hydra-intake.
* **No Docker socket, no dashboard, no update checks, no telemetry.**
* **Long answers are allowed.** `writeTimeout` is 3600 s, because an AI chat answer is one long stream (queue +
  `AI_MAX_RUN_MINUTES`).
* **Access logs drop headers**, because headers may contain tokens.

## Configuration

`HYDRA_DOMAIN`, `ZABBIX_SOURCE_CIDRS`, `NETBOX_MODE`, the certificate
in `certs/` ([CONFIGURATION.md](../CONFIGURATION.md#7-traefik-entry-tls)).

## Maintenance

| Task | How |
|---|---|
| Health | `hydra status`; healthcheck `traefik healthcheck --ping` (127.0.0.1:8082, not published) |
| Logs | `hydra logs traefik` (access log on stdout) |
| New certificate | replace the files in `certs/`; the file provider watches the folder |
| A new web page | a router in `dynamic.yml` with the three middlewares; a security test checks this |

The usual problems are TROUBLESHOOTING 8–10: no GUI, no DNS, certificate warnings.

## Tests

* **security:** only the edge publishes ports; every browser route strips identity headers and uses Authelia; no
  route to HolmesGPT or Vector's internal ports; the webhook is only for Zabbix and only its path; strict CSP and
  security headers.
* **static:** the YAML parses.
