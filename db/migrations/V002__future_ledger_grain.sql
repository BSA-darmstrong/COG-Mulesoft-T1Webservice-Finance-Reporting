-- Phase 2, FIRST APPLICATION ONLY, after V001. Never run from Mule startup.
-- Apply with a dedicated owner; new ingestion functions run as that owner.
-- No roles or credentials are created here. Review db/grants_example.sql separately.
BEGIN;
ALTER TABLE ops.sync_run DROP CONSTRAINT sync_run_domain_check;
ALTER TABLE ops.sync_run ADD CONSTRAINT sync_run_domain_check
 CHECK (domain IN ('CLASSIFICATION','JOB','LEDGER_PAIR'));

CREATE TABLE ops.ledger_run (
 run_id uuid PRIMARY KEY REFERENCES ops.sync_run,
 generation_number bigint GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL,
 source_environment text NOT NULL CHECK (source_environment IN ('TEST','PROD')),
 financial_year_label text, -- explicit optional configuration, never parsed from ledger name
 actual_ledger text NOT NULL CHECK (actual_ledger = '27JLACT'),
 budget_ledger text NOT NULL CHECK (budget_ledger = '27JLBUDA'),
 min_accounts integer NOT NULL CHECK (min_accounts >= 1),
 max_accounts integer NOT NULL CHECK (max_accounts >= min_accounts),
 min_previous_ratio numeric NOT NULL CHECK (min_previous_ratio BETWEEN 0 AND 1),
 allow_empty_periods boolean NOT NULL,
 source_contract text NOT NULL
);
CREATE TABLE stage.ledger_enumeration (
 run_id uuid NOT NULL REFERENCES ops.ledger_run,
 ledger_name text NOT NULL,
 status text NOT NULL CHECK (status IN ('A','I')),
 source_hash text NOT NULL,
 account_count integer NOT NULL,
 PRIMARY KEY (run_id,ledger_name,status)
);
CREATE TABLE stage.ledger_account (
 run_id uuid NOT NULL REFERENCES ops.ledger_run,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL CHECK (btrim(account_number_internal) <> ''),
 account_number_external text NOT NULL,
 chart_name text NOT NULL CHECK (btrim(chart_name) <> ''),
 status text NOT NULL CHECK (status IN ('A','I')),
 raw_components text[] NOT NULL,
 source_values jsonb NOT NULL,
 PRIMARY KEY (run_id,ledger_name,account_number_internal)
);
CREATE TABLE stage.ledger_balance_receipt (
 run_id uuid NOT NULL,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL,
 source_hash text NOT NULL,
 period_count integer NOT NULL,
 PRIMARY KEY (run_id,ledger_name,account_number_internal),
 FOREIGN KEY (run_id,ledger_name,account_number_internal) REFERENCES stage.ledger_account
);
CREATE TABLE stage.ledger_period_balance (
 run_id uuid NOT NULL,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL,
 source_period bigint NOT NULL,
 period_sequence_number bigint NOT NULL,
 balance numeric NOT NULL, debit numeric NOT NULL, credit numeric NOT NULL,
 balance2 numeric NOT NULL, debit2 numeric NOT NULL, credit2 numeric NOT NULL,
 units1 numeric NOT NULL, units2 numeric NOT NULL,
 source_values jsonb NOT NULL,
 PRIMARY KEY (run_id,ledger_name,account_number_internal,period_sequence_number),
 UNIQUE (run_id,ledger_name,account_number_internal,source_period),
 FOREIGN KEY (run_id,ledger_name,account_number_internal) REFERENCES stage.ledger_account
);
CREATE TABLE ops.ledger_event (
 event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES ops.ledger_run,
 operation text NOT NULL,
 scope text NOT NULL,
 requested integer NOT NULL,
 received integer NOT NULL,
 outcome text NOT NULL CHECK (outcome IN ('OK','FAILED')),
 safe_error_code text,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE finance.ledger_generation (
 run_id uuid PRIMARY KEY REFERENCES ops.ledger_run,
 generation_number bigint NOT NULL UNIQUE,
 source_environment text NOT NULL,
 financial_year_label text,
 actual_ledger text NOT NULL,
 budget_ledger text NOT NULL,
 source_contract text NOT NULL,
 extraction_started_at timestamptz NOT NULL,
 published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (source_environment,run_id)
);
CREATE TABLE finance.ledger_snapshot_account (
 run_id uuid NOT NULL REFERENCES finance.ledger_generation,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL,
 account_number_external text NOT NULL,
 chart_name text NOT NULL,
 status text NOT NULL,
 raw_components text[] NOT NULL,
 source_values jsonb NOT NULL,
 job_number_candidate text,
 job_context jsonb, -- copied at publication; never joined to mutable dimensions in views
 PRIMARY KEY (run_id,ledger_name,account_number_internal)
);
CREATE TABLE finance.ledger_snapshot_balance (LIKE stage.ledger_period_balance INCLUDING CONSTRAINTS);
ALTER TABLE finance.ledger_snapshot_balance
 ADD PRIMARY KEY (run_id,ledger_name,account_number_internal,period_sequence_number),
 ADD UNIQUE (run_id,ledger_name,account_number_internal,source_period),
 ADD FOREIGN KEY (run_id,ledger_name,account_number_internal) REFERENCES finance.ledger_snapshot_account;
CREATE TABLE finance.ledger_current (
 source_environment text PRIMARY KEY,
 run_id uuid NOT NULL,
 FOREIGN KEY (source_environment,run_id) REFERENCES finance.ledger_generation(source_environment,run_id)
);

CREATE FUNCTION finance.ledger_immutable() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN RAISE EXCEPTION 'Reporting snapshots are immutable'; END; $$;
CREATE TRIGGER immutable_generation BEFORE UPDATE OR DELETE OR TRUNCATE ON finance.ledger_generation
 FOR EACH STATEMENT EXECUTE FUNCTION finance.ledger_immutable();
CREATE TRIGGER immutable_accounts BEFORE UPDATE OR DELETE OR TRUNCATE ON finance.ledger_snapshot_account
 FOR EACH STATEMENT EXECUTE FUNCTION finance.ledger_immutable();
CREATE TRIGGER immutable_balances BEFORE UPDATE OR DELETE OR TRUNCATE ON finance.ledger_snapshot_balance
 FOR EACH STATEMENT EXECUTE FUNCTION finance.ledger_immutable();

-- Serializes all staging/publication/failure mutations for this run.
CREATE FUNCTION ops.ledger_open(p_run uuid) RETURNS ops.ledger_run
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run;
BEGIN
 SELECT * INTO STRICT r FROM ops.ledger_run WHERE run_id=p_run FOR UPDATE;
 IF NOT EXISTS (SELECT 1 FROM ops.sync_run WHERE run_id=p_run AND domain='LEDGER_PAIR' AND status='RUNNING') THEN
  RAISE EXCEPTION 'Ledger run is not open';
 END IF;
 RETURN r;
END; $$;

CREATE FUNCTION ops.ledger_begin(p_run uuid,p_environment text,p_year text,
 p_actual text,p_budget text,p_min integer,p_max integer,p_ratio numeric,p_empty boolean)
 RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE n bigint;
BEGIN
 INSERT INTO ops.sync_run(run_id,domain,status,source_contract)
 VALUES(p_run,'LEDGER_PAIR','RUNNING','T1 ledger contracts bb4b4364; local d47ebb2');
 INSERT INTO ops.ledger_run(run_id,source_environment,financial_year_label,actual_ledger,budget_ledger,
 min_accounts,max_accounts,min_previous_ratio,allow_empty_periods,source_contract)
 VALUES(p_run,p_environment,nullif(btrim(p_year),''),p_actual,p_budget,p_min,p_max,p_ratio,p_empty,
 'T1 ledger contracts bb4b4364; local d47ebb2') RETURNING generation_number INTO n;
 RETURN n;
END; $$;

CREATE FUNCTION stage.ledger_accounts(p_run uuid,p_ledger text,p_status text,p_response jsonb)
 RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; item jsonb; a jsonb; vals jsonb; n integer; h text; previous text; k text;
BEGIN
 r := ops.ledger_open(p_run);
 IF p_ledger NOT IN (r.actual_ledger,r.budget_ledger) OR p_status NOT IN ('A','I') THEN
  RAISE EXCEPTION 'Unexpected enumeration scope';
 END IF;
 IF jsonb_typeof(p_response->'Items') IS DISTINCT FROM 'array'
 OR coalesce(p_response->'Messages','[]') <> '[]' THEN RAISE EXCEPTION 'Invalid source envelope'; END IF;
 IF jsonb_array_length(p_response->'Items') <> 1 THEN RAISE EXCEPTION 'Expected one ledger enumeration'; END IF;
 item := p_response->'Items'->0;
 IF item->>'LedgerName' IS DISTINCT FROM p_ledger
 OR coalesce(item->'Messages','[]') <> '[]'
 OR jsonb_typeof(item->'LedgerAccounts') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'Invalid account response'; END IF;
 n := jsonb_array_length(item->'LedgerAccounts');
 IF n > r.max_accounts THEN RAISE EXCEPTION 'Account safety limit exceeded'; END IF;
 h := encode(sha256(convert_to(item::text,'UTF8')),'hex');
 SELECT source_hash INTO previous FROM stage.ledger_enumeration
 WHERE run_id=p_run AND ledger_name=p_ledger AND status=p_status;
 IF FOUND THEN
  IF previous <> h THEN RAISE EXCEPTION 'Enumeration replay changed'; END IF;
  RETURN n;
 END IF;
 FOR a IN SELECT value FROM jsonb_array_elements(item->'LedgerAccounts') LOOP
  IF a->>'LedgerName' IS DISTINCT FROM p_ledger OR a->>'Status' IS DISTINCT FROM p_status
   OR coalesce(a->'Messages','[]') <> '[]' THEN RAISE EXCEPTION 'Account scope mismatch'; END IF;
  FOREACH k IN ARRAY ARRAY['LedgerName','AccountNumberInternal','AccountNumberExternal','ChartName','Status','AccountName','AccountName2'] LOOP
   IF jsonb_typeof(a->k) IS DISTINCT FROM 'string' THEN RAISE EXCEPTION 'Missing account field %',k; END IF;
  END LOOP;
  FOREACH k IN ARRAY ARRAY['BalanceAmount1','BalanceUnits1','CommitmentTotal','TotalBalance'] LOOP
   IF jsonb_typeof(a->k) IS DISTINCT FROM 'number' THEN RAISE EXCEPTION 'Invalid account amount %',k; END IF;
  END LOOP;
  SELECT jsonb_object_agg(key,value) INTO vals FROM jsonb_each(a)
   WHERE key=ANY(ARRAY['LedgerName','AccountNumberInternal','AccountNumberExternal','ChartName','Status',
    'AccountName','AccountName2','BalanceAmount1','BalanceUnits1','CommitmentTotal','TotalBalance']);
  -- PK rejects duplicates within a response and across A/I. No silent deduplication.
  INSERT INTO stage.ledger_account VALUES(p_run,p_ledger,a->>'AccountNumberInternal',
   a->>'AccountNumberExternal',a->>'ChartName',p_status,
   string_to_array(a->>'AccountNumberExternal','-'),vals);
 END LOOP;
 IF (SELECT count(*) FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=p_ledger) > r.max_accounts THEN
  RAISE EXCEPTION 'Total account safety limit exceeded';
 END IF;
 INSERT INTO stage.ledger_enumeration VALUES(p_run,p_ledger,p_status,h,n);
 INSERT INTO ops.ledger_event(run_id,operation,scope,requested,received,outcome)
 VALUES(p_run,'ListAccountsByLedgerName',p_ledger||':'||p_status,1,n,'OK');
 RETURN n;
END; $$;

CREATE FUNCTION ops.ledger_pending_accounts(p_run uuid,p_ledger text)
 RETURNS TABLE(ledger_name text,account_number_internal text)
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run;
BEGIN
 r := ops.ledger_open(p_run);
 IF p_ledger NOT IN (r.actual_ledger,r.budget_ledger) OR
 (SELECT count(*) FROM stage.ledger_enumeration e WHERE e.run_id=p_run AND e.ledger_name=p_ledger) <> 2 THEN
  RAISE EXCEPTION 'Account manifest is not sealed';
 END IF;
 RETURN QUERY SELECT a.ledger_name,a.account_number_internal FROM stage.ledger_account a
 WHERE a.run_id=p_run AND a.ledger_name=p_ledger AND NOT EXISTS
 (SELECT 1 FROM stage.ledger_balance_receipt b WHERE b.run_id=a.run_id AND b.ledger_name=a.ledger_name
 AND b.account_number_internal=a.account_number_internal) ORDER BY a.account_number_internal;
END; $$;

CREATE FUNCTION stage.ledger_balances(p_run uuid,p_requested jsonb,p_response jsonb)
 RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; q jsonb; item jsonb; b jsonb; l text; a text; k text; h text; previous text; n integer;
BEGIN
 r := ops.ledger_open(p_run);
 IF jsonb_typeof(p_requested) IS DISTINCT FROM 'array' OR jsonb_typeof(p_response->'Items') IS DISTINCT FROM 'array'
 OR coalesce(p_response->'Messages','[]') <> '[]' THEN RAISE EXCEPTION 'Invalid balance envelope'; END IF;
 n := jsonb_array_length(p_requested);
 IF n < 1 OR n > 100 OR jsonb_array_length(p_response->'Items') <> n THEN RAISE EXCEPTION 'Missing batch items or invalid size'; END IF;
 IF (SELECT count(DISTINCT (value->>'LedgerName',value->>'AccountNumber')) FROM jsonb_array_elements(p_requested)) <> n
 OR (SELECT count(DISTINCT (value->>'LedgerName',value->>'AccountNumber')) FROM jsonb_array_elements(p_response->'Items')) <> n THEN
  RAISE EXCEPTION 'Duplicate batch identity';
 END IF;
 FOR q IN SELECT value FROM jsonb_array_elements(p_requested) LOOP
  l := q->>'LedgerName'; a := q->>'AccountNumber';
  IF (SELECT count(*) FROM stage.ledger_enumeration WHERE run_id=p_run AND ledger_name=l) <> 2
   OR NOT EXISTS (SELECT 1 FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=l AND account_number_internal=a) THEN
   RAISE EXCEPTION 'Account absent from sealed manifest';
  END IF;
  SELECT value INTO STRICT item FROM jsonb_array_elements(p_response->'Items')
   WHERE value->>'LedgerName'=l AND value->>'AccountNumber'=a;
  IF coalesce(item->'Messages','[]') <> '[]' OR jsonb_typeof(item->'PeriodBalances') IS DISTINCT FROM 'array' THEN
   RAISE EXCEPTION 'Invalid period response'; END IF;
  IF NOT r.allow_empty_periods AND jsonb_array_length(item->'PeriodBalances')=0 THEN RAISE EXCEPTION 'Empty period response requires explicit technical policy'; END IF;
  h := encode(sha256(convert_to(item::text,'UTF8')),'hex');
  SELECT source_hash INTO previous FROM stage.ledger_balance_receipt
   WHERE run_id=p_run AND ledger_name=l AND account_number_internal=a;
  IF FOUND THEN
   IF previous <> h THEN RAISE EXCEPTION 'Balance replay changed'; END IF;
   CONTINUE;
  END IF;
  FOR b IN SELECT value FROM jsonb_array_elements(item->'PeriodBalances') LOOP
   IF b->>'LedgerName' IS DISTINCT FROM l OR b->>'AccountNumber' IS DISTINCT FROM a
    OR coalesce(b->'Messages','[]') <> '[]' THEN RAISE EXCEPTION 'Period identity mismatch'; END IF;
   FOREACH k IN ARRAY ARRAY['Period','PeriodSequenceNumber','Balance','Debit','Credit','Balance2','Debit2','Credit2','Units1','Units2'] LOOP
    IF jsonb_typeof(b->k) IS DISTINCT FROM 'number' THEN RAISE EXCEPTION 'Missing numeric field %',k; END IF;
   END LOOP;
   IF (b->>'Period')::numeric <> trunc((b->>'Period')::numeric)
    OR (b->>'PeriodSequenceNumber')::numeric <> trunc((b->>'PeriodSequenceNumber')::numeric) THEN RAISE EXCEPTION 'Fractional period identifier'; END IF;
   INSERT INTO stage.ledger_period_balance VALUES(p_run,l,a,(b->>'Period')::numeric::bigint,(b->>'PeriodSequenceNumber')::numeric::bigint,
    (b->>'Balance')::numeric,(b->>'Debit')::numeric,(b->>'Credit')::numeric,
    (b->>'Balance2')::numeric,(b->>'Debit2')::numeric,(b->>'Credit2')::numeric,
    (b->>'Units1')::numeric,(b->>'Units2')::numeric,
    (SELECT jsonb_object_agg(key,value) FROM jsonb_each(b) WHERE key=ANY(ARRAY['LedgerName','AccountNumber',
     'Period','PeriodSequenceNumber','Balance','Debit','Credit','Balance2','Debit2','Credit2','Units1','Units2'])));
  END LOOP;
  INSERT INTO stage.ledger_balance_receipt VALUES(p_run,l,a,h,jsonb_array_length(item->'PeriodBalances'));
 END LOOP;
 INSERT INTO ops.ledger_event(run_id,operation,scope,requested,received,outcome)
 VALUES(p_run,'PeriodBalancesByLedgerName','BATCH',n,n,'OK');
 RETURN n;
END; $$;

CREATE FUNCTION finance.ledger_publish(p_run uuid) RETURNS bigint
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r ops.ledger_run; l text; current_number bigint; previous_count bigint; n bigint;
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
 FOREACH l IN ARRAY ARRAY[r.actual_ledger,r.budget_ledger] LOOP
  IF (SELECT count(*) FROM stage.ledger_enumeration WHERE run_id=p_run AND ledger_name=l) <> 2 THEN RAISE EXCEPTION 'Incomplete paired enumeration'; END IF;
  SELECT count(*) INTO n FROM stage.ledger_account WHERE run_id=p_run AND ledger_name=l;
  IF n < r.min_accounts THEN RAISE EXCEPTION 'Account count below technical floor'; END IF;
  SELECT count(*) INTO previous_count FROM finance.ledger_current c
   JOIN finance.ledger_generation g USING(run_id) JOIN finance.ledger_snapshot_account a USING(run_id)
   WHERE c.source_environment=r.source_environment AND a.ledger_name=l
   AND g.financial_year_label IS NOT DISTINCT FROM r.financial_year_label;
  IF previous_count > 0 AND n < previous_count * r.min_previous_ratio THEN RAISE EXCEPTION 'Account count decreased beyond technical policy'; END IF;
 END LOOP;
 IF EXISTS (SELECT 1 FROM stage.ledger_account a WHERE a.run_id=p_run AND NOT EXISTS
  (SELECT 1 FROM stage.ledger_balance_receipt b WHERE b.run_id=a.run_id AND b.ledger_name=a.ledger_name
    AND b.account_number_internal=a.account_number_internal)) THEN RAISE EXCEPTION 'Incomplete period extraction'; END IF;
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

CREATE FUNCTION ops.ledger_fail(p_run uuid,p_code text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 PERFORM 1 FROM ops.ledger_run WHERE run_id=p_run FOR UPDATE;
 IF NOT FOUND OR EXISTS (SELECT 1 FROM finance.ledger_generation WHERE run_id=p_run) THEN RETURN false; END IF;
 UPDATE ops.sync_run SET status=CASE WHEN EXISTS(SELECT 1 FROM stage.ledger_account WHERE run_id=p_run)
 THEN 'PARTIAL' ELSE 'FAILED' END,finished_at=clock_timestamp(),error_code=
 CASE WHEN p_code ~ '^[A-Z][A-Z0-9_]*:[A-Z][A-Z0-9_]*$' THEN p_code ELSE 'LEDGER:FAILURE' END
 WHERE run_id=p_run AND status='RUNNING';
 IF FOUND THEN INSERT INTO ops.ledger_event(run_id,operation,scope,requested,received,outcome,safe_error_code)
 SELECT p_run,'RUN','PAIR',0,0,'FAILED',error_code FROM ops.sync_run WHERE run_id=p_run; RETURN true; END IF;
 RETURN false;
END; $$;

CREATE VIEW finance.v_ledger_history AS
 SELECT g.source_environment,g.generation_number,g.run_id,g.financial_year_label,
 g.financial_year_label IS NOT NULL AS financial_year_configured,
 g.extraction_started_at,g.published_at,g.source_contract,
 CASE WHEN a.ledger_name=g.actual_ledger THEN 'ACTUAL' ELSE 'AMENDED_BUDGET' END AS ledger_role,
 a.ledger_name,a.account_number_internal,a.account_number_external,a.chart_name,a.status,a.raw_components,
 a.job_number_candidate,a.job_context,a.source_values AS account_source_values,
 b.source_period,b.period_sequence_number,b.balance,b.debit,b.credit,b.balance2,b.debit2,b.credit2,
 b.units1,b.units2,b.source_values AS period_source_values
 FROM finance.ledger_generation g JOIN finance.ledger_snapshot_account a USING(run_id)
 LEFT JOIN finance.ledger_snapshot_balance b USING(run_id,ledger_name,account_number_internal);
CREATE VIEW finance.v_ledger_current AS
 SELECT h.* FROM finance.v_ledger_history h JOIN finance.ledger_current c USING(source_environment,run_id);
-- Intentionally no summation across periods, sign conversion, business exclusions or zero fill.
-- No grants to PUBLIC: grant only ingestion functions and reporting views to the intended roles.
REVOKE ALL ON ops.ledger_run,ops.ledger_event,stage.ledger_enumeration,stage.ledger_account,
 stage.ledger_balance_receipt,stage.ledger_period_balance,finance.ledger_generation,
 finance.ledger_snapshot_account,finance.ledger_snapshot_balance,finance.ledger_current,
 finance.v_ledger_history,finance.v_ledger_current FROM PUBLIC;
DO $$ DECLARE f record; BEGIN
 FOR f IN SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname IN ('ops','stage','finance') AND p.proname LIKE 'ledger_%' LOOP
  EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC',f.signature);
 END LOOP;
END; $$;
COMMIT;
