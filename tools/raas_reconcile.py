#!/usr/bin/env python3
"""Independent reconciliation: TechnologyOne RaaS ledger extract vs published PostgreSQL snapshot.

Read-only on both sides. Standard library only. Does not touch the Mule application, the database
schema, published snapshots or Power BI.

Structure (authentication is deliberately isolated):
  * Authentication  -- SessionCookieAuth only. TEMPORARY development mechanism. Anything with a
                       headers() method can replace it; extraction/reconciliation never see the cookie.
  * Extraction      -- fetch_raas(url, auth, ...), parse_raas(text): strict response-contract validation.
  * Reconciliation  -- pure functions over parsed rows (no I/O).

Inputs
  RaaS      live GET (auth from env T1_SESSION_COOKIE) or --raas-file (saved JSON response).
  Postgres  `psql` reading finance.v_ledger_current in a READ ONLY transaction; connection from the standard
            PG* environment (use the reader login). Or --snapshot-csv for offline use.

Exit code: 0 = every comparison exact; 1 = differences found; 2 = could not run (including RaaS error envelopes).
"""
import argparse
import csv
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, getcontext

getcontext().prec = 50  # far beyond any ledger amount; all arithmetic is Decimal, never float

SNAPSHOT_SQL = """\
SELECT run_id, generation_number, source_environment, extraction_started_at, published_at,
       ledger_role, ledger_name, account_number_internal, source_period, period_sequence_number,
       balance, debit, credit, balance2, debit2, credit2, units1, units2,
       (SELECT jsonb_object_agg(k, v) FROM jsonb_each(account_source_values) AS e(k, v)
         WHERE k ILIKE '%commit%') AS account_commitments,
       (SELECT jsonb_object_agg(k, v) FROM jsonb_each(period_source_values) AS e(k, v)
         WHERE k ILIKE '%commit%') AS period_commitments
FROM finance.v_ledger_current
WHERE source_environment = {env}
ORDER BY ledger_name, account_number_internal, period_sequence_number"""

ACCOUNT_SQL = """\
SELECT DISTINCT ON (ledger_name, account_number_internal)
       ledger_name, account_number_internal, status, chart_name, account_number_external,
       to_json(raw_components)::text AS raw_components, job_number_candidate,
       account_source_values->>'AccountName' AS account_name,
       account_source_values->>'AccountName2' AS account_name2,
       job_context->>'job_number' AS job_number,
       job_context->>'description' AS job_description,
       job_context->>'classification_code' AS classification_code,
       job_context->>'classification_description' AS classification_description,
       account_source_values->>'CommitmentTotal' AS commitment_total,
       account_source_values->>'BalanceAmount1' AS balance_amount1,
       account_source_values->>'TotalBalance' AS total_balance,
       account_source_values->>'BalanceUnits1' AS balance_units1
FROM finance.v_ledger_current
WHERE source_environment = {env}
ORDER BY ledger_name, account_number_internal"""

SAMPLE = 10

# Exact API field names, truncated ones included, as exposed by the Data Model (Default Display).
CORE_FIELDS = ("LEDGERNAME", "INTERNALACCOUNT", "ACCOUNTSHORTDESCRIPTION", "PERIOD", "AMOUNT", "UNITS")
COMMITMENT_FIELDS = ("CONTRACTCOMMITMENTAMOUNT1", "RECEIVEDPURCHASEORDERCOMMITMEN", "EXPENSECOMMITMENTAMOUNT1",
                     "PURCHASEORDERCOMMITMENTAMOUNT1", "PURCHASEREQUISITIONCOMMITMENTA", "REVENUECOMMITMENTAMOUNT1")
BASELINE_FIELDS = CORE_FIELDS + COMMITMENT_FIELDS          # the 12-field contract (earlier TEST runs)
# Expanded contract (31 fields): account metadata, job/classification hierarchy and the second amount set.
# Text metadata is preserved as supplied (strings, never numbers: component and classification codes keep leading zeros).
TEXT_META_FIELDS = ("ACCOUNT", "ACCOUNTDESCRIPTION", "CHARTNAME", "LEDGERACCOUNTSTATUS", "SECTION", "JOB", "ACCOUNTTYPE",
                    "NATURALACCOUNTCOMPONENT", "JOBDESCRIPTION", "DIRECTORATE", "DIRECTORATEDESCRIPTION", "PROGRAM",
                    "PROGRAMDESCRIPTION", "SUBPROGRAM", "SUBPROGRAMDESCRIPTION", "JOBCLASSIFICATION",
                    "JOBCLASSIFICATIONDESCRIPTION")
SECOND_SET_FIELDS = ("AMOUNT2", "UNITS2")
EXPANDED_ONLY_FIELDS = TEXT_META_FIELDS + SECOND_SET_FIELDS
EXPECTED_FIELDS = BASELINE_FIELDS + EXPANDED_ONLY_FIELDS    # 31
COMPONENT_FIELDS = ("SECTION", "JOB", "ACCOUNTTYPE", "NATURALACCOUNTCOMPONENT", "DIRECTORATE", "PROGRAM", "SUBPROGRAM")
# Configured in the Data Model but they cause database execution errors; they must stay excluded.
# Reported if they ever appear (matched on normalised name).
KNOWN_FAILING_FIELDS = ("COMMITMENTAMOUNT1TOTAL", "EXPENSECOMMITMENTAMOUNT1TOTAL", "TRAVELANDEXPENSECOMMITMENTAMOUNT1")


class RaasError(Exception):
    """RaaS returned an error envelope (Messages without DataSet, e.g. CPM0014) or violated the contract."""

    def __init__(self, message, codes=(), messages=None):
        super().__init__(message)
        self.codes = list(codes)
        self.messages = messages or []


def dec(value):
    """Exact Decimal from a JSON/CSV value. None/'' -> None. Never goes through float."""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("Not a decimal: %r" % (value,))


def norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


# ---------------------------------------------------------------- authentication (TEMPORARY, replaceable)
class SessionCookieAuth:
    """Temporary development authentication: a TEST browser-session Cookie header from the environment.

    To replace it, provide any object with `headers() -> dict` and pass it to fetch_raas. Nothing else in this
    module depends on how authentication is done, and the value is never logged, returned or written to a report.
    """
    ENV = "T1_SESSION_COOKIE"
    description = "session cookie (temporary development mechanism)"

    def __init__(self, value):
        self._value = value

    @classmethod
    def from_environment(cls):
        v = os.environ.get(cls.ENV, "")
        if not v:
            raise RaasError("Environment variable %s is not set" % cls.ENV)
        return cls(v)

    def headers(self):
        return {"Cookie": self._value}

    def __repr__(self):
        return "SessionCookieAuth(<redacted>)"


# ---------------------------------------------------------------- extraction
def _message_text(m):
    if isinstance(m, dict):
        return " ".join(str(v) for v in m.values() if isinstance(v, (str, int, Decimal)))
    return str(m)


def parse_raas(text):
    """Validate the envelope {DataSet, TotalRecordCount, Key, Messages} and return a result dict.

    Messages without DataSet (e.g. CPM0014) raise RaasError with codes and message text (server diagnostics only).
    """
    try:
        body = json.loads(text, parse_float=Decimal, parse_int=Decimal)
    except ValueError as e:
        raise RaasError("Response is not valid JSON: %s" % e)
    if not isinstance(body, dict):
        raise RaasError("Response is not a JSON object (got %s)" % type(body).__name__)
    msgs = body.get("Messages")
    msg_list = msgs if isinstance(msgs, list) else ([] if msgs is None else [msgs])
    msg_text = [_message_text(m)[:300] for m in msg_list]
    codes = sorted({c for t in msg_text for c in re.findall(r"\b[A-Z]{3}\d{4}\b", t)})
    if "DataSet" not in body:
        detail = "; codes %s" % codes if codes else ""
        detail += "; messages: %s" % msg_text if msg_text else "; envelope keys: %s" % sorted(body)
        raise RaasError("No DataSet in response" + detail, codes, msg_text)
    if not isinstance(body["DataSet"], list):
        raise RaasError("DataSet is not an array", codes, msg_text)
    issues = []
    total = body.get("TotalRecordCount")
    if isinstance(total, Decimal) and total == total.to_integral_value():
        total = int(total)
    else:
        issues.append("TotalRecordCount missing or not an integer: %r" % (total,))
        total = None
    if not isinstance(body.get("Key"), str):
        issues.append("Key missing or not a string")
    if not isinstance(msgs, list):
        issues.append("Messages missing or not an array")
    rows, present, bad, numeric_text = [], Counter(), 0, Counter()
    for r in body["DataSet"]:
        if not isinstance(r, dict):
            bad += 1
            continue
        u = {str(k).upper(): v for k, v in r.items()}
        present.update(u.keys())
        meta = {}
        for f in TEXT_META_FIELDS:
            if f in u:
                v = u[f]
                if v is None or isinstance(v, str):
                    meta[f] = sys.intern(v) if isinstance(v, str) else None   # exact text, not stripped
                else:                       # a JSON number/boolean where text is expected: keep text, report it
                    numeric_text[f] += 1
                    meta[f] = str(v)
        rows.append({
            "meta": meta, "amount2": dec(u.get("AMOUNT2")), "units2": dec(u.get("UNITS2")),
            "ledger": None if u.get("LEDGERNAME") is None else str(u["LEDGERNAME"]).strip(),
            "account": None if u.get("INTERNALACCOUNT") is None else str(u["INTERNALACCOUNT"]).strip(),
            "short_desc": u.get("ACCOUNTSHORTDESCRIPTION"),
            "period": None if u.get("PERIOD") is None else str(u["PERIOD"]).strip(),
            "amount": dec(u.get("AMOUNT")),
            "units": dec(u.get("UNITS")),
            # exact API names; an absent field stays absent (never zero-filled)
            "commitments": {f: dec(u.get(f)) for f in COMMITMENT_FIELDS if f in u},
        })
    n = len(rows)
    if bad:
        issues.append("%d non-object rows in DataSet" % bad)
    for f, c in sorted(numeric_text.items()):
        issues.append("%s returned as a JSON number in %d rows (text expected; leading zeros may be lost at source)" % (f, c))
    coverage = {
        "present_in_all_rows": [f for f in EXPECTED_FIELDS if n and present.get(f) == n],
        "missing_or_partial": {f: "%d/%d" % (present.get(f, 0), n) for f in EXPECTED_FIELDS if present.get(f, 0) != n},
        "unexpected_fields": sorted(k for k in present if k not in EXPECTED_FIELDS),
        "known_failing_fields_present": [k for k in present if norm(k) in {norm(x) for x in KNOWN_FAILING_FIELDS}],
    }
    return {"rows": rows, "total": total, "messages": msg_text, "codes": codes,
            "contract_issues": issues, "field_coverage": coverage}


def fetch_raas(url, auth, timeout):
    """GET the RaaS service. Returns (text, elapsed_ms, payload_meta). HTTP error bodies are returned too, because
    RaaS error envelopes carry Messages. Compression is decoded here and reported."""
    headers = {"Accept": "application/json", "Accept-Encoding": "gzip, deflate"}
    headers.update(auth.headers())
    req = urllib.request.Request(url, headers=headers, method="GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw, hdr, status = resp.read(), resp.headers, resp.status
    except urllib.error.HTTPError as e:
        raw, hdr, status = e.read(), e.headers, e.code
    ms = (time.perf_counter() - t0) * 1000.0
    enc = (hdr.get("Content-Encoding") or "identity").lower()
    if enc == "gzip":
        data = gzip.decompress(raw)
    elif enc == "deflate":
        try:
            data = zlib.decompress(raw)
        except zlib.error:
            data = zlib.decompress(raw, -zlib.MAX_WBITS)
    else:
        data = raw
    meta = {"http_status": status, "content_encoding": enc, "content_type": hdr.get("Content-Type"),
            "content_length_header": hdr.get("Content-Length"), "wire_bytes": len(raw), "decoded_bytes": len(data),
            "decoded_to_wire_ratio": round(len(data) / len(raw), 2) if raw else None}
    return data.decode("utf-8-sig"), ms, meta


def find_psql(explicit):
    for c in (explicit, os.environ.get("PSQL"), shutil.which("psql")):
        if c and os.path.exists(c):
            return c
    base = r"C:\Program Files\PostgreSQL"
    if os.path.isdir(base):
        for v in sorted(os.listdir(base), reverse=True):
            p = os.path.join(base, v, "bin", "psql.exe")
            if os.path.exists(p):
                return p
    raise FileNotFoundError("psql not found; pass --psql or set PSQL")


def sql_literal(s):
    return "'" + s.replace("'", "''") + "'"


def fetch_snapshot(psql, env_name):
    """Read the published snapshot, read-only (transaction and session default both read-only)."""
    sql = "BEGIN READ ONLY; COPY (%s) TO STDOUT WITH (FORMAT csv, HEADER true); COMMIT;" % \
          SNAPSHOT_SQL.format(env=sql_literal(env_name))
    env = dict(os.environ)
    env["PGOPTIONS"] = (env.get("PGOPTIONS", "") + " -c default_transaction_read_only=on").strip()
    t0 = time.perf_counter()
    r = subprocess.run([psql, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-w", "-c", sql],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        raise RuntimeError("psql failed: %s" % r.stderr.strip()[:500])
    return r.stdout, (time.perf_counter() - t0) * 1000.0


def _json_obj(text):
    if not text:
        return {}
    d = json.loads(text, parse_float=Decimal, parse_int=Decimal)
    return {k: (v if isinstance(v, Decimal) else (None if v is None else str(v))) for k, v in d.items()}


def parse_snapshot(csv_text):
    out = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        out.append({
            "run_id": row["run_id"], "generation": row["generation_number"],
            "extracted_at": row["extraction_started_at"], "published_at": row["published_at"],
            "ledger": row["ledger_name"], "ledger_role": row["ledger_role"],
            "account": row["account_number_internal"],
            "source_period": row["source_period"], "period_seq": row["period_sequence_number"],
            "balance": dec(row["balance"]), "debit": dec(row["debit"]), "credit": dec(row["credit"]),
            "balance2": dec(row["balance2"]), "debit2": dec(row["debit2"]), "credit2": dec(row["credit2"]),
            "units1": dec(row["units1"]), "units2": dec(row["units2"]),
            "account_commitments": _json_obj(row.get("account_commitments")),
            "period_commitments": _json_obj(row.get("period_commitments")),
        })
    return out


# ---------------------------------------------------------------- reconciliation (pure)
def count_by(rows, key):
    return dict(sorted(Counter(r[key] for r in rows).items(), key=lambda kv: str(kv[0])))


def keyed(rows, ledger_of, period_of):
    d = defaultdict(list)
    for r in rows:
        d[(ledger_of(r), r["account"], period_of(r))].append(r)
    return d


def map_ledgers(raas, snap):
    s_names = {r["ledger"] for r in snap}
    lower = {n.lower(): n for n in s_names}
    mapping, unmapped = {}, []
    for name in sorted({r["ledger"] for r in raas}, key=str):
        if name in s_names:
            mapping[name] = name
        elif name and name.lower() in lower:
            mapping[name] = lower[name.lower()]
        else:
            unmapped.append(name)
    return mapping, unmapped


def choose_period_basis(raas, snap, ledger_map):
    best = None
    overlap = {}
    for basis in ("source_period", "period_seq"):
        s_keys = {(r["ledger"], r["account"], r[basis]) for r in snap}
        hit = sum(1 for r in raas if (ledger_map.get(r["ledger"], r["ledger"]), r["account"], r["period"]) in s_keys)
        overlap[basis] = hit
        if best is None or hit > overlap[best]:
            best = basis
    return best, overlap


HYPOTHESES = ("balance", "balance2", "debit_minus_credit", "movement_vs_prev_balance", "cumulative_sum_of_amount")


def amount_hypotheses(pairs, amt="amount", bal="balance", dr="debit", cr="credit", other_bal="balance2"):
    """Score each hypothesis for what an amount field is, by exact Decimal equality, with residuals.

    A hypothesis' rate says how often it matched, nothing more; residual_* describe the rows it did not match.
    Defaults score AMOUNT against the first amount set; pass amt="amount2", bal="balance2", dr="debit2", cr="credit2",
    other_bal="balance" to score AMOUNT2 against the second set. Rows whose RaaS amount is absent are not evaluated.
    """
    pairs = [(a, b) for a, b in pairs if a.get(amt) is not None]
    st = {k: {"exact": 0, "evaluated": 0, "residual_net": Decimal(0), "residual_max_abs": Decimal(0)} for k in HYPOTHESES}

    def note(name, amount, expected):
        s = st[name]
        s["evaluated"] += 1
        if amount == expected:
            s["exact"] += 1
        else:
            diff = amount - expected
            s["residual_net"] += diff
            s["residual_max_abs"] = max(s["residual_max_abs"], abs(diff))

    for rr, sr in pairs:
        note("balance", rr[amt], sr[bal])
        note("balance2", rr[amt], sr[other_bal])     # the other amount set (name kept for report stability)
        note("debit_minus_credit", rr[amt], sr[dr] - sr[cr])
    by_acct = defaultdict(list)
    for rr, sr in pairs:
        by_acct[(sr["ledger"], sr["account"])].append((int(sr["period_seq"]), rr[amt], sr[bal]))
    for seq in by_acct.values():
        seq.sort(key=lambda t: t[0])
        prev, running = None, Decimal(0)
        for _, amt, bal in seq:
            running += amt
            note("cumulative_sum_of_amount", running, bal)
            if prev is not None:
                note("movement_vs_prev_balance", amt, bal - prev)
            prev = bal
    out = {}
    for k, v in st.items():
        out[k] = {"exact": v["exact"], "evaluated": v["evaluated"],
                  "match_rate": None if not v["evaluated"] else str(round(Decimal(v["exact"]) / v["evaluated"], 6)),
                  "residual_rows": v["evaluated"] - v["exact"],
                  "residual_net": str(v["residual_net"]), "residual_max_abs": str(v["residual_max_abs"])}
    return out


def _distinct(values):
    return {v for v in values if v is not None}


def commitment_report(raas, snap, ledger_map, pairs, mapping_override=None):
    """Commitments are account-level values repeated per period. They are never summed across periods, and the six
    categories are never assumed to add up to the original total; the sum comparison is reported as an observation."""
    rep = {"note": "Account-level values repeat across periods; no cross-period summation. Observations only."}
    by_acct = defaultdict(lambda: defaultdict(list))
    for r in raas:
        for f, v in r["commitments"].items():
            by_acct[(ledger_map.get(r["ledger"], r["ledger"]), r["account"])][f].append(v)
    fields = [f for f in COMMITMENT_FIELDS if any(f in r["commitments"] for r in raas[:1000]) or
              any(f in r["commitments"] for r in raas)]
    cons, acct_val = {}, defaultdict(dict)
    for f in fields:
        inconsistent, nonzero, nulls, sample = 0, 0, 0, []
        for acct, d in by_acct.items():
            vals = d.get(f, [])
            nulls += sum(1 for v in vals if v is None)
            dv = _distinct(vals)
            if len(dv) > 1:
                inconsistent += 1
                if len(sample) < SAMPLE:
                    sample.append({"account": list(acct), "distinct_values": sorted(str(x) for x in dv)[:5]})
            elif dv:
                acct_val[acct][f] = next(iter(dv))
            if any(v for v in dv):
                nonzero += 1
        cons[f] = {"accounts": len(by_acct), "accounts_inconsistent_across_periods": inconsistent,
                   "accounts_with_nonzero_value": nonzero, "null_values": nulls, "inconsistent_sample": sample}
    rep["consistency_by_field"] = cons

    # snapshot side: which commitment-like keys exist at all
    acc_keys = Counter(k for r in snap for k in r["account_commitments"])
    per_keys = Counter(k for r in snap for k in r["period_commitments"])
    rep["snapshot_commitment_keys"] = {"account_level": dict(acc_keys), "period_level": dict(per_keys)}
    all_keys = set(acc_keys) | set(per_keys)
    mapping, status = {}, {}
    override = mapping_override or {}
    for f in fields:
        if f in override:
            mapping[f], status[f] = override[f], "explicit"
            continue
        cands = [k for k in all_keys if norm(k) == norm(f)]
        if len(cands) == 1:
            mapping[f], status[f] = cands[0], "auto-exact-name"
        else:
            status[f] = "ambiguous" if cands else "unavailable"
    rep["mapping_status"] = status

    # account-level snapshot values (consistent per account)
    s_acct = defaultdict(lambda: defaultdict(set))
    for r in snap:
        for k, v in r["account_commitments"].items():
            s_acct[(r["ledger"], r["account"])][k].add(v)
    comp = {}
    for f, key in mapping.items():
        if key in acc_keys:
            ex = mm = skip = 0
            net, sample = Decimal(0), []
            for acct, vals in acct_val.items():
                sv = s_acct.get(acct, {}).get(key)
                if f not in vals or not sv or len(sv) != 1 or not isinstance(next(iter(sv)), Decimal):
                    skip += 1
                    continue
                d = vals[f] - next(iter(sv))
                if d == 0:
                    ex += 1
                else:
                    mm += 1
                    net += d
                    if len(sample) < SAMPLE:
                        sample.append({"account": list(acct), "raas": str(vals[f]), "snapshot": str(next(iter(sv)))})
            comp[f] = {"snapshot_key": key, "grain": "account", "exact": ex, "mismatched": mm,
                       "not_comparable": skip, "residual_net": str(net), "sample": sample}
        elif key in per_keys:
            ex = mm = 0
            for rr, sr in pairs:
                a, b = rr["commitments"].get(f), sr["period_commitments"].get(key)
                if isinstance(b, Decimal) and a is not None:
                    ex += (a == b)
                    mm += (a != b)
            comp[f] = {"snapshot_key": key, "grain": "period", "exact": ex, "mismatched": mm}
    rep["category_comparison"] = comp

    # observation only: do the six categories sum to the snapshot's total (if a total key exists)? not assumed
    totals = [k for k in acc_keys if norm(k) in ("commitmenttotal", "totalcommitment")]
    if totals and len(fields) == len(COMMITMENT_FIELDS):
        key, eq, ne, skip = totals[0], 0, 0, 0
        for acct, vals in acct_val.items():
            sv = s_acct.get(acct, {}).get(key)
            if len(vals) != len(COMMITMENT_FIELDS) or not sv or len(sv) != 1 or not isinstance(next(iter(sv)), Decimal):
                skip += 1
                continue
            if sum(vals.values(), Decimal(0)) == next(iter(sv)):
                eq += 1
            else:
                ne += 1
        rep["sum_of_six_vs_snapshot_total"] = {"snapshot_key": key, "equal": eq, "not_equal": ne, "not_comparable": skip,
                                              "interpretation": "observation only; equality is not assumed"}
    else:
        rep["sum_of_six_vs_snapshot_total"] = {"available": False, "reason": "no snapshot total key or categories absent"}
    rep["raas_total_commitment_counterpart"] = "none: the three Total/Travel fields are excluded (database execution errors)"
    return rep


def fetch_accounts(psql, env_name):
    """Account-level retained source values (one row per account), read-only. No account names are selected."""
    sql = "BEGIN READ ONLY; COPY (%s) TO STDOUT WITH (FORMAT csv, HEADER true); COMMIT;" % \
          ACCOUNT_SQL.format(env=sql_literal(env_name))
    env = dict(os.environ)
    env["PGOPTIONS"] = (env.get("PGOPTIONS", "") + " -c default_transaction_read_only=on").strip()
    r = subprocess.run([psql, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-w", "-c", sql],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        raise RuntimeError("psql failed: %s" % r.stderr.strip()[:500])
    return r.stdout


def parse_accounts(csv_text):
    """Account-level snapshot rows. Text columns stay strings (empty CSV field = NULL = None); a CSV from an older
    query without the metadata columns still parses (those entries are None)."""
    def text(row, k):
        v = row.get(k)
        return None if v in (None, "") else v

    out = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        rc = text(row, "raw_components")
        out[(row["ledger_name"], row["account_number_internal"])] = {
            "status": row["status"], "chart": row["chart_name"], "commitment_total": dec(row["commitment_total"]),
            "balance_amount1": dec(row["balance_amount1"]), "total_balance": dec(row["total_balance"]),
            "external": text(row, "account_number_external"), "components": json.loads(rc) if rc else None,
            "job_candidate": text(row, "job_number_candidate"), "account_name": text(row, "account_name"),
            "account_name2": text(row, "account_name2"), "job_number": text(row, "job_number"),
            "job_description": text(row, "job_description"), "classification_code": text(row, "classification_code"),
            "classification_description": text(row, "classification_description")}
    return out


def investigate_commitment_exceptions(raas, ledger_map, accounts):
    """Explain accounts where the sum of the six RaaS categories differs from the snapshot CommitmentTotal.

    Returns {"summary": sanitised aggregates, "detail": per-account rows (LOCAL ONLY: contains financial values)}.
    Patterns are descriptive observations, not explanations; nothing here assumes the six categories should sum to the total.
    """
    by_acct = defaultdict(lambda: defaultdict(set))
    for r in raas:
        for f, v in r["commitments"].items():
            if v is not None:
                by_acct[(ledger_map.get(r["ledger"], r["ledger"]), r["account"])][f].add(v)
    detail, comparable, base_rel = [], 0, Counter()
    for acct, d in by_acct.items():
        meta = accounts.get(acct)
        if not meta or meta["commitment_total"] is None or len(d) != len(COMMITMENT_FIELDS) or any(len(v) != 1 for v in d.values()):
            continue
        comparable += 1
        cats = {f: next(iter(v)) for f, v in d.items()}
        s, t = sum(cats.values(), Decimal(0)), meta["commitment_total"]
        rel = (meta["total_balance"] is not None and meta["balance_amount1"] is not None and
               meta["total_balance"] - meta["balance_amount1"] == t)
        if s == t:
            base_rel["equal_accounts"] += 1
            base_rel["equal_accounts_totalbalance_minus_balance_eq_total"] += bool(rel)
            continue
        diff = s - t
        pats = []
        if t == 0:
            pats.append("snapshot_total_zero_raas_sum_nonzero")
        if s == 0:
            pats.append("raas_sum_zero_snapshot_total_nonzero")
        for f, v in cats.items():
            if v != 0 and abs(diff) == abs(v):
                pats.append("diff_equals_%s_category:%s" % ("plus" if diff == v else "minus", f))
        if any(v < 0 for v in cats.values()):
            pats.append("negative_category_present")
        if not pats:
            pats.append("no_simple_pattern")
        detail.append({
            "ledger": acct[0], "account": acct[1], "status": meta["status"], "chart": meta["chart"],
            "categories": {f: str(v) for f, v in cats.items()}, "sum_of_six": str(s), "snapshot_commitment_total": str(t),
            "diff_sum_minus_total": str(diff), "patterns": pats,
            "snapshot_totalbalance_minus_balanceamount1": (None if meta["total_balance"] is None or meta["balance_amount1"] is None
                                                           else str(meta["total_balance"] - meta["balance_amount1"])),
            "snapshot_internally_consistent": bool(rel),
            "raas_sum_equals_snapshot_totalbalance_minus_balanceamount1": bool(
                meta["total_balance"] is not None and meta["balance_amount1"] is not None and
                s == meta["total_balance"] - meta["balance_amount1"])})
    diffs = [Decimal(x["diff_sum_minus_total"]) for x in detail]
    pat = Counter(p.split(":")[0] if p.startswith("diff_equals") else p for x in detail for p in x["patterns"])
    cat_hits = Counter(p.split(":")[1] for x in detail for p in x["patterns"] if p.startswith("diff_equals"))
    summary = {
        "comparable_accounts": comparable, "exceptions": len(detail),
        "by_ledger": dict(Counter(x["ledger"] for x in detail)), "by_status": dict(Counter(x["status"] for x in detail)),
        "by_chart": dict(Counter(x["chart"] for x in detail)),
        "net_difference_sum_minus_total": str(sum(diffs, Decimal(0))),
        "sum_absolute_difference": str(sum((abs(x) for x in diffs), Decimal(0))),
        "max_absolute_difference": str(max((abs(x) for x in diffs), default=Decimal(0))),
        "min_absolute_difference": str(min((abs(x) for x in diffs), default=Decimal(0))),
        "sign_counts": {"raas_sum_greater": sum(1 for x in diffs if x > 0), "raas_sum_less": sum(1 for x in diffs if x < 0)},
        "pattern_counts": dict(pat), "diff_equals_category_by_field": dict(cat_hits),
        "snapshot_internal_consistency": {
            "exceptions_where_totalbalance_minus_balanceamount1_equals_commitmenttotal": sum(1 for x in detail if x["snapshot_internally_consistent"]),
            "equal_accounts_where_same_relation_holds": base_rel["equal_accounts_totalbalance_minus_balance_eq_total"],
            "equal_accounts": base_rel["equal_accounts"]},
        "exceptions_where_raas_sum_equals_totalbalance_minus_balanceamount1":
            sum(1 for x in detail if x["raas_sum_equals_snapshot_totalbalance_minus_balanceamount1"]),
        "interpretation": "Descriptive only. Retained snapshot source values may or may not explain exceptions; "
                          "source change since the snapshot cannot be excluded without a fresh pipeline snapshot."}
    return {"summary": summary, "detail": sorted(detail, key=lambda x: (x["ledger"], x["account"]))}


def period_sequence_evidence(snap):
    """Whether snapshot period_sequence_number is a function of source_period (and order-preserving).

    Evidence only. RaaS supplies no sequence numbers and none are fabricated; even a perfect mapping is a reference-data
    assumption that must be sourced and verified before use.
    """
    p2s, s2p = defaultdict(set), defaultdict(set)
    for r in snap:
        p2s[r["source_period"]].add(r["period_seq"])
        s2p[r["period_seq"]].add(r["source_period"])
    order = sorted(p2s, key=lambda p: int(p))
    seqs = [int(next(iter(p2s[p]))) for p in order if len(p2s[p]) == 1]
    return {"distinct_periods": len(p2s), "distinct_sequences": len(s2p),
            "period_to_sequence_is_function": all(len(v) == 1 for v in p2s.values()),
            "sequence_to_period_is_function": all(len(v) == 1 for v in s2p.values()),
            "order_by_period_agrees_with_sequence": seqs == sorted(seqs) and len(seqs) == len(order),
            "interpretation": "Supports deriving ORDER from PERIOD for running balances; sequence VALUES are not in RaaS and are not fabricated."}


def _one(d, f):
    s = d.get(f, set())
    return (True, next(iter(s))) if len(s) == 1 else (False, None)


def _classify(rv, sv):
    rb, sb = rv in (None, ""), sv in (None, "")
    if rb and sb:
        return "both_blank"
    if rb:
        return "snapshot_only"
    if sb:
        return "raas_only"
    if rv == sv:
        return "exact"
    return "trim_only" if rv.strip() == sv.strip() else "different"


COMPARISONS = (("ACCOUNT", "external"), ("CHARTNAME", "chart"), ("ACCOUNTDESCRIPTION", "account_name"),
               ("ACCOUNTDESCRIPTION", "account_name2"), ("JOB", "job_candidate"), ("JOB", "job_number"),
               ("JOBDESCRIPTION", "job_description"), ("JOBCLASSIFICATION", "classification_code"),
               ("JOBCLASSIFICATIONDESCRIPTION", "classification_description"))


def metadata_report(raas, ledger_map, accounts):
    """Compare the expanded account/job/classification fields with the snapshot's retained account metadata.

    Account-level (one RaaS value per account, repeated per period). Comparison is exact on strings; trim-only
    differences are counted separately, never silently accepted. Job/classification comparisons are against the job context
    copied into the snapshot at publication (reference data of that time), not against live reference tables.
    """
    vals, present = defaultdict(lambda: defaultdict(set)), set()
    for r in raas:
        k = (ledger_map.get(r["ledger"], r["ledger"]), r["account"])
        for f, v in (r.get("meta") or {}).items():
            present.add(f)
            vals[k][f].add(v)
    rep = {"fields_present": sorted(present), "accounts_in_raas": len(vals), "accounts_in_snapshot": len(accounts)}
    cons = {}
    for f in sorted(present):
        inc = blank = 0
        distinct = set()
        for d in vals.values():
            s = d.get(f, set())
            inc += len(s) > 1
            blank += (not s) or all(v in (None, "") for v in s)
            distinct |= {v for v in s if v not in (None, "")}
        cons[f] = {"accounts_inconsistent_across_periods": inc, "accounts_blank": blank, "distinct_non_blank_values": len(distinct)}
    rep["consistency_and_completeness"] = cons
    comps = {}
    for rf, sk in COMPARISONS:
        if rf not in present:
            continue
        c, sample = Counter(), []
        for k, d in vals.items():
            a = accounts.get(k)
            if a is None:
                c["no_snapshot_account"] += 1
                continue
            ok, v = _one(d, rf)
            if not ok:
                c["raas_inconsistent_or_absent"] += 1
                continue
            cls = _classify(v, a.get(sk))
            c[cls] += 1
            if cls not in ("exact", "both_blank") and len(sample) < SAMPLE:
                sample.append({"account": list(k), "raas": v, "snapshot": a.get(sk), "class": cls})
        comps["%s_vs_%s" % (rf, sk)] = {"counts": dict(c), "sample_local_only": sample}
    rep["comparisons"] = comps
    if "LEDGERACCOUNTSTATUS" in present:
        xt = Counter()
        for k, d in vals.items():
            ok, v = _one(d, "LEDGERACCOUNTSTATUS")
            if ok and k in accounts:
                xt[(v, accounts[k]["status"])] += 1
        r2s, s2r = defaultdict(set), defaultdict(set)
        for (rv, sv) in xt:
            r2s[rv].add(sv)
            s2r[sv].add(rv)
        rep["status_crosstab"] = {"raas_value|snapshot_status": {"%s|%s" % kv: n for kv, n in sorted(xt.items(), key=str)},
                                  "one_to_one": all(len(x) == 1 for x in r2s.values()) and all(len(x) == 1 for x in s2r.values())}
    snap_matrix, split_matrix, parse_eq = {}, {}, Counter()
    for f in COMPONENT_FIELDS:
        if f not in present:
            continue
        hs, hp, ns, npp = Counter(), Counter(), 0, 0
        for k, d in vals.items():
            ok, v = _one(d, f)
            if not ok or v is None:
                continue
            a = accounts.get(k)
            if a and a["components"]:
                ns += 1
                for i, comp in enumerate(a["components"], 1):
                    hs[i] += (v == comp)
            okA, acct = _one(d, "ACCOUNT")
            if okA and acct:
                npp += 1
                for i, comp in enumerate(acct.split("-"), 1):
                    hp[i] += (v == comp)
        snap_matrix[f] = {"accounts": ns, "exact_by_snapshot_component_index": dict(hs)}
        split_matrix[f] = {"accounts": npp, "exact_by_account_split_index": dict(hp)}
    rep["component_fields_vs_snapshot_raw_components"] = snap_matrix
    rep["component_fields_vs_account_split"] = split_matrix
    for k, d in vals.items():
        a = accounts.get(k)
        okA, acct = _one(d, "ACCOUNT")
        if okA and acct and a and a["components"]:
            parse_eq["accounts"] += 1
            parse_eq["account_split_equals_snapshot_raw_components"] += (acct.split("-") == a["components"])
    rep["external_account_parse"] = dict(parse_eq)
    return rep


def assess_expanded(meta, identity):
    """What this run's evidence supports about removing separate enumeration, external-account parsing and classification lookups.

    SUPPORTED_BY_THIS_RUN means exact agreement on every account compared in one TEST run; it is a technical observation,
    not approval, and says nothing about other environments, later changes or Finance interpretation.
    """
    comps = meta["comparisons"]

    def all_exact(*names, strict=True):
        got = [comps.get(n) for n in names]
        if any(g is None for g in got):
            return False, ["comparison not available: %s" % [n for n, g in zip(names, got) if g is None]]
        basis = ["%s: %s" % (n, g["counts"]) for n, g in zip(names, got)]
        ok = all(set(g["counts"]) <= {"exact", "both_blank"} for g in got)
        return ok, basis

    st = meta.get("status_crosstab")
    enum_ok = bool(st and st["one_to_one"] and identity["accounts_only_in_raas"] == 0 and identity["accounts_only_in_snapshot"] == 0
                   and meta["consistency_and_completeness"].get("LEDGERACCOUNTSTATUS", {}).get("accounts_blank", 1) == 0)
    ext_ok, ext_basis = all_exact("ACCOUNT_vs_external")
    pe = meta.get("external_account_parse", {})
    ext_ok = ext_ok and pe.get("accounts") and pe.get("accounts") == pe.get("account_split_equals_snapshot_raw_components")
    cls_ok, cls_basis = all_exact("JOB_vs_job_number", "JOBDESCRIPTION_vs_job_description",
                                  "JOBCLASSIFICATION_vs_classification_code",
                                  "JOBCLASSIFICATIONDESCRIPTION_vs_classification_description")
    tag = lambda b: "SUPPORTED_BY_THIS_RUN" if b else "NOT_ESTABLISHED"  # noqa: E731
    return {
        "separate_account_enumeration": {"evidence": tag(enum_ok), "basis": [
            "accounts only in RaaS %s / only in snapshot %s" % (identity["accounts_only_in_raas"], identity["accounts_only_in_snapshot"]),
            "status crosstab: %s" % (st or "LEDGERACCOUNTSTATUS absent")]},
        "external_account_parsing": {"evidence": tag(ext_ok), "basis": ext_basis + ["parse equivalence: %s" % pe]},
        "separate_classification_lookup": {"evidence": tag(cls_ok), "basis": cls_basis +
                                           ["compared with the job context copied at publication, not live reference tables"]},
        "still_unavailable_not_fabricated": ["debit (separate)", "credit (separate)", "debit2 (separate)", "credit2 (separate)",
                                              "period_sequence_number", "account-level BalanceAmount1/BalanceUnits1/TotalBalance",
                                              "CommitmentTotal (26 unresolved exceptions)",
                                              "A/I enumeration receipts and per-account balance receipts"],
        "caveat": "Technical observation from one TEST run; not Finance sign-off, not production approval."}


def reconcile(raas, snap, raas_total=None, snap_meta=None, commitment_map=None, accounts=None, expected_amount="balance"):
    rep = {"counts": {}, "identity": {}, "amount": {}, "units": {}, "differences": {}, "verdict": {}}
    rep["counts"].update({"raas_records": len(raas), "raas_declared_total": raas_total,
                          "raas_total_matches_records": None if raas_total is None else raas_total == len(raas),
                          "snapshot_records": len(snap), "raas_by_ledger": count_by(raas, "ledger"),
                          "snapshot_by_ledger": count_by(snap, "ledger")})
    ledger_map, unmapped = map_ledgers(raas, snap)
    basis, overlap = choose_period_basis(raas, snap, ledger_map)
    rep["identity"].update({"ledger_name_mapping": ledger_map, "unmapped_raas_ledgers": unmapped,
                            "period_basis_snapshot_column": basis, "key_overlap_by_basis": overlap})
    rk = keyed(raas, lambda r: ledger_map.get(r["ledger"], r["ledger"]), lambda r: r["period"])
    sk = keyed(snap, lambda r: r["ledger"], lambda r: r[basis])
    dup_r = {k: v for k, v in rk.items() if len(v) > 1}
    dup_s = {k: v for k, v in sk.items() if len(v) > 1}
    missing, unexpected, both = sorted(set(sk) - set(rk), key=str), sorted(set(rk) - set(sk), key=str), sorted(set(rk) & set(sk), key=str)
    acc_r, acc_s = {(k[0], k[1]) for k in rk}, {(k[0], k[1]) for k in sk}
    rep["identity"].update({
        "raas_distinct_keys": len(rk), "snapshot_distinct_keys": len(sk),
        "raas_duplicate_keys": len(dup_r), "snapshot_duplicate_keys": len(dup_s),
        "missing_from_raas": len(missing), "unexpected_in_raas": len(unexpected), "matched_keys": len(both),
        "raas_duplicates_sample": [list(k) for k in sorted(dup_r, key=str)[:SAMPLE]],
        "missing_sample": [list(k) for k in missing[:SAMPLE]], "unexpected_sample": [list(k) for k in unexpected[:SAMPLE]],
        "accounts_only_in_snapshot": len(acc_s - acc_r), "accounts_only_in_raas": len(acc_r - acc_s),
        "missing_by_period": dict(sorted(Counter(k[2] for k in missing).items())),
        "unexpected_by_period": dict(sorted(Counter(k[2] for k in unexpected).items()))})
    # only unambiguous keys (one row per side) are paired; duplicates are reported, never silently collapsed
    pairs = [(rk[k][0], sk[k][0]) for k in both if len(rk[k]) == 1 and len(sk[k]) == 1]
    hyp = amount_hypotheses(pairs) if pairs else {}
    ranked = sorted(hyp, key=lambda k: (Decimal(hyp[k]["match_rate"] or 0), -HYPOTHESES.index(k)), reverse=True) if hyp else []
    top = ranked[0] if ranked else None
    if expected_amount not in ("balance", "debit_minus_credit"):
        raise ValueError("expected_amount must be 'balance' or 'debit_minus_credit'")
    rep["amount"].update({"expected_quantity": expected_amount, "pairs_evaluated": len(pairs), "hypotheses": hyp, "highest_ranked_hypothesis": top,
                          "ranking_caveat": "Ranking by match rate is not verification. See equivalence status."})
    # the "expected quantity" is a stated mapping under test (established by the first live run), not an assumption of this tool
    exp = (lambda sr: sr["balance"]) if expected_amount == "balance" else (lambda sr: sr["debit"] - sr["credit"])  # noqa: E731
    diffs = [(rk_key(rr, ledger_map), rr["amount"], exp(sr)) for rr, sr in pairs if rr["amount"] != exp(sr)]
    rep["differences"].update({
        "amount_vs_expected_mismatches": len(diffs),
        "amount_vs_expected_net_difference": str(sum((d[1] - d[2] for d in diffs), Decimal(0))),
        "amount_vs_expected_sample": [{"key": list(d[0]), "raas": str(d[1]), "snapshot": str(d[2]), "diff": str(d[1] - d[2])}
                                     for d in diffs[:SAMPLE]],
        "amount_mismatch_by_period": dict(sorted(Counter(d[0][2] for d in diffs).items())),
        "amount_mismatch_by_ledger": dict(sorted(Counter(d[0][0] for d in diffs).items())),
        "mismatch_pattern": {"sign_flipped": sum(1 for d in diffs if d[1] == -d[2] and d[1] != 0),
                             "zero_on_one_side": sum(1 for d in diffs if d[1] == 0 or d[2] == 0)}})
    u = {"units1": [0, 0], "units2": [0, 0]}
    for rr, sr in pairs:
        if rr["units"] is not None:
            for name in u:
                u[name][1] += 1
                u[name][0] += (rr["units"] == sr[name])
    rep["units"] = {k: {"exact": v[0], "evaluated": v[1]} for k, v in u.items()}
    rep["commitments"] = commitment_report(raas, snap, ledger_map, pairs, commitment_map)
    rep["period_sequence_evidence"] = period_sequence_evidence(snap)
    if any(rr.get("amount2") is not None for rr, _ in pairs[:1000]):
        h2 = amount_hypotheses(pairs, "amount2", "balance2", "debit2", "credit2", "balance")
        top2 = sorted(h2, key=lambda k: (Decimal(h2[k]["match_rate"] or 0), -HYPOTHESES.index(k)), reverse=True)[0] if h2 else None
        rep["amount2"] = {
            "hypotheses": h2, "highest_ranked_hypothesis": top2,
            "labels": {"balance": "AMOUNT2 vs balance2", "balance2": "AMOUNT2 vs balance (first set)",
                       "debit_minus_credit": "AMOUNT2 vs debit2 - credit2",
                       "cumulative_sum_of_amount": "running sum of AMOUNT2 vs balance2",
                       "movement_vs_prev_balance": "AMOUNT2 vs balance2 minus previous balance2"},
            "ranking_caveat": "Ranking by match rate is not verification.",
            "units2_field_exact": sum(1 for rr, sr in pairs if rr.get("units2") is not None and rr["units2"] == sr["units2"]),
            "units2_field_evaluated": sum(1 for rr, _ in pairs if rr.get("units2") is not None)}
    if accounts is not None and any(rr.get("meta") for rr in raas[:1000]):
        rep["metadata"] = metadata_report(raas, ledger_map, accounts)
        rep["expanded_contract_assessment"] = assess_expanded(rep["metadata"], rep["identity"])
    rep["verdict"] = verdict(rep, snap_meta)
    return rep


def rk_key(rr, ledger_map):
    return (ledger_map.get(rr["ledger"], rr["ledger"]), rr["account"], rr["period"])


def equivalence(rep):
    """EXACT_ON_EVALUATED_ROWS only when identities are clean AND the top hypothesis matched every row it could be
    evaluated on. Even then it is a technical observation: not Finance verification, and says nothing about sign or meaning."""
    i, a = rep["identity"], rep["amount"]
    top = a.get("expected_quantity") or a.get("highest_ranked_hypothesis")
    clean = not (i["missing_from_raas"] or i["unexpected_in_raas"] or i["raas_duplicate_keys"] or i["unmapped_raas_ledgers"])
    h = a["hypotheses"].get(top) if top else None
    exact = bool(h and h["evaluated"] and h["exact"] == h["evaluated"])
    return {"status": "EXACT_ON_EVALUATED_ROWS" if (clean and exact) else "NOT_ESTABLISHED",
            "hypothesis": top, "rows_evaluated": h["evaluated"] if h else 0,
            "caveat": "Technical observation of exact equality on evaluated rows; not verified financial equivalence "
                      "and not Finance sign-off."}


# The classification covers ONLY identity and the stated AMOUNT mapping (plus UNITS through the equivalence status). It says nothing
# about commitment totals, descriptive fields or anything else; those are listed separately as outstanding exceptions.
NO_DIFFERENCE_IN_SCOPE = "NO_DIFFERENCE_IN_IDENTITY_AND_AMOUNT_SCOPE"
CLASSIFICATION_SCOPE = ("ledger/account/period identity, duplicates, response contract and AMOUNT against the stated expected quantity. "
                        "NOT covered: commitment totals, descriptive fields, AMOUNT2, other attributes; see outstanding_exceptions.")
# Informational comparison whose snapshot counterpart is a different quantity by construction (second account name), not an exception.
INFORMATIONAL_COMPARISONS = {"ACCOUNTDESCRIPTION_vs_account_name2"}


def outstanding_exceptions(rep):
    """Differences OUTSIDE the classification scope. Reported as counts; never asserted to be explained or immaterial."""
    out = []
    cm = rep.get("commitments", {}).get("sum_of_six_vs_snapshot_total") or {}
    if cm.get("not_equal"):
        out.append({"area": "commitment_total", "differences": cm["not_equal"], "of": cm["equal"] + cm["not_equal"] + cm.get("not_comparable", 0),
                    "status": "UNRESOLVED (Finance register FIN-09)"})
    for name, x in (rep.get("metadata", {}).get("comparisons") or {}).items():
        n = x["counts"].get("different", 0)
        if n and name not in INFORMATIONAL_COMPARISONS:
            out.append({"area": name, "differences": n, "of": sum(x["counts"].values()), "status": "UNRESOLVED (descriptive field)"})
    return out


def verdict(rep, snap_meta):
    """Interface difference vs source-data change. HEURISTIC; evidence is listed rather than asserted."""
    ident, diff, amt = rep["identity"], rep["differences"], rep["amount"]
    n = max(rep["counts"]["snapshot_records"], 1)
    interface, drift = [], []
    if ident["unmapped_raas_ledgers"]:
        interface.append("RaaS ledger names not found in snapshot: %s" % ident["unmapped_raas_ledgers"])
    if ident["raas_duplicate_keys"]:
        interface.append("%d duplicate (ledger, account, period) keys in RaaS" % ident["raas_duplicate_keys"])
    if ident["snapshot_duplicate_keys"]:
        interface.append("%d duplicate keys in snapshot (should be impossible: primary key)" % ident["snapshot_duplicate_keys"])
    mm, top = diff["amount_vs_expected_mismatches"], amt.get("highest_ranked_hypothesis")
    expected = amt.get("expected_quantity", "balance")
    if mm and top and top != expected and amt["hypotheses"][top]["exact"] > amt["hypotheses"][expected]["exact"]:
        interface.append("AMOUNT ranks higher against '%s' than the expected '%s' (%s vs %s exact)" % (
            top, expected, amt["hypotheses"][top]["exact"], amt["hypotheses"][expected]["exact"]))
    if mm / n > 0.5:
        interface.append("%.1f%% of matched rows differ: systematic, not drift" % (100.0 * mm / n))
    if mm and diff["mismatch_pattern"]["sign_flipped"] / mm > 0.5:
        interface.append("most mismatches are sign inversions")
    if ident["missing_from_raas"] or ident["unexpected_in_raas"]:
        whole = ident["accounts_only_in_raas"] + ident["accounts_only_in_snapshot"]
        (drift if whole else interface).append("%d snapshot keys missing, %d unexpected in RaaS (%d whole accounts one-sided)" % (
            ident["missing_from_raas"], ident["unexpected_in_raas"], whole))
    if mm and not interface:
        drift.append("%d isolated amount differences, no systematic pattern (periods: %s)" % (
            mm, list(diff["amount_mismatch_by_period"])[:6]))
    cls = "INTERFACE_DIFFERENCE_SUSPECTED" if interface else ("SOURCE_DRIFT_CANDIDATE" if drift else NO_DIFFERENCE_IN_SCOPE)
    return {"classification": cls, "classification_is_heuristic": True, "classification_scope": CLASSIFICATION_SCOPE,
            "interface_evidence": interface, "drift_evidence": drift, "outstanding_exceptions": outstanding_exceptions(rep),
            "equivalence": equivalence(rep),
            "note": ("Classification is a heuristic. Only a fresh pipeline snapshot taken immediately before the RaaS call "
                     "separates source change from interface difference definitively."), "snapshot": snap_meta}


# ---------------------------------------------------------------- report
def render_markdown(rep, timing, payload=None, extraction=None):
    c, i, a, d, v, cm = rep["counts"], rep["identity"], rep["amount"], rep["differences"], rep["verdict"], rep["commitments"]
    eq = v["equivalence"]
    L = ["# RaaS vs PostgreSQL snapshot reconciliation", "",
         "Generated %s. Read-only on both sides. Contains financial samples: keep out of Git." %
         datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"), "",
         "**Classification (heuristic): %s**" % v["classification"],
         "Classification scope: %s" % v["classification_scope"],
         "**Equivalence status: %s** (%s on %s rows). %s" % (eq["status"], eq["hypothesis"], eq["rows_evaluated"], eq["caveat"]), ""]
    L += ["## Timing", ""] + ["- %s: %s" % (k, ("%.0f ms" % x) if x is not None else "n/a") for k, x in timing.items()] + [""]
    if payload:
        L += ["## Payload", ""] + ["- %s: %s" % kv for kv in payload.items()] + [""]
    if extraction:
        L += ["## Response contract", "", "- Contract issues: %s" % (extraction["contract_issues"] or "none"),
              "- Messages: %s" % (extraction["messages"] or "none"),
              "- Fields present in all rows: %s" % extraction["field_coverage"]["present_in_all_rows"],
              "- Missing/partial: %s" % (extraction["field_coverage"]["missing_or_partial"] or "none"),
              "- Unexpected fields: %s" % (extraction["field_coverage"]["unexpected_fields"] or "none"),
              "- Known-failing fields present: %s" % (extraction["field_coverage"]["known_failing_fields_present"] or "none"), ""]
    L += ["## Counts", "", "- RaaS records %s (declared total %s, matches: %s)" % (
        c["raas_records"], c["raas_declared_total"], c["raas_total_matches_records"]),
          "- Snapshot records %s" % c["snapshot_records"], "- RaaS by ledger: %s" % c["raas_by_ledger"],
          "- Snapshot by ledger: %s" % c["snapshot_by_ledger"], ""]
    L += ["## Identity", "", "- Ledger mapping: %s; unmapped: %s" % (i["ledger_name_mapping"], i["unmapped_raas_ledgers"]),
          "- PERIOD corresponds to snapshot `%s` (overlap %s)" % (i["period_basis_snapshot_column"], i["key_overlap_by_basis"]),
          "- Matched keys %s; missing from RaaS %s; unexpected in RaaS %s" % (
              i["matched_keys"], i["missing_from_raas"], i["unexpected_in_raas"]),
          "- Duplicate keys: RaaS %s, snapshot %s" % (i["raas_duplicate_keys"], i["snapshot_duplicate_keys"]),
          "- Accounts only in RaaS %s / only in snapshot %s" % (i["accounts_only_in_raas"], i["accounts_only_in_snapshot"]), ""]
    L += ["## AMOUNT hypotheses (exact Decimal equality; a rate is not verification)", ""]
    for k, h in a["hypotheses"].items():
        L.append("- %s: %s/%s exact (rate %s); residual rows %s, net %s, max abs %s" % (
            k, h["exact"], h["evaluated"], h["match_rate"], h["residual_rows"], h["residual_net"], h["residual_max_abs"]))
    L += ["- Highest ranked: %s. %s" % (a["highest_ranked_hypothesis"], a["ranking_caveat"]), ""]
    L += ["## AMOUNT vs expected quantity (%s)" % a["expected_quantity"], "", "- Mismatches %s; net difference %s; pattern %s; UNITS: %s" % (
        d["amount_vs_expected_mismatches"], d["amount_vs_expected_net_difference"], d["mismatch_pattern"], rep["units"]), ""]
    L += ["## Commitments", "", "- " + cm["note"], "- Snapshot commitment keys: %s" % cm["snapshot_commitment_keys"],
          "- Mapping status: %s" % cm["mapping_status"]]
    for f, x in cm["consistency_by_field"].items():
        L.append("- %s: %s accounts, %s inconsistent across periods, %s non-zero, %s nulls" % (
            f, x["accounts"], x["accounts_inconsistent_across_periods"], x["accounts_with_nonzero_value"], x["null_values"]))
    for f, x in cm["category_comparison"].items():
        L.append("- compare %s: %s" % (f, {k: x[k] for k in x if k != "sample"}))
    L += ["- Sum of six vs snapshot total: %s" % cm["sum_of_six_vs_snapshot_total"], "- " + cm["raas_total_commitment_counterpart"], ""]
    if "amount2" in rep:
        a2 = rep["amount2"]
        L += ["## AMOUNT2 / UNITS2 (second amount set; exact Decimal equality)", ""]
        for k, h in a2["hypotheses"].items():
            L.append("- %s: %s/%s exact (rate %s); residual rows %s, net %s, max abs %s" % (
                a2["labels"][k], h["exact"], h["evaluated"], h["match_rate"], h["residual_rows"], h["residual_net"],
                h["residual_max_abs"]))
        L += ["- Highest ranked: %s. %s" % (a2["labels"].get(a2["highest_ranked_hypothesis"]), a2["ranking_caveat"]),
              "- UNITS2 = snapshot units2: %s/%s" % (a2["units2_field_exact"], a2["units2_field_evaluated"]), ""]
    if "period_sequence_evidence" in rep:
        L += ["## Period sequence evidence (not fabricated)", "", "- %s" % rep["period_sequence_evidence"], ""]
    if "metadata" in rep:
        m = rep["metadata"]
        L += ["## Expanded account / job / classification fields (account level)", "",
              "- Accounts: RaaS %s, snapshot %s" % (m["accounts_in_raas"], m["accounts_in_snapshot"])]
        for f, x in m["consistency_and_completeness"].items():
            L.append("- %s: inconsistent across periods %s, blank accounts %s, distinct values %s" % (
                f, x["accounts_inconsistent_across_periods"], x["accounts_blank"], x["distinct_non_blank_values"]))
        for name, x in m["comparisons"].items():
            L.append("- compare %s: %s" % (name, x["counts"]))
        if "status_crosstab" in m:
            L.append("- status crosstab: %s" % m["status_crosstab"])
        L += ["- External account parse: %s" % m["external_account_parse"],
              "- Component fields vs snapshot raw components: %s" % m["component_fields_vs_snapshot_raw_components"],
              "- Component fields vs ACCOUNT split: %s" % m["component_fields_vs_account_split"], ""]
        asm = rep["expanded_contract_assessment"]
        L += ["## Does the expanded contract remove other steps? (technical observation, one run)", ""]
        for k in ("separate_account_enumeration", "external_account_parsing", "separate_classification_lookup"):
            L += ["- **%s: %s**" % (k, asm[k]["evidence"])] + ["    - " + b for b in asm[k]["basis"]]
        L += ["- Still unavailable (not fabricated): %s" % asm["still_unavailable_not_fabricated"], "- " + asm["caveat"], ""]
    if "commitment_exceptions" in rep:
        ce = rep["commitment_exceptions"]["summary"]
        L += ["## Commitment total exceptions (detail only in the local JSON)", ""] + \
             ["- %s: %s" % (k, v_) for k, v_ in ce.items()] + [""]
    ox = v["outstanding_exceptions"]
    L += ["## Outstanding exceptions outside the classification scope", ""] + (
        ["- %s: %s of %s differ; %s" % (e["area"], e["differences"], e["of"], e["status"]) for e in ox] or ["- none detected in the compared fields"]) + [""]
    L += ["## Evidence", ""] + ["- interface: " + e for e in v["interface_evidence"]] + \
         ["- drift: " + e for e in v["drift_evidence"]] + ["", v["note"], ""]
    return "\n".join(L)


def _check_output_dir(out):
    """Reports contain financial samples: refuse a location inside a git work tree unless git ignores it."""
    absout = os.path.abspath(out)
    probe = absout if os.path.isdir(absout) else os.path.dirname(absout)
    os.makedirs(absout, exist_ok=True)
    g = shutil.which("git")
    if not g:
        return
    inside = subprocess.run([g, "-C", absout, "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        ign = subprocess.run([g, "-C", absout, "check-ignore", "-q", absout], capture_output=True)
        if ign.returncode != 0:
            raise RuntimeError("Output directory %s is inside a git work tree and not ignored; choose an ignored path (e.g. tmp/)" % absout)


EXIT_CLEAN, EXIT_DIFFERENCES, EXIT_COULD_NOT_RUN, EXIT_SCOPE_CLEAN_WITH_EXCEPTIONS = 0, 1, 2, 3


def exit_code(rep, extraction):
    """0 = contract valid, nothing differs in the classification scope AND no outstanding exception detected in compared fields.
    1 = contract problem or a difference inside the classification scope. 3 = the scope is clean but exceptions outside it remain
    (commitment totals, descriptive fields). 2 = could not run. Exit 0 is never a statement about Finance acceptance."""
    contract_ok = not extraction["contract_issues"] and not extraction["field_coverage"]["missing_or_partial"]
    if not contract_ok or rep["verdict"]["classification"] != NO_DIFFERENCE_IN_SCOPE:
        return EXIT_DIFFERENCES
    return EXIT_SCOPE_CLEAN_WITH_EXCEPTIONS if rep["verdict"]["outstanding_exceptions"] else EXIT_CLEAN


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raas-url")
    p.add_argument("--raas-file", help="saved RaaS JSON response instead of a live call")
    p.add_argument("--snapshot-csv", help="snapshot CSV instead of reading PostgreSQL")
    p.add_argument("--commitment-map", help="JSON {\"RAAS_FIELD\": \"SnapshotKey\"} explicit commitment mappings")
    p.add_argument("--investigate-commitments", action="store_true",
                   help="analyse accounts where the six categories do not sum to the snapshot CommitmentTotal (detail kept local)")
    p.add_argument("--accounts-csv", help="offline account metadata CSV (see ACCOUNT_SQL) for --investigate-commitments")
    p.add_argument("--save-raas", action="store_true",
                   help="keep the decoded RaaS response as gzip in --out (local financial payload; ignored folder only)")
    p.add_argument("--expected-amount", choices=("debit_minus_credit", "balance"), default="debit_minus_credit",
                   help="quantity AMOUNT is expected to equal (default: debit_minus_credit, established by the first live "
                        "TEST run); 'balance' restores the original comparison")
    p.add_argument("--env", default="TEST", help="source_environment in the snapshot (default TEST)")
    p.add_argument("--psql")
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--out", default="tmp/raas-reconciliation")
    a = p.parse_args(argv)
    timing, payload = {}, None
    try:
        _check_output_dir(a.out)
        cmap = None
        if a.commitment_map:
            with open(a.commitment_map, encoding="utf-8") as f:
                cmap = json.load(f)
        if a.raas_file:
            opener = gzip.open if a.raas_file.endswith(".gz") else open
            with opener(a.raas_file, "rt", encoding="utf-8-sig") as f:
                raas_text = f.read()
        else:
            if not a.raas_url:
                print("Need --raas-url (or --raas-file).", file=sys.stderr)
                return 2
            raas_text, ms, payload = fetch_raas(a.raas_url, SessionCookieAuth.from_environment(), a.timeout)
            timing["raas_extraction"] = ms
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if a.save_raas and not a.raas_file:
            with gzip.open(os.path.join(a.out, "raas-%s.json.gz" % stamp), "xt", encoding="utf-8") as f:
                f.write(raas_text)
        t0 = time.perf_counter()
        ex = parse_raas(raas_text)  # RaasError (e.g. CPM0014) is reported by the handler below
        timing["raas_parse"] = (time.perf_counter() - t0) * 1000.0
        if a.snapshot_csv:
            with open(a.snapshot_csv, encoding="utf-8-sig", newline="") as f:
                snap_text = f.read()
        else:
            snap_text, ms = fetch_snapshot(find_psql(a.psql), a.env)
            timing["snapshot_read"] = ms
        snap = parse_snapshot(snap_text)
        if not snap:
            print("Snapshot is empty for environment %s." % a.env, file=sys.stderr)
            return 2
        meta = {"run_id": snap[0]["run_id"], "generation": snap[0]["generation"],
                "extraction_started_at": snap[0]["extracted_at"], "published_at": snap[0]["published_at"]}
        accounts = None
        if a.investigate_commitments or any(r["meta"] for r in ex["rows"][:1000]):   # expanded contract or explicit request
            if a.accounts_csv:
                with open(a.accounts_csv, encoding="utf-8-sig", newline="") as f:
                    acct_text = f.read()
            else:
                acct_text, ms = fetch_accounts(find_psql(a.psql), a.env), None
            accounts = parse_accounts(acct_text)
        t0 = time.perf_counter()
        rep = reconcile(ex["rows"], snap, ex["total"], meta, cmap, accounts, a.expected_amount)
        timing["reconciliation"] = (time.perf_counter() - t0) * 1000.0
        if a.investigate_commitments:
            lm = map_ledgers(ex["rows"], snap)[0]
            rep["commitment_exceptions"] = investigate_commitment_exceptions(ex["rows"], lm, accounts)
    except RaasError as e:
        print("RaaS did not return a usable DataSet: %s" % e, file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - CLI boundary; message only, never headers/cookies
        print("Reconciliation could not run: %s" % e, file=sys.stderr)
        return 2
    rep["timing_ms"], rep["payload"] = timing, payload
    rep["response_contract"] = {k: ex[k] for k in ("contract_issues", "messages", "codes", "field_coverage")}
    # Evidence files are never overwritten: exclusive creation ('x'); earlier reports and payloads stay untouched.
    with open(os.path.join(a.out, "recon-%s.json" % stamp), "x", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, default=str)
    md = render_markdown(rep, timing, payload, ex)
    with open(os.path.join(a.out, "recon-%s.md" % stamp), "x", encoding="utf-8") as f:
        f.write(md)
    print(md)
    return exit_code(rep, ex)


if __name__ == "__main__":
    sys.exit(main())
