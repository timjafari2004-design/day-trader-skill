"""Fast offline checks for durable operational controls and AI money limits."""
import concurrent.futures
from datetime import datetime, timezone
from decimal import Decimal
import tempfile
import unittest
from unittest.mock import patch

from daytrader.operations import OpsStore


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ops = OpsStore(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_settings_merge_strict_validation_and_restart(self):
        result = self.ops.update_settings({"risk": {"max_loss_eur": "12.50"}, "poll_seconds": 600})
        self.assertEqual(result["risk"]["max_loss_eur"], "12.50")
        self.assertEqual(result["risk"]["max_position_eur"], "500.00")
        self.assertEqual(OpsStore(self.temp.name).settings(), result)
        for bad in ({"api_key": "secret"}, {"watchlist": ["https://example.com"]},
                    {"watchlist": ["A..B"]}, {"watchlist": ["A"] * 11},
                    {"ai_model": "sk-secret"}, {"poll_seconds": True}, {"poll_seconds": 0},
                    {"ai_enabled": "true"}, {"fx_eur_per_usd": "NaN"},
                    {"ai_input_usd_per_million": "0"}, {"risk": {"fee": "-0.01"}},
                    {"risk": {"fee": "0.001"}}, {"risk": {"max_loss_eur": "0"}},
                    {"risk": {"max_quote_age_seconds": 0}}, {"risk": {"unknown": 1}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.ops.update_settings(bad)
            self.assertEqual(self.ops.settings(), result)

    def test_kill_status_and_suggestions_persist_without_placing_orders(self):
        self.ops.emergency_stop(True, "Pause")
        self.ops.set_status("monitor", {"state": "healthy", "errors": []})
        self.ops.add_suggestion({"symbol": "SAP.DE", "action": "review", "dedupe_key": "a" * 64})
        duplicate = self.ops.add_suggestion({"symbol": "SAP.DE", "dedupe_key": "a" * 64})
        self.assertTrue(duplicate["deduplicated"])
        snapshot = OpsStore(self.temp.name).snapshot()
        self.assertTrue(snapshot["emergency_stop"]["enabled"])
        self.assertEqual(snapshot["emergency_stop"]["reason"], "Pause")
        self.assertEqual(snapshot["status"]["monitor"]["state"], "healthy")
        self.assertEqual(len(snapshot["suggestions"]), 1)
        self.assertEqual(snapshot["suggestions"][0]["payload"]["action"], "review")
        self.ops.emergency_stop(False, "Weiter")
        self.assertFalse(self.ops.snapshot()["emergency_stop"]["enabled"])

    def test_suggestions_and_payloads_are_bounded(self):
        for i in range(103):
            self.ops.add_suggestion({"symbol": "SAP.DE", "index": i})
        values = self.ops.snapshot()["suggestions"]
        self.assertEqual(len(values), 100)
        self.assertEqual(values[0]["payload"]["index"], 102)
        self.assertEqual(values[-1]["payload"]["index"], 3)
        for operation in (lambda: self.ops.set_status("monitor", {"huge": "x" * 20000}),
                          lambda: self.ops.add_suggestion({"bad": float("nan")}),
                          lambda: self.ops.emergency_stop("yes"),
                          lambda: self.ops.set_status("../secret", {})):
            with self.assertRaises(ValueError):
                operation()

    def test_ai_off_kill_and_call_limits(self):
        with self.assertRaises(ValueError):
            self.ops.reserve_ai_call("0.01")
        self.ops.update_settings({"ai_enabled": True, "ai_max_calls_day": 1})
        self.ops.emergency_stop(True)
        with self.assertRaises(ValueError):
            self.ops.reserve_ai_call("0.01")
        self.ops.emergency_stop(False)
        r = self.ops.reserve_ai_call("0.01")
        self.ops.finish_ai_call(r["id"], "0.00000400", input_tokens=10, output_tokens=0)
        with self.assertRaises(ValueError):
            self.ops.reserve_ai_call("0.01")
        usage = self.ops.usage_today()
        self.assertEqual(usage["calls"], 1)
        self.assertEqual(usage["amount_usd"], "0.00000400")
        self.assertEqual(usage["reserved_usd"], "0.00000000")

    def test_concurrent_budget_reservations_never_overspend(self):
        self.ops.update_settings({"ai_enabled": True, "ai_daily_budget_usd": "0.05", "ai_max_calls_day": 100})
        def reserve(_):
            try:
                return OpsStore(self.temp.name).reserve_ai_call("0.02")["id"]
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(reserve, range(6)))
        self.assertEqual(sum(value is not None for value in results), 2)
        usage = self.ops.usage_today()
        self.assertEqual(usage["committed_usd"], "0.04000000")
        self.assertEqual(usage["remaining_budget_usd"], "0.01000000")
        self.assertEqual(OpsStore(self.temp.name).usage_today(), usage)

    def test_deduplication_and_unknown_failed_costs_persist(self):
        self.ops.update_settings({"ai_enabled": True})
        reservation = self.ops.reserve_ai_call("0.02", cache_key="f" * 64)
        with self.assertRaises(ValueError):
            OpsStore(self.temp.name).reserve_ai_call("0.02", cache_key="f" * 64)
        self.ops.finish_ai_call(reservation["id"], "0.02", note="Kosten unklar; konservative Obergrenze", success=False)
        with self.assertRaises(ValueError):
            self.ops.finish_ai_call(reservation["id"], "0.02")
        with self.assertRaises(ValueError):
            self.ops.reserve_ai_call("0.02", cache_key="f" * 64)
        self.assertEqual(self.ops.usage_today()["calls"], 1)
        self.assertEqual(self.ops.usage_today()["committed_usd"], "0.02000000")

    def test_actual_cost_above_estimate_is_recorded_and_blocks_further_calls(self):
        self.ops.update_settings({"ai_enabled": True})
        r = self.ops.reserve_ai_call("0.01")
        self.ops.finish_ai_call(r["id"], "0.06")
        self.assertEqual(self.ops.usage_today()["amount_usd"], "0.06000000")
        self.assertEqual(self.ops.usage_today()["remaining_budget_usd"], "0.00000000")
        with self.assertRaises(ValueError):
            self.ops.reserve_ai_call("0.000001")

    def test_calls_crossing_midnight_stay_allocated_to_reservation_day(self):
        self.ops.update_settings({"ai_enabled": True})
        start = datetime(2026, 12, 7, 23, 59, tzinfo=timezone.utc)
        end = datetime(2026, 12, 8, 0, 1, tzinfo=timezone.utc)
        with patch("daytrader.operations._now", return_value=start):
            reservation = self.ops.reserve_ai_call("0.02")
        with patch("daytrader.operations._now", return_value=end):
            self.ops.finish_ai_call(reservation["id"], "0.01")
            self.assertEqual(self.ops.usage_today()["calls"], 0)
            self.assertEqual(self.ops.usage_today()["amount_usd"], "0.00000000")
        with patch("daytrader.operations._now", return_value=start):
            self.assertEqual(self.ops.usage_today()["calls"], 1)
            self.assertEqual(self.ops.usage_today()["amount_usd"], "0.01000000")
            self.assertEqual(self.ops.usage_today()["reserved_usd"], "0.00000000")

    def test_monthly_costs_include_fixed_api_and_bound_reservations_when_disabled(self):
        self.ops.update_settings({"ai_enabled": True, "fx_eur_per_usd": "1.00"})
        self.ops.reserve_ai_call("0.02")
        self.ops.record_cost("market_data", "1.50")
        costs = self.ops.snapshot()["costs"]
        self.assertEqual(costs["fixed_monthly_eur"], "6.00")
        self.assertEqual(costs["current_month_total_eur"], "7.50")
        self.assertEqual(costs["ai_month_reserved_usd"], "0.02000000")
        self.assertEqual(costs["maximum_monthly_eur"], "9.05")
        self.ops.update_settings({"ai_enabled": False})
        self.assertEqual(self.ops.snapshot()["costs"]["maximum_monthly_eur"], "7.52")
        for value in ("-1", "NaN", "1e-1000000000"):
            with self.assertRaises(ValueError):
                self.ops.record_cost("openai", value)


if __name__ == "__main__":
    unittest.main()
