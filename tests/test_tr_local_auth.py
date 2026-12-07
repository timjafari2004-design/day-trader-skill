import ast
import base64
import json
import ssl
import time
import unittest
from http.cookiejar import Cookie
from pathlib import Path

from daytrader.tr_local_auth import API_HOST, LocalAuthError, LocalSession, _NoRedirect


COOKIES = [("Set-Cookie", "tr_session=fixture-session; Domain=.traderepublic.com; Path=/; Secure; HttpOnly"),
           ("Set-Cookie", "tr_refresh=fixture-refresh; Domain=.traderepublic.com; Path=/; Secure; HttpOnly")]


class Fake:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, method, path, payload, headers):
        self.calls.append((method, path, payload, headers))
        if not self.replies:
            raise AssertionError("unexpected request")
        return self.replies.pop(0)


def reply(body=None, cookies=(), status=200):
    return status, body or {}, cookies


class LocalAuthTests(unittest.TestCase):
    def setUp(self):
        self.clock = time.time()

    def session(self, fake):
        return LocalSession(requester=fake, now=lambda: self.clock,
                            sleeper=lambda seconds: setattr(self, "clock", self.clock + seconds))

    def login_replies(self):
        return [reply({"processId": "fixture-process", "countdownInSeconds": 120}),
                reply({"status": "PENDING"}), reply({"status": "CONFIRMED"}, COOKIES)]

    def put_cookie(self, session, name="tr_session", value="fixture", domain=".traderepublic.com", secure=True, path="/", expires=None):
        session.jar.set_cookie(Cookie(0, name, value, None, False, domain, True, domain.startswith("."), path,
                                     True, secure, expires, False, None, None, {}, False))

    def test_python_39_syntax_and_no_persistence(self):
        path = Path(__file__).parents[1] / "daytrader" / "tr_local_auth.py"
        ast.parse(path.read_text(), feature_version=(3, 9))
        session = self.session(Fake([]))
        self.assertFalse(hasattr(session, "phone"))
        self.assertFalse(hasattr(session, "pin"))
        self.assertFalse(hasattr(session.jar, "save"))
        self.assertFalse(hasattr(session.jar, "filename"))

    def test_app_approval_and_own_account_discovery(self):
        fake = Fake(self.login_replies() + [reply({"securitiesAccountNumber": "fixture-account"})])
        session = self.session(fake)
        prompts = []
        self.assertTrue(session.login("0049 170 1234-5678", "fixture-password", confirm_app=prompts.append))
        self.assertEqual("fixture-account", session.account_number())
        self.assertTrue(session.authenticated)
        self.assertEqual(1, len(prompts))
        self.assertEqual("+4917012345678", fake.calls[0][2]["phoneNumber"])
        self.assertEqual("GET", fake.calls[-1][0])
        self.assertEqual("/api/v2/auth/account", fake.calls[-1][1])
        self.assertEqual(1, session.session_info()["read_success_count"])
        self.assertNotIn("fixture-password", repr(vars(session)))

    def test_authenticator_then_additional_app_approval(self):
        fake = Fake([reply({"processId": "fixture-process"}),
                     reply({"status": "PENDING", "requiredAction": "AUTHENTICATOR_VERIFICATION"}),
                     reply(), reply({"status": "PENDING"}), reply({"status": "COMPLETED"}, COOKIES)])
        session = self.session(fake)
        confirms = []
        session.login("+4917012345678", "fixture-pin", prompt_code=lambda prompt: "123456", confirm_app=confirms.append)
        posts = [(path, body) for method, path, body, headers in fake.calls if method == "POST"]
        self.assertEqual(2, len(posts))
        self.assertEqual("/api/v2/auth/web/login/processes/fixture-process/authenticator-verification", posts[1][0])
        self.assertEqual({"code": "123456"}, posts[1][1])
        self.assertEqual(1, len(confirms))

    def test_unknown_second_factor_fails_closed_without_fallback(self):
        fake = Fake([reply({"processId": "fixture-process"}),
                     reply({"status": "PENDING", "requiredAction": "UNKNOWN_FACTOR"})])
        session = self.session(fake)
        with self.assertRaises(LocalAuthError) as caught:
            session.login("+4917012345678", "fixture-pin")
        self.assertEqual("UNSUPPORTED_2FA", caught.exception.code)
        self.assertEqual(2, len(fake.calls))
        self.assertFalse(session.authenticated)
        self.assertEqual([], list(session.jar))

    def test_rejected_pin_is_not_retried_and_error_is_sanitized(self):
        fake = Fake([reply({"errors": [{"errorCode": "secret-unknown"}], "pin": "never-echo"}, COOKIES, 401)])
        session = self.session(fake)
        with self.assertRaises(LocalAuthError) as caught:
            session.login("+4917012345678", "never-echo")
        self.assertEqual("SESSION_EXPIRED", caught.exception.code)
        self.assertNotIn("never-echo", str(caught.exception))
        self.assertNotIn("secret-unknown", str(caught.exception))
        self.assertEqual(1, len(fake.calls))
        self.assertEqual([], list(session.jar))

    def test_missing_session_is_exchanged_after_confirmation(self):
        fake = Fake([reply({"processId": "fixture-process"}),
                     reply({"status": "CONFIRMED"}, COOKIES[1:]), reply({}, COOKIES[:1])])
        session = self.session(fake)
        session.login("+4917012345678", "fixture-pin")
        self.assertEqual(("GET", "/api/v1/auth/web/session"), fake.calls[-1][:2])
        self.assertEqual(1, session.session_info()["refresh_count"])

    def test_refresh_after_240_seconds_and_when_cookie_nears_expiry(self):
        fake = Fake(self.login_replies() + [reply({}, COOKIES[:1]), reply({}, COOKIES[:1])])
        session = self.session(fake)
        session.login("+4917012345678", "fixture-pin")
        session.ensure_fresh()
        self.assertEqual(3, len(fake.calls))
        self.clock += 240
        session.ensure_fresh()
        self.assertEqual("/api/v1/auth/web/session", fake.calls[-1][1])
        self.put_cookie(session, expires=self.clock + 59)
        session.ensure_fresh()
        self.assertEqual(2, session.session_info()["refresh_count"])

    def test_refresh_rejection_clears_session_and_requires_new_login(self):
        fake = Fake(self.login_replies() + [reply(status=403)])
        session = self.session(fake)
        session.login("+4917012345678", "fixture-pin")
        with self.assertRaises(LocalAuthError):
            session.ensure_fresh(force=True)
        self.assertEqual([], list(session.jar))
        self.assertFalse(session.authenticated)
        with self.assertRaises(LocalAuthError):
            session.cookie_header()

    def test_http_and_wss_cookie_scope_ignores_untrusted_insecure_expired_paths(self):
        session = self.session(Fake([]))
        self.put_cookie(session, value="valid-session")
        self.put_cookie(session, name="tr_refresh", value="valid-refresh")
        self.put_cookie(session, name="other", value="unknown-cookie")
        self.put_cookie(session, name="tr_claims", value="attacker", domain="eviltraderepublic.com")
        self.put_cookie(session, name="tr_device", value="insecure", secure=False)
        self.put_cookie(session, name="tr_external_id", value="expired", expires=self.clock - 1)
        self.put_cookie(session, name="tr_claims", value="api-path-only", path="/api")
        session.authenticated = True
        session._last_refresh = self.clock
        header = session.cookie_header()
        self.assertIn("tr_session=valid-session", header)
        self.assertIn("tr_refresh=valid-refresh", header)
        for secret in ("unknown-cookie", "attacker", "insecure", "expired", "api-path-only"):
            self.assertNotIn(secret, header)
        self.assertIn("api-path-only", ";".join(c.value for c in session._cookies("/api/v2/auth/account")))
        self.assertNotIn("api-path-only", ";".join(c.value for c in session._cookies("/apievil")))

    def test_exact_http_allowlist_and_redirect_policy(self):
        fake = Fake([])
        session = self.session(fake)
        for method, path in (("POST", "/api/v1/payout"), ("POST", "/api/v1/auth/web/login"),
                             ("GET", "https://attacker.invalid"), ("GET", "/api/v2/auth/web/login/processes/unknown"),
                             ("GET", "/api/v2/auth/account?redirect=evil")):
            with self.assertRaises(LocalAuthError) as caught:
                session._request(method, path)
            self.assertEqual("REQUEST_DENIED", caught.exception.code)
        self.assertEqual([], fake.calls)
        with self.assertRaises(LocalAuthError) as caught:
            _NoRedirect().redirect_request(None, None, 302, "", None, "https://attacker.invalid")
        self.assertEqual("REDIRECT_BLOCKED", caught.exception.code)
        context = next(h for h in session._opener.handlers if hasattr(h, "_context"))._context
        self.assertEqual(ssl.CERT_REQUIRED, context.verify_mode)
        self.assertTrue(context.check_hostname)
        self.assertEqual("https://api.traderepublic.com", API_HOST)

    def test_payload_allowlist_rejects_extra_fields_before_transport(self):
        fake = Fake([])
        session = self.session(fake)
        for method, path, payload in (("POST", "/api/v2/auth/web/login", {"phoneNumber": "+4917012345678", "pin": "fixture", "other": True}),
                                      ("GET", "/api/v2/auth/account", {"unexpected": True})):
            with self.assertRaises(LocalAuthError):
                session._request(method, path, payload)
        self.assertEqual([], fake.calls)

    def test_canceling_second_factor_discards_partial_session_cookies(self):
        fake = Fake([reply({"processId": "fixture-process"}), reply({"status": "PENDING"}, COOKIES)])
        session = self.session(fake)
        def cancel(prompt):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            session.login("+4917012345678", "fixture", confirm_app=cancel)
        self.assertEqual([], list(session.jar))
        self.assertFalse(session.authenticated)

    def test_required_headers_and_device_id_stay_consistent_within_session(self):
        fake = Fake(self.login_replies())
        session = self.session(fake)
        session.login("+4917012345678", "fixture-pin")
        first = fake.calls[0][3]
        for key in ("X-TR-Device-Info", "X-TR-App-Version", "X-Tr-Platform", "Accept-Language", "User-Agent"):
            self.assertTrue(first[key])
            self.assertTrue(all(call[3][key] == first[key] for call in fake.calls))
        device = json.loads(base64.b64decode(first["X-TR-Device-Info"]))
        self.assertEqual(128, len(device["stableDeviceId"]))

    def test_unknown_broker_and_callback_errors_do_not_echo_secrets(self):
        fake = Fake([reply(status=302)])
        with self.assertRaises(LocalAuthError) as caught:
            self.session(fake).login("+4917012345678", "fixture-pin")
        self.assertEqual("REDIRECT_BLOCKED", caught.exception.code)
        def broken(*args):
            raise RuntimeError("secret-cookie-do-not-echo")
        with self.assertRaises(LocalAuthError) as caught:
            self.session(broken).login("+4917012345678", "fixture-pin")
        self.assertNotIn("secret-cookie", str(caught.exception))

    def test_timeout_after_app_switch_is_bounded_but_completed_process_is_accepted(self):
        fake = Fake(self.login_replies())
        session = self.session(fake)
        session.login("+4917012345678", "fixture-pin", confirm_app=lambda prompt: setattr(self, "clock", self.clock + 400))
        self.assertTrue(session.authenticated)
        fake = Fake([reply({"processId": "fixture-process", "countdownInSeconds": 1}),
                     reply({"status": "PENDING"}), reply({"status": "PENDING"})])
        session = self.session(fake)
        with self.assertRaises(LocalAuthError) as caught:
            session.login("+4917012345678", "fixture-pin", confirm_app=lambda prompt: setattr(self, "clock", self.clock + 2))
        self.assertEqual("LOGIN_TIMEOUT", caught.exception.code)
        self.assertEqual(3, len(fake.calls))

    def test_session_metadata_contains_no_credentials_and_close_forgets_cookies(self):
        session = self.session(Fake([]))
        part = base64.urlsafe_b64encode(json.dumps({"exp": self.clock + 300}).encode()).decode().rstrip("=")
        token = "header." + part + ".signature"
        self.put_cookie(session, value=token)
        session.record_read_success()
        self.clock += 20
        session.record_read_success()
        info = session.session_info()
        self.assertEqual(20, info["observed_read_duration_seconds"])
        self.assertIn("Unverifiziert", info["jwt_exp_hint_note"])
        self.assertIsNotNone(info["jwt_exp_hint"])
        self.assertNotIn(token, json.dumps(info))
        session.close()
        self.assertEqual([], list(session.jar))
        self.assertFalse(session.authenticated)


if __name__ == "__main__":
    unittest.main()
