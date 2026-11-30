-- TechnologyOne Distributed Processor (DP) monitoring, TEST only. FORWARD-ONLY. Run ONCE as the PostgreSQL administrator (postgres) on
-- finance_reporting:   psql -v ON_ERROR_STOP=1 --single-transaction -f V005__dp_monitoring.sql
-- ISOLATION: creates ONLY schema dp_monitoring and two roles. No existing schema, table, view, function or grant is altered; nothing
-- is granted to finance_reader/finance_writer. Power BI (powerbi_finance) gets SELECT on the five dp_monitoring.v_* views only.
-- No passwords here: set the writer password separately (see docs/dp-monitoring-deployment.md).
-- Numbering: follows V004 (raas). Fails (and rolls back) if powerbi_finance is missing or dp_monitoring already exists.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'powerbi_finance') THEN RAISE EXCEPTION 'powerbi_finance role not found'; END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'dp_monitoring') THEN RAISE EXCEPTION 'schema dp_monitoring already exists (forward-only migration)'; END IF;
  IF current_database() <> 'finance_reporting' THEN RAISE EXCEPTION 'wrong database %', current_database(); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dp_monitoring_owner') THEN CREATE ROLE dp_monitoring_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dp_monitoring_writer') THEN CREATE ROLE dp_monitoring_writer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 5; END IF;
END $$;

CREATE SCHEMA dp_monitoring AUTHORIZATION dp_monitoring_owner;
REVOKE ALL ON SCHEMA dp_monitoring FROM PUBLIC;
SET LOCAL ROLE dp_monitoring_owner;

-- One row per imported file. (snapshot_kind, source_file_sha256) is UNIQUE: re-importing identical bytes is rejected (idempotent).
CREATE TABLE dp_monitoring.import_batch (
 batch_id uuid PRIMARY KEY,
 batch_seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL,       -- database-issued ordering; "latest" = highest batch_seq per kind
 snapshot_kind text NOT NULL CHECK (snapshot_kind IN ('FINISHED','OUTSTANDING')),
 source_environment text NOT NULL CHECK (source_environment = 'TEST'),
 source_file_name text NOT NULL,
 source_file_sha256 text NOT NULL CHECK (source_file_sha256 ~ '^[0-9a-f]{64}$'),
 source_file_bytes bigint NOT NULL,
 source_title text,                                                    -- worksheet rows 1-2 (report title, query parameters)
 source_row_count integer NOT NULL CHECK (source_row_count >= 0),
 loaded_row_count integer NOT NULL CHECK (loaded_row_count = source_row_count),
 imported_at timestamptz NOT NULL DEFAULT now(),
 source_time_zone text NOT NULL DEFAULT 'Australia/Perth',            -- ASSUMED zone of TechnologyOne date/time integers; timestamps are local, not UTC
 snapshot_reference_time timestamp NOT NULL,                           -- local time the snapshot is taken to describe
 snapshot_reference_basis text NOT NULL CHECK (snapshot_reference_basis IN ('INFERRED_MAX_OBSERVED_ACTIVITY_TIME','SUPPLIED_BY_OPERATOR')),
 ingest_tool_version text NOT NULL,
 UNIQUE (snapshot_kind, source_file_sha256)
);

-- Raw source values are kept verbatim as text (NULL = empty cell; '' and ' ' preserved). Normalised columns are derived by the loader.
CREATE TABLE dp_monitoring.job_snapshot (
 batch_id uuid NOT NULL REFERENCES dp_monitoring.import_batch(batch_id),
 source_row_number integer NOT NULL,
 src_jobnbr text,
 src_jobdescr text,
 src_jobtype text,
 src_jobstatus text,
 src_procobjectname text,
 src_procmethodname text,
 src_assignind text,
 src_assigntotype text,
 src_assigntoname text,
 src_prioritylevel text,
 src_holdind text,
 src_delaystartind text,
 src_delaystartdate text,
 src_delaystarttime text,
 src_cancelind text,
 src_canceldate text,
 src_canceltime text,
 src_recurind text,
 src_recurfreqtype text,
 src_recurfrequnits text,
 src_recurendind text,
 src_recurenddate text,
 src_recurendcount text,
 src_runcount text,
 src_startdate text,
 src_starttime text,
 src_enddate text,
 src_endtime text,
 src_procbysrvname text,
 src_procbydpid text,
 src_lastlognbr text,
 src_lastpingdate text,
 src_lastpingtime text,
 src_crdatei1 text,
 src_crtimei1 text,
 src_lastmoddatei text,
 src_lastmodtimei text,
 src_processtype text,
 src_parentjobnbr text,
 src_dpjobrid text,
 src_funcname text,
 src_ignrschddly text,
 src_delayconfirmed text,
 src_cloudinstanceid text,
 src_md5row text,
 job_nbr bigint NOT NULL,
 job_status_code text,                -- btrim(JOBSTATUS); unknown codes preserved, never remapped
 dp_job_rid bigint,                   -- NOT unique (negative values repeat); not a key
 parent_job_nbr bigint,
 run_count integer,
 created_ts timestamp, last_mod_ts timestamp, last_ping_ts timestamp, delay_start_ts timestamp, cancel_ts timestamp,
 start_ts timestamp, end_ts timestamp, recur_end_ts timestamp,
 time_quality_flags text[] NOT NULL DEFAULT '{}',   -- e.g. START_DATE_MISSING, ENDTIME_INVALID, END_BEFORE_START
 execution_duration_seconds numeric,                -- end_ts - start_ts, only when both are valid and end >= start
 scheduled_start_basis text CHECK (scheduled_start_basis IN ('DELAY_START','CREATED')),
 scheduled_start_delay_seconds numeric,             -- start_ts - delay_start_ts (else created_ts); may be negative; NULL if not started
 PRIMARY KEY (batch_id, job_nbr),                   -- JOB_NBR: candidate execution key within a source file
 UNIQUE (batch_id, source_row_number)
);
CREATE INDEX job_snapshot_status_idx ON dp_monitoring.job_snapshot (batch_id, job_status_code);

-- Known/observed status codes. Unknown codes are NOT rejected: views show them as UNMAPPED with the raw code.
CREATE TABLE dp_monitoring.status_code_map (
 status_code text PRIMARY KEY, status_label text NOT NULL, status_group text NOT NULL CHECK (status_group IN ('FINISHED','OUTSTANDING')), note text
);
INSERT INTO dp_monitoring.status_code_map VALUES
 ('C','COMPLETED','FINISHED','Observed; completed'),
 ('F','FAILED','FINISHED','Observed; failed'),
 ('CA','CANCELLED_CA','FINISHED','Observed once; semantics unconfirmed, kept separate from C/F'),
 ('I','OUTSTANDING_I','OUTSTANDING','Observed outstanding; exact meaning unconfirmed'),
 ('S','OUTSTANDING_S','OUTSTANDING','Observed outstanding (submitted); NOT necessarily queued');

-- Immutability: batches and snapshot rows can be inserted but never updated or deleted (owner must disable the trigger deliberately).
CREATE FUNCTION dp_monitoring.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN RAISE EXCEPTION 'dp_monitoring.% is immutable (% refused)', TG_TABLE_NAME, TG_OP; END $f$;
CREATE TRIGGER import_batch_immutable BEFORE UPDATE OR DELETE ON dp_monitoring.import_batch FOR EACH ROW EXECUTE FUNCTION dp_monitoring.refuse_change();
CREATE TRIGGER job_snapshot_immutable BEFORE UPDATE OR DELETE ON dp_monitoring.job_snapshot FOR EACH ROW EXECUTE FUNCTION dp_monitoring.refuse_change();
REVOKE ALL ON FUNCTION dp_monitoring.refuse_change() FROM PUBLIC;

-- Internal helper views (NOT granted to Power BI). Latest batch per kind only, so repeated/older imports never double count.
CREATE VIEW dp_monitoring.latest_batch AS
 SELECT DISTINCT ON (snapshot_kind) * FROM dp_monitoring.import_batch ORDER BY snapshot_kind, batch_seq DESC;

CREATE VIEW dp_monitoring.current_job AS
 SELECT b.snapshot_kind, b.source_environment, 'TEST DATA'::text AS data_label, b.batch_id, b.batch_seq, b.imported_at,
        b.snapshot_reference_time, b.snapshot_reference_basis, b.source_time_zone,
        j.job_nbr, j.dp_job_rid, j.parent_job_nbr, j.run_count,
        j.job_status_code, COALESCE(m.status_label, 'UNMAPPED') AS status_label, COALESCE(m.status_group, 'UNMAPPED') AS status_group,
        j.src_jobdescr AS job_description, j.src_jobtype AS job_type_raw, upper(btrim(j.src_jobtype)) AS job_type,
        btrim(j.src_assigntotype) AS assign_to_type, btrim(j.src_assigntoname) AS queue_name,
        NULLIF(btrim(j.src_procbysrvname), '') AS server_name, NULLIF(btrim(j.src_procbydpid), '') AS processed_by_dp_id,
        NULLIF(btrim(j.src_prioritylevel), '') AS priority_level, NULLIF(btrim(j.src_holdind), '') AS hold_ind,
        NULLIF(btrim(j.src_cancelind), '') AS cancel_ind, NULLIF(btrim(j.src_delaystartind), '') AS delay_start_ind,
        NULLIF(btrim(j.src_procobjectname), '') AS proc_object_name, NULLIF(btrim(j.src_procmethodname), '') AS proc_method_name,
        j.created_ts, j.delay_start_ts, j.start_ts, j.end_ts, j.last_mod_ts, j.last_ping_ts,
        j.execution_duration_seconds, j.scheduled_start_basis, j.scheduled_start_delay_seconds, j.time_quality_flags
 FROM dp_monitoring.latest_batch b
 JOIN dp_monitoring.job_snapshot j USING (batch_id)
 LEFT JOIN dp_monitoring.status_code_map m ON m.status_code = j.job_status_code;

-- Freshness columns on every reporting view: data_label, source_environment, imported_at, snapshot_reference_time/basis (+ snapshot_age_minutes).
CREATE VIEW dp_monitoring.v_summary AS
 SELECT snapshot_kind, data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis,
        round(extract(epoch FROM ((now() AT TIME ZONE source_time_zone) - snapshot_reference_time)) / 60.0, 1) AS snapshot_age_minutes,
        count(*) AS job_count,
        count(*) FILTER (WHERE job_status_code = 'C') AS completed_count,
        count(*) FILTER (WHERE job_status_code = 'F') AS failed_count,
        count(*) FILTER (WHERE job_status_code = 'CA') AS cancelled_ca_count,
        count(*) FILTER (WHERE status_group = 'UNMAPPED') AS unmapped_status_count,
        count(*) FILTER (WHERE job_status_code = 'I') AS outstanding_i_count,
        count(*) FILTER (WHERE job_status_code = 'S') AS outstanding_s_count,
        count(*) FILTER (WHERE status_group = 'OUTSTANDING' AND delay_start_ts > snapshot_reference_time) AS future_scheduled_count,
        count(*) FILTER (WHERE status_group = 'OUTSTANDING' AND start_ts IS NULL AND delay_start_ts <= snapshot_reference_time) AS overdue_submitted_count,
        round(100.0 * count(*) FILTER (WHERE job_status_code = 'F') / NULLIF(count(*) FILTER (WHERE job_status_code IN ('C','F')), 0), 2) AS failure_rate_pct,
        round(avg(execution_duration_seconds), 1) AS avg_duration_seconds,
        round((percentile_cont(0.95) WITHIN GROUP (ORDER BY execution_duration_seconds))::numeric, 1) AS p95_duration_seconds,
        round(avg(scheduled_start_delay_seconds), 1) AS avg_start_delay_seconds,
        count(*) FILTER (WHERE server_name IS NULL) AS server_unassigned_count,
        min(created_ts) AS first_created_ts, max(created_ts) AS last_created_ts
 FROM dp_monitoring.current_job
 GROUP BY snapshot_kind, data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis, source_time_zone;

CREATE VIEW dp_monitoring.v_hourly_throughput AS   -- finished jobs, by hour of completion (end_ts)
 SELECT data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis,
        date_trunc('hour', end_ts) AS hour_start, count(*) AS job_count,
        count(*) FILTER (WHERE job_status_code = 'C') AS completed_count,
        count(*) FILTER (WHERE job_status_code = 'F') AS failed_count,
        count(*) FILTER (WHERE job_status_code NOT IN ('C','F')) AS other_status_count,
        round(avg(execution_duration_seconds), 1) AS avg_duration_seconds,
        round(avg(scheduled_start_delay_seconds), 1) AS avg_start_delay_seconds
 FROM dp_monitoring.current_job
 WHERE snapshot_kind = 'FINISHED' AND end_ts IS NOT NULL
 GROUP BY data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis, date_trunc('hour', end_ts);

CREATE VIEW dp_monitoring.v_queue_performance AS   -- per snapshot kind / queue / job type; server assignment is frequently unpopulated
 SELECT snapshot_kind, data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis,
        assign_to_type, queue_name, job_type, count(*) AS job_count,
        count(*) FILTER (WHERE job_status_code = 'C') AS completed_count,
        count(*) FILTER (WHERE job_status_code = 'F') AS failed_count,
        count(*) FILTER (WHERE status_group = 'OUTSTANDING') AS outstanding_count,
        count(*) FILTER (WHERE server_name IS NULL) AS server_unassigned_count,
        round(avg(execution_duration_seconds), 1) AS avg_duration_seconds,
        round((percentile_cont(0.95) WITHIN GROUP (ORDER BY execution_duration_seconds))::numeric, 1) AS p95_duration_seconds,
        round(avg(scheduled_start_delay_seconds), 1) AS avg_start_delay_seconds,
        max(scheduled_start_delay_seconds) AS max_start_delay_seconds
 FROM dp_monitoring.current_job
 GROUP BY snapshot_kind, data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis, assign_to_type, queue_name, job_type;

CREATE VIEW dp_monitoring.v_job_failures AS        -- F rows, plus CA kept separate via failure_category
 SELECT data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis,
        CASE job_status_code WHEN 'F' THEN 'FAILED' ELSE 'CANCELLED_CA' END AS failure_category,
        job_nbr, job_status_code, job_description, job_type, queue_name, server_name, priority_level, run_count,
        created_ts, delay_start_ts, start_ts, end_ts, execution_duration_seconds, scheduled_start_delay_seconds, time_quality_flags
 FROM dp_monitoring.current_job
 WHERE snapshot_kind = 'FINISHED' AND job_status_code IN ('F','CA');

CREATE VIEW dp_monitoring.v_active_jobs AS         -- outstanding snapshot; schedule_state is relative to snapshot_reference_time
 SELECT data_label, source_environment, batch_id, imported_at, snapshot_reference_time, snapshot_reference_basis,
        round(extract(epoch FROM ((now() AT TIME ZONE source_time_zone) - snapshot_reference_time)) / 60.0, 1) AS snapshot_age_minutes,
        job_nbr, job_status_code, status_label, job_description, job_type, queue_name, server_name, priority_level, hold_ind,
        created_ts, delay_start_ts, start_ts,
        CASE WHEN delay_start_ts > snapshot_reference_time THEN 'FUTURE_SCHEDULED'
             WHEN start_ts IS NOT NULL THEN 'STARTED'
             WHEN delay_start_ts IS NOT NULL THEN 'OVERDUE_SUBMITTED'
             ELSE 'SUBMITTED_NO_SCHEDULE' END AS schedule_state,
        CASE WHEN delay_start_ts <= snapshot_reference_time AND start_ts IS NULL
             THEN round(extract(epoch FROM (snapshot_reference_time - delay_start_ts)) / 60.0, 1) END AS overdue_minutes,
        round(extract(epoch FROM (snapshot_reference_time - created_ts)) / 60.0, 1) AS age_minutes_at_snapshot,
        time_quality_flags
 FROM dp_monitoring.current_job
 WHERE snapshot_kind = 'OUTSTANDING';

RESET ROLE;
-- GRANTS. Writer: insert/read the two source tables only. Power BI: schema usage + the five reporting views only.
GRANT USAGE ON SCHEMA dp_monitoring TO dp_monitoring_writer, powerbi_finance;
GRANT SELECT, INSERT ON dp_monitoring.import_batch, dp_monitoring.job_snapshot TO dp_monitoring_writer;
GRANT SELECT ON dp_monitoring.v_summary, dp_monitoring.v_hourly_throughput, dp_monitoring.v_queue_performance,
                dp_monitoring.v_job_failures, dp_monitoring.v_active_jobs TO powerbi_finance;
