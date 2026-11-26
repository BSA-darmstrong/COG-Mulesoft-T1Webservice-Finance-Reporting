-- READ-ONLY FINGERPRINT of everything the migration must preserve (and, afterwards, what it added).
-- One SELECT, one result grid: key | value. Run BEFORE and AFTER (and on a restored copy) and compare.
-- Contains NO financial amounts in clear: table contents appear only as row counts and md5 digests.
-- Deliberately excludes the database name, statistics and anything session specific.
-- Run as the DBA (postgres) in finance_reporting. Needs SELECT on the project tables (superuser has it).
SET default_transaction_read_only = on;
SET statement_timeout = '300s';

SELECT key, value FROM (
-- every ordinary table: row count + digest of its contents
SELECT 'rows|' || n.nspname || '.' || c.relname AS key,
  (xpath('/row/v/text()', query_to_xml(format(
    'SELECT count(*)::text || ''/'' || coalesce(md5(string_agg(t::text, ''|'' ORDER BY t::text)), ''empty'') AS v FROM %I.%I t',
    n.nspname, c.relname), false, true, '')))[1]::text AS value
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p')
UNION ALL
SELECT 'owner|' || n.nspname || '.' || c.relname, 'kind=' || c.relkind::text || ';owner=' || pg_get_userbyid(c.relowner) || ';rls=' || c.relrowsecurity::text
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p','v','m','S','f')
-- privileges per grantee/privilege; grantor and the owner's own implicit entries are ignored (an ownership change rewrites those)
UNION ALL
SELECT 'acl|' || n.nspname || '.' || c.relname || '|' || CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END || '|' || a.privilege_type, 'granted'
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, LATERAL aclexplode(c.relacl) a
 WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p','v','m','S','f') AND a.grantee <> c.relowner
UNION ALL
SELECT 'columns|' || n.nspname || '.' || c.relname,
  coalesce((SELECT string_agg(a.attname || ':' || format_type(a.atttypid, a.atttypmod) || ':' || a.attnotnull::text || ':' || coalesce(pg_get_expr(d.adbin, d.adrelid), ''), ',' ORDER BY a.attnum)
    FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '')
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('r','p','v','m','f')
UNION ALL
SELECT 'constraint|' || conrelid::regclass::text || '|' || conname, pg_get_constraintdef(oid)
 FROM pg_constraint WHERE connamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))
UNION ALL
SELECT 'index|' || schemaname || '.' || indexname, indexdef FROM pg_indexes WHERE schemaname IN ('ops','stage','finance')
UNION ALL
SELECT 'trigger|' || tgrelid::regclass::text || '|' || tgname, 'enabled=' || tgenabled::text || ';' || md5(pg_get_triggerdef(oid))
 FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN (SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('ops','stage','finance'))
UNION ALL
SELECT 'function|' || p.oid::regprocedure::text,
  'owner=' || pg_get_userbyid(p.proowner) || ';secdef=' || p.prosecdef::text || ';config=' || coalesce(p.proconfig::text, '-')
  || ';acl=' || coalesce((SELECT string_agg(CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END, ',' ORDER BY a.grantee) FROM aclexplode(p.proacl) a WHERE a.grantee <> p.proowner), 'default(PUBLIC)')
  || ';src=' || md5(p.prosrc)
 FROM pg_proc p WHERE p.pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))
UNION ALL
SELECT 'view|' || n.nspname || '.' || c.relname, md5(pg_get_viewdef(c.oid))
 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('ops','stage','finance') AND c.relkind IN ('v','m')
UNION ALL
SELECT 'schema|' || nspname, 'owner=' || pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname IN ('ops','stage','finance')
UNION ALL
SELECT 'schemaacl|' || n.nspname || '|' || CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END || '|' || a.privilege_type, 'granted'
 FROM pg_namespace n, LATERAL aclexplode(n.nspacl) a WHERE n.nspname IN ('ops','stage','finance') AND a.grantee <> n.nspowner
UNION ALL
SELECT 'defaultacl|' || pg_get_userbyid(defaclrole) || '|' || coalesce(defaclnamespace::regnamespace::text, 'all') || '|' || defaclobjtype::text, defaclacl::text FROM pg_default_acl
UNION ALL
SELECT 'role|' || rolname, 'login=' || rolcanlogin::text || ';super=' || rolsuper::text || ';createrole=' || rolcreaterole::text || ';createdb=' || rolcreatedb::text || ';bypassrls=' || rolbypassrls::text
 FROM pg_roles WHERE rolname !~ '^pg_'
UNION ALL
SELECT 'member|' || pg_get_userbyid(m.member) || '|' || pg_get_userbyid(m.roleid), 'member' FROM pg_auth_members m WHERE pg_get_userbyid(m.roleid) !~ '^pg_'
UNION ALL
SELECT 'database|owner', pg_get_userbyid(datdba) || ';encoding=' || pg_encoding_to_char(encoding) FROM pg_database WHERE datname = current_database()
UNION ALL
SELECT 'info|server_version', current_setting('server_version')
) f ORDER BY key;
