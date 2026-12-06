"""HTTP and upstream-bridge integration tests, isolated from user databases."""
import http.client
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from daytrader.analysis import analyze
from daytrader.server import create_server


class Analysis(unittest.TestCase):
    def test_original_orb_entry_and_exit(self):
        result = analyze({})
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["entry"]["status"], "triggered")
        self.assertEqual(result["plan"]["entry"], 364.18)
        self.assertEqual(result["plan"]["stop"], 358.32)
        self.assertEqual(result["plan"]["target"], 370.04)
        self.assertEqual(result["simulation"]["mc"]["pool_sessions"], 59)

    def test_unfinished_bar_never_triggers(self):
        result = analyze({"at": "10:12"})
        self.assertEqual(result["entry"]["status"], "waiting")
        self.assertIsNone(result["plan"])

    def test_inputs_do_not_select_files_or_commands(self):
        for payload in ({"at": "../../LICENSE"}, {"setup": "bad"}, {"stop_rule": "bad"},
                        {"target_r": "nan"}, {"setup": "level", "level": "NaN"}):
            with self.assertRaises(ValueError):
                analyze(payload)


class HttpApplication(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = create_server(self.tmp.name, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        _, doc, _ = self.request("GET", "/api/dashboard")
        self.token = doc["csrf_token"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def request(self, method, path, payload=None, headers=None, raw=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        request_headers = {"Content-Type": "application/json"}
        if hasattr(self, "token"):
            request_headers["X-CSRF-Token"] = self.token
        request_headers.update(headers or {})
        body = raw if raw is not None else json.dumps(payload) if payload is not None else None
        client.request(method, path, body=body, headers=request_headers)
        response = client.getresponse()
        status, response_headers, data = response.status, dict(response.getheaders()), response.read()
        client.close()
        content = json.loads(data) if "application/json" in response_headers.get("Content-Type", "") else data
        return status, content, response_headers

    def test_separate_empty_accounts_and_static_headers(self):
        status, doc, _ = self.request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(doc["paper"]["cash"], "10000.00")
        self.assertEqual(len(doc["skills"]), 11)
        self.assertEqual(doc["depot"]["positions"], [])
        status, _, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_no_files_credentials_or_broker_endpoints(self):
        for path in ("/LICENSE", "/../LICENSE", "/.local-data/paper.sqlite3", "/api/order", "/api/login"):
            self.assertEqual(self.request("GET", path)[0], 404)
        self.assertEqual(self.request("POST", "/api/order", {})[0], 404)

    def test_csrf_origin_host_and_json_checks(self):
        self.assertEqual(self.request("POST", "/api/simulate", {}, {"X-CSRF-Token": "bad"})[0], 403)
        self.assertEqual(self.request("POST", "/api/simulate", {}, {"Origin": "https://evil.test"})[0], 403)
        self.assertEqual(self.request("GET", "/api/dashboard", headers={"Host": "evil.test"})[0], 403)
        self.assertEqual(self.request("POST", "/api/simulate", raw="{")[0], 400)
        self.assertEqual(self.request("POST", "/api/simulate", raw="[]")[0], 400)
        self.assertEqual(self.request("POST", "/api/simulate", raw='{"fee":NaN}')[0], 400)
        self.assertEqual(self.request("POST", "/api/simulate", {}, {"Content-Type": "text/plain"})[0], 415)

    def test_simulation_and_export(self):
        status, result, _ = self.request("POST", "/api/simulate", {
            "returns": ["-0.01", "0.01"], "bid": "100", "ask": "100.10",
            "quantity": "2", "paths": 100, "steps": 5, "seed": 19})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["seed"], 19)
        status, export, headers = self.request("GET", "/api/export")
        self.assertEqual(status, 200)
        self.assertNotIn("csrf_token", export)
        self.assertIn("attachment", headers["Content-Disposition"])

    def test_proposal_exactly_once_and_separate_depot(self):
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        payload = {"isin": "DE0007164600", "name": "SAP", "side": "buy", "quantity": "2",
                   "bid": "100", "ask": "100.10", "quote_at": now.isoformat(),
                   "venue": "XETRA", "currency": "EUR", "stop": "98", "target": "105"}
        with patch("daytrader.engine.instant", wraps=__import__("daytrader.engine", fromlist=["instant"]).instant) as clock:
            original = clock._mock_wraps
            clock.side_effect = lambda value=None: now if value is None else original(value)
            status, proposal, _ = self.request("POST", "/api/proposals", payload)
            self.assertEqual(status, 200, proposal)
            status, fill, _ = self.request("POST", "/api/paper/fill", {"proposal_id": proposal["id"]})
            self.assertEqual(status, 200, fill)
            self.assertEqual(fill["snapshot"]["cash"], "9798.80")
            self.assertEqual(self.request("POST", "/api/paper/fill", {"proposal_id": proposal["id"]})[0], 400)
        _, doc, _ = self.request("GET", "/api/dashboard")
        self.assertEqual(doc["depot"]["positions"], [])

    def test_import_preview_commit_dedup_does_not_touch_paper(self):
        content = 'id,date,type,cash,currency\ndep-1,2026-12-01T10:00:00Z,deposit,1000.00,EUR\n'
        status, preview, _ = self.request("POST", "/api/import/preview", {"filename": "test.csv", "content": content})
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview["can_commit"], preview)
        status, result, _ = self.request("POST", "/api/import/commit", {"token": preview["token"]})
        self.assertEqual(status, 200, result)
        _, doc, _ = self.request("GET", "/api/dashboard")
        self.assertEqual(doc["depot"]["cash"], "1000.00")
        self.assertEqual(doc["paper"]["cash"], "10000.00")
        _, second, _ = self.request("POST", "/api/import/preview", {"filename": "test.csv", "content": content})
        self.assertTrue(second["duplicates"])


if __name__ == "__main__":
    unittest.main()
