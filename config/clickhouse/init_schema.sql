-- =============================================================================
--  ClickHouse 26.8 LTS — schema for Hydra AIOps (Storage server or local container)
-- =============================================================================
--  This file is a TEMPLATE. install.sh (option 1) replaces:
--    __CH_HOST_CLAUSE__         where the accounts may sign in from:
--                               Storage server → HOST IP '<IP of the Hydra server>'
--                               local container → HOST ANY (the hydra_data network
--                               is isolated, the port is not published on the host)
--    __CH_WRITER_PASSWORD__     password of the hydra_writer account (Vector)
--    __CH_RO_PASSWORD__         password of the hydra_ro account (HolmesGPT, Superset)
--    __CH_RATING_PASSWORD__     password of the hydra_rating account (portal: writing ratings only)
--  and writes the finished file to out/clickhouse_init.sql (chmod 600).
--
--  Running it on the Storage server (as the ClickHouse administrator):
--    clickhouse-client --user default --password --multiquery < clickhouse_init.sql
--
--  Prerequisite: SQL access management must be enabled in ClickHouse
--  (access_management=1 for the admin account) — see docs/INSTALL.md.
--
--  Tuned for a spinning HDD:
--    - daily partitions + ttl_only_drop_parts=1 → old data is removed
--      by dropping whole parts (no expensive disk rewrites)
--    - ZSTD compression on text, Delta+ZSTD on time → less I/O
--    - Vector sends large batches (10 s / 5000 events) → few parts
--
--  The script is idempotent (IF NOT EXISTS) — it is safe to run again.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS hydra
COMMENT 'Hydra AIOps: logs, AI reports and alert history';

-- -----------------------------------------------------------------------------
-- 1) LOGS (syslog + applications) — kept for 90 days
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

    -- Fast word search in the message (hasToken, LIKE '%word%')
    INDEX idx_message_tokens lower(message) TYPE tokenbf_v1(32768, 3, 0) GRANULARITY 4,
    -- Fast filtering by severity
    INDEX idx_severity severity TYPE minmax GRANULARITY 1
)
ENGINE = MergeTree
PARTITION BY toYYYYMMDD(timestamp)
-- Queries are almost always "host X in time T" → this order is the fastest
ORDER BY (host, timestamp)
TTL toDateTime(timestamp) + INTERVAL 90 DAY DELETE
SETTINGS
    index_granularity = 8192,
    ttl_only_drop_parts = 1,
    -- Fewer, larger part merges → less random I/O on the HDD
    min_bytes_for_wide_part = 10485760
COMMENT 'Syslog and application logs (severity 0-5). Filled by Vector on the Hydra server.';

-- -----------------------------------------------------------------------------
-- 2) AI REPORTS (HolmesGPT) — kept for 2 years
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
    -- Investigation trace: which read-only tools/queries HolmesGPT called (explainability, audit)
    `ai_tool_calls`      String                  DEFAULT '' CODEC(ZSTD(3)),
    `notified_to`        String,
    -- Engineer rating: 1 = useful, -1 = not useful, 0 = not rated.
    -- Set by hand (e.g. from Superset SQL Lab by an admin); the portal stars go to hydra.ai_ratings:
    --   ALTER TABLE hydra.ai_reports UPDATE engineer_rating = 1 WHERE report_id = '...'
    `engineer_rating`    Int8                    DEFAULT 0,
    `engineer_comment`   String                  DEFAULT ''
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(created_at)
ORDER BY (created_at, host)
TTL toDateTime(created_at) + INTERVAL 730 DAY DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'AI incident analyses (HolmesGPT). Filled by the portal via Vector.';

-- Upgrade of an existing installation: AI tool trace (old records get '')
ALTER TABLE hydra.ai_reports ADD COLUMN IF NOT EXISTS
    `ai_tool_calls` String DEFAULT '' CODEC(ZSTD(3)) AFTER `ai_model`;

-- -----------------------------------------------------------------------------
-- 3) ALERT STATE HISTORY (for MTTR) — kept for 2 years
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
COMMENT 'Zabbix alert state changes (firing/acknowledged/resolved) from hydra-intake.';

-- Upgrade of an existing installation: the original Zabbix level (Average ≠ Warning)
ALTER TABLE hydra.alert_events ADD COLUMN IF NOT EXISTS
    `zabbix_severity` LowCardinality(String) DEFAULT '' AFTER `severity`;

-- Problem updates from Zabbix (acknowledge, close, suppress) and the Zabbix sync
ALTER TABLE hydra.alert_events ADD COLUMN IF NOT EXISTS
    `update_action` String DEFAULT '' AFTER `status`;
ALTER TABLE hydra.alert_events ADD COLUMN IF NOT EXISTS
    `event_ack` LowCardinality(String) DEFAULT '' AFTER `update_action`;
ALTER TABLE hydra.alert_events ADD COLUMN IF NOT EXISTS
    `ack_user` String DEFAULT '' AFTER `event_ack`;

-- -----------------------------------------------------------------------------
-- 3a) LOG SOURCES — "seen in this minute" per device (BEFORE the noise filter)
--     Used to detect devices that stopped sending logs (failure or
--     logging turned off). One row per device per minute; kept for 30 days.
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
-- 3c) CASE VECTORS — semantic memory: every RATED AI analysis as a vector (a small embedding
--     model turns "alert + host + conclusion + engineer's note" into numbers), so a new alert
--     finds earlier cases that MEAN the same even with another name. Written by the portal
--     (hydra_rating: insert only); the newest row per event wins. Kept for 2 years.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.case_vectors
(
    `zabbix_event_id` String,
    `updated_at`      DateTime64(3, 'UTC') DEFAULT now64(3),
    `rated_at`        DateTime64(3, 'UTC'),
    `alert_at`        DateTime64(3, 'UTC'),
    `host`            LowCardinality(String),
    `alert_name`      String,
    `rating`          UInt8,
    `comment`         String DEFAULT '' CODEC(ZSTD(3)),
    `conclusion`      String DEFAULT '' CODEC(ZSTD(3)),
    `model`           LowCardinality(String),
    `vec`             Array(Float32)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY zabbix_event_id
TTL toDateTime(updated_at) + INTERVAL 2 YEAR DELETE
SETTINGS index_granularity = 8192
COMMENT 'Semantic memory: rated AI analyses as vectors (portal, embedding model). Newest row per event wins.';

-- -----------------------------------------------------------------------------
-- 3b) LOG PATTERNS PER HOUR — how many times each kind of record arrived from each
--     device in each hour (the message with IPs, ids and numbers replaced, the same
--     rule as the LOGS tab). Filled by ClickHouse itself (materialized view) on every
--     insert into hydra.logs, so detecting unusual logs reads this small table, not
--     the logs. Hour = arrival time (device clocks can be wrong). Kept for 30 days.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.log_patterns_hourly
(
    `hour`      DateTime('UTC'),
    `host`      LowCardinality(String),
    `phash`     UInt64,
    `severity`  SimpleAggregateFunction(min, UInt8),
    `pattern`   SimpleAggregateFunction(any, String),
    `n`         SimpleAggregateFunction(sum, UInt64)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(hour)
ORDER BY (host, hour, phash)
TTL hour + INTERVAL 30 DAY DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'Count of each kind of log record per device per hour (unusual-log detection). Filled by mv_log_patterns_hourly.';

-- DEFINER = the administrator who runs this file: the view reads the new rows with that account, so
-- hydra_writer (Vector) keeps INSERT only — without it every log insert would fail (no SELECT right).
CREATE MATERIALIZED VIEW IF NOT EXISTS hydra.mv_log_patterns_hourly TO hydra.log_patterns_hourly
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT toStartOfHour(toDateTime(received_at)) AS hour, host, cityHash64(p) AS phash,
       min(severity) AS severity, any(p) AS pattern, count() AS n
FROM
(
    SELECT received_at, host, severity,
           concat(app, ': ', trim(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(
               substring(message, 1, 300), '\\b\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?\\b', '‹ip›'),
               '\\b(0x)?[0-9a-fA-F]*\\d[0-9a-fA-F]{7,}\\b', '‹id›'), '\\b\\d+\\b', '‹n›'), '\\s+', ' '))) AS p
    FROM hydra.logs
)
GROUP BY hour, host, phash;

-- First run only: fill the last 8 days from the logs already stored (skipped when the table has older rows)
INSERT INTO hydra.log_patterns_hourly
SELECT toStartOfHour(toDateTime(received_at)) AS hour, host, cityHash64(p) AS phash,
       min(severity) AS severity, any(p) AS pattern, count() AS n
FROM
(
    SELECT received_at, host, severity,
           concat(app, ': ', trim(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(replaceRegexpAll(
               substring(message, 1, 300), '\\b\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?\\b', '‹ip›'),
               '\\b(0x)?[0-9a-fA-F]*\\d[0-9a-fA-F]{7,}\\b', '‹id›'), '\\b\\d+\\b', '‹n›'), '\\s+', ' '))) AS p
    FROM hydra.logs
    WHERE received_at >= toStartOfHour(now()) - INTERVAL 8 DAY AND received_at < toStartOfHour(now())
      AND (SELECT count() FROM hydra.log_patterns_hourly WHERE hour < toStartOfHour(now())) = 0
)
GROUP BY hour, host, phash;

-- -----------------------------------------------------------------------------
-- hydra.ai_ratings — engineers' ratings of AI analyses (stars in the portal, 1–5)
--     One row per rating (rating again = new row; the last one counts). Kept for 2 years.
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

-- -----------------------------------------------------------------------------
-- hydra.inventory / hydra.inventory_imports — imported inventory (Settings → Inventory):
--     RVTools export (VMs, ESXi hosts, datastores) and device lists (Excel/CSV).
--     Every import is kept (history). The CURRENT inventory is the latest import per scope:
--       WHERE import_id IN (SELECT argMax(import_id, (imported_at, import_id)) FROM hydra.inventory_imports GROUP BY scope)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.inventory_imports
(
    `imported_at`   DateTime64(3, 'UTC') DEFAULT now64(3),
    `import_id`     String,
    `scope`         String,                    -- rvtools:<vCenter> | devices:<file name>
    `source`        LowCardinality(String),    -- rvtools | sheet | removed
    `filename`      String,
    `imported_by`   LowCardinality(String),
    `records`       UInt32,
    `warnings`      String DEFAULT ''
)
ENGINE = MergeTree
ORDER BY (scope, imported_at)
TTL toDateTime(imported_at) + INTERVAL 1 YEAR DELETE
COMMENT 'Inventory imports (who, when, which file). Latest per scope = current inventory.';

CREATE TABLE IF NOT EXISTS hydra.inventory
(
    `imported_at`     DateTime64(3, 'UTC') DEFAULT now64(3),
    `import_id`       String,
    `scope`           String,
    `kind`            LowCardinality(String),  -- vm | esxi | datastore | device
    `name`            String,
    `dns`             String DEFAULT '',
    `ips`             Array(String),
    `macs`            Array(String),
    `os`              String DEFAULT '',
    `power`           LowCardinality(String) DEFAULT '',
    `esxi_host`       String DEFAULT '',
    `cluster`         LowCardinality(String) DEFAULT '',
    `datacenter`      LowCardinality(String) DEFAULT '',
    `datastores`      Array(String),
    `role`            LowCardinality(String) DEFAULT '',
    `site`            LowCardinality(String) DEFAULT '',
    `rack`            String DEFAULT '',
    `vendor`          LowCardinality(String) DEFAULT '',
    `model`           String DEFAULT '',
    `serial`          String DEFAULT '',
    `version`         String DEFAULT '',
    `cpu`             UInt32 DEFAULT 0,
    `memory_mib`      UInt64 DEFAULT 0,
    `capacity_mib`    UInt64 DEFAULT 0,
    `free_mib`        UInt64 DEFAULT 0,
    `tools`           LowCardinality(String) DEFAULT '',
    `snapshots`       UInt32 DEFAULT 0,
    `oldest_snapshot` String DEFAULT '',
    `notes`           String DEFAULT '' CODEC(ZSTD(3)),
    `vcenter`         LowCardinality(String) DEFAULT ''
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(imported_at)
ORDER BY (import_id, kind, name)
TTL toDateTime(imported_at) + INTERVAL 1 YEAR DELETE
SETTINGS ttl_only_drop_parts = 1
COMMENT 'Inventory rows of every import (VMs, ESXi hosts, datastores, devices).';

-- -----------------------------------------------------------------------------
-- hydra.incident_dismissals — incidents hidden in Hydra by an administrator (Dismiss),
--     with who and why (audit). Zabbix is not changed; a new problem gets a new event ID.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hydra.incident_dismissals
(
    `dismissed_at`     DateTime64(3, 'UTC') DEFAULT now64(3),
    `zabbix_event_id`  String,
    `host`             LowCardinality(String),
    `alert_name`       String,
    `reason`           LowCardinality(String),
    `comment`          String DEFAULT '' CODEC(ZSTD(3)),
    `dismissed_by`     LowCardinality(String)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(dismissed_at)
ORDER BY (zabbix_event_id, dismissed_at)
TTL toDateTime(dismissed_at) + INTERVAL 2 YEAR DELETE
SETTINGS index_granularity = 8192, ttl_only_drop_parts = 1
COMMENT 'Incidents hidden in the Hydra portal (Dismiss, administrators): who, why, when.';

-- Ratings per incident (the last rating counts) — for Superset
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
-- 4) VIEWS FOR SUPERSET
-- -----------------------------------------------------------------------------

-- MTTR per Zabbix problem: from the first "firing" to the first "resolved".
-- Zabbix sends the same EVENT.ID for the problem and its recovery.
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

-- Daily number of alerts per host and severity (failure trends)
CREATE OR REPLACE VIEW hydra.v_daily_alerts AS
SELECT
    toDate(event_time)       AS day,
    host,
    severity,
    uniqExact(zabbix_event_id) AS alerts
FROM hydra.alert_events
WHERE status = 'firing'
GROUP BY day, host, severity;

-- Daily log volume per host and severity (finds "noisy" devices)
CREATE OR REPLACE VIEW hydra.v_daily_log_volume AS
SELECT
    toDate(timestamp) AS day,
    host,
    severity_name,
    count()           AS events
FROM hydra.logs
GROUP BY day, host, severity_name;

-- -----------------------------------------------------------------------------
-- 5) ACCOUNTS AND PERMISSIONS
-- -----------------------------------------------------------------------------

-- Read profile: any write and DDL is forbidden (readonly = 2).
-- readonly = 2 (instead of 1) lets clients send format settings
-- (clickhouse-connect in Superset and HolmesGPT do that), but the time and
-- memory limits are locked by constraints (MAX / CONST).
CREATE SETTINGS PROFILE IF NOT EXISTS hydra_readonly_profile
SETTINGS
    readonly = 2 CONST,
    max_execution_time = 120 MAX 300,
    max_memory_usage = 8000000000 MAX 8000000000,
    max_result_rows = 500000 MAX 500000,
    result_overflow_mode = 'break';

-- Write profile (Vector): no settings changes, limited memory
CREATE SETTINGS PROFILE IF NOT EXISTS hydra_writer_profile
SETTINGS
    max_memory_usage = 4000000000,
    -- Merging small INSERTs on the server side (extra HDD protection)
    async_insert = 1,
    wait_for_async_insert = 1,
    async_insert_busy_timeout_max_ms = 5000;

-- Vector: ONLY INSERT into the Hydra tables, ONLY from the IP of the Hydra server
CREATE USER IF NOT EXISTS hydra_writer
    IDENTIFIED WITH sha256_password BY '__CH_WRITER_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_writer_profile';
GRANT INSERT ON hydra.logs         TO hydra_writer;
GRANT INSERT ON hydra.ai_reports   TO hydra_writer;
GRANT INSERT ON hydra.alert_events TO hydra_writer;
GRANT INSERT ON hydra.log_sources  TO hydra_writer;

-- Portal: ONLY writing ratings, dismissals and inventory imports (no reading, no deleting, no other tables)
CREATE USER IF NOT EXISTS hydra_rating
    IDENTIFIED WITH sha256_password BY '__CH_RATING_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_writer_profile';
GRANT INSERT ON hydra.ai_ratings TO hydra_rating;
GRANT INSERT ON hydra.incident_dismissals TO hydra_rating;
GRANT INSERT ON hydra.inventory TO hydra_rating;
GRANT INSERT ON hydra.inventory_imports TO hydra_rating;
GRANT INSERT ON hydra.case_vectors TO hydra_rating;

-- HolmesGPT and Superset: ONLY SELECT on the hydra database, ONLY from the Hydra server
CREATE USER IF NOT EXISTS hydra_ro
    IDENTIFIED WITH sha256_password BY '__CH_RO_PASSWORD__'
    __CH_HOST_CLAUSE__
    SETTINGS PROFILE 'hydra_readonly_profile';
GRANT SELECT ON hydra.* TO hydra_ro;

-- If the passwords change (reinstall), update the existing accounts:
ALTER USER hydra_writer IDENTIFIED WITH sha256_password BY '__CH_WRITER_PASSWORD__' __CH_HOST_CLAUSE__;
ALTER USER hydra_ro     IDENTIFIED WITH sha256_password BY '__CH_RO_PASSWORD__' __CH_HOST_CLAUSE__;
ALTER USER hydra_rating IDENTIFIED WITH sha256_password BY '__CH_RATING_PASSWORD__' __CH_HOST_CLAUSE__;
