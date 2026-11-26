"""Opt-in: exercises the operator scripts (Backup-FinanceDatabase.ps1, Restore-And-Rehearse.ps1) end to end against a
disposable 'source' cluster shaped like the verified inspection of the real database:
postgres owns the database, schemas and the three EMPTY legacy tables; finance_writer has the Phase 1 grants only;
Phase 1 data of 9,681 jobs / 180 classifications / 11 sync runs; no Phase 2/3 objects; V001 domain constraint.
Needs FINANCE_OFFLINE_PG_BIN (a PostgreSQL bin directory) and Windows PowerShell. Nothing touches any real server."""
import json
import os
import re
import socket
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get('FINANCE_OFFLINE_PG_BIN')
TRANSITION = ROOT / 'db' / 'transition'
POWERSHELL = 'powershell.exe'


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class RestoredCopyRehearsal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-source-')
        cls.dir = Path(cls.tmp.name)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
        cls.port = free_port()
        cls.data = cls.dir / 'source-data'
        cls.started = False
        subprocess.run([cls.exe('initdb'), '-D', str(cls.data), '-U', 'postgres', '-A', 'trust', '-E', 'UTF8'],
                       check=True, capture_output=True, env=cls.env, timeout=120)
        subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-l', str(cls.dir / 'source.log'),
                        '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=120)
        cls.started = True
        cls.build_source()

    @classmethod
    def tearDownClass(cls):
        if cls.started:
            subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.data), '-m', 'fast', '-w', 'stop'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=120)
        cls.tmp.cleanup()

    @staticmethod
    def exe(name):
        return str(Path(BIN) / (name + '.exe'))

    @classmethod
    def psql(cls, text=None, files=(), db='finance_reporting', fail=False):
        args = [cls.exe('psql'), '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', str(cls.port), '-U', 'postgres', '-d', db]
        for f in files:
            args += ['-f', str(f)]
        if text is not None:
            args += ['-c', text]
        r = subprocess.run(args, text=True, capture_output=True, env=cls.env, timeout=180)
        if fail:
            assert r.returncode != 0, 'expected failure'
            return r.stderr
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    @classmethod
    def build_source(cls):
        cls.psql('CREATE DATABASE finance_reporting', db='postgres')
        cls.psql("CREATE ROLE finance_writer LOGIN", db='postgres')
        cls.psql(files=[ROOT / 'db/migrations/V001__finance_foundation.sql'])
        cls.psql(files=[ROOT / 'tests/fixtures/legacy-v002-b61f0de.sql'])
        grants = (ROOT / 'db/grants_example.sql').read_text()
        phase1 = grants[:grants.index('-- Phase 2: apply only after V002')]
        # Phase 1 only: the reader grants of that file name a role the real database does not have.
        phase1 = '\n'.join(l for l in phase1.splitlines() if 'finance_powerbi_reader' not in l).replace('t1_mule_writer', 'finance_writer')
        cls.psql(phase1)
        runs = [str(uuid.uuid4()) for _ in range(11)]
        values = ','.join(
            f"('{r}','{'CLASSIFICATION' if i == 0 else 'JOB'}','SUCCEEDED',now() - interval '{12 - i} days',now() - interval '{12 - i} days' + interval '1 minute',"
            f"{180 if i == 0 else 9681})" for i, r in enumerate(runs))
        cls.psql(f"INSERT INTO ops.sync_run(run_id,domain,status,started_at,finished_at,records_published) VALUES {values}")
        cls.psql(f"INSERT INTO finance.classification(selection_type,selection_code,description,full_description,status,last_run_id,row_hash) "
                 f"SELECT 'JBCLASS', 'C' || g, 'Class ' || g, 'Class full ' || g, 'A', '{runs[0]}', md5(g::text) FROM generate_series(1,180) g")
        cls.psql(f"INSERT INTO finance.job_master(chart_name,job_number,account_pattern,description,short_description,status,classification_code,selection_code2,selection_code3,last_run_id,row_hash) "
                 f"SELECT 'JOBCHRT2', lpad((10000 + g)::text, 5, '0'), '**-' || lpad((10000 + g)::text, 5, '0') || '-****-***', 'Job ' || g, 'J' || g, 'A', 'C' || (1 + g % 180), 'S2', 'S3', '{runs[10]}', md5(g::text) "
                 f"FROM generate_series(1,9681) g")
        assert cls.psql('SELECT (SELECT count(*) FROM finance.job_master) || \'/\' || (SELECT count(*) FROM finance.classification) || \'/\' || (SELECT count(*) FROM ops.sync_run)') == '9681/180/11'
        assert cls.psql('SELECT (SELECT count(*) FROM finance.ledger_account) + (SELECT count(*) FROM finance.ledger_period_balance) + (SELECT count(*) FROM finance.commitment_snapshot)') == '0'

    def run_ps(self, script, *args, expect_ok=True):
        command = [POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(TRANSITION / script), *args]
        r = subprocess.run(command, text=True, capture_output=True, env=self.env, timeout=int(os.environ.get('FINANCE_STAGE_TIMEOUT', '240')))
        if expect_ok:
            self.assertEqual(r.returncode, 0, r.stdout + '\n' + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + '\n' + r.stderr)
        return r

    def backup(self, name):
        out = self.dir / name
        self.run_ps('Backup-FinanceDatabase.ps1', '-PgBin', BIN, '-Port', str(self.port), '-OutDir', str(out),
                    '-RequiredMajor', self.major(), '-SourceDataDirectory', str(self.data))
        return out

    def major(self):
        return re.sub(r'^\D*(\d+).*', r'\1', subprocess.run([self.exe('postgres'), '--version'], text=True, capture_output=True).stdout)

    def test_backup_restore_and_migration_rehearsal(self):
        source_before = self.psql("SELECT md5(string_agg(x::text, '|' ORDER BY x::text)) FROM finance.job_master x")
        backup = self.backup('backup-1')
        manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8-sig'))
        self.assertRegex(manifest['dump']['sha256'], '^[0-9a-f]{64}$')
        self.assertNotRegex((backup / 'globals.sql').read_text(encoding='utf-8'), r'PASSWORD\s+\'')   # no credentials captured
        scratch = self.dir / 'scratch-1'
        r = self.run_ps('Restore-And-Rehearse.ps1', '-BackupDir', str(backup), '-PgBin', BIN, '-ScratchDir', str(scratch),
                        '-ScratchPort', str(free_port()), '-RequiredMajor', self.major())
        report = (scratch / 'rehearsal-report.txt').read_text(encoding='utf-8')
        for expected in ('PASS restore fidelity', 'PASS legacy tables', 'PASS migration steps', 'PASS existing data', 'PASS assertions', 'PASS rollback', 'RESULT: PASS'):
            self.assertIn(expected, report, report)
        self.assertNotIn('FAIL', report)
        # The source database was only read.
        self.assertEqual(self.psql("SELECT md5(string_agg(x::text, '|' ORDER BY x::text)) FROM finance.job_master x"), source_before)
        self.assertEqual(self.psql("SELECT to_regclass('ops.ledger_run') IS NULL AND pg_get_userbyid(relowner) = 'postgres' FROM pg_class WHERE oid = 'ops.sync_run'::regclass"), 't')
        self.assertEqual(self.psql("SELECT count(*) FROM pg_roles WHERE rolname IN ('finance_migration_owner','finance_migration_login','finance_reader')", db='postgres'), '0')

    def test_tampered_backup_is_refused_and_no_cluster_is_created(self):
        backup = self.backup('backup-2')
        dump = backup / 'finance_reporting.dump'
        with open(dump, 'ab') as handle:
            handle.write(b'tamper')
        scratch = self.dir / 'scratch-2'
        r = self.run_ps('Restore-And-Rehearse.ps1', '-BackupDir', str(backup), '-PgBin', BIN, '-ScratchDir', str(scratch),
                        '-ScratchPort', str(free_port()), '-RequiredMajor', self.major(), expect_ok=False)
        self.assertIn('SHA-256 mismatch', r.stdout + r.stderr)
        self.assertFalse((scratch / 'data').exists())

    def test_guards_refuse_unsafe_parameters(self):
        backup = self.backup('backup-3')
        r = self.run_ps('Restore-And-Rehearse.ps1', '-BackupDir', str(backup), '-PgBin', BIN, '-ScratchDir', str(self.dir / 'scratch-3'),
                        '-ScratchPort', '5433', '-RequiredMajor', self.major(), expect_ok=False)
        self.assertIn('belongs to an existing PostgreSQL instance', r.stdout + r.stderr)
        r = self.run_ps('Backup-FinanceDatabase.ps1', '-PgBin', BIN, '-Port', str(self.port), '-OutDir', str(self.dir / 'backup-4'),
                        '-RequiredMajor', self.major(), '-SourceDataDirectory', 'D:\\PostgreSQL\\finance\\data', expect_ok=False)
        self.assertIn('Wrong instance', r.stdout + r.stderr)
        self.assertFalse((self.dir / 'scratch-3').exists())

    def test_fingerprint_detects_a_change_to_a_legacy_table(self):
        backup = self.backup('backup-5')
        self.psql("INSERT INTO finance.ledger_account(ledger_name,account_number_internal,account_number_external,chart_name,job_number,status) "
                  "VALUES('27JLACT','X1','27-10001-0001-001','JOBCHRT2','10001','A')")
        try:
            again = self.dir / 'backup-6'
            self.run_ps('Backup-FinanceDatabase.ps1', '-PgBin', BIN, '-Port', str(self.port), '-OutDir', str(again),
                        '-RequiredMajor', self.major(), '-SourceDataDirectory', str(self.data))
            old = (backup / 'fingerprint-source.tsv').read_text(encoding='utf-8')
            new = (again / 'fingerprint-source.tsv').read_text(encoding='utf-8')
            line = [l for l in new.splitlines() if l.startswith('rows|finance.ledger_account\t')][0]
            self.assertNotIn(line, old)
            self.assertIn('rows|finance.ledger_account\t0/empty', old)
        finally:
            self.psql('DELETE FROM finance.ledger_account')


if __name__ == '__main__':
    unittest.main()
