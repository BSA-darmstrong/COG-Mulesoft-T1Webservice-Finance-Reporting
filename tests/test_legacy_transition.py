"""Rehearsal of the proposed non-destructive transition against a DISPOSABLE database that reproduces
the legacy state discovered on the shared Finance database (V001 + the design-only V002 from b61f0de,
legacy tables owned by the superuser, writer without SELECT on them).

Never connects to any existing database: it initialises a new cluster on a random 127.0.0.1 port.
Opt-in: set FINANCE_OFFLINE_PG_BIN. Synthetic data only; no TechnologyOne request, no credentials.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import unittest
import uuid
from decimal import Decimal

from test_ledger_postgres import body, literal

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get('FINANCE_OFFLINE_PG_BIN')
LEGACY = ['ledger_account', 'ledger_period_balance', 'commitment_snapshot']
# Synthetic, deliberately distinctive: used to prove the inspection script extracts no amounts.
SENTINEL = '987654321.1234'


@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class LegacyTransitionRehearsal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-legacy-rehearsal-')
        cls.dir = Path(cls.tmp.name)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            cls.port = sock.getsockname()[1]
        cls.started = False
        subprocess.run([cls.exe('initdb'), '-D', str(cls.dir / 'pg'), '-U', 'offline_admin', '-A', 'trust',
                        '--no-locale', '-E', 'UTF8'], check=True, capture_output=True, env=cls.env, timeout=90)
        subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.dir / 'pg'), '-l', str(cls.dir / 'pg.log'),
                        '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=90)
        cls.started = True

    @classmethod
    def tearDownClass(cls):
        if cls.started:
            subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.dir / 'pg'), '-m', 'fast', '-w', 'stop'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=90)
        cls.tmp.cleanup()

    @staticmethod
    def exe(name):
        return str(Path(BIN) / (name + '.exe'))

    def psql(self, text=None, db='finance_rehearsal', role=None, files=(), user='offline_admin', fail=False):
        args = [self.exe('psql'), '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', str(self.port),
                '-U', user, '-d', db]
        if role:
            args += ['-c', f'SET ROLE {role}']
        for f in files:
            args += ['-f', str(f)]
        if text is not None:
            args += ['-c', text]
        r = subprocess.run(args, text=True, capture_output=True, env=self.env, timeout=120)
        if fail:
            self.assertNotEqual(r.returncode, 0, 'expected failure: ' + (text or str(files)))
            return r.stderr
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def fingerprint(self, db):
        """Everything that must survive the transition untouched."""
        q = lambda s: self.psql(s, db=db)
        legacy = {}
        for t in LEGACY:
            rel = f"'finance.{t}'::regclass"
            legacy[t] = {
                'rows': q(f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) || '/' || count(*) FROM finance.{t} x"),
                'owner_acl': q(f"SELECT pg_get_userbyid(relowner) || '|' || coalesce(relacl::text, '') FROM pg_class WHERE oid = {rel}"),
                'constraints': q(f"SELECT string_agg(conname || ':' || pg_get_constraintdef(oid), ';' ORDER BY conname) FROM pg_constraint WHERE conrelid = {rel}"),
                'indexes': q(f"SELECT string_agg(indexdef, ';' ORDER BY indexname) FROM pg_indexes WHERE schemaname = 'finance' AND tablename = '{t}'"),
                'columns': q(f"SELECT string_agg(attname || ':' || format_type(atttypid, atttypmod) || ':' || attnotnull, ',' ORDER BY attnum) FROM pg_attribute WHERE attrelid = {rel} AND attnum > 0 AND NOT attisdropped"),
            }
        phase1 = q("SELECT (SELECT count(*) FROM finance.job_master) || '/' || (SELECT count(*) FROM finance.classification) || '/' || "
                   "(SELECT count(*) FROM ops.sync_run WHERE domain IN ('JOB','CLASSIFICATION'))")
        privilege = lambda table, kind: f"has_table_privilege('finance_writer','{table}','{kind}')::text"
        writer = q('SELECT ' + ' || '.join(privilege(t, k) for t, k in (('ops.sync_run', 'SELECT'), ('ops.sync_run', 'INSERT'), ('ops.sync_run', 'UPDATE'),
                                                                        ('finance.ledger_account', 'SELECT'), ('finance.ledger_account', 'INSERT'))))
        writer = writer.replace('true', 't').replace('false', 'f')
        return {'legacy': legacy, 'phase1': phase1, 'writer_privileges': writer}

    def inventory(self, db):
        return self.psql("SELECT (SELECT string_agg(n.nspname || '.' || c.relname || ':' || c.relkind::text, ',' ORDER BY n.nspname, c.relname) "
                         "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('ops','stage','finance') "
                         "AND c.relkind IN ('r','v','m','S','p')) || ' ## ' || coalesce((SELECT string_agg(p.oid::regprocedure::text, ',' ORDER BY p.oid::regprocedure::text) "
                         "FROM pg_proc p WHERE p.pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))), '')", db=db)

    def build_legacy_like_database(self):
        self.psql('CREATE DATABASE finance_rehearsal', db='postgres')
        self.psql("CREATE ROLE finance_writer LOGIN; CREATE ROLE rehearsal_reader NOLOGIN")
        self.psql(files=[ROOT / 'db/migrations/V001__finance_foundation.sql'])
        self.psql(files=[ROOT / 'tests/fixtures/legacy-v002-b61f0de.sql'])
        grants = (ROOT / 'db/grants_example.sql').read_text()
        phase1 = grants[:grants.index('-- Phase 2: apply only after V002')]
        phase1 = phase1.replace('t1_mule_writer', 'finance_writer').replace('finance_powerbi_reader', 'rehearsal_reader')
        self.psql(phase1)
        run = str(uuid.uuid4())
        self.psql(f"INSERT INTO ops.sync_run(run_id,domain,status) VALUES('{run}','JOB','RUNNING'); "
                  f"INSERT INTO finance.ledger_account(ledger_name,account_number_internal,account_number_external,chart_name,job_number,status,last_run_id) VALUES "
                  f"('27JLACT','LEG1','27-10001-0001-001','JOBCHRT2','10001','A','{run}'),('27JLACT','LEG2','27-10002-0001-001','JOBCHRT2','10002','I',NULL),"
                  f"('27JLBUDA','LEG1','27-10001-0001-001','JOBCHRT2','10001','A',NULL); "
                  f"INSERT INTO finance.ledger_period_balance(ledger_name,account_number_internal,financial_year,period_sequence_number,source_period,cumulative_balance,debit,credit,units1,units2,as_at,last_run_id) "
                  f"VALUES('27JLACT','LEG1',2027,1,'1',{SENTINEL},1.5,0,0,0,now(),'{run}'),('27JLACT','LEG1',2027,2,'2',-5.25,0,5.25,0,0,now(),NULL); "
                  f"INSERT INTO finance.commitment_snapshot(as_at,ledger_name,account_number_internal,amount,source_context) VALUES(now(),'27JLACT','LEG1',77.7,'synthetic'),(now(),'27JLBUDA','LEG1',1,NULL);")

    def test_rehearsal(self):
        self.build_legacy_like_database()
        before = self.fingerprint('finance_rehearsal')
        inventory_before = self.inventory('finance_rehearsal')
        self.assertNotIn('ledger_run', inventory_before)
        self.assertEqual(before['writer_privileges'], 'tttff')   # Phase 1 writer: sync_run S/I/U; no access to legacy ledger
        self.assertEqual(before['legacy']['ledger_account']['rows'].split('/')[1], '3')

        # 1. Backup (custom format) before anything changes; hash it.
        backup = self.dir / 'pre-migration.dump'
        subprocess.run([self.exe('pg_dump'), '-h', '127.0.0.1', '-p', str(self.port), '-U', 'offline_admin',
                        '-d', 'finance_rehearsal', '-Fc', '-f', str(backup)], check=True, capture_output=True, env=self.env, timeout=120)
        backup_hash = hashlib.sha256(backup.read_bytes()).hexdigest()
        self.assertTrue(re.fullmatch('[0-9a-f]{64}', backup_hash))

        # 2. Read-only inspection script: one result grid, correct facts, no amounts, no writes.
        inspection = self.psql(files=[ROOT / 'db/inspection/legacy-ledger-readonly-inspection.sql'])
        self.assertIn('05 legacy content|finance.ledger_account rows|3', inspection)
        self.assertIn('05 legacy content|finance.commitment_snapshot rows|2', inspection)
        self.assertIn('11 phase2-3 objects|ops.ledger_run|absent', inspection)
        self.assertIn("CLASSIFICATION", inspection)                  # the V001 domain constraint is reported
        self.assertNotIn('LEDGER_PAIR', inspection)
        self.assertNotIn(SENTINEL, inspection)
        self.assertNotIn('77.7', inspection)
        self.assertGreater(len(inspection.splitlines()), 40)
        self.assertEqual(self.fingerprint('finance_rehearsal'), before)   # inspection changed nothing
        # The script leaves its session read-only: a write issued afterwards in the same session is refused.
        stderr = self.psql("CREATE TABLE finance.must_fail(x int)", files=[ROOT / 'db/inspection/legacy-ledger-readonly-inspection.sql'], fail=True)
        self.assertIn('read-only transaction', stderr)
        self.assertEqual(self.psql("SELECT to_regclass('finance.must_fail') IS NULL"), 't')

        # 3. Preflight fails closed while the owner has not been prepared (and for a superuser).
        stderr = self.psql(files=[ROOT / 'db/transition/P001_preflight_assertions.sql'], fail=True)
        self.assertIn('preflight FAILED', stderr)

        # 4. DBA preparation: legacy objects untouched, writer privileges unchanged, only sync_run ownership moves.
        self.psql(files=[ROOT / 'db/transition/P000_dba_prepare_migration_owner.sql'])
        prepared = self.fingerprint('finance_rehearsal')
        self.assertEqual(prepared, before)
        self.assertEqual(self.psql("SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'ops.sync_run'::regclass"), 'finance_migration_owner')
        self.psql(files=[ROOT / 'db/transition/P000_dba_prepare_migration_owner.sql'])      # re-run is safe
        self.assertEqual(self.fingerprint('finance_rehearsal'), before)

        # 5. Preflight passes as the owner; migrations + Phase 2/3-only grants (roles substituted as the DBA would).
        grants = (ROOT / 'db/grants_ledger.sql').read_text().replace('t1_mule_writer', 'finance_writer').replace('finance_powerbi_reader', 'rehearsal_reader')
        grants_file = self.dir / 'grants_ledger_actual_roles.sql'
        grants_file.write_text(grants)
        self.assertNotIn('GRANT SELECT ON finance.v_ledger', grants)      # reader access is a separately approved file
        reader_file = self.dir / 'grants_ledger_reader_actual_role.sql'
        reader_file.write_text((ROOT / 'db/grants_ledger_reader.sql').read_text().replace('finance_reader', 'rehearsal_reader'))
        migrate = [ROOT / 'db/transition/P001_preflight_assertions.sql', ROOT / 'db/migrations/V002__future_ledger_grain.sql',
                   ROOT / 'db/migrations/V003__ledger_stage_validate_and_controlled_publish.sql', grants_file, reader_file]
        self.psql(role='finance_migration_owner', files=migrate)

        # 6. Verify: legacy untouched; new objects owned by the dedicated owner; coexistence by name.
        after = self.fingerprint('finance_rehearsal')
        self.assertEqual(after['legacy'], before['legacy'])
        self.assertEqual(after['phase1'], before['phase1'])
        self.assertEqual(after['writer_privileges'], before['writer_privileges'])
        new_relations = ['ops.ledger_run', 'ops.ledger_event', 'stage.ledger_enumeration', 'stage.ledger_account', 'stage.ledger_balance_receipt',
                         'stage.ledger_period_balance', 'finance.ledger_generation', 'finance.ledger_snapshot_account',
                         'finance.ledger_snapshot_balance', 'finance.ledger_current', 'finance.v_ledger_history', 'finance.v_ledger_current']
        listed = ','.join(f"'{r}'" for r in new_relations)
        self.assertEqual(self.psql(f"SELECT string_agg(DISTINCT pg_get_userbyid(relowner), ',') FROM pg_class WHERE oid = ANY(ARRAY[{listed}]::regclass[])"),
                         'finance_migration_owner')
        self.assertEqual(self.psql("SELECT string_agg(DISTINCT pg_get_userbyid(proowner), ',') FROM pg_proc WHERE proname LIKE 'ledger\_%' "
                                   "AND pronamespace IN (SELECT oid FROM pg_namespace WHERE nspname IN ('ops','stage','finance'))"), 'finance_migration_owner')
        self.assertEqual(self.psql("SELECT string_agg(DISTINCT pg_get_userbyid(c.relowner), ',') FROM pg_class c WHERE c.oid IN "
                                   "('finance.ledger_account'::regclass,'finance.ledger_period_balance'::regclass,'finance.commitment_snapshot'::regclass)"), 'offline_admin')
        for statement in ("SELECT * FROM stage.ledger_account", "SELECT * FROM finance.ledger_snapshot_balance",
                          "SELECT * FROM finance.ledger_account", "SELECT * FROM finance.commitment_snapshot"):
            self.psql(statement, role='finance_writer', fail=True)
            self.psql(statement, role='rehearsal_reader', fail=True)
        self.psql("SELECT finance.ledger_publish(gen_random_uuid())", role='finance_writer', fail=True)

        # 7. Synthetic end-to-end ledger run as the writer, alongside the legacy tables: stage, validate, publish.
        accounts = json.loads((ROOT / 'tests/fixtures/ledger-accounts.json').read_text(), parse_float=Decimal)
        balances = json.loads((ROOT / 'tests/fixtures/ledger-balances.json').read_text(), parse_float=Decimal)
        run = str(uuid.uuid4())
        w = lambda sql: self.psql(sql, role='finance_writer')
        w(f"SELECT ops.ledger_begin('{run}','TEST','','27JLACT','27JLBUDA',1,100,0,false)")
        for ledger in accounts:
            for status in 'AI':
                w(f"SELECT stage.ledger_accounts('{run}',{literal(ledger)},{literal(status)},{literal(body(accounts[ledger][status]))}::jsonb)")
            requested = [{'LedgerName': ledger, 'AccountNumber': a['AccountNumberInternal']} for a in accounts[ledger]['A']['Items'][0]['LedgerAccounts']]
            w(f"SELECT stage.ledger_balances('{run}',{literal(body(requested))}::jsonb,{literal(body(balances[ledger]))}::jsonb)")
        self.psql(f"SELECT finance.ledger_publish_staged('{run}')", role='finance_writer', fail=True)    # no validation receipt yet
        self.assertFalse(json.loads(w(f"SELECT ops.ledger_stage_validate('{run}')"))['published'])
        self.assertEqual(self.psql(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id = '{run}'"), '0')
        w(f"SELECT finance.ledger_publish_staged('{run}')")
        self.assertEqual(self.psql(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id = '{run}'"), '1')
        self.assertEqual(self.psql(f"SELECT count(*) FROM finance.v_ledger_current WHERE run_id = '{run}'", role='rehearsal_reader'), '8')
        self.assertEqual(self.fingerprint('finance_rehearsal')['legacy'], before['legacy'])      # still untouched

        # 8. Re-application guard: preflight refuses an already migrated database.
        stderr = self.psql(role='finance_migration_owner', files=[ROOT / 'db/transition/P001_preflight_assertions.sql'], fail=True)
        self.assertIn('already exists', stderr)
        self.assertIn('V002 may already be applied', stderr)

        # 9. Restore rehearsal: the PRE-migration backup restores to the exact baseline in an isolated database.
        self.psql('CREATE DATABASE finance_restore_check', db='postgres')
        subprocess.run([self.exe('pg_restore'), '-h', '127.0.0.1', '-p', str(self.port), '-U', 'offline_admin',
                        '-d', 'finance_restore_check', '--exit-on-error', str(backup)], check=True, capture_output=True, env=self.env, timeout=120)
        restored = self.fingerprint('finance_restore_check')
        self.assertEqual(restored['legacy'], before['legacy'])
        self.assertEqual(restored['phase1'], before['phase1'])
        self.assertEqual(restored['writer_privileges'], before['writer_privileges'])
        self.assertEqual(self.inventory('finance_restore_check'), inventory_before)
        self.assertEqual(self.psql("SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'ops.sync_run'::regclass", db='finance_restore_check'), 'offline_admin')

        # 10. Failure injection: a conflicting object makes V002 fail part-way; the migration transaction rolls
        # back completely (nothing new, V001 constraint intact, legacy untouched). Preflight would have stopped it.
        self.psql(files=[ROOT / 'db/transition/P000_dba_prepare_migration_owner.sql'], db='finance_restore_check')
        self.psql('CREATE TABLE ops.ledger_event (injected int)', db='finance_restore_check')
        stderr = self.psql(role='finance_migration_owner', db='finance_restore_check',
                           files=[ROOT / 'db/transition/P001_preflight_assertions.sql'], fail=True)
        self.assertIn('ops.ledger_event already exists', stderr)
        self.psql(role='finance_migration_owner', db='finance_restore_check',
                  files=[ROOT / 'db/migrations/V002__future_ledger_grain.sql'], fail=True)    # bypass the guard on purpose
        self.assertEqual(self.psql("SELECT to_regclass('ops.ledger_run') IS NULL AND to_regclass('finance.ledger_generation') IS NULL "
                                   "AND to_regclass('stage.ledger_account') IS NULL", db='finance_restore_check'), 't')
        self.assertIn('CLASSIFICATION', self.psql("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'sync_run_domain_check'", db='finance_restore_check'))
        self.assertNotIn('LEDGER_PAIR', self.psql("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'sync_run_domain_check'", db='finance_restore_check'))
        self.assertEqual(self.fingerprint('finance_restore_check')['legacy'], before['legacy'])
        self.assertEqual(self.psql("SELECT count(*) FROM pg_class WHERE relname = 'ledger_event' AND relnamespace = 'ops'::regnamespace", db='finance_restore_check'), '1')

        # 11. The original design-only V002 must never be re-run: it is idempotent (IF NOT EXISTS) but is not part of the plan.
        self.assertNotIn('LEDGER_PAIR', (ROOT / 'tests/fixtures/legacy-v002-b61f0de.sql').read_text())


if __name__ == '__main__':
    unittest.main()
