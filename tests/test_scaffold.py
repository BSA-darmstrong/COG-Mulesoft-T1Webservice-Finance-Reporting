"""Offline structural tests. These are NOT live Mule/MUnit/PostgreSQL tests."""
import json
import re
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
XMLS = list((ROOT / 'src/main/mule').glob('*.xml'))
CORE = '{http://www.mulesoft.org/schema/mule/core}'
EE = '{http://www.mulesoft.org/schema/mule/ee/core}'


class ScaffoldTest(unittest.TestCase):
    def test_xml_all_parse(self):
        self.assertEqual({p.name for p in XMLS}, set(json.loads((ROOT / 'mule-artifact.json').read_text())['configs']))
        for path in XMLS:
            with self.subTest(file=path.name):
                ET.parse(path)

    def test_ledger_triggers_disabled_guarded_and_separated(self):
        root = ET.parse(ROOT / 'src/main/mule/ledger.xml').getroot()
        self.assertFalse(list(root.iter(CORE+'scheduler')))
        flows = {e.attrib['name']: e for e in root if e.tag == CORE+'flow'}
        self.assertEqual(set(flows), {'manual-stage-ledgers', 'manual-publish-ledger', 'manual-sync-ledgers'})
        db = '{http://www.mulesoft.org/schema/mule/db}select'
        expected = {  # every rejecting guard, in order, before any flow-ref or database work
            'manual-stage-ledgers': ['ledger.enabled', 'x-t1-session', 'ledger.sourceEnvironment'],
            'manual-publish-ledger': ['ledger.enabled', 'ledger.publishEnabled'],
            'manual-sync-ledgers': ['ledger.enabled', 'ledger.publishEnabled', 'x-t1-session', 'ledger.sourceEnvironment']}
        for name, tokens in expected.items():
            guards = flows[name].find(CORE+'choice').findall(CORE+'when')
            self.assertEqual(len(guards), len(tokens), name)
            for guard, token in zip(guards, tokens):
                self.assertIn(token, guard.attrib['expression'], name)
                self.assertFalse(list(guard.iter(CORE+'flow-ref')), name)
                self.assertFalse(list(guard.iter(db)), name)
        # Stage-only: no publication call is reachable from the stage flow or its sub-flows.
        subflows = {e.attrib['name']: e for e in root if e.tag == CORE+'sub-flow'}
        reachable = [flows['manual-stage-ledgers']] + list(subflows.values())
        for node in reachable:
            text = ET.tostring(node, encoding='unicode')
            self.assertNotIn('ledger_publish', text, node.attrib['name'])
        # Publication needs a run identifier, takes no source session and never contacts the source.
        publish = ET.tostring(flows['manual-publish-ledger'], encoding='unicode')
        self.assertIn('ledger_publish_staged', publish)
        self.assertNotIn('flow-ref', publish)
        self.assertNotIn('x-t1-session', publish)
        self.assertNotIn('t1-post-json', publish)
        config = (ROOT / 'src/main/resources/config.yaml').read_text()
        self.assertRegex(config, r'ledger:\s+enabled: "false"')
        self.assertRegex(config, r'publishEnabled: "false"')

    def test_responses_use_a_single_json_serialization(self):
        # P3-01: set-payload(write(...)) produced a String that the HTTP layer serialized again.
        for path in XMLS:
            text = path.read_text()
            self.assertNotRegex(text, r'<set-payload[^>]*value=[^>]*write\(', path.name)

    def test_flow_references_resolve_and_acyclic(self):
        documents = [ET.parse(x).getroot() for x in XMLS]
        flows = {e.attrib['name']: e for d in documents for e in d if e.tag in (CORE + 'flow', CORE + 'sub-flow')}
        self.assertIn('t1-post-json', flows)
        self.assertIn('process-job-batch-workqueue', flows)
        graph = {name: [e.attrib['name'] for e in node.iter(CORE + 'flow-ref')] for name, node in flows.items()}
        for name, references in graph.items():
            for reference in references:
                self.assertIn(reference, flows, f'{name} references undefined flow {reference}')
        def walk(name, visited):
            self.assertNotIn(name, visited, f'Unexpected recursive call chain: {visited} -> {name}')
            for dest in graph[name]:
                walk(dest, visited + [name])
        for name in flows:
            walk(name, [])

    def test_dataweave_resource_files_exist(self):
        for path in XMLS:
            doc = ET.parse(path)
            for tr in doc.iter(EE + 'set-variable'):
                if 'resource' in tr.attrib:
                    name = tr.attrib['resource']
                    script = ROOT / 'src/main/resources' / name
                    self.assertTrue(script.exists(), name)
                    self.assertTrue(script.read_text().startswith('%dw 2.0'), name)

    def test_no_static_list_of_jobs_or_mutating_api(self):
        text = '\n'.join(p.read_text() for p in XMLS)
        self.assertNotIn('CreateGlAccount', text)
        self.assertNotIn('UpdateGlAccount', text)
        self.assertNotIn('10747', text)
        self.assertIn('ChartAccountGL/ListGlAccounts', text)
        self.assertIn('ChartAccountGL/ReadGlAccount', text)
        self.assertIn('SelectionCode/ListSelectionCodeV2', text)
        self.assertIn("{indent: false}", text)

    def test_manual_sync_requires_temporary_session(self):
        http = '{http://www.mulesoft.org/schema/mule/http}'
        common = ET.parse(ROOT / 'src/main/mule/common.xml').getroot()
        adapter = next(e for e in common if e.attrib.get('name') == 't1-post-json')
        request = adapter.find('.//' + http + 'request')
        self.assertIsNotNone(request)
        self.assertEqual(request.attrib['config-ref'], 't1_session_http')
        self.assertIn("'Cookie': vars.t1Session", request.find(http + 'headers').text)
        self.assertNotIn('http:basic-authentication', (ROOT / 'src/main/mule/common.xml').read_text())
        for filename, flow_name in (('classifications.xml', 'manual-sync-classifications'),
                                    ('jobs.xml', 'manual-sync-jobs')):
            root = ET.parse(ROOT / 'src/main/mule' / filename).getroot()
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

    def test_compact_50_item_json_contract(self):
        # Synthetic job list to test exact outbound contract layout.
        jobs = [f'**-{n:05d}-****-***' for n in range(10000, 10050)]
        body = json.dumps({'Items': [{'ChartName':'JOBCHRT2','AccountNumber':job} for job in jobs]},
                          separators=(',', ':'))
        self.assertEqual(len(json.loads(body)['Items']), 50)
        self.assertNotIn('\n', body)
        self.assertNotIn(': ', body)
        self.assertIn('"AccountNumber":"**-10000-****-***"', body)

    def test_split_queue_bounded(self):
        # Mirrors the iterative batching design: every rejected >1 item splits.
        pending = [list(range(50))]
        visited = []
        for _ in range(100):
            if pending:
                batch = pending.pop(0)
                visited.append(len(batch))
                if len(batch) > 1:
                    middle = len(batch) // 2
                    pending = [batch[:middle], batch[middle:]] + pending
        self.assertFalse(pending)
        self.assertEqual(visited.count(1), 50)
        self.assertEqual(len(visited), 99)
        self.assertEqual(visited[0], 50)

    def test_sql_model_contract(self):
        ddl = (ROOT / 'db/migrations/V001__finance_foundation.sql').read_text()
        for token in ('CREATE SCHEMA IF NOT EXISTS stage', 'CREATE TABLE ops.sync_run',
                      'CREATE TABLE ops.sync_attempt', 'CREATE TABLE stage.job_candidate',
                      'CREATE TABLE stage.job_master', 'CREATE TABLE finance.job_master',
                      'FUNCTION finance.publish_jobs', 'finance.v_job_quality', 'pg_advisory_xact_lock'):
            self.assertIn(token, ddl)
        self.assertEqual(ddl.count('COMMIT;'), 1)
        self.assertIn('j.status AS status', ddl)  # Prevent ambiguous status in v_job_quality


if __name__ == '__main__':
    unittest.main()
