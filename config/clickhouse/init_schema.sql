-- =============================================================================
--  ClickHouse 26.8 LTS — šema za Hydra AIOps (Storage server ili lokalni kontejner)
-- =============================================================================
--  Ovaj fajl je ŠABLON. install.sh (Opcija 1) zamenjuje:
--    __CH_HOST_CLAUSE__         odakle nalozi smeju da se prijave:
--                               Storage server → HOST IP '<IP Hydra servera>'
--                               lokalni kontejner → HOST ANY (mreža hydra_data
--                               je izolovana, port nije objavljen na hostu)
--    __CH_WRITER_PASSWORD__     lozinka naloga hydra_writer (Vector)
--    __CH_RO_PASSWORD__         lozinka naloga hydra_ro (HolmesGPT, Superset)
--    __CH_RATING_PASSWORD__     lozinka naloga hydra_rating (portal: samo upis ocena)
--  i upisuje gotov fajl u out/clickhouse_init.sql (chmod 600).
--
--  Pokretanje na Storage serveru (kao ClickHouse administrator):
--    clickhouse-client --user default --password --multiquery < clickhouse_init.sql
--
--  Preduslov: u ClickHouse-u mora biti uključeno SQL upravljanje nalozima
--  (access_management=1 za administratorski nalog) — vidi README.
--
--  Optimizacija za rotacioni HDD:
--    - dnevne particije + ttl_only_drop_parts=1 → stari podaci se brišu
--      ispuštanjem celih delova (bez skupog prepisivanja diska)
--    - ZSTD kompresija na tekstu, Delta+ZSTD na vremenu → manje I/O
--    - Vector šalje velike batch-eve (10 s / 5000 događaja) → malo delova
--
--  Skript je idempotentan (IF NOT EXISTS) — bezbedno ga je pokrenuti ponovo.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS hydra
COMMENT 'Hydra AIOps: logs, AI reports and alert history';

-- -----------------------------------------------------------------------------
-- 1) LOGOVI (syslog + aplikacije) — čuvaju se 90 dana
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.logs
(
    `timestamp`     DateTime64(3, 'UTC')        CODEC(Delta(8), ZSTD(1)),
    `received_at`   DateTime64(3, 'UTC')        DEFAULT now64(3) CODEC(Delta(8), ZSTD(1)),
    `host`          LowCardinality(String)      CODEC(ZSTD(1)),
    `source_ip`     LowCardinality(String)      CODEC(ZSTD(1)),
    `app`           LowCardinality(String)      CODEC(ZSTD(1)),
    `facility`      LowCardinality(String)      CODEC(ZSTD(1)),
    `severity`      UInt8                       CODEC(T64, ZSTD(1)),
    `severity_name` LowCardinality(String)      CODEC(ZSTD(1)),
    `message`       String                      CODEC(ZSTD(3)),
    `source_type`   LowCardinality(String)      CODEC(ZSTD(1)),

    -- Brza pretraga reči u poruci (hasToken, LIKE '%reč%')
    INDEX idx_message_tokens lower(message) TYPE tokenbf_v1(32768, 3, 0) GRANULARITY 4,
    -- Brzo filtriranje po ozbiljnosti
    INDEX idx_severity severity TYPE minmax GRANULARITY 1
)
ENGINE = MergeTree
PARTITION BY toYYYYMMDD(timestamp)
-- Upiti su skoro uvek "host X u vremenu T" → ovaj redosled je najbrži
ORDER BY (host, timestamp)
TTL toDateTime(timestamp) + INTERVAL 90 DAY DELETE
SETTINGS
    index_granularity = 8192,
    ttl_only_drop_parts = 1,
    -- Manje, veće spajanje delova → manje nasumičnog I/O na HDD-u
    min_bytes_for_wide_part = 10485760
COMMENT 'Syslog and application logs (severity 0-5). Filled by Vector on the Hydra server.';

-- -----------------------------------------------------------------------------
-- 2) AI IZVEŠTAJI (HolmesGPT) — čuvaju se 2 godine
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.ai_reports
(
    `report_id`          UUID                    DEFAULT generateUUIDv4(),
    `created_at`         DateTime64(3, 'UTC')    DEFAULT now64(3),
    `alert_fingerprint`  String,
    `alert_name`         String                  CODEC(ZSTD(3)),
    `alert_source`       LowCardinality(String),
    `zabbix_event_id`    String,
    `zabbix_trigger_id`  String,
    `host`               LowCardinality(String),
    `host_ip`            String,
    `severity`           LowCardinality(String),
    `environment`        LowCardinality(String),
    `alert_started_at`   DateTime64(3, 'UTC'),
    `alert_description`  String                  CODEC(ZSTD(3)),
    `ai_analysis`        String                  CODEC(ZSTD(3)),
    `ai_model`           LowCardinality(String),
    -- Trag istrage: koje je read-only alate/upite HolmesGPT pozvao (objašnjivost, revizija)
    `ai_tool_calls`      String                  DEFAULT '' CODEC(ZSTD(3)),
    `notified_to`        String,
    -- Ocena inženjera: 1 = korisno, -1 = nije korisno, 0 = nije ocenjeno.
    -- Postavlja se ručno (npr. iz Superset SQL Lab-a od strane admina):
    --   ALTER TABLE hydra.ai_reports UPDATE engineer_rating = 1 WHERE report_id = '...'
    `engineer_rating`    Int8                    DEFAULT 0,
    `engineer_comment`   String                  DEFAULT ''
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(created_at)
ORDER BY (created_at, host)
TTL toDateTime(created_at) + INTERVAL 730 DAY DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'AI incident analyses (HolmesGPT). Filled by the Keep workflow via Vector.';

-- Nadogradnja postojeće instalacije: trag AI alata (stari upisi dobijaju '')
ALTER TABLE hydra.ai_reports ADD COLUMN IF NOT EXISTS
    `ai_tool_calls` String DEFAULT '' CODEC(ZSTD(3)) AFTER `ai_model`;

-- -----------------------------------------------------------------------------
-- 3) ISTORIJA STANJA ALARMA (za MTTR) — čuva se 2 godine
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.alert_events
(
    `received_at`        DateTime64(3, 'UTC')    DEFAULT now64(3),
    `event_time`         DateTime64(3, 'UTC'),
    `alert_fingerprint`  String,
    `zabbix_event_id`    String,
    `zabbix_trigger_id`  String,
    `alert_name`         String                  CODEC(ZSTD(3)),
    `host`               LowCardinality(String),
    `host_ip`            String,
    `severity`           LowCardinality(String),
    `zabbix_severity`    LowCardinality(String)  DEFAULT '',
    `status`             LowCardinality(String),
    `environment`        LowCardinality(String)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(event_time)
ORDER BY (zabbix_event_id, event_time)
TTL toDateTime(event_time) + INTERVAL 730 DAY DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'Zabbix alert state changes (firing/acknowledged/resolved) from Keep.';

-- Nadogradnja postojeće instalacije: originalni Zabbix nivo (Average ≠ Warning)
ALTER TABLE hydra.alert_events ADD COLUMN IF NOT EXISTS
    `zabbix_severity` LowCardinality(String) DEFAULT '' AFTER `severity`;

-- -----------------------------------------------------------------------------
-- 3a) IZVORI LOGOVA — "viđen u minuti" po uređaju (PRE filtera šuma)
--     Služi za otkrivanje uređaja koji su prestali da šalju logove (kvar ili
--     isključeno logovanje). Jedan red po uređaju u minuti; čuva se 30 dana.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.log_sources
(
    `minute`      DateTime('UTC'),
    `host`        LowCardinality(String),
    `source_ip`   String,
    `events`      UInt32
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(minute)
ORDER BY (host, minute)
TTL minute + INTERVAL 30 DAY DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'Log source activity per minute (before the noise filter). Filled by Vector.';

-- -----------------------------------------------------------------------------
-- hydra.ai_ratings — ocene AI analiza od inženjera (zvezdice u portalu, 1–5)
--     Jedan red po oceni (ponovna ocena = novi red; važi poslednja). Čuva se 2 godine.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.ai_ratings
(
    `rated_at`         DateTime64(3, 'UTC') DEFAULT now64(3),
    `zabbix_event_id`  String,
    `host`             LowCardinality(String),
    `alert_name`       String,
    `rating`           UInt8,
    `comment`          String DEFAULT '' CODEC(ZSTD(3)),
    `rated_by`         LowCardinality(String),
    `ai_model`         LowCardinality(String) DEFAULT ''
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(rated_at)
ORDER BY (zabbix_event_id, rated_at)
TTL toDateTime(rated_at) + INTERVAL 2 YEAR DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'Engineer ratings of AI analyses (portal stars, 1-5). The latest row per event wins.';

-- Ocene po incidentu (poslednja ocena važi) — za Superset
CREATE OR REPLACE VIEW hydra.v_ai_ratings AS
SELECT
    zabbix_event_id,
    argMax(rating, rated_at)    AS rating,
    argMax(rated_by, rated_at)  AS rated_by,
    max(rated_at)               AS last_rated_at,
    any(host)                   AS host,
    any(alert_name)             AS alert_name,
    argMax(comment, rated_at)   AS comment
FROM hydra.ai_ratings
GROUP BY zabbix_event_id;

-- -----------------------------------------------------------------------------
-- 4) POGLEDI ZA SUPERSET
-- -----------------------------------------------------------------------------

-- MTTR po Zabbix problemu: od prvog "firing" do prvog "resolved".
-- Zabbix šalje isti EVENT.ID i za problem i za njegov oporavak.
CREATE OR REPLACE VIEW hydra.v_incident_mttr AS
SELECT
    zabbix_event_id,
    any(alert_name)                                         AS alert_name,
    any(host)                                               AS host,
    anyIf(severity, status = 'firing')                      AS severity,
    minIf(event_time, status = 'firing')                    AS started_at,
    minIf(event_time, status = 'resolved')                  AS resolved_at,
    dateDiff('second', started_at, resolved_at)             AS time_to_resolve_sec,
    round(time_to_resolve_sec / 60, 1)                      AS time_to_resolve_min
FROM hydra.alert_events
WHERE zabbix_event_id != ''
GROUP BY zabbix_event_id
HAVING countIf(status = 'firing') > 0
   AND countIf(status = 'resolved') > 0
   AND resolved_at >= started_at;

-- Dnevni broj alarma po hostu i ozbiljnosti (trendovi kvarova)
CREATE OR REPLACE VIEW hydra.v_daily_alerts AS
SELECT
    toDate(event_time)       AS day,
    host,
    severity,
    uniqExact(zabbix_event_id) AS alerts
FROM hydra.alert_events
WHERE status = 'firing'
GROUP BY day, host, severity;

-- Dnevni obim logova po hostu i ozbiljnosti (otkriva "bučne" uređaje)
CREATE OR REPLACE VIEW hydra.v_daily_log_volume AS
SELECT
    toDate(timestamp) AS day,
    host,
    severity_name,
    count()           AS events
FROM hydra.logs
GROUP BY day, host, severity_name;

-- -----------------------------------------------------------------------------
-- 5) NALOZI I DOZVOLE
-- -----------------------------------------------------------------------------

-- Profil za čitanje: zabranjen bilo kakav upis i DDL (readonly = 2).
-- readonly = 2 (umesto 1) dozvoljava klijentima da šalju podešavanja formata
-- (clickhouse-connect u Superset-u i HolmesGPT to rade), ali su limiti
-- vremena i memorije zaključani ograničenjima (MAX / CONST).
CREATE SETTINGS PROFILE IF NOT EXISTS hydra_readonly_profile
SETTINGS
    readonly = 2 CONST,
    max_execution_time = 120 MAX 300,
    max_memory_usage = 8000000000 MAX 8000000000,
    max_result_rows = 500000 MAX 500000,
    result_overflow_mode = 'break';

-- Profil za upis (Vector): bez promene podešavanja, ograničena memorija
CREATE SETTINGS PROFILE IF NOT EXISTS hydra_writer_profile
SETTINGS
    max_memory_usage = 4000000000,
    -- Spajanje malih INSERT-a na strani servera (dodatna zaštita HDD-a)
    async_insert = 1,
    wait_for_async_insert = 1,
    async_insert_busy_timeout_max_ms = 5000;

-- Vector: SAMO INSERT u Hydra tabele, SAMO sa IP adrese Hydra servera
CREATE USER IF NOT EXISTS hydra_writer
    IDENTIFIED WITH sha256_password BY '__CH_WRITER_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_writer_profile';
GRANT INSERT ON hydra.logs         TO hydra_writer;
GRANT INSERT ON hydra.ai_reports   TO hydra_writer;
GRANT INSERT ON hydra.alert_events TO hydra_writer;
GRANT INSERT ON hydra.log_sources  TO hydra_writer;

-- Portal: SAMO upis ocena (ni čitanje, ni brisanje, ni druge tabele)
CREATE USER IF NOT EXISTS hydra_rating
    IDENTIFIED WITH sha256_password BY '__CH_RATING_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_writer_profile';
GRANT INSERT ON hydra.ai_ratings TO hydra_rating;

-- HolmesGPT i Superset: SAMO SELECT nad bazom hydra, SAMO sa Hydra servera
CREATE USER IF NOT EXISTS hydra_ro
    IDENTIFIED WITH sha256_password BY '__CH_RO_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_readonly_profile';
GRANT SELECT ON hydra.* TO hydra_ro;

-- Ako se lozinke promene (ponovna instalacija), ažuriraj postojeće naloge:
ALTER USER hydra_writer IDENTIFIED WITH sha256_password BY '__CH_WRITER_PASSWORD__' __CH_HOST_CLAUSE__;
ALTER USER hydra_ro     IDENTIFIED WITH sha256_password BY '__CH_RO_PASSWORD__' __CH_HOST_CLAUSE__;
ALTER USER hydra_rating IDENTIFIED WITH sha256_password BY '__CH_RATING_PASSWORD__' __CH_HOST_CLAUSE__;
