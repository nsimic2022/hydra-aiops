# Zammad: helpdesk for NOC, L1, L2, L3 and customers (optional)

[← Modules](../MODULES.md)

## What it does

[Zammad](https://zammad.org) is an open source helpdesk (AGPL-3.0, used unchanged). With the module on, every
incident Hydra receives becomes a ticket, and Zammad's own rules decide who handles it and who is told:

1. A **new Zabbix problem** at or above `ZAMMAD_TICKET_SEVERITY` (default High and Disaster) opens **one
   ticket**, within seconds, before the AI starts. Load test hosts and Zabbix test messages never get one.
2. **Group:** the Zabbix tag `team` (for example `team=L2`), or `ZAMMAD_DEFAULT_GROUP` (NOC).
   **Customer:** the Zabbix tag `customer` names the Zammad organization (for example `customer=Acme`); without
   it the ticket belongs to the organization **Internal**.
3. The first article is an **internal note**: alert, host and IP, level, time, Zabbix event, environment, and the
   links to Zabbix and Hydra.
4. When the **AI analysis** ends, Hydra adds it as another internal note (a re-analysis from the portal too). A
   failed analysis also gets a note, so the team triages by hand.
5. When **Zabbix resolves** the problem, a note says so. People close the ticket in Zammad.
6. **Customers** hear from Zammad only if their organization has a **Contract** (24/7, business hours or license
   only) and a contact person (a Zammad user in that organization):
   * a short email when the ticket opens ("we detected a problem, your ticket number is …"), which they can
     answer;
   * if the organization has **Customer gets AI summary = yes**: the *Summary* part of the analysis, with IP
     addresses removed. **The full analysis never goes to a customer**: it describes internal systems.
7. Everything else is Zammad's: **SLAs** per contract with their **calendars** (business hours, holidays),
   escalation, notifications to the agents of a group, overviews and reports. Admins change all of it in Zammad,
   without Hydra.

Hydra's own email to the L2/L3 list (`MAIL_TO`) stays as before and names the ticket. Leave `MAIL_TO` empty if
Zammad's notifications are enough.

### What Hydra prepares in Zammad

At every start the service `zammad-hydra-setup` creates what is missing (it never overwrites admins' changes):

| What | Details |
|---|---|
| First admin | `admin@<domain>`, password in `secrets/zammad_admin_password` |
| Hydra's account | `hydra@<domain>`, agent in all four groups (the portal opens tickets with it) |
| Groups | **NOC**, **L1**, **L2**, **L3** |
| Organization | **Internal** with the customer `monitoring@<domain>` (tickets without a customer) |
| Organization fields | **Contract** (Maintenance 24/7, Maintenance business hours, License only, No contract), **Customer gets AI summary** (yes / no) |
| Calendars | **24/7** and **Business hours** (Mon–Fri 08:00–16:00, `ZAMMAD_TIMEZONE`) |
| SLAs | **Hydra: maintenance 24/7** (first response 15 min, solution 4 h) and **Hydra: maintenance business hours** (1 h, 8 h), chosen by the organization's Contract |
| Overview | **Hydra incidents**: open tickets Hydra opened |
| Outgoing mail | Hydra's SMTP settings (`SMTP_*`, `MAIL_FROM`) for Zammad's notifications |

## Where it lives

| | |
|---|---|
| Containers | `zammad-init` (database, search index; ends), `zammad-hydra-setup` (Hydra's starter settings; ends), `zammad-railsserver`, `zammad-scheduler`, `zammad-websocket`, `zammad-nginx`, `zammad-elasticsearch`, `zammad-memcached` (profile `zammad`) |
| Page | `https://zammad.<domain>`: first the Hydra sign-in (Authelia), then the Zammad account |
| Files | `config/zammad/entrypoint.sh` (passwords from Docker Secrets), `config/zammad/hydra_setup.rb` (starter settings) |
| Portal code | `config/portal/zammad_tickets.py` (tickets, notes, customer emails; one call at a time) |
| Data | PostgreSQL database `zammad` (own account), Redis database 5, volumes `zammad_storage` (attachments; in the backup) and `zammad_es` (search index; rebuilt by itself) |
| Event → ticket | `runtime/portal/zammad-tickets.json` (kept 120 days; in the backup) |
| Secrets | `pg_zammad_password`, `zammad_admin_password`, `zammad_hydra_password`, `redis_password`, `smtp_password` |
| Memory | about 6 GB in total; Elasticsearch 2 GB of it (`MEM_ZAMMAD_*`, `ZAMMAD_ES_JAVA_OPTS`) |

## How it talks to the rest

| Direction | Peer | How |
|---|---|---|
| in | browsers (agents, admins) | Traefik → `zammad-nginx:8080`, Hydra sign-in first |
| in | portal | REST API `http://zammad-nginx:8080/api/v1/`, basic auth `hydra@<domain>` + `zammad_hydra_password`; only creates tickets, tags and articles, reads groups, organizations and users |
| out | postgres, redis | TCP, its own account / the Redis password |
| out | SMTP, IMAP | the mail server (notifications; customer replies once a mailbox is set up) |

Zammad never calls Hydra, Zabbix or Keep. Hydra never writes to Zabbix.

## Rules

* **Optional and separate.** Off by default; on with `./install.sh` → option 1 → *Add Zammad*. Hydra works the
  same without it, and Zammad being down never delays INCIDENTS: the portal queues its calls (at most 5000;
  more are dropped and counted).
* **One ticket per Zabbix event.** The webhook and the sync may both report the same problem: the second is
  ignored.
* **Customers see only what is meant for them.** Internal notes stay internal; a customer email has no AI text
  except the summary, and no IP addresses.
* **Unchanged Zammad.** Hydra uses the official image and its API, and keeps its own settings in a script, so the
  AGPL license is respected and upgrades are a version change in `versions.env`.
* **No published port.** Search and cache are only on the isolated `hydra_internal`; the page only through
  Traefik with the Hydra sign-in.

## Configuration

`.env` ([CONFIGURATION.md](../CONFIGURATION.md)): `ZAMMAD_TICKET_SEVERITY` (high), `ZAMMAD_DEFAULT_GROUP` (NOC),
`ZAMMAD_CUSTOMER_TAG` (customer), `ZAMMAD_TEAM_TAG` (team), `ZAMMAD_TIMEZONE` (Europe/Belgrade),
`ZAMMAD_WEB_URL` (empty = `https://zammad.<domain>`), `ZAMMAD_ES_JAVA_OPTS`, `MEM_ZAMMAD_*`.

In Zammad (as admin):

1. **Agents:** *Settings → Integrations → LDAP* (Active Directory), or create users; put them in NOC, L1, L2, L3.
2. **Customers:** *Organizations* → the customer, set **Contract** and **Customer gets AI summary**; add the
   contact person as a user of that organization. In Zabbix, give the customer's hosts the tag
   `customer=<organization name>`.
3. **Replies by email:** *Channels → Email → New* with the NOC mailbox (IMAP + SMTP), and choose it as the
   sending address of the groups. Without it, customer emails cannot be sent (Hydra logs that) and Zammad
   uses Hydra's SMTP only for its notifications. For tests a Gmail address with an App Password works.
4. **SLAs, triggers, overviews:** adjust the prepared ones or add your own (*Settings → Manage*).

## Maintenance

* **Start / status:** `hydra status` shows Zammad; the first start takes 5–10 minutes (database, search index).
  `docker compose logs zammad-hydra-setup` lists every prepared part as `ok` or `FAILED` with the reason.
* **Admin password:** `sudo cat secrets/zammad_admin_password; echo`. Lost, forgotten, or the file emptied:
  `hydra zammad admin` writes a new one to that file and sets it on the account `admin@<domain>`
  (it also unlocks the account). Passwords that agents set themselves in Zammad are not touched.
* **Upgrade:** change `ZAMMAD_IMAGE` in `versions.env` → `hydra update` (Zammad migrates by itself in
  `zammad-init`).
* **Backup:** `hydra backup` includes the `zammad` database, `zammad_storage` and the event → ticket file. The
  search index is rebuilt after a restore.
* **Elasticsearch:** needs `vm.max_map_count=262144`; `install.sh` sets it (`/etc/sysctl.d/99-hydra-zammad.conf`).
* **Off again:** option 1 without Zammad. The data stays in PostgreSQL and the volumes until you remove them.

## Tests

* **zammad** level of `hydra selftest` (`tests/test_zammad.py`), against a fake Zammad: one ticket per new
  High/Disaster problem; none for lower levels, load tests, test messages and updates; group and customer from the
  tags with fallbacks; Hydra's account; the AI analysis as an internal note; customer emails only with a contract,
  and only the summary without IP addresses; failure and resolution notes; Zammad down never breaks Hydra; the
  ticket in Hydra's email and on the incident card.
* **Wiring:** profile, no published ports, search and cache only on `hydra_internal`, no network with anything
  that runs commands, passwords not in the environment, the Traefik route behind the Hydra sign-in, the setup script
  is valid Ruby and always lets Zammad start, database, backup and secrets.
* **security:** every browser route, Zammad's too, strips forged identity headers and needs the Hydra sign-in.
