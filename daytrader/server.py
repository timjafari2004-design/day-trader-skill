"""Local paper-trading HTTP application. No brokerage SDK or order transport."""
import argparse
import json
import logging
import os
import secrets
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .analysis import analyze
from .engine import PaperEngine, simulate, trading_status, decimal, instant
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
    def __init__(self, data_dir, public_origin=None, demo=False, require_auth=False, production=False):
        directory = Path(data_dir).resolve()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.demo = bool(demo)
        self.production = bool(production)
        self.directory = directory
        self.demo_service = None
        if self.demo:
            from .demo import DemoService
            if (directory / "depot.sqlite3").exists():
                raise ValueError("Vorschau benötigt ein eigenes Verzeichnis ohne Depotdaten.")
            self.demo_service = DemoService(directory)
            self.paper = self.demo_service.paper
            self.depot = None
        else:
            self.paper = PaperEngine(directory / "paper.sqlite3", initial_cash="500.00" if production else "10000.00")
            self.depot = ImportStore(directory / "depot.sqlite3")
        self.csrf = secrets.token_urlsafe(32)
        from .operations import OpsStore
        self.operations = OpsStore(directory)
        self.lock = threading.RLock()
        self.public_origin = public_origin.rstrip("/") if public_origin else None
        if self.public_origin:
            parsed = urlsplit(self.public_origin)
            if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
                raise ValueError("public-origin muss eine reine HTTP(S)-Origin sein.")
        self.auth = None
        if require_auth:
            from .auth import AuthStore
            self.auth = AuthStore(directory / "auth", secure_cookie=bool(self.public_origin and self.public_origin.startswith("https://")))

    def dashboard(self):
        if self.demo_service:
            snapshot = self.demo_service.snapshot()
            paper = {key: value for key, value in snapshot.items() if key not in
                     {"decisions", "proposals", "quote", "instrument", "clock", "scenario_step", "note"}}
            instrument = dict(snapshot.get("instrument", {}), **{k: v for k, v in snapshot.get("quote", {}).items() if k not in snapshot.get("instrument", {})})
            return {"paper": paper, "depot": {"mode": "synthetic_only", "currency": "EUR", "cash": "0.00", "positions": []},
                    "proposals": snapshot.get("proposals", []), "csrf_token": self.csrf, "demo": True,
                    "market": paper.get("market", {}), "decisions": snapshot.get("decisions", []),
                    "demo_scenario": {"clock": snapshot.get("clock"), "instruments": [instrument],
                                      "step": snapshot.get("scenario_step"), "note": "Ausschließlich erfundene Testdaten und Simulationszeit."},
                    "skills": self.skill_list(), "auth_required": bool(self.auth), "operations": self.operations_snapshot(), "tools_sandbox": True}
        depot = self.depot.snapshot()
        snapshot_path = os.environ.get("TR_SNAPSHOT_FILE") if self.production else None
        if snapshot_path and Path(snapshot_path).is_file():
            from .depot import SnapshotDepot
            try:
                depot = SnapshotDepot(snapshot_path).snapshot()
            except ValueError:
                depot["sync_error"] = "Lesesnapshot ungültig; letzte gültige Daten beim Sync prüfen."
        return {"paper": self.paper.snapshot(), "depot": depot,
                "proposals": self.paper.proposals(), "csrf_token": self.csrf, "demo": False,
                "market": trading_status(datetime.now(timezone.utc)),
                "skills": self.skill_list(), "auth_required": bool(self.auth), "operations": self.operations_snapshot(), "tools_sandbox": True}

    def operations_snapshot(self):
        state = self.operations.snapshot()
        state["mode"] = "demo" if self.demo else "production" if self.production else "local"
        state["worker_expected"] = self.production
        snapshot_path = os.environ.get("TR_SNAPSHOT_FILE") if self.production else None
        if snapshot_path:
            status_path = Path(snapshot_path).with_suffix(".status.json")
            if status_path.is_file() and status_path.stat().st_size <= 4096:
                try:
                    sync = json.loads(status_path.read_text())
                    state["status"]["trade_republic"] = {key: sync[key] for key in
                        ("state", "checked_at", "last_success", "mode", "note") if key in sync}
                except (ValueError, OSError, TypeError):
                    state["status"]["trade_republic"] = {"state": "error", "note": "Lesestatus ungültig."}
        if self.demo:
            state["settings"]["monitor_enabled"] = False
            state["settings"]["ai_enabled"] = False
            state["note"] = "Testvorschau: keine externen Daten oder API-Aufrufe. Kostenangaben sind konfigurierbare Annahmen für den eigenen Server."
        return state

    def skill_list(self):
        return [{"name": "trader-" + key, "title": title, "description": description,
                            "command": "python3 trader-" + key + "/" + command}
                           for key, title, description, command in SKILLS]

    def export(self):
        result = self.dashboard()
        for field in ("csrf_token", "skills", "auth_required"):
            result.pop(field, None)
        if self.demo_service:
            result["decisions"] = self.demo_service.export_decisions()
        return dict(result, schema_version=2, mode="synthetic-preview" if self.demo else "paper-and-readonly-depot")

    def post(self, path, payload):
        if path == "/api/settings":
            if self.demo and (payload.get("monitor_enabled") is True or payload.get("ai_enabled") is True):
                raise AccessError("Die persönliche Testvorschau erlaubt ausschließlich fiktive Daten; Live-Dienste nur im unabhängigen Produktionsbetrieb aktivieren.")
            self.operations.update_settings(payload)
            return self.operations_snapshot()
        if path == "/api/emergency-stop":
            if not isinstance(payload.get("enabled"), bool):
                raise ValueError("enabled muss true oder false sein.")
            self.operations.emergency_stop(payload["enabled"], payload.get("reason", "Manuell über die Oberfläche"))
            return self.operations_snapshot()
        if path in ("/api/proposals", "/api/paper/fill"):
            side = payload.get("side")
            if path == "/api/paper/fill":
                with self.paper._db() as db:
                    stored = db.execute("SELECT payload FROM paper_proposals WHERE id=?", (str(payload.get("proposal_id")),)).fetchone()
                side = json.loads(stored[0]).get("side") if stored else None
            self._trading_guard(side)
        if path == "/api/skills/run" and not self.demo_service:
            from .demo_skills import run_skill
            return run_skill(payload.get("skill"), payload.get("parameters", {}))
        if self.demo_service:
            if path.startswith("/api/import/"):
                raise AccessError("Echte Depotdaten und Dateiimporte sind in dieser Testvorschau gesperrt.")
            if path == "/api/proposals":
                return self.demo_service.propose(payload)
            if path == "/api/paper/fill":
                return self.demo_service.fill(payload.get("proposal_id"))
            if path == "/api/proposals/decline":
                return self.demo_service.decline(payload.get("proposal_id"), payload.get("reason", ""))
            if path == "/api/demo/step":
                if payload:
                    raise ValueError("Kursfortschritt benötigt keine Eingabedaten.")
                return self.demo_service.step()
            if path == "/api/skills/run":
                from .demo_skills import run_skill
                result = run_skill(payload.get("skill"), payload.get("parameters", {}), self.demo_service.snapshot())
                self.demo_service.record_decision("skill", {"skill": result["skill"], "result": result})
                return result
            if path == "/api/analyze":
                from .demo_skills import run_skill
                return run_skill("trader-entry", payload, self.demo_service.snapshot())
            if path == "/api/simulate":
                fields = {"returns", "bid", "ask", "quantity", "fee", "slippage_bps", "paths", "steps", "seed", "currency", "demo"}
                if set(payload) - fields:
                    raise ValueError("Nur synthetische Simulationsparameter erlaubt.")
                result = simulate(payload)
                result["synthetic"] = True
                self.demo_service.record_decision("simulation", {"parameters": payload, "result": result})
                return result
            raise LookupError("Endpunkt in der Testvorschau nicht vorhanden.")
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

    def _trading_guard(self, side=None):
        state = self.operations.snapshot()
        stop = state.get("emergency_stop", False)
        enabled = stop.get("enabled", False) if isinstance(stop, dict) else stop
        if enabled:
            raise AccessError("Not-Aus aktiv: Vorschläge und Paper-Ausführungen sind gesperrt.")
        risk = self.operations.settings()["risk"]
        for attr, key in (("fee", "fee"), ("slippage", "slippage_bps"), ("max_position", "max_position_eur"),
                          ("max_loss", "max_loss_eur"), ("max_spread", "max_spread_bps")):
            setattr(self.paper, attr, decimal(risk[key]))
        self.paper.max_quote_age = int(risk["max_quote_age_seconds"])
        now = instant(self.demo_service.snapshot()["clock"]) if self.demo_service else instant()
        today = now.astimezone(ZoneInfo("Europe/Berlin")).date()
        with self.paper._db() as db:
            realized = sum((decimal(row["realized"]) for row in db.execute("SELECT realized,at FROM paper_trades")
                            if instant(row["at"]).astimezone(ZoneInfo("Europe/Berlin")).date() == today), decimal("0"))
        remaining = decimal(risk["max_daily_loss_eur"]) + min(decimal("0"), realized)
        if remaining <= 0:
            if side != "sell":
                raise AccessError("Tagesverlustlimit erreicht: keine neuen Käufe; vorhandene Positionen können geschlossen werden.")
            remaining = self.paper.max_loss
        self.paper.max_loss = min(self.paper.max_loss, remaining)


class AccessError(ValueError):
    status = 403


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DayTraderLocal/2"

        def log_message(self, fmt, *args):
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

        def _valid_origin(self):
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            expected = app.public_origin if app.public_origin and host == urlsplit(app.public_origin).netloc else "http://" + host
            return not origin or origin == expected

        def _authenticated(self):
            return not app.auth or app.auth.authenticated(self.headers.get("Cookie", ""))

        def _headers(self, status, content_type, length, attachment=False, extra=None):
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
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def _json(self, status, payload, attachment=False, extra=None):
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body), attachment, extra)
            self.wfile.write(body)

        def _redirect(self, target):
            self._headers(303, "text/plain; charset=utf-8", 0, extra={"Location": target})

        def do_GET(self):
            if not self._trusted_host():
                return self._json(403, {"error": "Host nicht freigegeben."})
            path = urlsplit(self.path).path
            if path == "/api/health":
                return self._json(200, {"ok": True})
            if not self._authenticated() and path not in ("/login", "/login.js", "/login.css"):
                if path.startswith("/api/"):
                    return self._json(401, {"error": "Bitte zuerst anmelden."})
                return self._redirect("/login")
            try:
                with app.lock:
                    if path == "/api/dashboard":
                        result = app.dashboard()
                        if app.auth:
                            result["csrf_token"] = app.auth.csrf(self.headers.get("Cookie", ""))
                        return self._json(200, result)
                    if path == "/api/export":
                        return self._json(200, app.export(), attachment=True)
                    if path == "/api/operations":
                        return self._json(200, app.operations_snapshot())
                files = {"/": ("index.html", "text/html; charset=utf-8"),
                         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                         "/styles.css": ("styles.css", "text/css; charset=utf-8")}
                if app.auth:
                    files.update({"/login": ("login.html", "text/html; charset=utf-8"),
                                  "/login.js": ("login.js", "text/javascript; charset=utf-8"),
                                  "/login.css": ("login.css", "text/css; charset=utf-8")})
                if path not in files:
                    return self._json(404, {"error": "Seite nicht gefunden."})
                name, content_type = files[path]
                body = (ROOT / "web" / name).read_bytes()
                self._headers(200, content_type, len(body))
                self.wfile.write(body)
            except Exception:
                logging.exception("Lokaler Lesevorgang fehlgeschlagen")
                self._json(500, {"error": "Lokale Daten konnten nicht gelesen werden."})

        def _body(self, limit=MAX_BODY):
            if self.headers.get_content_type() != "application/json":
                raise HttpError(415, "Content-Type application/json erforderlich.")
            if self.headers.get("Transfer-Encoding"):
                raise HttpError(400, "Transfer-Encoding wird nicht unterstützt.")
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("Ungültige Inhaltslänge.") from None
            if not 0 < size <= limit:
                raise HttpError(413, "Anfrage leer oder zu groß.")
            self.connection.settimeout(10)
            payload = json.loads(self.rfile.read(size), parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Endliche Zahlen erforderlich.")))
            if not isinstance(payload, dict):
                raise ValueError("JSON-Objekt erforderlich.")
            return payload

        def do_POST(self):
            if not self._trusted_host():
                return self._json(403, {"error": "Host nicht freigegeben."})
            if not self._valid_origin():
                return self._json(403, {"error": "Fremde Origin abgelehnt."})
            path = urlsplit(self.path).path
            try:
                if path == "/api/login" and app.auth:
                    payload = self._body(4096)
                    if set(payload) != {"code"}:
                        raise ValueError("Nur der Vorschau-Zugangscode wird benötigt.")
                    token = app.auth.login(payload.get("code"), self.client_address[0])
                    return self._json(200, {"ok": True}, extra={"Set-Cookie": app.auth.cookie(token)})
                if not self._authenticated():
                    return self._json(401, {"error": "Bitte zuerst anmelden."})
                token = self.headers.get("X-CSRF-Token", "")
                csrf = app.auth.csrf(self.headers.get("Cookie", "")) if app.auth else app.csrf
                if not secrets.compare_digest(token, csrf):
                    return self._json(403, {"error": "Sitzung neu laden: Sicherheitstoken fehlt oder ist abgelaufen."})
                payload = self._body()
                if path == "/api/logout" and app.auth:
                    return self._json(200, {"ok": True}, extra={"Set-Cookie": app.auth.logout(self.headers.get("Cookie", ""))})
                with app.lock:
                    result = app.post(path, payload)
                self._json(200, result)
            except Exception as exc:
                if hasattr(exc, "status"):
                    self._json(exc.status, {"error": str(exc)})
                elif isinstance(exc, LookupError):
                    self._json(404, {"error": str(exc)})
                elif isinstance(exc, (ValueError, TypeError, ArithmeticError)):
                    self._json(400, {"error": str(exc)})
                elif exc.__class__.__module__.startswith("daytrader"):
                    self._json(400, {"error": str(exc)})
                else:
                    logging.exception("Lokaler Verarbeitungsschritt fehlgeschlagen")
                    self._json(500, {"error": "Verarbeitung fehlgeschlagen; lokale Serverausgabe prüfen."})

    return Handler


class HttpError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def create_server(data_dir, host="127.0.0.1", port=3000, public_origin=None, demo=False, require_auth=False, production=False):
    if demo and production:
        raise ValueError("Demo und Produktionsmodus sind getrennte Betriebsarten.")
    if host not in ("127.0.0.1", "localhost", "::1"):
        if not ((demo or production) and require_auth and public_origin and public_origin.startswith("https://")):
            raise ValueError("Server-Start erfordert --demo oder --production, --require-auth und eine HTTPS-Origin.")
    app = Application(data_dir, public_origin, demo=demo, require_auth=require_auth, production=production)
    server = ThreadingHTTPServer((host, port), handler_for(app))
    server.daemon_threads = True
    server.application = app
    return server


def main():
    parser = argparse.ArgumentParser(description="Deutsches Paper-Trading-Dashboard, ohne Broker-Orders")
    parser.add_argument("--data-dir", default=".local-data")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--public-origin", help="Exakte vertrauenswürdige HTTPS-Preview-Origin")
    parser.add_argument("--demo", action="store_true", help="Nur fiktive Testdaten und dauerhaftes virtuelles 500-EUR-Konto")
    parser.add_argument("--production", action="store_true", help="Unabhängiger Betrieb mit 500-EUR-Paper-Konto und separatem Lesedepot")
    parser.add_argument("--require-auth", action="store_true", help="Eigene Vorschau-Anmeldung zwingend aktivieren")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    server = create_server(args.data_dir, args.host, args.port, args.public_origin,
                           demo=args.demo, require_auth=args.require_auth, production=args.production)
    print("Paper-Trading lokal: http://%s:%s" % (args.host, server.server_port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
