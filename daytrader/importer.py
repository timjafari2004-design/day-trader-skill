"""Offline transaction import. No authentication, sockets or broker dependencies."""
from __future__ import annotations

import csv
from contextlib import contextmanager
import hashlib
import io
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone as utc_timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CENT = Decimal('0.01')
ZERO = Decimal('0')
MAX_ROWS = 20000
MAX_BYTES = 5 * 1024 * 1024


class ImportError(ValueError):
    """Invalid or ambiguous account data; no partial import is performed."""


def valid_isin(value: str) -> bool:
    if not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', value):
        return False
    digits = ''.join(str(ord(c) - 55) if c.isalpha() else c for c in value)
    return sum((int(c) * (2 if i % 2 else 1)) // 10 +
               (int(c) * (2 if i % 2 else 1)) % 10
               for i, c in enumerate(reversed(digits))) % 10 == 0


def decimal_value(value, locale='auto', default=None) -> Decimal:
    """Parse bounded decimal input; ambiguous grouping requires explicit locale."""
    if value is None or value == '':
        if default is not None:
            return default
        raise ImportError('Zahl fehlt')
    if isinstance(value, bool):
        raise ImportError('Boolesche Werte sind keine Beträge')
    text = str(value).strip().replace('\u00a0', '').replace('\u202f', '')
    if len(text) > 60 or not re.fullmatch(r'[+-]?[0-9]+(?:[.,][0-9]+)*', text):
        raise ImportError('Ungültige Dezimalzahl: ' + text[:60])
    if locale not in ('auto', 'de', 'en'):
        raise ImportError('Dezimalformat muss auto, de oder en sein')
    # Native JSON numbers are already unambiguous; strings use the selected locale.
    if isinstance(value, (int, float, Decimal)):
        normalized = text
    elif locale == 'de':
        if not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?', text):
            raise ImportError('Zahl passt nicht zum deutschen Dezimalformat')
        normalized = text.replace('.', '').replace(',', '.')
    elif locale == 'en':
        if not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?', text):
            raise ImportError('Zahl passt nicht zum englischen Dezimalformat')
        normalized = text.replace(',', '')
    else:
        if '.' in text and ',' in text:
            return decimal_value(value, 'de' if text.rfind(',') > text.rfind('.') else 'en')
        sep = ',' if ',' in text else '.' if '.' in text else None
        if sep and text.count(sep) == 1 and len(text.rsplit(sep, 1)[1]) == 3:
            raise ImportError('Mehrdeutige Zahl ' + text + ': Dezimalformat de/en explizit wählen')
        if sep and text.count(sep) > 1:
            raise ImportError('Gruppierung ohne explizites Dezimalformat nicht erlaubt')
        normalized = text.replace(',', '.')
    try:
        result = Decimal(normalized)
    except InvalidOperation as exc:
        raise ImportError('Ungültige Zahl') from exc
    if not result.is_finite() or abs(result) > Decimal('1000000000000') or result.as_tuple().exponent < -12:
        raise ImportError('Zahl außerhalb des unterstützten Bereichs (max. 12 Nachkommastellen)')
    return result


def money(value: Decimal) -> str:
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), 'f')


def number(value: Decimal) -> str:
    return format(value.normalize(), 'f')


def parse_date(value, zone=None) -> str:
    if not isinstance(value, str) or len(value) > 60:
        raise ImportError('Datum muss ein ISO-8601-Text sein')
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        try:
            dt = datetime.strptime(value, '%d.%m.%Y %H:%M:%S')
        except ValueError as exc:
            raise ImportError('Datum ungültig; ISO-8601 mit Zeitzone verwenden') from exc
    if dt.tzinfo is None:
        if not zone:
            raise ImportError('Datum ohne Offset: ursprüngliche Exportzeitzone explizit angeben')
        try:
            tz = ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ImportError('Unbekannte IANA-Zeitzone') from exc
        first, second = dt.replace(tzinfo=tz, fold=0), dt.replace(tzinfo=tz, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise ImportError('Mehrdeutige oder nicht existierende Sommerzeit-Uhrzeit: ISO-Offset erforderlich')
        dt = first
        if dt.astimezone(utc_timezone.utc).astimezone(tz).replace(tzinfo=None) != dt.replace(tzinfo=None):
            raise ImportError('Nicht existierende lokale Uhrzeit')
    return dt.astimezone(utc_timezone.utc).isoformat().replace('+00:00', 'Z')


HEADER = {
    'datum': 'date', 'date': 'date', 'typ': 'type', 'type': 'type',
    'wert': 'value', 'value': 'value', 'notiz': 'note', 'note': 'note',
    'isin': 'isin', 'isin2': 'isin2', 'stück': 'quantity', 'shares': 'quantity',
    'quantity': 'quantity', 'stück2': 'quantity2', 'shares2': 'quantity2',
    'gebühren': 'fee', 'fees': 'fee', 'fee': 'fee', 'steuern': 'tax',
    'taxes': 'tax', 'tax': 'tax', 'kurs': 'price', 'price': 'price',
    'betrag': 'cash', 'cash': 'cash', 'währung': 'currency', 'currency': 'currency',
    'name': 'name', 'id': 'id', 'einstandskurs': 'unit_cost', 'unit_cost': 'unit_cost',
}
TYPES = {
    'buy': 'buy', 'kauf': 'buy', 'sell': 'sell', 'verkauf': 'sell',
    'deposit': 'deposit', 'einlage': 'deposit', 'einzahlung': 'deposit',
    'removal': 'withdrawal', 'withdrawal': 'withdrawal', 'entnahme': 'withdrawal', 'auszahlung': 'withdrawal',
    'dividend': 'dividend', 'dividende': 'dividend', 'interest': 'interest', 'zinsen': 'interest',
    'fees': 'fees', 'gebühren': 'fees', 'taxes': 'taxes', 'steuern': 'taxes',
    'fees_refund': 'fees_refund', 'fees refund': 'fees_refund', 'gebührenerstattung': 'fees_refund',
    'tax_refund': 'tax_refund', 'tax refund': 'tax_refund', 'steuerrückerstattung': 'tax_refund',
    'interest_charge': 'interest_charge', 'interest charge': 'interest_charge', 'zinsbelastung': 'interest_charge',
    'transfer_in': 'transfer_in', 'transfer (inbound)': 'transfer_in', 'umbuchung (eingang)': 'transfer_in',
    'transfer_out': 'transfer_out', 'transfer (outbound)': 'transfer_out', 'umbuchung (ausgang)': 'transfer_out',
}


def normalize_row(raw, *, decimal_locale='auto', timezone=None, assume_eur=False):
    if not isinstance(raw, dict):
        raise ImportError('Jede Buchung muss ein Objekt sein')
    row = {}
    for key, value in raw.items():
        if key is None:
            raise ImportError('Mehr Werte als CSV-Spalten')
        key = str(key).strip().lower()
        if key not in HEADER:
            raise ImportError('Unbekannte Spalte: ' + key[:60])
        canonical = HEADER[key]
        if canonical in row:
            raise ImportError('Doppelte Spalte: ' + canonical)
        row[canonical] = value
    kind = TYPES.get(str(row.get('type', '')).strip().lower())
    if not kind:
        raise ImportError('Nicht unterstützte Buchungsart: ' + str(row.get('type', ''))[:60])
    if row.get('isin2') or row.get('quantity2'):
        raise ImportError('Kapitalmaßnahmen/zweites Wertpapier werden nicht automatisch importiert')
    currency = str(row.get('currency') or ('EUR' if assume_eur else '')).upper().strip()
    if currency != 'EUR':
        raise ImportError('Nur bestätigte EUR-Buchungen unterstützt; Währung EUR angeben bzw. EUR-Annahme bestätigen')
    dt = parse_date(row.get('date'), timezone)
    isin = str(row.get('isin') or '').strip().upper()
    if isin and not valid_isin(isin):
        raise ImportError('ISIN-Prüfziffer ungültig: ' + isin[:20])
    securities = kind in ('buy', 'sell', 'transfer_in', 'transfer_out')
    if securities and not isin:
        raise ImportError('Wertpapierbuchung benötigt eine gültige ISIN')
    def dec(key, default=ZERO):
        return decimal_value(row.get(key), decimal_locale, default)
    qty, fee, tax = dec('quantity'), dec('fee'), dec('tax')
    if qty < 0 or fee < 0 or tax < 0 or (securities and qty <= 0):
        raise ImportError('Stückzahl muss positiv, Gebühren und Steuern müssen nichtnegativ sein')
    if not securities and kind not in ('dividend', 'interest') and (fee or tax):
        raise ImportError('Kostenfelder bei reiner Kontobuchung nicht erlaubt; Netto-Cashflow genügt')
    if not securities and kind not in ('dividend', 'interest') and qty:
        raise ImportError('Stückzahl bei reiner Kontobuchung nicht erlaubt')
    for amount in (fee, tax):
        if amount != amount.quantize(CENT):
            raise ImportError('EUR-Gebühren/Steuern benötigen höchstens zwei Nachkommastellen')
    supplied_cash = row.get('cash') if row.get('cash') not in (None, '') else row.get('value')
    cash = decimal_value(supplied_cash, decimal_locale) if supplied_cash not in (None, '') else None
    if cash is not None and cash != cash.quantize(CENT):
        raise ImportError('EUR-Cashflow benötigt höchstens zwei Nachkommastellen')
    price = dec('price')
    unit_cost = dec('unit_cost')
    if price < 0 or unit_cost < 0:
        raise ImportError('Kurs darf nicht negativ sein')
    if kind in ('transfer_in', 'transfer_out'):
        if fee or tax or (cash is not None and cash != 0):
            raise ImportError('Wertpapierübertrag benötigt Cashflow 0; Kosten separat buchen')
        if kind == 'transfer_in' and unit_cost <= 0:
            raise ImportError('Eingehender Übertrag benötigt bekannten Einstandskurs unit_cost; pytr liefert ihn nicht')
        cash = ZERO
    elif kind in ('buy', 'sell'):
        if cash is not None and price == 0:
            gross = -cash - fee - tax if kind == 'buy' else cash + fee + tax
            if gross <= 0:
                raise ImportError('Netto-Cashflow deckt Gebühren/Steuern nicht oder hat falsches Vorzeichen')
            price = gross / qty
        if price <= 0:
            raise ImportError('Kauf/Verkauf benötigt Kurs oder Netto-Cashflow')
        expected = -(qty * price + fee + tax) if kind == 'buy' else qty * price - fee - tax
        if cash is not None and abs(cash - expected) > Decimal('0.005'):
            raise ImportError('Netto-Cashflow widerspricht Stückzahl, Kurs und Kosten')
        cash = expected.quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        if cash is None:
            raise ImportError('Kontobuchung benötigt signierten Netto-Cashflow')
        if price or unit_cost:
            raise ImportError('Kurs bei Kontobuchung nicht erlaubt')
    if kind in ('buy', 'withdrawal', 'fees', 'taxes', 'interest_charge') and cash >= 0:
        raise ImportError('Diese Buchungsart benötigt einen negativen Netto-Cashflow')
    if kind in ('sell', 'deposit', 'dividend', 'interest', 'fees_refund', 'tax_refund') and cash <= 0:
        raise ImportError('Diese Buchungsart benötigt einen positiven Netto-Cashflow')
    external_id = str(row.get('id') or '').strip()
    if len(external_id) > 200:
        raise ImportError('Buchungs-ID zu lang')
    normalized = dict(date=dt, type=kind, isin=isin, name=str(row.get('name') or row.get('note') or isin)[:500],
                      quantity=number(qty), price=number(price), fee=money(fee), tax=money(tax),
                      cash=money(cash), currency='EUR', unit_cost=number(unit_cost))
    identity = dict(normalized, external_id=external_id) if external_id else normalized
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    normalized['id'] = external_id or digest
    normalized['fingerprint'] = digest
    return normalized


def parse_transactions(content, format='csv', **options):
    if not isinstance(content, str) or len(content.encode('utf-8')) > MAX_BYTES:
        raise ImportError('Import muss UTF-8-Text mit maximal 5 MiB sein')
    content = content.lstrip('\ufeff')
    if format == 'csv':
        header = content.splitlines()[0] if content.strip() else ''
        delimiter = ';' if ';' in header else ','
        reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ImportError('Leere oder doppelte CSV-Spalten')
        rows = list(reader)
    elif format == 'json':
        try:
            parsed = json.loads(content, parse_float=Decimal)
        except (ValueError, TypeError) as exc:
            raise ImportError('Ungültiges JSON') from exc
        rows = parsed.get('transactions') if isinstance(parsed, dict) else parsed
    elif format == 'jsonl':
        try:
            rows = [json.loads(line, parse_float=Decimal) for line in content.splitlines() if line.strip()]
        except ValueError as exc:
            raise ImportError('Ungültiges JSONL') from exc
    else:
        raise ImportError('Format muss csv, json oder jsonl sein')
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise ImportError('Import benötigt 1 bis 20.000 Buchungen')
    transactions, errors = [], []
    for i, row in enumerate(rows, 1):
        try:
            transactions.append(normalize_row(row, **options))
        except (ImportError, ValueError, TypeError) as exc:
            errors.append({'row': i, 'message': str(exc)})
    return transactions, errors


def build_snapshot(transactions):
    """Replay complete history with FIFO cost basis, never fabricate live quotes."""
    cash, flows, realized, income, fees, taxes = (ZERO for _ in range(6))
    positions = {}
    ordered = sorted(transactions, key=lambda x: (datetime.fromisoformat(x['date'].replace('Z', '+00:00')), x.get('_sequence', 0)))
    for row in ordered:
        kind, isin = row['type'], row['isin']
        amount, qty, price = (Decimal(row[k]) for k in ('cash', 'quantity', 'price'))
        fee, tax = Decimal(row['fee']), Decimal(row['tax'])
        cash += amount
        fees += fee + (-amount if kind == 'fees' else ZERO)
        taxes += tax + (-amount if kind == 'taxes' else ZERO)
        if cash < 0:
            raise ImportError('Unvollständige Historie: negativer Cashbestand bei ' + row['date'] + '; fehlende Einlage zuerst importieren')
        if kind in ('deposit', 'withdrawal'):
            flows += amount
        if kind in ('dividend', 'interest', 'fees_refund', 'tax_refund'):
            income += amount
        if kind in ('buy', 'sell', 'transfer_in', 'transfer_out'):
            pos = positions.setdefault(isin, dict(isin=isin, name=row['name'], lots=[], mark=price, as_of=row['date']))
            pos['name'], pos['as_of'] = row['name'], row['date']
            if price > 0:
                pos['mark'] = price
            if kind in ('buy', 'transfer_in'):
                cost = -amount if kind == 'buy' else qty * Decimal(row['unit_cost'])
                pos['lots'].append([qty, cost])
                if kind == 'transfer_in':
                    flows += cost
                    if not pos['mark']:
                        pos['mark'] = Decimal(row['unit_cost'])
            else:
                available = sum((lot[0] for lot in pos['lots']), ZERO)
                if qty > available:
                    raise ImportError('Unvollständige Historie: Verkauf/Übertrag übersteigt Bestand für ' + isin)
                remaining, basis = qty, ZERO
                for lot in pos['lots']:
                    take = min(remaining, lot[0])
                    cost = lot[1] * take / lot[0] if lot[0] else ZERO
                    lot[0] -= take
                    lot[1] -= cost
                    remaining -= take
                    basis += cost
                pos['lots'] = [lot for lot in pos['lots'] if lot[0] > 0]
                if kind == 'sell':
                    realized += amount - basis
                else:
                    flows -= basis
    result, value, cost = [], ZERO, ZERO
    for pos in positions.values():
        quantity = sum((x[0] for x in pos['lots']), ZERO)
        if not quantity:
            continue
        basis = sum((x[1] for x in pos['lots']), ZERO)
        marked = quantity * pos['mark']
        value += marked
        cost += basis
        result.append(dict(isin=pos['isin'], name=pos['name'], quantity=number(quantity),
                           cost_basis=money(basis), average_cost=number(basis / quantity),
                           price=number(pos['mark']), market_value=money(marked),
                           unrealized_pnl=money(marked - basis), as_of=pos['as_of'],
                           price_source='historical_import', live_quote=False))
    return dict(mode='read_only_import', currency='EUR', cash=money(cash), positions=result,
                market_value=money(value), equity=money(cash + value), net_contributions=money(flows),
                realized_pnl=money(realized), unrealized_pnl=money(value - cost), income=money(income),
                total_pnl=money(cash + value - flows), fees=money(fees), taxes=money(taxes),
                transaction_count=len(ordered), transactions=[{k:v for k,v in r.items() if k != '_sequence'} for r in ordered],
                valuation_note='Historische Ausführungskurse, keine aktuellen Depotkurse. Vollständige Historie erforderlich.')


class ImportStore:
    """Separate offline depot ledger. It never modifies the paper trading account."""
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS imported_transactions (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                fingerprint TEXT UNIQUE NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS import_previews (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, errors TEXT NOT NULL,
                committed INTEGER NOT NULL DEFAULT 0);''')
        Path(path).chmod(0o600)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _rows(db):
        result = []
        for seq, payload in db.execute('SELECT seq,payload FROM imported_transactions ORDER BY seq'):
            row = json.loads(payload)
            row['_sequence'] = seq
            result.append(row)
        return result

    def snapshot(self):
        with self._connect() as db:
            return build_snapshot(self._rows(db))

    def preview(self, content, format='csv', decimal_locale='auto', timezone=None, assume_eur=False):
        rows, errors = parse_transactions(content, format, decimal_locale=decimal_locale,
                                          timezone=timezone, assume_eur=assume_eur)
        duplicates, fresh = 0, []
        with self._connect() as db:
            known = self._rows(db)
            ids = {r['id']: r['fingerprint'] for r in known}
            fingerprints = {r['fingerprint'] for r in known}
            for row in rows:
                if row['id'] in ids and ids[row['id']] != row['fingerprint']:
                    errors.append({'row': row['id'], 'message': 'Buchungs-ID existiert mit anderem Inhalt'})
                elif row['fingerprint'] in fingerprints:
                    duplicates += 1
                else:
                    fresh.append(row)
                    ids[row['id']] = row['fingerprint']
                    fingerprints.add(row['fingerprint'])
            if not errors:
                try:
                    build_snapshot(known + [dict(r, _sequence=len(known)+i+1) for i,r in enumerate(fresh)])
                except ImportError as exc:
                    errors.append({'row': None, 'message': str(exc)})
            preview_id = uuid.uuid4().hex
            db.execute('INSERT INTO import_previews(id,payload,errors) VALUES (?,?,?)',
                       (preview_id, json.dumps(fresh, ensure_ascii=False), json.dumps(errors, ensure_ascii=False)))
            # Bound stored previews: they may contain sensitive account data.
            db.execute('DELETE FROM import_previews WHERE rowid NOT IN (SELECT rowid FROM import_previews ORDER BY rowid DESC LIMIT 30)')
        return dict(preview_id=preview_id, transactions=fresh, duplicates=duplicates, errors=errors,
                    can_commit=not errors and bool(fresh), warnings=[
                        'pytr-Zeitstempel und EUR-Annahme müssen zum Originalexport passen.',
                        'Identische Buchungen ohne externe ID werden anhand des Inhalts dedupliziert.'])

    def commit(self, preview_id):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            saved = db.execute('SELECT payload,errors,committed FROM import_previews WHERE id=?', (preview_id,)).fetchone()
            if saved is None:
                raise ImportError('Importvorschau nicht gefunden oder abgelaufen')
            if saved[2]:
                raise ImportError('Importvorschau wurde bereits übernommen')
            if json.loads(saved[1]):
                raise ImportError('Fehlerhafte Vorschau kann nicht übernommen werden')
            imported = duplicates = 0
            for row in json.loads(saved[0]):
                existing = db.execute('SELECT fingerprint FROM imported_transactions WHERE id=?', (row['id'],)).fetchone()
                if existing and existing[0] != row['fingerprint']:
                    raise ImportError('Buchungs-ID wurde inzwischen mit anderem Inhalt importiert')
                cur = db.execute('INSERT OR IGNORE INTO imported_transactions(id,fingerprint,payload) VALUES (?,?,?)',
                                 (row['id'], row['fingerprint'], json.dumps(row, ensure_ascii=False)))
                imported += cur.rowcount
                duplicates += 1 - cur.rowcount
            snapshot = build_snapshot(self._rows(db))
            db.execute('UPDATE import_previews SET committed=1 WHERE id=?', (preview_id,))
        return dict(imported=imported, duplicates=duplicates, snapshot=snapshot)
