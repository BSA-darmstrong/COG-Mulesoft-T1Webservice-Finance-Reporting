"""Actual V001/V002 execution in a new disposable cluster; never uses an existing DB.
Set FINANCE_OFFLINE_PG_BIN to a local PostgreSQL bin directory to enable.
No TechnologyOne, network dependency, production credentials or Finance sign-off.
"""
import concurrent.futures
import copy
from decimal import Decimal
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get('FINANCE_OFFLINE_PG_BIN')

def literal(value):
    return "'" + str(value).replace("'", "''") + "'"

def body(value):
    # Decimal values remain JSON numbers, never float-rounded or string-coerced.
    text = json.dumps(value, default=lambda n: '__DECIMAL__' + str(n))
    import re
    return re.sub(r'"__DECIMAL__([^" ]+)"', r'\1', text)

@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class LedgerPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-phase2-offline-')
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
            subprocess.run([cls.exe('initdb'), '-D', str(cls.data), '-U', 'offline_admin',
                            '-A', 'trust', '--no-locale', '-E', 'UTF8'], check=True,
                           capture_output=True, text=True, env=cls.env, timeout=60)
            subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-l', str(cls.directory/'server.log'),
                            '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=60)
            cls.started = True
            cls.sql('CREATE ROLE migration_owner NOLOGIN; CREATE ROLE t1_mule_writer NOLOGIN; '
                    'CREATE ROLE finance_powerbi_reader NOLOGIN; GRANT CREATE ON DATABASE postgres TO migration_owner;', role=None)
            for name in ['V001__finance_foundation.sql', 'V002__future_ledger_grain.sql',
                         'V003__ledger_stage_validate_and_controlled_publish.sql']:
                cls.sql((ROOT/'db/migrations'/name).read_text(), role='migration_owner')
            cls.sql((ROOT/'db/grants_example.sql').read_text(), role='migration_owner')
        except Exception:
            cls.stop()
            raise

    @classmethod
    def stop(cls):
        if cls.started:
            result = subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-m', 'fast', '-w', 'stop'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=60)
            if result.returncode and (cls.data/'postmaster.pid').exists():
                raise RuntimeError('Disposable cluster did not stop; directory preserved: '+str(cls.directory))
            cls.started = False
        cls.tmp.cleanup()

    @classmethod
    def tearDownClass(cls):
        cls.stop()

    @classmethod
    def sql(cls, text, role='t1_mule_writer', fail=False):
        prefix = 'SET ROLE ' + role + ';\n' if role else ''
        r = subprocess.run([cls.exe('psql'), '-X', '-qAt', '-v', 'ON_ERROR_STOP=1',
                            '-h', '127.0.0.1', '-p', str(cls.port), '-U', 'offline_admin', '-d', 'postgres'],
                           input=prefix+text, text=True, capture_output=True, env=cls.env, timeout=30)
        if fail:
            if r.returncode == 0:
                raise AssertionError('Expected SQL rejection: '+text[:200])
            return r.stderr
        if r.returncode:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    def setUp(self):
        self.accounts = json.loads((ROOT/'tests/fixtures/ledger-accounts.json').read_text(), parse_float=Decimal)
        self.balances = json.loads((ROOT/'tests/fixtures/ledger-balances.json').read_text(), parse_float=Decimal)
        self.run = self.begin()

    def begin(self, environment='TEST', year='', ratio='0', empty=False):
        run = str(uuid.uuid4())
        self.sql(f"SELECT ops.ledger_begin('{run}',{literal(environment)},{literal(year)},'27JLACT','27JLBUDA',1,100,{ratio},{str(empty).lower()});")
        return run

    def enumerate(self, ledger, status='A', data=None, run=None, fail=False):
        data = data if data is not None else self.accounts[ledger][status]
        return self.sql(f"SELECT stage.ledger_accounts('{run or self.run}',{literal(ledger)},{literal(status)},{literal(body(data))}::jsonb);", fail=fail)

    def load(self, ledger, response=None, run=None, fail=False):
        requested = [{'LedgerName': ledger, 'AccountNumber': a['AccountNumberInternal']}
                     for a in self.accounts[ledger]['A']['Items'][0]['LedgerAccounts']]
        response = response if response is not None else self.balances[ledger]
        return self.sql(f"SELECT stage.ledger_balances('{run or self.run}',{literal(body(requested))}::jsonb,{literal(body(response))}::jsonb);", fail=fail)

    def ready(self, run=None):
        for ledger in self.accounts:
            for status in ['A','I']:
                self.enumerate(ledger,status,run=run)
            self.load(ledger,run=run)

    def publish(self, run=None, fail=False):
        # Direct finance.ledger_publish is an owner/DBA capability; the writer only has publish_staged.
        return self.sql(f"SELECT finance.ledger_publish('{run or self.run}');", fail=fail, role='migration_owner')

    def count(self, table, run=None):
        return int(self.sql(f"SELECT count(*) FROM {table} WHERE run_id='{run or self.run}';", role='migration_owner'))

    def test_reordered_response_and_exact_source_values(self):
        for ledger in self.accounts:
            for status in ['A','I']:
                self.enumerate(ledger,status)
            self.balances[ledger]['Items'].reverse()
            self.load(ledger)
        self.publish()
        self.assertEqual(self.count('finance.ledger_snapshot_balance'),8)
        row=self.sql(f"SELECT balance::text, balance2::text, units1::text, source_period,period_sequence_number,account_number_internal,raw_components[1],financial_year_label IS NULL FROM finance.v_ledger_current WHERE run_id='{self.run}' ORDER BY ledger_name,account_number_internal,source_period LIMIT 1;",role='finance_powerbi_reader')
        self.assertEqual(row,'-12345678901234567890.123456789|-33.123456|-4.125|0|100|000001|01|t')
        self.assertEqual(self.sql(f"SELECT bool_and((source_values->>'CommitmentTotal')::numeric=0 AND (source_values->>'TotalBalance')::numeric=-10.01) FROM finance.ledger_snapshot_account WHERE run_id='{self.run}';",role='migration_owner'),'t')
        self.assertEqual(self.sql(f"SELECT bool_and(to_jsonb(balance)=source_values->'Balance' AND to_jsonb(debit)=source_values->'Debit' AND to_jsonb(credit)=source_values->'Credit' AND to_jsonb(balance2)=source_values->'Balance2' AND to_jsonb(debit2)=source_values->'Debit2' AND to_jsonb(credit2)=source_values->'Credit2' AND to_jsonb(units1)=source_values->'Units1' AND to_jsonb(units2)=source_values->'Units2') FROM finance.ledger_snapshot_balance WHERE run_id='{self.run}';",role='migration_owner'),'t')

    def test_duplicate_account_and_status_scope_rejected_atomically(self):
        a=copy.deepcopy(self.accounts['27JLACT']['A']);a['Items'][0]['LedgerAccounts'].append(a['Items'][0]['LedgerAccounts'][0])
        self.enumerate('27JLACT',data=a,fail=True)
        self.assertEqual(self.count('stage.ledger_account'),0)
        a=copy.deepcopy(self.accounts['27JLACT']['A']);a['Items'][0]['LedgerAccounts'][0]['LedgerName']='27JLBUDA'
        self.enumerate('27JLACT',data=a,fail=True)

    def test_missing_duplicate_and_unexpected_batch_responses(self):
        self.enumerate('27JLACT');self.enumerate('27JLACT','I')
        data=copy.deepcopy(self.balances['27JLACT']);data['Items'].pop();self.load('27JLACT',data,fail=True)
        data=copy.deepcopy(self.balances['27JLACT']);data['Items'][1]=data['Items'][0];self.load('27JLACT',data,fail=True)
        data=copy.deepcopy(self.balances['27JLACT']);data['Items'][1]['AccountNumber']='UNKNOWN';self.load('27JLACT',data,fail=True)
        self.assertEqual(self.count('stage.ledger_balance_receipt'),0)
        self.assertEqual(self.count('stage.ledger_period_balance'),0)

    def test_unsealed_manifest_and_bad_period_identity(self):
        self.enumerate('27JLACT');self.load('27JLACT',fail=True)
        self.enumerate('27JLACT','I')
        data=copy.deepcopy(self.balances['27JLACT']);data['Items'][0]['PeriodBalances'][0]['AccountNumber']='WRONG'
        self.load('27JLACT',data,fail=True)
        self.assertEqual(self.count('stage.ledger_period_balance'),0)

    def test_either_ledger_failure_preserves_current_generation(self):
        self.ready();self.publish()
        for failed_ledger in ['27JLACT','27JLBUDA']:
            run=self.begin()
            good='27JLBUDA' if failed_ledger=='27JLACT' else '27JLACT'
            self.enumerate(good,run=run);self.enumerate(good,'I',run=run);self.load(good,run=run)
            self.publish(run,fail=True)
            self.sql(f"SELECT ops.ledger_fail('{run}','T1:AUTH_FAILURE');")
            self.assertEqual(self.count('finance.ledger_generation',run),0)
            current=self.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';",role='migration_owner')
            self.assertEqual(current,self.run)

    def test_missing_balance_blocks_publication(self):
        for ledger in self.accounts:
            self.enumerate(ledger);self.enumerate(ledger,'I')
        self.load('27JLACT');self.publish(fail=True)
        self.assertEqual(self.count('finance.ledger_generation'),0)

    def test_exact_replay_and_changed_replay(self):
        self.ready()
        self.enumerate('27JLACT');self.load('27JLACT')
        altered=copy.deepcopy(self.balances['27JLACT']);altered['Items'][0]['PeriodBalances'][0]['Balance']=Decimal('0')
        self.load('27JLACT',altered,fail=True)
        self.assertEqual(self.count('stage.ledger_period_balance'),8)
        generation=self.publish();self.assertEqual(self.publish(),generation)
        self.assertEqual(self.count('finance.ledger_generation'),1)
        self.enumerate('27JLACT',fail=True)

    def test_stale_run_rejected_and_old_successful_replay_does_not_repoint(self):
        self.ready();older=self.run
        newer=self.begin();self.ready(newer);self.publish(newer);self.publish(older,fail=True)
        newest=self.begin();self.ready(newest);self.publish(newest);self.publish(newer)
        self.assertEqual(self.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';",role='migration_owner'),newest)

    def test_historical_snapshot_and_job_context_immutable(self):
        self.sql(f"INSERT INTO finance.job_master(chart_name,job_number,account_pattern,description,short_description,status,classification_code,selection_code2,selection_code3,last_run_id,row_hash) VALUES('JOBCHRT2','10001','**-10001-****-***','Before','','A','C001','','','{self.run}','test') ON CONFLICT(chart_name,job_number) DO UPDATE SET description='Before';",role='migration_owner')
        self.ready();self.publish()
        self.sql("UPDATE finance.job_master SET description='After' WHERE job_number='10001';",role='migration_owner')
        self.assertEqual(self.sql(f"SELECT DISTINCT job_context->>'description' FROM finance.v_ledger_history WHERE run_id='{self.run}' AND job_number_candidate='10001';",role='finance_powerbi_reader'),'Before')
        for table in ['finance.ledger_generation','finance.ledger_snapshot_account','finance.ledger_snapshot_balance']:
            self.sql(f"DELETE FROM {table} WHERE run_id='{self.run}';",role='migration_owner',fail=True)
            self.sql(f"UPDATE {table} SET run_id=run_id WHERE run_id='{self.run}';",role='migration_owner',fail=True)
            self.sql(f'TRUNCATE {table} CASCADE;',role='migration_owner',fail=True)

    def test_permissions_views_only_and_controlled_writer(self):
        self.ready();self.publish()
        self.sql('SELECT * FROM finance.v_ledger_current LIMIT 1;',role='finance_powerbi_reader')
        for role in ['finance_powerbi_reader','t1_mule_writer']:
            for table in ['stage.ledger_account','finance.ledger_snapshot_balance','finance.ledger_current','ops.ledger_run']:
                self.sql(f'SELECT * FROM {table};',role=role,fail=True)
                self.sql(f'DELETE FROM {table};',role=role,fail=True)
        self.sql(f"SELECT finance.ledger_publish('{self.run}');",role='finance_powerbi_reader',fail=True)
        self.sql(f"SELECT finance.ledger_publish('{self.run}');",role='t1_mule_writer',fail=True)
        self.sql(f"SELECT ops.ledger_open('{self.run}');",fail=True)

    def test_empty_periods_require_policy_and_never_zero_fill(self):
        data=copy.deepcopy(self.balances['27JLACT']);data['Items'][0]['PeriodBalances']=[]
        self.enumerate('27JLACT');self.enumerate('27JLACT','I');self.load('27JLACT',data,fail=True)
        run=self.begin(empty=True)
        for ledger in self.accounts:
            self.enumerate(ledger,run=run);self.enumerate(ledger,'I',run=run)
            self.load(ledger,data if ledger=='27JLACT' else None,run=run)
        self.publish(run)
        self.assertEqual(self.count('finance.ledger_snapshot_balance',run),6)
        self.assertEqual(self.sql(f"SELECT count(*) FROM finance.v_ledger_history WHERE run_id='{run}' AND balance IS NULL;",role='finance_powerbi_reader'),'1')

    def test_duplicate_period_missing_amount_and_fractional_period(self):
        self.enumerate('27JLACT');self.enumerate('27JLACT','I')
        for kind in ['duplicate','amount','fraction']:
            data=copy.deepcopy(self.balances['27JLACT']);p=data['Items'][0]['PeriodBalances']
            if kind=='duplicate': p.append(p[0])
            elif kind=='amount': del p[0]['Balance2']
            else: p[0]['Period']=Decimal('1.5')
            self.load('27JLACT',data,fail=True)
        self.assertEqual(self.count('stage.ledger_period_balance'),0)

    def test_test_and_prod_pointers_separate(self):
        self.ready();self.publish()
        run=self.begin(environment='PROD');self.ready(run);self.publish(run)
        self.assertEqual(self.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';",role='migration_owner'),self.run)

    def test_concurrent_publish_replay(self):
        self.ready()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.publish(),range(2)))
        self.assertEqual(results[0],results[1]);self.assertEqual(self.count('finance.ledger_generation'),1)

    def test_failure_audit_and_original_numeric_error_namespace(self):
        self.assertEqual(self.sql(f"SELECT ops.ledger_fail('{self.run}','T1:AUTH_FAILURE');"),'t')
        self.assertEqual(self.sql(f"SELECT error_code FROM ops.sync_run WHERE run_id='{self.run}';",role='migration_owner'),'T1:AUTH_FAILURE')
        self.assertEqual(self.sql(f"SELECT ops.ledger_fail('{self.run}','T1:AUTH_FAILURE');"),'f')
        self.assertEqual(self.sql(f"SELECT ops.ledger_fail('{uuid.uuid4()}','T1:AUTH_FAILURE');"),'f')
        self.publish(fail=True)

    def test_count_decrease_floor_and_configured_year(self):
        self.ready();self.publish()
        run=self.begin(ratio='0.80')
        for ledger in self.accounts:
            self.accounts[ledger]['A']['Items'][0]['LedgerAccounts'].pop()
            self.balances[ledger]['Items'].pop()
        self.ready(run);self.publish(run,fail=True)
        year_run=self.begin(year='EXPLICIT_UNVERIFIED_LABEL')
        self.ready(year_run);self.publish(year_run)
        self.assertEqual(self.sql(f"SELECT DISTINCT financial_year_label FROM finance.v_ledger_history WHERE run_id='{year_run}';",role='finance_powerbi_reader'),'EXPLICIT_UNVERIFIED_LABEL')

    # --- Phase 3: extraction/validation separated from publication -------------------
    def validate(self, run=None, fail=False):
        return self.sql(f"SELECT ops.ledger_stage_validate('{run or self.run}');", fail=fail)

    def publish_staged(self, run=None, fail=False, role='t1_mule_writer'):
        return self.sql(f"SELECT finance.ledger_publish_staged('{run or self.run}');", fail=fail, role=role)

    def test_stage_validation_publishes_nothing_and_is_idempotent(self):
        self.ready()
        first = json.loads(self.validate())
        self.assertFalse(first['published'])
        self.assertEqual((first['accounts'], first['periodRows']), (4, 8))
        self.assertEqual(json.loads(self.validate()), first)
        self.assertEqual(self.count('finance.ledger_generation'), 0)
        self.assertEqual(self.count('finance.ledger_snapshot_account'), 0)
        self.assertEqual(self.sql(f"SELECT count(*) FROM finance.ledger_current WHERE run_id='{self.run}';", role='migration_owner'), '0')
        self.assertEqual(self.sql(f"SELECT count(*) FROM ops.ledger_event WHERE run_id='{self.run}' AND operation='STAGE_VALIDATED';", role='migration_owner'), '1')
        self.assertEqual(self.sql(f"SELECT status FROM ops.sync_run WHERE run_id='{self.run}';", role='migration_owner'), 'RUNNING')

    def test_incomplete_run_cannot_be_validated_or_published_staged(self):
        for ledger in self.accounts:
            self.enumerate(ledger); self.enumerate(ledger, 'I')
        self.load('27JLACT')
        self.validate(fail=True)
        self.publish_staged(fail=True)
        self.assertEqual(self.count('finance.ledger_generation'), 0)

    def test_publish_staged_requires_prior_validation(self):
        self.ready()
        self.publish_staged(fail=True)
        self.assertEqual(self.count('finance.ledger_generation'), 0)
        self.validate()
        generation = self.publish_staged()
        self.assertEqual(self.count('finance.ledger_snapshot_balance'), 8)
        self.assertEqual(self.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';", role='migration_owner'), self.run)
        self.assertEqual(self.publish_staged(), generation)  # idempotent replay
        self.assertEqual(self.count('finance.ledger_generation'), 1)

    def test_freshness_rechecked_at_publication_not_trusted_from_validation(self):
        self.ready(); older = self.run
        report = json.loads(self.validate(older))
        self.assertTrue(report['freshAtValidation'])
        newer = self.begin(); self.ready(newer); self.validate(newer); self.publish_staged(newer)
        # the older run was fresh when validated; it is stale now and must be refused
        self.publish_staged(older, fail=True)
        self.assertEqual(self.count('finance.ledger_generation', older), 0)
        self.assertEqual(self.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';", role='migration_owner'), newer)
        stale_report = json.loads(self.validate(older))
        self.assertFalse(stale_report['freshAtValidation'])  # reported, never published

    def test_publication_recheck_blocks_a_floor_that_validation_accepted(self):
        # Validation and publication share one completeness check; a decrease against the
        # newly published generation is rejected at publication even after validation.
        self.ready(); self.publish()
        run = self.begin(ratio='0.80')
        for ledger in self.accounts:
            self.accounts[ledger]['A']['Items'][0]['LedgerAccounts'].pop()
            self.balances[ledger]['Items'].pop()
        self.ready(run)
        self.validate(run, fail=True)
        self.publish_staged(run, fail=True)

    def test_published_and_failed_runs_cannot_be_revalidated_or_published(self):
        self.ready(); self.validate(); self.publish_staged()
        self.validate(fail=True)  # run is no longer open
        run = self.begin(); self.ready(run); self.validate(run)
        self.assertEqual(self.sql(f"SELECT ops.ledger_fail('{run}','LEDGER:ABANDONED');"), 't')
        self.publish_staged(run, fail=True)
        self.validate(run, fail=True)

    def test_new_functions_are_granted_to_writer_only_and_helper_is_internal(self):
        self.ready()
        self.sql(f"SELECT ops.ledger_stage_validate('{self.run}');", role='finance_powerbi_reader', fail=True)
        self.sql(f"SELECT finance.ledger_publish_staged('{self.run}');", role='finance_powerbi_reader', fail=True)
        self.sql(f"SELECT ops.ledger_assert_complete('{self.run}');", role='t1_mule_writer', fail=True)
        self.sql(f"SELECT ops.ledger_assert_complete('{self.run}');", role='finance_powerbi_reader', fail=True)
        owners = self.sql("SELECT string_agg(DISTINCT pg_get_userbyid(proowner), ',') FROM pg_proc WHERE proname IN "
                          "('ledger_assert_complete','ledger_stage_validate','ledger_publish_staged','ledger_publish');", role='migration_owner')
        self.assertEqual(owners, 'migration_owner')
        for name in ('ledger_assert_complete','ledger_stage_validate','ledger_publish_staged'):
            self.assertEqual(self.sql(f"SELECT (SELECT proconfig FROM pg_proc WHERE proname='{name}')::text LIKE '%search_path=pg_catalog, pg_temp%' AND (SELECT prosecdef FROM pg_proc WHERE proname='{name}');", role='migration_owner'), 't')

    def test_staging_then_validation_leaves_source_values_exact(self):
        self.ready(); self.validate(); self.publish_staged()
        row = self.sql(f"SELECT balance::text, balance2::text, units1::text FROM finance.v_ledger_current WHERE run_id='{self.run}' ORDER BY ledger_name,account_number_internal,source_period LIMIT 1;", role='finance_powerbi_reader')
        self.assertEqual(row, '-12345678901234567890.123456789|-33.123456|-4.125')

if __name__=='__main__':
    unittest.main()
