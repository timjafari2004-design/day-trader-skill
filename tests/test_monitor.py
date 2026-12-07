"""Read-only worker, no-network default and conservative optional API budgeting."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from daytrader.monitor import (fetch_bytes, market_row, run_once, summarize,
                              _heartbeat, MAX_OUTPUT_TOKENS)
from daytrader.operations import OpsStore

NOW = datetime(2026, 12, 7, 15, 15, tzinfo=timezone.utc)


def chart(currency='USD', age=60, bars=65):
    dates = [NOW - timedelta(days=days) for days in range(bars + 30, 0, -1)]
    dates = [d.replace(hour=16, minute=0) for d in dates if d.weekday() < 5][-bars:]
    closes = [100 + index * .3 for index in range(len(dates))]
    doc = {'chart': {'result': [{'meta': {'symbol': 'TEST', 'currency': currency,
           'exchangeTimezoneName': 'America/New_York', 'regularMarketPrice': 125.0, 'regularMarketTime': int((NOW - timedelta(seconds=age)).timestamp())},
           'timestamp': [int(d.timestamp()) for d in dates],
           'indicators': {'quote': [{'open': closes, 'high': [v + .1 for v in closes],
                                    'low': [v - .1 for v in closes], 'close': closes,
                                    'volume': [100000] * len(closes)}]}}], 'error': None}}
    return json.dumps(doc).encode()


RSS = b'''<rss><channel><item><title>TEST earnings: invented public training news</title><guid>test-1</guid><pubDate>Mon, 07 Dec 2026 14:00:00 +0000</pubDate><link>https://example.invalid/news</link></item></channel></rss>'''


def market_fetch(url, **kwargs):
    return chart() if '/finance/chart/' in url else RSS


def api_response():
    return json.dumps({'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'Öffentliche Daten kurz geprüft; keine Orderfreigabe.'}]}],
                       'usage': {'input_tokens': 100, 'output_tokens': 30}}).encode()


class Monitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = OpsStore(self.tmp.name)
        self.store.update_settings({'watchlist': ['TEST']})

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_network_by_default_or_when_disabled(self):
        with patch('urllib.request.build_opener', side_effect=AssertionError('network forbidden')):
            result = run_once(self.store, now=NOW)
            self.assertEqual(result['state'], 'network_disabled')
            self.store.update_settings({'monitor_enabled': False})
            self.assertEqual(run_once(self.store, allow_network=True, now=NOW)['state'], 'disabled')
        self.assertEqual(self.store.usage_today()['calls'], 0)

    def test_live_data_runs_original_scanner_and_news_then_only_review_suggestion(self):
        result = run_once(self.store, allow_network=True, fetch=market_fetch, now=NOW)
        self.assertEqual(result['state'], 'ok')
        row = result['watchlist'][0]
        self.assertEqual(row['currency'], 'USD')
        self.assertIn('breakout_20d', row['signals'])
        self.assertIn('earnings', row['headlines'][0]['tags'])
        suggestions = self.store.snapshot()['suggestions']
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]['payload']['action'], 'review')
        self.assertIsNone(suggestions[0]['payload']['isin'])
        run_once(self.store, allow_network=True, fetch=market_fetch, now=NOW)
        self.assertEqual(len(self.store.snapshot()['suggestions']), 1)
        self.assertEqual(self.store.usage_today()['calls'], 0)

    def test_stale_quotes_and_stop_suppress_new_suggestions_and_ai(self):
        stale_fetch = lambda url, **kw: chart(age=3600) if '/finance/chart/' in url else RSS
        result = run_once(self.store, allow_network=True, fetch=stale_fetch, now=NOW)
        self.assertTrue(result['watchlist'][0]['stale'])
        self.assertEqual(self.store.snapshot()['suggestions'], [])
        self.store.emergency_stop(True, 'pause')
        run_once(self.store, allow_network=True, fetch=market_fetch, now=NOW)
        self.assertEqual(self.store.snapshot()['suggestions'], [])
        self.assertTrue(self.store.snapshot()['status']['monitor']['paused'])

    def test_news_failure_preserves_quote_and_displays_partial_error_without_secrets(self):
        def broken(url, **kwargs):
            if '/finance/chart/' in url:
                return chart()
            raise RuntimeError('SECRET-must-not-leak')
        result = run_once(self.store, allow_network=True, fetch=broken, now=NOW)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['watchlist'][0]['price'], 125)
        self.assertIn('news_error', result['watchlist'][0])
        self.assertNotIn('SECRET', json.dumps(self.store.snapshot()))

    def test_too_few_daily_bars_gives_descriptive_fallback_not_fake_setup(self):
        row = market_row('TEST', chart(bars=5), RSS, NOW)
        self.assertEqual(row['signals'], [])
        self.assertIn('Zu wenige', row['analysis'])
        self.assertIsNone(row['metrics']['rsi14'])
        self.assertEqual(market_row('TEST', chart(currency='EUR'), RSS, NOW)['currency'], 'EUR')
        with self.assertRaises(ValueError):
            market_row('TEST', chart(currency=''), RSS, NOW)

    def test_european_daily_close_uses_exchange_zone_instead_of_nyse_hours(self):
        payload = json.loads(chart(currency='EUR'))
        result = payload['chart']['result'][0]
        result['meta']['exchangeTimezoneName'] = 'Europe/Berlin'
        after_europe_close = datetime(2026, 12, 7, 16, 35, tzinfo=timezone.utc)
        close = int(datetime(2026, 12, 7, 16, 30, tzinfo=timezone.utc).timestamp())
        result['meta']['currentTradingPeriod'] = {'regular': {'end': close}}
        result['timestamp'].append(int(datetime(2026, 12, 7, 8, tzinfo=timezone.utc).timestamp()))
        for column in result['indicators']['quote'][0]:
            result['indicators']['quote'][0][column].append(125 if column != 'volume' else 100000)
        raw = json.dumps(payload).encode()
        earlier = market_row('TEST.DE', raw, RSS, NOW)
        later = market_row('TEST.DE', raw, RSS, after_europe_close)
        self.assertEqual(later['daily_bars'], earlier['daily_bars'] + 1)
        self.assertEqual(later['exchange_timezone'], 'Europe/Berlin')

    def test_bad_watchlist_and_unknown_hosts_cannot_trigger_external_requests(self):
        class InvalidSettings:
            def settings(self):
                return {'watchlist': ['https://evil.invalid/key'], 'monitor_enabled': True}
            def set_status(self, *args):
                pass
        with patch('urllib.request.build_opener', side_effect=AssertionError('network forbidden')):
            self.assertEqual(run_once(InvalidSettings(), allow_network=True)['state'], 'error')
            for url in ('http://query1.finance.yahoo.com/x', 'https://evil.invalid/x',
                        'https://api.openai.com/v1/models', 'https://user:pass@query1.finance.yahoo.com/x'):
                with self.assertRaises(ValueError):
                    fetch_bytes(url)

    def test_response_body_is_bounded_and_redirects_are_not_followed(self):
        class Reply:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self, limit):
                return b'x' * limit
        with patch('urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = Reply()
            with self.assertRaises(ValueError):
                fetch_bytes('https://query1.finance.yahoo.com/v8/finance/chart/TEST')
        from daytrader.monitor import _NoRedirect
        with self.assertRaises(ValueError):
            _NoRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.invalid/')

    def test_unexpected_loop_error_keeps_a_sanitized_error_heartbeat(self):
        from daytrader.monitor import main
        with patch('daytrader.monitor.run_once', side_effect=RuntimeError('private-secret')), \
             patch('signal.signal'):
            self.assertEqual(main(['--data-dir', self.tmp.name, '--once']), 0)
        payload = json.loads((Path(self.tmp.name) / 'monitor-heartbeat.json').read_text())
        self.assertEqual(payload['state'], 'error')
        self.assertNotIn('private-secret', json.dumps(self.store.snapshot()))

    def test_once_offline_cli_and_heartbeat_have_no_network_or_costs(self):
        result = subprocess.run([sys.executable, '-m', 'daytrader.monitor', '--data-dir', self.tmp.name,
                                 '--once', '--offline'], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        heartbeat = json.loads((Path(self.tmp.name) / 'monitor-heartbeat.json').read_text())
        self.assertIsInstance(heartbeat['timestamp'], (int, float))
        self.assertEqual(heartbeat['poll_seconds'], 300)
        self.assertEqual(self.store.usage_today()['calls'], 0)
        self.assertTrue(self.store.snapshot()['status']['monitor']['synthetic'])
        self.assertEqual(self.store.snapshot()['suggestions'], [])


class OptionalOpenAI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = OpsStore(self.tmp.name)
        self.store.update_settings({'ai_enabled': True})
        self.row = market_row('TEST', chart(), RSS, NOW)
        self.env = patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only-key', 'OPENAI_API_KEY_FILE': ''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_minimal_public_prompt_no_tools_and_cost_from_reported_tokens(self):
        requests = []
        self.row['holdings'] = {'secret-isin': 123}
        self.row['cash'] = 'private-balance'
        def fake(url, **kwargs):
            requests.append(kwargs)
            return api_response()
        result = summarize(self.store, [self.row], fetch=fake, now=NOW)
        self.assertEqual(result['state'], 'completed')
        request = json.loads(requests[0]['data'])
        self.assertEqual(request['tools'], [])
        self.assertEqual(request['tool_choice'], 'none')
        self.assertFalse(request['store'])
        self.assertEqual(request['max_output_tokens'], MAX_OUTPUT_TOKENS)
        self.assertNotIn('secret-isin', json.dumps(request))
        self.assertNotIn('private-balance', json.dumps(request))
        self.assertNotIn('test-only-key', json.dumps(request))
        self.assertEqual(Decimal(result['estimated_cost_usd']), Decimal('.000088'))
        self.assertEqual(self.store.usage_today()['calls'], 1)
        self.assertNotIn('test-only-key', json.dumps(self.store.snapshot()))

    def test_cache_is_durable_and_deduplicates_parallel_calls(self):
        calls = []
        def fake(url, **kwargs):
            calls.append(url)
            return api_response()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: summarize(self.store, [self.row], fetch=fake, now=NOW), range(2)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(r['state'] for r in results), ['completed', 'limited'])
        restarted = OpsStore(self.tmp.name)
        self.assertEqual(summarize(restarted, [self.row], fetch=fake, now=NOW)['state'], 'limited')
        self.assertEqual(len(calls), 1)

    def test_daily_budget_blocks_before_network(self):
        self.store.update_settings({'ai_daily_budget_usd': '0.00'})
        with patch('urllib.request.build_opener', side_effect=AssertionError('network forbidden')):
            self.assertEqual(summarize(self.store, [self.row], now=NOW)['state'], 'limited')
        self.assertEqual(self.store.usage_today()['calls'], 0)

    def test_price_assumptions_cannot_understate_the_verified_reference_rate(self):
        self.store.update_settings({'ai_input_usd_per_million': '0.01'})
        result = summarize(self.store, [self.row], fetch=lambda *a, **k: self.fail('API must not be called'), now=NOW)
        self.assertEqual(result['state'], 'blocked')
        self.assertEqual(self.store.usage_today()['calls'], 0)

    def test_uncertain_failure_keeps_full_reservation_accounted_and_no_retry(self):
        def fail(url, **kwargs):
            raise TimeoutError('request could have been billed; private-secret')
        result = summarize(self.store, [self.row], fetch=fail, now=NOW)
        self.assertEqual(result['state'], 'failed')
        self.assertTrue(result['cost_uncertain'])
        self.assertEqual(Decimal(self.store.usage_today()['amount_usd']), Decimal(result['reserved_cost_usd']))
        self.assertNotIn('private-secret', json.dumps(self.store.snapshot()))
        self.assertEqual(summarize(self.store, [self.row], fetch=fail, now=NOW)['state'], 'limited')

    def test_secretfile_preferred_disabled_stop_and_missing_key_do_not_spend(self):
        secret = Path(self.tmp.name) / 'secret'
        secret.write_text('file-test-key')
        headers = []
        with patch.dict(os.environ, {'OPENAI_API_KEY_FILE': str(secret)}):
            summarize(self.store, [self.row], fetch=lambda url, **kw: headers.append(kw['headers']) or api_response(), now=NOW)
        self.assertEqual(headers[0]['Authorization'], 'Bearer file-test-key')
        self.store.emergency_stop(True, 'pause')
        self.assertEqual(summarize(self.store, [dict(self.row, price=126)], now=NOW)['state'], 'paused')
        self.store.emergency_stop(False, '')
        self.store.update_settings({'ai_enabled': False})
        self.assertEqual(summarize(self.store, [self.row], now=NOW)['state'], 'disabled')
        self.store.update_settings({'ai_enabled': True})
        with patch.dict(os.environ, {'OPENAI_API_KEY': '', 'OPENAI_API_KEY_FILE': ''}):
            self.assertEqual(summarize(self.store, [self.row], now=NOW)['state'], 'unconfigured')
        self.assertEqual(self.store.usage_today()['calls'], 1)


if __name__ == '__main__':
    unittest.main()
