"""Offline tests for tools/raas_reconcile.py (synthetic data only; no network, no database)."""
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import raas_reconcile as rr  # noqa: E402

D = Decimal


def snap_row(ledger, acct, seq, bal, period=None, units=D(0)):
    return {"run_id": "r", "generation": "3", "extracted_at": "t", "published_at": "t", "ledger": ledger,
            "ledger_role": "ACTUAL", "account": acct, "source_period": str(period or 202500 + seq),
            "period_seq": str(seq), "balance": bal, "debit": D(0), "credit": D(0), "balance2": D(0),
            "debit2": D(0), "credit2": D(0), "units1": units, "units2": D(0)}


def raas_row(ledger, acct, period, amount, units=D(0)):
    return {"ledger": ledger, "account": acct, "short_desc": "x", "period": str(period), "amount": amount, "units": units}


def base():
    snap = [snap_row("L1", "A1", s, D(s * 10)) for s in (1, 2, 3)] + [snap_row("L2", "B1", 1, D("0.10"))]
    raas = [raas_row(r["ledger"], r["account"], r["source_period"], r["balance"]) for r in snap]
    return raas, snap


class Parse(unittest.TestCase):
    def test_decimal_exact_and_envelope(self):
        text = '{"Records":[{"LEDGERNAME":"L","INTERNALACCOUNT":"1","PERIOD":202501,"AMOUNT":0.1,"UNITS":1.50}],"TotalRecordCount":1}'
        rows, total, keys = rr.parse_raas(text)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["amount"], D("0.1"))
        self.assertIsInstance(rows[0]["amount"], Decimal)
        self.assertEqual(rows[0]["period"], "202501")

    def test_no_list_is_an_error(self):
        with self.assertRaises(ValueError):
            rr.parse_raas('{"a":1}')

    def test_high_precision_survives(self):
        rows, _, _ = rr.parse_raas('[{"LEDGERNAME":"L","INTERNALACCOUNT":"1","PERIOD":1,"AMOUNT":12345678901234.123456789}]')
        self.assertEqual(rows[0]["amount"], D("12345678901234.123456789"))


class Reconcile(unittest.TestCase):
    def test_identical(self):
        raas, snap = base()
        rep = rr.reconcile(raas, snap, len(raas))
        self.assertEqual(rep["verdict"]["classification"], "NO_DIFFERENCE")
        self.assertEqual(rep["identity"]["matched_keys"], 4)
        self.assertEqual(rep["amount"]["best_fit"], "balance")

    def test_period_basis_is_measured_not_assumed(self):
        raas, snap = base()
        raas = [dict(r, period=str(int(r["period"]) - 202500)) for r in raas]  # PERIOD is the sequence number
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["identity"]["period_basis_snapshot_column"], "period_seq")
        self.assertEqual(rep["identity"]["matched_keys"], 4)

    def test_missing_unexpected_duplicate(self):
        raas, snap = base()
        dropped = raas.pop()                      # snapshot key missing from RaaS (whole account B1)
        raas.append(raas_row("L1", "NEW", 202501, D(5)))   # unexpected
        raas.append(dict(raas[0]))                # duplicate
        rep = rr.reconcile(raas, snap)
        i = rep["identity"]
        self.assertEqual(i["missing_from_raas"], 1)
        self.assertEqual(i["unexpected_in_raas"], 1)
        self.assertEqual(i["raas_duplicate_keys"], 1)
        self.assertEqual(rep["verdict"]["classification"], "INTERFACE_DIFFERENCE_SUSPECTED")  # duplicates are interface evidence
        self.assertIn(dropped["account"], str(i["missing_sample"]))

    def test_isolated_amount_change_is_drift_candidate(self):
        raas, snap = base()
        raas[1]["amount"] += D("0.01")
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["differences"]["amount_vs_balance_mismatches"], 1)
        self.assertEqual(rep["differences"]["amount_vs_balance_net_difference"], "0.01")
        self.assertEqual(rep["verdict"]["classification"], "SOURCE_DRIFT_CANDIDATE")

    def test_penny_precision_no_float_error(self):
        snap = [snap_row("L1", "A", 1, D("0.1")), snap_row("L1", "A", 2, D("0.3"))]
        raas = [raas_row("L1", "A", "202501", D("0.1")), raas_row("L1", "A", "202502", D("0.1") + D("0.2"))]
        self.assertEqual(rr.reconcile(raas, snap)["differences"]["amount_vs_balance_mismatches"], 0)

    def test_movement_semantics_detected(self):
        # snapshot holds cumulative balances; RaaS holds period movements
        snap = [snap_row("L1", "A", s, b) for s, b in ((1, D(10)), (2, D(25)), (3, D(25)), (4, D(40)))]
        raas = [raas_row("L1", "A", r["source_period"], m) for r, m in zip(snap, (D(10), D(15), D(0), D(15)))]
        rep = rr.reconcile(raas, snap)
        self.assertIn(rep["amount"]["best_fit"], ("movement_vs_prev_balance", "cumulative_sum_of_amount"))
        self.assertEqual(rep["amount"]["hypotheses"]["cumulative_sum_of_amount"]["exact"], 4)
        self.assertEqual(rep["verdict"]["classification"], "INTERFACE_DIFFERENCE_SUSPECTED")

    def test_sign_inversion_is_interface(self):
        raas, snap = base()
        raas = [dict(r, amount=-r["amount"]) for r in raas]
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["verdict"]["classification"], "INTERFACE_DIFFERENCE_SUSPECTED")
        self.assertGreater(rep["differences"]["mismatch_pattern"]["sign_flipped"], 0)

    def test_ledger_mapping_case_insensitive_and_unmapped(self):
        raas, snap = base()
        raas[0]["ledger"] = "l1"
        raas.append(raas_row("OTHER", "Z", 1, D(1)))
        rep = rr.reconcile(raas, snap)
        self.assertEqual(rep["identity"]["unmapped_raas_ledgers"], ["OTHER"])
        self.assertEqual(rep["identity"]["ledger_name_mapping"]["l1"], "L1")

    def test_report_renders_and_is_json_safe(self):
        raas, snap = base()
        rep = rr.reconcile(raas, snap, 4, {"run_id": "r"})
        json.dumps(rep, default=str)
        self.assertIn("Classification", rr.render_markdown(rep, {"reconciliation": 1.0, "raas_extraction": None}))


class Safety(unittest.TestCase):
    def test_snapshot_sql_is_a_single_select_and_literal_is_escaped(self):
        self.assertEqual(rr.sql_literal("TE'ST"), "'TE''ST'")
        sql = rr.SNAPSHOT_SQL.format(env=rr.sql_literal("TEST")).lower()
        for bad in ("insert", "update", "delete", "drop", "alter", "truncate", "grant", "create"):
            self.assertNotIn(bad, sql.split())

    def test_cookie_not_accepted_on_command_line(self):
        src = (Path(rr.__file__)).read_text(encoding="utf-8")
        self.assertNotIn('"--cookie"', src)


if __name__ == "__main__":
    unittest.main()
