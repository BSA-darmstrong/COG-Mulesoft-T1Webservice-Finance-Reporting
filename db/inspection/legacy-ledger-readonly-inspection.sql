-- CONSOLIDATED READ-ONLY INSPECTION: legacy finance ledger/commitment objects.
-- See docs/legacy-ledger-reconciliation.md for the exact pgAdmin steps.
--
-- * Run as the DBA/superuser (today: postgres) connected to database finance_reporting.
-- * Read-only: one SELECT; the session is set read-only first. It creates, alters and drops nothing.
-- * Returns ONE result grid (section, item, detail) so pgAdmin shows everything; export it with
--   "Download as CSV". Needs only catalogue access plus SELECT on the three legacy tables for COUNTS.
-- * Extracts NO financial amounts: only counts, ledger names, financial-year numbers and timestamps
--   from the three legacy tables. No account numbers, balances, debits, credits or commitment values.
-- * The result contains no passwords or credentials. Role NAMES and memberships are included.
SET default_transaction_read_only = on;
SET statement_timeout = '120s';

SELECT section, item, detail FROM (

-- 01 identity and server
SELECT '01 identity' AS section, 'version' AS item, version() AS detail
UNION ALL SELECT '01 identity', 'database / current_user / superuser',
  current_database() || ' / ' || current_user || ' / ' || (SELECT rolsuper::text FROM pg_roles WHERE rolname = current_user)
UNION ALL SELECT '01 identity', 'ssl (server setting)', current_setting('ssl', true)
UNION ALL SELECT '01 identity', 'this session uses ssl', coalesce((SELECT ssl::text FROM pg_stat_ssl WHERE pid = pg_backend_pid()), 'unknown')
UNION ALL SELECT '01 identity', 'stats_reset (activity counters below start here)',
  coalesce((SELECT stats_reset::text FROM pg_stat_database WHERE datname = current_database()), 'never/unknown')
UNION ALL SELECT '01 identity', 'database owner', (SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database())

-- 02 relations in the project schemas: owner, ACL, size, estimated rows, row security
UNION ALL SELECT '02 relations', n.nspname || '.' || c.relname,
  'kind=' || c.relkind::text || '; owner=' || pg_get_userbyid(c.relowner) || '; acl=' || coalesce(c.relacl::text, 'default/none')
  || '; est_rows=' || c.reltuples::bigint || '; size=' || pg_size_pretty(pg_total_relation_size(c.oid))
  || '; rls=' || c.relrowsecurity || '; comment=' || coalesce(obj_description(c.oid, 'pg_class'), '-')
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p','v','m','S','f')

-- 03 columns of legacy tables and ops.sync_run
UNION ALL SELECT '03 columns', c.table_schema || '.' || c.table_name || '.' || c.column_name,
  c.data_type || coalesce('(' || c.numeric_precision || ',' || c.numeric_scale || ')', '') || '; nullable=' || c.is_nullable
  || '; default=' || coalesce(c.column_default, '-')
 FROM information_schema.columns c
 WHERE (c.table_schema, c.table_name) IN (('finance','ledger_account'),('finance','ledger_period_balance'),
        ('finance','commitment_snapshot'),('ops','sync_run'))

-- 04 constraints and indexes of every project relation
UNION ALL SELECT '04 constraints', conrelid::regclass::text || ' :: ' || conname, pg_get_constraintdef(oid)
 FROM pg_constraint WHERE connamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))
UNION ALL SELECT '04 indexes', schemaname || '.' || tablename || ' :: ' || indexname, indexdef
 FROM pg_indexes WHERE schemaname IN ('ops','stage','finance')

-- 05 legacy table CONTENT SUMMARY: counts, ledger names, year numbers, timestamps only (no amounts)
UNION ALL SELECT '05 legacy content', 'finance.ledger_account rows',
  CASE WHEN to_regclass('finance.ledger_account') IS NULL THEN 'table absent'
   ELSE (xpath('/row/c/text()', query_to_xml('SELECT count(*) AS c FROM finance.ledger_account', false, true, '')))[1]::text END
UNION ALL SELECT '05 legacy content', 'finance.ledger_period_balance rows',
  CASE WHEN to_regclass('finance.ledger_period_balance') IS NULL THEN 'table absent'
   ELSE (xpath('/row/c/text()', query_to_xml('SELECT count(*) AS c FROM finance.ledger_period_balance', false, true, '')))[1]::text END
UNION ALL SELECT '05 legacy content', 'finance.commitment_snapshot rows',
  CASE WHEN to_regclass('finance.commitment_snapshot') IS NULL THEN 'table absent'
   ELSE (xpath('/row/c/text()', query_to_xml('SELECT count(*) AS c FROM finance.commitment_snapshot', false, true, '')))[1]::text END
UNION ALL SELECT '05 legacy content', 'finance.ledger_account by ledger_name',
  CASE WHEN to_regclass('finance.ledger_account') IS NULL THEN 'table absent'
   ELSE coalesce((xpath('/row/s/text()', query_to_xml(
    $q$SELECT coalesce(string_agg(ledger_name || '=' || n, ', ' ORDER BY ledger_name), 'none') AS s FROM
       (SELECT ledger_name, count(*) AS n FROM finance.ledger_account GROUP BY ledger_name) t$q$, false, true, '')))[1]::text, 'none') END
UNION ALL SELECT '05 legacy content', 'finance.ledger_account last_seen_at range / last_run_id non-null',
  CASE WHEN to_regclass('finance.ledger_account') IS NULL THEN 'table absent'
   ELSE (xpath('/row/s/text()', query_to_xml(
    $q$SELECT coalesce(min(last_seen_at)::text, 'none') || ' .. ' || coalesce(max(last_seen_at)::text, 'none') || ' / ' || count(last_run_id) AS s FROM finance.ledger_account$q$, false, true, '')))[1]::text END
UNION ALL SELECT '05 legacy content', 'finance.ledger_period_balance financial_year / as_at range',
  CASE WHEN to_regclass('finance.ledger_period_balance') IS NULL THEN 'table absent'
   ELSE (xpath('/row/s/text()', query_to_xml(
    $q$SELECT coalesce(min(financial_year)::text, 'none') || '..' || coalesce(max(financial_year)::text, 'none') || ' / '
       || coalesce(min(as_at)::text, 'none') || ' .. ' || coalesce(max(as_at)::text, 'none') AS s FROM finance.ledger_period_balance$q$, false, true, '')))[1]::text END
UNION ALL SELECT '05 legacy content', 'finance.commitment_snapshot as_at range',
  CASE WHEN to_regclass('finance.commitment_snapshot') IS NULL THEN 'table absent'
   ELSE (xpath('/row/s/text()', query_to_xml(
    $q$SELECT coalesce(min(as_at)::text, 'none') || ' .. ' || coalesce(max(as_at)::text, 'none') AS s FROM finance.commitment_snapshot$q$, false, true, '')))[1]::text END

-- 06 activity counters since stats_reset (insert/update/delete tell whether anything ever wrote here)
UNION ALL SELECT '06 activity', schemaname || '.' || relname,
  'ins=' || n_tup_ins || '; upd=' || n_tup_upd || '; del=' || n_tup_del || '; live=' || n_live_tup
  || '; seq_scan=' || coalesce(seq_scan, 0) || '; idx_scan=' || coalesce(idx_scan, 0)
  || '; last_analyze=' || coalesce(greatest(last_analyze, last_autoanalyze)::text, '-')
  || '; last_vacuum=' || coalesce(greatest(last_vacuum, last_autovacuum)::text, '-')
 FROM pg_stat_user_tables WHERE schemaname IN ('ops','stage','finance')

-- 07 dependencies on the legacy tables: views/rules, functions mentioning them, triggers, foreign keys
UNION ALL SELECT '07 dependencies', 'view/rule ' || r.ev_class::regclass::text || ' depends on ' || d.refobjid::regclass::text, 'dependency type ' || d.deptype::text
 FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
 WHERE d.refobjid IN (SELECT oid FROM pg_class WHERE relname IN ('ledger_account','ledger_period_balance','commitment_snapshot')
   AND relnamespace = 'finance'::regnamespace) AND r.ev_class <> d.refobjid
UNION ALL SELECT '07 dependencies', 'function ' || p.oid::regprocedure::text, 'owner=' || pg_get_userbyid(p.proowner) || '; mentions a legacy table name in its source'
 FROM pg_proc p WHERE p.pronamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace)
  AND p.prokind IN ('f','p') AND (p.prosrc ~* 'ledger_account|ledger_period_balance|commitment_snapshot')
UNION ALL SELECT '07 dependencies', 'trigger ' || t.tgname || ' on ' || t.tgrelid::regclass::text, 'enabled=' || t.tgenabled::text
 FROM pg_trigger t WHERE NOT t.tgisinternal AND t.tgrelid::regclass::text IN ('finance.ledger_account','finance.ledger_period_balance','finance.commitment_snapshot')
UNION ALL SELECT '07 dependencies', 'foreign key ' || conname, conrelid::regclass::text || ' -> ' || confrelid::regclass::text
 FROM pg_constraint WHERE contype = 'f' AND (confrelid::regclass::text IN ('finance.ledger_account','finance.ledger_period_balance','finance.commitment_snapshot','ops.sync_run')
   OR conrelid::regclass::text IN ('finance.ledger_account','finance.ledger_period_balance','finance.commitment_snapshot'))
UNION ALL SELECT '07 dependencies', 'publication ' || pubname, 'all_tables=' || puballtables FROM pg_publication
UNION ALL SELECT '07 dependencies', 'event trigger ' || evtname, 'event=' || evtevent || '; function=' || evtfoid::regproc::text FROM pg_event_trigger

-- 08 privileges: table ACLs expanded, schema ACLs, default privileges
UNION ALL SELECT '08 grants', n.nspname || '.' || c.relname, pg_get_userbyid(a.grantee) || ' ' || a.privilege_type || ' (grantor ' || pg_get_userbyid(a.grantor) || ')'
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, LATERAL aclexplode(c.relacl) a
 WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p','v','m','S') AND a.grantee <> 0
UNION ALL SELECT '08 grants', 'schema ' || nspname, coalesce(nspacl::text, 'default/none') || '; owner=' || pg_get_userbyid(nspowner)
 FROM pg_namespace WHERE nspname IN ('ops','stage','finance','public')
UNION ALL SELECT '08 grants', 'default privileges', 'role=' || pg_get_userbyid(defaclrole) || '; ns=' || coalesce(defaclnamespace::regnamespace::text, 'all')
  || '; objtype=' || defaclobjtype::text || '; acl=' || defaclacl::text FROM pg_default_acl
UNION ALL SELECT '08 grants', 'function ' || p.oid::regprocedure::text, 'owner=' || pg_get_userbyid(p.proowner) || '; secdef=' || p.prosecdef || '; acl=' || coalesce(p.proacl::text, 'default (PUBLIC execute)')
 FROM pg_proc p WHERE p.pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))

-- 09 roles (names and flags only) and memberships
UNION ALL SELECT '09 roles', rolname, 'login=' || rolcanlogin || '; super=' || rolsuper || '; createrole=' || rolcreaterole || '; createdb=' || rolcreatedb
  || '; inherit=' || rolinherit || '; bypassrls=' || rolbypassrls FROM pg_roles WHERE rolname !~ '^pg_'
UNION ALL SELECT '09 role membership', pg_get_userbyid(m.member) || ' IN ' || pg_get_userbyid(m.roleid), 'admin_option=' || m.admin_option
 FROM pg_auth_members m WHERE pg_get_userbyid(m.roleid) !~ '^pg_'

-- 10 migration history: relations/comments that look like a change record, extensions
UNION ALL SELECT '10 migration history', n.nspname || '.' || c.relname, 'kind=' || c.relkind::text || '; owner=' || pg_get_userbyid(c.relowner)
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r','v') AND n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
   AND c.relname ~* 'migration|schema_version|flyway|changelog|liquibase|alembic|history'
UNION ALL SELECT '10 migration history', 'extension ' || extname, 'version ' || extversion FROM pg_extension
UNION ALL SELECT '10 migration history', 'database comment', coalesce(shobj_description(oid, 'pg_database'), '-') FROM pg_database WHERE datname = current_database()

-- 11 Phase 2/3 objects: which of the NEW (non-legacy) names already exist; the V001 domain constraint
UNION ALL SELECT '11 phase2-3 objects', nm, CASE WHEN to_regclass(nm) IS NULL THEN 'absent' ELSE 'PRESENT (owner ' || pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = to_regclass(nm))) || ')' END
 FROM unnest(ARRAY['ops.ledger_run','ops.ledger_event','stage.ledger_enumeration','stage.ledger_account','stage.ledger_balance_receipt',
   'stage.ledger_period_balance','finance.ledger_generation','finance.ledger_snapshot_account','finance.ledger_snapshot_balance',
   'finance.ledger_current','finance.v_ledger_history','finance.v_ledger_current']) AS nm
UNION ALL SELECT '11 phase2-3 objects', 'ledger_* functions', coalesce((SELECT string_agg(p.oid::regprocedure::text, ', ') FROM pg_proc p
   WHERE p.pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance')) AND p.proname LIKE 'ledger\_%'), 'none')
UNION ALL SELECT '11 phase2-3 objects', 'ops.sync_run domain constraint', coalesce((SELECT pg_get_constraintdef(oid) FROM pg_constraint
   WHERE conrelid = to_regclass('ops.sync_run') AND conname = 'sync_run_domain_check'), 'constraint or table absent')
UNION ALL SELECT '11 phase2-3 objects', 'phase 1 counts (jobs / classifications / sync_run)',
  CASE WHEN to_regclass('finance.job_master') IS NULL OR to_regclass('finance.classification') IS NULL OR to_regclass('ops.sync_run') IS NULL THEN 'phase 1 tables absent'
   ELSE (xpath('/row/s/text()', query_to_xml(
    $q$SELECT (SELECT count(*) FROM finance.job_master) || ' / ' || (SELECT count(*) FROM finance.classification) || ' / ' || (SELECT count(*) FROM ops.sync_run) AS s$q$, false, true, '')))[1]::text END

-- 12 connected sessions (counts only; no query text) to identify consumers such as Power BI gateways
UNION ALL SELECT '12 sessions', coalesce(usename, '-') || ' | ' || coalesce(application_name, '-') || ' | ' || coalesce(client_addr::text, 'local'), count(*) || ' session(s); states=' || string_agg(DISTINCT coalesce(state, '-'), ',')
 FROM pg_stat_activity WHERE datname = current_database() GROUP BY usename, application_name, client_addr

) inspection ORDER BY section, item;
