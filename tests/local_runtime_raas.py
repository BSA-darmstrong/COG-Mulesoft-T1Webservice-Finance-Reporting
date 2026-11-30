"""Local Mule runtime test of the isolated RaaS TEST ingestion flow (src/main/mule/raas.xml). NO live TechnologyOne request, NO
existing database. A PRIVATE COPY of the installed Mule runtime (never modified), a disposable PostgreSQL cluster on 127.0.0.1 and a
loopback HTTPS stub that serves a SYNTHETIC RaaS response (31 fields, same shape and size class as the live TEST response).

Opt-in, like tests/local_runtime_acceptance.py:
  FINANCE_OFFLINE_PG_BIN   PostgreSQL bin directory         FINANCE_MULE_HOME  installed Mule standalone directory (copied)
  FINANCE_MULE_JAR         packaged JAR (default target/*-mule-application.jar)
  FINANCE_RAAS_MEASURE=1   also run the full-size measurement (about 208 MB decoded); writes tmp/raas-measurements/*.json
  FINANCE_RAAS_HEAPS       comma list of Mule heap sizes in MB for the measurement (default 1024; the installed runtime's heap)
  FINANCE_RAAS_ROWS        measurement row count (default 206639)

The stub proves local transport and memory behaviour on the REAL Mule 4.12.x runtime. It does not establish TechnologyOne behaviour,
source timing, authentication or financial correctness."""
import gzip
import json
import os
from pathlib import Path
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_runtime_acceptance as base  # noqa: E402

ROOT = base.ROOT
ENABLED = base.ENABLED
MEASURE = os.environ.get('FINANCE_RAAS_MEASURE') == '1'
SERVICE = 'COGFinanceLedgerExtractionTest'
RAAS_PATH = f'{base.BASE_PATH}/Api/RaaS/v1/{SERVICE}'
FIELDS = ['LEDGERNAME', 'INTERNALACCOUNT', 'ACCOUNTSHORTDESCRIPTION', 'PERIOD', 'AMOUNT', 'UNITS', 'CONTRACTCOMMITMENTAMOUNT1',
          'RECEIVEDPURCHASEORDERCOMMITMEN', 'EXPENSECOMMITMENTAMOUNT1', 'PURCHASEORDERCOMMITMENTAMOUNT1',
          'PURCHASEREQUISITIONCOMMITMENTA', 'REVENUECOMMITMENTAMOUNT1', 'ACCOUNT', 'ACCOUNTDESCRIPTION', 'CHARTNAME',
          'LEDGERACCOUNTSTATUS', 'SECTION', 'JOB', 'ACCOUNTTYPE', 'NATURALACCOUNTCOMPONENT', 'JOBDESCRIPTION', 'DIRECTORATE',
          'DIRECTORATEDESCRIPTION', 'PROGRAM', 'PROGRAMDESCRIPTION', 'SUBPROGRAM', 'SUBPROGRAMDESCRIPTION', 'JOBCLASSIFICATION',
          'JOBCLASSIFICATIONDESCRIPTION', 'AMOUNT2', 'UNITS2']
CANARY_AMOUNT = '-12345678901234567890.123456789'
CANARY_TINY = '0.000000000000000001'


def generate_payload(path, rows_target, accounts_target=32714, seed=7, canaries=True, target_row_bytes=1007):
    """Write a gzip RaaS envelope: rows are produced and compressed on the fly (never held in memory). Returns (rows, accounts, decoded_bytes)."""
    rnd = random.Random(seed)
    rows = accounts = decoded = 0
    zero = '0.0'
    with gzip.open(path, 'wb', compresslevel=6) as gz:
        def emit(text):
            nonlocal decoded
            data = text.encode('utf-8')
            decoded += len(data)
            gz.write(data)
        emit('{"DataSet":[')
        first = True
        per_account = max(1, rows_target // accounts_target)
        extra = rows_target - per_account * accounts_target
        for i in range(accounts_target):
            ledger = '27JLACT' if i % 2 == 0 else '27JLBUDA'
            internal = '%014d' % (10000000000000 + i * 17)
            job = '%05d' % (10000 + i % 1419)
            ext = '%02d-%s-%04d-%03d' % (10 + i % 40, job, i % 475, i % 7)
            desc = ('Synthetic account %d' % i).ljust(60) + 'Expenditure     Capital         General'
            n = per_account + (1 if i < extra else 0)
            common = {
                'LEDGERNAME': ledger, 'INTERNALACCOUNT': internal, 'ACCOUNTSHORTDESCRIPTION': 'Capital', 'ACCOUNT': ext,
                'ACCOUNTDESCRIPTION': desc, 'CHARTNAME': 'JOBCHRT2', 'LEDGERACCOUNTSTATUS': 'A' if i % 100 else 'I',
                'SECTION': ext[:2], 'JOB': job, 'ACCOUNTTYPE': str(i % 5), 'NATURALACCOUNTCOMPONENT': '%04d' % (i % 475),
                'JOBDESCRIPTION': 'Synthetic job %s' % job, 'DIRECTORATE': str(i % 6), 'DIRECTORATEDESCRIPTION': 'Directorate %d' % (i % 6),
                'PROGRAM': str(i % 11), 'PROGRAMDESCRIPTION': 'Program %d' % (i % 11), 'SUBPROGRAM': str(i % 34),
                'SUBPROGRAMDESCRIPTION': 'Subprogram %d' % (i % 34), 'JOBCLASSIFICATION': 'C%03d' % (i % 118),
                'JOBCLASSIFICATIONDESCRIPTION': 'Classification %d' % (i % 117)}
            if canaries and i == 0:
                common['INTERNALACCOUNT'] = '0000000000000'
                common['SECTION'], common['JOB'], common['ACCOUNT'] = '00', '00123', '00-00123-0000-000'
            def render(p, amount, amount2, purchase_order):
                nums = {'PERIOD': str(p), 'AMOUNT': amount, 'UNITS': zero, 'CONTRACTCOMMITMENTAMOUNT1': zero,
                        'RECEIVEDPURCHASEORDERCOMMITMEN': zero, 'EXPENSECOMMITMENTAMOUNT1': zero,
                        'PURCHASEORDERCOMMITMENTAMOUNT1': purchase_order, 'PURCHASEREQUISITIONCOMMITMENTA': zero,
                        'REVENUECOMMITMENTAMOUNT1': zero, 'AMOUNT2': amount2, 'UNITS2': zero}
                return '{' + ','.join('"%s":%s' % (f, nums[f]) if f in nums else '"%s":%s' % (f, json.dumps(common[f])) for f in FIELDS) + '}'
            po = '454.55' if i % 50 == 0 else zero
            # Account attributes must be identical on every period row (as in the live data): pad ONCE per account, from a typical row,
            # so the decoded size matches the live response (about 1,007 bytes per row).
            pad = target_row_bytes - len(render(0, '1234567.89', '1234.56', po))
            if pad > 0:
                common['ACCOUNTDESCRIPTION'] += ' ' * pad
            for p in range(n):
                amount = zero if (canaries and i == 0 and p == 1) else '%d.%02d' % (rnd.randint(-5000000, 5000000), rnd.randint(0, 99))
                if canaries and i == 0 and p == 0:
                    amount = CANARY_AMOUNT
                amount2 = CANARY_TINY if (canaries and i == 0 and p == 0) else '%d.%02d' % (rnd.randint(-5000, 5000), rnd.randint(0, 99))
                text = render(p, amount, amount2, po)
                emit(text if first else ',' + text)
                first = False
                rows += 1
            accounts += 1
        emit('],"TotalRecordCount":%d,"Key":"synthetic-key","Messages":[]}' % rows)
    return rows, accounts, decoded


class RaasStub:
    """Loopback HTTPS stand-in for the RaaS endpoint. scenario: ok | error_envelope | status_500 | status_401 | no_trailer"""

    def __init__(self, directory, payload_path):
        self.requests = []
        self.scenario = 'ok'
        self.payload_path = payload_path
        key, cert = directory / 'stub-key.pem', directory / 'stub-cert.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert),
                        '-subj', '/CN=localhost', '-days', '2', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'],
                       check=True, capture_output=True)
        self.truststore = directory / 'stub-trust.jks'
        subprocess.run(['keytool', '-importcert', '-noprompt', '-alias', 'stub', '-file', str(cert), '-keystore', str(self.truststore),
                        '-storepass', 'changeit', '-storetype', 'JKS'], check=True, capture_output=True)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_GET(self):
                stub.requests.append({'path': self.path, 'cookie_ok': self.headers.get('Cookie') == base.SESSION,
                                      'accept_encoding': self.headers.get('Accept-Encoding')})
                if not self.path.startswith(RAAS_PATH + '?'):
                    self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers(); return
                if stub.scenario in ('status_500', 'status_401'):
                    self.send_response(500 if stub.scenario == 'status_500' else 401)
                    self.send_header('Content-Length', '0'); self.end_headers(); return
                if stub.scenario == 'error_envelope':
                    out = json.dumps({'Messages': [{'Code': 'CPM0014', 'Text': 'Database execution error'}], 'Key': 'k'}).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json; charset=utf-8')
                    self.send_header('Content-Length', str(len(out))); self.end_headers(); self.wfile.write(out); return
                if stub.scenario in ('tamper_messages', 'tamper_total'):   # small payloads only: rewrite the envelope trailer
                    with gzip.open(stub.payload_path, 'rb') as f:
                        doc = f.read().decode('utf-8')
                    if stub.scenario == 'tamper_messages':
                        doc = doc.replace('"Messages":[]', '"Messages":[{"Code":"X","Text":"y"}]')
                    else:
                        doc = re.sub(r'"TotalRecordCount":(\d+)', lambda m: '"TotalRecordCount":%d' % (int(m.group(1)) + 1), doc)
                    out = doc.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json; charset=utf-8')
                    self.send_header('Content-Length', str(len(out))); self.end_headers(); self.wfile.write(out); return
                gzip_ok = 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()
                if gzip_ok:
                    size = os.path.getsize(stub.payload_path)
                else:   # identity: serve the decoded document (size from the gzip ISIZE trailer)
                    with open(stub.payload_path, 'rb') as f:
                        f.seek(-4, 2)
                        size = int.from_bytes(f.read(4), 'little')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                if gzip_ok:
                    self.send_header('Content-Encoding', 'gzip')
                self.send_header('Content-Length', str(size))
                self.end_headers()
                source = open(stub.payload_path, 'rb') if gzip_ok else gzip.open(stub.payload_path, 'rb')
                with source as f:
                    while True:
                        b = f.read(65536)
                        if not b:
                            break
                        self.wfile.write(b)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class RaasMule:
    """Private copy of the installed runtime with an explicit heap size; samples the JVM while a request runs."""

    def __init__(self, directory, postgres, stub, overrides, heap_mb=1024):
        self.home = directory / 'mule'
        shutil.copytree(base.MULE_HOME, self.home, ignore=shutil.ignore_patterns('logs', 'apps', 'domains'))
        for sub in ('logs', 'apps', 'domains'):
            (self.home / sub).mkdir(exist_ok=True)
        (self.home / 'conf/wrapper-additional.conf').write_text('# replaced for isolated local test\n')
        # Heap: wrapper.conf (1024 MB) is authoritative, so edit the PRIVATE copy's two properties (the installed runtime is never touched).
        wc = self.home / 'conf/wrapper.conf'
        text = wc.read_text()
        text = re.sub(r'(?m)^wrapper\.java\.initmemory=.*$', 'wrapper.java.initmemory=%d' % heap_mb, text)
        text = re.sub(r'(?m)^wrapper\.java\.maxmemory=.*$', 'wrapper.java.maxmemory=%d' % heap_mb, text)
        wc.write_text(text)
        shutil.copy(base.JAR, self.home / 'apps' / Path(base.JAR).name)
        self.heap_mb = heap_mb
        self.port = base.free_port()
        props = {'admin.port': self.port, 't1.host': 'localhost', 't1.port': stub.port, 't1.basePath': base.BASE_PATH,
                 't1.timeoutMs': 60000, 'sync.maxRetries': 0, 'sync.retryDelayMs': 100,
                 'pg.host': '127.0.0.1', 'pg.port': postgres.port, 'pg.database': 'postgres',
                 'pg.user': 'mule_writer_login', 'pg.password': 'unused',
                 'raas.enabled': 'true', 'raas.sourceEnvironment': 'TEST',
                 'javax.net.ssl.trustStore': base.short_path(stub.truststore), 'javax.net.ssl.trustStorePassword': 'changeit'}
        props.update(overrides)
        env = dict(os.environ, JAVA_HOME=base.short_path(os.environ['JAVA_HOME']))
        self.logpath = directory / f'mule-{self.port}.log'
        self.log = open(self.logpath, 'wb')
        self.marker = self.home.parent.name.replace("'", "''")
        self.process = subprocess.Popen([str(self.home / 'bin/mule.bat'), 'console'] + [f'-M-D{k}={v}' for k, v in props.items()],
                                        cwd=str(self.home), stdout=self.log, stderr=subprocess.STDOUT, env=env,
                                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        deadline = time.time() + 300
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError('Mule exited early: ' + self.tail())
            if re.search(r'DEPLOYED', self.logpath.read_text(errors='replace')):
                return
            time.sleep(2)
        raise RuntimeError('Mule did not deploy: ' + self.tail())

    def tail(self, n=2500):
        return self.logpath.read_text(errors='replace')[-n:]

    def jvm_pid(self):
        out = subprocess.run(['powershell', '-NoProfile', '-Command',
                              "Get-CimInstance Win32_Process -Filter \"Name='java.exe'\" | Where-Object { $_.CommandLine -and "
                              "$_.CommandLine.Contains('" + self.marker + "') } | Select-Object -First 1 -ExpandProperty ProcessId"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        return int(out) if out.isdigit() else None

    def request(self, method, path, headers=None, data=None, timeout=1800):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method, headers=headers or {},
                                     data=None if data is None else data.encode('utf-8'))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.status, response.headers.get('Content-Type'), response.read().decode('utf-8')
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get('Content-Type'), error.read().decode('utf-8')

    def effective_max_heap_mb(self, pid):
        """The JVM's ACTUAL MaxHeapSize (jcmd VM.flags), so a measurement can never silently run at a different heap than intended."""
        if not pid:
            return None
        try:
            out = subprocess.run([str(Path(os.environ['JAVA_HOME']) / 'bin' / 'jcmd.exe'), str(pid), 'VM.flags'],
                                 capture_output=True, text=True, timeout=30).stdout
            m = re.search(r'-XX:MaxHeapSize=(\d+)', out)
            return round(int(m.group(1)) / 1048576) if m else None
        except Exception:   # noqa: BLE001
            return None

    def measure_during(self, call, interval=0.5):
        """Run call() while sampling the JVM (jstat -gc heap used; working set). Returns (result, summary)."""
        pid = self.jvm_pid()
        samples, stop = [], threading.Event()
        jstat = str(Path(os.environ['JAVA_HOME']) / 'bin' / 'jstat.exe')

        def sample():
            while not stop.is_set():
                try:
                    out = subprocess.run([jstat, '-gc', str(pid)], capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
                    head, vals = out[0].split(), [float(x) for x in out[-1].split()]
                    g = dict(zip(head, vals))
                    used_kb = g['S0U'] + g['S1U'] + g['EU'] + g['OU']
                    ws = subprocess.run(['powershell', '-NoProfile', '-Command', f'(Get-Process -Id {pid}).WorkingSet64'],
                                        capture_output=True, text=True, timeout=10).stdout.strip()
                    samples.append({'t': time.time(), 'heap_used_mb': used_kb / 1024, 'old_used_mb': g['OU'] / 1024,
                                    'working_set_mb': int(ws) / 1048576 if ws.isdigit() else None,
                                    'gc_count': g['YGC'] + g['FGC'], 'gc_seconds': g['GCT']})
                except Exception:   # noqa: BLE001 - sampling is best effort
                    pass
                stop.wait(interval)
        thread = threading.Thread(target=sample, daemon=True)
        t0 = time.time()
        if pid:
            thread.start()
        try:
            result = call()
        finally:
            stop.set()
            thread.join(timeout=15)
        wall = time.time() - t0
        live_after_gc = None
        if pid:   # live set: force a full GC after the request and read what survives
            try:
                subprocess.run([str(Path(os.environ['JAVA_HOME']) / 'bin' / 'jcmd.exe'), str(pid), 'GC.run'], capture_output=True, timeout=60)
                out = subprocess.run([jstat, '-gc', str(pid)], capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
                g = dict(zip(out[0].split(), [float(x) for x in out[-1].split()]))
                live_after_gc = round((g['S0U'] + g['S1U'] + g['EU'] + g['OU']) / 1024, 1)
            except Exception:   # noqa: BLE001
                pass
        summary = {'jvm_pid_found': bool(pid), 'wall_seconds': round(wall, 1), 'heap_max_mb': self.heap_mb, 'samples': len(samples),
                   'effective_max_heap_mb': self.effective_max_heap_mb(pid), 'heap_used_after_full_gc_mb': live_after_gc}
        if samples:
            summary.update({'peak_heap_used_mb': round(max(s['heap_used_mb'] for s in samples), 1),
                            'peak_old_gen_used_mb': round(max(s['old_used_mb'] for s in samples), 1),
                            'peak_working_set_mb': round(max(s['working_set_mb'] or 0 for s in samples), 1),
                            'gc_collections_during': int(samples[-1]['gc_count'] - samples[0]['gc_count']),
                            'gc_seconds_during': round(samples[-1]['gc_seconds'] - samples[0]['gc_seconds'], 2)})
        return result, summary

    def stop(self):
        try:
            subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'], capture_output=True)
            subprocess.run(['powershell', '-NoProfile', '-Command',
                            "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains('"
                            + self.marker + "') -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                           capture_output=True, timeout=60)
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass
        finally:
            self.log.close()
            if os.environ.get('FINANCE_KEEP_LOGS'):
                shutil.copy(self.logpath, Path(os.environ['FINANCE_KEEP_LOGS']) / self.logpath.name)


class Environment:
    """Disposable PG + loopback stub + private Mule. One per scenario group."""

    def __init__(self, payload_path, overrides=None, heap_mb=1024):
        self.tmp_name = tempfile.mkdtemp(prefix='finance-raas-runtime-')   # not TemporaryDirectory: Windows can hold runtime files briefly
        directory = Path(self.tmp_name)
        self.stub = self.pg = self.mule = None
        try:
            self.stub = RaasStub(directory, payload_path)
            self.pg = base.Postgres(directory)
            self.pg.sql((ROOT / 'db/grants_raas.sql').read_text(), role='migration_owner')
            self.mule = RaasMule(directory, self.pg, self.stub, overrides or {}, heap_mb)
        except Exception:
            self.close()
            raise

    def post(self, path='/internal/sync/raas/stage', session=True, data='{}'):
        headers = {'Content-Type': 'application/json'}
        if session:
            headers['x-t1-session'] = base.SESSION
        return self.mule.request('POST', path, headers, data)

    def q(self, sql):
        return self.pg.sql(sql, role='migration_owner')

    def close(self):
        for part in (self.mule, self.pg, self.stub):
            if part:
                try:
                    part.stop()
                except Exception:   # noqa: BLE001
                    pass
        for _ in range(10):
            shutil.rmtree(self.tmp_name, ignore_errors=True)
            if not Path(self.tmp_name).exists():
                break
            time.sleep(3)


def parsed(result):
    status, ctype, text = result
    try:
        return status, ctype, json.loads(text), text
    except ValueError:
        raise AssertionError(f'HTTP {status} {ctype} body is not JSON: {text[:300]!r}')


def synthetic(rows, name):
    folder = Path(os.environ.get('FINANCE_RAAS_SYNTHETIC_DIR') or Path(tempfile.gettempdir()) / 'finance-raas-synthetic')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name}-{rows}.json.gz'
    if not path.exists():
        tmp = path.with_suffix('.part')
        generate_payload(tmp, rows, accounts_target=min(32714, max(2, rows // 6)))
        tmp.replace(path)
    return path


@unittest.skipUnless(ENABLED, 'Set FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME')
class DisabledByDefault(unittest.TestCase):
    """Committed defaults: the RaaS trigger is disabled and does nothing (no property overrides except TEST wiring)."""

    @classmethod
    def setUpClass(cls):
        cls.env = Environment(synthetic(60, 'small'), {'raas.enabled': 'false', 'raas.sourceEnvironment': 'UNCONFIGURED'})

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def test_disabled_rejects_before_any_source_or_database_work(self):
        for session in (False, True):
            status, ctype, value, text = parsed(self.env.post(session=session))
            self.assertEqual((status, value), (503, {'status': 'DISABLED', 'errorCode': 'RAAS:DISABLED'}), text)
            self.assertTrue(ctype.startswith('application/json'))
        self.assertEqual(self.env.stub.requests, [])
        self.assertEqual(self.env.q('SELECT count(*) FROM raas.run;'), '0')


@unittest.skipUnless(ENABLED, 'Set FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME')
class EnabledSmallPayload(unittest.TestCase):
    """Enabled with a small synthetic payload: behaviour, exactness, safety. Small chunk size forces several chunks."""
    ROWS = 600

    @classmethod
    def setUpClass(cls):
        cls.env = Environment(synthetic(cls.ROWS, 'small'), {'raas.chunkRows': 100, 'raas.minAccounts': 1})

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def setUp(self):
        self.env.stub.scenario = 'ok'

    def finance_state(self):
        return self.env.q("SELECT (SELECT count(*) FROM finance.ledger_generation)||'|'||(SELECT count(*) FROM finance.ledger_current)||'|'"
                          "||(SELECT count(*) FROM finance.ledger_snapshot_balance)||'|'||(SELECT count(*) FROM ops.sync_run)")

    def test_session_required_and_configuration_gate(self):
        before = len(self.env.stub.requests)
        status, _, value, text = parsed(self.env.post(session=False))
        self.assertEqual((status, value), (400, {'status': 'FAILED', 'errorCode': 'T1:SESSION_REQUIRED'}), text)
        self.assertEqual(len(self.env.stub.requests), before)

    def test_stage_validates_and_never_publishes(self):
        state = self.finance_state()
        requests_before = len(self.env.stub.requests)
        status, ctype, value, text = parsed(self.env.post())
        self.assertEqual(status, 200, text)
        self.assertTrue(ctype.startswith('application/json'))
        self.assertEqual((value['status'], value['promotion']), ('STAGED', 'NOT_PROMOTED'), text)
        v = value['validation']
        self.assertEqual((v['stagedRows'], v['declaredTotal'], v['published']), (self.ROWS, self.ROWS, False))
        self.assertGreater(value['chunks'], 1)
        run = value['runId']
        # one source request, authenticated, gzip requested, nothing retried
        self.assertEqual(len(self.env.stub.requests), requests_before + 1)
        self.assertTrue(self.env.stub.requests[-1]['cookie_ok'])
        self.assertEqual(self.env.stub.requests[-1]['accept_encoding'], 'identity')   # the requester cannot decompress (see raas.xml)
        self.assertEqual(self.env.q(f"SELECT status||'|'||promotion_status||'|'||declared_total_records||'|'||source_key||'|'||coalesce(content_encoding,'') FROM raas.run WHERE run_id='{run}';"),
                         f'VALIDATED|NOT_PROMOTED|{self.ROWS}|synthetic-key|identity')
        self.assertEqual(self.env.q(f"SELECT count(*) FROM raas.chunk WHERE run_id='{run}';"), str(value['chunks']))
        # exact decimals and string identifiers through gzip -> Mule streaming -> DataWeave -> JDBC -> jsonb -> numeric
        self.assertEqual(self.env.q(f"SELECT amount::text||'|'||amount2::text FROM raas.period_balance WHERE run_id='{run}' AND account_number_internal='0000000000000' AND source_period=0;"),
                         f'{CANARY_AMOUNT}|{CANARY_TINY}')
        self.assertEqual(self.env.q(f"SELECT section||'|'||job||'|'||account_number_external FROM raas.account WHERE run_id='{run}' AND account_number_internal='0000000000000';"),
                         '00|00123|00-00123-0000-000')
        # the existing reporting contract and audit tables are untouched
        self.assertEqual(self.finance_state(), state)

    def test_error_envelope_fails_the_run_without_staging(self):
        self.env.stub.scenario = 'error_envelope'
        status, _, value, text = parsed(self.env.post())
        self.assertEqual((status, value['status'], value['auditRecorded']), (502, 'FAILED', True), text)
        self.assertEqual(value['errorCode'], 'RAAS:NO_DATASET')
        self.assertNotIn('CPM0014', text)                     # no source message or body is echoed
        self.assertEqual(self.env.q(f"SELECT status||'|'||error_code||'|'||(SELECT count(*) FROM raas.period_balance WHERE run_id=r.run_id) FROM raas.run r WHERE run_id='{value['runId']}';"),
                         'FAILED|RAAS:NO_DATASET|0')

    def test_source_status_failures_are_classified_and_audited(self):
        for scenario, code in (('status_500', 'HTTP:INTERNAL_SERVER_ERROR'), ('status_401', 'T1:AUTH_FAILURE')):
            self.env.stub.scenario = scenario
            status, _, value, text = parsed(self.env.post())
            self.assertEqual((status, value['status'], value['errorCode'], value['auditRecorded']), (502, 'FAILED', code, True), text)
            self.assertNotIn(base.SESSION, text)

    def test_tampered_trailer_is_rejected_and_the_run_is_failed_not_validated(self):
        for scenario in ('tamper_messages', 'tamper_total'):
            self.env.stub.scenario = scenario
            status, _, value, text = parsed(self.env.post())
            self.assertEqual((status, value['status'], value['errorCode']), (502, 'FAILED', 'DB:QUERY_EXECUTION'), text)
            self.assertEqual(self.env.q(f"SELECT status FROM raas.run WHERE run_id='{value['runId']}';"), 'FAILED')
            self.assertEqual(self.env.q("SELECT count(*) FROM finance.ledger_generation;"), '0')

    def test_runs_are_independent_and_ordered(self):
        a = parsed(self.env.post())[2]['runId']
        b = parsed(self.env.post())[2]['runId']
        self.assertNotEqual(a, b)
        self.assertEqual(self.env.q(f"SELECT (SELECT raas_sequence FROM raas.run WHERE run_id='{b}') > (SELECT raas_sequence FROM raas.run WHERE run_id='{a}');"), 't')


@unittest.skipUnless(ENABLED and MEASURE, 'Set FINANCE_RAAS_MEASURE=1 (full-size payload; several minutes)')
class FullSizeMeasurement(unittest.TestCase):
    """Real Mule runtime memory/time behaviour at the live payload size class (default 206,639 rows, about 208 MB decoded)."""

    def test_measure(self):
        rows = int(os.environ.get('FINANCE_RAAS_ROWS', '206639'))
        heaps = [int(x) for x in os.environ.get('FINANCE_RAAS_HEAPS', '1024').split(',')]
        chunk = int(os.environ.get('FINANCE_RAAS_CHUNK', '2000'))
        payload = synthetic(rows, 'full')
        results = []
        for heap in heaps:
            env = Environment(payload, {'raas.chunkRows': chunk}, heap_mb=heap)
            try:
                (result, summary) = env.mule.measure_during(lambda: env.post())
                status, _, text = result
                entry = {'heap_mb': heap, 'chunk_rows': chunk, 'http_status': status, 'payload_wire_bytes': os.path.getsize(payload),
                         'rows_requested': rows, **summary}
                try:
                    value = json.loads(text)
                    entry.update({'status': value.get('status'), 'error_code': value.get('errorCode'),
                                  'chunks': value.get('chunks'), 'mule_elapsed_ms': value.get('muleElapsedMs')})
                    self.assertEqual(entry.get('effective_max_heap_mb'), heap, 'the JVM heap is not the intended one: measurement invalid')
                    if value.get('status') == 'STAGED':
                        run = value['runId']
                        entry['staged_rows'] = int(env.q(f"SELECT count(*) FROM raas.period_balance WHERE run_id='{run}';"))
                        entry['accounts'] = int(env.q(f"SELECT count(*) FROM raas.account WHERE run_id='{run}';"))
                        entry['decoded_bytes_header_in_db'] = env.q(f"SELECT coalesce(decoded_bytes::text,'null') FROM raas.run WHERE run_id='{run}';")
                        entry['stream'] = 'non-repeatable single pass; no spill to disk'
                except ValueError:
                    entry['body_excerpt'] = text[:200]
                log = env.mule.tail(6000)
                entry['out_of_memory_in_log'] = 'OutOfMemoryError' in log
                results.append(entry)
            finally:
                env.close()
        out = ROOT / 'tmp' / 'raas-measurements'
        out.mkdir(parents=True, exist_ok=True)
        path = out / ('mule-raas-%s.json' % time.strftime('%Y%m%d-%H%M%S'))
        with open(path, 'x', encoding='utf-8') as f:
            json.dump({'synthetic': True, 'note': 'Synthetic payload through the real Mule runtime; not TechnologyOne behaviour.',
                       'results': results}, f, indent=2)
        print(json.dumps(results, indent=2))


if __name__ == '__main__':
    unittest.main()
