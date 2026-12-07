"""On-device Trade Republic connection check. Python 3.9+, no cloud component.

Run ONLY on your own iPhone/local computer. Phone, PIN, second factor and
cookies remain in process memory and are sent only to Trade Republic. There
is no server, telemetry, order, cancellation, payout or document downloader.
Protocol constants follow the inspected trclient MIT source; see
licenses/trclient-MIT.txt and docs/TR_IPHONE_LOCAL.md.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import getpass
import importlib.metadata
import json
import os
from pathlib import Path
import re
import ssl
import sys
import tempfile
import time
import warnings

from .tr_local_auth import LocalAuthError, LocalSession, USER_AGENT
from .tr_local_data import (LocalDataError, normalize_cash, normalize_portfolio,
                            read_history, read_request)

ENDPOINT = "wss://api.traderepublic.com"
CLIENT_INFO = {"platformId": "webtrading", "platformVersion": "chrome - 94.0.4606",
               "clientId": "app.traderepublic.com", "clientVersion": "5582", "locale": "de"}
MAX_FRAME = 2 * 1024 * 1024


class LocalProbeError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def secure_prompt(label):
    """Never fall back to a visible PIN/code input or piped credentials."""
    if not sys.stdin.isatty():
        raise LocalProbeError("TTY_REQUIRED", "Direkt im lokalen iPhone-Terminal starten; keine Eingaben umleiten.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(label)
        except getpass.GetPassWarning:
            raise LocalProbeError("SECURE_INPUT_UNAVAILABLE", "Verdeckte Eingabe ist hier nicht verfügbar. Anmeldung abgebrochen.") from None


def _connect(cookie):
    try:
        if importlib.metadata.version("websocket-client") != "1.8.0":
            raise LocalProbeError("DEPENDENCY", "Lokal websocket-client==1.8.0 installieren.")
        import websocket
    except LocalProbeError:
        raise
    except Exception:
        raise LocalProbeError("DEPENDENCY", "Lokal websocket-client==1.8.0 installieren.") from None
    # Redirects are forbidden: even a broker redirect must not receive cookies.
    # The library's normal environment proxy settings are not disabled.
    return websocket.create_connection(
        ENDPOINT, cookie=cookie, origin="https://app.traderepublic.com",
        header={"User-Agent": USER_AGENT}, timeout=20, redirect_limit=0,
        sslopt={"cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True})


def _canonical(payload, account):
    if not isinstance(payload, dict):
        raise LocalProbeError("READ_ONLY", "Nur fest definierte Leseabfragen erlaubt.")
    kind = payload.get("type")
    if kind == "cash":
        expected = read_request("cash")
    elif kind == "compactPortfolioByType":
        expected = read_request("portfolio", account_number=account)
    elif kind == "timelineTransactions":
        expected = read_request("transactions", after=payload.get("after"))
    elif kind == "timelineDetailV2":
        expected = read_request("transaction_details", event_id=payload.get("id"))
    else:
        raise LocalProbeError("READ_ONLY", "Diese Broker-Aktion ist im lokalen Leser nicht vorhanden.")
    if payload != expected:
        raise LocalProbeError("READ_ONLY", "Zusätzliche oder veränderte Broker-Parameter sind gesperrt.")
    return expected


class LocalReader:
    """Exact read allowlist; every refreshed cookie opens a new connection."""
    def __init__(self, session, account_number, connect=None):
        self.session = session
        self.account = account_number
        self.factory = connect or _connect
        self.socket = None
        self.cookie = None
        self.sequence = 0

    def close(self):
        if self.socket is not None:
            try:
                self.socket.close()
            except Exception:
                pass
        self.socket = self.cookie = None

    def _ready(self):
        # cookie_header performs the normal session refresh itself.
        cookie = self.session.cookie_header()
        if not cookie:
            raise LocalProbeError("SESSION_REQUIRED", "Keine aktive Sitzung; erneut lokal mit 2FA anmelden.")
        if self.socket is not None and self.cookie == cookie:
            return
        self.close()
        self.socket = self.factory(cookie)
        self.cookie = cookie
        self.socket.send("connect 31 " + json.dumps(CLIENT_INFO, separators=(",", ":")))
        if self.socket.recv() != "connected":
            self.close()
            raise LocalProbeError("WS_HANDSHAKE", "Broker hat das Leseprotokoll nicht bestätigt. Keine Daten als aktuell übernommen.")

    def _query(self, payload):
        self._ready()
        self.sequence += 1
        identifier = str(self.sequence)
        self.socket.send("sub " + identifier + " " + json.dumps(payload, separators=(",", ":")))
        deadline = time.monotonic() + 30
        try:
            for _ in range(64):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LocalProbeError("READ_TIMEOUT", "Zeitlimit beim lesenden Abruf überschritten.")
                self.socket.settimeout(min(20, remaining))
                frame = self.socket.recv()
                if not isinstance(frame, str) or len(frame.encode("utf-8")) > MAX_FRAME:
                    raise LocalProbeError("READ_FORMAT", "Broker-Datenrahmen unbekannt oder zu groß.")
                fields = frame.split(" ", 2)
                if len(fields) < 2 or fields[0] != identifier:
                    continue
                if fields[1] == "E":
                    # Never expose an upstream body: it can contain account data.
                    try:
                        error = json.loads(fields[2])
                        errors = error if isinstance(error, list) else error.get("errors", [error])
                        code = errors[0].get("errorCode") if errors else None
                    except Exception:
                        code = None
                    if code in ("AUTHENTICATION_ERROR", "SESSION_EXPIRED", "UNAUTHORIZED", "NOT_LOGGED_IN"):
                        raise LocalProbeError("READ_AUTH", "Broker fordert eine gültige Sitzung.")
                    raise LocalProbeError("READ_REJECTED", "Broker hat die Leseabfrage abgelehnt; kein unbekanntes Ersatzprotokoll ausprobiert.")
                if fields[1] != "A" or len(fields) != 3:
                    raise LocalProbeError("READ_FORMAT", "Kein vollständiger Datenstand erhalten.")
                try:
                    result = json.loads(fields[2], parse_float=Decimal)
                except ValueError:
                    raise LocalProbeError("READ_FORMAT", "Broker hat kein gültiges JSON geliefert.") from None
                self.session.record_read_success()
                return result
            raise LocalProbeError("READ_FORMAT", "Zu viele unerwartete Datenrahmen.")
        finally:
            if self.socket is not None:
                try:
                    self.socket.send("unsub " + identifier)
                except Exception:
                    pass

    def query(self, payload):
        fixed = _canonical(payload, self.account)
        try:
            try:
                return self._query(fixed)
            except LocalProbeError as exc:
                if exc.code != "READ_AUTH":
                    raise
                self.close()
                self.session.ensure_fresh(force=True)
                return self._query(fixed)  # one idempotent read after normal refresh
        except (LocalProbeError, LocalAuthError, LocalDataError):
            self.close()
            raise
        except Exception:
            self.close()
            raise LocalProbeError("READ_NETWORK", "Leseverbindung unterbrochen. Internet, Sitzung und Protokoll prüfen; keine TLS-Prüfung abschalten.") from None

    def snapshot(self, pages=3, details=False):
        cash = normalize_cash(self.query(read_request("cash")))
        portfolio = normalize_portfolio(self.query(read_request("portfolio", account_number=self.account)))
        transactions = read_history(self.query, max_pages=pages, details=details)
        return {"as_of": datetime.now(timezone.utc).isoformat(), "cash": cash,
                "portfolio": portfolio, "transactions": transactions,
                "session": self.session.session_info(), "source": "Trade Republic, direkt lokal gelesen",
                "read_only": True}


def save_data(path, snapshot):
    """Opt-in financial data ONLY, outside Git. Credentials are never serialized."""
    path = Path(path).expanduser().absolute()
    parent = path.parent
    # Refuse repository folders, including an existing .git file in worktrees.
    if any((ancestor / ".git").is_file() or (ancestor / ".git" / "HEAD").is_file()
           for ancestor in (parent,) + tuple(parent.parents)):
        raise LocalProbeError("SAVE_LOCATION", "Finanzdaten nur außerhalb eines Git-Projekts lokal speichern.")
    if path.is_symlink():
        raise LocalProbeError("SAVE_LOCATION", "Ausgabedatei darf kein Symlink sein.")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(ancestor.is_symlink() for ancestor in (parent,) + tuple(parent.parents)):
        raise LocalProbeError("SAVE_LOCATION", "Keine Symlink-Ordner für private Finanzdaten verwenden.")
    # Raw timeline/detail objects can contain presigned document access links.
    # Keep only named financial fields; raw objects, cursors and details stay in RAM.
    cash = snapshot["cash"]
    portfolio = snapshot["portfolio"]
    history = snapshot["transactions"]
    def project(row, keys):
        result = {}
        for key in keys:
            value = row.get(key)
            if isinstance(value, str) and re.search(r"(?:https?|wss?)://|(?:token|signature)=", value, re.I):
                value = None
            if value is None or isinstance(value, (str, int, float, bool, Decimal)):
                result[key] = value
        return result
    saved = {"as_of": snapshot["as_of"], "read_only": True,
             "cash": [project(row, ("currency", "amount")) for row in cash["balances"]],
             "positions": [project(row, ("isin", "name", "quantity", "average_cost", "currency", "price"))
                           for row in portfolio["positions"]],
             "transactions": [project(row, ("id", "timestamp", "title", "subtitle", "event_type", "status", "cash_amount", "currency"))
                              for row in history["items"]],
             "history_complete": history["complete"], "history_pages": history["pages"],
             "note": "Nur normalisierte Finanzdaten. Keine Cookies, Rohantworten, Cursor oder Dokumentzugangslinks."}
    encoded = json.dumps(saved, ensure_ascii=False, allow_nan=False,
                         default=lambda value: str(value) if isinstance(value, Decimal) else None).encode()
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".tr-local-", delete=False) as output:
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


def _text(value, limit=160):
    return "".join(c for c in str(value if value is not None else "unbekannt") if ord(c) >= 32 and ord(c) != 127)[:limit]


def show(snapshot):
    print("\nECHTE DATEN, nur auf diesem Gerät. Nicht als Screenshot oder Datei teilen.")
    print("Abruf:", _text(snapshot["as_of"]))
    print("Guthaben (je Währung getrennt):")
    for row in snapshot["cash"]["balances"]:
        print("  %s %s" % (_text(row["amount"]), _text(row["currency"])))
    print("Depotpositionen:")
    print("  Anzahl:", len(snapshot["portfolio"]["positions"]))
    for row in snapshot["portfolio"]["positions"]:
        print("  %s | %s | Stück: %s" % (_text(row.get("name")), _text(row.get("isin")), _text(row.get("quantity"))))
    history = snapshot["transactions"]
    print("Transaktionen: %d gelesen, %d Seiten; Historie %s." % (
        len(history["items"]), history["pages"], "vollständig laut Broker-Cursor" if history["complete"] else "UNVOLLSTÄNDIG / begrenzter Abruf"))
    print("Anzeige: erste %d von %d gelesenen Einträgen. Optional --save-data für den gesamten gelesenen Ausschnitt." % (min(10, len(history["items"])), len(history["items"])))
    for item in history["items"][:10]:
        print("  %s | %s | %s %s" % (_text(item.get("date") or item.get("timestamp")),
              _text(item.get("title")), _text(item.get("cash_amount")), _text(item.get("currency"))))
        detail = history["details"].get(item.get("id"))
        if detail:
            for field in detail["fields"][:12]:
                value = field.get("detail")
                if isinstance(value, dict):
                    value = value.get("displayValue") or value.get("text") or value.get("value")
                if isinstance(value, (str, int, float, Decimal)) and not re.search(r"(?:https?|wss?)://|(?:token|signature)=", str(value), re.I):
                    print("    %s: %s" % (_text(field.get("title")), _text(value)))
    print("Sitzungsbeobachtung (Zeitangaben, keine Tokens):")
    print(json.dumps(snapshot["session"], ensure_ascii=False, indent=2))
    warnings_list = snapshot["cash"]["warnings"] + snapshot["portfolio"]["warnings"] + history["warnings"]
    for note in warnings_list:
        print("Hinweis:", _text(note))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Kostenloser lokaler iPhone-Depottest; keine Cloud und keine Orders")
    parser.add_argument("--once", action="store_true", help="Nach einem Abruf beenden")
    parser.add_argument("--watch", action="store_true", help="Regelmäßig im Vordergrund lesen; Ctrl+C beendet")
    parser.add_argument("--interval", type=int, default=120, help="Abstand in Sekunden, mindestens 60")
    parser.add_argument("--pages", type=int, default=3, help="Maximale Transaktionsseiten, 1 bis 100")
    parser.add_argument("--details", action="store_true", help="Zusätzlich lesende Umsatzdetails abfragen")
    parser.add_argument("--save-data", metavar="FILE", help="Optional Finanzdaten lokal außerhalb Git speichern; nie Cookies/PIN")
    args = parser.parse_args(argv)
    if not 60 <= args.interval <= 3600 or not 1 <= args.pages <= 100 or (args.once and args.watch):
        parser.error("Intervall 60-3600 Sekunden, Seiten 1-100; --once und --watch sind Alternativen.")
    os.umask(0o077)
    session = reader = None
    try:
        if not sys.stdin.isatty():
            raise LocalProbeError("TTY_REQUIRED", "Direkt im lokalen iPhone-Terminal ausführen.")
        # Check the pure-Python dependency BEFORE asking for credentials.
        try:
            if importlib.metadata.version("websocket-client") != "1.8.0":
                raise ValueError()
        except Exception:
            raise LocalProbeError("DEPENDENCY", "Zuerst lokal: python3 -m pip install --user 'websocket-client==1.8.0'") from None
        print("Nur auf deinem eigenen iPhone/lokalen Gerät ausführen. Keine Zugangsdaten im Chat eingeben.")
        print("Telefonnummer, PIN, 2FA und Cookies bleiben nur im Arbeitsspeicher; Broker-Verbindungen gehen direkt zu Trade Republic.")
        phone = secure_prompt("Telefonnummer international, z. B. +49… (verdeckt): ")
        pin = secure_prompt("Trade-Republic-PIN (verdeckt): ")
        session = LocalSession()
        session.login(phone, pin, prompt_code=secure_prompt, confirm_app=input)
        del phone, pin
        account = session.account_number()
        reader = LocalReader(session, account)
        while True:
            snapshot = reader.snapshot(args.pages, args.details)
            show(snapshot)
            if args.save_data:
                save_data(args.save_data, snapshot)
                print("Finanzdaten nur lokal gespeichert. iCloud-/Gerätebackups für diese App separat prüfen.")
            if args.once:
                break
            if args.watch:
                print("Nächster Abruf in %d Sekunden. iSH im Vordergrund lassen; Ctrl+C beendet." % args.interval)
                time.sleep(args.interval)
                continue
            answer = input("\nr = erneut lesen, W = regelmäßig beobachten, q = beenden: ").strip().lower()
            if answer == "w":
                args.watch = True
                print("Beobachtung im Vordergrund aktiviert; Ctrl+C beendet.")
                time.sleep(args.interval)
            elif answer != "r":
                break
        return 0
    except KeyboardInterrupt:
        print("\nBeendet. Keine Sitzung gespeichert; neue Programmsitzung benötigt erneut Anmeldung.")
        return 0
    except (LocalProbeError, LocalAuthError, LocalDataError) as exc:
        print("Abgebrochen [%s]: %s" % (getattr(exc, "code", "READ_FORMAT"), str(exc)), file=sys.stderr)
        print("Nur diesen Fehlercode mitteilen, keine Kontowerte, Screenshots oder Zugangsdaten.", file=sys.stderr)
        return 1
    except Exception:
        print("Abgebrochen [LOCAL_ERROR]: Lokale Ausführung fehlgeschlagen. Keine Rohantwort oder Geheimnisse ausgegeben.", file=sys.stderr)
        return 1
    finally:
        if reader is not None:
            reader.close()
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
