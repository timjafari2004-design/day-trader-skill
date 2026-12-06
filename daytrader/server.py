"""Local paper-trading HTTP application. No brokerage SDK or order transport."""
import argparse
import json
import logging
import os
import secrets
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .analysis import analyze
from .engine import PaperEngine, simulate, trading_status
from .importer import ImportStore

ROOT = Path(__file__).resolve().parents[1]
MAX_BODY = 2 * 1024 * 1024
SKILLS = [
    ("scanner", "Chart-Scanner", "Opening Range, Flags und überverkaufte Werte", "scan.py daily"),
    ("news", "Nachrichten", "Schlagzeilen und SEC-Meldungen", "news.py --tickers TSLA --hours 12"),
    ("entry", "Einstieg", "Abgeschlossene Kerzen und Ausbruchssignale", "entry.py check TSLA --setup orb"),
    ("exit", "Ausstieg", "Stop, Ziel und Handelsschluss", "exit.py plan --stop or-mid --target 1R"),
    ("timemachine", "Time Machine", "Historische Wiedergabe und Bootstrap-Simulation", "timemachine.py run"),
    ("budget", "Positionsgröße", "Kapital und maximaler Verlust", "size.py"),
    ("risk", "Risikoprüfung", "Limits und Order-Fingerabdruck", "check.py"),
    ("broker", "Ordervorschläge", "Lokale Tickets; keine Broker-Ausführung", "ticket.py show"),
    ("alerts", "Kursalarme", "Preis-, Stop- und Zeitalarme", "alerts.py check"),
    ("analyst", "Fundamentalanalyse", "Quartalsberichte und SEC-XBRL", "facts.py TSLA"),
    ("pelosi", "Kongress-Trades", "Öffentliche US-Handelsmeldungen", "ptr.py index --member pelosi"),
]


class Application:
    def __init__(self, data_dir, public_origin=None):
        directory = Path(data_dir).resolve()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.paper = PaperEngine(directory / "paper.sqlite3")
        self.depot = ImportStore(directory / "depot.sqlite3")
        self.csrf = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.public_origin = public_origin.rstrip("/") if public_origin else None
        if self.public_origin:
            parsed = urlsplit(self.public_origin)
            if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
                raise ValueError("public-origin muss eine reine HTTP(S)-Origin sein.")

    def dashboard(self):
        return {"paper": self.paper.snapshot(), "depot": self.depot.snapshot(),
                "proposals": self.paper.proposals(), "csrf_token": self.csrf, "demo": False,
                "market": trading_status(datetime.now(timezone.utc)),
                "skills": [{"name": "trader-" + key, "title": title, "description": description,
                            "command": "python3 trader-" + key + "/" + command}
                           for key, title, description, command in SKILLS]}

    def post(self, path, payload):
        if path == "/api/proposals":
            return self.paper.propose(payload)
        if path == "/api/paper/fill":
            if not isinstance(payload.get("proposal_id"), str):
                raise ValueError("proposal_id fehlt.")
            return self.paper.fill(payload["proposal_id"])
        if path == "/api/simulate":
            return simulate(payload)
        if path == "/api/analyze":
            return analyze(payload)
        if path == "/api/import/preview":
            content = payload.get("content")
            if not isinstance(content, str):
                raise ValueError("Importinhalt muss Text sein.")
            filename = str(payload.get("filename", "transactions.csv"))
            fmt = {".json": "json", ".jsonl": "jsonl"}.get(Path(filename).suffix.lower(), "csv")
            result = self.depot.preview(content, format=fmt,
                                        decimal_locale=payload.get("decimal_locale", "auto"),
                                        timezone=payload.get("timezone"),
                                        assume_eur=payload.get("assume_eur") is True)
            return dict(result, token=result.get("preview_id"))
        if path == "/api/import/commit":
            token = payload.get("token", payload.get("preview_id"))
            if not isinstance(token, str):
                raise ValueError("Vorschau-ID fehlt.")
            return self.depot.commit(token)
        raise LookupError("Endpunkt nicht vorhanden.")


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DayTraderLocal/1"

        def log_message(self, fmt, *args):
            # Do not log request bodies, uploaded filenames, credentials or query strings.
            logging.info("HTTP %s", args[1] if len(args) > 1 else "request")

        def _trusted_host(self):
            host = self.headers.get("Host", "")
            local = {"localhost", "127.0.0.1", "[::1]"}
            expected = {name + ":" + str(self.server.server_port) for name in local}
            if self.server.server_port == 80:
                expected |= local
            if app.public_origin:
                expected.add(urlsplit(app.public_origin).netloc)
            return host in expected

        def _headers(self, status, content_type, length, attachment=False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if attachment:
                self.send_header("Content-Disposition", 'attachment; filename="day-trader-export.json"')
            self.end_headers()

        def _json(self, status, payload, attachment=False):
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body), attachment)
            self.wfile.write(body)

        def do_GET(self):
            if not self._trusted_host():
                return self._json(403, {"error": "Host nicht freigegeben."})
            path = urlsplit(self.path).path
            try:
                with app.lock:
                    if path == "/api/dashboard":
                        return self._json(200, app.dashboard())
                    if path == "/api/export":
                        return self._json(200, {"schema_version": 1, "mode": "paper-and-readonly-depot",
                                               "paper": app.paper.snapshot(), "depot": app.depot.snapshot(),
                                               "proposals": app.paper.proposals()}, attachment=True)
                files = {"/": ("index.html", "text/html; charset=utf-8"),
                         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                         "/styles.css": ("styles.css", "text/css; charset=utf-8")}
                if path not in files:
                    return self._json(404, {"error": "Seite nicht gefunden."})
                name, content_type = files[path]
                body = (ROOT / "web" / name).read_bytes()
                self._headers(200, content_type, len(body))
                self.wfile.write(body)
            except Exception:
                logging.exception("Lokaler Lesevorgang fehlgeschlagen")
                self._json(500, {"error": "Lokale Daten konnten nicht gelesen werden."})

        def do_POST(self):
            if not self._trusted_host():
                return self._json(403, {"error": "Host nicht freigegeben."})
            origin = self.headers.get("Origin")
            allowed = {"http://" + self.headers.get("Host", "")}
            if app.public_origin:
                allowed.add(app.public_origin)
            if origin and origin not in allowed:
                return self._json(403, {"error": "Fremde Origin abgelehnt."})
            token = self.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(token, app.csrf):
                return self._json(403, {"error": "Sitzung neu laden: Sicherheitstoken fehlt oder ist abgelaufen."})
            if self.headers.get_content_type() != "application/json":
                return self._json(415, {"error": "Content-Type application/json erforderlich."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    return self._json(413, {"error": "Anfrage leer oder größer als 2 MiB."})
                payload = json.loads(self.rfile.read(size), parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Endliche Zahlen erforderlich.")))
                if not isinstance(payload, dict):
                    raise ValueError("JSON-Objekt erforderlich.")
                with app.lock:
                    result = app.post(urlsplit(self.path).path, payload)
                self._json(200, result)
            except LookupError as exc:
                self._json(404, {"error": str(exc)})
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:
                # Domain errors are human readable; unexpected errors never disclose paths or state.
                if exc.__class__.__module__.startswith("daytrader"):
                    self._json(400, {"error": str(exc)})
                else:
                    logging.exception("Lokaler Verarbeitungsschritt fehlgeschlagen")
                    self._json(500, {"error": "Verarbeitung fehlgeschlagen; lokale Serverausgabe prüfen."})

    return Handler


def create_server(data_dir, host="127.0.0.1", port=3000, public_origin=None):
    app = Application(data_dir, public_origin)
    server = ThreadingHTTPServer((host, port), handler_for(app))
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description="Deutsches Paper-Trading-Dashboard, ohne Broker-Orders")
    parser.add_argument("--data-dir", default=".local-data")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--public-origin", help="Exakte vertrauenswürdige Preview-Origin; keine zusätzliche Anmeldung")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    server = create_server(args.data_dir, args.host, args.port, args.public_origin)
    print("Paper-Trading lokal: http://%s:%s" % (args.host, server.server_port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
