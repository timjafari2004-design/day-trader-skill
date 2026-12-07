"""Own-app authentication for a private paper preview; never broker credentials.

A high-entropy access code is delivered through a local owner-only file. The
database stores hashes of the code and opaque session tokens. No secret is
printed by this module. Rotate the access code to revoke every active session.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import secrets
import sqlite3
import tempfile
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path


class AuthError(ValueError):
    def __init__(self, message="Zugangscode ungültig.", status=401):
        super().__init__(message)
        self.status = status


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthStore:
    """Persistent eight-hour sessions and bounded login attempts per peer.

    remote_addr must be the actual peer address, not an untrusted forwarding
    header. A second global limit bounds attempts behind changing addresses.
    """
    def __init__(self, directory, secure_cookie=False, *, clock=time.time,
                 lifetime_seconds=8 * 60 * 60):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        self.path = self.directory / "auth.sqlite3"
        self.code_path = self.directory / "access-code.txt"
        self.secure_cookie = bool(secure_cookie)
        self.cookie_name = "__Host-daytrader_session" if self.secure_cookie else "daytrader_session"
        self.clock = clock
        self.lifetime = int(lifetime_seconds)
        if not 60 <= self.lifetime <= 8 * 60 * 60:
            raise ValueError("Sitzungsdauer muss zwischen einer Minute und acht Stunden liegen.")
        # Make the database owner-only from its first byte, including callers
        # that do not use server.main() and its restrictive umask.
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS auth_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    digest TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS auth_attempts (peer TEXT NOT NULL, at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS auth_attempts_at ON auth_attempts(at);
            """)
            exists = db.execute("SELECT 1 FROM auth_meta WHERE key='code_hash'").fetchone()
        if exists is None:
            self.rotate_code()

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def rotate_code(self):
        """Write a new owner-only delivery file, revoking old code and sessions.

        Return only the delivery path. Consumers must never log its contents.
        """
        code = secrets.token_urlsafe(32)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                             prefix=".access-code-", delete=False) as delivery:
                temp_path = Path(delivery.name)
                os.fchmod(delivery.fileno(), 0o600)
                delivery.write(code + "\n")
                delivery.flush()
                os.fsync(delivery.fileno())
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT OR REPLACE INTO auth_meta(key,value) VALUES('code_hash',?)", (_hash(code),))
                db.execute("DELETE FROM auth_sessions")
                db.execute("DELETE FROM auth_attempts")
                os.replace(temp_path, self.code_path)
                temp_path = None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return self.code_path

    def login(self, code, remote_addr):
        now = self.clock()
        peer = _hash(str(remote_addr)[:200])
        # Always hash a bounded string so invalid input does not become a
        # timing oracle about the stored code or an unbounded hash operation.
        candidate = code.strip() if isinstance(code, str) and len(code) <= 200 else ""
        candidate_hash = _hash(candidate)
        rejected = rate_limited = False
        token = None
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM auth_attempts WHERE at <= ?", (now - 900,))
            db.execute("DELETE FROM auth_sessions WHERE expires <= ?", (now,))
            local_count = db.execute("SELECT COUNT(*) FROM auth_attempts WHERE peer=?", (peer,)).fetchone()[0]
            total_count = db.execute("SELECT COUNT(*) FROM auth_attempts").fetchone()[0]
            rate_limited = local_count >= 10 or total_count >= 100
            if not rate_limited:
                db.execute("INSERT INTO auth_attempts(peer,at) VALUES(?,?)", (peer, now))
                stored = db.execute("SELECT value FROM auth_meta WHERE key='code_hash'").fetchone()[0]
                rejected = not secrets.compare_digest(candidate_hash, stored)
                if not rejected:
                    token = secrets.token_urlsafe(32)
                    db.execute("INSERT INTO auth_sessions(digest,csrf,expires) VALUES(?,?,?)",
                               (_hash(token), secrets.token_urlsafe(32), now + self.lifetime))
        # Raise outside the transaction: failed attempts must remain persisted.
        if rate_limited:
            raise AuthError("Zu viele Anmeldeversuche. Bitte in 15 Minuten erneut versuchen.", 429)
        if rejected:
            raise AuthError()
        return token

    def _token(self, cookie_header):
        if not isinstance(cookie_header, str) or len(cookie_header) > 8192:
            return None
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except CookieError:
            return None
        morsel = cookies.get(self.cookie_name)
        token = morsel.value if morsel else ""
        if len(token) != 43 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for c in token):
            return None
        return token

    def _session(self, cookie_header):
        token = self._token(cookie_header)
        if token is None:
            return None
        with self._db() as db:
            return db.execute("SELECT csrf FROM auth_sessions WHERE digest=? AND expires>?",
                              (_hash(token), self.clock())).fetchone()

    def authenticated(self, cookie_header):
        return self._session(cookie_header) is not None

    def csrf(self, cookie_header):
        session = self._session(cookie_header)
        if session is None:
            raise AuthError("Sitzung abgelaufen. Bitte erneut anmelden.")
        return session[0]

    def cookie(self, token=None):
        if token is not None and (not isinstance(token, str) or len(token) != 43 or
                                  any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for c in token)):
            raise ValueError("Ungültiges Sitzungstoken")
        value = token or ""
        result = f"{self.cookie_name}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={self.lifetime if token else 0}"
        if not token:
            result += "; Expires=Thu, 01 Jan 1970 00:00:00 GMT"
        if self.secure_cookie:
            result += "; Secure"
        return result

    def logout(self, cookie_header):
        token = self._token(cookie_header)
        if token is not None:
            with self._db() as db:
                db.execute("DELETE FROM auth_sessions WHERE digest=?", (_hash(token),))
        return self.cookie()


def main():
    parser = argparse.ArgumentParser(description="Eigenen privaten App-Zugangscode verwalten; keine Broker-Zugangsdaten")
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--rotate-code", action="store_true", help="Code ersetzen und alle Sitzungen widerrufen")
    args = parser.parse_args()
    store = AuthStore(args.data_dir)
    if args.rotate_code:
        store.rotate_code()
    print("Privater App-Zugangscode liegt in: " + str(store.code_path))


if __name__ == "__main__":
    main()
