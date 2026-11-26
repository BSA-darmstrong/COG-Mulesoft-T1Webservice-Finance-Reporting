-- Phase 3 remediation, FIRST APPLICATION ONLY, after V002. Never run from Mule startup.
-- Separates extraction (staging + validation) from publication. Apply as the same dedicated
-- non-login owner as V002. No tables are altered; no roles/credentials are created.
-- Adds: ops.ledger_assert_complete (shared completeness check), ops.ledger_stage_validate
-- (read-only inspection summary + validation receipt, never publishes) and
-- finance.ledger_publish_staged (publishes an identified, previously validated run).
-- finance.ledger_publish is replaced in place with identical behaviour: it still performs
-- the stale-run, completeness, floor and decrease checks itself (rechecked at publication).
BEGIN;

CREATE FUNCTION ops.ledger_assert_complete(p_run uuid) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; l text; previous_count bigint; n bigint; summary jsonb := '{}'::jsonb;
BEGIN
 SELECT * INTO STRICT r FROM ops.ledger_run WHERE run_id=p_run;
 FOREACH l IN ARRAY ARRAY[r.actual_ledger,r.budget_ledger] LOOP
  IF (SELECT count(*) FROM stage.ledger_enumeration WHERE run_id=p_run AND ledger_name=l) <> 2 THEN RAISE EXCEPTION 'Incomplete paired enumeration'; END IF;
  SELECT count(*) INTO n FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=l;
  IF n < r.min_accounts THEN RAISE EXCEPTION 'Account count below technical floor'; END IF;
  SELECT count(*) INTO previous_count FROM finance.ledger_current c
   JOIN finance.ledger_generation g USING(run_id) JOIN finance.ledger_snapshot_account a USING(run_id)
   WHERE c.source_environment=r.source_environment AND a.ledger_name=l
   AND g.financial_year_label IS NOT DISTINCT FROM r.financial_year_label;
  IF previous_count > 0 AND n < previous_count * r.min_previous_ratio THEN RAISE EXCEPTION 'Account count decreased beyond technical policy'; END IF;
  summary := summary || jsonb_build_object(l, jsonb_build_object(
   'accounts', n,
   'activeAccounts', (SELECT count(*) FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=l AND status='A'),
   'inactiveAccounts', (SELECT count(*) FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=l AND status='I'),
   'periodRows', (SELECT count(*) FROM stage.ledger_period_balance WHERE run_id=p_run AND ledger_name=l),
   'previousPublishedAccounts', previous_count));
 END LOOP;
 IF EXISTS (SELECT 1 FROM stage.ledger_account a WHERE a.run_id=p_run AND NOT EXISTS
  (SELECT 1 FROM stage.ledger_balance_receipt b WHERE b.run_id=a.run_id AND b.ledger_name=a.ledger_name
    AND b.account_number_internal=a.account_number_internal)) THEN RAISE EXCEPTION 'Incomplete period extraction'; END IF;
 RETURN summary;
END; $$;

-- Technical validation of a staged run. Writes no snapshot. Raises if the run is incomplete.
-- Staleness is reported, not raised: publication is where freshness is enforced.
CREATE FUNCTION ops.ledger_stage_validate(p_run uuid) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; summary jsonb; current_number bigint; total_accounts integer; total_rows integer;
BEGIN
 r := ops.ledger_open(p_run);
 summary := ops.ledger_assert_complete(p_run);
 SELECT g.generation_number INTO current_number FROM finance.ledger_current c
  JOIN finance.ledger_generation g USING(run_id) WHERE c.source_environment=r.source_environment;
 SELECT count(*) INTO total_accounts FROM stage.ledger_account WHERE run_id=p_run;
 SELECT count(*) INTO total_rows FROM stage.ledger_period_balance WHERE run_id=p_run;
 IF NOT EXISTS (SELECT 1 FROM ops.ledger_event WHERE run_id=p_run AND operation='STAGE_VALIDATED' AND outcome='OK') THEN
  INSERT INTO ops.ledger_event(run_id,operation,scope,requested,received,outcome)
  VALUES(p_run,'STAGE_VALIDATED','PAIR',total_accounts,total_rows,'OK');
 END IF;
 RETURN jsonb_build_object('runId',p_run,'sourceEnvironment',r.source_environment,
  'generation',r.generation_number,'currentPublishedGeneration',current_number,
  'freshAtValidation',(current_number IS NULL OR current_number < r.generation_number),
  'published',false,'accounts',total_accounts,'periodRows',total_rows,'ledgers',summary);
END; $$;

-- Publishes one identified run that has a validation receipt. Replay of an already
-- published run returns its original generation. finance.ledger_publish rechecks
-- freshness and completeness under its locks; the receipt is not a substitute.
CREATE FUNCTION finance.ledger_publish_staged(p_run uuid) RETURNS bigint
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE published bigint;
BEGIN
 SELECT generation_number INTO published FROM finance.ledger_generation WHERE run_id=p_run;
 IF FOUND THEN RETURN published; END IF;
 IF NOT EXISTS (SELECT 1 FROM ops.ledger_event WHERE run_id=p_run AND operation='STAGE_VALIDATED' AND outcome='OK') THEN
  RAISE EXCEPTION 'Run has no stage validation';
 END IF;
 RETURN finance.ledger_publish(p_run);
END; $$;

CREATE OR REPLACE FUNCTION finance.ledger_publish(p_run uuid) RETURNS bigint
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; current_number bigint;
BEGIN
 -- Successful replay returns the original generation, without moving the pointer backwards.
 SELECT generation_number INTO current_number FROM finance.ledger_generation WHERE run_id=p_run;
 IF FOUND THEN RETURN current_number; END IF;
 SELECT * INTO STRICT r FROM ops.ledger_run WHERE run_id=p_run FOR UPDATE;
 -- Recheck after the per-run lock for concurrent successful replay.
 SELECT generation_number INTO current_number FROM finance.ledger_generation WHERE run_id=p_run;
 IF FOUND THEN RETURN current_number; END IF;
 PERFORM ops.ledger_open(p_run);
 PERFORM pg_advisory_xact_lock(hashtext('finance.ledger.'||r.source_environment));
 SELECT g.generation_number INTO current_number FROM finance.ledger_current c
 JOIN finance.ledger_generation g USING(run_id) WHERE c.source_environment=r.source_environment;
 IF current_number >= r.generation_number THEN RAISE EXCEPTION 'Stale ledger run'; END IF;
 PERFORM ops.ledger_assert_complete(p_run);
 INSERT INTO finance.ledger_generation(run_id,generation_number,source_environment,financial_year_label,
 actual_ledger,budget_ledger,source_contract,extraction_started_at)
 SELECT p_run,r.generation_number,r.source_environment,r.financial_year_label,r.actual_ledger,r.budget_ledger,
 r.source_contract,started_at FROM ops.sync_run WHERE run_id=p_run;
 INSERT INTO finance.ledger_snapshot_account
 SELECT a.run_id,a.ledger_name,a.account_number_internal,a.account_number_external,a.chart_name,a.status,
 a.raw_components,a.source_values,
 CASE WHEN a.chart_name='JOBCHRT2' AND a.account_number_external ~ '^[0-9]{2}-[0-9]{5}-[0-9]{4}-[0-9]{3}$'
 THEN a.raw_components[2] END,
 CASE WHEN j.job_number IS NOT NULL THEN jsonb_build_object('job_number',j.job_number,'description',j.description,
 'classification_code',j.classification_code,'classification_description',c.description,
 'job_run_id',j.last_run_id,'classification_run_id',c.last_run_id) END
 FROM stage.ledger_account a LEFT JOIN finance.job_master j ON a.chart_name='JOBCHRT2'
 AND a.account_number_external ~ '^[0-9]{2}-[0-9]{5}-[0-9]{4}-[0-9]{3}$'
 AND j.chart_name=a.chart_name AND j.job_number=a.raw_components[2]
 LEFT JOIN finance.classification c ON c.selection_type='JBCLASS' AND c.selection_code=j.classification_code
 WHERE a.run_id=p_run;
 INSERT INTO finance.ledger_snapshot_balance SELECT * FROM stage.ledger_period_balance WHERE run_id=p_run;
 INSERT INTO finance.ledger_current VALUES(r.source_environment,p_run)
 ON CONFLICT(source_environment) DO UPDATE SET run_id=EXCLUDED.run_id;
 UPDATE ops.sync_run SET status='SUCCEEDED',finished_at=clock_timestamp(),records_published=
 (SELECT count(*) FROM finance.ledger_snapshot_balance WHERE run_id=p_run) WHERE run_id=p_run;
 RETURN r.generation_number;
END; $$;

REVOKE ALL ON FUNCTION ops.ledger_assert_complete(uuid), ops.ledger_stage_validate(uuid),
 finance.ledger_publish_staged(uuid) FROM PUBLIC;
COMMIT;
