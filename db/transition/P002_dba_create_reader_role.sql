-- OPTIONAL, SEPARATELY APPROVED. DBA preparation of the read-only role for eventual Power BI access.
-- NOT part of the ledger migration and NOT executed by this project. Run as postgres in finance_reporting.
-- It may run any time, but the reader can only be GRANTED the ledger views (db/grants_ledger_reader.sql)
-- after V002 has created them. Until approved, the migration is complete without it.
--
-- finance_reader is a NOLOGIN group role (no credential here). The DBA creates the actual Power BI login(s)
-- separately through a protected mechanism and makes them members of finance_reader. Only the two reporting views are
-- granted; views read base tables with their owner's rights, so finance_reader never needs base-table access.
BEGIN;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finance_reader') THEN
  CREATE ROLE finance_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 END IF;
END $$;
GRANT USAGE ON SCHEMA finance TO finance_reader;
COMMIT;
-- The Phase 1 reporting views (v_job, v_job_classification, v_job_quality) are NOT touched here; grant them to
-- finance_reader separately only if Finance asks for them.
