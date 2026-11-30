-- RaaS TEST ingestion pathway, FIRST APPLICATION ONLY, after V003. FORWARD-ONLY. Never run from Mule startup.
-- Apply as the same dedicated non-login owner as V002/V003. No roles/credentials are created here.
--
-- ISOLATION (deliberate, enforced by the schema, not by convention):
--  * Everything lives in the new schema "raas". No existing table, view, function, constraint or grant is altered.
--    ops.sync_run, ops.ledger_run, stage.*, finance.* and the two Power BI views are untouched.
--  * Only source_environment 'TEST' is accepted.
--  * There is NO promotion function and no path into finance.*. promotion_status is constrained to 'NOT_PROMOTED'.
--    Promoting RaaS data to the existing reporting contract is a separate, later, explicitly approved migration.
--  * Nothing here is granted to the reporting reader. The writer receives EXECUTE on the five ingestion functions only
--    (db/grants_raas.sql) and no table privileges.
--
-- SOURCE PRESERVATION: numeric values are parsed from jsonb numbers (exact), never through a double. Text and code fields are
-- stored exactly as supplied (no trim, pad or cast) and a JSON number where a text code is required is REJECTED, because leading
-- zeros could already have been lost at source. Nothing is fabricated: there is no debit, credit, period_sequence_number or
-- balance column. The only derived value (running balance) is computed in a view, labelled DERIVED, never stored as source.
--
-- DESCRIPTIONS: job_description and job_classification_description are stored under RaaS-specific names. They are NOT the
-- existing job_context description fields and are not substituted for them (Finance register FIN-10/FIN-11).
BEGIN;
CREATE SCHEMA raas;

CREATE TABLE raas.run (
 run_id uuid PRIMARY KEY,
 raas_sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL, -- database-issued ordering, independent of finance.ledger_run
 source_environment text NOT NULL CHECK (source_environment = 'TEST'),
 source_label text NOT NULL CHECK (btrim(source_label) <> ''),      -- logical service name, never a URL, host or credential
 contract_name text NOT NULL,
 status text NOT NULL CHECK (status IN ('STAGING','VALIDATED','FAILED')),
 promotion_status text NOT NULL DEFAULT 'NOT_PROMOTED' CHECK (promotion_status = 'NOT_PROMOTED'),
 expected_ledgers text[] NOT NULL CHECK (cardinality(expected_ledgers) >= 1),
 max_chunk_rows integer NOT NULL CHECK (max_chunk_rows BETWEEN 1 AND 50000),
 min_accounts integer NOT NULL CHECK (min_accounts >= 1),
 min_previous_ratio numeric NOT NULL CHECK (min_previous_ratio BETWEEN 0 AND 1),
 config jsonb NOT NULL DEFAULT '{}'::jsonb,
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 finished_at timestamptz,
 declared_total_records bigint,
 source_key text,
 wire_bytes bigint, decoded_bytes bigint, content_encoding text, extraction_ms bigint,
 metrics jsonb,
 validation jsonb,
 error_code text CHECK (error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]*:[A-Z][A-Z0-9_]*$')
);

CREATE TABLE raas.chunk (
 run_id uuid NOT NULL REFERENCES raas.run,
 chunk_no integer NOT NULL CHECK (chunk_no >= 1),
 row_count integer NOT NULL CHECK (row_count >= 1),
 source_hash text NOT NULL,                     -- SHA-256 of the chunk exactly as received by the database
 received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (run_id, chunk_no)
);

-- Account-level attributes. The source repeats them on every period row; they are stored once and REQUIRED to be identical on
-- every row (a difference fails the run). Commitment categories are account-level, repeated per period, never summed.
CREATE TABLE raas.account (
 run_id uuid NOT NULL REFERENCES raas.run,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL CHECK (btrim(account_number_internal) <> ''),
 account_number_external text NOT NULL,         -- ACCOUNT
 account_short_description text NOT NULL,       -- ACCOUNTSHORTDESCRIPTION
 account_description text NOT NULL,             -- ACCOUNTDESCRIPTION
 chart_name text NOT NULL,                      -- CHARTNAME
 ledger_account_status text NOT NULL,           -- LEDGERACCOUNTSTATUS (observed A/I; not constrained here)
 section text NOT NULL, job text NOT NULL, account_type text NOT NULL, natural_account_component text NOT NULL,
 job_description text NOT NULL,                 -- RaaS value; not the existing job_context description (FIN-10)
 directorate text NOT NULL, directorate_description text NOT NULL,
 program text NOT NULL, program_description text NOT NULL,
 subprogram text NOT NULL, subprogram_description text NOT NULL,
 job_classification text NOT NULL,
 job_classification_description text NOT NULL,  -- RaaS value; not the existing classification description (FIN-11)
 contract_commitment_amount1 numeric NOT NULL,          -- CONTRACTCOMMITMENTAMOUNT1
 received_purchase_order_commitment numeric NOT NULL,   -- RECEIVEDPURCHASEORDERCOMMITMEN (source name is truncated)
 expense_commitment_amount1 numeric NOT NULL,           -- EXPENSECOMMITMENTAMOUNT1
 purchase_order_commitment_amount1 numeric NOT NULL,    -- PURCHASEORDERCOMMITMENTAMOUNT1
 purchase_requisition_commitment numeric NOT NULL,      -- PURCHASEREQUISITIONCOMMITMENTA (source name is truncated)
 revenue_commitment_amount1 numeric NOT NULL,           -- REVENUECOMMITMENTAMOUNT1
 PRIMARY KEY (run_id, ledger_name, account_number_internal)
);

CREATE TABLE raas.period_balance (
 run_id uuid NOT NULL,
 ledger_name text NOT NULL,
 account_number_internal text NOT NULL,
 source_period integer NOT NULL,               -- PERIOD, exact integer
 chunk_no integer NOT NULL,                    -- provenance: the received chunk that carried this row
 amount numeric NOT NULL,                      -- AMOUNT exactly as supplied
 units numeric NOT NULL,                       -- UNITS
 amount2 numeric NOT NULL,                     -- AMOUNT2
 units2 numeric NOT NULL,                      -- UNITS2
 PRIMARY KEY (run_id, ledger_name, account_number_internal, source_period),
 FOREIGN KEY (run_id, ledger_name, account_number_internal) REFERENCES raas.account,
 FOREIGN KEY (run_id, chunk_no) REFERENCES raas.chunk
);

-- Facts are append-only: no update, delete or truncate ever. A run row may only move STAGING -> VALIDATED/FAILED.
CREATE FUNCTION raas.refuse_change() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN RAISE EXCEPTION 'RaaS staged facts are immutable'; END; $$;
CREATE TRIGGER immutable_chunk BEFORE UPDATE OR DELETE OR TRUNCATE ON raas.chunk FOR EACH STATEMENT EXECUTE FUNCTION raas.refuse_change();
CREATE TRIGGER immutable_account BEFORE UPDATE OR DELETE OR TRUNCATE ON raas.account FOR EACH STATEMENT EXECUTE FUNCTION raas.refuse_change();
CREATE TRIGGER immutable_period BEFORE UPDATE OR DELETE OR TRUNCATE ON raas.period_balance FOR EACH STATEMENT EXECUTE FUNCTION raas.refuse_change();
CREATE FUNCTION raas.run_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 IF TG_OP <> 'UPDATE' THEN RAISE EXCEPTION 'RaaS runs are never deleted'; END IF;
 IF OLD.status <> 'STAGING' THEN RAISE EXCEPTION 'RaaS run % is final (%)', OLD.run_id, OLD.status; END IF;
 IF NEW.run_id <> OLD.run_id OR NEW.raas_sequence <> OLD.raas_sequence OR NEW.source_environment <> OLD.source_environment
  OR NEW.started_at <> OLD.started_at THEN RAISE EXCEPTION 'RaaS run identity is immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER run_guard_row BEFORE UPDATE OR DELETE ON raas.run FOR EACH ROW EXECUTE FUNCTION raas.run_guard();
CREATE TRIGGER run_guard_truncate BEFORE TRUNCATE ON raas.run FOR EACH STATEMENT EXECUTE FUNCTION raas.refuse_change();

-- The source field contract (31 names). Order is not significant; presence and exact JSON types are.
CREATE FUNCTION raas.text_fields() RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
 SELECT ARRAY['LEDGERNAME','INTERNALACCOUNT','ACCOUNTSHORTDESCRIPTION','ACCOUNT','ACCOUNTDESCRIPTION','CHARTNAME',
  'LEDGERACCOUNTSTATUS','SECTION','JOB','ACCOUNTTYPE','NATURALACCOUNTCOMPONENT','JOBDESCRIPTION','DIRECTORATE',
  'DIRECTORATEDESCRIPTION','PROGRAM','PROGRAMDESCRIPTION','SUBPROGRAM','SUBPROGRAMDESCRIPTION','JOBCLASSIFICATION',
  'JOBCLASSIFICATIONDESCRIPTION'] $$;
CREATE FUNCTION raas.number_fields() RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
 SELECT ARRAY['PERIOD','AMOUNT','UNITS','AMOUNT2','UNITS2','CONTRACTCOMMITMENTAMOUNT1','RECEIVEDPURCHASEORDERCOMMITMEN',
  'EXPENSECOMMITMENTAMOUNT1','PURCHASEORDERCOMMITMENTAMOUNT1','PURCHASEREQUISITIONCOMMITMENTA','REVENUECOMMITMENTAMOUNT1'] $$;

CREATE FUNCTION raas.run_open(p_run uuid) RETURNS raas.run
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r raas.run;
BEGIN
 SELECT * INTO r FROM raas.run WHERE run_id = p_run FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Unknown RaaS run'; END IF;
 IF r.status <> 'STAGING' THEN RAISE EXCEPTION 'RaaS run is not open'; END IF;
 RETURN r;
END; $$;

CREATE FUNCTION raas.run_begin(p_run uuid, p_environment text, p_source_label text, p_contract text, p_ledgers text[],
 p_max_chunk_rows integer, p_min_accounts integer, p_min_previous_ratio numeric, p_config jsonb) RETURNS bigint
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE n bigint;
BEGIN
 IF p_environment IS DISTINCT FROM 'TEST' THEN RAISE EXCEPTION 'RaaS ingestion accepts TEST only'; END IF;
 INSERT INTO raas.run(run_id,source_environment,source_label,contract_name,status,expected_ledgers,max_chunk_rows,
  min_accounts,min_previous_ratio,config)
 VALUES (p_run,p_environment,p_source_label,p_contract,'STAGING',p_ledgers,p_max_chunk_rows,p_min_accounts,
  p_min_previous_ratio,coalesce(p_config,'{}'::jsonb)) RETURNING raas_sequence INTO n;
 RETURN n;
END; $$;

-- Stages ONE chunk (an array of source rows). Validates every row, then inserts. Replaying an identical chunk is a no-op;
-- a different chunk with the same number, a gap, a duplicate identity or an inconsistent account attribute raises and the
-- chunk is rolled back as one statement.
CREATE FUNCTION raas.stage_chunk(p_run uuid, p_chunk_no integer, p_rows jsonb) RETURNS integer
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r raas.run; n integer; h text; previous text; last_no integer; bad integer; k text;
BEGIN
 r := raas.run_open(p_run);
 IF jsonb_typeof(p_rows) IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'Chunk must be a JSON array'; END IF;
 n := jsonb_array_length(p_rows);
 IF n < 1 OR n > r.max_chunk_rows THEN RAISE EXCEPTION 'Chunk size outside policy'; END IF;
 h := encode(sha256(convert_to(p_rows::text,'UTF8')),'hex');
 SELECT source_hash INTO previous FROM raas.chunk WHERE run_id=p_run AND chunk_no=p_chunk_no;
 IF FOUND THEN
  IF previous <> h THEN RAISE EXCEPTION 'Chunk replay changed'; END IF;
  RETURN n;
 END IF;
 SELECT coalesce(max(chunk_no),0) INTO last_no FROM raas.chunk WHERE run_id=p_run;
 IF p_chunk_no <> last_no + 1 THEN RAISE EXCEPTION 'Chunk out of sequence'; END IF;

 IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE jsonb_typeof(e.value) <> 'object') THEN RAISE EXCEPTION 'Row is not an object'; END IF;
 SELECT count(*) INTO bad FROM jsonb_array_elements(p_rows) e
  WHERE (SELECT count(*) FROM jsonb_object_keys(e.value)) <> 31;
 IF bad > 0 THEN RAISE EXCEPTION 'Row does not carry exactly the 31 contract fields'; END IF;
 FOREACH k IN ARRAY raas.text_fields() LOOP
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE jsonb_typeof(e.value->k) IS DISTINCT FROM 'string') THEN
   RAISE EXCEPTION 'Field % must be a JSON string in every row', k; END IF;
 END LOOP;
 FOREACH k IN ARRAY raas.number_fields() LOOP
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE jsonb_typeof(e.value->k) IS DISTINCT FROM 'number') THEN
   RAISE EXCEPTION 'Field % must be a JSON number in every row', k; END IF;
 END LOOP;
 IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE (e.value->>'PERIOD')::numeric <> trunc((e.value->>'PERIOD')::numeric)
  OR (e.value->>'PERIOD')::numeric NOT BETWEEN 0 AND 2147483647) THEN RAISE EXCEPTION 'PERIOD must be a non-negative integer'; END IF;
 IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE NOT ((e.value->>'LEDGERNAME') = ANY (r.expected_ledgers))) THEN
  RAISE EXCEPTION 'Unexpected ledger name'; END IF;
 IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_rows) e WHERE btrim(e.value->>'INTERNALACCOUNT') = '') THEN
  RAISE EXCEPTION 'Blank internal account'; END IF;

 CREATE TEMP TABLE raas_chunk_accounts ON COMMIT DROP AS
 SELECT DISTINCT e.value->>'LEDGERNAME' AS ledger_name, e.value->>'INTERNALACCOUNT' AS account_number_internal,
  e.value->>'ACCOUNT' AS account_number_external, e.value->>'ACCOUNTSHORTDESCRIPTION' AS account_short_description,
  e.value->>'ACCOUNTDESCRIPTION' AS account_description, e.value->>'CHARTNAME' AS chart_name,
  e.value->>'LEDGERACCOUNTSTATUS' AS ledger_account_status, e.value->>'SECTION' AS section, e.value->>'JOB' AS job,
  e.value->>'ACCOUNTTYPE' AS account_type, e.value->>'NATURALACCOUNTCOMPONENT' AS natural_account_component,
  e.value->>'JOBDESCRIPTION' AS job_description, e.value->>'DIRECTORATE' AS directorate,
  e.value->>'DIRECTORATEDESCRIPTION' AS directorate_description, e.value->>'PROGRAM' AS program,
  e.value->>'PROGRAMDESCRIPTION' AS program_description, e.value->>'SUBPROGRAM' AS subprogram,
  e.value->>'SUBPROGRAMDESCRIPTION' AS subprogram_description, e.value->>'JOBCLASSIFICATION' AS job_classification,
  e.value->>'JOBCLASSIFICATIONDESCRIPTION' AS job_classification_description,
  (e.value->>'CONTRACTCOMMITMENTAMOUNT1')::numeric AS c1, (e.value->>'RECEIVEDPURCHASEORDERCOMMITMEN')::numeric AS c2,
  (e.value->>'EXPENSECOMMITMENTAMOUNT1')::numeric AS c3, (e.value->>'PURCHASEORDERCOMMITMENTAMOUNT1')::numeric AS c4,
  (e.value->>'PURCHASEREQUISITIONCOMMITMENTA')::numeric AS c5, (e.value->>'REVENUECOMMITMENTAMOUNT1')::numeric AS c6
 FROM jsonb_array_elements(p_rows) e;
 -- DISTINCT over full tuples: a numeric 0.0 vs 0.00 compares equal, so only a genuine value or text difference survives.
 IF (SELECT count(*) FROM raas_chunk_accounts) <> (SELECT count(*) FROM (SELECT DISTINCT ledger_name,account_number_internal FROM raas_chunk_accounts) d) THEN
  RAISE EXCEPTION 'Account attributes differ between rows of one chunk'; END IF;
 IF EXISTS (SELECT 1 FROM raas_chunk_accounts c JOIN raas.account a USING (ledger_name,account_number_internal)
  WHERE a.run_id=p_run AND (a.account_number_external,a.account_short_description,a.account_description,a.chart_name,a.ledger_account_status,
   a.section,a.job,a.account_type,a.natural_account_component,a.job_description,a.directorate,a.directorate_description,a.program,
   a.program_description,a.subprogram,a.subprogram_description,a.job_classification,a.job_classification_description,
   a.contract_commitment_amount1,a.received_purchase_order_commitment,a.expense_commitment_amount1,a.purchase_order_commitment_amount1,
   a.purchase_requisition_commitment,a.revenue_commitment_amount1)
  IS DISTINCT FROM (c.account_number_external,c.account_short_description,c.account_description,c.chart_name,c.ledger_account_status,
   c.section,c.job,c.account_type,c.natural_account_component,c.job_description,c.directorate,c.directorate_description,c.program,
   c.program_description,c.subprogram,c.subprogram_description,c.job_classification,c.job_classification_description,
   c.c1,c.c2,c.c3,c.c4,c.c5,c.c6)) THEN RAISE EXCEPTION 'Account attributes differ across periods'; END IF;

 INSERT INTO raas.chunk(run_id,chunk_no,row_count,source_hash) VALUES (p_run,p_chunk_no,n,h);
 INSERT INTO raas.account
 SELECT p_run,c.ledger_name,c.account_number_internal,c.account_number_external,c.account_short_description,c.account_description,
  c.chart_name,c.ledger_account_status,c.section,c.job,c.account_type,c.natural_account_component,c.job_description,c.directorate,
  c.directorate_description,c.program,c.program_description,c.subprogram,c.subprogram_description,c.job_classification,
  c.job_classification_description,c.c1,c.c2,c.c3,c.c4,c.c5,c.c6 FROM raas_chunk_accounts c
 ON CONFLICT (run_id,ledger_name,account_number_internal) DO NOTHING;
 -- The primary key rejects a duplicate (ledger, account, period) identity within or across chunks. No silent deduplication.
 INSERT INTO raas.period_balance
 SELECT p_run,e.value->>'LEDGERNAME',e.value->>'INTERNALACCOUNT',(e.value->>'PERIOD')::numeric::integer,p_chunk_no,
  (e.value->>'AMOUNT')::numeric,(e.value->>'UNITS')::numeric,(e.value->>'AMOUNT2')::numeric,(e.value->>'UNITS2')::numeric
 FROM jsonb_array_elements(p_rows) e;
 DROP TABLE raas_chunk_accounts;
 RETURN n;
END; $$;

-- Seals a run. All checks are technical. Raises (and leaves the run STAGING for run_fail) if any structural check fails.
CREATE FUNCTION raas.run_complete(p_run uuid, p_declared_total bigint, p_source_key text, p_messages jsonb,
 p_wire_bytes bigint, p_decoded_bytes bigint, p_content_encoding text, p_extraction_ms bigint, p_metrics jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r raas.run; rows_n bigint; chunk_rows bigint; chunk_n integer; max_no integer; accounts_n bigint; l text; previous bigint;
 v jsonb; per_ledger jsonb := '{}'::jsonb;
BEGIN
 SELECT * INTO r FROM raas.run WHERE run_id=p_run;
 IF FOUND AND r.status = 'VALIDATED' THEN RETURN r.validation; END IF;   -- replay of a sealed run
 r := raas.run_open(p_run);
 IF p_declared_total IS NULL OR p_declared_total < 0 THEN RAISE EXCEPTION 'Declared total record count is required'; END IF;
 IF coalesce(p_messages,'[]'::jsonb) <> '[]'::jsonb THEN RAISE EXCEPTION 'Source envelope carries messages'; END IF;
 SELECT count(*) INTO rows_n FROM raas.period_balance WHERE run_id=p_run;
 SELECT coalesce(sum(row_count),0), count(*), coalesce(max(chunk_no),0) INTO chunk_rows, chunk_n, max_no FROM raas.chunk WHERE run_id=p_run;
 IF chunk_n <> max_no THEN RAISE EXCEPTION 'Chunk sequence has a gap'; END IF;
 IF chunk_rows <> rows_n THEN RAISE EXCEPTION 'Chunk row counts do not match staged rows'; END IF;
 IF rows_n <> p_declared_total THEN RAISE EXCEPTION 'Staged rows do not equal the declared total'; END IF;
 IF rows_n = 0 THEN RAISE EXCEPTION 'No rows staged'; END IF;
 SELECT count(*) INTO accounts_n FROM raas.account WHERE run_id=p_run;
 IF accounts_n < r.min_accounts THEN RAISE EXCEPTION 'Account count below technical floor'; END IF;
 FOREACH l IN ARRAY r.expected_ledgers LOOP
  IF NOT EXISTS (SELECT 1 FROM raas.account WHERE run_id=p_run AND ledger_name=l) THEN RAISE EXCEPTION 'Expected ledger has no rows'; END IF;
  SELECT count(*) INTO previous FROM raas.account a JOIN raas.run p ON p.run_id=a.run_id
   WHERE p.status='VALIDATED' AND p.raas_sequence=(SELECT max(raas_sequence) FROM raas.run WHERE status='VALIDATED') AND a.ledger_name=l;
  IF previous > 0 AND (SELECT count(*) FROM raas.account WHERE run_id=p_run AND ledger_name=l) < previous * r.min_previous_ratio THEN
   RAISE EXCEPTION 'Account count decreased beyond technical policy'; END IF;
  per_ledger := per_ledger || jsonb_build_object(l, jsonb_build_object(
   'accounts',(SELECT count(*) FROM raas.account WHERE run_id=p_run AND ledger_name=l),
   'activeAccounts',(SELECT count(*) FROM raas.account WHERE run_id=p_run AND ledger_name=l AND ledger_account_status='A'),
   'inactiveAccounts',(SELECT count(*) FROM raas.account WHERE run_id=p_run AND ledger_name=l AND ledger_account_status='I'),
   'periodRows',(SELECT count(*) FROM raas.period_balance WHERE run_id=p_run AND ledger_name=l),
   'previousValidatedAccounts',previous));
 END LOOP;
 -- Account without any period row cannot exist (accounts are created by rows), so no per-account receipt is needed.
 v := jsonb_build_object('runId',p_run,'sourceEnvironment',r.source_environment,'contract',r.contract_name,
  'declaredTotal',p_declared_total,'stagedRows',rows_n,'accounts',accounts_n,'chunks',chunk_n,'ledgers',per_ledger,
  'distinctPeriods',(SELECT count(DISTINCT source_period) FROM raas.period_balance WHERE run_id=p_run),
  'observations',jsonb_build_object(
    -- Informational only (not failures): the established JOB = component 2 of ACCOUNT mapping, status vocabulary, commitments.
    'jobNotEqualAccountComponent2',(SELECT count(*) FROM raas.account WHERE run_id=p_run AND chart_name='JOBCHRT2'
      AND job IS DISTINCT FROM split_part(account_number_external,'-',2)),
    'statusValues',(SELECT coalesce(jsonb_agg(DISTINCT ledger_account_status),'[]'::jsonb) FROM raas.account WHERE run_id=p_run),
    'accountsWithNonZeroCommitment',(SELECT count(*) FROM raas.account WHERE run_id=p_run AND
      (contract_commitment_amount1,received_purchase_order_commitment,expense_commitment_amount1,purchase_order_commitment_amount1,
       purchase_requisition_commitment,revenue_commitment_amount1) IS DISTINCT FROM (0::numeric,0::numeric,0::numeric,0::numeric,0::numeric,0::numeric))),
  'commitmentTotal','NOT_AVAILABLE: the three Total/Travel commitment fields are excluded at source; FIN-09 stays unresolved',
  'published',false,'promotionStatus','NOT_PROMOTED');
 UPDATE raas.run SET status='VALIDATED',finished_at=clock_timestamp(),declared_total_records=p_declared_total,source_key=p_source_key,
  wire_bytes=p_wire_bytes,decoded_bytes=p_decoded_bytes,content_encoding=p_content_encoding,extraction_ms=p_extraction_ms,
  metrics=p_metrics,validation=v WHERE run_id=p_run;
 RETURN v;
END; $$;

CREATE FUNCTION raas.run_fail(p_run uuid, p_code text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 PERFORM 1 FROM raas.run WHERE run_id=p_run AND status='STAGING' FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE raas.run SET status='FAILED',finished_at=clock_timestamp(),
  error_code=CASE WHEN p_code ~ '^[A-Z][A-Z0-9_]*:[A-Z][A-Z0-9_]*$' THEN p_code ELSE 'RAAS:FAILURE' END WHERE run_id=p_run;
 RETURN true;
END; $$;

-- READ-ONLY technical comparison of a VALIDATED RaaS run with a PUBLISHED generation (finance.ledger_generation run_id).
-- Returns aggregate counts only (no account numbers or amounts). Same checks as tools/raas_reconcile.py for the subset the
-- database can evaluate. Not Finance sign-off; changes nothing.
CREATE FUNCTION raas.compare_with_snapshot(p_run uuid, p_snapshot_run uuid) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r raas.run; out jsonb;
BEGIN
 SELECT * INTO r FROM raas.run WHERE run_id=p_run AND status='VALIDATED';
 IF NOT FOUND THEN RAISE EXCEPTION 'RaaS run is not validated'; END IF;
 IF NOT EXISTS (SELECT 1 FROM finance.ledger_generation WHERE run_id=p_snapshot_run AND source_environment='TEST') THEN
  RAISE EXCEPTION 'Snapshot is not a published TEST generation'; END IF;
 WITH n AS (
  SELECT x.*, y.balance, y.debit, y.credit, y.balance2, y.debit2, y.credit2, y.units1, y.units2 AS snap_units2,
   sum(x.amount) OVER w AS run_sum, sum(x.amount2) OVER w AS run_sum2
  FROM (SELECT * FROM raas.period_balance WHERE run_id=p_run) x
  FULL JOIN (SELECT * FROM finance.ledger_snapshot_balance WHERE run_id=p_snapshot_run) y
   ON y.ledger_name=x.ledger_name AND y.account_number_internal=x.account_number_internal AND y.source_period=x.source_period
  WINDOW w AS (PARTITION BY x.ledger_name,x.account_number_internal ORDER BY x.source_period)
 )
 SELECT jsonb_build_object(
  'raasRows',count(*) FILTER (WHERE run_id IS NOT NULL),
  'snapshotRows',count(*) FILTER (WHERE balance IS NOT NULL),
  'matchedIdentities',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL),
  'missingFromRaas',count(*) FILTER (WHERE run_id IS NULL AND balance IS NOT NULL),
  'unexpectedInRaas',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NULL),
  'amountEqualsDebitMinusCredit',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND amount=debit-credit),
  'amount2EqualsDebit2MinusCredit2',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND amount2=debit2-credit2),
  'runningSumEqualsBalance',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND run_sum=balance),
  'runningSum2EqualsBalance2',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND run_sum2=balance2),
  'unitsEqualUnits1',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND units=units1),
  'units2EqualUnits2',count(*) FILTER (WHERE run_id IS NOT NULL AND balance IS NOT NULL AND units2=snap_units2))
 INTO out FROM n;
 out := out || (SELECT jsonb_build_object(
  'accountsRaas',(SELECT count(*) FROM raas.account WHERE run_id=p_run),
  'accountsSnapshot',(SELECT count(*) FROM finance.ledger_snapshot_account WHERE run_id=p_snapshot_run),
  'accountExternalEqual',count(*) FILTER (WHERE a.account_number_external=s.account_number_external),
  'chartEqual',count(*) FILTER (WHERE a.chart_name=s.chart_name),
  'statusEqual',count(*) FILTER (WHERE a.ledger_account_status=s.status),
  'jobEqualsCandidate',count(*) FILTER (WHERE a.job=s.job_number_candidate),
  'jobDescriptionDifferent',count(*) FILTER (WHERE s.job_context IS NOT NULL AND a.job_description IS DISTINCT FROM s.job_context->>'description'),
  'classificationCodeDifferent',count(*) FILTER (WHERE s.job_context IS NOT NULL AND a.job_classification IS DISTINCT FROM s.job_context->>'classification_code'),
  'classificationDescriptionDifferent',count(*) FILTER (WHERE s.job_context IS NOT NULL AND a.job_classification_description IS DISTINCT FROM s.job_context->>'classification_description'))
  FROM raas.account a JOIN finance.ledger_snapshot_account s ON s.run_id=p_snapshot_run AND s.ledger_name=a.ledger_name
   AND s.account_number_internal=a.account_number_internal WHERE a.run_id=p_run);
 RETURN out || jsonb_build_object('raasRun',p_run,'snapshotRun',p_snapshot_run,
  'note','Technical comparison only. Description differences are reported as counts (FIN-10/FIN-11); no snapshot was changed.');
END; $$;

-- DERIVED running balance (ordered by PERIOD). Evidence supports PERIOD order = snapshot sequence order on TEST (one run);
-- the stored facts stay as supplied. For inspection by the owner/DBA only: not granted to any reporting role.
CREATE VIEW raas.v_validated_period_derived AS
 SELECT p.run_id,p.ledger_name,p.account_number_internal,p.source_period,p.amount,p.units,p.amount2,p.units2,
  sum(p.amount) OVER w AS derived_running_balance, sum(p.amount2) OVER w AS derived_running_balance2
 FROM raas.period_balance p JOIN raas.run r USING (run_id) WHERE r.status='VALIDATED'
 WINDOW w AS (PARTITION BY p.run_id,p.ledger_name,p.account_number_internal ORDER BY p.source_period);

REVOKE ALL ON SCHEMA raas FROM PUBLIC;
REVOKE ALL ON raas.run, raas.chunk, raas.account, raas.period_balance, raas.v_validated_period_derived FROM PUBLIC;
DO $$ DECLARE f record; BEGIN
 FOR f IN SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='raas' LOOP
  EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC',f.signature);
 END LOOP;
END; $$;
COMMIT;
