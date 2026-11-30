"""Offline tests for tools/raas_reconcile.py (synthetic data only; loopback HTTP stub; no T1, no database)."""
import gzip
import http.server
import json
import os
import sys
import threading
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import raas_reconcile as rr  # noqa: E402

D = Decimal
CF = rr.COMMITMENT_FIELDS


def snap_row(ledger, acct, seq, bal, acct_commit=None, period_commit=None):
    return {"run_id": "r", "generation": "3", "extracted_at": "t", "published_at": "t", "ledger": ledger,
            "ledger_role": "ACTUAL", "account": acct, "source_period": str(202500 + seq), "period_seq": str(seq),
            "balance": bal, "debit": D(0), "credit": D(0), "balance2": D(0), "debit2": D(0), "credit2": D(0),
            "units1": D(0), "units2": D(0), "account_commitments": acct_commit or {}, "period_commitments": period_commit or {}}


def raas_row(ledger, acct, period, amount, units=D(0), commitments=None):
    return {"ledger": ledger, "account": acct, "short_desc": "x", "period": str(period), "amount": amount,
            "units": units, "commitments": commitments or {}}


def base():
    snap = [snap_row("L1", "A1", s, D(s * 10)) for s in (1, 2, 3)] + [snap_row("L2", "B1", 1, D("0.10"))]
    raas = [raas_row(r["ledger"], r["account"], r["source_period"], r["balance"]) for r in snap]
    return raas, snap


def envelope(records, total=None, key="k", messages=None):
    return json.dumps({"DataSet": records, "TotalRecordCount": len(records) if total is None else total,
                       "Key": key, "Messages": messages or []})


class Contract(unittest.TestCase):
    def test_valid_envelope_and_exact_decimals(self):
        rec = {"LEDGERNAME": "L", "INTERNALACCOUNT": "1", "PERIOD": 202501, "AMOUNT": 0.1, "UNITS": 1.50,
               "CONTRACTCOMMITMENTAMOUNT1": 2.25, "RECEIVEDPURCHASEORDERCOMMITMEN": 0}
        r = rr.parse_raas(envelope([rec]))
        row = r["rows"][0]
        self.assertEqual(row["amount"], D("0.1"))
        self.assertEqual(row["commitments"]["CONTRACTCOMMITMENTAMOUNT1"], D("2.25"))
        self.assertIn("RECEIVEDPURCHASEORDERCOMMITMEN", row["commitments"])   # truncated name preserved
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["contract_issues"], [])
        self.assertIn("REVENUECOMMITMENTAMOUNT1", r["field_coverage"]["missing_or_partial"])

    def test_error_envelope_cpm0014(self):
        text = json.dumps({"Messages": [{"Code": "CPM0014", "Text": "Database execution error"}], "Key": "x"})
        with self.assertRaises(rr.RaasError) as cm:
            rr.parse_raas(text)
        self.assertEqual(cm.exception.codes, ["CPM0014"])

    def test_error_envelope_string_messages(self):
        with self.assertRaises(rr.RaasError) as cm:
            rr.parse_raas('{"Messages":["CPM0014 failed"]}')
        self.assertEqual(cm.exception.codes, ["CPM0014"])

    def test_not_json_and_not_object_and_bad_dataset(self):
        for bad in ("<html>", "[1]", '{"DataSet": 5}', '{"foo":1}'):
            with self.assertRaises(rr.RaasError):
                rr.parse_raas(bad)

    def test_contract_issues_reported_not_fatal(self):
        r = rr.parse_raas('{"DataSet":[{"LEDGERNAME":"L","INTERNALACCOUNT":"1","PERIOD":1,"AMOUNT":1}],"TotalRecordCount":"x"}')
        self.assertGreaterEqual(len(r["contract_issues"]), 3)   # total, Key, Messages

    def test_known_failing_and_unexpected_fields_flagged(self):
        r = rr.parse_raas(envelope([{"LEDGERNAME": "L", "INTERNALACCOUNT": "1", "PERIOD": 1, "AMOUNT": 1,
                                     "COMMITMENTAMOUNT1TOTAL": 5, "SURPRISE": 1}]))
        self.assertEqual(r["field_coverage"]["known_failing_fields_present"], ["COMMITMENTAMOUNT1TOTAL"])
        self.assertIn("SURPRISE", r["field_coverage"]["unexpected_fields"])

    def test_high_precision_survives(self):
        text = ('{"DataSet":[{"LEDGERNAME":"L","INTERNALACCOUNT":"1","PERIOD":1,"AMOUNT":12345678901234.123456789}],'
                '"TotalRecordCount":1,"Key":"k","Messages":[]}')
        r = rr.parse_raas(text)
        self.assertEqual(r["rows"][0]["amount"], D("12345678901234.123456789"))


class Reconcile(unittest.TestCase):
    def test_identical(self):
        raas, snap = base()
        rep = rr.reconcile(raas, snap, len(raas))
        self.assertEqual(rep["verdict"]["classification"], "NO_DIFFERENCE")
        self.assertEqual(rep["amount"]["highest_ranked_hypothesis"], "balance")
        self.assertEqual(rep["verdict"]["equivalence"]["status"], "EXACT_ON_EVALUATED_ROWS")
        self.assertTrue(rep["verdict"]["classification_is_heuristic"])

    def test_top_ranked_is_not_equivalence_when_residuals_remain(self):
        raas, snap = base()
        raas[1]["amount"] += D("0.01")
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["amount"]["highest_ranked_hypothesis"], "balance")
        h = rep["amount"]["hypotheses"]["balance"]
        self.assertEqual((h["residual_rows"], h["residual_net"], h["residual_max_abs"]), (1, "0.01", "0.01"))
        self.assertEqual(rep["verdict"]["equivalence"]["status"], "NOT_ESTABLISHED")

    def test_period_basis_is_measured(self):
        raas, snap = base()
        raas = [dict(r, period=str(int(r["period"]) - 202500)) for r in raas]
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["identity"]["period_basis_snapshot_column"], "period_seq")
        self.assertEqual(rep["identity"]["matched_keys"], 4)

    def test_missing_unexpected_duplicate(self):
        raas, snap = base()
        raas.pop()
        raas.append(raas_row("L1", "NEW", 202501, D(5)))
        raas.append(dict(raas[0]))
        i = rr.reconcile(raas, snap)["identity"]
        self.assertEqual((i["missing_from_raas"], i["unexpected_in_raas"], i["raas_duplicate_keys"]), (1, 1, 1))

    def test_isolated_change_is_drift_candidate(self):
        raas, snap = base()
        raas[1]["amount"] += D("0.01")
        self.assertEqual(rr.reconcile(raas, snap)["verdict"]["classification"], "SOURCE_DRIFT_CANDIDATE")

    def test_penny_precision(self):
        snap = [snap_row("L1", "A", 1, D("0.1")), snap_row("L1", "A", 2, D("0.3"))]
        raas = [raas_row("L1", "A", "202501", D("0.1")), raas_row("L1", "A", "202502", D("0.1") + D("0.2"))]
        self.assertEqual(rr.reconcile(raas, snap)["differences"]["amount_vs_balance_mismatches"], 0)

    def test_movement_semantics_detected_with_residuals_reported_per_hypothesis(self):
        snap = [snap_row("L1", "A", s, b) for s, b in ((1, D(10)), (2, D(25)), (3, D(25)), (4, D(40)))]
        raas = [raas_row("L1", "A", r["source_period"], m) for r, m in zip(snap, (D(10), D(15), D(0), D(15)))]
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["amount"]["hypotheses"]["cumulative_sum_of_amount"]["exact"], 4)
        self.assertEqual(rep["amount"]["hypotheses"]["balance"]["residual_rows"], 3)
        self.assertEqual(rep["verdict"]["classification"], "INTERFACE_DIFFERENCE_SUSPECTED")

    def test_sign_inversion_is_interface(self):
        raas, snap = base()
        raas = [dict(r, amount=-r["amount"]) for r in raas]
        self.assertEqual(rr.reconcile(raas, snap)["verdict"]["classification"], "INTERFACE_DIFFERENCE_SUSPECTED")

    def test_ledger_mapping(self):
        raas, snap = base()
        raas[0]["ledger"] = "l1"
        raas.append(raas_row("OTHER", "Z", 1, D(1)))
        i = rr.reconcile(raas, snap)["identity"]
        self.assertEqual(i["unmapped_raas_ledgers"], ["OTHER"])
        self.assertEqual(i["ledger_name_mapping"]["l1"], "L1")


class Commitments(unittest.TestCase):
    def dataset(self, per_period):
        snap = [snap_row("L1", "A1", s, D(s), acct_commit={"CommitmentTotal": D(100)}) for s in (1, 2, 3)]
        raas = [raas_row("L1", "A1", 202500 + s, D(s), commitments=c) for s, c in zip((1, 2, 3), per_period)]
        return raas, snap

    def test_repeated_values_are_consistent_and_not_summed_across_periods(self):
        same = {f: D(10) for f in CF}
        raas, snap = self.dataset([same, same, same])
        c = rr.reconcile(raas, snap)["commitments"]
        self.assertEqual(c["consistency_by_field"][CF[0]]["accounts_inconsistent_across_periods"], 0)
        # one value per category per account (6 x 10 = 60), not summed over the 3 periods; 60 != 100 is reported, not assumed
        s = c["sum_of_six_vs_snapshot_total"]
        self.assertEqual((s["equal"], s["not_equal"]), (0, 1))

    def test_inconsistency_across_periods_detected(self):
        a, b = {f: D(10) for f in CF}, {f: D(11) for f in CF}
        raas, snap = self.dataset([a, a, b])
        c = rr.reconcile(raas, snap)["commitments"]
        self.assertEqual(c["consistency_by_field"][CF[0]]["accounts_inconsistent_across_periods"], 1)

    def test_sum_of_six_equal_is_only_observed(self):
        vals = {f: D(0) for f in CF}
        vals[CF[0]] = D(100)
        raas, snap = self.dataset([vals, vals, vals])
        s = rr.reconcile(raas, snap)["commitments"]["sum_of_six_vs_snapshot_total"]
        self.assertEqual(s["equal"], 1)
        self.assertIn("not assumed", s["interpretation"])

    def test_unmapped_by_default_and_explicit_mapping_compares(self):
        vals = {f: D(5) for f in CF}
        raas, snap = self.dataset([vals] * 3)
        for r in snap:
            r["account_commitments"]["POCommit"] = D(5)
        c = rr.reconcile(raas, snap)["commitments"]
        self.assertEqual(c["mapping_status"][CF[3]], "unavailable")     # no guessing
        self.assertEqual(c["category_comparison"], {})
        c = rr.reconcile(raas, snap, commitment_map={CF[3]: "POCommit"})["commitments"]
        self.assertEqual(c["mapping_status"][CF[3]], "explicit")
        self.assertEqual(c["category_comparison"][CF[3]]["exact"], 1)

    def test_auto_map_on_exact_normalised_name_only(self):
        vals = {f: D(5) for f in CF}
        raas, snap = self.dataset([vals] * 3)
        for r in snap:
            r["account_commitments"]["ExpenseCommitmentAmount1"] = D(6)
        c = rr.reconcile(raas, snap)["commitments"]
        self.assertEqual(c["mapping_status"]["EXPENSECOMMITMENTAMOUNT1"], "auto-exact-name")
        self.assertEqual(c["category_comparison"]["EXPENSECOMMITMENTAMOUNT1"]["mismatched"], 1)

    def test_snapshot_csv_commitment_columns_parse_to_decimals(self):
        hdr = ("run_id,generation_number,source_environment,extraction_started_at,published_at,ledger_role,ledger_name,"
               "account_number_internal,source_period,period_sequence_number,balance,debit,credit,balance2,debit2,credit2,"
               "units1,units2,account_commitments,period_commitments")
        row = 'r,3,TEST,t,t,ACTUAL,L1,A1,202501,1,1,0,0,0,0,0,0,0,"{""CommitmentTotal"": 12.50}",'
        s = rr.parse_snapshot(hdr + "\n" + row + "\n")
        self.assertEqual(s[0]["account_commitments"]["CommitmentTotal"], D("12.50"))
        self.assertEqual(s[0]["period_commitments"], {})


class CommitmentExceptions(unittest.TestCase):
    def build(self, cats_by_acct, totals):
        raas, accounts = [], {}
        for (acct, cats), (total, tb, ba, status) in zip(cats_by_acct.items(), totals):
            for p in (1, 2):
                raas.append(raas_row("L1", acct, 202500 + p, D(1), commitments=dict(zip(CF, cats))))
            accounts[("L1", acct)] = {"status": status, "chart": "JOBCHRT2", "commitment_total": total,
                                      "total_balance": tb, "balance_amount1": ba}
        return raas, accounts

    def test_patterns_and_aggregates(self):
        z = [D(0)] * 6
        raas, accounts = self.build(
            {"OK": [D(1), D(2)] + z[:4],          # sums to 3, equals total: not an exception
             "EXTRA": [D(5)] + z[:5],             # sum 5, total 0 -> snapshot_total_zero
             "ONECAT": [D(7), D(3)] + z[:4],      # sum 10, total 3 -> diff +7 == first category
             "NEG": [D(-4), D(1)] + z[:4]},       # sum -3, total 2 -> diff -5, negative present, no simple pattern
            [(D(3), D(3), D(0), "A"), (D(0), D(0), D(0), "I"), (D(3), D(10), D(7), "A"), (D(2), D(9), D(7), "A")])
        out = rr.investigate_commitment_exceptions(raas, {"L1": "L1"}, accounts)
        s = out["summary"]
        self.assertEqual((s["comparable_accounts"], s["exceptions"]), (4, 3))
        self.assertEqual(s["net_difference_sum_minus_total"], "7")       # 5 + 7 - 5
        self.assertEqual(s["sum_absolute_difference"], "17")
        self.assertEqual(s["max_absolute_difference"], "7")
        self.assertEqual(s["sign_counts"], {"raas_sum_greater": 2, "raas_sum_less": 1})
        self.assertEqual(s["by_status"], {"I": 1, "A": 2})
        self.assertIn("snapshot_total_zero_raas_sum_nonzero", s["pattern_counts"])
        self.assertEqual(s["pattern_counts"]["diff_equals_plus_category"], 2)   # EXTRA and ONECAT
        self.assertIn("negative_category_present", s["pattern_counts"])
        self.assertEqual(s["snapshot_internal_consistency"]["equal_accounts"], 1)
        self.assertEqual(len(out["detail"]), 3)

    def test_inconsistent_or_missing_accounts_are_not_compared(self):
        raas, accounts = self.build({"A": [D(1)] * 6}, [(D(6), D(6), D(0), "A")])
        raas[1]["commitments"][CF[0]] = D(2)      # inconsistent across periods
        s = rr.investigate_commitment_exceptions(raas, {"L1": "L1"}, accounts)["summary"]
        self.assertEqual(s["comparable_accounts"], 0)

    def test_parse_accounts_exact(self):
        t = "ledger_name,account_number_internal,status,chart_name,commitment_total,balance_amount1,total_balance,balance_units1\nL1,A,A,JOBCHRT2,1.10,2.20,3.30,0\n"
        a = rr.parse_accounts(t)[("L1", "A")]
        self.assertEqual(a["total_balance"] - a["balance_amount1"], a["commitment_total"])

    def test_account_sql_selects_no_names_and_is_read_only(self):
        sql = rr.ACCOUNT_SQL.lower()
        self.assertNotIn("accountname", sql)
        for bad in ("insert", "update", "delete", "drop", "alter", "truncate", "grant", "create"):
            self.assertNotIn(bad, sql.replace("(", " ").replace(")", " ").split())


class _Handler(http.server.BaseHTTPRequestHandler):
    body = b""
    seen = {}

    def do_GET(self):  # noqa: N802
        type(self).seen = dict(self.headers)
        raw = gzip.compress(type(self).body)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


class FakeAuth:
    """Proves extraction is independent of the authentication mechanism."""

    def headers(self):
        return {"X-Test-Auth": "token-value"}


class Extraction(unittest.TestCase):
    def test_gzip_decoded_and_payload_recorded_with_pluggable_auth(self):
        _Handler.body = envelope([{"LEDGERNAME": "L", "INTERNALACCOUNT": "1", "PERIOD": 1, "AMOUNT": "1.5"}] * 200).encode()
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            text, ms, meta = rr.fetch_raas("http://127.0.0.1:%d/x" % srv.server_port, FakeAuth(), 10)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(meta["content_encoding"], "gzip")
        self.assertEqual(meta["decoded_bytes"], len(_Handler.body))
        self.assertLess(meta["wire_bytes"], meta["decoded_bytes"])
        self.assertEqual(_Handler.seen.get("X-Test-Auth"), "token-value")
        self.assertEqual(len(rr.parse_raas(text)["rows"]), 200)


class Safety(unittest.TestCase):
    def test_sql_is_single_read_only_select(self):
        self.assertEqual(rr.sql_literal("TE'ST"), "'TE''ST'")
        sql = rr.SNAPSHOT_SQL.format(env=rr.sql_literal("TEST")).lower().replace("(", " ").replace(")", " ")
        for bad in ("insert", "update", "delete", "drop", "alter", "truncate", "grant", "create"):
            self.assertNotIn(bad, sql.split())

    def test_auth_is_isolated_and_redacted(self):
        a = rr.SessionCookieAuth("secret-cookie")
        self.assertNotIn("secret-cookie", repr(a))
        self.assertEqual(a.headers(), {"Cookie": "secret-cookie"})
        src = Path(rr.__file__).read_text(encoding="utf-8")
        self.assertNotIn('"--cookie"', src)
        # extraction and reconciliation code never touch the cookie or its environment variable
        after_auth = src.split("# ---------------------------------------------------------------- extraction")[1]
        self.assertNotIn("T1_SESSION_COOKIE", after_auth)
        self.assertNotIn("Cookie", after_auth.split("def main")[0])

    def test_missing_cookie_env_is_an_error(self):
        os.environ.pop("T1_SESSION_COOKIE", None)
        with self.assertRaises(rr.RaasError):
            rr.SessionCookieAuth.from_environment()


if __name__ == "__main__":
    unittest.main()
