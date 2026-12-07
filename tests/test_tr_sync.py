import contextlib
import io
import json
import os
import ssl
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from daytrader.tr_sync import (ENDPOINT, SyncError, _ReadChannel, _connect,
                               collect_snapshot, main, session_cookie, sync_once)


PORTFOLIO = {"categories": [{"positions": [{"isin": "US0378331005", "netSize": "2",
                                           "averageBuyIn": "100.50", "name": "Fixture"}]}]}
CASH = [{"currencyId": "EUR", "amount": "300.00"}]


class Socket:
    def __init__(self, frames=None):
        self.sent = []
        self.frames = iter(frames if frames is not None else ["connected", "1 A " + json.dumps(PORTFOLIO), "2 A " + json.dumps(CASH)])
        self.options = None
        self.closed = False

    def __call__(self, **kwargs):
        self.options = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def send(self, frame):
        self.sent.append(frame)

    def recv(self, timeout):
        return next(self.frames)


class ReadOnlySyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.secret = self.directory / "session.json"
        self.cookie = {"name": "tr_session", "value": "fixture-session-token", "domain": ".traderepublic.com",
                       "path": "/", "secure": True, "expires": 100000}
        self.write_secret({"cookies": [self.cookie, {"name": "tr_refresh", "value": "never-forward-refresh"}]})

    def write_secret(self, raw):
        self.secret.write_text(json.dumps(raw))
        self.secret.chmod(0o600)

    def collect(self, socket=None):
        return collect_snapshot(self.secret, "fixture-account", confirm_eur=True, connect_fn=socket or Socket(), now=1000)

    def test_only_two_exact_read_subscriptions_and_no_auth_refresh(self):
        socket = Socket()
        result = self.collect(socket)
        messages = [json.loads(frame.split(" ", 2)[2]) for frame in socket.sent if frame.startswith("sub ")]
        self.assertEqual([{"type": "compactPortfolioByType", "secAccNo": "fixture-account"}, {"type": "cash"}], messages)
        self.assertTrue(socket.sent[0].startswith("connect 31 "))
        self.assertEqual(["unsub 1", "unsub 2"], [x for x in socket.sent if x.startswith("unsub")])
        self.assertTrue(socket.closed)
        self.assertEqual("300.00", result["cash"])
        self.assertEqual("201.00", result["positions"][0]["cost_basis"])
        self.assertIsNone(result["equity"])
        self.assertIsNone(result["positions"][0]["price"])
        self.assertNotIn("fixture-account", json.dumps(result))
        self.assertNotIn("fixture-session-token", json.dumps(result))

    def test_tls_checks_fixed_origin_honors_proxy_configuration_and_only_session_cookie(self):
        socket = Socket()
        self.collect(socket)
        options = socket.options
        self.assertEqual(ssl.CERT_REQUIRED, options["ssl"].verify_mode)
        self.assertTrue(options["ssl"].check_hostname)
        self.assertNotIn("proxy", options)  # websockets keeps the configured environment proxy.
        self.assertEqual("https://app.traderepublic.com", options["origin"])
        self.assertEqual({"Cookie": "tr_session=fixture-session-token"}, options["additional_headers"])
        self.assertLessEqual(options["max_size"], 1024 * 1024)

    def test_optional_network_library_is_pinned_and_endpoint_cannot_be_overridden(self):
        calls = []
        client = types.ModuleType("websockets.sync.client")
        client.connect = lambda endpoint, **kwargs: calls.append((endpoint, kwargs))
        with patch("importlib.metadata.version", return_value="15.0.1"), patch.dict("sys.modules", {"websockets.sync.client": client}):
            _connect()
        self.assertEqual([(ENDPOINT, {})], calls)
        with patch("importlib.metadata.version", return_value="999.0"):
            with self.assertRaises(SyncError):
                _connect()

    def test_write_and_unknown_payloads_fail_before_socket_send(self):
        socket = Socket()
        channel = _ReadChannel(socket, "fixture-account")
        for payload in ({"type": "simpleCreateOrder"}, {"type": "cancelOrder"}, {"type": "cancelSavingsPlan"},
                        {"type": "cash", "other": "unexpected"}, {"type": "compactPortfolioByType", "secAccNo": "other"},
                        {"method": "POST", "path": "/payout"}):
            with self.assertRaises(SyncError):
                channel.fetch(payload)
        self.assertEqual([], socket.sent)

    def test_secret_file_rejects_world_readable_and_symlink(self):
        self.secret.chmod(0o644)
        with self.assertRaises(SyncError):
            session_cookie(self.secret, now=1000)
        self.secret.chmod(0o600)
        link = self.directory / "link.json"
        link.symlink_to(self.secret)
        with self.assertRaises(SyncError):
            session_cookie(link, now=1000)

    def test_secret_files_are_bounded_and_must_be_regular(self):
        self.secret.write_bytes(b"x" * 65537)
        with self.assertRaises(SyncError):
            session_cookie(self.secret)
        with self.assertRaises(SyncError):
            session_cookie(self.directory)
        if hasattr(os, "mkfifo"):
            fifo = self.directory / "secret-fifo"
            os.mkfifo(fifo, 0o600)
            with self.assertRaises(SyncError):
                session_cookie(fifo)

    def test_invalid_expired_and_injectable_cookie_fail_closed(self):
        changes = [{"expires": 999}, {"expires": float("nan")}, {"expires": True}, {"secure": False},
                   {"domain": "eviltraderepublic.com"}, {"domain": ".traderepublic.com.attacker.invalid"},
                   {"path": "/other"}, {"value": "bad\r\nHeader: injected"}, {"value": ""}]
        for change in changes:
            with self.subTest(change=list(change)):
                self.write_secret({"cookies": [dict(self.cookie, **change)]})
                socket = Socket()
                with self.assertRaises(SyncError):
                    self.collect(socket)
                self.assertIsNone(socket.options)
        for raw in ({}, {"cookies": []}, {"cookies": [self.cookie, self.cookie]}):
            self.write_secret(raw)
            with self.assertRaises(SyncError):
                session_cookie(self.secret, now=1000)

    def test_no_account_or_eur_assumption_prevents_connection(self):
        for account, euro in (("fixture-account", False), ("", True), ("bad\naccount", True), (None, True)):
            socket = Socket()
            with self.assertRaises(SyncError):
                collect_snapshot(self.secret, account, confirm_eur=euro, connect_fn=socket, now=1000)
            self.assertIsNone(socket.options)

    def test_upstream_errors_and_delta_frames_never_leak_response(self):
        for frames in (["rejected-secret"], ["connected", "1 E secret-account-secret-cookie"],
                       ["connected", "1 D +partial"], ["connected", b"binary"], ["connected", "1 A malformed-secret"]):
            with self.assertRaises(SyncError) as caught:
                self.collect(Socket(frames))
            self.assertNotIn("secret-account", str(caught.exception))
            self.assertNotIn("secret-cookie", str(caught.exception))
            self.assertNotIn("malformed-secret", str(caught.exception))

    def test_library_exception_is_sanitized(self):
        def broken(**kwargs):
            raise RuntimeError("Cookie: confidential-token Account: secret-account")
        with self.assertRaises(SyncError) as caught:
            self.collect(broken)
        self.assertNotIn("confidential-token", str(caught.exception))
        self.assertNotIn("secret-account", str(caught.exception))

    def test_unknown_schema_or_non_eur_does_not_replace_prior_snapshot(self):
        output = self.directory / "tr-readonly.json"
        output.write_text("previous successful snapshot")
        for portfolio, cash in (({}, CASH), (PORTFOLIO, [{"currencyId": "USD", "amount": "300"}]),
                                ({"categories": [{"positions": [{"isin": "US0378331005", "netSize": "1"}]}]}, CASH)):
            socket = Socket(["connected", "1 A " + json.dumps(portfolio), "2 A " + json.dumps(cash)])
            with self.assertRaises(SyncError):
                sync_once(self.secret, "fixture-account", output, confirm_eur=True, connect_fn=socket, now=1000)
            self.assertEqual("previous successful snapshot", output.read_text())

    def test_success_writes_atomic_owner_only_snapshot_without_credentials(self):
        output = self.directory / "out" / "tr-readonly.json"
        result = sync_once(self.secret, "fixture-account", output, confirm_eur=True, connect_fn=Socket(), now=1000)
        self.assertEqual(0o600, output.stat().st_mode & 0o777)
        self.assertEqual(result, json.loads(output.read_text()))
        self.assertEqual([], list(output.parent.glob(".tr-sync-*")))
        self.assertNotIn("fixture-session-token", output.read_text())
        self.assertNotIn("never-forward-refresh", output.read_text())

    def test_output_cannot_overwrite_secret(self):
        before = self.secret.read_bytes()
        with self.assertRaises(SyncError):
            sync_once(self.secret, "fixture-account", self.secret, confirm_eur=True, connect_fn=Socket(), now=1000)
        self.assertEqual(before, self.secret.read_bytes())

    def test_cli_failure_preserves_snapshot_and_records_safe_status(self):
        output = self.directory / "tr-readonly.json"
        output.write_text("prior-snapshot")
        args = ["tr_sync", "--session-file", str(self.secret), "--account-number", "fixture-account",
                "--output", str(output), "--confirm-eur", "--once"]
        stdout = io.StringIO()
        with patch("sys.argv", args), patch("daytrader.tr_sync.sync_once", side_effect=RuntimeError("secret-do-not-log")), contextlib.redirect_stdout(stdout):
            self.assertEqual(1, main())
        self.assertEqual("prior-snapshot", output.read_text())
        status = output.with_suffix(".status.json").read_text()
        self.assertEqual("error", json.loads(status)["state"])
        self.assertNotIn("secret-do-not-log", status + stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
