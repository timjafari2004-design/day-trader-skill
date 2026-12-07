import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from daytrader.auth import AuthError, AuthStore, main


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1000000.0
        self.auth = AuthStore(self.temp.name, clock=lambda: self.now)
        self.code = self.auth.code_path.read_text().strip()

    def cookie(self, token):
        return self.auth.cookie(token).split(";", 1)[0]

    def test_code_and_database_are_owner_only_and_hash_is_stored(self):
        self.assertEqual(43, len(self.code))
        self.assertEqual(0o700, Path(self.temp.name).stat().st_mode & 0o777)
        self.assertEqual(0o600, self.auth.code_path.stat().st_mode & 0o777)
        self.assertEqual(0o600, self.auth.path.stat().st_mode & 0o777)
        self.assertNotIn(self.code.encode(), self.auth.path.read_bytes())

    def test_only_generated_code_authenticates_and_code_is_reusable(self):
        for value in (None, 3, True, {}, "", "wrong", "x" * 1000):
            with self.assertRaises(AuthError) as caught:
                self.auth.login(value, "peer")
            self.assertEqual(401, caught.exception.status)
            self.assertNotIn(self.code, str(caught.exception))
        first = self.auth.login(self.code, "one")
        second = self.auth.login(self.code, "two")
        self.assertNotEqual(first, second)
        self.assertTrue(self.auth.authenticated(self.cookie(first)))
        self.assertTrue(self.auth.authenticated(self.cookie(second)))

    def test_sessions_are_hashed_and_survive_restart(self):
        token = self.auth.login(self.code, "peer")
        cookie = self.cookie(token)
        self.assertNotIn(token.encode(), self.auth.path.read_bytes())
        restarted = AuthStore(self.temp.name, clock=lambda: self.now)
        self.assertEqual(self.code, restarted.code_path.read_text().strip())
        self.assertTrue(restarted.authenticated(cookie))
        self.assertEqual(self.auth.csrf(cookie), restarted.csrf(cookie))

    def test_csrf_is_different_for_each_session(self):
        one = self.cookie(self.auth.login(self.code, "peer"))
        two = self.cookie(self.auth.login(self.code, "peer"))
        self.assertEqual(43, len(self.auth.csrf(one)))
        self.assertNotEqual(self.auth.csrf(one), self.auth.csrf(two))
        self.assertEqual(self.auth.csrf(one), self.auth.csrf(one))

    def test_cookie_flags_are_secure_and_cannot_be_injected(self):
        secure = AuthStore(self.temp.name, secure_cookie=True, clock=lambda: self.now)
        token = secure.login(self.code, "peer")
        header = secure.cookie(token)
        for flag in ("__Host-daytrader_session=", "Path=/", "HttpOnly", "Secure", "SameSite=Strict", "Max-Age=28800"):
            self.assertIn(flag, header)
        self.assertNotIn("Domain=", header)
        self.assertTrue(secure.authenticated(header.split(";", 1)[0]))
        self.assertNotIn("; Secure", self.auth.cookie(token))
        with self.assertRaises(ValueError):
            self.auth.cookie("bad\r\nSet-Cookie: injected=yes")

    def test_missing_malformed_and_forged_cookies_fail_closed(self):
        for cookie in (None, "", "wrong=yes", "daytrader_session=short", "daytrader_session=" + "x" * 43,
                       "daytrader_session=" + "x" * 9000, "=;bad", "daytrader_session=\"unterminated"):
            self.assertFalse(self.auth.authenticated(cookie))
            with self.assertRaises(AuthError):
                self.auth.csrf(cookie)

    def test_expiry_is_fixed_and_not_slid_by_reading(self):
        cookie = self.cookie(self.auth.login(self.code, "peer"))
        self.now += 8 * 3600 - 1
        self.assertTrue(self.auth.authenticated(cookie))
        self.now += 1
        self.assertFalse(self.auth.authenticated(cookie))
        with self.assertRaises(AuthError):
            self.auth.csrf(cookie)

    def test_logout_revokes_only_its_session(self):
        one = self.cookie(self.auth.login(self.code, "peer"))
        two = self.cookie(self.auth.login(self.code, "peer"))
        clearing = self.auth.logout(one)
        self.assertIn("Max-Age=0", clearing)
        self.assertIn("Expires=Thu, 01 Jan 1970", clearing)
        self.assertFalse(self.auth.authenticated(one))
        self.assertTrue(self.auth.authenticated(two))
        self.assertEqual(clearing, self.auth.logout(one))

    def test_rotation_revokes_old_code_and_all_sessions(self):
        one = self.cookie(self.auth.login(self.code, "one"))
        two = self.cookie(self.auth.login(self.code, "two"))
        self.assertEqual(self.auth.code_path, self.auth.rotate_code())
        new_code = self.auth.code_path.read_text().strip()
        self.assertNotEqual(self.code, new_code)
        self.assertFalse(self.auth.authenticated(one))
        self.assertFalse(self.auth.authenticated(two))
        with self.assertRaises(AuthError):
            self.auth.login(self.code, "one")
        self.assertTrue(self.auth.authenticated(self.cookie(self.auth.login(new_code, "one"))))

    def test_failed_attempts_persist_and_rate_limit_actual_peer(self):
        for _ in range(10):
            with self.assertRaises(AuthError) as caught:
                self.auth.login("wrong", "same-peer")
            self.assertEqual(401, caught.exception.status)
        restarted = AuthStore(self.temp.name, clock=lambda: self.now)
        with self.assertRaises(AuthError) as caught:
            restarted.login(self.code, "same-peer")
        self.assertEqual(429, caught.exception.status)
        self.assertIsNotNone(restarted.login(self.code, "other-peer"))
        self.now += 901
        self.assertIsNotNone(restarted.login(self.code, "same-peer"))

    def test_global_rate_limit_bounds_changing_peers(self):
        for i in range(100):
            with self.assertRaises(AuthError) as caught:
                self.auth.login("wrong", f"peer-{i}")
            self.assertEqual(401, caught.exception.status)
        with self.assertRaises(AuthError) as caught:
            self.auth.login(self.code, "fresh-peer")
        self.assertEqual(429, caught.exception.status)
        with sqlite3.connect(self.auth.path) as db:
            self.assertEqual(100, db.execute("SELECT COUNT(*) FROM auth_attempts").fetchone()[0])

    def test_cli_discloses_path_only_and_rotation_revokes(self):
        cookie = self.cookie(self.auth.login(self.code, "peer"))
        output = io.StringIO()
        with patch("sys.argv", ["auth", "--data-dir", self.temp.name, "--rotate-code"]), contextlib.redirect_stdout(output):
            main()
        new_code = self.auth.code_path.read_text().strip()
        self.assertIn(str(self.auth.code_path), output.getvalue())
        self.assertNotIn(new_code, output.getvalue())
        self.assertNotIn(self.code, output.getvalue())
        self.assertFalse(self.auth.authenticated(cookie))


if __name__ == "__main__":
    unittest.main()
