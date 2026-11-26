-- DBA PREPARATION for the Phase 2/3 ledger migrations. NOT a migration. NOT executed by this project.
-- Run ONCE, in finance_reporting, as the database superuser/owner (today: postgres), only after the
-- reconciliation in docs/legacy-ledger-reconciliation.md is signed off and a restore-tested backup exists.
--
-- It changes NO legacy object: finance.ledger_account, finance.ledger_period_balance and
-- finance.commitment_snapshot keep their owner, definition, data, indexes and grants.
-- The only existing object touched is ops.sync_run, whose OWNER changes (its columns, data and the
-- grants held by the writer are unchanged; V002 must ALTER its domain constraint, which needs ownership).
--
-- No password appears here. After running, the DBA provisions the login's credential through a protected
-- mechanism (psql \password, or the approved secret store) and nothing else.
BEGIN;

-- Roles are CLUSTER-wide, so creation is conditional (safe if another database in the cluster already created them).
-- Dedicated NON-superuser, non-login owner for every new relation and SECURITY DEFINER function, plus an
-- interactive/migration login that may SET ROLE to it. Credential supplied separately by the DBA.
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finance_migration_owner') THEN
  CREATE ROLE finance_migration_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finance_migration_login') THEN
  CREATE ROLE finance_migration_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION IN ROLE finance_migration_owner;
 END IF;
END $$;

GRANT USAGE, CREATE ON SCHEMA ops, stage, finance TO finance_migration_owner;
-- V003/ledger_publish copy job and classification context at publication time.
GRANT SELECT ON finance.job_master, finance.classification TO finance_migration_owner;

ALTER TABLE ops.sync_run OWNER TO finance_migration_owner;

COMMIT;

-- Review afterwards (read-only):
--   SELECT relname, pg_get_userbyid(relowner) FROM pg_class WHERE oid IN
--     ('ops.sync_run'::regclass,'finance.ledger_account'::regclass,'finance.ledger_period_balance'::regclass,
--      'finance.commitment_snapshot'::regclass);   -- sync_run: owner role; the three legacy tables: unchanged
-- Rollback of this preparation (only if V002 has NOT been applied; otherwise use the restore procedure):
--   ALTER TABLE ops.sync_run OWNER TO postgres;  DROP ROLE finance_migration_login;  REVOKE ... ; DROP ROLE finance_migration_owner;
