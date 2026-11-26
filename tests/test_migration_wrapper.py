"""Opt-in, focused: (1) regression for the credential defect found on the real server (an empty password override clobbering
the inherited PGPASSWORD) against a password-protected disposable cluster; (2) the guarded migration wrapper's safeguards, on a
DISPOSABLE source shaped like the real database. No real server is contacted.
Needs FINANCE_OFFLINE_PG_BIN and Windows PowerShell."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import test_restored_copy_rehearsal as base

ROOT = base.ROOT
BIN = base.BIN
TRANSITION = base.TRANSITION
TIMEOUT = int(os.environ.get('FINANCE_STAGE_TIMEOUT', '240'))


def powershell(script_text, env):
    r = subprocess.run([base.POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script_text],
                       text=True, capture_output=True, env=env, timeout=TIMEOUT)
    return r


@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class CredentialInheritance(unittest.TestCase):
    """New-Target must not turn 'no password' into an empty password that overrides an inherited PGPASSWORD."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-auth-')
        cls.dir = Path(cls.tmp.name)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
        cls.port = base.free_port()
        pwfile = cls.dir / 'pw'
        pwfile.write_text('correct-horse-9', encoding='ascii')
        exe = lambda n: str(Path(BIN) / (n + '.exe'))
        subprocess.run([exe('initdb'), '-D', str(cls.dir / 'd'), '-U', 'postgres', '-A', 'scram-sha-256', '--pwfile', str(pwfile), '-E', 'UTF8'],
                       check=True, capture_output=True, env=cls.env, timeout=120)
        subprocess.run([exe('pg_ctl'), '-D', str(cls.dir / 'd'), '-l', str(cls.dir / 'log'), '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=120)
        cls.exe = staticmethod(exe)

    @classmethod
    def tearDownClass(cls):
        subprocess.run([cls.exe('pg_ctl'), '-D', str(cls.dir / 'd'), '-m', 'fast', '-w', 'stop'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=cls.env, timeout=120)
        shutil.rmtree(cls.dir, ignore_errors=True)

    def run_case(self, target_password, inherited):
        env = dict(self.env)
        if inherited is not None:
            env['PGPASSWORD'] = inherited
        tp = 'New-Target $bin "127.0.0.1" %d "postgres" "postgres"' % self.port
        if target_password is not None:
            tp += " '" + target_password + "'"
        script = ('. "%s"; $bin = "%s"; $t = %s; '
                  '$e = Get-ConnectionEnvironment $t; '
                  '$r = Invoke-Psql -Target $t -Command "SELECT 1" -AllowFailure; '
                  'Write-Output ("{0}|{1}" -f $e.ContainsKey("PGPASSWORD"), $r.ExitCode)') % (TRANSITION / 'TransitionTools.ps1', BIN, tp)
        r = powershell(script, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        has_key, exit_code = r.stdout.strip().splitlines()[-1].split('|')
        return has_key == 'True', int(exit_code)

    def test_inherited_password_is_used_when_the_target_has_none(self):
        self.assertEqual(self.run_case(None, 'correct-horse-9'), (False, 0))      # the defect: this used to override with ''

    def test_wrong_inherited_password_fails(self):
        self.assertEqual(self.run_case(None, 'wrong')[0], False)
        self.assertNotEqual(self.run_case(None, 'wrong')[1], 0)

    def test_explicit_scratch_password_overrides_inherited(self):
        self.assertEqual(self.run_case('correct-horse-9', 'wrong'), (True, 0))

    def test_empty_explicit_password_never_overrides(self):
        self.assertEqual(self.run_case('', 'correct-horse-9'), (False, 0))

    def test_source_has_no_typed_password_parameter(self):
        text = (TRANSITION / 'TransitionTools.ps1').read_text(encoding='utf-8')
        self.assertNotRegex(text, r'\[string\]\$Password')
        self.assertIn('IsNullOrEmpty($Target.Password)', text)


@unittest.skipUnless(BIN, 'Set FINANCE_OFFLINE_PG_BIN for disposable PostgreSQL tests')
class GuardedWrapper(base.RestoredCopyRehearsal):
    # inherited tests belong to the other module
    test_backup_restore_and_migration_rehearsal = None
    test_tampered_backup_is_refused_and_no_cluster_is_created = None
    test_guards_refuse_unsafe_parameters = None
    test_fingerprint_detects_a_change_to_a_legacy_table = None

    def wrapper(self, *extra, expect_ok=True, base_args=None):
        args = base_args if base_args is not None else self.common
        return self.run_ps('Apply-LedgerMigration.ps1', *args, *extra, expect_ok=expect_ok)

    def refused(self, message, *extra, base_args=None):
        r = self.wrapper(*extra, expect_ok=False, base_args=base_args)
        text = r.stdout + r.stderr
        self.assertIn(message, text)
        self.assertEqual(self.psql("SELECT count(*) FROM pg_class WHERE relname = 'ledger_run'"), '0', 'the database must be unchanged')
        self.assertEqual(self.psql("SELECT count(*) FROM pg_roles WHERE rolname = 'finance_migration_owner'", db='postgres'), '0')

    def test_safeguards_then_execute(self):
        backup = self.backup('wrapper-backup')
        scratch = self.dir / 'wrapper-scratch'
        self.run_ps('Restore-And-Rehearse.ps1', '-BackupDir', str(backup), '-PgBin', BIN, '-ScratchDir', str(scratch),
                    '-ScratchPort', str(base.free_port()), '-RequiredMajor', self.major())
        report = scratch / 'rehearsal-report.txt'
        text = report.read_text(encoding='utf-8')
        self.assertIn('BACKUP dump sha256', text)
        self.assertIn('SCRIPT BUNDLE sha256', text)
        manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8-sig'))
        self.common = ['-PgBin', BIN, '-Port', str(self.port), '-SourceDataDirectory', str(self.data), '-RequiredMajor', self.major(),
                       '-BackupDir', str(backup), '-RehearsalReport', str(report), '-IncludeReader']

        # A. dry run: all guards evaluated, nothing changed, bundle hash printed.
        r = self.wrapper()
        self.assertIn('DRY RUN COMPLETE', r.stdout)
        bundle = re.search(r'Script bundle sha256 \(name this in the approval\): ([0-9a-f]{64})', r.stdout).group(1)
        self.assertIn(bundle, text)                       # the rehearsal used exactly these scripts
        self.assertEqual(self.psql("SELECT count(*) FROM pg_class WHERE relname = 'ledger_run'"), '0')
        target = f"{os.environ['COMPUTERNAME']}:{self.port}/finance_reporting"
        good = ['-Execute', '-ConfirmTarget', target, '-AcceptedBackupSha256', manifest['dump']['sha256'], '-ApprovedBundleSha256', bundle,
                '-ApprovalReference', 'CHG-TEST-0001', '-ReaderApprovalReference', 'CHG-TEST-0002']
        override = lambda name, value: [value if (i > 0 and good[i - 1] == name) else g for i, g in enumerate(good)]

        # B. refusals: each one alone, database unchanged each time.
        self.refused('guard(s) FAILED', *override('-ConfirmTarget', 'wrong:1/x'))
        self.refused('guard(s) FAILED', *override('-ApprovedBundleSha256', '0' * 64))
        self.refused('guard(s) FAILED', *override('-AcceptedBackupSha256', '1' * 64))
        self.refused('h old', *good, '-MaxBackupAgeHours', '0')
        self.refused('guard(s) FAILED', *good[:-4])                 # no approval references
        bad_report = scratch / 'bad-report.txt'
        bad_report.write_text(text.replace('RESULT: PASS', 'RESULT: FAIL'), encoding='utf-8')
        self.refused('rehearsal report', *good, base_args=[a if a != str(report) else str(bad_report) for a in self.common])
        self.refused('data directory', *good, base_args=[a if a != str(self.data) else 'D:\\PostgreSQL\\finance\\data' for a in self.common])
        self.refused('not loopback', *good, '-HostName', '10.1.2.3')
        self.psql("UPDATE finance.job_master SET description = description || ' x' WHERE job_number = '10001'")
        try:
            self.refused('IDENTICAL', *good)
        finally:
            self.psql("UPDATE finance.job_master SET description = regexp_replace(description, ' x$', '') WHERE job_number = '10001'")
        busy = subprocess.Popen([self.exe('psql'), '-X', '-q', '-h', '127.0.0.1', '-p', str(self.port), '-U', 'finance_writer', '-d', 'finance_reporting',
                                 '-c', 'SELECT pg_sleep(120)'], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(2)
            self.refused('finance_writer session', *good)
        finally:
            busy.terminate()
            busy.wait(timeout=30)
            # the server backend outlives its dead client until pg_sleep ends: end it (disposable cluster, this role only)
            self.psql("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = 'finance_writer' AND pid <> pg_backend_pid()", db='postgres')
            time.sleep(1)
        self.psql("INSERT INTO ops.sync_run(run_id,domain,status) VALUES (gen_random_uuid(),'JOB','RUNNING')")
        try:
            self.refused('RUNNING sync run', *good)
        finally:
            self.psql("DELETE FROM ops.sync_run WHERE status = 'RUNNING'")

        # C. the genuine execution on the disposable source.
        r = self.wrapper(*good)
        self.assertIn('RESULT: PASS', r.stdout)
        self.assertEqual(self.psql("SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'finance.ledger_generation'::regclass"), 'finance_migration_owner')
        self.assertEqual(self.psql("SELECT rolcanlogin::text || rolsuper::text FROM pg_roles WHERE rolname = 'finance_migration_owner'", db='postgres'), 'falsefalse')
        self.assertEqual(self.psql("SELECT count(*) FROM pg_roles WHERE rolname = 'finance_migration_login'", db='postgres'), '0')    # temporary login retired
        self.assertEqual(self.psql("SELECT rolcanlogin::text FROM pg_roles WHERE rolname = 'finance_reader'", db='postgres'), 'false')
        self.assertEqual(self.psql("SELECT has_function_privilege('finance_writer','finance.ledger_publish(uuid)','EXECUTE')::text"), 'false')
        self.assertEqual(self.psql("SELECT count(*) FROM finance.job_master"), '9681')
        evidence = list(backup.glob('migration-*/migration-report.txt'))
        self.assertEqual(len(evidence), 1)
        self.assertIn('RESULT: PASS', evidence[0].read_text(encoding='utf-8'))
        # Re-running is refused: the database no longer matches the backup and the objects exist.
        self.wrapper(*good, expect_ok=False)

        # D. Recovery: the backup restores into a NEW database that verifies identical; the migrated database does not.
        self.psql('CREATE DATABASE finance_reporting_restored OWNER postgres', db='postgres')
        subprocess.run([self.exe('pg_restore'), '-h', '127.0.0.1', '-p', str(self.port), '-U', 'postgres', '-d', 'finance_reporting_restored',
                        '--exit-on-error', str(backup / 'finance_reporting.dump')], check=True, capture_output=True, env=self.env, timeout=TIMEOUT)
        verify = ['-BackupDir', str(backup), '-PgBin', BIN, '-Port', str(self.port)]
        ok = self.run_ps('Verify-FinanceRestore.ps1', *verify)
        self.assertIn('RESTORE VERIFIED', ok.stdout)
        bad = self.run_ps('Verify-FinanceRestore.ps1', *verify, '-Database', 'finance_reporting', expect_ok=False)
        self.assertIn('RESTORE NOT VERIFIED', bad.stdout)


if __name__ == '__main__':
    unittest.main()
