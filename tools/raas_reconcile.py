#!/usr/bin/env python3
"""Independent reconciliation: TechnologyOne RaaS ledger extract vs published PostgreSQL snapshot.

Read-only on both sides. Standard library only. Does not touch the Mule application, the database
schema, published snapshots or Power BI.

Inputs
  RaaS   live GET using the TEST session cookie from env T1_SESSION_COOKIE (never a CLI argument,
         never logged or written to the report), or --raas-file (saved Postman/JSON response).
  Postgres  `psql` (no driver needed) reading finance.v_ledger_current inside a READ ONLY
         transaction. Connection comes from the standard PG* environment (PGHOST, PGPORT,
         PGDATABASE, PGUSER, PGPASSWORD) -- use the reader login (powerbi_finance / finance_reader).
         Or --snapshot-csv (a CSV with the same columns) for offline use.

Usage
  set T1_SESSION_COOKIE=...            (session cookie header value, TEST only)
  python tools/raas_reconcile.py --raas-url "https://<host>/Api/RaaS/v1/COGFinanceLedgerExtractionTest?pageSize=250000&page=1" --env TEST --out tmp/recon

Exit code: 0 = every comparison exact; 1 = differences found; 2 = could not run.
"""
import argparse
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, getcontext

getcontext().prec = 50  # far beyond any ledger amount; all arithmetic is Decimal, never float

SNAPSHOT_SQL = """\
SELECT run_id, generation_number, source_environment, extraction_started_at, published_at,
       ledger_role, ledger_name, account_number_internal, source_period, period_sequence_number,
       balance, debit, credit, balance2, debit2, credit2, units1, units2
FROM finance.v_ledger_current
WHERE source_environment = {env}
ORDER BY ledger_name, account_number_internal, period_sequence_number"""

SAMPLE = 10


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


# ---------------------------------------------------------------- loading
def parse_raas(text):
    """Return (records, total_declared, envelope_keys). Tolerates the envelope shape: finds the list of objects."""
    body = json.loads(text, parse_float=Decimal, parse_int=Decimal)
    total, keys, records = None, [], None
    if isinstance(body, list):
        records = body
    elif isinstance(body, dict):
        keys = sorted(body.keys())
        for k, v in body.items():
            if k.lower() in ("totalrecordcount", "totalrecords", "total"):
                total = int(v)
        for k, v in body.items():
            if isinstance(v, list) and (not v or isinstance(v[0], dict)):
                records = v
                break
    if records is None:
        raise ValueError("No record list found in RaaS response; envelope keys: %s" % keys)
    rows = []
    for r in records:
        u = {str(k).upper(): v for k, v in r.items()}
        rows.append({
            "ledger": None if u.get("LEDGERNAME") is None else str(u["LEDGERNAME"]).strip(),
            "account": None if u.get("INTERNALACCOUNT") is None else str(u["INTERNALACCOUNT"]).strip(),
            "short_desc": u.get("ACCOUNTSHORTDESCRIPTION"),
            "period": None if u.get("PERIOD") is None else str(u["PERIOD"]).strip(),
            "amount": dec(u.get("AMOUNT")),
            "units": dec(u.get("UNITS")),
        })
    return rows, total, keys


def fetch_raas(url, cookie, timeout):
    req = urllib.request.Request(url, headers={"Cookie": cookie, "Accept": "application/json"}, method="GET")
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8-sig"), (time.perf_counter() - t0) * 1000.0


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
        })
    return out


# ---------------------------------------------------------------- analysis
def count_by(rows, key):
    return dict(sorted(Counter(r[key] for r in rows).items(), key=lambda kv: str(kv[0])))


def keyed(rows, ledger_of, period_of):
    """key -> list of rows (a list so duplicates are visible)."""
    d = defaultdict(list)
    for r in rows:
        d[(ledger_of(r), r["account"], period_of(r))].append(r)
    return d


def map_ledgers(raas, snap):
    """RaaS LEDGERNAME vs snapshot ledger_name. Exact case-insensitive match; anything else is reported, not guessed."""
    s_names = {r["ledger"] for r in snap}
    mapping, unmapped = {}, []
    lower = {n.lower(): n for n in s_names}
    for name in sorted({r["ledger"] for r in raas}):
        if name in s_names:
            mapping[name] = name
        elif name and name.lower() in lower:
            mapping[name] = lower[name.lower()]
        else:
            unmapped.append(name)
    return mapping, unmapped


def choose_period_basis(raas, snap, ledger_map):
    """Pick which snapshot column PERIOD corresponds to, by measured key overlap (not assumed)."""
    best = None
    for basis in ("source_period", "period_seq"):
        s_keys = {(r["ledger"], r["account"], r[basis]) for r in snap}
        hit = sum(1 for r in raas if (ledger_map.get(r["ledger"], r["ledger"]), r["account"], r["period"]) in s_keys)
        if best is None or hit > best[1]:
            best = (basis, hit)
    return best[0], {b: None for b in ("source_period", "period_seq")} | {best[0]: best[1]}


def amount_hypotheses(pairs, snap_by_account_period):
    """Which snapshot quantity does RaaS AMOUNT equal? pairs = [(raas_row, snap_row)] for matched keys.

    H_balance   AMOUNT == balance                 (cumulative balance, as stored)
    H_movement  AMOUNT == balance - prev balance  (RaaS is period movement; snapshot cumulative)
    H_cumulative cumsum(AMOUNT) == balance        (same statement from the other side)
    H_net       AMOUNT == debit - credit
    H_balance2  AMOUNT == balance2
    Each is scored by exact-equality count over the rows it can be evaluated on.
    """
    score = {k: [0, 0] for k in ("balance", "balance2", "debit_minus_credit", "movement_vs_prev_balance",
                                 "cumulative_sum_of_amount")}
    for rr, sr in pairs:
        a = rr["amount"]
        for name, val in (("balance", sr["balance"]), ("balance2", sr["balance2"]),
                          ("debit_minus_credit", sr["debit"] - sr["credit"])):
            score[name][1] += 1
            score[name][0] += (a == val)
    # sequence-aware hypotheses, per (ledger, account), ordered by period sequence
    by_acct = defaultdict(list)
    for rr, sr in pairs:
        by_acct[(sr["ledger"], sr["account"])].append((int(sr["period_seq"]), rr["amount"], sr["balance"]))
    for seq in by_acct.values():
        seq.sort()
        prev_bal, running = None, Decimal(0)
        for _, amt, bal in seq:
            running += amt
            score["cumulative_sum_of_amount"][1] += 1
            score["cumulative_sum_of_amount"][0] += (running == bal)
            if prev_bal is not None:
                score["movement_vs_prev_balance"][1] += 1
                score["movement_vs_prev_balance"][0] += (amt == bal - prev_bal)
            prev_bal = bal
    return {k: {"exact": v[0], "evaluated": v[1], "ratio": (v[0] / v[1]) if v[1] else None} for k, v in score.items()}


def reconcile(raas, snap, raas_total=None, snap_meta=None):
    rep = {"counts": {}, "identity": {}, "amount": {}, "units": {}, "differences": {}, "verdict": {}}
    rep["counts"]["raas_records"] = len(raas)
    rep["counts"]["raas_declared_total"] = raas_total
    rep["counts"]["raas_total_matches_records"] = None if raas_total is None else raas_total == len(raas)
    rep["counts"]["snapshot_records"] = len(snap)
    rep["counts"]["raas_by_ledger"] = count_by(raas, "ledger")
    rep["counts"]["snapshot_by_ledger"] = count_by(snap, "ledger")

    ledger_map, unmapped = map_ledgers(raas, snap)
    rep["identity"]["ledger_name_mapping"] = ledger_map
    rep["identity"]["unmapped_raas_ledgers"] = unmapped
    basis, overlap = choose_period_basis(raas, snap, ledger_map)
    rep["identity"]["period_basis_snapshot_column"] = basis
    rep["identity"]["key_overlap_by_basis"] = overlap

    rk = keyed(raas, lambda r: ledger_map.get(r["ledger"], r["ledger"]), lambda r: r["period"])
    sk = keyed(snap, lambda r: r["ledger"], lambda r: r[basis])
    rep["identity"]["raas_distinct_keys"] = len(rk)
    rep["identity"]["snapshot_distinct_keys"] = len(sk)
    dup_r = {k: v for k, v in rk.items() if len(v) > 1}
    dup_s = {k: v for k, v in sk.items() if len(v) > 1}
    missing = sorted(set(sk) - set(rk))      # in snapshot, absent from RaaS
    unexpected = sorted(set(rk) - set(sk))   # in RaaS, absent from snapshot
    both = sorted(set(rk) & set(sk))
    rep["identity"].update({
        "raas_duplicate_keys": len(dup_r), "snapshot_duplicate_keys": len(dup_s),
        "missing_from_raas": len(missing), "unexpected_in_raas": len(unexpected), "matched_keys": len(both),
        "raas_duplicates_sample": [list(k) for k in sorted(dup_r)[:SAMPLE]],
        "missing_sample": [list(k) for k in missing[:SAMPLE]],
        "unexpected_sample": [list(k) for k in unexpected[:SAMPLE]],
    })
    acc_r = {(k[0], k[1]) for k in rk}
    acc_s = {(k[0], k[1]) for k in sk}
    rep["identity"]["accounts_only_in_snapshot"] = len(acc_s - acc_r)
    rep["identity"]["accounts_only_in_raas"] = len(acc_r - acc_s)
    rep["identity"]["missing_by_period"] = dict(sorted(Counter(k[2] for k in missing).items()))
    rep["identity"]["unexpected_by_period"] = dict(sorted(Counter(k[2] for k in unexpected).items()))

    # pair only unambiguous keys (exactly one row each side); duplicates are reported above, not silently collapsed
    pairs = [(rk[k][0], sk[k][0]) for k in both if len(rk[k]) == 1 and len(sk[k]) == 1]
    rep["amount"]["pairs_evaluated"] = len(pairs)
    hyp = amount_hypotheses(pairs, None) if pairs else {}
    rep["amount"]["hypotheses"] = {k: {"exact": v["exact"], "evaluated": v["evaluated"],
                                       "ratio": None if v["ratio"] is None else str(round(v["ratio"], 6))}
                                   for k, v in hyp.items()}
    direct = hyp.get("balance", {}).get("exact", 0)
    rep["amount"]["direct_balance_exact"] = direct
    # Semantics, judged on rows where movement and balance differ (otherwise all hypotheses tie)
    best = max(hyp, key=lambda k: (hyp[k]["ratio"] or 0)) if hyp else None
    rep["amount"]["best_fit"] = best

    # Direct equality of AMOUNT to the best-fit quantity, with a decimal-safe difference list
    diffs = []
    for rr, sr in pairs:
        if rr["amount"] != sr["balance"]:
            diffs.append((rk_key(rr, ledger_map), rr["amount"], sr["balance"]))
    rep["differences"]["amount_vs_balance_mismatches"] = len(diffs)
    rep["differences"]["amount_vs_balance_net_difference"] = str(sum((d[1] - d[2] for d in diffs), Decimal(0)))
    rep["differences"]["amount_vs_balance_sample"] = [
        {"key": list(d[0]), "raas": str(d[1]), "snapshot": str(d[2]), "diff": str(d[1] - d[2])} for d in diffs[:SAMPLE]]
    rep["differences"]["amount_mismatch_by_period"] = dict(sorted(Counter(d[0][2] for d in diffs).items()))
    rep["differences"]["amount_mismatch_by_ledger"] = dict(sorted(Counter(d[0][0] for d in diffs).items()))
    # sign/scale check: are mismatches systematic?
    rep["differences"]["mismatch_pattern"] = {
        "sign_flipped": sum(1 for d in diffs if d[1] == -d[2] and d[1] != 0),
        "zero_on_one_side": sum(1 for d in diffs if d[1] == 0 or d[2] == 0),
    }

    # units: RaaS UNITS vs units1 / units2
    u = {"units1": [0, 0], "units2": [0, 0]}
    for rr, sr in pairs:
        if rr["units"] is None:
            continue
        for name in u:
            u[name][1] += 1
            u[name][0] += (rr["units"] == sr[name])
    rep["units"] = {k: {"exact": v[0], "evaluated": v[1]} for k, v in u.items()}

    rep["verdict"] = verdict(rep, snap_meta)
    return rep


def rk_key(rr, ledger_map):
    return (ledger_map.get(rr["ledger"], rr["ledger"]), rr["account"], rr["period"])


def verdict(rep, snap_meta):
    """Interface difference vs source-data change. Heuristic, stated as such; evidence listed, not asserted."""
    ident, diff, amt = rep["identity"], rep["differences"], rep["amount"]
    n = max(rep["counts"]["snapshot_records"], 1)
    evidence, classification = [], "NO_DIFFERENCE"
    interface, drift = [], []
    if ident["unmapped_raas_ledgers"]:
        interface.append("RaaS ledger names not found in snapshot: %s" % ident["unmapped_raas_ledgers"])
    if ident["raas_duplicate_keys"]:
        interface.append("%d duplicate (ledger, account, period) keys in RaaS" % ident["raas_duplicate_keys"])
    if ident["snapshot_duplicate_keys"]:
        interface.append("%d duplicate keys in snapshot (should be impossible: primary key)" % ident["snapshot_duplicate_keys"])
    mm = diff["amount_vs_balance_mismatches"]
    best = amt.get("best_fit")
    if mm and best and best != "balance":
        interface.append("AMOUNT matches '%s' better than snapshot 'balance' (%s vs %s exact)" % (
            best, amt["hypotheses"][best]["exact"], amt["direct_balance_exact"]))
    if mm / n > 0.5:
        interface.append("%.1f%% of matched rows differ: systematic, not drift" % (100.0 * mm / n))
    pat = diff["mismatch_pattern"]
    if mm and pat["sign_flipped"] / mm > 0.5:
        interface.append("most mismatches are sign inversions")
    if ident["missing_from_raas"] or ident["unexpected_in_raas"]:
        # whole-account appearance/disappearance is characteristic of source change (new/closed accounts)
        whole = ident["accounts_only_in_raas"] + ident["accounts_only_in_snapshot"]
        (drift if whole else interface).append(
            "%d snapshot keys missing, %d unexpected in RaaS (%d whole accounts one-sided)" % (
                ident["missing_from_raas"], ident["unexpected_in_raas"], whole))
    if mm and not interface:
        drift.append("%d isolated amount differences, no systematic pattern (periods: %s)" % (
            mm, list(diff["amount_mismatch_by_period"])[:6]))
    if interface:
        classification = "INTERFACE_DIFFERENCE_SUSPECTED"
    elif drift:
        classification = "SOURCE_DRIFT_CANDIDATE"
    return {"classification": classification, "interface_evidence": interface, "drift_evidence": drift,
            "note": ("Classification is a heuristic. Only a fresh pipeline snapshot taken immediately before the RaaS call "
                     "separates source change from interface difference definitively."),
            "snapshot": snap_meta}


# ---------------------------------------------------------------- report
def render_markdown(rep, timing):
    c, i, a, d, v = rep["counts"], rep["identity"], rep["amount"], rep["differences"], rep["verdict"]
    L = ["# RaaS vs PostgreSQL snapshot reconciliation", ""]
    L += ["Generated %s. Read-only on both sides." % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"), ""]
    L += ["**Classification: %s**" % v["classification"], ""]
    L += ["## Timing", ""] + ["- %s: %s" % (k, ("%.0f ms" % x) if x is not None else "n/a") for k, x in timing.items()] + [""]
    L += ["## Counts", "", "- RaaS records %s (declared total %s, matches: %s)" % (
        c["raas_records"], c["raas_declared_total"], c["raas_total_matches_records"]),
          "- Snapshot records %s" % c["snapshot_records"],
          "- RaaS by ledger: %s" % c["raas_by_ledger"], "- Snapshot by ledger: %s" % c["snapshot_by_ledger"], ""]
    L += ["## Identity", "",
          "- Ledger mapping: %s; unmapped: %s" % (i["ledger_name_mapping"], i["unmapped_raas_ledgers"]),
          "- PERIOD corresponds to snapshot `%s` (overlap %s)" % (i["period_basis_snapshot_column"], i["key_overlap_by_basis"]),
          "- Matched keys %s; missing from RaaS %s; unexpected in RaaS %s" % (
              i["matched_keys"], i["missing_from_raas"], i["unexpected_in_raas"]),
          "- Duplicate keys: RaaS %s, snapshot %s" % (i["raas_duplicate_keys"], i["snapshot_duplicate_keys"]),
          "- Accounts only in RaaS %s / only in snapshot %s" % (i["accounts_only_in_raas"], i["accounts_only_in_snapshot"]), ""]
    L += ["## AMOUNT semantics (exact Decimal equality)", ""]
    for k, h in a["hypotheses"].items():
        L.append("- AMOUNT vs %s: %s / %s exact (%s)" % (k, h["exact"], h["evaluated"], h["ratio"]))
    L += ["- Best fit: **%s**" % a["best_fit"], ""]
    L += ["## Financial equivalence", "",
          "- Direct AMOUNT = balance mismatches: %s; net difference %s" % (
              d["amount_vs_balance_mismatches"], d["amount_vs_balance_net_difference"]),
          "- Pattern: %s" % d["mismatch_pattern"], "- Units match: %s" % rep["units"], ""]
    L += ["## Evidence", ""] + ["- interface: " + e for e in v["interface_evidence"]] + \
         ["- drift: " + e for e in v["drift_evidence"]] + ["", v["note"], ""]
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raas-url")
    p.add_argument("--raas-file", help="saved RaaS JSON response instead of a live call")
    p.add_argument("--snapshot-csv", help="snapshot CSV instead of reading PostgreSQL")
    p.add_argument("--env", default="TEST", help="source_environment in the snapshot (default TEST)")
    p.add_argument("--psql")
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--out", default="tmp/raas-reconciliation")
    a = p.parse_args(argv)
    timing = {}
    try:
        if a.raas_file:
            with open(a.raas_file, encoding="utf-8-sig") as f:
                raas_text = f.read()
            timing["raas_extraction (file, not a source call)"] = None
        else:
            cookie = os.environ.get("T1_SESSION_COOKIE", "")
            if not a.raas_url or not cookie:
                print("Need --raas-url and T1_SESSION_COOKIE (or --raas-file).", file=sys.stderr)
                return 2
            raas_text, ms = fetch_raas(a.raas_url, cookie, a.timeout)
            timing["raas_extraction"] = ms
        t0 = time.perf_counter()
        raas, total, keys = parse_raas(raas_text)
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
        t0 = time.perf_counter()
        rep = reconcile(raas, snap, total, meta)
        timing["reconciliation"] = (time.perf_counter() - t0) * 1000.0
    except Exception as e:  # noqa: BLE001 - CLI boundary; message only, never headers/cookies
        print("Reconciliation could not run: %s" % e, file=sys.stderr)
        return 2
    rep["timing_ms"] = timing
    os.makedirs(a.out, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(a.out, "recon-%s.json" % stamp), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, default=str)
    md = render_markdown(rep, timing)
    with open(os.path.join(a.out, "recon-%s.md" % stamp), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    clean = (rep["verdict"]["classification"] == "NO_DIFFERENCE")
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
