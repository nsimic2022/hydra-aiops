# Inventory (RVTools / device lists)

[← Modules](../MODULES.md)

## What it does

The inventory is Hydra's own list of the equipment that Zabbix monitors, like a small NetBox. A super admin
imports one of these in **Settings → Inventory**:

- an **RVTools export** from vCenter: VMs, ESXi hosts, datastores;
- any **Excel or CSV list** of devices: name, IP, role, site, rack and so on.

The portal keeps an index in memory. For every alert it adds a short **Inventory** block to the incident card and
to the AI question: where the host is, what it is, which ESXi host and datastores, its snapshots and owner notes.
The skill rules can match it too ([skills.md](skills.md)).

It is the inventory to use while NetBox is not reachable, and it can stay alongside NetBox later.

## Where it lives

| | |
|---|---|
| Code | `config/portal/inventory.py` (parsing: `.xlsx` read as a zip of XML with the standard library, CSV), `config/portal/inventory_api.py` (import, ClickHouse, the index, the loop, the text for cards and the AI) |
| Data | `hydra.inventory` (rows), `hydra.inventory_imports` (who imported what, when) |
| Loop | `inventory`: reloads the index every 10 minutes and right after an import |

## How it talks to the rest

```
Settings → Inventory (super admin) ─► POST import ─► inventory.py parses ─► hydra.inventory (hydra_rating)
inventory loop ─► SELECT (hydra_ro) ─► in-memory index
Keep alert / incident card ─► inventory_index(host, ip) ─► "Inventory" block (card + AI question)
HolmesGPT ─► may also SELECT hydra.inventory (hydra_ro)
```

## Rules

* **Files are untrusted.** The importer reads only the parts it needs. It refuses:
  * a zip bomb (more than 600 MB unpacked, checked before unpacking);
  * an Excel file with XML entities (billion laughs, XXE);
  * a sheet with more than 300,000 rows;
  * anything that is not a known format.
* **Super admins only** (Authelia and the portal, `/api/inventory*`).
* **Standard library only**, because the Hydra server is air-gapped.

## Configuration

There are no `.env` keys. The import is done in Settings → Inventory.

## Maintenance

| Task | How |
|---|---|
| Update | import a new export: it replaces the earlier import of the same scope (e.g. the same vCenter); other scopes stay |
| Import fails or the AI does not know the host | TROUBLESHOOTING 55 |
| Backup | **not in `hydra backup` yet**: keep the source file and import it again after a restore |

## Tests

* **logic:** device list CSV; garbage refused; Excel with entities refused; zip bomb refused before unpacking.
* **golden:** the inventory routes and the Inventory block on a card.
