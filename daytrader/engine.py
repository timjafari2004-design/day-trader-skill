"""EUR paper ledger and guarded, manually reviewable order proposals.

Only Python's standard library is used. This module has no broker or network
client. Quotes are supplied explicitly; a proposal is never a real order.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sqlite3
import uuid
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

CENT = Decimal("0.01")
ZERO = Decimal("0")
BERLIN = ZoneInfo("Europe/Berlin")


class TradingError(ValueError):
    """A rejected operation that may safely be shown to the user."""


def decimal(value, label="Zahl"):
    if isinstance(value, bool) or value is None:
        raise TradingError(f"{label}: gültige endliche Zahl erforderlich")
    raw = str(value)
    if len(raw) > 128:
        raise TradingError(f"{label}: Zahlendarstellung zu lang")
    try:
        result = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise TradingError(f"{label}: gültige Zahl erforderlich") from None
    if not result.is_finite():
        raise TradingError(f"{label}: Zahl außerhalb des zulässigen Bereichs")
    # Check exponents before arithmetic: context rounding on a malicious large
    # exponent can itself overflow even though Decimal parsing is cheap.
    min_exponent = -64 if isinstance(value, Decimal) else -12
    if not min_exponent <= result.as_tuple().exponent <= 12:
        raise TradingError(f"{label}: zu viele Nachkommastellen oder Exponent außerhalb des Limits")
    if result.copy_abs() > Decimal("1e12"):
        raise TradingError(f"{label}: Zahl außerhalb des zulässigen Bereichs")
    return result


def money(value):
    return format(decimal(value).quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def number(value):
    return format(decimal(value).normalize(), "f")


def valid_isin(value):
    """ISO 6166 format plus the expanded-letter Luhn check digit."""
    if not isinstance(value, str) or len(value) != 12:
        return False
    if not (value[:2].isascii() and value[:2].isalpha() and value[:2].isupper()):
        return False
    if not all(c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" for c in value[2:-1]) or value[-1] not in "0123456789":
        return False
    digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in value)
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (2 if i % 2 else 1)
        total += n // 10 + n % 10
    return total % 10 == 0


def instant(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise TradingError("Zeitstempel muss ISO-8601 mit Zeitzone sein") from None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise TradingError("Zeitstempel muss eine Zeitzone enthalten")
    return value.astimezone(timezone.utc)


def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def xetra_holidays(year):
    easter = _easter(year)
    return {date(year, 1, 1), easter - timedelta(days=2), easter + timedelta(days=1),
            date(year, 5, 1), date(year, 12, 24), date(year, 12, 25),
            date(year, 12, 26), date(year, 12, 31)}


@dataclass(frozen=True)
class TradingCalendar:
    """A venue-specific schedule; unknown years and venues are closed.

    Defaults model regular Xetra sessions, not Trade Republic's LS Exchange.
    Operators must add exceptional closures to holidays. There is no claim of
    a live exchange-calendar feed. Custom schedules require explicit years.
    """
    venue: str = "XETRA"
    timezone: str = "Europe/Berlin"
    opens: time = time(9, 0)
    closes: time = time(17, 30)
    years: tuple = (2025, 2026, 2027)
    holidays: frozenset | None = None

    def closed_dates(self):
        if self.holidays is not None:
            return self.holidays
        return frozenset(d for year in self.years for d in xetra_holidays(year))


def trading_status(now=None, calendar=None, venue=None):
    cal = calendar or TradingCalendar()
    local = instant(now).astimezone(ZoneInfo(cal.timezone))
    reason = "Handelszeit"
    opened = True
    if venue is not None and venue != cal.venue:
        opened, reason = False, "Handelsplatz nicht konfiguriert"
    elif local.year not in cal.years:
        opened, reason = False, "Handelskalender für dieses Jahr nicht konfiguriert"
    elif local.weekday() >= 5:
        opened, reason = False, "Wochenende"
    elif local.date() in cal.closed_dates():
        opened, reason = False, "Handelsfreier Tag"
    elif not cal.opens <= local.time().replace(tzinfo=None) < cal.closes:
        opened, reason = False, "Außerhalb der Handelszeit"
    return {"open": opened, "reason": reason, "venue": cal.venue,
            "timezone": cal.timezone, "local_time": local.isoformat(),
            "opens": cal.opens.strftime("%H:%M"), "closes": cal.closes.strftime("%H:%M"),
            "calendar_note": "Konfigurierter Regelkalender; Sonderaussetzungen manuell ergänzen."}


def _quote(payload, now, max_age_seconds):
    if payload.get("currency") != "EUR":
        raise TradingError("Nur explizite EUR-Kurse erlaubt; Fremdwährungen erst mit dokumentiertem Wechselkurs umrechnen")
    bid, ask = decimal(payload.get("bid"), "Geldkurs"), decimal(payload.get("ask"), "Briefkurs")
    if not ZERO < bid <= ask:
        raise TradingError("Geld- und Briefkurs müssen positiv sein; Briefkurs darf nicht unter Geldkurs liegen")
    timestamp = instant(payload.get("quote_at")) if payload.get("quote_at") else None
    if timestamp is None:
        raise TradingError("Kurszeitpunkt fehlt")
    age = (now - timestamp).total_seconds()
    if age < -5:
        raise TradingError("Kurszeitpunkt liegt in der Zukunft")
    if age > max_age_seconds:
        raise TradingError(f"Kurs veraltet: maximal {max_age_seconds} Sekunden zulässig")
    return bid, ask, timestamp


class PaperEngine:
    """SQLite-backed long-only paper account, separated from real portfolios."""
    def __init__(self, db_path, initial_cash="10000.00", fee="1.00", slippage_bps="0",
                 max_position_eur="5000", max_loss_eur="100", max_spread_bps="100",
                 max_quote_age_seconds=120, calendar=None):
        self.db_path = str(db_path)
        if self.db_path == ":memory:":
            raise TradingError("Dateibasierte SQLite-Datenbank erforderlich")
        self.initial_cash = decimal(money(decimal(initial_cash, "Startkapital")))
        raw_fee = decimal(fee, "Gebühr")
        if raw_fee < 0:
            raise TradingError("Gebühr darf nicht negativ sein")
        self.fee = decimal(money(raw_fee))
        self.slippage = decimal(slippage_bps, "Slippage")
        self.max_position = decimal(max_position_eur, "Positionslimit")
        self.max_loss = decimal(max_loss_eur, "Verlustlimit")
        self.max_spread = decimal(max_spread_bps, "Spreadlimit")
        self.max_quote_age = int(max_quote_age_seconds)
        self.calendar = calendar or TradingCalendar()
        if self.initial_cash <= 0 or self.fee < 0 or not 0 <= self.slippage <= 1000:
            raise TradingError("Ungültige Kontoeinstellungen")
        if min(self.max_position, self.max_loss, self.max_spread) <= 0 or self.max_quote_age <= 0:
            raise TradingError("Limits müssen positiv sein")
        path = Path(self.db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_account (id INTEGER PRIMARY KEY CHECK(id=1), cash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_flows (id INTEGER PRIMARY KEY, amount TEXT NOT NULL, at TEXT NOT NULL, note TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_proposals (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_trades (id TEXT PRIMARY KEY, proposal_id TEXT UNIQUE NOT NULL, isin TEXT NOT NULL, name TEXT NOT NULL, side TEXT NOT NULL, quantity TEXT NOT NULL, price TEXT NOT NULL, fee TEXT NOT NULL, gross TEXT NOT NULL, realized TEXT NOT NULL, at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_lots (id INTEGER PRIMARY KEY, isin TEXT NOT NULL, name TEXT NOT NULL, quantity TEXT NOT NULL, cost TEXT NOT NULL, price TEXT NOT NULL, at TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            created = db.execute("INSERT OR IGNORE INTO paper_account VALUES(1, ?)", (money(self.initial_cash),)).rowcount
            if created:
                db.execute("INSERT INTO paper_flows(amount,at,note) VALUES(?,?,?)",
                           (money(self.initial_cash), instant().isoformat(), "Paper-Startkapital"))
        os.chmod(path, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _holdings(self, db):
        positions = {}
        for row in db.execute("SELECT * FROM paper_lots ORDER BY at,id"):
            key = row["isin"]
            if key not in positions:
                positions[key] = {"isin": key, "name": row["name"], "quantity": ZERO, "cost": ZERO,
                                  "last_price": decimal(row["price"])}
            positions[key]["quantity"] += decimal(row["quantity"])
            positions[key]["cost"] += decimal(row["cost"])
            positions[key]["last_price"] = decimal(row["price"])
        return positions

    def _validate(self, payload, now, db):
        if not isinstance(payload, dict):
            raise TradingError("Ordervorschlag muss ein Objekt sein")
        if payload.get("mode", "paper") != "paper" or payload.get("paper", True) is not True:
            raise TradingError("Ausschließlich Paper Trading erlaubt")
        isin = str(payload.get("isin", "")).strip().upper()
        if not valid_isin(isin):
            raise TradingError("Ungültige ISIN einschließlich Prüfziffer")
        side = payload.get("side")
        if side not in ("buy", "sell"):
            raise TradingError("Richtung muss buy oder sell sein")
        qty = decimal(payload.get("quantity"), "Stückzahl")
        if qty <= 0 or qty.as_tuple().exponent < -6:
            raise TradingError("Stückzahl muss positiv sein, maximal sechs Nachkommastellen")
        status = trading_status(now, self.calendar, payload.get("venue", ""))
        if not status["open"]:
            raise TradingError(status["reason"])
        bid, ask, quote_at = _quote(payload, now, self.max_quote_age)
        spread_bps = (ask - bid) / ((bid + ask) / 2) * 10000
        if spread_bps > self.max_spread:
            raise TradingError("Spread überschreitet das konfigurierte Limit")
        price = (ask * (1 + self.slippage / 10000) if side == "buy" else bid * (1 - self.slippage / 10000))
        price = price.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        gross, fee = decimal(money(qty * price)), decimal(money(self.fee))
        if price <= 0 or gross <= 0:
            raise TradingError("Preis und Gegenwert müssen nach Rundung positiv sein")
        cash = decimal(db.execute("SELECT cash FROM paper_account WHERE id=1").fetchone()[0])
        holdings = self._holdings(db)
        held = holdings.get(isin, {}).get("quantity", ZERO)
        risk = None
        if side == "buy":
            stop, target = decimal(payload.get("stop"), "Stop"), decimal(payload.get("target"), "Ziel")
            if not ZERO < stop < bid <= ask < target or target <= price:
                raise TradingError("Kauf erfordert 0 < Stop < Geldkurs ≤ Briefkurs < Ziel")
            risk = qty * (price - stop * (1 - self.slippage / 10000)) + fee * 2
            if risk > self.max_loss:
                raise TradingError("Geplanter Verlust einschließlich Gebühren überschreitet das Limit")
            if gross + fee > cash:
                raise TradingError("Nicht genügend Paper-Guthaben; Margin ist ausgeschlossen")
            if (held + qty) * price > self.max_position:
                raise TradingError("Positionslimit überschritten")
        else:
            stop = target = None
            if qty > held:
                raise TradingError("Nicht genügend Stücke; Leerverkäufe sind ausgeschlossen")
            if gross < fee:
                raise TradingError("Verkaufserlös deckt die Gebühr nicht")
        return {"isin": isin, "name": str(payload.get("name", isin))[:150], "side": side,
                "quantity": number(qty), "currency": "EUR", "venue": self.calendar.venue,
                "bid": number(bid), "ask": number(ask), "quote_at": quote_at.isoformat(),
                "price": number(price), "gross": money(gross), "fee": money(fee),
                "cash_change": money(-(gross + fee) if side == "buy" else gross - fee),
                "spread_bps": number(spread_bps.quantize(Decimal("0.01"))),
                "spread_cost": money(qty * (ask - bid) / 2),
                "slippage_bps": number(self.slippage), "stop": number(stop) if stop else None,
                "target": number(target) if target else None, "planned_loss": money(risk) if risk else None,
                "mode": "paper", "note": "Nur Simulation oder manuelle Ausführung. Stop-Ausführung ist nicht garantiert."}

    def propose(self, payload, now=None):
        now = instant(now)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            p = self._validate(payload, now, db)
            fp = hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            proposal_id = uuid.uuid4().hex
            p.update(id=proposal_id, fingerprint=fp, created_at=now.isoformat(), status="proposed")
            db.execute("INSERT INTO paper_proposals VALUES(?,?,?,?,?)",
                       (proposal_id, fp, json.dumps(p, ensure_ascii=False), now.isoformat(), "proposed"))
        return p

    def proposals(self):
        with self._db() as db:
            rows = db.execute("SELECT payload,status FROM paper_proposals ORDER BY created_at DESC,rowid DESC LIMIT 100").fetchall()
        return [dict(json.loads(r["payload"]), status=r["status"]) for r in rows]

    def fill(self, proposal_id, now=None):
        now = instant(now)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM paper_proposals WHERE id=?", (str(proposal_id),)).fetchone()
            if row is None:
                raise TradingError("Ordervorschlag nicht gefunden")
            if row["status"] != "proposed":
                raise TradingError("Dieser Vorschlag wurde bereits simuliert")
            p = json.loads(row["payload"])
            signed = {k: v for k, v in p.items() if k not in ("id", "fingerprint", "created_at", "status")}
            digest = hashlib.sha256(json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if digest != row["fingerprint"] or p.get("fingerprint") != digest:
                raise TradingError("Ordervorschlag wurde verändert: neuen Vorschlag erstellen")
            # Revalidate quote age, venue, cash, position and current risk policy.
            fresh = self._validate(p, now, db)
            for key in ("price", "fee", "gross", "cash_change", "stop", "target"):
                if fresh[key] != p[key]:
                    raise TradingError("Konfiguration geändert: neuen Vorschlag erstellen")
            qty, price, fee, gross = map(decimal, (p["quantity"], p["price"], p["fee"], p["gross"]))
            realized = ZERO
            if p["side"] == "buy":
                db.execute("INSERT INTO paper_lots(isin,name,quantity,cost,price,at) VALUES(?,?,?,?,?,?)",
                           (p["isin"], p["name"], number(qty), money(gross + fee), number(price), now.isoformat()))
            else:
                left, basis = qty, ZERO
                for lot in db.execute("SELECT * FROM paper_lots WHERE isin=? ORDER BY at,id", (p["isin"],)).fetchall():
                    if left <= 0:
                        break
                    lot_qty, lot_cost = decimal(lot["quantity"]), decimal(lot["cost"])
                    taken = min(left, lot_qty)
                    # Allocate cents; an exhausted lot always relieves its entire cost.
                    relieved = lot_cost if taken == lot_qty else decimal(money(lot_cost * taken / lot_qty))
                    basis += relieved
                    left -= taken
                    if taken == lot_qty:
                        db.execute("DELETE FROM paper_lots WHERE id=?", (lot["id"],))
                    else:
                        db.execute("UPDATE paper_lots SET quantity=?, cost=? WHERE id=?",
                                   (number(lot_qty - taken), money(lot_cost - relieved), lot["id"]))
                realized = gross - fee - basis
            cash = decimal(db.execute("SELECT cash FROM paper_account WHERE id=1").fetchone()[0])
            db.execute("UPDATE paper_account SET cash=? WHERE id=1", (money(cash + decimal(p["cash_change"])),))
            execution_id = uuid.uuid4().hex
            db.execute("INSERT INTO paper_trades VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (execution_id, p["id"], p["isin"], p["name"], p["side"], p["quantity"],
                        p["price"], p["fee"], p["gross"], money(realized), now.isoformat()))
            db.execute("UPDATE paper_proposals SET status='filled' WHERE id=?", (p["id"],))
        return {"execution_id": execution_id, "proposal_id": p["id"], "mode": "paper",
                "realized_pnl": money(realized), "snapshot": self.snapshot(now=now)}

    def cash_flow(self, amount, note="Paper-Ein-/Auszahlung", now=None):
        amount = decimal(money(amount))
        if amount == 0:
            raise TradingError("Ein-/Auszahlung darf nicht null sein")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            cash = decimal(db.execute("SELECT cash FROM paper_account WHERE id=1").fetchone()[0])
            if cash + amount < 0:
                raise TradingError("Auszahlung übersteigt Paper-Guthaben")
            db.execute("UPDATE paper_account SET cash=? WHERE id=1", (money(cash + amount),))
            db.execute("INSERT INTO paper_flows(amount,at,note) VALUES(?,?,?)",
                       (money(amount), instant(now).isoformat(), str(note)[:150]))
        return self.snapshot(now=now)

    def snapshot(self, quotes=None, now=None):
        now, quotes = instant(now), quotes or {}
        with self._db() as db:
            db.execute("BEGIN")
            cash = decimal(db.execute("SELECT cash FROM paper_account WHERE id=1").fetchone()[0])
            positions, total_value, unrealized = [], ZERO, ZERO
            for p in self._holdings(db).values():
                mark, mark_status = p["last_price"], "Letzter Paper-Kaufkurs, kein aktueller Marktwert"
                quote = quotes.get(p["isin"])
                if quote:
                    try:
                        mark, _, _ = _quote(quote, now, self.max_quote_age)
                        mark_status = "Aktueller Geldkurs (EUR)"
                    except TradingError as exc:
                        mark_status = f"Ersatzbewertung zum Kaufkurs: {exc}"
                value = decimal(money(p["quantity"] * mark))
                pnl = value - p["cost"]
                total_value += value
                unrealized += pnl
                positions.append({"isin": p["isin"], "name": p["name"], "quantity": number(p["quantity"]),
                                  "cost_basis": money(p["cost"]), "average_cost": number(p["cost"] / p["quantity"]),
                                  "price": number(mark), "value": money(value), "unrealized_pnl": money(pnl),
                                  "valuation_note": mark_status, "currency": "EUR"})
            trades = [dict(r) for r in db.execute("SELECT * FROM paper_trades ORDER BY at,id")]
            flows = [dict(r) for r in db.execute("SELECT * FROM paper_flows ORDER BY at,id")]
        net_flows = sum((decimal(f["amount"]) for f in flows), ZERO)
        contributions = sum((max(ZERO, decimal(f["amount"])) for f in flows), ZERO)
        fees = sum((decimal(t["fee"]) for t in trades), ZERO)
        realized = sum((decimal(t["realized"]) for t in trades), ZERO)
        equity = cash + total_value
        pnl = equity - net_flows
        return {"mode": "paper", "currency": "EUR", "cash": money(cash), "equity": money(equity),
                "positions_value": money(total_value), "positions": positions, "trades": trades[-200:],
                "cash_flows": flows, "as_of": now.isoformat(), "market": trading_status(now, self.calendar),
                "performance": {"realized_pnl": money(realized), "unrealized_pnl": money(unrealized),
                                "total_pnl": money(pnl), "fees": money(fees), "net_contributions": money(net_flows),
                                "return_on_contributions_pct": number((pnl / contributions * 100).quantize(CENT)) if contributions else None,
                                "return_note": "Gewinn / kumulierte positive Einzahlungen; keine zeitgewichtete Rendite. Offene Positionen ggf. Ersatzbewertung."}}


def simulate(payload):
    """Seeded bootstrap of supplied returns, with bid/ask, fees and slippage.

    It deliberately does not manufacture historical data or guarantee results.
    Returns are close-to-close fractions (0.01 means +1%). Intraday stop/target
    ordering is unknowable from these returns; stops/targets are not modelled.
    """
    if not isinstance(payload, dict):
        raise TradingError("Simulationsparameter müssen ein Objekt sein")
    returns = payload.get("returns")
    if not isinstance(returns, list) or not 2 <= len(returns) <= 10000:
        raise TradingError("Mindestens zwei, maximal 10000 historische Renditen erforderlich")
    returns = [float(decimal(v, "Rendite")) for v in returns]
    if any(not -1 < r <= 10 for r in returns):
        raise TradingError("Renditen müssen größer als -1 und höchstens 10 sein")
    integer_values = []
    for key, default in (("paths", 1000), ("steps", 20), ("seed", 19)):
        value = decimal(payload.get(key, default), key)
        if value != value.to_integral_value():
            raise TradingError("Pfade, Schritte und Seed müssen ganze Zahlen sein")
        integer_values.append(int(value))
    paths, steps, seed = integer_values
    if not 10 <= paths <= 10000 or not 1 <= steps <= 252 or paths * steps > 1000000:
        raise TradingError("Simulation zu groß: 10-10000 Pfade, 1-252 Schritte, maximal eine Million Ziehungen")
    bid, ask = decimal(payload.get("bid"), "Geldkurs"), decimal(payload.get("ask"), "Briefkurs")
    quantity = decimal(payload.get("quantity", "1"), "Stückzahl")
    fee, slippage = decimal(payload.get("fee", "1"), "Gebühr"), decimal(payload.get("slippage_bps", "0"), "Slippage")
    if payload.get("currency", "EUR") != "EUR" or not 0 < bid <= ask or quantity <= 0 or fee < 0 or not 0 <= slippage <= 1000:
        raise TradingError("Ungültige EUR-Simulationsparameter")
    rng = random.Random(seed)
    costs = quantity * ask * (1 + slippage / 10000) + fee
    outcomes = []
    for _ in range(paths):
        price = float(bid)
        for _ in range(steps):
            price *= 1 + rng.choice(returns)
        pnl = quantity * Decimal(str(price)) * (1 - slippage / 10000) - fee - costs
        outcomes.append(pnl)
    outcomes.sort()
    def quantile(q):
        index = (len(outcomes) - 1) * q
        low, high = math.floor(index), math.ceil(index)
        weight = Decimal(str(index - low))
        return outcomes[low] * (1 - weight) + outcomes[high] * weight
    return {"mode": "paper", "currency": "EUR", "seed": seed, "paths": paths, "steps": steps,
            "sample_size": len(returns), "initial_cost": money(costs),
            "p05": money(quantile(.05)), "median": money(quantile(.5)), "p95": money(quantile(.95)),
            "mean_pnl": money(sum(outcomes) / paths),
            "profit_probability_pct": number((Decimal(sum(p > 0 for p in outcomes)) / paths * 100).quantize(CENT)),
            "fee_round_trip": money(fee * 2), "slippage_bps": number(slippage),
            "note": "Bootstrap-Simulation aus gelieferten Renditen, keine Prognose. Unabhängige Ziehungen; keine Intrabar-Stops, Steuern oder Sonderereignisse."}
