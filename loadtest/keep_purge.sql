-- Hydra AIOps — delete the load test's alerts from Keep's database (hydra loadtest clean).
--
-- Only alerts that are PROVABLY from the load test: host lt-* AND environment "loadtest" (both are set by
-- loadtest/ on the test hosts). With them: their last state, enrichments, history (audit), raw events,
-- incident links and the workflow runs (holmes-rca) that ran only for them. One transaction: all or nothing.
-- A table this Keep version does not have is skipped. Prints how many rows each step deleted.
-- Tables and columns: Keep 0.55 (keep/api/models/db/alert.py, workflow.py).

\set ON_ERROR_STOP on
BEGIN;

CREATE TEMP TABLE lt_alert ON COMMIT DROP AS
  SELECT id, fingerprint FROM alert
  WHERE (event::json ->> 'hostname') LIKE 'lt-%' AND (event::json ->> 'environment') = 'loadtest';
CREATE TEMP TABLE lt_fp ON COMMIT DROP AS SELECT DISTINCT fingerprint FROM lt_alert;
-- a fingerprint that also has a non-test alert is kept (never delete what is not provably test)
DELETE FROM lt_fp WHERE fingerprint IN (
  SELECT a.fingerprint FROM alert a JOIN lt_fp f ON f.fingerprint = a.fingerprint
  WHERE NOT ((a.event::json ->> 'hostname') LIKE 'lt-%' AND (a.event::json ->> 'environment') = 'loadtest'));
DELETE FROM lt_alert WHERE fingerprint NOT IN (SELECT fingerprint FROM lt_fp);

CREATE TEMP TABLE lt_run ON COMMIT DROP AS
  SELECT DISTINCT w.workflow_execution_id AS id FROM workflowtoalertexecution w
  WHERE w.alert_fingerprint IN (SELECT fingerprint FROM lt_fp)
    AND NOT EXISTS (SELECT 1 FROM workflowtoalertexecution o
                    WHERE o.workflow_execution_id = w.workflow_execution_id
                      AND o.alert_fingerprint NOT IN (SELECT fingerprint FROM lt_fp));

DO $$
DECLARE n bigint;
BEGIN
  RAISE NOTICE 'keep: % test alert row(s), % fingerprint(s), % workflow run(s)',
    (SELECT count(*) FROM lt_alert), (SELECT count(*) FROM lt_fp), (SELECT count(*) FROM lt_run);
  IF to_regclass('workflowexecutionlog') IS NOT NULL THEN
    DELETE FROM workflowexecutionlog WHERE workflow_execution_id IN (SELECT id FROM lt_run); GET DIAGNOSTICS n = ROW_COUNT;
    RAISE NOTICE 'keep: workflowexecutionlog %', n; END IF;
  DELETE FROM workflowtoalertexecution WHERE workflow_execution_id IN (SELECT id FROM lt_run)
     OR alert_fingerprint IN (SELECT fingerprint FROM lt_fp); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: workflowtoalertexecution %', n;
  IF to_regclass('workflowtoincidentexecution') IS NOT NULL THEN
    DELETE FROM workflowtoincidentexecution WHERE workflow_execution_id IN (SELECT id FROM lt_run); END IF;
  DELETE FROM workflowexecution WHERE id IN (SELECT id FROM lt_run); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: workflowexecution %', n;
  IF to_regclass('lastalerttoincident') IS NOT NULL THEN
    DELETE FROM lastalerttoincident WHERE fingerprint IN (SELECT fingerprint FROM lt_fp); END IF;
  IF to_regclass('alerttoincident') IS NOT NULL THEN
    DELETE FROM alerttoincident WHERE alert_id IN (SELECT id FROM lt_alert); END IF;
  DELETE FROM lastalert WHERE fingerprint IN (SELECT fingerprint FROM lt_fp); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: lastalert %', n;
  DELETE FROM alertenrichment WHERE alert_fingerprint IN (SELECT fingerprint FROM lt_fp); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: alertenrichment %', n;
  IF to_regclass('commentmention') IS NOT NULL THEN
    DELETE FROM commentmention WHERE comment_id IN (SELECT id FROM alertaudit WHERE fingerprint IN (SELECT fingerprint FROM lt_fp)); END IF;
  DELETE FROM alertaudit WHERE fingerprint IN (SELECT fingerprint FROM lt_fp); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: alertaudit %', n;
  DELETE FROM alert WHERE id IN (SELECT id FROM lt_alert); GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'keep: alert %', n;
  IF to_regclass('alertraw') IS NOT NULL THEN
    DELETE FROM alertraw WHERE (raw_alert::json ->> 'hostName') LIKE 'lt-%'
       AND raw_alert::text LIKE '%loadtest%'; GET DIAGNOSTICS n = ROW_COUNT;
    RAISE NOTICE 'keep: alertraw %', n; END IF;
END $$;

COMMIT;
