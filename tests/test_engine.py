"""Offline domain/accounting/risk checks for the EUR paper engine."""
import concurrent.futures
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daytrader.engine import (PaperEngine, TradingCalendar, TradingError, decimal,
                             money, simulate, trading_status, valid_isin)

NOW = "2026-12-07T10:00:00+01:00"
ISIN = "DE0007164600"


def order(**kwargs):
    payload = {"isin": ISIN, "name": "SAP", "side": "buy", "quantity": "2",
               "bid": "100", "ask": "100.10", "quote_at": NOW,
               "venue": "XETRA", "currency": "EUR", "stop": "98", "target": "105"}
    payload.update(kwargs)
    return payload


class Validation(unittest.TestCase):
    def test_isin_check_digit_and_ascii_format(self):
        for isin in ("DE0007164600", "US0378331005", "IE00B4L5Y983", "US88160R1014"):
            self.assertTrue(valid_isin(isin), isin)
        for isin in ("DE0007164601", "AAPL", "us0378331005", "DE000716460٠", None, 123):
            self.assertFalse(valid_isin(isin), isin)

    def test_exact_money_and_nonfinite_validation(self):
        self.assertEqual(money("1.005"), "1.01")
        for val in (True, False, "NaN", "Infinity", None, "1e100", "garbage", "1e-1000000000", "1e1000000000", "0e1000000000", "0" * 200):
            with self.assertRaises(TradingError, msg=str(val)):
                decimal(val)

    def test_calendar_sessions_holidays_unknown_venue_and_dst(self):
        self.assertTrue(trading_status(NOW)["open"])
        for at in ("2026-12-06T10:00:00+01:00", "2026-12-24T10:00:00+01:00",
                   "2026-12-31T10:00:00+01:00", "2026-04-03T10:00:00+02:00",
                   "2026-04-06T10:00:00+02:00", "2026-12-07T08:59:59+01:00",
                   "2026-12-07T17:30:00+01:00", "2028-12-07T12:00:00+01:00"):
            self.assertFalse(trading_status(at)["open"], at)
        self.assertFalse(trading_status(NOW, venue="LSX")["open"])
        # Berlin's daylight saving offset, not a fixed UTC offset.
        self.assertTrue(trading_status("2026-07-01T07:00:00Z")["open"])
        self.assertFalse(trading_status("2026-12-07T07:00:00Z")["open"])
        explicit = TradingCalendar(years=(2026,), holidays=frozenset({datetime(2026, 12, 7).date()}))
        self.assertFalse(trading_status(NOW, explicit)["open"])
        with self.assertRaises(TradingError):
            trading_status("2026-12-07T10:00:00")


class PaperLedger(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "paper.sqlite3"
        self.engine = PaperEngine(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_proposal_does_not_change_ledger_and_duplicate_fill_rejected(self):
        proposal = self.engine.propose(order(), now=NOW)
        self.assertEqual(self.engine.snapshot(now=NOW)["cash"], "10000.00")
        self.assertEqual(proposal["cash_change"], "-201.20")
        self.assertEqual(proposal["fee"], "1.00")
        self.assertEqual(len(proposal["fingerprint"]), 64)
        filled = self.engine.fill(proposal["id"], now=NOW)
        self.assertEqual(filled["snapshot"]["cash"], "9798.80")
        self.assertEqual(filled["snapshot"]["positions"][0]["quantity"], "2")
        self.assertEqual(filled["snapshot"]["performance"]["total_pnl"], "-1.00")
        with self.assertRaises(TradingError):
            self.engine.fill(proposal["id"], now=NOW)
        self.assertEqual(len(self.engine.snapshot(now=NOW)["trades"]), 1)
        self.assertEqual(self.engine.proposals()[0]["status"], "filled")

    def test_fifo_realized_unrealized_and_fees_reconcile(self):
        p1 = self.engine.propose(order(quantity="3"), now=NOW)
        self.engine.fill(p1["id"], now=NOW)
        p2 = self.engine.propose(order(quantity="2", bid="110", ask="110.10", stop="108", target="115"), now=NOW)
        self.engine.fill(p2["id"], now=NOW)
        sell = self.engine.propose(order(side="sell", quantity="4", bid="120", ask="120.10"), now=NOW)
        self.engine.fill(sell["id"], now=NOW)
        snap = self.engine.snapshot({ISIN: {"bid": "120", "ask": "120.1", "currency": "EUR", "quote_at": NOW}}, now=NOW)
        self.assertEqual(snap["cash"], "9956.50")
        self.assertEqual(snap["positions"][0]["quantity"], "1")
        self.assertEqual(snap["positions"][0]["cost_basis"], "110.60")
        self.assertEqual(snap["performance"]["realized_pnl"], "67.10")
        self.assertEqual(snap["performance"]["unrealized_pnl"], "9.40")
        self.assertEqual(snap["performance"]["total_pnl"], "76.50")
        self.assertEqual(snap["performance"]["fees"], "3.00")
        realized = Decimal(snap["performance"]["realized_pnl"])
        unrealized = Decimal(snap["performance"]["unrealized_pnl"])
        self.assertEqual(realized + unrealized, Decimal(snap["performance"]["total_pnl"]))

    def test_fractional_lot_rounding_preserves_cents(self):
        p = self.engine.propose(order(quantity="3", ask="100", bid="100"), now=NOW)
        self.engine.fill(p["id"], now=NOW)
        for _ in range(3):
            p = self.engine.propose(order(side="sell", quantity="1", bid="100", ask="100"), now=NOW)
            self.engine.fill(p["id"], now=NOW)
        snap = self.engine.snapshot(now=NOW)
        self.assertEqual(snap["positions"], [])
        self.assertEqual(snap["cash"], "9996.00")
        self.assertEqual(snap["performance"]["realized_pnl"], "-4.00")

    def test_cash_flows_are_not_profit_and_persisted_config_does_not_reset(self):
        snap = self.engine.cash_flow("500", now=NOW)
        self.assertEqual(snap["performance"]["total_pnl"], "0.00")
        self.assertEqual(snap["performance"]["net_contributions"], "10500.00")
        self.engine.cash_flow("-400", now=NOW)
        second = PaperEngine(self.path, initial_cash="20000")
        self.assertEqual(second.snapshot(now=NOW)["cash"], "10100.00")
        self.assertEqual(len(second.snapshot(now=NOW)["cash_flows"]), 3)
        with self.assertRaises(TradingError):
            second.cash_flow("-20000", now=NOW)
        self.assertEqual(second.snapshot(now=NOW)["cash"], "10100.00")
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_tiny_price_and_zero_rounded_gross_are_rejected(self):
        for updates in ({"bid": "0.000000001", "ask": "0.000000002", "stop": "0.0000000001", "target": "1"},
                        {"quantity": "0.000001", "bid": "0.01", "ask": "0.01", "stop": "0.009", "target": "1"}):
            with self.assertRaises(TradingError):
                self.engine.propose(order(**updates), now=NOW)
        with self.assertRaises(TradingError):
            PaperEngine(Path(self.temp.name) / "zero.sqlite", initial_cash="0.001")

    def test_tampered_proposal_fingerprint_is_rejected(self):
        p = self.engine.propose(order(), now=NOW)
        with sqlite3.connect(self.path) as db:
            stored = json.loads(db.execute("SELECT payload FROM paper_proposals WHERE id=?", (p["id"],)).fetchone()[0])
            stored["name"] = "changed"
            db.execute("UPDATE paper_proposals SET payload=? WHERE id=?", (json.dumps(stored), p["id"]))
        with self.assertRaises(TradingError):
            self.engine.fill(p["id"], now=NOW)
        self.assertEqual(self.engine.snapshot(now=NOW)["cash"], "10000.00")

    def test_trade_risk_guard_matrix_leaves_no_ledger_mutation(self):
        invalid = [{"isin": "DE0007164601"}, {"side": "short"}, {"quantity": "0"},
                   {"quantity": "-1"}, {"quantity": "0.0000001"}, {"currency": "USD"},
                   {"bid": "101", "ask": "100"}, {"ask": "120"}, {"venue": "LSX"},
                   {"stop": "101"}, {"target": "99"}, {"stop": "0"}, {"quantity": "1000"},
                   {"mode": "live"}, {"paper": False}, {"quote_at": None},
                   {"quote_at": "2026-12-07T09:57:59+01:00"},
                   {"quote_at": "2026-12-07T10:00:06+01:00"},
                   {"side": "sell"}]
        for bad in invalid:
            with self.assertRaises(TradingError, msg=str(bad)):
                self.engine.propose(order(**bad), now=NOW)
        self.assertEqual(self.engine.snapshot(now=NOW)["cash"], "10000.00")
        self.assertEqual(self.engine.proposals(), [])

    def test_fills_recheck_stale_quote_cash_and_risk(self):
        p = self.engine.propose(order(), now=NOW)
        with self.assertRaises(TradingError):
            self.engine.fill(p["id"], now="2026-12-07T10:02:01+01:00")
        self.engine.cash_flow("-9900", now=NOW)
        with self.assertRaises(TradingError):
            self.engine.fill(p["id"], now=NOW)
        self.assertEqual(self.engine.snapshot(now=NOW)["cash"], "100.00")
        self.assertEqual(self.engine.snapshot(now=NOW)["positions"], [])
        self.assertEqual(self.engine.proposals()[0]["status"], "proposed")

    def test_parallel_same_proposal_executes_exactly_once(self):
        p = self.engine.propose(order(), now=NOW)
        def fill():
            try:
                return self.engine.fill(p["id"], now=NOW)["mode"]
            except TradingError:
                return "rejected"
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: fill(), range(4)))
        self.assertEqual(results.count("paper"), 1)
        self.assertEqual(results.count("rejected"), 3)
        self.assertEqual(len(self.engine.snapshot(now=NOW)["trades"]), 1)

    def test_slippage_cash_and_risk_include_two_fees(self):
        engine = PaperEngine(Path(self.temp.name) / "slip.sqlite3", slippage_bps="10")
        p = engine.propose(order(), now=NOW)
        self.assertEqual(p["price"], "100.2001")
        self.assertEqual(p["gross"], "200.40")
        self.assertEqual(p["cash_change"], "-201.40")
        self.assertEqual(p["planned_loss"], "6.60")
        self.assertEqual(p["spread_cost"], "0.10")

    def test_snapshot_invalid_quotes_explicitly_mark_fallback(self):
        p = self.engine.propose(order(), now=NOW)
        self.engine.fill(p["id"], now=NOW)
        quote = {"bid": "100", "ask": "101", "currency": "USD", "quote_at": NOW}
        s = self.engine.snapshot({ISIN: quote}, now=NOW)
        self.assertIn("Ersatzbewertung", s["positions"][0]["valuation_note"])
        self.assertEqual(s["positions"][0]["value"], "200.20")


class Simulations(unittest.TestCase):
    def test_determinism_and_costs(self):
        payload = {"returns": [0, 0], "bid": "100", "ask": "100.1", "quantity": "2", "paths": 100, "steps": 3}
        a = simulate(payload)
        self.assertEqual(a, simulate(payload))
        self.assertEqual(a["median"], "-2.20")
        self.assertEqual(a["p05"], "-2.20")
        self.assertEqual(a["profit_probability_pct"], "0")
        self.assertIn("keine Prognose", a["note"])

    def test_quantiles_are_ordered_and_seed_changes_results(self):
        p = {"returns": [.01, -.02, .03, .005], "bid": "100", "ask": "100.1", "seed": 19, "paths": 100}
        a = simulate(p)
        self.assertLessEqual(Decimal(a["p05"]), Decimal(a["median"]))
        self.assertLessEqual(Decimal(a["median"]), Decimal(a["p95"]))
        self.assertNotEqual(a["median"], simulate(dict(p, seed=20))["median"])

    def test_extreme_simulation_result_is_rejected_without_expanding_output(self):
        with self.assertRaises(TradingError):
            simulate({"returns": [10, 10], "steps": 252, "paths": 10, "bid": "100", "ask": "100.1"})

    def test_invalid_simulations_are_bounded(self):
        p = {"returns": [.01, -.02], "bid": "100", "ask": "100.1"}
        for bad in ({"returns": []}, {"returns": [-1, 0]}, {"paths": 10000000},
                    {"steps": 999999}, {"bid": "101"}, {"fee": "-1"},
                    {"slippage_bps": "NaN"}, {"currency": "USD"}, {"paths": 100.5}, {"seed": True}):
            with self.assertRaises(TradingError):
                simulate(dict(p, **bad))


if __name__ == "__main__":
    unittest.main()
