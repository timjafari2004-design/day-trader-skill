"""Read-only depot boundary, independent from paper execution and HTTP routes.

No Trade Republic client is imported. Authentication and transport, if desired,
remain outside this process. There is deliberately no generic request method.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol, Callable
from decimal import Decimal

from .importer import ImportError, decimal_value, valid_isin, parse_date, money, number, MAX_BYTES


class DepotReader(Protocol):
    def snapshot(self) -> dict:
        """Return an EUR snapshot; never submit or modify an order."""
        ...


def validate_snapshot(raw):
    if not isinstance(raw, dict) or raw.get('currency') != 'EUR':
        raise ImportError('Depot-Snapshot benötigt currency EUR')
    cash = decimal_value(raw.get('cash'), 'en')
    if cash != cash.quantize(Decimal('0.01')):
        raise ImportError('EUR-Cashbestand benötigt höchstens zwei Nachkommastellen')
    if cash < 0:
        raise ImportError('Negative Cashbestände werden nicht unterstützt')
    as_of = parse_date(raw.get('as_of'))
    positions = raw.get('positions')
    if not isinstance(positions, list) or len(positions) > 20000:
        raise ImportError('Depot-Snapshot benötigt eine Positionsliste')
    result, seen, value, cost = [], set(), Decimal(0), Decimal(0)
    all_valued = True
    for p in positions:
        if not isinstance(p, dict):
            raise ImportError('Position muss ein Objekt sein')
        isin = str(p.get('isin', '')).upper().strip()
        if not valid_isin(isin) or isin in seen:
            raise ImportError('ISIN ungültig oder doppelt: ' + isin[:20])
        seen.add(isin)
        qty = decimal_value(p.get('quantity'), 'en')
        average = decimal_value(p.get('average_cost'), 'en')
        if qty <= 0 or average < 0:
            raise ImportError('Depot benötigt positive Stückzahl und nichtnegativen Einstandskurs')
        price = decimal_value(p.get('price'), 'en') if p.get('price') is not None else None
        if price is not None and price <= 0:
            raise ImportError('Snapshotkurs muss positiv sein oder fehlen')
        basis = qty * average
        cost += basis
        market_value = qty * price if price is not None else None
        if market_value is None:
            all_valued = False
        else:
            value += market_value
        result.append(dict(isin=isin, name=str(p.get('name') or isin)[:500], quantity=number(qty),
                           average_cost=number(average), cost_basis=money(basis),
                           price=number(price) if price is not None else None,
                           market_value=money(market_value) if market_value is not None else None,
                           unrealized_pnl=money(market_value-basis) if market_value is not None else None,
                           as_of=as_of, price_source='external_snapshot', live_quote=False))
    return dict(mode='read_only_snapshot', currency='EUR', cash=money(cash), as_of=as_of,
                positions=result, cost_basis=money(cost), market_value=money(value) if all_valued else None,
                equity=money(cash+value) if all_valued else None,
                valuation_note='Externer Snapshot. Zeitstempel prüfen; keine handelbaren Echtzeitkurse.',
                transactions=[])


class SnapshotDepot:
    """Read an explicit local export. This class opens its file in read mode only."""
    def __init__(self, snapshot_path):
        self.path = Path(snapshot_path)

    def snapshot(self):
        if self.path.stat().st_size > MAX_BYTES:
            raise ImportError('Snapshot darf maximal 5 MiB groß sein')
        with self.path.open('r', encoding='utf-8-sig') as source:
            try:
                return validate_snapshot(json.load(source, parse_float=Decimal))
            except (ValueError, TypeError) as exc:
                if isinstance(exc, ImportError):
                    raise
                raise ImportError('Ungültiger Depot-Snapshot') from exc


class TradeRepublicReadOnlyDepot:
    """Allowlisted adapter for externally supplied, authenticated read transport.

    fetch(payload) must return decoded responses. Only compactPortfolioByType and
    cash payloads can be emitted. This is a code-level boundary, not a broker-side
    scoped token: upstream credentials can still have write authority. The web
    app does not instantiate this adapter or receive account credentials.
    """
    def __init__(self, fetch: Callable[[dict], object], account_number: str, *, amounts_in_eur=False):
        if not callable(fetch) or not isinstance(account_number, str) or not account_number or len(account_number) > 100:
            raise ImportError('Expliziter Lesetransport und Depotnummer erforderlich')
        if amounts_in_eur is not True:
            raise ImportError('EUR-Bewertung des Depotexports muss ausdrücklich bestätigt sein')
        self._fetch = fetch
        self._account_number = account_number

    def snapshot(self, *, as_of=None):
        if as_of is None:
            raise ImportError('Zeitpunkt der externen Datenerfassung as_of explizit angeben')
        portfolio = self._fetch({'type': 'compactPortfolioByType', 'secAccNo': self._account_number})
        cash_rows = self._fetch({'type': 'cash'})
        if not isinstance(portfolio, dict) or not isinstance(portfolio.get('categories'), list):
            raise ImportError('Unbekanntes Trade-Republic-Portfolioformat')
        if not isinstance(cash_rows, list) or not cash_rows:
            raise ImportError('Unbekanntes Trade-Republic-Cashformat')
        cash = Decimal(0)
        for row in cash_rows:
            if not isinstance(row, dict) or row.get('currencyId') != 'EUR':
                raise ImportError('Nicht-EUR oder unbekannte Cashposition im Depot')
            cash += decimal_value(row.get('amount'), 'en')
        positions = []
        for cat in portfolio['categories']:
            if not isinstance(cat, dict) or not isinstance(cat.get('positions'), list):
                raise ImportError('Unbekannte Depotkategorie')
            for p in cat['positions']:
                if not isinstance(p, dict):
                    raise ImportError('Unbekannte Depotposition')
                positions.append(dict(isin=p.get('isin') or p.get('instrumentId'), quantity=p.get('netSize'),
                                      average_cost=p.get('averageBuyIn'), name=p.get('name')))
        # compactPortfolio has no executable price; don't fabricate market values.
        return validate_snapshot(dict(currency='EUR', cash=number(cash), positions=positions, as_of=as_of))
