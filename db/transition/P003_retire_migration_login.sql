-- DBA step, run as postgres AFTER the migration and its assertions. Retires the temporary login that P000 creates.
-- The wrapper never uses that login (it runs as postgres and SET ROLEs to the NOLOGIN finance_migration_owner), so keeping
-- it would only leave an unused, passwordless, LOGIN-capable role. It owns nothing and holds no privilege of its own;
-- this script refuses to drop it if that is not true. finance_migration_owner (NOLOGIN) is KEPT: it owns the ledger objects.
DO $$
DECLARE
 login_oid oid := (SELECT oid FROM pg_roles WHERE rolname = 'finance_migration_login');
 owned integer;
BEGIN
 IF login_oid IS NULL THEN
  RAISE NOTICE 'finance_migration_login does not exist; nothing to retire';
  RETURN;
 END IF;
 IF (SELECT rolsuper FROM pg_roles WHERE oid = login_oid) THEN
  RAISE EXCEPTION 'finance_migration_login is a superuser; refusing to proceed';
 END IF;
 SELECT count(*) INTO owned FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass AND refobjid = login_oid AND deptype IN ('o', 'a');
 IF owned > 0 THEN
  RAISE EXCEPTION 'finance_migration_login owns or holds privileges on % object(s); refusing to drop it', owned;
 END IF;
 EXECUTE 'DROP ROLE finance_migration_login';
 RAISE NOTICE 'finance_migration_login retired';
END
$$;
