---
name: l2-network-triage
description: L2/L3 trijaža mrežnih alarma (interfejs/link down, flapping, CRC/greške na portu, STP promene, VLAN/trunk problemi, port-channel/LACP, BGP/OSPF sesije) na switch-evima, ruterima i firewall-ima u data centru. Koristi Zabbix, NetBox i syslog iz ClickHouse-a, isključivo read-only.
---

# L2/L3 mrežna trijaža (Hydra AIOps)

## Cilj
Za mrežni alarm iz Zabbix-a utvrditi **šta je fizički i logički pogođeno**,
**najverovatniji uzrok** i **koji su bezbedni sledeći koraci** za dežurnog
inženjera. Sve provere su samo čitanje — nikada ne predlaži automatsku izmenu
konfiguracije; inženjer odlučuje i radi ručno.

## Ulaz
Alarm sadrži: naziv, host (Zabbix ime uređaja), IP, ozbiljnost, vreme
(UTC), Zabbix event ID i trigger ID. Iz naziva triggera izvuci ime interfejsa
ako postoji (npr. `Interface Gi1/0/24(...): Link down`).

## Tok rada

### Korak 1 — Potvrdi alarm u Zabbix-u
1. `event.get` za dati event ID (sa `selectHosts`, `selectTags`).
2. `problem.get` za isti host, `recent: true`, poslednjih 60 minuta —
   da li postoji više povezanih problema (više portova, CPU, memorija,
   nedostupnost ICMP-a)?
3. Ako trigger pominje interfejs: pronađi item-e tog interfejsa
   (`item.get` sa `search.key_` = `net.if` ili ime porta) i preko
   `history.get` pogledaj status, saobraćaj i greške (in/out errors,
   discards) 30 minuta pre i posle alarma.

**Zaključak koraka:** izolovan port, više portova na istom uređaju, ili
ceo uređaj?

### Korak 2 — Topologija iz NetBox-a
1. Pronađi uređaj: `/api/dcim/devices/?name=<host>` (ako nema — po IP-u).
2. Ako je poznat interfejs: `/api/dcim/interfaces/?device=<host>&name=<port>`,
   zatim `/api/dcim/interfaces/<id>/trace/` — **šta je na drugom kraju kabla**
   (uređaj, port, patch panel).
3. Zapiši: rek i lokaciju, ulogu uređaja (core/distribution/access/firewall),
   VLAN-ove i mod porta (access/tagged), da li je port član LAG-a
   (port-channel).
4. Za uplink/trunk/LAG: navedi koje VLAN-ove i servise nosi — to je **obim
   uticaja**.

### Korak 3 — Syslog iz ClickHouse-a
Upit nad `hydra.logs` za **oba kraja linka** (uređaj iz alarma + sused iz
NetBox-a), prozor: 30 min pre do 10 min posle alarma. Traži obrasce:

| Obrazac u porukama | Tumačenje |
|---|---|
| `LINK-3-UPDOWN` / `LINEPROTO-5-UPDOWN` ponavljano u kratkom roku | **flapping** — kabl, optika (SFP), autonegotiation |
| `ERR-DISABLE`, `errdisable`, `BPDUGUARD`, `PSECURE` | port ugašen zaštitnim mehanizmom (BPDU guard, port-security, storm-control) |
| `SPANTREE`, `TOPOLOGY_CHANGE`, `TCN` | STP promena topologije — moguća petlja ili pad uplink-a |
| `LACP`, `ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`, `suspended` | problem člana port-channel-a |
| `BGP-5-ADJCHANGE`, `BGP ... Down`, `OSPF-5-ADJCHG` | pad rutirajuće sesije — proveri i fizički link ispod |
| `CRC`, `input errors`, `FCS` | fizički sloj: kabl/optika/port |
| `SFP`, `transceiver`, `DOM`, `Rx power` | optički modul ili slab signal |
| `%SYS-5-RESTART`, `reload`, `Cold start` | restart uređaja |
| `CONFIG_I`, `Configured from` | **nedavna izmena konfiguracije** — navedi ko i kada |

Ako syslog za uređaj ne postoji, to navedi kao nedostajući podatak (uređaj
možda ne šalje syslog Hydra serveru).

### Korak 4 — Istorija
Pogledaj `hydra.ai_reports` za isti host u poslednjih 30 dana: da li je isti
problem već viđen i šta je tada bio uzrok? Ponavljanje ukazuje na hardver
(optika, kabl) ili sistemski problem.

### Korak 5 — Zaključak i nivo sigurnosti
- **Visok:** syslog i Zabbix metrike se slažu vremenski i postoji jasan
  obrazac iz tabele (npr. errdisable + BPDUGUARD na istom portu).
- **Srednji:** obrazac postoji, ali nedostaje potvrda sa drugog kraja ili
  iz metrika.
- **Nizak:** samo Zabbix alarm, bez logova i bez topologije.

## Preporuke koje smeš da daš (inženjer ih izvršava ručno)
- Provere na uređaju (samo čitanje): `show interface <port>`,
  `show interface <port> transceiver details`, `show logging | i <port>`,
  `show spanning-tree interface <port>`, `show etherchannel summary`,
  `show ip bgp summary`, `show errdisable recovery`.
- Fizičke provere: kabl, patch panel, SFP na oba kraja (pozicije iz NetBox-a).
- Proveri da li je bilo planiranih radova / izmena konfiguracije u tom terminu.
- Ako je port u errdisable zbog BPDU guard-a: pronađi šta je priključeno
  (NetBox trace) **pre** ponovnog podizanja porta.

## Šta nikada ne radiš
- Ne predlažeš da AI ili automatika gasi/pali portove, menja VLAN-ove ili
  restartuje uređaje.
- Ne izmišljaš imena uređaja, portova ili VLAN-ova — ako podatak nije
  pronađen u alatima, napiši da nije pronađen.
