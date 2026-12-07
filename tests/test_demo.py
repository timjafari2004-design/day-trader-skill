"""Persistent fictional scenario: no real clock/market or depot dependency."""
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daytrader.demo import DemoService, INSTRUMENT, START
from daytrader.engine import PaperEngine, TradingError, trading_status, valid_isin


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.demo = DemoService(self.directory)

    def tearDown(self):
        self.temp.cleanup()

    def buy(self, **kwargs):
        return self.demo.propose(dict(side="buy", quantity="10", stop="24", target="28", reason="Testentscheidung", **kwargs))

    def test_only_fictional_data_and_500_initial_eur(self):
        with patch("socket.socket", side_effect=AssertionError("No network allowed")):
            snap = self.demo.snapshot()
            self.assertEqual(snap["cash"], "500.00")
            self.assertEqual(snap["initial_cash"], "500.00")
            self.assertTrue(snap["fictional"])
            self.assertTrue(snap["demo"])
            self.assertEqual(snap["currency"], "EUR")
            self.assertEqual(snap["clock"], START)
            self.assertEqual(snap["quote"]["bid"], "24.95")
            self.assertEqual(snap["quote"]["ask"], "25.05")
            self.assertTrue(INSTRUMENT["isin"].startswith("ZZ"))
            self.assertTrue(valid_isin(INSTRUMENT["isin"]))
            self.assertEqual(snap["quote"]["venue"], "DEMO")
            self.assertEqual(snap["positions"], [])

    def test_proposals_dont_book_cash_and_fills_are_explicit(self):
        p = self.buy()
        self.assertEqual(self.demo.snapshot()["cash"], "500.00")
        self.assertEqual(p["reason"], "Testentscheidung")
        fill = self.demo.fill(p["id"])
        self.assertEqual(fill["snapshot"]["cash"], "248.50")
        self.assertEqual(fill["snapshot"]["equity"], "498.00")
        self.assertEqual(fill["snapshot"]["performance"]["total_pnl"], "-2.00")
        self.assertEqual(fill["snapshot"]["positions"][0]["isin"], INSTRUMENT["isin"])
        self.assertEqual(len(fill["snapshot"]["decisions"]), 2)

    def test_buy_advance_sell_books_profit_after_both_fees(self):
        self.demo.fill(self.buy()["id"])
        self.demo.step()
        p = self.demo.propose({"side": "sell", "quantity": "10", "reason": "Gewinn manuell realisiert"})
        result = self.demo.fill(p["id"])
        snap = result["snapshot"]
        self.assertEqual(snap["cash"], "505.00")
        self.assertEqual(snap["positions"], [])
        self.assertEqual(snap["performance"]["realized_pnl"], "5.00")
        self.assertEqual(snap["performance"]["total_pnl"], "5.00")
        self.assertEqual(snap["performance"]["fees"], "2.00")
        self.assertEqual(snap["performance"]["return_on_contributions_pct"], "1")
        self.assertEqual(result["realized_pnl"], "5.00")

    def test_loss_persists_across_restart(self):
        self.demo.fill(self.buy()["id"])
        for _ in range(4):
            self.demo.step()
        p = self.demo.propose({"side": "sell", "quantity": "10"})
        self.demo.fill(p["id"])
        snap = self.demo.snapshot()
        self.assertEqual(snap["cash"], "494.00")
        self.assertEqual(snap["performance"]["realized_pnl"], "-6.00")
        restarted = DemoService(self.directory).snapshot()
        self.assertEqual(restarted["cash"], snap["cash"])
        self.assertEqual(restarted["performance"], snap["performance"])
        self.assertEqual(restarted["decisions"], snap["decisions"])
        self.assertEqual(restarted["scenario_step"], 4)
        self.assertEqual(restarted["trades"], snap["trades"])

    def test_browser_cannot_supply_real_instruments_or_quotes_or_clock(self):
        for extra in ({"isin": "US0378331005"}, {"name": "Apple"}, {"currency": "USD"},
                      {"bid": "1"}, {"ask": "1"}, {"quote_at": START}, {"venue": "XETRA"},
                      {"now": START}, {"mode": "live"}, {"paper": False}):
            p = {"side": "buy", "quantity": "1", "stop": "24", "target": "28"}
            p.update(extra)
            with self.assertRaises(TradingError, msg=str(extra)):
                self.demo.propose(p)
        self.assertEqual(self.demo.snapshot()["cash"], "500.00")
        self.assertEqual(self.demo.snapshot()["decisions"], [])

    def test_cash_stop_and_short_checks_remain_active(self):
        for p in ({"side": "buy", "quantity": "100", "stop": "24", "target": "28"},
                  {"side": "buy", "quantity": "1"},
                  {"side": "buy", "quantity": "1", "stop": "26", "target": "28"},
                  {"side": "sell", "quantity": "1"},
                  {"side": "short", "quantity": "1"}):
            with self.assertRaises(TradingError):
                self.demo.propose(p)
        self.assertEqual(self.demo.snapshot()["positions"], [])

    def test_proposal_expires_after_synthetic_market_changes(self):
        proposal = self.buy()
        self.demo.step()
        self.assertEqual(self.demo.snapshot()["proposals"][0]["status"], "expired")
        with self.assertRaises(TradingError):
            self.demo.fill(proposal["id"])
        self.assertEqual(self.demo.snapshot()["cash"], "500.00")

    def test_decline_is_persistent_and_prevents_fill(self):
        proposal = self.buy()
        snap = self.demo.decline(proposal["id"], "Zu viel Risiko")
        self.assertEqual(snap["proposals"][0]["status"], "declined")
        self.assertEqual(snap["decisions"][0]["kind"], "decline")
        self.assertEqual(snap["decisions"][0]["payload"]["reason"], "Zu viel Risiko")
        with self.assertRaises(TradingError):
            self.demo.fill(proposal["id"])
        with self.assertRaises(TradingError):
            self.demo.decline(proposal["id"])
        self.assertEqual(DemoService(self.directory).snapshot()["cash"], "500.00")

    def test_duplicate_and_parallel_fills_do_not_double_charge(self):
        p = self.buy()
        def fill():
            try:
                return self.demo.fill(p["id"])["mode"]
            except TradingError:
                return "rejected"
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(lambda _: fill(), range(4)))
        self.assertEqual(values.count("paper"), 1)
        snap = self.demo.snapshot()
        self.assertEqual(snap["cash"], "248.50")
        self.assertEqual(sum(event["kind"] == "fill" for event in snap["decisions"]), 1)

    def test_recorded_skill_decision_is_persistent_and_bounded(self):
        event = self.demo.record_decision("trader-scanner", {"action": "wait", "note": "Fiktiver Test"})
        snap = DemoService(self.directory).snapshot()
        self.assertEqual(snap["decisions"][0]["id"], event["id"])
        self.assertEqual(snap["decisions"][0]["payload"]["action"], "wait")
        for kind, payload in (("", {}), ("x" * 81, {}), ("x", []), ("x", {"value": float("nan")}),
                              ("x", {"value": "x" * 500001})):
            with self.assertRaises(TradingError):
                self.demo.record_decision(kind, payload)

    def test_calendar_rolls_forward_without_turning_off_session_checks(self):
        # Friday near close -> following Monday morning.
        with sqlite3.connect(self.demo.path) as db:
            db.execute("UPDATE demo_meta SET clock='2026-12-11T16:29:00+00:00' WHERE id=1")
        snap = self.demo.step()
        self.assertEqual(snap["clock"], "2026-12-14T08:00:00+00:00")
        self.assertTrue(snap["market"]["open"])
        self.assertTrue(trading_status(snap["clock"], self.demo.calendar, "DEMO")["open"])
        # Real account's Sunday check is unchanged.
        real = PaperEngine(self.directory / "real-check.sqlite3")
        quote = self.demo.quote()
        quote.update(venue="XETRA", side="buy", quantity="1", stop="24", target="28")
        with self.assertRaises(TradingError):
            real.propose(quote, now="2026-12-06T10:00:00Z")

    def test_invalid_existing_start_capital_is_refused(self):
        other = self.directory / "wrong"
        PaperEngine(other / "demo-paper.sqlite3", initial_cash="10000")
        with self.assertRaises(TradingError):
            DemoService(other)

    def test_missing_log_after_interruption_is_reconciled_from_ledger(self):
        p = self.buy()
        self.demo.fill(p["id"])
        with sqlite3.connect(self.demo.path) as db:
            db.execute("DELETE FROM demo_decisions")
        snap = DemoService(self.directory).snapshot()
        self.assertEqual({d["kind"] for d in snap["decisions"]}, {"proposal", "fill"})
        self.assertEqual(snap["cash"], "248.50")

    def test_dashboard_summarizes_large_results_without_changing_stored_export(self):
        payload = {"skill": "trader-timemachine", "result": {
            "skill": "trader-timemachine", "summary": "1000 fiktive Pfade berechnet",
            "currency": "USD", "data": {"large": "x" * 100000},
            "parameters": {"paths": 1000}}}
        event = self.demo.record_decision("skill", payload)
        snapshot = self.demo.snapshot()
        view = snapshot["decisions"][0]
        self.assertEqual(view["payload"]["skill"], "trader-timemachine")
        self.assertEqual(view["payload"]["result"]["summary"], payload["result"]["summary"])
        self.assertEqual(view["summary"], payload["result"]["summary"])
        self.assertNotIn("data", view["payload"]["result"])
        self.assertNotIn("parameters", view["payload"]["result"])
        self.assertTrue(view["details_in_export"])
        self.assertTrue(snapshot["decisions_summary"])
        self.assertLess(len(json.dumps(view)), 2000)
        full = self.demo.export_decisions()
        self.assertEqual(full[0]["id"], event["id"])
        self.assertEqual(full[0]["payload"], payload)
        self.assertEqual(self.demo.snapshot(include_decision_payloads=True)["decisions"][0]["payload"], payload)
        # Re-opening or repeated summaries do not replace the full stored data.
        self.assertEqual(DemoService(self.directory).export_decisions()[0]["payload"], payload)

    def test_dashboard_limits_history_but_export_keeps_every_event(self):
        for index in range(205):
            self.demo.record_decision("test", {"message": str(index)})
        snapshot = self.demo.snapshot()
        self.assertEqual(snapshot["decisions_total"], 205)
        self.assertEqual(snapshot["decisions_limit"], 200)
        self.assertEqual(len(snapshot["decisions"]), 200)
        self.assertEqual(snapshot["decisions"][0]["payload"]["message"], "204")
        self.assertEqual(snapshot["decisions"][-1]["payload"]["message"], "5")
        exported = self.demo.export_decisions()
        self.assertEqual(len(exported), 205)
        self.assertEqual(exported[0]["payload"]["message"], "0")
        self.assertEqual(exported[-1]["payload"]["message"], "204")

    def test_unknown_ids_and_invalid_reason_are_rejected(self):
        for method in (self.demo.fill, self.demo.decline):
            with self.assertRaises(TradingError):
                method("not-found")
        for reason in (1, {}, "x" * 2001):
            with self.assertRaises(TradingError):
                self.demo.propose({"side": "buy", "quantity": "1", "stop": "24", "target": "28", "reason": reason})


if __name__ == "__main__":
    unittest.main()
