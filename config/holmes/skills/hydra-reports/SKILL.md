---
name: hydra-reports
description: Izveštaji iz Hydra arhive (ClickHouse) — dnevni/nedeljni pregled alarma, najbučniji uređaji i triggeri, ponavljanja, trajanje problema (MTTR), AI analize i ocene, logovi po uređaju. Daje tabelu i SQL koji se nalepi u Superset SQL Lab za grafikon. Samo čitanje.
---

# Izveštaji iz Hydra arhive (Superset / ClickHouse)

## Cilj
Na zahtev inženjera („izveštaj za prošlu nedelju“, „najbučniji switch-evi“,
„koliko traje rešavanje“) napraviti **kratak, tačan izveštaj** iz ClickHouse
baze `hydra` i dati **SQL upit** koji inženjer može da nalepi u Superset
(**SQL → SQL Lab**, baza **Hydra ClickHouse**) i od njega napravi grafikon.
Samo `SELECT` — nikada ne menjaj podatke.

## Tabele (baza `hydra`)
- `alert_events` — svaki Zabbix događaj: `event_time`, `zabbix_event_id`,
  `zabbix_trigger_id`, `alert_name`, `host`, `host_ip`, `severity`
  (Keep nivo), `zabbix_severity` (Zabbix nivo), `status` (`firing`/`resolved`),
  `environment`.
- `ai_reports` — HolmesGPT analize: `created_at`, `zabbix_event_id`,
  `alert_name`, `host`, `ai_analysis`, `engineer_rating` (1 tačno, -1 netačno,
  0 nije ocenjeno), `engineer_comment`.
- `logs` — syslog: `timestamp`, `host`, `app`, `severity_name`, `message`
  (uvek filtriraj po vremenu, a po mogućstvu i po `host`).

Vremena su u UTC. Period uvek navedi u izveštaju (od–do).

## Tok rada
1. Razjasni period (podrazumevano: poslednjih 7 dana) i obim (svi uređaji,
   okruženje, jedan host).
2. Pokreni potrebne upite (ispod) sa `LIMIT`.
3. Odgovori u formatu:
   - **Sažetak** u 2–4 rečenice (najvažniji broj i trend).
   - **Tabela** (najviše 10 redova).
   - **Zapažanja**: ponavljanja, uređaji koji se izdvajaju, šta proveriti.
   - **SQL za Superset** u bloku koda, uz predlog grafikona
     (Bar Chart, Line Chart, Table).

## Gotovi upiti

**Alarmi po danu i nivou (Line/Bar Chart):**
```sql
SELECT toDate(event_time) AS dan, if(zabbix_severity != '', zabbix_severity, severity) AS nivo, count() AS alarma
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 7 DAY
GROUP BY dan, nivo ORDER BY dan, nivo
```

**Najbučniji uređaji (Bar Chart):**
```sql
SELECT host, count() AS alarma, uniqExact(zabbix_trigger_id) AS razlicitih_triggera
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 7 DAY
GROUP BY host ORDER BY alarma DESC LIMIT 10
```

**Problemi koji se ponavljaju (Table):**
```sql
SELECT host, alert_name, count() AS puta, max(event_time) AS poslednji
FROM hydra.alert_events
WHERE status = 'firing' AND event_time > now() - INTERVAL 30 DAY
GROUP BY host, alert_name HAVING puta >= 3 ORDER BY puta DESC LIMIT 20
```

**Trajanje problema / MTTR po nivou (Table):**
```sql
SELECT nivo, count() AS problema, round(avg(trajanje_min), 1) AS prosek_min, round(quantile(0.9)(trajanje_min), 1) AS p90_min
FROM (
  SELECT zabbix_event_id,
         any(if(zabbix_severity != '', zabbix_severity, severity)) AS nivo,
         dateDiff('second', minIf(event_time, status = 'firing'), minIf(event_time, status = 'resolved')) / 60 AS trajanje_min
  FROM hydra.alert_events
  WHERE event_time > now() - INTERVAL 30 DAY AND zabbix_event_id != ''
  GROUP BY zabbix_event_id
  HAVING countIf(status = 'resolved') > 0 AND trajanje_min >= 0
)
GROUP BY nivo ORDER BY prosek_min DESC
```

**AI analize i ocene inženjera (Table):**
```sql
SELECT toStartOfWeek(created_at) AS nedelja, count() AS analiza,
       countIf(engineer_rating = 1) AS tacno, countIf(engineer_rating = -1) AS netacno,
       countIf(engineer_rating = 0) AS neocenjeno
FROM hydra.ai_reports
WHERE created_at > now() - INTERVAL 60 DAY
GROUP BY nedelja ORDER BY nedelja
```

**Greške u logovima jednog uređaja (Table):**
```sql
SELECT toStartOfHour(timestamp) AS sat, severity_name, count() AS poruka
FROM hydra.logs
WHERE host = '<host>' AND timestamp > now() - INTERVAL 24 HOUR AND severity <= 3
GROUP BY sat, severity_name ORDER BY sat
```

## Pravila
- Brojeve uzimaj **isključivo iz rezultata upita**; ako upit ne vrati redove,
  napiši to, ne procenjuj.
- Ne prikazuj cele AI analize ni cele logove u izveštaju — samo brojeve i
  kratke primere (najviše 3).
- Ako tražena kolona ne postoji (starija šema), reci koja, i daj upit bez nje.
