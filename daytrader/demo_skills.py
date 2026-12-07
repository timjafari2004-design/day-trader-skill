"""Run all eleven unchanged upstream tools on wholly invented in-memory inputs.

No user-controlled paths, URLs, command lines, broker transports or real fixtures.
USD/NYSE strategy results never alter or relabel the separate EUR demo account.
"""
import datetime as dt
from decimal import Decimal
import functools
import importlib.util
import json
import math
from pathlib import Path
import random
import re

ROOT = Path(__file__).resolve().parents[1]
DAY = '2026-12-07'
SYMBOL = 'DEMO'
COMPANY = 'Musterwerk Simulation (vollständig fiktiv)'
TOOLS = {
    'trader-scanner': ('scan', 'Chart-Scanner'),
    'trader-news': ('news', 'Nachrichten'),
    'trader-entry': ('entry', 'Einstieg'),
    'trader-exit': ('exit', 'Ausstiegsplan'),
    'trader-timemachine': ('timemachine', 'Time Machine'),
    'trader-risk': ('check', 'Risikoprüfung'),
    'trader-budget': ('size', 'Positionsgröße'),
    'trader-broker': ('ticket', 'Manueller Ordervorschlag'),
    'trader-alerts': ('alerts', 'Kursalarme'),
    'trader-analyst': ('facts', 'Fundamentalanalyse'),
    'trader-pelosi': ('ptr', 'Fiktive Offenlegungsmeldungen'),
}
PARAMETERS = {'at', 'setup', 'level', 'stop_rule', 'target_r', 'budget_usd',
              'max_loss_usd', 'replays', 'seed', 'alert_price', 'mode',
              'quantity_override', 'quarters'}


@functools.lru_cache(maxsize=11)
def _tool(skill):
    filename = TOOLS[skill][0]
    spec = importlib.util.spec_from_file_location('synthetic_' + filename,
                                                 ROOT / skill / (filename + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _number(value, name, low, high):
    if isinstance(value, bool):
        raise ValueError(name + ' muss eine Zahl sein.')
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(name + ' muss eine Zahl sein.')
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError('%s muss zwischen %s und %s liegen.' % (name, low, high))
    return number


def _parameters(raw):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or set(raw) - PARAMETERS:
        raise ValueError('Unbekannte Skill-Parameter; keine Befehle, Pfade oder URLs erlaubt.')
    p = {'at': '10:15', 'setup': 'orb', 'level': 100.4, 'stop_rule': 'or-mid',
         'target_r': '2', 'budget_usd': 500, 'max_loss_usd': 10,
         'replays': 500, 'seed': 19, 'alert_price': 103, 'mode': 'orb', 'quarters': 6}
    p.update(raw)
    if not isinstance(p['at'], str) or not re.fullmatch(r'(?:09|1[0-5]):[0-5][0-9]', p['at']) or not '09:30' <= p['at'] <= '15:30':
        raise ValueError('Demo-Zeit muss zwischen 09:30 und 15:30 New York liegen.')
    for key, choices in [('setup', ('orb', 'level')), ('stop_rule', ('or-mid', 'or-low')),
                         ('mode', ('orb', 'daily'))]:
        if p[key] not in choices:
            raise ValueError('Ungültiger Wert für ' + key)
    for key, low, high in [('level', 1, 10000), ('target_r', 0.5, 5),
                           ('budget_usd', 100, 100000), ('max_loss_usd', 1, 1000),
                           ('alert_price', 1, 10000), ('replays', 100, 1000),
                           ('seed', 0, 2147483647), ('quarters', 2, 8)]:
        p[key] = _number(p[key], key, low, high)
    for key in ('replays', 'seed', 'quarters'):
        if p[key] != int(p[key]):
            raise ValueError(key + ' muss ganzzahlig sein.')
        p[key] = int(p[key])
    if 'quantity_override' in p:
        qty = _number(p['quantity_override'], 'quantity_override', 1, 1000)
        if qty != int(qty):
            raise ValueError('quantity_override muss ganzzahlig sein.')
        p['quantity_override'] = int(qty)
    return p


@functools.lru_cache(maxsize=1)
def _chart_text():
    """Invent 20 complete prior sessions and a current session, no real prices."""
    entry = _tool('trader-entry')
    current = dt.date.fromisoformat(DAY)
    days = [current]
    cursor = current
    while len(days) < 21:
        cursor -= dt.timedelta(days=1)
        session = entry.session(cursor)
        if session and session[1] == dt.time(16, 0):
            days.append(cursor)
    timestamps, columns = [], {key: [] for key in ('open', 'high', 'low', 'close', 'volume')}
    rng = random.Random(20261207)
    for day in reversed(days):
        previous = 100.0
        start = entry.eastern_to_utc(dt.datetime.combine(day, dt.time(9, 30)))
        for k in range(78):
            if k < 3:
                close = [100.05, 99.95, 100.1][k]
                high, low = 100.3, 99.7
            elif day == current:
                close = 100.6 + (k - 3) * 0.055 + math.sin(k / 5) * 0.04
                high, low = max(previous, close) + 0.09, min(previous, close) - 0.09
            else:
                close = max(95.0, previous + rng.uniform(-0.38, 0.42))
                high, low = max(previous, close) + 0.12, min(previous, close) - 0.12
            timestamps.append(int((start + dt.timedelta(minutes=5 * k)).replace(tzinfo=dt.timezone.utc).timestamp()))
            for key, value in [('open', previous), ('high', high), ('low', low),
                               ('close', close), ('volume', 10000 + k * 30)]:
                columns[key].append(round(value, 4) if key != 'volume' else value)
            previous = close
    return json.dumps({'chart': {'error': None, 'result': [{
        'meta': {'symbol': SYMBOL, 'shortName': COMPANY, 'currency': 'USD',
                 'exchangeTimezoneName': 'America/New_York', 'previousClose': 100,
                 'regularMarketTime': int(dt.datetime(2026, 12, 7, 21, tzinfo=dt.timezone.utc).timestamp()),
                 'regularMarketPrice': round(previous, 4)},
        'timestamp': timestamps, 'indicators': {'quote': [columns]}}]}})


def _context(p):
    entry = _tool('trader-entry')
    now = entry.parse_now(DAY + ' ' + p['at'])
    parsed = entry.parse_chart(_chart_text(), SYMBOL)
    result = entry.public(entry.evaluate(parsed, now, setup=p['setup'], level=p['level'] if p['setup'] == 'level' else None))
    plan = None
    if result.get('status') == 'triggered':
        exit_tool = _tool('trader-exit')
        trigger, opening = result['trigger'], result['opening_range']
        computed = exit_tool.compute(trigger['price'], p['stop_rule'].replace('-', '_'), None,
                                     'r', exit_tool.D(p['target_r']), opening['high'], opening['low'])
        plan = {'symbol': SYMBOL, 'side': 'buy', 'date': DAY, 'setup': p['setup'],
                'entry': float(computed['entry']), 'stop': float(computed['stop']),
                'target': float(computed['target']), 'entry_time': trigger['time'],
                'entry_bar': trigger['bar_index'], 'interval': '5m', 'opening_range': opening,
                'stop_rule': p['stop_rule'].replace('-', '_'), 'target_r': p['target_r'], 'flat_by': '15:55'}
    return now, result, plan


def _cfg(p):
    return {'budget': p['budget_usd'], 'cash_buffer_pct': 10, 'max_position_pct': 75,
            'max_order_usd': p['budget_usd'] * .8, 'min_order_usd': 5,
            'max_loss_per_trade_usd': p['max_loss_usd'], 'max_daily_loss_usd': p['max_loss_usd'] * 3,
            'max_trades_per_day': 3, 'max_orders_per_day': 10, 'min_reward_risk': .5,
            'require_stop': True, 'paper': True, 'allow_margin': False, 'allow_short': False,
            'allow_options': False, 'fractional': False, 'broker': 'manual',
            'no_entries_before': '09:45', 'no_entries_after': '15:30', 'flat_by': '15:55'}


def _order(p, plan):
    size = _tool('trader-budget')
    sized = size.size_trade(plan, _cfg(p), today=DAY)
    if sized.get('refusal'):
        return sized, None
    order = size.bracket_order(sized)
    if p.get('quantity_override'):
        order['qty'] = str(p['quantity_override'])
    return sized, order


def _news():
    tool = _tool('trader-news')
    rss = '''<rss><channel><item><title>DEMO earnings: Musterwerk veröffentlicht fiktiven Quartalsbericht</title><link>https://example.invalid/simulation/earnings</link><guid>synthetic-earnings</guid><pubDate>Mon, 07 Dec 2026 14:45:00 +0000</pubDate><description>Vollständig erfundene Schulungsnachricht, keine Unternehmensmeldung.</description></item><item><title>DEMO dividend: fiktive Ausschüttung im Planspiel</title><link>https://example.invalid/simulation/dividend</link><guid>synthetic-dividend</guid><pubDate>Mon, 07 Dec 2026 14:30:00 +0000</pubDate></item></channel></rss>'''
    items = tool.dedupe(tool.tag(tool.parse_rss(rss, SYMBOL), {SYMBOL: COMPANY}))
    for item in items:
        item['source'] = 'Synthetischer RSS-Testfeed; kein externer Anbieter'
    return {'items': items, 'note': 'Beide Nachrichten und sämtliche Quellen sind erfunden.'}


def _facts(quarters):
    facts = {}
    for concept, multiplier, unit in [('Revenues', 1, 'USD'), ('CostOfRevenue', .6, 'USD'),
                                      ('OperatingIncomeLoss', .2, 'USD'), ('NetIncomeLoss', .15, 'USD'),
                                      ('EarningsPerShareDiluted', .00000001, 'USD/shares')]:
        values = []
        for year in (2025, 2026):
            for q in (1, 2, 3):
                month = q * 3
                start = dt.date(year, month - 2, 1)
                end = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
                value = (10000000 + (year - 2025) * 1000000 + q * 100000) * multiplier
                values.append({'start': start.isoformat(), 'end': end.isoformat(), 'val': value,
                               'fy': year, 'fp': 'Q' + str(q), 'form': '10-Q',
                               'filed': (end + dt.timedelta(days=25)).isoformat(), 'accn': 'synthetic-%d-%d' % (year, q)})
        # A fictitious full-year filing lets the unchanged analyst derive Q4.
        annual = sum((10000000 + q * 100000) * multiplier for q in (1, 2, 3, 4))
        values.append({'start': '2025-01-01', 'end': '2025-12-31', 'val': annual,
                       'fy': 2025, 'fp': 'FY', 'form': '10-K', 'filed': '2026-02-20',
                       'accn': 'synthetic-2025-annual'})
        facts[concept] = {'units': {unit: values}}
    tool = _tool('trader-analyst')
    result = tool.analyse({'cik': 0, 'entityName': COMPANY, 'facts': {'us-gaap': facts}}, quarters=quarters)
    return {'report': result, 'changes': tool.changes(result), 'note': 'Erfundene XBRL-Fakten; keine SEC-Abfrage.'}


def _disclosure():
    text = '''Name: Erika Beispiel (vollständig fiktiv)
Status: Simulation
State/District: ZZ00
Filing ID #99999999
Musterwerk Simulation Common Stock (DEMO) [ST] P 11/10/2026 11/12/2026 $1,001 - $15,000
D: Purchased 20 shares. Invented training transaction, not a real disclosure.
Digitally Signed: Erika Beispiel, 12/07/2026
'''
    report = _tool('trader-pelosi').parse_ptr_text(text, filed=DAY)
    return {'report': report, 'note': 'Person, Wertpapier und Meldung vollständig erfunden; kein echter Kongress-Trade.'}


def _plain(value):
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items() if not str(k).startswith('_')}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def run_skill(skill, parameters=None, demo_snapshot=None):
    """Return a deterministic, JSON-safe result from an allowlisted upstream tool.

    demo_snapshot is accepted for the API integration only. Its EUR cash or
    holdings are never used as USD capital, and this function mutates no account.
    """
    if not isinstance(skill, str) or skill not in TOOLS:
        raise ValueError('Unbekannter Skill; nur die elf vorhandenen Skills sind erlaubt.')
    p = _parameters(parameters)
    now, entry, plan = _context(p)
    tool = _tool(skill)
    data = {}
    summary = 'Synthetisches Ergebnis berechnet.'
    if skill == 'trader-scanner':
        if p['mode'] == 'daily':
            closes = [85 + i * .4 + math.sin(i) * .3 for i in range(45)]
            data = {'mode': 'daily', 'symbol': SYMBOL, 'setups': tool.find_setups(closes), 'closes': closes}
            summary = 'Fiktive Tageskurse mit den originalen Ausbruch-/RSI-Regeln untersucht.'
        else:
            series = tool.parse_chart(_chart_text(), SYMBOL)
            hits, counts, failed = tool.scan_orb({SYMBOL: series}, [SYMBOL], dt.date.fromisoformat(DAY),
                                                tool.to_eastern(now), 15)
            data = {'mode': 'orb', 'hits': hits, 'counts': counts, 'failed': failed}
            summary = '%d fiktive Opening-Range-Treffer; %d Instrument geprüft.' % (len(hits), counts['requested'])
    elif skill == 'trader-news':
        data = _news()
        summary = 'Zwei erfundene Meldungen gelesen, getaggt und dedupliziert.'
    elif skill == 'trader-analyst':
        data = _facts(p['quarters'])
        summary = 'Erfundene XBRL-Quartale mit Originalmodul analysiert; Margen und Vorjahresvergleich berechnet.'
    elif skill == 'trader-pelosi':
        data = _disclosure()
        summary = 'Fiktive Offenlegung von Erika Beispiel geparst; Betragsbereich und Meldeverzug berechnet.'
    elif skill == 'trader-entry':
        data = {'entry': entry, 'plan': plan}
        summary = 'Fiktiver Einstieg: ' + entry['status'] + '; nur abgeschlossene Kerzen zählen.'
    elif plan is None:
        data = {'entry': entry, 'plan': None}
        summary = 'Noch kein bestätigter fiktiver Einstieg; zunächst Zeit oder Kursniveau anpassen.'
    elif skill == 'trader-exit':
        data = {'plan': plan}
        summary = 'Fiktiver Ausstiegsplan: Einstieg %.2f USD, Stop %.2f USD, Ziel %.2f USD.' % (plan['entry'], plan['stop'], plan['target'])
    elif skill == 'trader-timemachine':
        data = tool.time_machine(_chart_text(), tool.normalize_plan(plan), now,
                                 replays=p['replays'], seed=p['seed'], source='vollständig synthetische Testdaten')
        summary = '%d reproduzierbare Pfade aus erfundenen Sitzungen simuliert; keine Prognose.' % p['replays']
    elif skill in ('trader-budget', 'trader-risk', 'trader-broker'):
        sized, order = _order(p, plan)
        data = {'sizing': sized, 'proposal': order, 'budget_usd': p['budget_usd']}
        if not order:
            summary = 'Kein Vorschlag: ' + str(sized.get('refusal'))
        elif skill == 'trader-budget':
            summary = 'Fiktiver USD-Vorschlag: %s Stück; getrennt vom EUR-Demokonto.' % order['qty']
        else:
            risk = _tool('trader-risk').check([order], _cfg(p),
                  portfolio={'cash': p['budget_usd'], 'positions': []}, prices={SYMBOL: plan['entry']},
                  state={'orders': []}, today=DAY, now=now)
            data['risk'] = risk
            if skill == 'trader-risk':
                summary = 'Fiktive Risikoprüfung: %d PASS, %d BLOCK.' % (risk['pass'], risk['block'])
            else:
                ticket = tool.ticket_json(order, 1, _cfg(p), risk, {'orders': []}, DAY)
                # Upstream JSON includes an Alpaca tool name for historical compatibility.
                # The UI receives only a manual ticket, never a dispatch instruction.
                ticket.pop('tool', None)
                ticket.pop('tool_input', None)
                ticket['broker'] = 'manual-synthetic'
                ticket['execution'] = 'manual_proposal_only'
                data['ticket'] = ticket
                summary = 'Manuelles fiktives Ticket erstellt; kein Brokeraufruf und keine Buchung.'
    elif skill == 'trader-alerts':
        rules = tool.rules_from_plan(plan)
        quote = {'price': p['alert_price'], 'prev_close': 100, 'time': now.isoformat(), 'source': 'synthetic'}
        rings, state = tool.evaluate(rules, {SYMBOL: quote}, tool.market_status(now), {}, now)
        again, _ = tool.evaluate(rules, {SYMBOL: quote}, tool.market_status(now), state, now)
        data = {'rules': rules, 'quote': quote, 'rings': rings, 'repeated_rings': again}
        summary = '%d fiktive Alarme ausgelöst; Wiederholung meldet dieselben Treffer nicht erneut.' % len(rings)
    return _plain({'skill': skill, 'title': TOOLS[skill][1], 'summary': summary,
                   'data': data, 'synthetic': True, 'currency': 'USD', 'symbol': SYMBOL,
                   'company': COMPANY, 'date': DAY, 'timezone': 'America/New_York',
                   'source': 'Vollständig erfundene In-Memory-Daten; keine echten Markt-/Personendaten',
                   'note': 'USD-Strategie-Sandbox, keine EUR-Umrechnung und keine Änderung des EUR-Demokontos.'})
