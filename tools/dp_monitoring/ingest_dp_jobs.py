#!/usr/bin/env python
"""Repeatable TEST-only ingestion of a TechnologyOne DP monitoring Excel export into dp_monitoring (V005).

Standard library only; loads through the PostgreSQL client (psql). Passwords are never accepted as arguments: use PGPASSWORD or pgpass.
Re-running with the same file bytes is a no-op (unique snapshot_kind + sha256). Everything is loaded in ONE transaction.

  python -I ingest_dp_jobs.py --kind FINISHED    --file "COG DP Monitoring - Ci Jobs - TEST (1).xlsx"
  python -I ingest_dp_jobs.py --kind OUTSTANDING --file "COG DP Monitoring - Ci Jobs - TEST (3).xlsx"
  add --dry-run to parse/validate/summarise offline (no database), --emit-sql PATH to keep the generated load script.
"""
import argparse
import datetime as dt
import hashlib
import os
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from decimal import Decimal, InvalidOperation

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xlsx_reader import read_rows  # noqa: E402

TOOL_VERSION = 'dp-ingest-1.0'
FIELDS = ('JOBNBR JOBDESCR JOBTYPE JOBSTATUS PROCOBJECTNAME PROCMETHODNAME ASSIGNIND ASSIGNTOTYPE ASSIGNTONAME PRIORITYLEVEL HOLDIND '
          'DELAYSTARTIND DELAYSTARTDATE DELAYSTARTTIME CANCELIND CANCELDATE CANCELTIME RECURIND RECURFREQTYPE RECURFREQUNITS RECURENDIND '
          'RECURENDDATE RECURENDCOUNT RUNCOUNT STARTDATE STARTTIME ENDDATE ENDTIME PROCBYSRVNAME PROCBYDPID LASTLOGNBR LASTPINGDATE '
          'LASTPINGTIME CRDATEI1 CRTIMEI1 LASTMODDATEI LASTMODTIMEI PROCESSTYPE PARENTJOBNBR DPJOBRID FUNCNAME IGNRSCHDDLY DELAYCONFIRMED '
          'CLOUDINSTANCEID').split()
assert len(FIELDS) == 44
EXTRA_HEADER = '__md5Row'
EXCEL_EPOCH = dt.date(1899, 12, 30)  # observed: serial 46356 = 2026-11-30 (matches the export date)

NORMALISED = ['job_nbr', 'job_status_code', 'dp_job_rid', 'parent_job_nbr', 'run_count', 'created_ts', 'last_mod_ts', 'last_ping_ts',
              'delay_start_ts', 'cancel_ts', 'start_ts', 'end_ts', 'recur_end_ts', 'time_quality_flags', 'execution_duration_seconds',
              'scheduled_start_basis', 'scheduled_start_delay_seconds']
COLUMNS = (['batch_id', 'source_row_number'] + ['src_' + f.lower() for f in FIELDS] + ['src_md5row'] + NORMALISED)


class IngestError(Exception):
    pass


def to_int(raw):
    """Exact integer from a raw cell, or None for empty/blank/non-integer text."""
    if raw is None or raw.strip() == '':
        return None
    try:
        d = Decimal(raw.strip())
    except InvalidOperation:
        return None
    return int(d) if d == d.to_integral_value() else None


def excel_date(raw):
    """Serial -> date. None for empty or 0 (sentinel). Raises only never; invalid serials return the string 'INVALID'."""
    n = to_int(raw)
    if n is None or n == 0:
        return None
    if not 1 <= n <= 2958465:
        return 'INVALID'
    return EXCEL_EPOCH + dt.timedelta(days=n)


def hhmmss(raw):
    """HHMMSS integer -> (time|None, valid). Missing -> (None, True). Out-of-range (h>23, m>59, s>59, negative) -> (None, False)."""
    n = to_int(raw)
    if n is None:
        return None, True
    if n < 0 or n > 235959:
        return None, False
    h, m, s = n // 10000, (n // 100) % 100, n % 100
    if m > 59 or s > 59:
        return None, False
    return dt.time(h, m, s), True


def combine(name, date_raw, time_raw, flags):
    """Combine DATE + HHMMSS into a local timestamp. Time 0 with no date is the 'not set' sentinel (no flag); midnight with a date is real."""
    d = excel_date(date_raw)
    t, ok = hhmmss(time_raw)
    if d == 'INVALID':
        flags.append(name + '_DATE_INVALID')
        return None
    if not ok:
        flags.append(name + '_TIME_INVALID')
        return None
    if d is None:
        if t is not None and t != dt.time(0, 0, 0):
            flags.append(name + '_DATE_MISSING')
        return None
    return dt.datetime.combine(d, t or dt.time(0, 0, 0))


def normalise(raw):
    """raw: dict FIELD -> str|None. Returns the normalised column dict."""
    flags = []
    out = {}
    out['job_nbr'] = to_int(raw['JOBNBR'])
    status = raw['JOBSTATUS']
    out['job_status_code'] = status.strip() if status is not None and status.strip() != '' else None
    out['dp_job_rid'] = to_int(raw['DPJOBRID'])
    out['parent_job_nbr'] = to_int(raw['PARENTJOBNBR'])
    out['run_count'] = to_int(raw['RUNCOUNT'])
    out['created_ts'] = combine('CREATED', raw['CRDATEI1'], raw['CRTIMEI1'], flags)
    out['last_mod_ts'] = combine('LASTMOD', raw['LASTMODDATEI'], raw['LASTMODTIMEI'], flags)
    out['last_ping_ts'] = combine('LASTPING', raw['LASTPINGDATE'], raw['LASTPINGTIME'], flags)
    out['delay_start_ts'] = combine('DELAYSTART', raw['DELAYSTARTDATE'], raw['DELAYSTARTTIME'], flags)
    out['cancel_ts'] = combine('CANCEL', raw['CANCELDATE'], raw['CANCELTIME'], flags)
    out['start_ts'] = combine('START', raw['STARTDATE'], raw['STARTTIME'], flags)
    out['end_ts'] = combine('END', raw['ENDDATE'], raw['ENDTIME'], flags)
    out['recur_end_ts'] = combine('RECUREND', raw['RECURENDDATE'], '0', flags)
    dur = None
    if out['start_ts'] and out['end_ts']:
        secs = (out['end_ts'] - out['start_ts']).total_seconds()
        if secs < 0:
            flags.append('END_BEFORE_START')
        else:
            dur = Decimal(int(secs))
    out['execution_duration_seconds'] = dur
    basis, delay = None, None
    if out['start_ts']:
        ref = out['delay_start_ts'] or out['created_ts']
        if ref:
            basis = 'DELAY_START' if out['delay_start_ts'] else 'CREATED'
            delay = Decimal(int((out['start_ts'] - ref).total_seconds()))
    out['scheduled_start_basis'] = basis
    out['scheduled_start_delay_seconds'] = delay
    out['time_quality_flags'] = flags
    return out


def load_file(path):
    """Returns (title, [(source_row_number, raw_dict, md5row)]). Validates the 44-field header exactly."""
    title, header, rows = [], None, []
    for rnum, cells in read_rows(path):
        if rnum <= 2:
            title.append(cells.get(0, ''))
            continue
        if header is None:
            if rnum == 4:
                header = [cells.get(i) for i in range(len(FIELDS) + 1)]
                if header[:44] != FIELDS or header[44] != EXTRA_HEADER or any(i > 44 for i in cells):
                    raise IngestError('header row 4 does not match the expected 44 configured fields + __md5Row')
            continue
        if rnum == 5:  # second header row = display labels
            continue
        if not cells:
            continue
        raw = {f: cells.get(i) for i, f in enumerate(FIELDS)}
        if raw['JOBNBR'] is None:
            raise IngestError('row %d has data but no JOBNBR' % rnum)
        rows.append((rnum, raw, cells.get(44)))
    if header is None:
        raise IngestError('header row 4 not found')
    return ' | '.join(title), rows


def reference_time(norm_rows, supplied):
    if supplied:
        return supplied, 'SUPPLIED_BY_OPERATOR'
    cands = [n[k] for n in norm_rows for k in ('created_ts', 'last_mod_ts', 'last_ping_ts', 'start_ts', 'end_ts') if n[k]]
    if not cands:
        raise IngestError('cannot infer a snapshot reference time; pass --reference-time')
    return max(cands), 'INFERRED_MAX_OBSERVED_ACTIVITY_TIME'


def copy_text(v):
    if v is None:
        return r'\N'
    if isinstance(v, list):
        return '{' + ','.join(v) + '}'
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=' ')
    return str(v).replace('\\', '\\\\').replace('\t', '\\t').replace('\n', '\\n').replace('\r', '\\r')


def sql_lit(s):
    return "'" + s.replace("'", "''") + "'"


def build_sql(kind, path, sha, size, title, parsed, norms, ref, basis, batch_id):
    lines = ['\\set ON_ERROR_STOP on', 'BEGIN;', "SET LOCAL timezone = 'UTC';",
             'INSERT INTO dp_monitoring.import_batch (batch_id, snapshot_kind, source_environment, source_file_name, source_file_sha256, '
             'source_file_bytes, source_title, source_row_count, loaded_row_count, snapshot_reference_time, snapshot_reference_basis, '
             'ingest_tool_version) VALUES (%s, %s, %s, %s, %s, %d, %s, %d, %d, %s, %s, %s);' % (
                 sql_lit(batch_id), sql_lit(kind), sql_lit('TEST'), sql_lit(os.path.basename(path)), sql_lit(sha), size, sql_lit(title),
                 len(parsed), len(parsed), sql_lit(ref.isoformat(sep=' ')), sql_lit(basis), sql_lit(TOOL_VERSION)),
             'COPY dp_monitoring.job_snapshot (%s) FROM STDIN;' % ', '.join(COLUMNS)]
    for (rnum, raw, md5), n in zip(parsed, norms):
        vals = [batch_id, rnum] + [raw[f] for f in FIELDS] + [md5] + [n[c] for c in NORMALISED]
        lines.append('\t'.join(copy_text(v) for v in vals))
    lines.append('\\.')
    lines.append("DO $$ BEGIN IF (SELECT count(*) FROM dp_monitoring.job_snapshot WHERE batch_id = %s) <> %d THEN "
                 "RAISE EXCEPTION 'loaded row count does not match source'; END IF; END $$;" % (sql_lit(batch_id) + '::uuid', len(parsed)))
    lines.append('COMMIT;')
    return '\n'.join(lines) + '\n'


def summarise(kind, parsed, norms, ref, basis):
    st = Counter(n['job_status_code'] for n in norms)
    flags = Counter(f for n in norms for f in n['time_quality_flags'])
    return {'kind': kind, 'rows': len(parsed), 'statuses': dict(st), 'time_quality_flags': dict(flags),
            'reference_time': ref.isoformat(sep=' '), 'reference_basis': basis,
            'delay_start_future': sum(1 for n in norms if n['delay_start_ts'] and n['delay_start_ts'] > ref),
            'unstarted': sum(1 for n in norms if not n['start_ts']),
            'durations': sum(1 for n in norms if n['execution_duration_seconds'] is not None),
            'dup_dp_job_rid': sum(c - 1 for c in Counter(n['dp_job_rid'] for n in norms).values() if c > 1)}


def run_psql(args, extra, sql_file=None, query=None):
    cmd = [args.psql, '-X', '-w', '-v', 'ON_ERROR_STOP=1', '-h', args.host, '-p', str(args.port), '-U', args.user, '-d', args.database] + extra
    cmd += ['-f', sql_file] if sql_file else ['-At', '-c', query]
    env = dict(os.environ, PGCLIENTENCODING='UTF8', PGCONNECT_TIMEOUT='15')
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', env=env)
    if r.returncode != 0:
        raise IngestError('psql failed (exit %d): %s' % (r.returncode, r.stderr.strip()))
    return r.stdout.strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--kind', required=True, choices=['FINISHED', 'OUTSTANDING'])
    ap.add_argument('--file', required=True)
    ap.add_argument('--host', default='chasm')
    ap.add_argument('--port', type=int, default=5433)
    ap.add_argument('--database', default='finance_reporting')
    ap.add_argument('--user', default='dp_monitoring_writer')
    ap.add_argument('--psql', default=r'C:\Program Files\PostgreSQL\18\bin\psql.exe')
    ap.add_argument('--reference-time', help='local snapshot time YYYY-MM-DD HH:MM:SS if the capture time is known (otherwise inferred)')
    ap.add_argument('--emit-sql', help='also keep the generated load script at this path')
    ap.add_argument('--dry-run', action='store_true', help='parse, validate and summarise only; no database access')
    args = ap.parse_args(argv)

    with open(args.file, 'rb') as fh:
        data = fh.read()
    sha = hashlib.sha256(data).hexdigest()
    title, parsed = load_file(args.file)
    norms = [normalise(raw) for _, raw, _ in parsed]
    if any(n['job_nbr'] is None for n in norms):
        raise IngestError('non-integer JOBNBR present')
    if len({n['job_nbr'] for n in norms}) != len(norms):
        raise IngestError('duplicate JOBNBR within the file; it is the candidate key')
    supplied = dt.datetime.fromisoformat(args.reference_time) if args.reference_time else None
    ref, basis = reference_time(norms, supplied)
    batch_id = str(uuid.uuid4())
    sql = build_sql(args.kind, args.file, sha, len(data), title, parsed, norms, ref, basis, batch_id)
    summary = summarise(args.kind, parsed, norms, ref, basis)
    summary.update(file=os.path.basename(args.file), sha256=sha, title=title)
    print(summary)
    if args.emit_sql:
        with open(args.emit_sql, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(sql)
    if args.dry_run:
        return 0
    existing = run_psql(args, [], query="SELECT batch_id || ' ' || source_row_count FROM dp_monitoring.import_batch WHERE snapshot_kind = %s "
                                        "AND source_file_sha256 = %s" % (sql_lit(args.kind), sql_lit(sha)))
    if existing:
        print('ALREADY IMPORTED (no change): batch %s rows' % existing)
        return 0
    fd, tmp = tempfile.mkstemp(suffix='.sql')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(sql)
        run_psql(args, [], sql_file=tmp)
    finally:
        os.remove(tmp)
    n = run_psql(args, [], query='SELECT count(*) FROM dp_monitoring.job_snapshot WHERE batch_id = %s' % sql_lit(batch_id))
    print('IMPORTED batch %s: source rows %d, loaded rows %s' % (batch_id, len(parsed), n))
    if int(n) != len(parsed):
        raise IngestError('row count reconciliation failed')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except IngestError as exc:
        print('ERROR: %s' % exc, file=sys.stderr)
        sys.exit(2)
