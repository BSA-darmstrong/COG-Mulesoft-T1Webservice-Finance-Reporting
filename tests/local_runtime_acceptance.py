"""Local Mule runtime acceptance. NO live TechnologyOne request and NO existing database.

Runs a PRIVATE COPY of the installed Mule runtime (the installed runtime, its apps and its
wrapper configuration are never modified or reused), a disposable PostgreSQL cluster on
127.0.0.1, and a loopback HTTPS stub that stands in for TechnologyOne using the synthetic
fixtures. Opt-in:

  FINANCE_OFFLINE_PG_BIN   PostgreSQL bin directory (as for the database tests)
  FINANCE_MULE_HOME        installed Mule standalone directory (copied, not modified)
  FINANCE_MULE_JAR         packaged application JAR (default: target/*-mule-application.jar)

The stub proves local transport behaviour only. It does not establish T1 source behaviour.
"""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_ledger_postgres import body

ROOT = Path(__file__).resolve().parents[1]
PG_BIN = os.environ.get('FINANCE_OFFLINE_PG_BIN')
MULE_HOME = os.environ.get('FINANCE_MULE_HOME')
JAR = os.environ.get('FINANCE_MULE_JAR') or next(iter(sorted((ROOT / 'target').glob('*-mule-application.jar'))), None)
SESSION = 'synthetic-local-session'          # not a real session value
BASE_PATH = '/stub/T1'
ENABLED = bool(PG_BIN and MULE_HOME and JAR)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def short_path(path):
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024)
    return buf.value or str(path)


class Stub:
    """Loopback HTTPS T1 stand-in serving the synthetic ledger fixtures."""

    def __init__(self, directory):
        self.requests = []
        self.accounts = json.loads((ROOT / 'tests/fixtures/ledger-accounts.json').read_text(), parse_float=Decimal)
        self.balances = json.loads((ROOT / 'tests/fixtures/ledger-balances.json').read_text(), parse_float=Decimal)
        key, cert = directory / 'stub-key.pem', directory / 'stub-cert.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert),
                        '-subj', '/CN=localhost', '-days', '2', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'],
                       check=True, capture_output=True)
        self.truststore = directory / 'stub-trust.jks'
        subprocess.run(['keytool', '-importcert', '-noprompt', '-alias', 'stub', '-file', str(cert),
                        '-keystore', str(self.truststore), '-storepass', 'changeit', '-storetype', 'JKS'],
                       check=True, capture_output=True)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                stub.requests.append({'path': self.path, 'cookie_ok': self.headers.get('Cookie') == SESSION,
                                      'content_type': self.headers.get('Content-Type'),
                                      'body': raw.decode('utf-8')})
                request = json.loads(raw, parse_float=Decimal)
                if self.path == BASE_PATH + '/Api/T1/WS/v1/Ledger/ListAccountsByLedgerName':
                    q = request['Items'][0]
                    out = stub.accounts[q['LedgerName']][q['Status']]
                elif self.path == BASE_PATH + '/Api/T1/WS/v1/Ledger/PeriodBalancesByLedgerName':
                    known = {(i['LedgerName'], i['AccountNumber']): i
                             for ledger in stub.balances.values() for i in ledger['Items']}
                    out = {'Items': [known[(q['LedgerName'], q['AccountNumber'])] for q in request['Items']],
                           'Messages': []}
                else:
                    self.send_response(404); self.end_headers(); return
                payload = body(out).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class Postgres:
    def __init__(self, directory):
        self.data = directory / 'pg'
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
        self.port = free_port()
        self.directory = directory
        subprocess.run([self.exe('initdb'), '-D', str(self.data), '-U', 'offline_admin', '-A', 'trust',
                        '--no-locale', '-E', 'UTF8'], check=True, capture_output=True, env=self.env, timeout=90)
        subprocess.run([self.exe('pg_ctl'), '-D', str(self.data), '-l', str(directory / 'pg.log'),
                        '-o', f'-h 127.0.0.1 -p {self.port}', '-w', 'start'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=self.env, timeout=90)
        self.sql('CREATE ROLE migration_owner NOLOGIN; CREATE ROLE t1_mule_writer NOLOGIN; '
                 'CREATE ROLE finance_powerbi_reader NOLOGIN; CREATE ROLE mule_writer_login LOGIN IN ROLE t1_mule_writer; '
                 'GRANT CREATE ON DATABASE postgres TO migration_owner;')
        for name in sorted((ROOT / 'db/migrations').glob('V*.sql')):
            self.sql(name.read_text(), role='migration_owner')
        self.sql((ROOT / 'db/grants_example.sql').read_text(), role='migration_owner')

    @staticmethod
    def exe(name):
        return str(Path(PG_BIN) / (name + '.exe'))

    def sql(self, text, role=None):
        prefix = f'SET ROLE {role};\n' if role else ''
        r = subprocess.run([self.exe('psql'), '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', str(self.port),
                            '-U', 'offline_admin', '-d', 'postgres'], input=prefix + text, text=True,
                           capture_output=True, env=self.env, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    def stop(self):
        subprocess.run([self.exe('pg_ctl'), '-D', str(self.data), '-m', 'fast', '-w', 'stop'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=self.env, timeout=90)


class Mule:
    """A private copy of the installed runtime running one application with explicit overrides."""

    def __init__(self, directory, postgres, stub, overrides):
        self.home = directory / 'mule'
        shutil.copytree(MULE_HOME, self.home, ignore=shutil.ignore_patterns('logs', 'apps', 'domains'))
        for sub in ('logs', 'apps', 'domains'):
            (self.home / sub).mkdir(exist_ok=True)
        # The generated additional-arguments file may hold local settings; replace it entirely.
        (self.home / 'conf/wrapper-additional.conf').write_text('# replaced for isolated local test\n')
        shutil.copy(JAR, self.home / 'apps' / Path(JAR).name)
        self.port = free_port()
        props = {'admin.port': self.port, 't1.host': 'localhost', 't1.port': stub.port, 't1.basePath': BASE_PATH,
                 't1.timeoutMs': 20000, 'sync.maxRetries': 0, 'sync.retryDelayMs': 100,
                 'pg.host': '127.0.0.1', 'pg.port': postgres.port, 'pg.database': 'postgres',
                 'pg.user': 'mule_writer_login', 'pg.password': 'unused', 'ledger.sourceEnvironment': 'TEST',
                 'javax.net.ssl.trustStore': short_path(stub.truststore), 'javax.net.ssl.trustStorePassword': 'changeit'}
        props.update(overrides)
        env = dict(os.environ, JAVA_HOME=short_path(os.environ['JAVA_HOME']))
        self.log = open(directory / f'mule-{self.port}.log', 'wb')
        self.process = subprocess.Popen([str(self.home / 'bin/mule.bat'), 'console'] + [f'-M-D{k}={v}' for k, v in props.items()],
                                        cwd=str(self.home), stdout=self.log, stderr=subprocess.STDOUT, env=env,
                                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        self.logpath = directory / f'mule-{self.port}.log'
        deadline = time.time() + 240
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError('Mule exited early: ' + self.tail())
            if self.deployed():
                return
            time.sleep(2)
        raise RuntimeError('Mule did not deploy: ' + self.tail())

    def tail(self):
        return self.logpath.read_text(errors='replace')[-1500:]

    def deployed(self):
        return bool(re.search(r'DEPLOYED', self.logpath.read_text(errors='replace')))

    def request(self, method, path, headers=None, data=None):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method, headers=headers or {},
                                     data=None if data is None else data.encode('utf-8'))
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                return response.status, response.headers.get('Content-Type'), response.read().decode('utf-8')
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get('Content-Type'), error.read().decode('utf-8')

    def stop(self):
        try:
            subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'], capture_output=True)
            # The JVM can outlive its wrapper: stop only processes that run from THIS private runtime copy.
            marker = self.home.parent.name.replace("'", "''")   # unique random folder name; short/long path forms differ
            subprocess.run(['powershell', '-NoProfile', '-Command',
                            "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains('"
                            + marker + "') -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                           capture_output=True, timeout=60)
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass
        finally:
            self.log.close()
            if os.environ.get('FINANCE_KEEP_LOGS'):  # optional: preserve the (secret-free) runtime log for diagnosis
                shutil.copy(self.logpath, Path(os.environ['FINANCE_KEEP_LOGS']) / self.logpath.name)


def parsed(result):
    status, content_type, text = result
    try:
        value = json.loads(text)
    except ValueError:
        raise AssertionError(f'HTTP {status} {content_type} body is not JSON: {text[:300]!r}')
    return status, content_type, value, text


class Phase(unittest.TestCase):
    overrides = {}
    needs_stub = True

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='finance-runtime-')
        directory = Path(cls.tmp.name)
        cls.stub = cls.pg = cls.mule = None
        try:
            cls.stub = Stub(directory)
            cls.pg = Postgres(directory)
            cls.mule = Mule(directory, cls.pg, cls.stub, cls.overrides)
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        for part in (cls.mule, cls.pg, cls.stub):
            if part:
                try:
                    part.stop()
                except Exception:
                    pass
        for _ in range(10):  # best effort: Windows can hold runtime files briefly; never fail a test on cleanup
            shutil.rmtree(cls.tmp.name, ignore_errors=True)
            if not Path(cls.tmp.name).exists():
                break
            time.sleep(3)

    def assertJsonObject(self, result, status, content_type='application/json'):
        code, ctype, value, text = parsed(result)
        self.assertEqual(code, status, text)
        self.assertTrue((ctype or '').startswith(content_type), ctype)
        self.assertIsInstance(value, dict, 'body must be a JSON object, not an encoded string: ' + text[:120])
        return value

    def post(self, path, session=True, data=None):
        headers = {'Content-Type': 'application/json'}
        if session:
            headers['x-t1-session'] = SESSION
        return self.mule.request('POST', path, headers, data)


@unittest.skipUnless(ENABLED, 'Set FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME')
class DefaultDisabledRuntime(Phase):
    """Committed defaults: every live ledger path is disabled and rejects before any T1/DB work."""

    def test_health_is_a_json_object(self):
        value = self.assertJsonObject(self.mule.request('GET', '/internal/health'), 200)
        self.assertEqual(value, {'status': 'UP', 'database': 'REACHABLE'})

    def test_session_endpoint_rejects_missing_header_without_upstream_call(self):
        value = self.assertJsonObject(self.post('/internal/test/t1-session', session=False), 400)
        self.assertEqual(value, {'httpStatus': 400, 'authenticated': False})
        self.assertEqual(self.stub.requests, [])

    def test_every_ledger_endpoint_is_disabled_by_default(self):
        for path in ('/internal/sync/ledgers', '/internal/sync/ledgers/stage', '/internal/sync/ledgers/publish'):
            for session in (False, True):
                value = self.assertJsonObject(self.post(path, session=session, data='{}'), 503)
                self.assertEqual(value, {'status': 'DISABLED', 'errorCode': 'LEDGER:DISABLED'}, path)
        self.assertEqual(self.stub.requests, [])
        self.assertEqual(self.pg.sql("SELECT count(*) FROM ops.ledger_run;", role='migration_owner'), '0')

    def test_wrong_methods_and_unknown_paths_are_not_served(self):
        self.assertEqual(self.mule.request('GET', '/internal/sync/ledgers/stage')[0], 405)
        self.assertEqual(self.mule.request('GET', '/internal/sync/ledgers/publish')[0], 405)
        self.assertEqual(self.mule.request('GET', '/internal/sync/ledgers/unknown')[0], 404)


@unittest.skipUnless(ENABLED, 'Set FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME')
class StageOnlyRuntime(Phase):
    """ledger.enabled=true, publishEnabled=false: extraction to a validated, UNPUBLISHED run."""
    overrides = {'ledger.enabled': 'true', 'ledger.batchSize': 1}

    def test_stage_only_extracts_validates_and_publishes_nothing(self):
        before = len(self.stub.requests)
        value = self.assertJsonObject(self.post('/internal/sync/ledgers/stage'), 200)
        self.assertEqual(value['status'], 'STAGED')
        run = value['runId']
        self.assertTrue(value['validation']['accounts'] >= 1)
        self.assertFalse(value['validation']['published'])
        requests = self.stub.requests[before:]
        self.assertEqual(len([r for r in requests if r['path'].endswith('ListAccountsByLedgerName')]), 4)
        self.assertEqual(len([r for r in requests if r['path'].endswith('PeriodBalancesByLedgerName')]), 4)  # batchSize 1
        for r in requests:
            self.assertTrue(r['cookie_ok'], r['path'])
            self.assertNotIn(chr(10), r['body'])   # single line; DataWeave indent=false keeps a space after ':'
            self.assertTrue((r['content_type'] or '').startswith('application/json'), r['content_type'])
        q = lambda s: self.pg.sql(s, role='migration_owner')
        self.assertEqual(q(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id='{run}';"), '0')
        self.assertEqual(q(f"SELECT count(*) FROM finance.ledger_snapshot_balance WHERE run_id='{run}';"), '0')
        self.assertEqual(q(f"SELECT count(*) FROM ops.ledger_event WHERE run_id='{run}' AND operation='STAGE_VALIDATED';"), '1')
        self.assertEqual(q(f"SELECT status FROM ops.sync_run WHERE run_id='{run}';"), 'RUNNING')
        # Deployed decimal transport: exact source tokens survive Mule -> JDBC -> jsonb -> numeric.
        self.assertEqual(q(f"SELECT balance::text||'|'||balance2::text||'|'||units1::text FROM stage.ledger_period_balance "
                           f"WHERE run_id='{run}' AND ledger_name='27JLACT' ORDER BY account_number_internal, source_period LIMIT 1;"),
                         '-12345678901234567890.123456789|-33.123456|-4.125')

    def test_publish_and_combined_paths_stay_disabled_while_publication_is_not_enabled(self):
        before = len(self.stub.requests)
        for path, data in (('/internal/sync/ledgers', None), ('/internal/sync/ledgers/publish', json.dumps({'runId': str(uuid.uuid4())}))):
            value = self.assertJsonObject(self.post(path, data=data), 503)
            self.assertEqual(value, {'status': 'DISABLED', 'errorCode': 'LEDGER:PUBLICATION_DISABLED'}, path)
        self.assertEqual(len(self.stub.requests), before)       # no extraction on the combined path either
        self.assertEqual(self.pg.sql("SELECT count(*) FROM finance.ledger_generation;", role='migration_owner'), '0')

    def test_stage_requires_session_and_valid_configuration(self):
        before = len(self.stub.requests)
        value = self.assertJsonObject(self.post('/internal/sync/ledgers/stage', session=False), 400)
        self.assertEqual(value, {'status': 'FAILED', 'errorCode': 'T1:SESSION_REQUIRED'})
        self.assertEqual(len(self.stub.requests), before)


@unittest.skipUnless(ENABLED, 'Set FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME')
class SeparatelyControlledPublicationRuntime(Phase):
    """Both flags true: an identified validated run is published by an explicit second request."""
    overrides = {'ledger.enabled': 'true', 'ledger.publishEnabled': 'true'}

    def stage(self):
        return self.assertJsonObject(self.post('/internal/sync/ledgers/stage'), 200)['runId']

    def test_publish_requires_valid_known_validated_run(self):
        self.assertJsonObject(self.post('/internal/sync/ledgers/publish', data='not json'), 400)
        self.assertJsonObject(self.post('/internal/sync/ledgers/publish', data='{}'), 400)
        self.assertJsonObject(self.post('/internal/sync/ledgers/publish', data=json.dumps({'runId': "x'; DROP"})), 400)
        unknown = str(uuid.uuid4())
        value = self.assertJsonObject(self.post('/internal/sync/ledgers/publish', data=json.dumps({'runId': unknown})), 409)
        self.assertEqual(value['status'], 'REJECTED')
        self.assertEqual(self.pg.sql(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id='{unknown}';", role='migration_owner'), '0')

    def test_publish_does_not_need_or_use_a_source_session_and_is_idempotent(self):
        run = self.stage()
        contacted = len(self.stub.requests)
        first = self.assertJsonObject(self.post('/internal/sync/ledgers/publish', session=False, data=json.dumps({'runId': run})), 200)
        again = self.assertJsonObject(self.post('/internal/sync/ledgers/publish', session=False, data=json.dumps({'runId': run})), 200)
        self.assertEqual(first['status'], 'PUBLISHED')
        self.assertEqual(first, again)
        self.assertEqual(len(self.stub.requests), contacted)     # publication makes no source request
        q = lambda s: self.pg.sql(s, role='migration_owner')
        self.assertEqual(q(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id='{run}';"), '1')
        self.assertEqual(q("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';"), run)

    def test_stale_staged_run_is_refused_at_publication(self):
        older = self.stage()
        newer = self.stage()
        self.assertJsonObject(self.post('/internal/sync/ledgers/publish', session=False, data=json.dumps({'runId': newer})), 200)
        value = self.assertJsonObject(self.post('/internal/sync/ledgers/publish', session=False, data=json.dumps({'runId': older})), 409)
        self.assertEqual(value['status'], 'REJECTED')
        self.assertEqual(self.pg.sql(f"SELECT status FROM ops.sync_run WHERE run_id='{older}';", role='migration_owner'), 'RUNNING')
        self.assertEqual(self.pg.sql("SELECT run_id FROM finance.ledger_current WHERE source_environment='TEST';", role='migration_owner'), newer)

    def test_combined_path_still_extracts_validates_and_publishes(self):
        value = self.assertJsonObject(self.post('/internal/sync/ledgers'), 200)
        self.assertEqual(value['status'], 'SUCCEEDED')
        self.assertEqual(self.pg.sql(f"SELECT count(*) FROM finance.ledger_generation WHERE run_id='{value['runId']}';", role='migration_owner'), '1')


if __name__ == '__main__':
    unittest.main()
