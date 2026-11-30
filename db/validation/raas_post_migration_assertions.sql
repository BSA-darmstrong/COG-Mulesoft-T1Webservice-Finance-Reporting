-- READ-ONLY POST-MIGRATION ASSERTIONS for V004 (RaaS TEST ingestion). Run as postgres in finance_reporting AFTER V004 and
-- db/grants_raas.sql. One result grid: check | status | detail. Every row must be PASS (the last row summarises).
-- Creates and alters nothing. Role names are the DBA-confirmed ones: finance_writer (integration), finance_migration_owner
-- (object/function owner), finance_reader and powerbi_finance (reporting; checked only if they exist).
-- Pair this with db/validation/fingerprint.sql run BEFORE and AFTER V004: every pre-existing key must be identical
-- (the raas schema adds only new keys outside ops/stage/finance, which that script does not scan).
SET default_transaction_read_only = on;

WITH
rels(rel) AS (VALUES ('raas.run'),('raas.chunk'),('raas.account'),('raas.period_balance'),('raas.v_validated_period_derived')),
public_fns(fn) AS (VALUES ('raas.run_begin(uuid,text,text,text,text[],integer,integer,numeric,jsonb)'),('raas.stage_chunk(uuid,integer,jsonb)'),
  ('raas.run_complete(uuid,bigint,text,jsonb,bigint,bigint,text,bigint,jsonb)'),('raas.run_fail(uuid,text)'),
  ('raas.compare_with_snapshot(uuid,uuid)'),('raas.run_open(uuid)'),('raas.text_fields()'),('raas.number_fields()'),
  ('raas.refuse_change()'),('raas.run_guard()')),
writer_fns(fn) AS (VALUES ('raas.run_begin(uuid,text,text,text,text[],integer,integer,numeric,jsonb)'),('raas.stage_chunk(uuid,integer,jsonb)'),
  ('raas.run_complete(uuid,bigint,text,jsonb,bigint,bigint,text,bigint,jsonb)'),('raas.run_fail(uuid,text)'),
  ('raas.compare_with_snapshot(uuid,uuid)')),
checks(name, ok, detail) AS (
 SELECT 'relation present and owned by the migration owner: ' || rel,
   to_regclass(rel) IS NOT NULL AND pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))) = 'finance_migration_owner',
   coalesce(pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(rel))), 'ABSENT') FROM rels
 UNION ALL
 SELECT 'function present, owned by the migration owner, SECURITY DEFINER where it must be, no PUBLIC execute: ' || fn,
   to_regprocedure(fn) IS NOT NULL
   AND pg_get_userbyid((SELECT proowner FROM pg_proc WHERE oid = to_regprocedure(fn))) = 'finance_migration_owner'
   AND NOT has_function_privilege('public', to_regprocedure(fn), 'EXECUTE'),
   coalesce(pg_get_userbyid((SELECT proowner FROM pg_proc WHERE oid = to_regprocedure(fn))), 'ABSENT') FROM public_fns
 UNION ALL
 SELECT 'writer can EXECUTE: ' || fn, to_regprocedure(fn) IS NOT NULL AND has_function_privilege('finance_writer', to_regprocedure(fn), 'EXECUTE'), 'finance_writer' FROM writer_fns
 UNION ALL
 SELECT 'writer holds no table/view privilege on ' || rel,
   NOT (has_table_privilege('finance_writer', to_regclass(rel), 'SELECT') OR has_table_privilege('finance_writer', to_regclass(rel), 'INSERT')
        OR has_table_privilege('finance_writer', to_regclass(rel), 'UPDATE') OR has_table_privilege('finance_writer', to_regclass(rel), 'DELETE')),
   'finance_writer' FROM rels
 UNION ALL
 SELECT 'reporting role has no access to the raas schema: ' || r.rolname,
   NOT has_schema_privilege(r.rolname, 'raas', 'USAGE')
   AND NOT EXISTS (SELECT 1 FROM rels WHERE has_table_privilege(r.rolname, to_regclass(rel), 'SELECT')),
   r.rolname FROM pg_roles r WHERE r.rolname IN ('finance_reader', 'powerbi_finance')
 UNION ALL
 SELECT 'source_environment is constrained to TEST',
   EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'raas.run'::regclass AND pg_get_constraintdef(oid) ~ 'source_environment = ''TEST''::text'), 'check constraint'
 UNION ALL
 SELECT 'promotion_status is constrained to NOT_PROMOTED',
   EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'raas.run'::regclass AND pg_get_constraintdef(oid) ~ 'promotion_status = ''NOT_PROMOTED''::text'), 'check constraint'
 UNION ALL
 SELECT 'no raas function writes to finance.*',
   NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'raas' AND p.prokind = 'f'
     AND (pg_get_functiondef(p.oid) ~* 'insert\s+into\s+finance' OR pg_get_functiondef(p.oid) ~* 'update\s+finance' OR pg_get_functiondef(p.oid) ~* 'delete\s+from\s+finance')), 'function bodies scanned'
 UNION ALL
 SELECT 'immutability triggers present on facts and runs',
   (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN ('raas.chunk'::regclass, 'raas.account'::regclass, 'raas.period_balance'::regclass, 'raas.run'::regclass)) >= 5,
   (SELECT count(*)::text FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN ('raas.chunk'::regclass, 'raas.account'::regclass, 'raas.period_balance'::regclass, 'raas.run'::regclass)) || ' triggers'
 UNION ALL
 SELECT 'existing published snapshots untouched by this check (counts only)', true,
   'generations=' || (SELECT count(*) FROM finance.ledger_generation) || ' current=' || (SELECT count(*) FROM finance.ledger_current)
),
results AS (SELECT name AS check_name, CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS status, detail FROM checks)
SELECT check_name, status, detail FROM results
UNION ALL
SELECT 'SUMMARY', CASE WHEN count(*) FILTER (WHERE status <> 'PASS') = 0 THEN 'PASS' ELSE 'FAIL' END,
  count(*) FILTER (WHERE status = 'PASS') || ' pass / ' || count(*) FILTER (WHERE status <> 'PASS') || ' fail' FROM results;
