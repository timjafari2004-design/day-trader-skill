"""All eleven UI skill runners execute original logic with invented data only."""
import copy
import json
from pathlib import Path
import socket
import subprocess
import unittest
from unittest.mock import patch

from daytrader import demo_skills as demo


class DemoSkillExecution(unittest.TestCase):
    def test_all_eleven_are_offline_json_safe_and_account_independent(self):
        account = {'cash': '500.00', 'currency': 'EUR', 'positions': [{'isin': 'ZZ0000000016'}]}
        before = copy.deepcopy(account)
        with patch('urllib.request.urlopen', side_effect=AssertionError('network forbidden')), \
             patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')), \
             patch.object(subprocess, 'run', side_effect=AssertionError('commands forbidden')), \
             patch.object(Path, 'read_text', side_effect=AssertionError('fixture reads forbidden')):
            for skill in demo.TOOLS:
                with self.subTest(skill=skill):
                    result = demo.run_skill(skill, demo_snapshot=account)
                    self.assertEqual(result['skill'], skill)
                    self.assertTrue(result['synthetic'])
                    self.assertEqual(result['currency'], 'USD')
                    self.assertEqual(result['symbol'], 'DEMO')
                    self.assertEqual(result['date'], '2026-12-07')
                    self.assertEqual(result['timezone'], 'America/New_York')
                    self.assertTrue(result['summary'])
                    self.assertTrue(result['data'])
                    serialized = json.dumps(result, allow_nan=False)
                    for forbidden in ('TSLA', 'Tesla', 'Pelosi', 'Nancy', 'AAPL', 'Apple'):
                        self.assertNotIn(forbidden, serialized)
        self.assertEqual(account, before)

    def test_each_card_calls_its_original_strategy_or_parser(self):
        original_functions = {
            'trader-scanner': 'scan_orb', 'trader-news': 'parse_rss',
            'trader-entry': 'evaluate', 'trader-exit': 'compute',
            'trader-timemachine': 'time_machine', 'trader-budget': 'size_trade',
            'trader-risk': 'check', 'trader-broker': 'ticket_json',
            'trader-alerts': 'evaluate', 'trader-analyst': 'analyse', 'trader-pelosi': 'parse_ptr_text'}
        for skill, function in original_functions.items():
            with self.subTest(skill=skill):
                module = demo._tool(skill)
                with patch.object(module, function, wraps=getattr(module, function)) as original:
                    demo.run_skill(skill)
                    self.assertTrue(original.called)

    def test_entry_waits_then_triggers_without_future_bars(self):
        waiting = demo.run_skill('trader-entry', {'at': '09:40'})
        triggered = demo.run_skill('trader-entry', {'at': '10:15'})
        self.assertNotEqual(waiting['data']['entry']['status'], 'triggered')
        self.assertIsNone(waiting['data']['plan'])
        self.assertEqual(triggered['data']['entry']['status'], 'triggered')
        self.assertLess(triggered['data']['plan']['stop'], triggered['data']['plan']['entry'])
        self.assertGreater(triggered['data']['plan']['target'], triggered['data']['plan']['entry'])
        self.assertIsNone(demo.run_skill('trader-exit', {'at': '09:40'})['data']['plan'])

    def test_level_and_stop_parameters_change_real_computation(self):
        untriggered = demo.run_skill('trader-entry', {'setup': 'level', 'level': 200})
        self.assertNotEqual(untriggered['data']['entry']['status'], 'triggered')
        base = demo.run_skill('trader-exit')['data']['plan']
        changed = demo.run_skill('trader-exit', {'stop_rule': 'or-low', 'target_r': 3})['data']['plan']
        self.assertLess(changed['stop'], base['stop'])
        self.assertGreater(changed['target'], base['target'])

    def test_scanner_runs_both_modes_on_invented_prices(self):
        intraday = demo.run_skill('trader-scanner')['data']
        self.assertEqual(intraday['counts']['requested'], 1)
        self.assertEqual(intraday['hits'][0]['symbol'], 'DEMO')
        daily = demo.run_skill('trader-scanner', {'mode': 'daily'})['data']
        self.assertIn('breakout_20d', daily['setups'][0])

    def test_sizing_and_oversized_risk_check_are_effective(self):
        small = demo.run_skill('trader-budget')['data']['proposal']
        larger = demo.run_skill('trader-budget', {'budget_usd': 1000})['data']['proposal']
        self.assertLess(int(small['qty']), int(larger['qty']))
        safe = demo.run_skill('trader-risk')['data']['risk']
        unsafe = demo.run_skill('trader-risk', {'quantity_override': 100})['data']['risk']
        self.assertEqual(safe['pass'], 1)
        self.assertEqual(unsafe['block'], 1)
        self.assertTrue(unsafe['results'][0]['reasons'])

    def test_broker_exposes_a_manual_ticket_without_dispatch_tool(self):
        result = demo.run_skill('trader-broker')
        ticket = result['data']['ticket']
        self.assertNotIn('tool', ticket)
        self.assertNotIn('tool_input', ticket)
        self.assertEqual(ticket['execution'], 'manual_proposal_only')
        self.assertTrue(ticket['paper'])
        self.assertTrue(ticket['ready'])
        self.assertNotIn('place_stock_order', json.dumps(result))

    def test_alerts_fire_once_and_respect_the_entered_quote(self):
        crossed = demo.run_skill('trader-alerts', {'alert_price': 103})['data']
        between = demo.run_skill('trader-alerts', {'alert_price': 100.5})['data']
        self.assertTrue(crossed['rings'])
        self.assertEqual(crossed['repeated_rings'], [])
        self.assertEqual(between['rings'], [])

    def test_analyst_has_yoy_ttm_and_derived_q4_from_fictional_filing(self):
        result = demo.run_skill('trader-analyst')['data']['report']
        self.assertTrue(result['rows'])
        self.assertGreater(result['rows'][0]['revenue_yoy'], 0)
        self.assertIn('revenue', result['ttm'])
        self.assertTrue(any(row['derived'] for row in result['rows']))
        self.assertEqual(len(demo.run_skill('trader-analyst', {'quarters': 2})['data']['report']['rows']), 2)

    def test_news_and_disclosures_parse_invented_sources_and_amount_ranges(self):
        news = demo.run_skill('trader-news')['data']['items']
        self.assertEqual(len(news), 2)
        self.assertTrue(any('earnings' in item['tags'] for item in news))
        self.assertTrue(all(item['link'].startswith('https://example.invalid/') for item in news))
        report = demo.run_skill('trader-pelosi')['data']['report']
        self.assertIn('Erika Beispiel', report['name'])
        row = report['rows'][0]
        self.assertEqual((row['amount_low'], row['amount_high']), (1001, 15000))
        self.assertEqual(row['days_to_disclose'], 27)
        self.assertEqual(row['ticker'], 'DEMO')

    def test_time_machine_is_deterministic_and_excludes_current_day_from_pool(self):
        args = {'replays': 100, 'seed': 123}
        first = demo.run_skill('trader-timemachine', args)['data']
        second = demo.run_skill('trader-timemachine', args)['data']
        self.assertEqual(first, second)
        self.assertLess(first['mc']['pool_to'], demo.DAY)
        self.assertGreaterEqual(first['mc']['pool_sessions'], 10)
        self.assertGreater(first['history']['sessions'], 0)

    def test_rejects_untrusted_parameters_without_side_effects(self):
        for skill, params in [('../trader-risk', {}), ('trader-news', {'url': 'https://example.org'}),
                              ('trader-news', {'command': 'whoami'}), ('trader-entry', {'at': '2026-12-08'}),
                              ('trader-entry', {'setup': 'short'}), ('trader-budget', {'budget_usd': 'NaN'}),
                              ('trader-exit', {'target_r': None}), ('trader-risk', {'quantity_override': 1.5}),
                              ('trader-timemachine', {'replays': 100000000}),
                              ('trader-timemachine', {'seed': 1.5}), ('trader-analyst', []),
                              ('trader-broker', {'paper': False})]:
            with self.subTest(skill=skill, params=params):
                with self.assertRaises(ValueError):
                    demo.run_skill(skill, params)


if __name__ == '__main__':
    unittest.main()
