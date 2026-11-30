"""RaaS TEST ingestion schema (V004) in a NEW disposable PostgreSQL cluster. Set FINANCE_OFFLINE_PG_BIN to enable.
Synthetic data only: no TechnologyOne request, no existing database, no Finance sign-off."""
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

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get('FINANCE_OFFLINE_PG_BIN')
LEDGERS = ('27JLACT', '27JLBUDA')
NUMS = ('AMOUNT', 'UNITS', 'AMOUNT2', 'UNITS2', 'CONTRACTCOMMITMENTAMOUNT1', 'RECEIVEDPURCHASEORDERCOMMITMEN',
        'EXPENSECOMMITMENTAMOUNT1', 'PURCHASEORDERCOMMITMENTAMOUNT1', 'PURCHASEREQUISITIONCOMMITMENTA', 'REVENUECOMMITMENTAMOUNT1')


def lit(v):
    return "'" + str(v).replace("'", "''") + "'"


def row(ledger='27JLACT', account='000001', period=0, amount='1.50', job='10001', **over):
    """One synthetic 31-field row. Number fields are given as text and emitted as bare JSON numbers (never floats).
    A value that already starts with a quote or is 'null' is emitted verbatim so tests can send the wrong JSON type."""
    r = {'LEDGERNAME': ledger, 'INTERNALACCOUNT': account, 'ACCOUNTSHORTDESCRIPTION': 'Capital', 'PERIOD': period,
         'AMOUNT': amount, 'UNITS': '0.0', 'CONTRACTCOMMITMENTAMOUNT1': '0.0', 'RECEIVEDPURCHASEORDERCOMMITMEN': '0.0',
         'EXPENSECOMMITMENTAMOUNT1': '0.0', 'PURCHASEORDERCOMMITMENTAMOUNT1': '0.0', 'PURCHASEREQUISITIONCOMMITMENTA': '0.0',
         'REVENUECOMMITMENTAMOUNT1': '0.0', 'ACCOUNT': '01-%s-0002-003' % job, 'ACCOUNTDESCRIPTION': 'Synthetic account',
         'CHARTNAME': 'JOBCHRT2', 'LEDGERACCOUNTSTATUS': 'A', 'SECTION': '01', 'JOB': job, 'ACCOUNTTYPE': '3',
         'NATURALACCOUNTCOMPONENT': '0002', 'JOBDESCRIPTION': 'Synthetic job', 'DIRECTORATE': '3',
         'DIRECTORATEDESCRIPTION': 'Dir', 'PROGRAM': '14', 'PROGRAMDESCRIPTION': 'Prog', 'SUBPROGRAM': '148',
         'SUBPROGRAMDESCRIPTION': 'Sub', 'JOBCLASSIFICATION': 'C099', 'JOBCLASSIFICATIONDESCRIPTION': 'Significant Projects',
         'AMOUNT2': '2.50', 'UNITS2': '0.0'}
    r.update(over)
    return r


def body(rows):
    out = []
    for r in rows:
        parts = []
        for k, v in r.items():
            if k == 'PERIOD' or k in NUMS:
                parts.append('%s:%s' % (json.dumps(k), v))
            else:
                parts.append('%s:%s' % (json.dumps(k), json.dumps(v)))
        out.append('{' + ','.join(parts) + '}')
    return '[' + ','.join(out) + ']'


@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class RaasIngestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-raas-offline-')
        cls.directory = Path(cls.tmp.name)
        cls.data = cls.directory / 'cluster'
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
        cls.env['PGCONNECT_TIMEOUT'] = '5'
        cls.exe = lambda name: str(Path(BIN) / (name + ('.exe' if os.name == 'nt' else '')))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            cls.port = sock.getsockname()[1]
        cls.started = False
        try:
            subprocess.run([cls.exe('initdb'), '-D', str(cls.data), '-U', 'offline_admin', '-A', 'trust', '--no-locale', '-E', 'UTF8'],
                           check=True, capture_output=True, text=True, env=cls.env, timeout=90)
            subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-l', str(cls.directory / 'server.log'),
                            '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=90)
            cls.started = True
            cls.sql('CREATE ROLE migration_owner NOLOGIN; CREATE ROLE t1_mule_writer NOLOGIN; '
                    'CREATE ROLE finance_powerbi_reader NOLOGIN; GRANT CREATE ON DATABASE postgres TO migration_owner;', role=None)
            for name in ['V001__finance_foundation.sql', 'V002__future_ledger_grain.sql',
                         'V003__ledger_stage_validate_and_controlled_publish.sql']:
                cls.sql((ROOT / 'db/migrations' / name).read_text(), role='migration_owner')
            cls.sql((ROOT / 'db/grants_example.sql').read_text(), role='migration_owner')
            cls.before = cls.fingerprint()
            cls.sql((ROOT / 'db/migrations/V004__raas_test_ingestion_isolated.sql').read_text(), role='migration_owner')
            cls.sql((ROOT / 'db/grants_raas.sql').read_text(), role='migration_owner')
        except Exception:
            cls.stop()
            raise

    @classmethod
    def stop(cls):
        if cls.started:
            r = subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-m', 'fast', '-w', 'stop'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=90)
            if r.returncode and (cls.data / 'postmaster.pid').exists():
                raise RuntimeError('Disposable cluster did not stop; directory preserved: ' + str(cls.directory))
            cls.started = False
        cls.tmp.cleanup()

    @classmethod
    def tearDownClass(cls):
        cls.stop()

    @classmethod
    def sql(cls, text, role='t1_mule_writer', fail=False):
        prefix = 'SET ROLE ' + role + ';\n' if role else ''
        r = subprocess.run([cls.exe('psql'), '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', str(cls.port),
                            '-U', 'offline_admin', '-d', 'postgres'], input=prefix + text, text=True, capture_output=True,
                           env=cls.env, timeout=120)
        if fail:
            if r.returncode == 0:
                raise AssertionError('Expected SQL rejection: ' + text[:200])
            return r.stderr
        if r.returncode:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    @classmethod
    def fingerprint(cls):
        """Everything V001-V003 created in ops/stage/finance: columns, functions (with ACLs), constraints, triggers, views, relation ACLs."""
        return cls.sql(r"""SELECT md5(string_agg(x, '|' ORDER BY x)) FROM (
          SELECT 'c:'||table_schema||'.'||table_name||'.'||column_name||':'||data_type||':'||is_nullable AS x
            FROM information_schema.columns WHERE table_schema IN ('ops','stage','finance')
          UNION ALL SELECT 'f:'||p.oid::regprocedure::text||md5(pg_get_functiondef(p.oid))||coalesce(p.proacl::text,'') FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname IN ('ops','stage','finance')
          UNION ALL SELECT 'k:'||conrelid::regclass::text||conname||pg_get_constraintdef(oid) FROM pg_constraint
            WHERE connamespace::regnamespace::text IN ('ops','stage','finance')
          UNION ALL SELECT 't:'||tgrelid::regclass::text||tgname FROM pg_trigger WHERE NOT tgisinternal
            AND tgrelid::regclass::text ~ '^(ops|stage|finance)[.]'
          UNION ALL SELECT 'v:'||schemaname||'.'||viewname||md5(definition) FROM pg_views WHERE schemaname IN ('ops','stage','finance')
          UNION ALL SELECT 'a:'||c.oid::regclass::text||coalesce(c.relacl::text,'') FROM pg_class c
            WHERE c.relnamespace::regnamespace::text IN ('ops','stage','finance')
        ) s;""", role=None)

    # ---------------------------------------------------------------- helpers
    def begin(self, environment='TEST', ledgers=LEDGERS, min_accounts=1, ratio='0', maxrows=5000):
        run = str(uuid.uuid4())
        self.sql("SELECT raas.run_begin('%s',%s,'COGFinanceLedgerExtractionTest','31-field',ARRAY[%s]::text[],%d,%d,%s,'{}'::jsonb);" % (
            run, lit(environment), ','.join(lit(x) for x in ledgers), maxrows, min_accounts, ratio))
        return run

    def chunk(self, run, no, rows, fail=False):
        return self.sql("SELECT raas.stage_chunk('%s',%d,%s::jsonb);" % (run, no, lit(rows if isinstance(rows, str) else body(rows))), fail=fail)

    def complete(self, run, total, messages='[]', fail=False):
        return self.sql("SELECT raas.run_complete('%s',%s,'key-1',%s::jsonb,3171408,208178250,'gzip',11094,'{\"mule\":true}'::jsonb)::text;" % (
            run, 'NULL' if total is None else total, lit(messages)), fail=fail)

    def own(self, text):
        return self.sql(text, role='migration_owner')

    def dataset(self):
        rows = []
        for ledger in LEDGERS:
            for acct in ('000001', '000002'):
                for p in (0, 1, 2):
                    rows.append(row(ledger, acct, p, '10.01' if p == 0 else '-0.30'))
        return rows

    # ---------------------------------------------------------------- tests
    def test_existing_objects_are_unchanged_by_v004(self):
        self.assertEqual(self.fingerprint(), self.before)

    def test_happy_path_exact_values_text_and_sealing(self):
        run = self.begin(ledgers=('27JLACT',))
        rows = [row(amount='-12345678901234567890.123456789', account='0000123', AMOUNT2='0.000000000000000001', SECTION='00',
                    JOB='00123', ACCOUNT='00-00123-0002-003'), row(account='000002', period=1)]
        self.assertEqual(self.chunk(run, 1, rows), '2')
        self.assertEqual(self.own("SELECT amount::text||'|'||amount2::text FROM raas.period_balance WHERE account_number_internal='0000123';"),
                         '-12345678901234567890.123456789|0.000000000000000001')
        self.assertEqual(self.own("SELECT section||'|'||job||'|'||account_number_internal FROM raas.account WHERE account_number_internal='0000123';"),
                         '00|00123|0000123')
        v = json.loads(self.complete(run, 2))
        self.assertEqual((v['stagedRows'], v['accounts'], v['chunks'], v['published'], v['promotionStatus']), (2, 2, 1, False, 'NOT_PROMOTED'))
        self.assertEqual(self.own("SELECT status||'|'||promotion_status||'|'||wire_bytes||'|'||decoded_bytes||'|'||content_encoding FROM raas.run WHERE run_id='%s';" % run),
                         'VALIDATED|NOT_PROMOTED|3171408|208178250|gzip')
        self.assertEqual(json.loads(self.complete(run, 2))['stagedRows'], 2)   # replay of a sealed run returns the receipt

    def test_chunks_in_order_with_provenance_and_derived_view(self):
        run = self.begin()
        data = self.dataset()
        self.chunk(run, 1, data[:5]); self.chunk(run, 2, data[5:9]); self.chunk(run, 3, data[9:])
        self.complete(run, len(data))
        self.assertEqual(self.own("SELECT string_agg(chunk_no||':'||c, ',' ORDER BY chunk_no) FROM (SELECT chunk_no,count(*) c FROM raas.period_balance WHERE run_id='%s' GROUP BY 1) s;" % run), '1:5,2:4,3:3')
        self.assertEqual(self.own("SELECT derived_running_balance::text FROM raas.v_validated_period_derived WHERE run_id='%s' AND ledger_name='27JLACT' AND account_number_internal='000001' ORDER BY source_period;" % run).split('\n'),
                         ['10.01', '9.71', '9.41'])

    def test_only_test_environment_is_accepted(self):
        self.assertIn('TEST only', self.sql("SELECT raas.run_begin(gen_random_uuid(),'PROD','x','c',ARRAY['27JLACT'],10,1,0,'{}'::jsonb);", fail=True))
        err = self.sql("INSERT INTO raas.run(run_id,source_environment,source_label,contract_name,status,expected_ledgers,max_chunk_rows,min_accounts,min_previous_ratio) "
                       "VALUES(gen_random_uuid(),'PROD','x','c','STAGING',ARRAY['a'],1,1,0);", role='migration_owner', fail=True)
        self.assertIn('check', err)

    def test_contract_violations_reject_the_whole_chunk(self):
        for label, bad in (
                ('code as json number', row(SECTION=10)),
                ('amount as string', row(AMOUNT='"1.5"')),
                ('null amount', row(AMOUNT='null')),
                ('fractional period', row(PERIOD='1.5')),
                ('negative period', row(PERIOD='-1')),
                ('unexpected ledger', row(ledger='OTHER')),
                ('blank internal account', row(account=' ')),
        ):
            run = self.begin()
            err = self.chunk(run, 1, body([row(account='000009'), bad]), fail=True)
            self.assertTrue(err, label)
            self.assertEqual(self.own("SELECT count(*) FROM raas.period_balance WHERE run_id='%s';" % run), '0', label)
            self.assertEqual(self.own("SELECT count(*) FROM raas.chunk WHERE run_id='%s';" % run), '0', label)
        run = self.begin()
        missing = row(); del missing['UNITS2']
        self.chunk(run, 1, [missing], fail=True)
        extra = row(); extra['EXTRA'] = 'x'
        self.chunk(run, 1, [extra], fail=True)
        self.chunk(run, 1, '{"not":"an array"}', fail=True)
        self.chunk(run, 1, '[]', fail=True)

    def test_duplicate_identity_gap_and_replay(self):
        run = self.begin()
        self.chunk(run, 1, [row(), row(period=1)])
        self.assertIn('duplicate key', self.chunk(run, 2, [row(period=1)], fail=True))                       # across chunks
        self.assertIn('duplicate key', self.chunk(run, 2, [row(period=5), row(period=5)], fail=True))        # within a chunk
        self.assertIn('out of sequence', self.chunk(run, 3, [row(period=9)], fail=True))
        self.assertEqual(self.chunk(run, 1, [row(), row(period=1)]), '2')                                    # identical replay is a no-op
        self.assertIn('replay changed', self.chunk(run, 1, [row(), row(period=1, amount='9')], fail=True))
        self.assertEqual(self.own("SELECT count(*) FROM raas.period_balance WHERE run_id='%s';" % run), '2')

    def test_account_attributes_must_be_identical_on_every_period_row(self):
        run = self.begin()
        self.assertIn('differ between rows', self.chunk(run, 1, [row(), row(period=1, JOBDESCRIPTION='Other')], fail=True))
        self.chunk(run, 1, [row(), row(period=1, CONTRACTCOMMITMENTAMOUNT1='0.00')])          # 0.0 vs 0.00: same value, accepted
        self.assertIn('differ across periods', self.chunk(run, 2, [row(period=2, PURCHASEORDERCOMMITMENTAMOUNT1='1.00')], fail=True))
        self.assertIn('differ across periods', self.chunk(run, 2, [row(period=2, JOBCLASSIFICATIONDESCRIPTION='IT')], fail=True))
        self.assertEqual(self.own("SELECT count(*) FROM raas.period_balance WHERE run_id='%s';" % run), '2')

    def test_completion_checks_then_fail_is_final(self):
        run = self.begin()
        self.chunk(run, 1, self.dataset())
        self.assertIn('declared total', self.complete(run, 99, fail=True))
        self.assertIn('Declared total', self.complete(run, None, fail=True))
        self.assertIn('messages', self.complete(run, 12, messages='[{"Code":"CPM0014"}]', fail=True))
        self.assertEqual(self.own("SELECT status FROM raas.run WHERE run_id='%s';" % run), 'STAGING')   # failed checks do not seal
        self.assertEqual(self.sql("SELECT raas.run_fail('%s','RAAS:VALIDATION_FAILED');" % run), 't')
        self.assertEqual(self.sql("SELECT raas.run_fail('%s','RAAS:AGAIN');" % run), 'f')
        self.assertEqual(self.own("SELECT status||'|'||error_code FROM raas.run WHERE run_id='%s';" % run), 'FAILED|RAAS:VALIDATION_FAILED')
        self.assertIn('not open', self.chunk(run, 2, [row(period=9)], fail=True))
        self.assertIn('not open', self.complete(run, 12, fail=True))

    def test_missing_expected_ledger_and_account_floor_are_rejected(self):
        run = self.begin()
        self.chunk(run, 1, [row()])
        self.assertIn('no rows', self.complete(run, 1, fail=True))
        run = self.begin(min_accounts=5)
        self.chunk(run, 1, self.dataset())
        self.assertIn('floor', self.complete(run, 12, fail=True))

    def test_account_count_decrease_against_previous_validated_run(self):
        first = self.begin()
        self.chunk(first, 1, self.dataset()); self.complete(first, 12)
        run = self.begin(ratio='0.80')
        self.chunk(run, 1, [row(), row('27JLBUDA')])
        self.assertIn('decreased', self.complete(run, 2, fail=True))

    def test_sealed_facts_and_runs_are_immutable_even_for_the_owner(self):
        run = self.begin(ledgers=('27JLACT',))
        self.chunk(run, 1, [row()]); self.complete(run, 1)
        for stmt in ("UPDATE raas.period_balance SET amount=0;", "DELETE FROM raas.period_balance;", "TRUNCATE raas.period_balance;",
                     "UPDATE raas.account SET job='x';", "DELETE FROM raas.account;", "UPDATE raas.chunk SET row_count=9;",
                     "DELETE FROM raas.chunk;", "UPDATE raas.run SET status='STAGING';", "DELETE FROM raas.run;", "TRUNCATE raas.run;",
                     "UPDATE raas.run SET promotion_status='PROMOTED';"):
            self.sql(stmt, role='migration_owner', fail=True)

    def test_privileges_writer_executes_only_and_reader_sees_nothing(self):
        for stmt in ("SELECT * FROM raas.account;", "INSERT INTO raas.run(run_id) VALUES(gen_random_uuid());", "SELECT * FROM raas.run;",
                     "SELECT * FROM raas.v_validated_period_derived;", "SELECT raas.run_open(gen_random_uuid());"):
            self.sql(stmt, fail=True)
        for stmt in ("SELECT * FROM raas.account;", "SELECT raas.run_begin(gen_random_uuid(),'TEST','x','c',ARRAY['a'],1,1,0,'{}'::jsonb);",
                     "SELECT * FROM raas.v_validated_period_derived;"):
            self.sql(stmt, role='finance_powerbi_reader', fail=True)
        self.assertEqual(self.own("SELECT has_schema_privilege('finance_powerbi_reader','raas','USAGE')::text||has_table_privilege('finance_powerbi_reader','raas.run','SELECT')::text"), 'falsefalse')

    def test_no_promotion_path_exists_and_current_pointer_is_untouched(self):
        self.assertEqual(self.own(r"SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='raas' AND p.prokind='f' AND "
                                  r"(pg_get_functiondef(p.oid) ~* 'insert\s+into\s+finance' OR pg_get_functiondef(p.oid) ~* 'update\s+finance' "
                                  r"OR pg_get_functiondef(p.oid) ~* 'delete\s+from\s+finance');"), '0')
        state = "SELECT (SELECT count(*) FROM finance.ledger_generation)||'|'||(SELECT count(*) FROM finance.ledger_current)||'|'||(SELECT count(*) FROM finance.ledger_snapshot_balance)"
        before = self.own(state)
        run = self.begin(ledgers=('27JLACT',))
        self.chunk(run, 1, [row()]); self.complete(run, 1)
        self.assertEqual(self.own(state), before)

    def test_compare_with_snapshot_counts_only(self):
        # Seed job/classification reference data, then publish a synthetic generation the existing way (owner only).
        ref = '00000000-0000-0000-0000-0000000000a1'
        self.own("INSERT INTO ops.sync_run(run_id,domain,status,finished_at) VALUES('%s','JOB','SUCCEEDED',clock_timestamp());" % ref)
        self.own("INSERT INTO finance.job_master(chart_name,job_number,account_pattern,description,short_description,status,classification_code,"
                 "selection_code2,selection_code3,last_run_id,row_hash) VALUES "
                 "('JOBCHRT2','10001','**-10001-****-***','Synthetic job','sj','A','C099','','','%s','h1'),"
                 "('JOBCHRT2','10002','**-10002-****-***','Older job text','sj','A','C099','','','%s','h2');" % (ref, ref))
        self.own("INSERT INTO finance.classification(selection_type,selection_code,description,full_description,status,last_run_id,row_hash) "
                 "VALUES('JBCLASS','C099','Sig. Proj','Significant Projects','A','%s','h');" % ref)
        snap = str(uuid.uuid4())
        self.own("SELECT ops.ledger_begin('%s','TEST','','27JLACT','27JLBUDA',1,100,0,false);" % snap)
        for ledger in LEDGERS:
            for status in ('A', 'I'):
                items = [] if status == 'I' else [
                    {'LedgerName': ledger, 'Status': 'A', 'ChartName': 'JOBCHRT2', 'AccountNumberInternal': a,
                     'AccountNumberExternal': '01-%s-0002-003' % j, 'AccountName': 'Capital', 'AccountName2': '',
                     'BalanceUnits1': 0, 'BalanceAmount1': 0, 'CommitmentTotal': 0, 'TotalBalance': 0}
                    for a, j in (('000001', '10001'), ('000002', '10002'))]
                resp = json.dumps({'Items': [{'LedgerName': ledger, 'LedgerAccounts': items, 'Messages': []}], 'Messages': []})
                self.own("SELECT stage.ledger_accounts('%s',%s,%s,%s::jsonb);" % (snap, lit(ledger), lit(status), lit(resp)))
            items, req = [], []
            for a in ('000001', '000002'):
                ps, bal = [], Decimal(0)
                for p in (0, 1):
                    amount = Decimal('10.01') if p == 0 else Decimal('-0.30')
                    bal += amount
                    ps.append({'LedgerName': ledger, 'AccountNumber': a, 'Period': p, 'PeriodSequenceNumber': 100 + p,
                               'Balance': '@%s@' % bal, 'Debit': '@%s@' % (amount if amount > 0 else 0),
                               'Credit': '@%s@' % (-amount if amount < 0 else 0), 'Balance2': '@%s@' % (bal * 2),
                               'Debit2': '@%s@' % (amount * 2 if amount > 0 else 0), 'Credit2': '@%s@' % (-amount * 2 if amount < 0 else 0),
                               'Units1': 0, 'Units2': 0})
                items.append({'LedgerName': ledger, 'AccountNumber': a, 'PeriodBalances': ps, 'Messages': []})
                req.append({'LedgerName': ledger, 'AccountNumber': a})
            txt = re.sub(r'"@(-?[0-9.]+)@"', r'\1', json.dumps({'Items': items, 'Messages': []}))
            self.own("SELECT stage.ledger_balances('%s',%s::jsonb,%s::jsonb);" % (snap, lit(json.dumps(req)), lit(txt)))
        self.own("SELECT ops.ledger_stage_validate('%s');" % snap)
        self.own("SELECT finance.ledger_publish('%s');" % snap)
        snapshot_rows = self.own("SELECT count(*) FROM finance.ledger_snapshot_balance;")
        rows = []
        for ledger in LEDGERS:
            for a, j in (('000001', '10001'), ('000002', '10002')):
                for p, amount in ((0, '10.01'), (1, '-0.30')):
                    rows.append(row(ledger, a, p, amount, job=j, AMOUNT2=str(Decimal(amount) * 2),
                                    JOBDESCRIPTION='Synthetic job' if j == '10001' else 'Newer job text'))
        run = self.begin()
        self.chunk(run, 1, rows); self.complete(run, len(rows))
        c = json.loads(self.sql("SELECT raas.compare_with_snapshot('%s','%s')::text;" % (run, snap)))
        self.assertEqual((c['raasRows'], c['snapshotRows'], c['matchedIdentities'], c['missingFromRaas'], c['unexpectedInRaas']), (8, 8, 8, 0, 0))
        self.assertEqual((c['amountEqualsDebitMinusCredit'], c['amount2EqualsDebit2MinusCredit2'], c['runningSumEqualsBalance'],
                          c['runningSum2EqualsBalance2'], c['unitsEqualUnits1'], c['units2EqualUnits2']), (8, 8, 8, 8, 8, 8))
        self.assertEqual((c['accountsRaas'], c['accountsSnapshot'], c['accountExternalEqual'], c['chartEqual'], c['statusEqual'], c['jobEqualsCandidate']),
                         (4, 4, 4, 4, 4, 4))
        # 10002 (two accounts) has a different job description; every account's classification description differs (short vs full).
        self.assertEqual((c['jobDescriptionDifferent'], c['classificationCodeDifferent'], c['classificationDescriptionDifferent']), (2, 0, 4))
        self.assertNotIn('000001', json.dumps(c))                                         # counts only
        self.assertEqual(self.own("SELECT count(*) FROM finance.ledger_snapshot_balance;"), snapshot_rows)   # snapshot unchanged
        self.sql("SELECT raas.compare_with_snapshot('%s','%s');" % (run, str(uuid.uuid4())), fail=True)
        self.sql("SELECT raas.compare_with_snapshot('%s','%s');" % (self.begin(), snap), fail=True)

    def test_post_migration_assertion_script_passes_and_detects_a_bad_grant(self):
        """db/validation/raas_post_migration_assertions.sql with the DBA role names substituted for this disposable cluster's roles."""
        text = (ROOT / 'db/validation/raas_post_migration_assertions.sql').read_text()
        text = text.replace('finance_migration_owner', 'migration_owner').replace('finance_writer', 't1_mule_writer').replace('finance_reader', 'finance_powerbi_reader')
        out = self.sql(text, role=None)
        lines = out.splitlines()
        self.assertTrue(lines[-1].startswith('SUMMARY|PASS|'), out)
        self.assertEqual([l for l in lines if '|FAIL|' in l], [])
        self.own('GRANT SELECT ON raas.account TO finance_powerbi_reader;')
        try:
            bad = self.sql(text, role=None)
            self.assertTrue(bad.splitlines()[-1].startswith('SUMMARY|FAIL|'), bad)
        finally:
            self.own('REVOKE SELECT ON raas.account FROM finance_powerbi_reader;')


if __name__ == '__main__':
    unittest.main()
