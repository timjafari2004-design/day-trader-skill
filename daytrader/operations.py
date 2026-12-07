"""Durable local monitoring settings, kill switch and conservative AI budget.

No network client or order transport is present. API costs are operator-set
estimates, never an authoritative provider invoice.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from .engine import decimal, money

DEFAULT_SETTINGS = {
    "watchlist": ["SAP.DE", "SIE.DE", "ALV.DE"], "monitor_enabled": True,
    "poll_seconds": 300, "ai_enabled": False, "ai_model": "gpt-4.1-mini",
    "ai_daily_budget_usd": "0.05", "ai_max_calls_day": 4,
    "ai_input_usd_per_million": "0.40", "ai_output_usd_per_million": "1.60",
    "server_monthly_eur": "5.00", "domain_monthly_eur": "1.00",
    "backup_monthly_eur": "0.00", "fx_eur_per_usd": "0.95",
    "risk": {"max_position_eur": "500.00", "max_loss_eur": "25.00",
             "max_daily_loss_eur": "25.00", "max_spread_bps": "100",
             "fee": "1.00", "slippage_bps": "0", "max_quote_age_seconds": 120},
}


class OperationsError(ValueError):
    """Invalid configuration or an exhausted operational budget."""


def _now():
    return datetime.now(timezone.utc)


def _json(value, max_bytes=16384):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):
        raise OperationsError("Gültige endliche JSON-Daten erforderlich") from None
    if len(encoded.encode("utf-8")) > max_bytes:
        raise OperationsError("Datenumfang überschreitet das zulässige Limit")
    return encoded


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise OperationsError(f"{label}: ganze Zahl zwischen {low} und {high} erforderlich")
    return value


def _amount(value, low, high, label, places=None):
    result = decimal(value, label)
    if not Decimal(str(low)) <= result <= Decimal(str(high)):
        raise OperationsError(f"{label}: Wert außerhalb des zulässigen Bereichs")
    if places is not None and result != result.quantize(Decimal(1).scaleb(-places)):
        raise OperationsError(f"{label}: höchstens {places} Nachkommastellen erlaubt")
    return result


def _usd(value):
    value = _amount(value, 0, 1000000, "USD-Kosten")
    return format(value.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP), ".8f")


def _validate_settings(settings):
    result = json.loads(_json(settings))
    if set(result) != set(DEFAULT_SETTINGS):
        raise OperationsError("Unbekannte oder fehlende Einstellungen")
    watchlist = result["watchlist"]
    if not isinstance(watchlist, list) or not 1 <= len(watchlist) <= 10:
        raise OperationsError("Watchlist muss 1 bis 10 Börsensymbole enthalten")
    normalized = []
    for symbol in watchlist:
        if not isinstance(symbol, str) or (not re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,11}", symbol) or ".." in symbol):
            raise OperationsError("Watchlist enthält ein ungültiges Börsensymbol; keine URLs oder Zugangsdaten verwenden")
        symbol = symbol.upper()
        if symbol not in normalized:
            normalized.append(symbol)
    result["watchlist"] = normalized
    for field in ("monitor_enabled", "ai_enabled"):
        if type(result[field]) is not bool:
            raise OperationsError(f"{field}: true oder false erforderlich")
    result["poll_seconds"] = _integer(result["poll_seconds"], 60, 86400, "Abfrageintervall")
    result["ai_max_calls_day"] = _integer(result["ai_max_calls_day"], 0, 1000, "KI-Aufrufe pro Tag")
    model = result["ai_model"]
    if model not in ("gpt-4.1-mini", "gpt-4o-mini"):
        raise OperationsError("Erlaubte Modelle: gpt-4.1-mini und gpt-4o-mini; Kostenraten beim Wechsel prüfen")
    for field in ("ai_daily_budget_usd", "server_monthly_eur", "domain_monthly_eur", "backup_monthly_eur"):
        result[field] = money(_amount(result[field], 0, 10000, field, places=2))
    for field in ("ai_input_usd_per_million", "ai_output_usd_per_million"):
        result[field] = format(_amount(result[field], "0.000001", 10000, field, places=6), "f")
    result["fx_eur_per_usd"] = format(_amount(result["fx_eur_per_usd"], "0.000001", 100, "Wechselkurs", places=6), "f")
    risk = result["risk"]
    if not isinstance(risk, dict) or set(risk) != set(DEFAULT_SETTINGS["risk"]):
        raise OperationsError("Unbekannte oder fehlende Risikoeinstellungen")
    for field in ("max_position_eur", "max_loss_eur", "max_daily_loss_eur"):
        risk[field] = money(_amount(risk[field], "0.01", 1000000, field, places=2))
    risk["fee"] = money(_amount(risk["fee"], 0, 1000, "Transaktionsgebühr", places=2))
    risk["max_spread_bps"] = format(_amount(risk["max_spread_bps"], "0.01", 10000, "Spreadlimit", places=4), "f")
    risk["slippage_bps"] = format(_amount(risk["slippage_bps"], 0, 1000, "Slippage", places=4), "f")
    risk["max_quote_age_seconds"] = _integer(risk["max_quote_age_seconds"], 1, 3600, "Maximales Kursalter")
    return result


class OpsStore:
    """Shared SQLite state for one or more web/worker processes."""
    def __init__(self, data_dir):
        directory = Path(data_dir).resolve()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / "runtime.sqlite3"
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS ops_settings(id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ops_emergency(id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, reason TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ops_status(component TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ops_suggestions(id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL, dedupe_key TEXT);
            CREATE TABLE IF NOT EXISTS ops_reservations(id TEXT PRIMARY KEY, day TEXT NOT NULL, amount_usd TEXT NOT NULL, cache_key TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(day,cache_key));
            CREATE TABLE IF NOT EXISTS ops_costs(id TEXT PRIMARY KEY, provider TEXT NOT NULL, amount_usd TEXT NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, note TEXT NOT NULL, at TEXT NOT NULL, reservation_id TEXT UNIQUE);
            """)
            db.execute("BEGIN IMMEDIATE")
            if "dedupe_key" not in {row[1] for row in db.execute("PRAGMA table_info(ops_suggestions)")}:
                db.execute("ALTER TABLE ops_suggestions ADD COLUMN dedupe_key TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ops_suggestions_dedupe ON ops_suggestions(dedupe_key)")
            db.execute("INSERT OR IGNORE INTO ops_settings VALUES(1,?)", (_json(_validate_settings(DEFAULT_SETTINGS)),))
            db.execute("INSERT OR IGNORE INTO ops_emergency VALUES(1,0,'',?)", (_now().isoformat(),))
        os.chmod(self.path, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _settings(db):
        return json.loads(db.execute("SELECT payload FROM ops_settings WHERE id=1").fetchone()[0])

    def settings(self):
        with self._db() as db:
            return self._settings(db)

    def update_settings(self, partial):
        if not isinstance(partial, dict) or set(partial) - set(DEFAULT_SETTINGS):
            raise OperationsError("Unbekannte Einstellungen oder kein JSON-Objekt")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            settings = self._settings(db)
            for key, value in partial.items():
                if key == "risk":
                    if not isinstance(value, dict) or set(value) - set(DEFAULT_SETTINGS["risk"]):
                        raise OperationsError("Unbekannte Risikoeinstellungen")
                    settings["risk"].update(value)
                else:
                    settings[key] = value
            settings = _validate_settings(settings)
            db.execute("UPDATE ops_settings SET payload=? WHERE id=1", (_json(settings),))
        return settings

    def emergency_stop(self, enabled, reason=""):
        if type(enabled) is not bool or not isinstance(reason, str) or len(reason) > 2000:
            raise OperationsError("Not-Aus benötigt einen booleschen Zustand und höchstens 2000 Zeichen Begründung")
        now = _now().isoformat()
        with self._db() as db:
            db.execute("UPDATE ops_emergency SET enabled=?,reason=?,updated_at=? WHERE id=1", (int(enabled), reason, now))
        return {"enabled": enabled, "reason": reason, "updated_at": now}

    def set_status(self, component, payload):
        if not isinstance(component, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", component) or not isinstance(payload, dict):
            raise OperationsError("Status benötigt einen gültigen Komponentennamen und ein JSON-Objekt")
        encoded, now = _json(payload), _now().isoformat()
        with self._db() as db:
            db.execute("INSERT INTO ops_status VALUES(?,?,?) ON CONFLICT(component) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at", (component, encoded, now))
        return dict(payload, updated_at=now)

    def add_suggestion(self, payload):
        if not isinstance(payload, dict):
            raise OperationsError("Vorschlag muss ein JSON-Objekt sein")
        encoded, suggestion_id, now = _json(payload), uuid.uuid4().hex, _now().isoformat()
        key = payload.get("dedupe_key")
        if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", key)):
            raise OperationsError("Vorschlags-Deduplizierung benötigt einen SHA-256-Hash")
        key = key.lower() if key else None
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if key:
                existing = db.execute("SELECT id,payload,created_at FROM ops_suggestions WHERE dedupe_key=?", (key,)).fetchone()
                if existing:
                    return {"id": existing["id"], "created_at": existing["created_at"],
                            "payload": json.loads(existing["payload"]), "deduplicated": True}
            db.execute("INSERT INTO ops_suggestions(id,payload,created_at,dedupe_key) VALUES(?,?,?,?)", (suggestion_id, encoded, now, key))
            db.execute("DELETE FROM ops_suggestions WHERE rowid NOT IN (SELECT rowid FROM ops_suggestions ORDER BY rowid DESC LIMIT 100)")
        return {"id": suggestion_id, "created_at": now, "payload": payload}

    @staticmethod
    def _usage(db, day, provider="openai"):
        costs = db.execute("SELECT c.amount_usd,c.reservation_id FROM ops_costs c LEFT JOIN ops_reservations r ON r.id=c.reservation_id WHERE COALESCE(r.day,substr(c.at,1,10))=? AND c.provider=?", (day, provider)).fetchall()
        amount = sum((decimal(row["amount_usd"]) for row in costs), Decimal(0))
        direct_calls = sum(row["reservation_id"] is None for row in costs)
        reservations = db.execute("SELECT amount_usd,status FROM ops_reservations WHERE day=?", (day,)).fetchall() if provider == "openai" else []
        reserved = sum((decimal(row["amount_usd"]) for row in reservations if row["status"] == "pending"), Decimal(0))
        return {"date": day, "calls": direct_calls + len(reservations), "amount_usd": _usd(amount),
                "reserved_usd": _usd(reserved), "committed_usd": _usd(amount + reserved)}

    @staticmethod
    def _usage_limits(usage, settings):
        return dict(usage, remaining_calls=max(0, settings["ai_max_calls_day"] - usage["calls"]),
                    remaining_budget_usd=_usd(max(Decimal(0), decimal(settings["ai_daily_budget_usd"]) - decimal(usage["committed_usd"]))))

    def usage_today(self, provider="openai"):
        with self._db() as db:
            return self._usage_limits(self._usage(db, _now().date().isoformat(), provider), self._settings(db))

    def reserve_ai_call(self, estimated_usd, cache_key=None):
        estimate = decimal(_usd(estimated_usd))
        if estimate <= 0:
            raise OperationsError("Positive maximale KI-Kostenschätzung erforderlich")
        if cache_key is not None and (not isinstance(cache_key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", cache_key)):
            raise OperationsError("Cache-Schlüssel muss ein SHA-256-Hash sein")
        cache_key = cache_key.lower() if cache_key else None
        now, reservation_id = _now(), uuid.uuid4().hex
        day = now.date().isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            settings = self._settings(db)
            emergency = db.execute("SELECT enabled FROM ops_emergency WHERE id=1").fetchone()[0]
            if emergency:
                raise OperationsError("Not-Aus aktiv: keine KI-Aufrufe")
            if not settings["ai_enabled"]:
                raise OperationsError("KI-Aufrufe sind deaktiviert")
            usage = self._usage(db, day)
            if usage["calls"] >= settings["ai_max_calls_day"]:
                raise OperationsError("Tägliches KI-Aufruflimit erreicht")
            if decimal(usage["committed_usd"]) + estimate > decimal(settings["ai_daily_budget_usd"]):
                raise OperationsError("Tägliches KI-Kostenbudget würde überschritten")
            try:
                db.execute("INSERT INTO ops_reservations VALUES(?,?,?,?,?,?)", (reservation_id, day, _usd(estimate), cache_key, "pending", now.isoformat()))
            except sqlite3.IntegrityError:
                raise OperationsError("Dieser Inhalt wurde heute bereits für einen KI-Aufruf reserviert") from None
        return {"id": reservation_id, "day": day, "amount_usd": _usd(estimate)}

    def record_cost(self, provider, amount_usd, input_tokens=0, output_tokens=0, note="", reservation_id=None, success=True):
        if not isinstance(provider, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", provider):
            raise OperationsError("Ungültiger Kostenanbieter")
        amount = _usd(amount_usd)
        input_tokens = _integer(input_tokens, 0, 100000000, "Eingabe-Tokens")
        output_tokens = _integer(output_tokens, 0, 100000000, "Ausgabe-Tokens")
        if not isinstance(note, str) or len(note) > 2000 or type(success) is not bool:
            raise OperationsError("Ungültige Kostennotiz oder Status")
        if reservation_id is not None and (not isinstance(reservation_id, str) or not re.fullmatch(r"[a-f0-9]{32}", reservation_id)):
            raise OperationsError("Ungültige KI-Reservierungs-ID")
        now, cost_id = _now().isoformat(), uuid.uuid4().hex
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if reservation_id is not None:
                row = db.execute("SELECT status FROM ops_reservations WHERE id=?", (str(reservation_id),)).fetchone()
                if provider != "openai" or row is None or row["status"] != "pending":
                    raise OperationsError("KI-Reservierung fehlt oder wurde bereits abgeschlossen")
                db.execute("UPDATE ops_reservations SET status=? WHERE id=?", ("completed" if success else "failed", str(reservation_id)))
            db.execute("INSERT INTO ops_costs VALUES(?,?,?,?,?,?,?,?)", (cost_id, provider, amount, input_tokens, output_tokens, note, now, reservation_id))
        return {"id": cost_id, "provider": provider, "amount_usd": amount, "input_tokens": input_tokens,
                "output_tokens": output_tokens, "note": note, "at": now, "reservation_id": reservation_id}

    def finish_ai_call(self, reservation_id, actual_usd, input_tokens=0, output_tokens=0, note="", success=True):
        if reservation_id is None:
            raise OperationsError("KI-Reservierungs-ID erforderlich")
        return self.record_cost("openai", actual_usd, input_tokens, output_tokens, note, reservation_id=reservation_id, success=success)

    reserve_ai_budget = reserve_ai_call
    finish_ai_budget = finish_ai_call

    def snapshot(self):
        now = _now()
        with self._db() as db:
            db.execute("BEGIN")
            settings = self._settings(db)
            emergency = dict(db.execute("SELECT enabled,reason,updated_at FROM ops_emergency WHERE id=1").fetchone())
            emergency["enabled"] = bool(emergency["enabled"])
            status = {row["component"]: dict(json.loads(row["payload"]), updated_at=row["updated_at"]) for row in db.execute("SELECT * FROM ops_status")}
            suggestions = [{"id": row["id"], "created_at": row["created_at"], "payload": json.loads(row["payload"])} for row in db.execute("SELECT * FROM ops_suggestions ORDER BY rowid DESC LIMIT 100")]
            usage = self._usage_limits(self._usage(db, now.date().isoformat()), settings)
            month_rows = db.execute("SELECT c.provider,c.amount_usd FROM ops_costs c LEFT JOIN ops_reservations r ON r.id=c.reservation_id WHERE substr(COALESCE(r.day,c.at),1,7)=?", (now.strftime("%Y-%m"),)).fetchall()
            month = sum((decimal(row["amount_usd"]) for row in month_rows if row["provider"] == "openai"), Decimal(0))
            other_month = sum((decimal(row["amount_usd"]) for row in month_rows if row["provider"] != "openai"), Decimal(0))
            pending_month = sum((decimal(row[0]) for row in db.execute("SELECT amount_usd FROM ops_reservations WHERE status='pending' AND substr(day,1,7)=?", (now.strftime("%Y-%m"),))), Decimal(0))
        fixed = sum((decimal(settings[field]) for field in ("server_monthly_eur", "domain_monthly_eur", "backup_monthly_eur")), Decimal(0))
        fx = decimal(settings["fx_eur_per_usd"])
        monthly_budget = decimal(settings["ai_daily_budget_usd"]) * 31 if settings["ai_enabled"] else Decimal(0)
        costs = {"daily_ai": usage, "month": now.strftime("%Y-%m"), "ai_month_usd": _usd(month),
                 "fixed_monthly_eur": money(fixed), "ai_month_eur": money(month * fx),
                 "current_month_total_eur": money(fixed + (month + other_month) * fx),
                 "other_api_month_usd": _usd(other_month), "ai_month_reserved_usd": _usd(pending_month),
                 "ai_month_budget_usd": _usd(monthly_budget), "maximum_monthly_eur": money(fixed + (other_month + max(month + pending_month, monthly_budget)) * fx),
                 "fx_eur_per_usd": settings["fx_eur_per_usd"],
                 "note": "Konfigurierte Kostenschätzung: Fixkosten plus erfasste KI-Kosten. 31-Tage-Budgetgrenze, ohne Steuern; keine Providerrechnung. Offene Reservierungen bleiben nach Neustarts vorsorglich gebunden."}
        return {"settings": settings, "emergency_stop": emergency, "status": status, "suggestions": suggestions, "costs": costs}
