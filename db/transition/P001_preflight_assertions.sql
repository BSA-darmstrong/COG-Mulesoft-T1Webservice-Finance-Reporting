-- PREFLIGHT GUARD. Read-only: it creates, alters and drops nothing and reads no table contents.
-- Run in the SAME psql session, as the migration owner (SET ROLE finance_migration_owner), IMMEDIATELY BEFORE
-- V002, with ON_ERROR_STOP on. It fails closed: any problem aborts before a single migration statement runs.
-- Purpose: V002/V003 are FIRST-APPLICATION scripts. This makes "already applied", "partly applied" and
-- "owner not prepared" visible instead of relying on a name collision to fail part-way.
DO $$
DECLARE
 problems text[] := ARRAY[]::text[];
 rel text;
 legacy text;
 found integer;
BEGIN
 IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
  problems := array_append(problems, ('current role is a superuser: new SECURITY DEFINER functions must belong to a non-superuser owner')::text);
 END IF;
 IF to_regclass('ops.sync_run') IS NULL THEN
  problems := array_append(problems, ('V001 not installed (ops.sync_run missing)')::text);
 ELSIF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid = 'ops.sync_run'::regclass AND pg_get_userbyid(relowner) = current_user) THEN
  problems := array_append(problems, ('ops.sync_run is not owned by the current role (run P000 and SET ROLE to the owner)')::text);
 ELSIF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'ops.sync_run'::regclass AND conname = 'sync_run_domain_check'
                   AND pg_get_constraintdef(oid) LIKE '%CLASSIFICATION%' AND pg_get_constraintdef(oid) LIKE '%JOB%'
                   AND pg_get_constraintdef(oid) NOT LIKE '%LEDGER_PAIR%') THEN
  problems := array_append(problems, ('ops.sync_run.sync_run_domain_check is not the V001 CLASSIFICATION/JOB constraint (V002 may already be applied)')::text);
 END IF;
 FOREACH rel IN ARRAY ARRAY['ops.ledger_run','ops.ledger_event','stage.ledger_enumeration','stage.ledger_account',
   'stage.ledger_balance_receipt','stage.ledger_period_balance','finance.ledger_generation',
   'finance.ledger_snapshot_account','finance.ledger_snapshot_balance','finance.ledger_current',
   'finance.v_ledger_history','finance.v_ledger_current'] LOOP
  IF to_regclass(rel) IS NOT NULL THEN problems := array_append(problems, (rel || ' already exists')::text); END IF;
 END LOOP;
 SELECT count(*) INTO found FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname IN ('ops','stage','finance') AND (p.proname LIKE 'ledger\_%');
 IF found > 0 THEN problems := array_append(problems, (found || ' ledger_* function(s) already exist')::text); END IF;
 FOREACH rel IN ARRAY ARRAY['ops','stage','finance'] LOOP
  IF NOT has_schema_privilege(current_user, rel, 'USAGE,CREATE') THEN
   problems := array_append(problems, ('current role lacks USAGE/CREATE on schema ' || rel)::text);
  END IF;
 END LOOP;
 IF to_regclass('finance.job_master') IS NULL OR NOT has_table_privilege(current_user, 'finance.job_master', 'SELECT')
  OR to_regclass('finance.classification') IS NULL OR NOT has_table_privilege(current_user, 'finance.classification', 'SELECT') THEN
  problems := array_append(problems, ('current role cannot SELECT finance.job_master and finance.classification')::text);
 END IF;
 -- Informational only: legacy design-only ledger tables are PRESERVED and are not used by this pipeline.
 FOREACH legacy IN ARRAY ARRAY['finance.ledger_account','finance.ledger_period_balance','finance.commitment_snapshot'] LOOP
  IF to_regclass(legacy) IS NOT NULL THEN
   RAISE NOTICE 'legacy table % is present and will not be touched (owner %)', legacy,
    (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = to_regclass(legacy));
  END IF;
 END LOOP;
 IF cardinality(problems) > 0 THEN
  RAISE EXCEPTION 'Ledger migration preflight FAILED: %', array_to_string(problems, '; ');
 END IF;
 RAISE NOTICE 'Ledger migration preflight passed for role %', current_user;
END;
$$;
