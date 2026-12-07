"""Isolated, opt-in Trade Republic reader. Never authenticates or sends orders.

Only the fixed portfolio and cash WebSocket messages are implemented. The web
application reads the resulting snapshot and never imports this module or its
optional dependency. Session cookies are powerful credentials even though this
worker only reads; keep the mounted source secret outside the web container.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import ssl
import stat
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .depot import TradeRepublicReadOnlyDepot

ENDPOINT = "wss://api.traderepublic.com"
WEBSOCKETS_VERSION = "15.0.1"
MAX_SECRET_BYTES = 65536
CLIENT_INFO = {"platformId": "webtrading", "platformVersion": "chrome - 94.0.4606",
               "clientId": "app.traderepublic.com", "clientVersion": "5582", "locale": "de"}


class SyncError(ValueError):
    """Safe diagnostic: never include upstream bodies, cookies or account IDs."""


def _read_secret(path):
    """Read a bounded, regular, owner-only file without following symlinks."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > MAX_SECRET_BYTES:
                raise SyncError("Secret-Datei muss regulär, höchstens 64 KiB groß und nur für ihren Besitzer lesbar sein (0600).")
            data = source.read(MAX_SECRET_BYTES + 1)
            if len(data) > MAX_SECRET_BYTES:
                raise SyncError("Secret-Datei überschreitet die Größenbegrenzung.")
            return data.decode("utf-8")
    except SyncError:
        raise
    except Exception:
        raise SyncError("Secret-Datei konnte nicht sicher gelesen werden; Mount und Dateirechte prüfen.") from None


def session_cookie(path, *, now=None):
    """Accept the audited trclient FileStore JSON; use only tr_session.

    tr_refresh, phone, PIN, device IDs and arbitrary headers are never forwarded.
    There is no session refresh, login or logout request in this worker.
    """
    now = time.time() if now is None else now
    try:
        raw = json.loads(_read_secret(path))
        cookies = raw.get("cookies") if isinstance(raw, dict) else None
        if not isinstance(cookies, list) or len(cookies) > 100:
            raise SyncError("Session-Datei enthält keine gültige Cookie-Liste.")
        matches = []
        for item in cookies:
            if not isinstance(item, dict) or item.get("name") != "tr_session":
                continue
            if item.get("domain") not in (".traderepublic.com", "traderepublic.com", "api.traderepublic.com") or item.get("secure") is not True or item.get("path", "/") != "/":
                raise SyncError("Session-Cookie hat eine ungültige Domain oder Sicherheitsattribute.")
            expires = item.get("expires")
            if expires is not None and (isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires) or expires <= now):
                raise SyncError("Session-Cookie ist abgelaufen; Anmeldung außerhalb der Webanwendung erneuern.")
            value = item.get("value")
            if not isinstance(value, str) or not 1 <= len(value) <= 8192 or not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value):
                raise SyncError("Session-Cookie ist ungültig.")
            matches.append(value)
        if len(matches) != 1:
            raise SyncError("Genau ein aktives tr_session-Cookie ist erforderlich.")
        return "tr_session=" + matches[0]
    except SyncError:
        raise
    except Exception:
        raise SyncError("Session-Datei ist kein unterstütztes JSON-Format.") from None


def _connect(**kwargs):
    # Lazy import keeps every normal application and offline test stdlib-only.
    try:
        from importlib.metadata import version
        if version("websockets") != WEBSOCKETS_VERSION:
            raise SyncError("Für den isolierten Leser wird websockets==15.0.1 benötigt.")
        from websockets.sync.client import connect
    except SyncError:
        raise
    except Exception:
        raise SyncError("Optionales Leser-Paket fehlt: websockets==15.0.1 separat installieren.") from None
    return connect(ENDPOINT, **kwargs)


class _ReadChannel:
    """A second exact-payload boundary in front of the network connection."""
    def __init__(self, connection, account_number):
        self.connection = connection
        self.account_number = account_number
        self.sequence = 0

    def fetch(self, payload):
        allowed = ({"type": "compactPortfolioByType", "secAccNo": self.account_number}, {"type": "cash"})
        if payload not in allowed:
            raise SyncError("Nicht freigegebene Broker-Nachricht abgelehnt.")
        self.sequence += 1
        sub_id = str(self.sequence)
        # Recreate the payload from constants after validation; never serialize
        # an input dictionary supplied by a caller directly onto the socket.
        fixed = {"type": "cash"} if payload["type"] == "cash" else {"type": "compactPortfolioByType", "secAccNo": self.account_number}
        self.connection.send("sub " + sub_id + " " + json.dumps(fixed, separators=(",", ":")))
        deadline = time.monotonic() + 30
        try:
            for _ in range(32):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SyncError("Zeitlimit beim Lesen des Depots überschritten.")
                frame = self.connection.recv(timeout=remaining)
                if not isinstance(frame, str) or len(frame) > 1024 * 1024:
                    raise SyncError("Ungültiger oder zu großer Broker-Datenrahmen.")
                parts = frame.split(" ", 2)
                if len(parts) < 2 or parts[0] != sub_id:
                    continue
                if parts[1] != "A" or len(parts) != 3:
                    # A new subscription must begin with a full response.
                    # No guessed delta, error text or partial state is accepted.
                    raise SyncError("Broker lieferte keinen vollständigen lesbaren Datenstand; Sitzung prüfen.")
                try:
                    return json.loads(parts[2], parse_float=Decimal)
                except Exception:
                    raise SyncError("Broker lieferte ein unbekanntes Datenformat.") from None
            raise SyncError("Zu viele unerwartete Broker-Nachrichten.")
        finally:
            try:
                self.connection.send("unsub " + sub_id)
            except Exception:
                pass


def collect_snapshot(session_file, account_number, *, confirm_eur=False, connect_fn=None, now=None):
    if not isinstance(account_number, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", account_number):
        raise SyncError("Explizite gültige Depotnummer für den isolierten Leser erforderlich.")
    if confirm_eur is not True:
        raise SyncError("EUR-Bewertung muss ausdrücklich bestätigt werden.")
    cookie = session_cookie(session_file, now=now)
    context = ssl.create_default_context()
    factory = connect_fn or _connect
    try:
        with factory(additional_headers={"Cookie": cookie}, ssl=context,
                     origin="https://app.traderepublic.com", user_agent_header="DayTraderReadOnly/1",
                     open_timeout=20, close_timeout=5, max_size=1024 * 1024) as connection:
            connection.send("connect 31 " + json.dumps(CLIENT_INFO, separators=(",", ":")))
            if connection.recv(timeout=20) != "connected":
                raise SyncError("Broker hat den Lese-Handshake abgelehnt; Sitzung oder Protokollversion prüfen.")
            channel = _ReadChannel(connection, account_number)
            captured = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).isoformat()
            reader = TradeRepublicReadOnlyDepot(channel.fetch, account_number, amounts_in_eur=True)
            return reader.snapshot(as_of=captured)
    except SyncError:
        raise
    except Exception:
        # Network/library exceptions can include headers, URLs or response
        # bodies. None is allowed to reach logs or the status snapshot.
        raise SyncError("Lesesynchronisation fehlgeschlagen; Netzwerk, Sitzung und unterstütztes Brokerformat prüfen.") from None


def atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = None
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > 5 * 1024 * 1024:
            raise SyncError("Snapshot überschreitet die unterstützte Größe von 5 MiB.")
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".tr-sync-", delete=False) as output:
            temp = Path(output.name)
            os.fchmod(output.fileno(), 0o600)
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def sync_once(session_file, account_number, output, *, confirm_eur=False, connect_fn=None, now=None):
    output = Path(output)
    if output.resolve() == Path(session_file).resolve():
        raise SyncError("Ausgabe und Session-Secret müssen getrennte Dateien sein.")
    snapshot = collect_snapshot(session_file, account_number, confirm_eur=confirm_eur, connect_fn=connect_fn, now=now)
    atomic_json(output, snapshot)
    return snapshot


def main():
    parser = argparse.ArgumentParser(description="Isolierter lesender Trade-Republic-Synchronisierer; keine Orders und kein Login")
    parser.add_argument("--session-file", default=os.environ.get("TR_SESSION_FILE"))
    parser.add_argument("--account-number", default=os.environ.get("TR_ACCOUNT_NUMBER"))
    parser.add_argument("--account-file", help="Alternative: owner-only Secret-Datei mit der Depotnummer")
    parser.add_argument("--output", default="/data/tr-readonly.json")
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--confirm-eur", action="store_true", help="Bestätigen, dass Depotpositionen in EUR geführt werden")
    args = parser.parse_args()
    if not args.session_file or args.interval < 300 or not args.confirm_eur:
        parser.error("Session-Datei, --confirm-eur und Intervall von mindestens 300 Sekunden erforderlich.")
    if args.account_file and args.account_number:
        parser.error("Genau eine Quelle für die Depotnummer verwenden.")
    if args.account_file:
        try:
            args.account_number = _read_secret(args.account_file).strip()
        except SyncError:
            parser.error("Depotnummer-Secret konnte nicht sicher gelesen werden.")
    if not args.account_number:
        parser.error("Depotnummer per Secret-Datei oder Umgebung erforderlich.")
    output = Path(args.output)
    status_file = output.with_suffix(".status.json")
    secrets_paths = {Path(args.session_file).resolve()}
    if args.account_file:
        secrets_paths.add(Path(args.account_file).resolve())
    if output.resolve() in secrets_paths or status_file.resolve() in secrets_paths:
        parser.error("Ausgabedateien dürfen keine Secret-Dateien ersetzen.")
    last_success = None
    while True:
        checked = datetime.now(timezone.utc).isoformat()
        try:
            snapshot = sync_once(args.session_file, args.account_number, output, confirm_eur=True)
            last_success = snapshot["as_of"]
            atomic_json(status_file, {"state": "ok", "checked_at": checked, "last_success": last_success,
                                      "mode": "read_only", "note": "Inoffizielle Schnittstelle; keine Orders, kein Session-Refresh."})
            print("TR-Lesesynchronisation erfolgreich.", flush=True)
            result = 0
        except Exception:
            # Preserve the prior successful snapshot; its as_of remains old.
            atomic_json(status_file, {"state": "error", "checked_at": checked, "last_success": last_success,
                                      "mode": "read_only", "note": "Lesen fehlgeschlagen. Sitzung lokal erneuern oder Netzwerk prüfen; alter Snapshot bleibt unverändert."})
            print("TR-Lesesynchronisation fehlgeschlagen; Sitzung und Netzwerk lokal prüfen.", flush=True)
            result = 1
        if args.once:
            return result
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
