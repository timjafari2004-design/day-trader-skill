"""Local-only readers for the Trade Republic response shapes found in source.

Python 3.9+, standard library only. This module has no authentication, transport,
logging or order methods. The caller supplies an already authenticated, local
read transport. Unknown financial fields remain unknown rather than invented.

Source contract: trclient/src/trclient/client.py (portfolio, cash,
timeline_transactions, timeline_detail), documents.py (_events/_has_details),
pytr/pytr/api.py and portfolio.py. Both inspected clients use
``timelineTransactions`` and ``timelineDetailV2``; no speculative fallback to
an undocumented ``transactions`` message is attempted.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import inspect
import json
import re

MAX_PAGES = 10000
MAX_PAGE_ITEMS = 10000


class LocalDataError(ValueError):
    """Safe diagnostic text. Never includes credentials or full responses."""


def _opaque(value, label, maximum=4096):
    if not isinstance(value, str) or not value or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise LocalDataError(label + ' fehlt oder hat ein ungültiges Format.')
    return value


def read_request(kind, account_number=None, after=None, event_id=None):
    """Build only the four concrete read payloads evidenced by client source."""
    if kind in ('cash',):
        if any(x is not None for x in (account_number, after, event_id)):
            raise LocalDataError('Cash-Leseabfrage akzeptiert keine zusätzlichen Parameter.')
        return {'type': 'cash'}
    if kind in ('portfolio', 'compactPortfolioByType'):
        if after is not None or event_id is not None:
            raise LocalDataError('Depot-Leseabfrage akzeptiert nur die Depotnummer.')
        return {'type': 'compactPortfolioByType', 'secAccNo': _opaque(account_number, 'Depotnummer', 256)}
    if kind in ('transactions', 'timelineTransactions'):
        if account_number is not None or event_id is not None:
            raise LocalDataError('Umsatzliste akzeptiert nur einen Pagination-Cursor.')
        return {'type': 'timelineTransactions', 'after': _opaque(after, 'Cursor') if after is not None else None}
    if kind in ('transaction_details', 'timelineDetailV2'):
        if account_number is not None or after is not None:
            raise LocalDataError('Umsatzdetails akzeptieren nur eine Ereignis-ID.')
        return {'type': 'timelineDetailV2', 'id': _opaque(event_id, 'Ereignis-ID', 512)}
    raise LocalDataError('Diese Anfrage ist nicht als lesende Depotabfrage freigegeben.')


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value)
    if len(text) > 80:
        return None
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if (not amount.is_finite() or abs(amount) > Decimal('1e30')
            or not -20 <= amount.as_tuple().exponent <= 30):
        return None
    return format(amount, 'f')


def valid_isin(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', value):
        return False
    expanded = ''.join(str(ord(c)-55) if c.isalpha() else c for c in value)
    total = 0
    for index, digit in enumerate(reversed(expanded)):
        number = int(digit) * (2 if index % 2 else 1)
        total += number // 10 + number % 10
    return total % 10 == 0


def normalize_cash(raw):
    """Keep each currency separately, including unsupported or negative balances."""
    if not isinstance(raw, list):
        raise LocalDataError('Unbekanntes Cash-Antwortformat; lokale Rohantwort prüfen.')
    balances, warnings = [], []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise LocalDataError('Unbekannter Eintrag in der Cash-Antwort.')
        currency = item.get('currencyId')
        amount = _number(item.get('amount'))
        if not isinstance(currency, str) or not currency:
            currency = None
            warnings.append('Cashposition %d: Währung unbekannt.' % (index + 1))
        if amount is None:
            warnings.append('Cashposition %d: Betrag unbekannt.' % (index + 1))
        balances.append({'currency': currency, 'amount': amount, 'raw': item})
    return {'balances': balances, 'warnings': warnings, 'raw': raw}


def normalize_portfolio(raw):
    """Normalize the verified compactPortfolioByType categories/positions shape.

    Missing or changed averageBuyIn never hides a position. A missing currency
    or executable quote is left None; neither can be derived from the ISIN.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get('categories'), list):
        raise LocalDataError('Unbekanntes Depot-Antwortformat; lokale Rohantwort prüfen.')
    positions, warnings = [], []
    for category in raw['categories']:
        if not isinstance(category, dict) or not isinstance(category.get('positions'), list):
            raise LocalDataError('Unbekanntes Format einer Depotkategorie.')
        for item in category['positions']:
            if not isinstance(item, dict):
                raise LocalDataError('Unbekannter Eintrag in der Depotpositionenliste.')
            isin = item.get('isin') or item.get('instrumentId')
            quantity = _number(item.get('netSize'))
            average = _number(item.get('averageBuyIn'))
            if not valid_isin(isin):
                warnings.append('Position %d: ISIN fehlt oder Prüfziffer unbekannt/ungültig.' % (len(positions)+1))
            if quantity is None:
                warnings.append('Position %d: Stückzahl unbekannt.' % (len(positions)+1))
            if average is None:
                warnings.append('Position %d: Einstandskurs unbekannt.' % (len(positions)+1))
            positions.append({'isin': isin, 'isin_valid': valid_isin(isin),
                              'quantity': quantity, 'average_cost': average,
                              'name': item.get('name'), 'currency': None,
                              'price': None, 'market_value': None, 'unrealized_pnl': None,
                              'raw': item})
    return {'positions': positions, 'warnings': warnings, 'raw': raw,
            'valuation_note': 'Keine handelbaren Kurse im Portfolioabruf; fehlende Einstandswerte bleiben unbekannt.'}


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 80:
        return None
    try:
        # Python 3.9 requires the colon in the broker's occasional +0000 offset.
        canonical = re.sub(r'([+-][0-9]{2})([0-9]{2})$', r'\1:\2', value.replace('Z', '+00:00'))
        result = datetime.fromisoformat(canonical)
        if result.tzinfo is None or result.utcoffset() is None:
            return None
        return result.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        return None


def normalize_transaction(event):
    """Summarize a timeline event without guessing its accounting treatment."""
    if not isinstance(event, dict):
        raise LocalDataError('Unbekanntes Umsatzereignis.')
    action = event.get('action')
    has_details = (isinstance(action, dict) and action.get('type') == 'timelineDetail'
                   and action.get('payload') == event.get('id') and bool(event.get('id')))
    amount = event.get('amount')
    amount = amount if isinstance(amount, dict) else {}
    warnings = []
    currency, currency_id = amount.get('currency'), amount.get('currencyId')
    if currency is not None and currency_id is not None and currency != currency_id:
        currency = None
        warnings.append('Umsatzwährung widersprüchlich: currency und currencyId unterscheiden sich; keine Währung angenommen.')
    elif currency is None:
        currency = currency_id
    if currency is not None and (not isinstance(currency, str) or not currency
                                 or len(currency) > 16 or any(ord(c) < 32 for c in currency)):
        currency = None
        warnings.append('Umsatzwährung hat ein unbekanntes Format.')
    return {'id': event.get('id'), 'timestamp': _timestamp(event.get('timestamp')),
            'timestamp_raw': event.get('timestamp'), 'title': event.get('title'),
            'subtitle': event.get('subtitle'), 'event_type': event.get('eventType'),
            'status': event.get('status'), 'cash_amount': _number(amount.get('value')),
            'currency': currency, 'has_details': has_details, 'warnings': warnings, 'raw': event}


def normalize_timeline_page(raw):
    """Require source-backed items/cursors so a renamed schema is not empty history."""
    if not isinstance(raw, dict) or not isinstance(raw.get('items'), list):
        raise LocalDataError('Unbekanntes Umsatzlistenformat; lokale Rohantwort prüfen.')
    if len(raw['items']) > MAX_PAGE_ITEMS:
        raise LocalDataError('Umsatzseite überschreitet das lokale Sicherheitslimit.')
    if not isinstance(raw.get('cursors'), dict):
        raise LocalDataError('Pagination-Cursor fehlt; Historie darf nicht als vollständig gelten.')
    after = raw['cursors'].get('after')
    if after is not None:
        _opaque(after, 'Pagination-Cursor')
    return {'items': [normalize_transaction(item) for item in raw['items']],
            'next_cursor': after, 'raw': raw}


def normalize_transaction_details(raw, event_id=None):
    """Expose section data exactly as supplied, without executing document links."""
    if event_id is not None:
        _opaque(event_id, 'Ereignis-ID', 512)
    if not isinstance(raw, dict) or not isinstance(raw.get('sections'), list):
        raise LocalDataError('Unbekanntes Umsatzdetailformat; lokale Rohantwort prüfen.')
    rows = []
    for section in raw['sections']:
        if not isinstance(section, dict):
            raise LocalDataError('Unbekannter Eintrag in Umsatzdetails.')
        data = section.get('data')
        # Headers have a dict, content/document sections commonly have lists.
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    rows.append({'section': section.get('title'), 'title': item.get('title'),
                                 'detail': item.get('detail'), 'raw': item})
    return {'event_id': event_id, 'sections': raw['sections'], 'fields': rows, 'raw': raw}


def _limit(max_pages):
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not 1 <= max_pages <= MAX_PAGES:
        raise LocalDataError('Seitenlimit muss zwischen 1 und 10.000 liegen.')


def _history_start(max_pages, after):
    _limit(max_pages)
    if after is not None:
        _opaque(after, 'Start-Cursor')
    return {'items': [], 'details': {}, 'complete': False, 'pages': 0,
            'next_cursor': after, 'reason': 'page_limit', 'warnings': []}


def _add_page(result, raw, seen_ids, seen_cursors):
    page = normalize_timeline_page(raw)
    result['pages'] += 1
    for item in page['items']:
        identifier = item['id']
        if isinstance(identifier, str) and identifier:
            if identifier in seen_ids:
                continue
            seen_ids.add(identifier)
        result['items'].append(item)
        result['warnings'].extend(item['warnings'])
    after = page['next_cursor']
    result['next_cursor'] = after
    if after is None:
        result['complete'], result['reason'] = True, 'end_of_history'
        return False
    if after in seen_cursors:
        result['reason'] = 'repeated_cursor'
        result['warnings'].append('Wiederholter Cursor: Abruf abgebrochen; Historie ist unvollständig.')
        return False
    seen_cursors.add(after)
    return True


def read_history(query, max_pages=100, details=False, after=None):
    """Read bounded pages, preserving incomplete status and a resume cursor.

    ``query`` is a synchronous callable receiving an allowlisted payload. A
    returned cursor after max_pages is never advertised as complete history.
    """
    result = _history_start(max_pages, after)
    seen_ids, seen_cursors = set(), set([after]) if after is not None else set()
    for _ in range(max_pages):
        try:
            raw = query(read_request('transactions', after=result['next_cursor']))
            if inspect.isawaitable(raw):
                if inspect.iscoroutine(raw):
                    raw.close()
                raise LocalDataError('Asynchroner Transport benötigt read_history_async.')
        except LocalDataError:
            raise
        except Exception:
            raise LocalDataError('Umsatzabruf fehlgeschlagen; Session lokal prüfen.') from None
        if not _add_page(result, raw, seen_ids, seen_cursors):
            break
    if details:
        for item in result['items']:
            if not item['has_details']:
                continue
            try:
                raw = query(read_request('transaction_details', event_id=item['id']))
                result['details'][item['id']] = normalize_transaction_details(raw, item['id'])
            except LocalDataError:
                raise
            except Exception:
                raise LocalDataError('Umsatzdetailabruf fehlgeschlagen; Session lokal prüfen.') from None
    return result


async def read_history_async(query, max_pages=100, details=False, after=None):
    """Async equivalent for a local asyncio/websocket client."""
    result = _history_start(max_pages, after)
    seen_ids, seen_cursors = set(), set([after]) if after is not None else set()
    for _ in range(max_pages):
        try:
            raw = await query(read_request('transactions', after=result['next_cursor']))
        except LocalDataError:
            raise
        except Exception:
            raise LocalDataError('Umsatzabruf fehlgeschlagen; Session lokal prüfen.') from None
        if not _add_page(result, raw, seen_ids, seen_cursors):
            break
    if details:
        for item in result['items']:
            if not item['has_details']:
                continue
            try:
                raw = await query(read_request('transaction_details', event_id=item['id']))
                result['details'][item['id']] = normalize_transaction_details(raw, item['id'])
            except LocalDataError:
                raise
            except Exception:
                raise LocalDataError('Umsatzdetailabruf fehlgeschlagen; Session lokal prüfen.') from None
    return result


def token_expiry(token, now=None):
    """Decode only an unverified JWT expiry hint. Never return or log the token.

    Broker authentication remains authoritative; this cannot validate a token's
    signature, permissions, revocation status or current session validity.
    """
    unknown = {'known': False, 'verified': False, 'expires_at': None, 'expired': None}
    if not isinstance(token, str) or len(token) > 32768 or len(token.split('.')) != 3:
        return unknown
    try:
        part = token.split('.')[1]
        body = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        expiry = body.get('exp')
        if isinstance(expiry, bool) or not isinstance(expiry, (int, float)):
            return unknown
        at = datetime.fromtimestamp(expiry, timezone.utc)
        current = now or datetime.now(timezone.utc)
        if not isinstance(current, datetime) or current.tzinfo is None:
            raise LocalDataError('Lokale Uhr muss einen Zeitzonen-Offset enthalten.')
        seconds = (at-current.astimezone(timezone.utc)).total_seconds()
        return {'known': True, 'verified': False, 'expires_at': at.isoformat().replace('+00:00', 'Z'),
                'expired': seconds <= 0, 'seconds_remaining': int(seconds)}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
        return unknown
