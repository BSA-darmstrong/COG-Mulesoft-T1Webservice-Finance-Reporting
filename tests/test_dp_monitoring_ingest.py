import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools', 'dp_monitoring'))
import ingest_dp_jobs as m  # noqa: E402


def raw(**kw):
    r = {f: None for f in m.FIELDS}
    r.update(JOBNBR='1', JOBSTATUS='C', CRDATEI1='46356', CRTIMEI1='4')
    r.update(kw)
    return r


class TimeTests(unittest.TestCase):
    def test_hhmmss(self):
        self.assertEqual(m.hhmmss('4'), (dt.time(0, 0, 4), True))
        self.assertEqual(m.hhmmss('235859'), (dt.time(23, 58, 59), True))
        self.assertEqual(m.hhmmss('0'), (dt.time(0, 0, 0), True))
        self.assertEqual(m.hhmmss('246000'), (None, False))
        self.assertEqual(m.hhmmss('7099'), (None, False))
        self.assertEqual(m.hhmmss(None), (None, True))

    def test_missing_date_midnight_sentinel(self):
        f = []
        self.assertIsNone(m.combine('X', None, '0', f)); self.assertEqual(f, [])
        self.assertIsNone(m.combine('X', None, '120000', f)); self.assertEqual(f, ['X_DATE_MISSING'])
        self.assertEqual(m.combine('X', '46356', '0', []), dt.datetime(2026, 11, 30, 0, 0, 0))

    def test_duration_delay_and_flags(self):
        n = m.normalise(raw(STARTDATE='46356', STARTTIME='100000', ENDDATE='46356', ENDTIME='100130',
                            DELAYSTARTDATE='46356', DELAYSTARTTIME='95500'))
        self.assertEqual(n['execution_duration_seconds'], 90)
        self.assertEqual((n['scheduled_start_basis'], n['scheduled_start_delay_seconds']), ('DELAY_START', 300))
        bad = m.normalise(raw(STARTDATE='46356', STARTTIME='100000', ENDDATE='46356', ENDTIME='090000'))
        self.assertIsNone(bad['execution_duration_seconds']); self.assertIn('END_BEFORE_START', bad['time_quality_flags'])

    def test_unknown_status_preserved(self):
        self.assertEqual(m.normalise(raw(JOBSTATUS=' ZZ '))['job_status_code'], 'ZZ')


if __name__ == '__main__':
    unittest.main()
