"""Persistent fictional EUR trading scenario, isolated from real depot data.

A simulated weekday clock supplies the engine with genuinely in-session test
inputs at any wall-clock time. The real engine's checks remain active.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import threading
import uuid

from .engine import (PaperEngine, TradingCalendar, TradingError, decimal,
                     instant, money, trading_status, valid_isin)

START = "2026-12-07T10:00:00+00:00"
PRICES = ("25.00", "25.80", "26.50", "25.90", "24.70", "23.80", "24.60",
          "26.10", "27.00", "26.20", "24.40", "25.00")
DECISIONS_LIMIT = 200


def _fictional_isin():
    prefix = "ZZ000000001"
    return next(prefix + str(check) for check in range(10) if valid_isin(prefix + str(check)))


INSTRUMENT = {"isin": _fictional_isin(), "name": "Demo Solar (fiktiv)",
              "currency": "EUR", "venue": "DEMO", "fictional": True}


class DemoService:
    """One persistent 500-EUR virtual account and a deterministic quote series.

    All state is stored in demo-paper.sqlite3, never the imported-depot DB.
    Browser payloads cannot choose a real ISIN, course, venue, or timestamp.
    """
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "demo-paper.sqlite3"
        self.lock = threading.RLock()
        self.calendar = TradingCalendar(venue="DEMO", years=tuple(range(2026, 2037)))
        self.paper = PaperEngine(self.path, initial_cash="500.00", fee="1.00",
                                 max_position_eur="500", calendar=self.calendar)
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS demo_meta (
                id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL,
                scenario_step INTEGER NOT NULL, clock TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS demo_proposal_meta (
                proposal_id TEXT PRIMARY KEY, scenario_step INTEGER NOT NULL,
                reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS demo_decisions (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, at TEXT NOT NULL,
                scenario_step INTEGER NOT NULL, payload TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            first = db.execute("SELECT amount FROM paper_flows ORDER BY id LIMIT 1").fetchone()
            if first is None or decimal(first[0]) != Decimal("500.00"):
                raise TradingError("Demo-Datenbank hat nicht das erforderliche Startkapital von 500 EUR")
            db.execute("INSERT OR IGNORE INTO demo_meta VALUES(1,1,0,?)", (START,))
            meta = db.execute("SELECT version FROM demo_meta WHERE id=1").fetchone()
            if meta[0] != 1:
                raise TradingError("Unbekannte Demo-Datenversion")
        self._sync_decisions()

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _state(self):
        with self._db() as db:
            row = db.execute("SELECT scenario_step,clock FROM demo_meta WHERE id=1").fetchone()
        return row["scenario_step"], row["clock"]

    def quote(self):
        step, clock = self._state()
        mid = decimal(PRICES[step % len(PRICES)])
        return dict(INSTRUMENT, bid=money(mid - Decimal("0.05")), ask=money(mid + Decimal("0.05")),
                    quote_at=clock, midpoint=money(mid), source="Fiktive deterministische Testkurse")

    def _sync_decisions(self):
        """Recover ledger events after interruption between ledger and log writes."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT p.*,m.scenario_step,m.reason FROM paper_proposals p LEFT JOIN demo_proposal_meta m ON m.proposal_id=p.id LEFT JOIN demo_decisions d ON d.id='proposal:'||p.id WHERE d.id IS NULL").fetchall():
                payload = json.loads(row["payload"])
                payload["reason"] = row["reason"] or "Fiktiver manueller Vorschlag"
                db.execute("INSERT OR IGNORE INTO demo_decisions VALUES(?,?,?,?,?)",
                           ("proposal:" + row["id"], "proposal", row["created_at"],
                            row["scenario_step"] or 0, json.dumps(payload, ensure_ascii=False)))
            for row in db.execute("SELECT t.*,m.scenario_step,m.reason FROM paper_trades t LEFT JOIN demo_proposal_meta m ON m.proposal_id=t.proposal_id LEFT JOIN demo_decisions d ON d.id='fill:'||t.id WHERE d.id IS NULL").fetchall():
                payload = {key: row[key] for key in ("id", "proposal_id", "isin", "name", "side", "quantity", "price", "fee", "gross", "realized")}
                payload["reason"] = row["reason"] or "Fiktive manuelle Paper-Ausführung"
                db.execute("INSERT OR IGNORE INTO demo_decisions VALUES(?,?,?,?,?)",
                           ("fill:" + row["id"], "fill", row["at"], row["scenario_step"] or 0,
                            json.dumps(payload, ensure_ascii=False)))

    @staticmethod
    def _summary_payload(payload):
        """Small journal view; full calculation inputs/results stay in SQLite."""
        keys = {"reason", "proposal_id", "side", "quantity", "realized", "message", "skill",
                "action", "note", "name", "isin", "price", "fee", "gross", "status", "id", "currency"}
        result_keys = {"skill", "title", "summary", "synthetic", "currency", "mode", "source",
                       "p05", "median", "p95", "mean_pnl", "profit_probability_pct", "initial_cost",
                       "fee_round_trip", "paths", "steps", "seed", "sample_size", "note"}
        def compact(value):
            return value[:2000] if isinstance(value, str) else value
        def scalars(source, allowed):
            return {key: compact(value) for key, value in source.items()
                    if key in allowed and isinstance(value, (str, int, float, bool, type(None)))}
        summary = scalars(payload, keys)
        if isinstance(payload.get("result"), dict):
            summary["result"] = scalars(payload["result"], result_keys)
        return summary

    def export_decisions(self):
        """Return the complete journal with full payloads, oldest first.

        This explicit export does not have the dashboard's 200-row/summary cap.
        No stored result or input is altered by the lightweight journal view.
        """
        with self.lock:
            self._sync_decisions()
            with self._db() as db:
                rows = [dict(row) for row in db.execute("SELECT * FROM demo_decisions ORDER BY rowid")]
            for event in rows:
                event["payload"] = json.loads(event["payload"])
            return rows

    def snapshot(self, include_decision_payloads=False):
        with self.lock:
            self._sync_decisions()
            step, clock = self._state()
            quote = self.quote()
            paper = self.paper.snapshot({INSTRUMENT["isin"]: quote}, now=clock)
            with self._db() as db:
                meta = {row["proposal_id"]: dict(row) for row in db.execute("SELECT * FROM demo_proposal_meta")}
                decisions_total = db.execute("SELECT COUNT(*) FROM demo_decisions").fetchone()[0]
                decisions = [dict(row) for row in db.execute("SELECT * FROM demo_decisions ORDER BY rowid DESC LIMIT ?", (DECISIONS_LIMIT,))]
            for event in decisions:
                payload = json.loads(event["payload"])
                summary = self._summary_payload(payload)
                event["payload"] = payload if include_decision_payloads else summary
                event["details_in_export"] = payload != summary
                result = summary.get("result", {})
                if result.get("summary"):
                    event["summary"] = result["summary"]
            proposals = self.paper.proposals()
            for p in proposals:
                record = meta.get(p["id"], {})
                p["reason"] = record.get("reason", "")
                p["scenario_step"] = record.get("scenario_step")
                if p["status"] == "proposed" and record.get("scenario_step") != step:
                    p["status"] = "expired"
                    p["status_note"] = "Demo-Kurs weitergeschaltet; neuen Vorschlag erstellen"
            return dict(paper, demo=True, fictional=True, initial_cash="500.00", quote=quote,
                        instrument=dict(INSTRUMENT), clock=clock, scenario_step=step,
                        proposals=proposals, decisions=decisions, decisions_total=decisions_total,
                        decisions_limit=DECISIONS_LIMIT, decisions_summary=not include_decision_payloads,
                        note="Nur fiktive Testdaten und 500 EUR Paper-Startkapital. Die gespeicherte Simulationszeit ist vom echten Datum getrennt.")

    def propose(self, payload):
        if not isinstance(payload, dict):
            raise TradingError("Demo-Vorschlag muss ein Objekt sein")
        allowed = {"side", "quantity", "stop", "target", "reason"}
        if set(payload) - allowed:
            raise TradingError("Demo akzeptiert nur Richtung, Stückzahl, Stop, Ziel und Begründung; Instrument und Kurse sind serverseitig fiktiv")
        with self.lock:
            step, clock = self._state()
            quote = self.quote()
            side = payload.get("side")
            reason = payload.get("reason", "Manuell gewählter fiktiver Paper-Trade")
            if not isinstance(reason, str) or len(reason) > 2000:
                raise TradingError("Begründung muss Text mit höchstens 2000 Zeichen sein")
            # For buys, explicit stop/target remain mandatory. Neither defaults nor
            # the fictional market data bypass the engine's risk controls.
            data = dict(quote, side=side, quantity=payload.get("quantity"),
                        stop=payload.get("stop"), target=payload.get("target"), mode="paper")
            proposal = self.paper.propose(data, now=clock)
            with self._db() as db:
                db.execute("INSERT INTO demo_proposal_meta VALUES(?,?,?)", (proposal["id"], step, reason))
            self._sync_decisions()
            return dict(proposal, reason=reason, scenario_step=step, demo=True, fictional=True)

    def fill(self, proposal_id):
        with self.lock:
            step, clock = self._state()
            with self._db() as db:
                row = db.execute("SELECT scenario_step FROM demo_proposal_meta WHERE proposal_id=?", (str(proposal_id),)).fetchone()
            if row is None:
                raise TradingError("Demo-Vorschlag nicht gefunden")
            if row[0] != step:
                raise TradingError("Demo-Kurs hat sich geändert: neuen Vorschlag erstellen")
            result = self.paper.fill(proposal_id, now=clock)
            self._sync_decisions()
            result["snapshot"] = self.snapshot()
            result["demo"] = True
            return result

    def decline(self, proposal_id, reason="Manuell verworfen"):
        if not isinstance(reason, str) or len(reason) > 2000:
            raise TradingError("Begründung muss Text mit höchstens 2000 Zeichen sein")
        with self.lock:
            step, clock = self._state()
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT status FROM paper_proposals WHERE id=?", (str(proposal_id),)).fetchone()
                if row is None or row[0] != "proposed":
                    raise TradingError("Nur offene Demo-Vorschläge können verworfen werden")
                db.execute("UPDATE paper_proposals SET status='declined' WHERE id=?", (str(proposal_id),))
                db.execute("INSERT INTO demo_decisions VALUES(?,?,?,?,?)",
                           ("decline:" + str(proposal_id), "decline", clock, step,
                            json.dumps({"proposal_id": proposal_id, "reason": reason}, ensure_ascii=False)))
            return self.snapshot()

    def step(self):
        with self.lock:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT scenario_step,clock FROM demo_meta WHERE id=1").fetchone()
                candidate = instant(row["clock"]) + timedelta(minutes=1)
                # Advance the synthetic scenario to an actual open minute on its
                # declared calendar; do not turn off trading_status validation.
                for _ in range(8 * 24 * 60):
                    if trading_status(candidate, self.calendar, "DEMO")["open"]:
                        break
                    candidate += timedelta(minutes=1)
                else:
                    raise TradingError("Demo-Kalender ausgeschöpft oder länger als eine Woche geschlossen")
                step, clock = row["scenario_step"] + 1, candidate.isoformat()
                db.execute("UPDATE demo_meta SET scenario_step=?,clock=? WHERE id=1", (step, clock))
                db.execute("INSERT INTO demo_decisions VALUES(?,?,?,?,?)",
                           ("step:" + str(step), "step", clock, step,
                            json.dumps({"message": "Fiktive Kursreihe um einen Schritt weitergeschaltet"}, ensure_ascii=False)))
            return self.snapshot()

    def record_decision(self, kind, payload):
        if not isinstance(kind, str) or not 1 <= len(kind) <= 80 or not isinstance(payload, dict):
            raise TradingError("Entscheidung benötigt Typ und ein JSON-Objekt")
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError):
            raise TradingError("Entscheidung muss gültige endliche JSON-Daten enthalten") from None
        if len(encoded.encode("utf-8")) > 500000:
            raise TradingError("Entscheidung größer als 500 kB")
        with self.lock:
            step, clock = self._state()
            decision_id = uuid.uuid4().hex
            with self._db() as db:
                db.execute("INSERT INTO demo_decisions VALUES(?,?,?,?,?)", (decision_id, kind, clock, step, encoded))
            return {"id": decision_id, "kind": kind, "at": clock, "scenario_step": step, "payload": payload}
