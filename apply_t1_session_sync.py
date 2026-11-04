#!/usr/bin/env python3
"""Apply the reviewed manual TechnologyOne session-cookie sync wiring.

Usage (on Windows in the finance Mule checkout):
    py -3 apply_t1_session_sync.py --check
    py -3 apply_t1_session_sync.py --apply

No credentials are read or written by this script. Source files are backed up
inside .git/t1-session-sync-backup before changes are applied.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree


def once(source, old, new, label):
    count = source.count(old)
    if count != 1:
        raise ValueError(f"{label}: expected exactly one matching location; found {count}. No files were changed.")
    return source.replace(old, new, 1)


def require_flow_session(source, flow_name):
    prefix = f'    <flow name="{flow_name}"'
    start = source.find(prefix)
    if start < 0:
        raise ValueError(f"Cannot find flow {flow_name}")
    end = source.find('    </flow>', start)
    if end < 0:
        raise ValueError(f"Cannot find closing flow tag: {flow_name}")
    old_chunk = source[start:end + len('    </flow>')]
    if 'variableName="t1Session"' in old_chunk:
        raise ValueError(f"{flow_name} seems already modified. Refusing to duplicate session handling.")
    lines = old_chunk.splitlines()
    listener_close = next((i for i, line in enumerate(lines) if '</http:listener>' in line), -1)
    if listener_close < 0 or lines[-1].strip() != '</flow>':
        raise ValueError(f"Unexpected layout of {flow_name}")
    beginning = lines[:listener_close+1]
    body = [('        ' + line if line.strip() else line) for line in lines[listener_close+1:-1]]
    validation = [
        '        <!-- Accept a temporary session only for this loopback-bound manual request. -->',
        '        <set-variable variableName="t1Session" value="#[attributes.headers.\'x-t1-session\' default \'\']"/>',
        '        <choice>',
        '            <when expression="#[isBlank(vars.t1Session)]">',
        '                <set-variable variableName="httpStatus" value="#[400]"/>',
        '                <remove-variable variableName="t1Session"/>',
        '                <set-payload mimeType="application/json" value="#[write({status: \'FAILED\', errorCode: \'T1:SESSION_REQUIRED\'}, \'application/json\', {indent: false})]"/>',
        '            </when>',
        '            <otherwise>',
    ]
    ending = [
        '                <!-- Discard the session after success or handled failure. -->',
        '                <remove-variable variableName="t1Session"/>',
        '            </otherwise>',
        '        </choice>',
        '    </flow>',
    ]
    new_chunk = '\n'.join(beginning + validation + body + ending)
    return source[:start] + new_chunk + source[end+len('    </flow>'):]


def transform(files):
    out = {}
    p = 'src/main/mule/common.xml'
    s = files[p]
    s = once(s, '    <sub-flow name="t1-post-json">\n        <set-variable variableName="requestBody"',
             '''    <sub-flow name="t1-post-json">
        <choice>
            <when expression="#[isBlank(vars.t1Session default '')]">
                <raise-error type="T1:SESSION_REQUIRED" description="Temporary TechnologyOne session missing"/>
            </when>
        </choice>
        <set-variable variableName="requestBody"''', 'shared adapter validation')
    s = once(s, '<http:request config-ref="t1_http" method="POST"',
             '<http:request config-ref="t1_session_http" method="POST"', 'shared requester')
    s = once(s, "<http:headers>#[{'Content-Type': 'application/json', 'Accept': 'application/json'}]</http:headers>",
             "<http:headers>#[{'Content-Type': 'application/json', 'Accept': 'application/json', 'Cookie': vars.t1Session}]</http:headers>",
             'shared request headers')
    s = once(s, 'Service account authentication/authorisation rejected',
             'Temporary session authentication/authorisation rejected', 'authentication error description')
    out[p] = s

    for p, name in [
        ('src/main/mule/classifications.xml', 'manual-sync-classifications'),
        ('src/main/mule/jobs.xml', 'manual-sync-jobs'),
    ]:
        out[p] = require_flow_session(files[p], name)

    p = 'README.md'
    s = files[p]
    s = once(s, '  60-second timeout, HTTP BasicAuth placeholder, and bounded technical retries.',
             '  60-second timeout, per-request browser session cookie (development only), and bounded technical retries.', 'README adapter')
    s = once(s, '| `T1_SERVICE_USERNAME`, `T1_SERVICE_PASSWORD` | Supported unattended T1 account (to be confirmed) |',
             '| `x-t1-session` request header | Temporary TechnologyOne Cookie header for an authorised manual sync request; never store or log it |', 'README authentication table')
    s = once(s, '| `PG_HOST`, `PG_DATABASE`, `PG_WRITER_USERNAME`, `PG_WRITER_PASSWORD` | PostgreSQL writer connection |',
             '| `PG_HOST`, `PG_PORT`, `PG_DATABASE`, `PG_WRITER_USERNAME`, `PG_WRITER_PASSWORD` | PostgreSQL writer connection |', 'README DB table')
    s = once(s,
        '''**Do not use the Power BI POC session cookie.** BasicAuth is present in the
OpenAPI security scheme but its usability with an unattended City service
account has not been verified. Test that before deploying. Secure credentials
using approved Runtime Manager encrypted properties / secret management and
approved TLS; the sample does not itself configure PG TLS certificate
validation or enterprise observability policies.''',
        '''For authorised **local development only**, the manual synchronisation endpoints accept the caller's
short-lived TechnologyOne browser session in `x-t1-session`. Pass the exact
`Cookie` header value from an active session. Keep it out of Git, saved Postman
collections, shell history, logs, and the database. The endpoint binds to
`127.0.0.1`; do not expose it or schedule unattended runs using a personal cookie.
A missing session returns HTTP 400 without starting a sync run; an expired or
unauthorised session (401/403) fails the run without publication.

For production, provision an approved non-personal authentication method (for example,
OAuth 2.0 if supported by the required TechnologyOne APIs), secure the credentials
through an approved secrets facility, and require verified TLS for PostgreSQL.
The development database currently has no PostgreSQL TLS configuration and is
not approved by this project for transmitting sensitive financial data.''',
        'README security')
    s = once(s,
        "Invoke-RestMethod -Method Get  -Uri 'http://127.0.0.1:8081/internal/health'\nInvoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8081/internal/sync/classifications'\nInvoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8081/internal/sync/jobs'",
        "Invoke-RestMethod -Method Get -Uri 'http://127.0.0.1:8081/internal/health'\n# In Postman, POST to /internal/sync/classifications with x-t1-session containing\n# the Cookie header from your authenticated TechnologyOne browser session.\n# After verifying classification sync, POST to /internal/sync/jobs likewise.\n# Do not paste the cookie into commands, scripts, chat, or saved collections.",
        'README example commands')
    out[p] = s

    p = 'docs/acceptance_tests.md'
    s = files[p]
    s = once(s,
        '''Prerequisites: PostgreSQL migrations applied, controlled test service account
confirmed, private network path to TechnologyOne established. Do not use POC
browser session cookies in this integration.''',
        '''Prerequisites: PostgreSQL migrations applied, private network path to TechnologyOne
established, and an authorised temporary browser session for local manual testing.
This cookie-based path is development-only and must not become an unattended
service-account substitute. Use only synthetic or approved sanitised data until
the PostgreSQL transport security requirements are satisfied.''',
        'acceptance prerequisites')
    s = once(s,
        '''1. Import project into Studio; resolve connector artifacts; validate Mule XML
   and DataWeave. Ensure secrets are runtime-only. Use `Test Connection` for
   PostgreSQL and a non-mutating TechnologyOne API call.''',
        '''1. Import project into Studio/Code Builder; resolve connector artifacts; validate Mule XML
   and DataWeave. Ensure secrets are runtime-only. Use `/internal/health` for
   PostgreSQL and `/internal/test/t1-session` for a non-mutating TechnologyOne API call.
   Confirm POSTs to both `/internal/sync/*` endpoints **without** `x-t1-session`
   return HTTP 400 and create no `ops.sync_run` audit row.''',
        'acceptance initial checks')
    s = once(s,
        '2. POST `/internal/sync/classifications` on loopback. Expect `SUCCEEDED`;',
        '2. POST `/internal/sync/classifications` on loopback with the temporary\n   `x-t1-session` header (full authenticated Cookie header value). Do not store,\n   print, or share the cookie. Expect `SUCCEEDED`;',
        'acceptance classifications')
    s = once(s,
        '3. POST `/internal/sync/jobs`. Expect `SUCCEEDED`;',
        '3. POST `/internal/sync/jobs` with a valid `x-t1-session` header. Expect `SUCCEEDED`;',
        'acceptance jobs')
    s = once(s,
        '6. Return 401 or 403: job sync fails without splitting. Return 429: abort',
        '6. Return 401 or 403, or expire the cookie mid-pagination: sync fails without\n   splitting or publication. Return 429: abort',
        'acceptance auth failure')
    # Replace literal escaped newline sequences from the fixed description strings.
    s = s.replace('\\n   ', '\n   ')
    out[p] = s

    p = 'tests/test_scaffold.py'
    s = files[p]
    new_test = '''    def test_manual_sync_requires_temporary_session(self):
        http = '{http://www.mulesoft.org/schema/mule/http}'
        common = ElementTree.parse(ROOT / 'src/main/mule/common.xml').getroot()
        adapter = next(e for e in common if e.attrib.get('name') == 't1-post-json')
        request = adapter.find('.//' + http + 'request')
        self.assertIsNotNone(request)
        self.assertEqual(request.attrib['config-ref'], 't1_session_http')
        self.assertIn("'Cookie': vars.t1Session", request.find(http + 'headers').text)
        self.assertNotIn('http:basic-authentication', (ROOT / 'src/main/mule/common.xml').read_text())
        for filename, flow_name in (('classifications.xml', 'manual-sync-classifications'),
                                    ('jobs.xml', 'manual-sync-jobs')):
            root = ElementTree.parse(ROOT / 'src/main/mule' / filename).getroot()
            flow = next(e for e in root if e.attrib.get('name') == flow_name)
            self.assertTrue(any(e.attrib.get('variableName') == 't1Session'
                                for e in flow.iter(CORE + 'set-variable')))
            self.assertTrue(any('isBlank(vars.t1Session)' in e.attrib.get('expression', '')
                                for e in flow.iter(CORE + 'when')))
            self.assertTrue(any(e.attrib.get('variableName') == 't1Session'
                                for e in flow.iter(CORE + 'remove-variable')))
            choice = next(e for e in flow if e.tag == CORE + 'choice')
            reject = choice.find(CORE + 'when')
            self.assertEqual(reject.find(CORE + 'set-variable').attrib['value'], '#[400]')
            self.assertFalse(any(e.attrib.get('name') == 'audit-new-run'
                                 for e in reject.iter(CORE + 'flow-ref')))

'''
    # Existing test module imports ElementTree as ET.
    new_test = new_test.replace('ElementTree.parse', 'ET.parse')
    s = once(s, '    def test_compact_50_item_json_contract(self):',
             new_test + '    def test_compact_50_item_json_contract(self):',
             'test insertion')
    out[p] = s
    return out


def verify(files):
    core = '{http://www.mulesoft.org/schema/mule/core}'
    http = '{http://www.mulesoft.org/schema/mule/http}'
    docs = {}
    for path in ('src/main/mule/common.xml', 'src/main/mule/classifications.xml', 'src/main/mule/jobs.xml'):
        docs[path] = ElementTree.fromstring(files[path])
    common = docs['src/main/mule/common.xml']
    adapter = next(e for e in common if e.attrib.get('name') == 't1-post-json')
    request = adapter.find('.//' + http + 'request')
    assert request.attrib.get('config-ref') == 't1_session_http'
    assert "'Cookie': vars.t1Session" in request.find(http + 'headers').text
    assert 'http:basic-authentication' not in files['src/main/mule/common.xml']
    for f, flowname in [('src/main/mule/classifications.xml', 'manual-sync-classifications'), ('src/main/mule/jobs.xml', 'manual-sync-jobs')]:
        flow = next(e for e in docs[f] if e.attrib.get('name') == flowname)
        assert any(x.attrib.get('variableName') == 't1Session' for x in flow.iter(core+'set-variable'))
        assert any('isBlank(vars.t1Session)' in x.attrib.get('expression', '') for x in flow.iter(core+'when'))
        assert any(x.attrib.get('variableName') == 't1Session' for x in flow.iter(core+'remove-variable'))
        choice = next(e for e in flow if e.tag == core + 'choice')
        reject = choice.find(core+'when')
        assert not any(x.attrib.get('name') == 'audit-new-run' for x in reject.iter(core+'flow-ref'))
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path.cwd(), help='Mule project root (default: current directory)')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='Validate proposed edit without changing files')
    mode.add_argument('--apply', action='store_true', help='Create backup and apply reviewed edit')
    args = parser.parse_args()
    root = args.project.expanduser().resolve()
    paths = ('src/main/mule/common.xml', 'src/main/mule/classifications.xml',
             'src/main/mule/jobs.xml', 'README.md', 'docs/acceptance_tests.md', 'tests/test_scaffold.py')
    try:
        original = {p: (root/p).read_text(encoding='utf-8') for p in paths}
        changed = transform(original)
        verify(changed)
        for path in paths:
            print(f'Validated: {path}')
        if args.check:
            print('CHECK PASSED. No files changed.')
            return 0
        # Refuse to overwrite uncommitted work in any file this script modifies.
        status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--', *paths],
                                capture_output=True, text=True, check=False)
        if status.returncode != 0:
            raise ValueError('Could not check local Git working tree. Apply aborted.')
        if status.stdout.strip():
            raise ValueError('Targeted source files have uncommitted changes. Commit or stash them first:\n' + status.stdout)
        backup = root/'.git'/'t1-session-sync-backup'
        if not (root/'.git').is_dir():
            raise ValueError('Not a Git checkout (.git missing). Refusing to apply.')
        if backup.exists():
            raise ValueError('Backup already exists; refusing to overwrite it.')
        for rel in paths:
            target = backup/rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root/rel, target)
        for rel in paths:
            (root/rel).write_text(changed[rel], encoding='utf-8', newline='\n')
        print('APPLIED. Original files saved under .git/t1-session-sync-backup')
        print('Next: py -3 -m unittest discover -s tests -v')
        print('Review with: git diff --check && git diff')
        return 0
    except (OSError, ValueError, AssertionError, ElementTree.ParseError) as exc:
        print(f'FAILED: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
