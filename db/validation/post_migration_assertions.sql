-- READ-ONLY POST-MIGRATION ASSERTIONS (run as postgres in finance_reporting, after V002, V003 and grants_ledger.sql).
-- One result grid: check | status | detail. Every row must be PASS (the last row summarises). Creates and alters nothing.
-- Role names are the DBA-confirmed ones: finance_writer (integration), finance_migration_owner (object/function owner),
-- postgres (legacy tables, schemas, Phase 1 tables). finance_reader is checked only if it exists.
SET default_transaction_read_only = on;

WITH
new_rels(rel) AS (VALUES ('ops.ledger_run'),('ops.ledger_event'),('stage.ledger_enumeration'),('stage.ledger_account'),
  ('stage.ledger_balance_receipt'),('stage.ledger_period_balance'),('finance.ledger_generation'),('finance.ledger_snapshot_account'),
  ('finance.ledger_snapshot_balance'),('finance.ledger_current'),('finance.v_ledger_history'),('finance.v_ledger_current')),
new_fns(fn) AS (VALUES ('ops.ledger_open(uuid)'),('ops.ledger_begin(uuid,text,text,text,text,integer,integer,numeric,boolean)'),
  ('stage.ledger_accounts(uuid,text,text,jsonb)'),('ops.ledger_pending_accounts(uuid,text)'),('stage.ledger_balances(uuid,jsonb,jsonb)'),
  ('finance.ledger_publish(uuid)'),('ops.ledger_fail(uuid,text)'),('ops.ledger_assert_complete(uuid)'),
  ('ops.ledger_stage_validate(uuid)'),('finance.ledger_publish_staged(uuid)'),('finance.ledger_immutable()')),
writer_fns(fn) AS (VALUES ('ops.ledger_begin(uuid,text,text,text,text,integer,integer,numeric,boolean)'),('ops.ledger_pending_accounts(uuid,text)'),
  ('ops.ledger_fail(uuid,text)'),('stage.ledger_accounts(uuid,text,text,jsonb)'),('stage.ledger_balances(uuid,jsonb,jsonb)'),
  ('ops.ledger_stage_validate(uuid)'),('finance.ledger_publish_staged(uuid)')),
legacy(rel) AS (VALUES ('finance.ledger_account'),('finance.ledger_period_balance'),('finance.commitment_snapshot')),
checks(name, ok, detail) AS (
 SELECT 'new relation present and owned by migration owner: ' || rel,
   to_regclass(rel) IS NOT NULL AND pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))) = 'finance_migration_owner',
   coalesce(pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))), 'ABSENT') FROM new_rels
 UNION ALL
 SELECT 'new function owned by migration owner, no PUBLIC execute: ' || fn,
   to_regprocedure(fn) IS NOT NULL
   AND (SELECT pg_get_userbyid(p.proowner) = 'finance_migration_owner'
          AND NOT EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a WHERE a.grantee = 0)
        FROM pg_proc p WHERE p.oid = to_regprocedure(fn)),
   coalesce((SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid = to_regprocedure(fn)), 'ABSENT') FROM new_fns
 UNION ALL
 SELECT 'SECURITY DEFINER functions have a fixed search_path',
   NOT EXISTS (SELECT 1 FROM pg_proc p WHERE p.prosecdef AND p.pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))
               AND (p.proconfig IS NULL OR NOT EXISTS (SELECT 1 FROM unnest(p.proconfig) c WHERE c LIKE 'search_path=%'))),
   'every SECURITY DEFINER function in ops/stage/finance has search_path set'
 UNION ALL
 SELECT 'no ledger function is owned by a superuser',
   NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner WHERE r.rolsuper AND p.proname LIKE 'ledger\_%'), 'owners are non-superuser'
 UNION ALL
 SELECT 'writer EXECUTE exactly the 7 integration functions',
   (SELECT bool_and(has_function_privilege('finance_writer', to_regprocedure(fn), 'EXECUTE')) FROM writer_fns)
   AND NOT has_function_privilege('finance_writer', 'finance.ledger_publish(uuid)', 'EXECUTE')
   AND NOT has_function_privilege('finance_writer', 'ops.ledger_assert_complete(uuid)', 'EXECUTE')
   AND NOT has_function_privilege('finance_writer', 'ops.ledger_open(uuid)', 'EXECUTE')
   AND NOT has_function_privilege('finance_writer', 'finance.ledger_immutable()', 'EXECUTE'),
   'writer lacks finance.ledger_publish, ledger_assert_complete, ledger_open, ledger_immutable'
 UNION ALL
 SELECT 'writer has no privilege on new relation: ' || rel,
   NOT (has_table_privilege('finance_writer', rel, 'SELECT') OR has_table_privilege('finance_writer', rel, 'INSERT')
     OR has_table_privilege('finance_writer', rel, 'UPDATE') OR has_table_privilege('finance_writer', rel, 'DELETE')
     OR has_table_privilege('finance_writer', rel, 'TRUNCATE') OR has_table_privilege('finance_writer', rel, 'REFERENCES')), 'none' FROM new_rels
 UNION ALL
 SELECT 'writer has no privilege on legacy table: ' || rel,
   NOT (has_table_privilege('finance_writer', rel, 'SELECT') OR has_table_privilege('finance_writer', rel, 'INSERT')
     OR has_table_privilege('finance_writer', rel, 'UPDATE') OR has_table_privilege('finance_writer', rel, 'DELETE')), 'none' FROM legacy
 UNION ALL
 SELECT 'no new relation is accessible to PUBLIC',
   NOT EXISTS (SELECT 1 FROM new_rels r, LATERAL aclexplode((SELECT relacl FROM pg_class WHERE oid = to_regclass(r.rel))) a WHERE a.grantee = 0), 'no PUBLIC entry'
 UNION ALL
 SELECT 'writer is not a superuser, cannot create objects, owns nothing in the project schemas',
   NOT (SELECT rolsuper OR rolcreaterole OR rolcreatedb FROM pg_roles WHERE rolname = 'finance_writer')
   AND NOT has_schema_privilege('finance_writer', 'finance', 'CREATE') AND NOT has_schema_privilege('finance_writer', 'ops', 'CREATE')
   AND NOT has_schema_privilege('finance_writer', 'stage', 'CREATE')
   AND NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.relnamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance')) AND pg_get_userbyid(c.relowner) = 'finance_writer'),
   'least privilege'
 UNION ALL
 SELECT 'legacy table intact: ' || rel || ' (owner postgres, zero rows)',
   to_regclass(rel) IS NOT NULL AND pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))) = 'postgres'
   AND (xpath('/row/c/text()', query_to_xml('SELECT count(*) AS c FROM ' || rel, false, true, '')))[1]::text = '0',
   coalesce(pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))), 'ABSENT') FROM legacy
 UNION ALL
 SELECT 'ops.sync_run domain constraint extended and V001 domains retained',
   EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'ops.sync_run'::regclass AND conname = 'sync_run_domain_check'
     AND pg_get_constraintdef(oid) LIKE '%CLASSIFICATION%' AND pg_get_constraintdef(oid) LIKE '%JOB%' AND pg_get_constraintdef(oid) LIKE '%LEDGER_PAIR%'),
   (SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'ops.sync_run'::regclass AND conname = 'sync_run_domain_check')
 UNION ALL
 SELECT 'ops.sync_run owned by migration owner; writer keeps SELECT/INSERT/UPDATE',
   pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = 'ops.sync_run'::regclass)) = 'finance_migration_owner'
   AND has_table_privilege('finance_writer', 'ops.sync_run', 'SELECT') AND has_table_privilege('finance_writer', 'ops.sync_run', 'INSERT')
   AND has_table_privilege('finance_writer', 'ops.sync_run', 'UPDATE') AND NOT has_table_privilege('finance_writer', 'ops.sync_run', 'DELETE'),
   'owner and writer privileges'
 UNION ALL
 SELECT 'Phase 1 tables still owned by postgres',
   (SELECT bool_and(pg_get_userbyid(relowner) = 'postgres') FROM pg_class WHERE oid IN ('finance.job_master'::regclass, 'finance.classification'::regclass)), 'job_master, classification'
 UNION ALL
 SELECT 'immutable snapshot triggers present (3)',
   (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgname IN ('immutable_generation','immutable_accounts','immutable_balances')) = 3, 'immutable_*'
 UNION ALL
 SELECT 'ledger endpoints cannot have published anything yet (no generations, no runs)',
   (xpath('/row/c/text()', query_to_xml('SELECT (SELECT count(*) FROM finance.ledger_generation) + (SELECT count(*) FROM ops.ledger_run) AS c', false, true, '')))[1]::text = '0',
   'a freshly migrated database holds no ledger run or generation'
 UNION ALL
 SELECT 'reader (if provisioned) sees only the two ledger views',
   CASE WHEN NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finance_reader') THEN true ELSE
     NOT (SELECT bool_or(has_table_privilege('finance_reader', rel, 'SELECT')) FROM new_rels WHERE rel NOT IN ('finance.v_ledger_current','finance.v_ledger_history'))
     AND NOT (SELECT bool_or(has_table_privilege('finance_reader', rel, 'SELECT')) FROM legacy)
     AND NOT (SELECT bool_or(has_function_privilege('finance_reader', to_regprocedure(fn), 'EXECUTE')) FROM new_fns)
     AND NOT (SELECT rolsuper OR rolcanlogin OR rolcreaterole FROM pg_roles WHERE rolname = 'finance_reader') END,
   CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finance_reader') THEN 'finance_reader exists; no base tables, legacy tables or functions' ELSE 'finance_reader not provisioned (skipped)' END
)
SELECT name AS check, CASE WHEN ok IS TRUE THEN 'PASS' ELSE 'FAIL' END AS status, detail FROM checks
UNION ALL
SELECT 'SUMMARY', CASE WHEN count(*) FILTER (WHERE ok IS NOT TRUE) = 0 THEN 'PASS' ELSE 'FAIL' END,
  count(*) FILTER (WHERE ok IS TRUE) || ' passed, ' || count(*) FILTER (WHERE ok IS NOT TRUE) || ' failed' FROM checks
ORDER BY 2, 1;
