-- PostgreSQL 14+ | run with a dedicated database owner in an approved environment.
-- The canonical reporting model is distinct from per-run staging and operational audit.
BEGIN;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS stage;
CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE ops.sync_run (
    run_id uuid PRIMARY KEY,
    domain text NOT NULL CHECK (domain IN ('CLASSIFICATION','JOB')),
    status text NOT NULL CHECK (status IN ('RUNNING','SUCCEEDED','FAILED','PARTIAL')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    source_contract text NOT NULL DEFAULT 'T1STANDARD OpenAPI export 2026-10-29',
    records_published integer,
    error_code text,
    CONSTRAINT finished_if_done CHECK ((status = 'RUNNING') = (finished_at IS NULL))
);
CREATE INDEX sync_run_by_domain ON ops.sync_run (domain, started_at DESC);

CREATE TABLE ops.sync_attempt (
    attempt_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    endpoint text NOT NULL,
    scope text NOT NULL,
    requested_size integer NOT NULL CHECK (requested_size >= 0),
    received_size integer NOT NULL CHECK (received_size >= 0),
    outcome text NOT NULL CHECK (outcome IN ('OK','RETRY_SPLIT')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX sync_attempt_by_run ON ops.sync_attempt (run_id, attempt_id);

CREATE TABLE ops.sync_policy (
    domain text PRIMARY KEY CHECK (domain IN ('CLASSIFICATION','JOB')),
    min_records integer NOT NULL CHECK (min_records >= 1),
    min_previous_ratio numeric(4,2) NOT NULL CHECK (min_previous_ratio BETWEEN 0 AND 1)
);
INSERT INTO ops.sync_policy (domain, min_records, min_previous_ratio) VALUES
    ('CLASSIFICATION',150,0.80),
    ('JOB',25,0.80)
ON CONFLICT (domain) DO NOTHING;

CREATE TABLE stage.classification (
    run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    selection_type text NOT NULL,
    selection_code text NOT NULL,
    status text NOT NULL CHECK (status IN ('A','I')),
    description text NOT NULL,
    full_description text NOT NULL,
    PRIMARY KEY (run_id, selection_type, selection_code),
    CONSTRAINT code_not_blank CHECK (length(trim(selection_code)) > 0)
);

CREATE TABLE stage.job_candidate (
    run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    chart_name text NOT NULL,
    job_number text NOT NULL,
    account_pattern text NOT NULL,
    status_hint text NOT NULL CHECK (status_hint IN ('A','I')),
    PRIMARY KEY (run_id, chart_name, job_number),
    CONSTRAINT job_number_shape CHECK (job_number ~ '^[0-9]{5}$'),
    CONSTRAINT job_pattern_shape CHECK (account_pattern = '**-' || job_number || '-****-***')
);

CREATE TABLE stage.job_master (
    run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    chart_name text NOT NULL,
    job_number text NOT NULL,
    account_pattern text NOT NULL,
    description text NOT NULL,
    short_description text NOT NULL,
    status text NOT NULL CHECK (status IN ('A','I')),
    classification_code text NOT NULL,
    selection_code2 text NOT NULL,
    selection_code3 text NOT NULL,
    PRIMARY KEY (run_id, chart_name, job_number),
    CONSTRAINT job_number_shape CHECK (job_number ~ '^[0-9]{5}$'),
    CONSTRAINT job_pattern_shape CHECK (account_pattern = '**-' || job_number || '-****-***'),
    CONSTRAINT description_not_blank CHECK (length(trim(description)) > 0)
);

CREATE TABLE finance.classification (
    selection_type text NOT NULL,
    selection_code text NOT NULL,
    description text NOT NULL,
    full_description text NOT NULL,
    status text NOT NULL CHECK (status IN ('A','I')),
    first_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    row_hash text NOT NULL,
    PRIMARY KEY (selection_type, selection_code)
);

CREATE TABLE finance.job_master (
    chart_name text NOT NULL,
    job_number text NOT NULL,
    account_pattern text NOT NULL,
    description text NOT NULL,
    short_description text NOT NULL,
    status text NOT NULL CHECK (status IN ('A','I')),
    classification_code text NOT NULL,
    selection_code2 text NOT NULL,
    selection_code3 text NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_run_id uuid NOT NULL REFERENCES ops.sync_run(run_id),
    row_hash text NOT NULL,
    PRIMARY KEY (chart_name, job_number)
);
CREATE INDEX jobs_by_classification ON finance.job_master (classification_code, status);

-- Atomic publication: no rows are visible in reporting views until the entire
-- classification or job run has been collected and validated.
CREATE OR REPLACE FUNCTION finance.publish_classifications(p_run uuid)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    v_count integer;
    v_active integer;
    v_previous integer;
    v_policy ops.sync_policy%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('finance.publish.CLASSIFICATION'));
    IF NOT EXISTS (SELECT 1 FROM ops.sync_run WHERE run_id=p_run AND domain='CLASSIFICATION' AND status='RUNNING') THEN
        RAISE EXCEPTION 'Invalid or inactive classification run %', p_run;
    END IF;
    SELECT * INTO STRICT v_policy FROM ops.sync_policy WHERE domain='CLASSIFICATION';
    SELECT count(*), count(*) FILTER (WHERE status='A') INTO v_count, v_active
      FROM stage.classification WHERE run_id=p_run AND selection_type='JBCLASS';
    SELECT records_published INTO v_previous FROM ops.sync_run
      WHERE domain='CLASSIFICATION' AND status='SUCCEEDED'
      ORDER BY finished_at DESC LIMIT 1;
    IF v_active < v_policy.min_records OR (v_previous IS NOT NULL AND v_count < v_previous * v_policy.min_previous_ratio) THEN
        RAISE EXCEPTION 'JBCLASS classification count below quality threshold: active %, total %', v_active, v_count;
    END IF;
    INSERT INTO finance.classification AS target
       (selection_type, selection_code, description, full_description, status,
        last_run_id, row_hash)
    SELECT selection_type, selection_code, description, full_description, status,
           p_run, md5(row(selection_type,selection_code,description,full_description,status)::text)
    FROM stage.classification WHERE run_id=p_run AND selection_type='JBCLASS'
    ON CONFLICT (selection_type,selection_code) DO UPDATE SET
        description=EXCLUDED.description, full_description=EXCLUDED.full_description,
        status=EXCLUDED.status, row_hash=EXCLUDED.row_hash,
        last_run_id=EXCLUDED.last_run_id, last_seen_at=clock_timestamp();
    UPDATE ops.sync_run SET status='SUCCEEDED', records_published=v_count, finished_at=clock_timestamp()
      WHERE run_id=p_run;
    RETURN v_count;
END; $$;

CREATE OR REPLACE FUNCTION finance.publish_jobs(p_run uuid)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    v_count integer;
    v_missing integer;
    v_previous integer;
    v_policy ops.sync_policy%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('finance.publish.JOB'));
    IF NOT EXISTS (SELECT 1 FROM ops.sync_run WHERE run_id=p_run AND domain='JOB' AND status='RUNNING') THEN
        RAISE EXCEPTION 'Invalid or inactive job run %', p_run;
    END IF;
    SELECT * INTO STRICT v_policy FROM ops.sync_policy WHERE domain='JOB';
    IF NOT EXISTS (SELECT 1 FROM ops.sync_run WHERE domain='CLASSIFICATION' AND status='SUCCEEDED') THEN
        RAISE EXCEPTION 'Sync classifications before publishing jobs';
    END IF;
    SELECT count(*) INTO v_count FROM stage.job_candidate WHERE run_id=p_run;
    SELECT count(*) INTO v_missing FROM stage.job_candidate AS c
    WHERE c.run_id=p_run AND NOT EXISTS (
      SELECT 1 FROM stage.job_master AS m WHERE m.run_id=c.run_id
       AND m.chart_name=c.chart_name AND m.job_number=c.job_number);
    SELECT records_published INTO v_previous FROM ops.sync_run
      WHERE domain='JOB' AND status='SUCCEEDED' ORDER BY finished_at DESC LIMIT 1;
    IF v_missing <> 0 OR v_count < v_policy.min_records
       OR (v_previous IS NOT NULL AND v_count < v_previous * v_policy.min_previous_ratio) THEN
        RAISE EXCEPTION 'Job publication rejected: candidates %, missing %, prior %', v_count, v_missing, v_previous;
    END IF;
    INSERT INTO finance.job_master AS target
       (chart_name,job_number,account_pattern,description,short_description,status,
        classification_code,selection_code2,selection_code3,last_run_id,row_hash)
    SELECT chart_name,job_number,account_pattern,description,short_description,status,
           classification_code,selection_code2,selection_code3,p_run,
           md5(row(chart_name,job_number,account_pattern,description,short_description,
                   status,classification_code,selection_code2,selection_code3)::text)
    FROM stage.job_master WHERE run_id=p_run
    ON CONFLICT (chart_name,job_number) DO UPDATE SET
        account_pattern=EXCLUDED.account_pattern, description=EXCLUDED.description,
        short_description=EXCLUDED.short_description, status=EXCLUDED.status,
        classification_code=EXCLUDED.classification_code,
        selection_code2=EXCLUDED.selection_code2, selection_code3=EXCLUDED.selection_code3,
        row_hash=EXCLUDED.row_hash, last_run_id=EXCLUDED.last_run_id,
        last_seen_at=clock_timestamp();
    UPDATE ops.sync_run SET status='SUCCEEDED',records_published=v_count,finished_at=clock_timestamp()
      WHERE run_id=p_run;
    RETURN v_count;
END; $$;

CREATE VIEW finance.v_job_classification AS
SELECT selection_code AS classification_code, description AS classification_description,
       full_description, status AS classification_status, last_seen_at
FROM finance.classification WHERE selection_type='JBCLASS';

CREATE VIEW finance.v_job AS
SELECT j.chart_name, j.job_number, j.description AS job_description,
       j.short_description, j.status AS job_status, j.classification_code,
       c.classification_description, c.classification_status,
       j.selection_code2, j.selection_code3,
       j.last_seen_at AS job_last_seen_at,
       j.last_run_id
FROM finance.job_master AS j
LEFT JOIN finance.v_job_classification AS c
  ON j.classification_code=c.classification_code;

-- Show data quality issues, but do not invent classifications for unrecognised codes.
CREATE VIEW finance.v_job_quality AS
SELECT j.chart_name, j.job_number, j.classification_code, j.status AS status,
       CASE WHEN j.classification_code = '' THEN 'MISSING_CLASSIFICATION'
            WHEN c.selection_code IS NULL THEN 'UNKNOWN_CLASSIFICATION'
            WHEN c.status = 'I' THEN 'INACTIVE_CLASSIFICATION'
            ELSE 'OK' END AS classification_quality
FROM finance.job_master j
LEFT JOIN finance.classification c
  ON c.selection_type='JBCLASS' AND c.selection_code=j.classification_code;

-- Restrict function execution. Give the writer role explicit EXECUTE grants after migration.
REVOKE ALL ON FUNCTION finance.publish_classifications(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION finance.publish_jobs(uuid) FROM PUBLIC;
COMMIT;
