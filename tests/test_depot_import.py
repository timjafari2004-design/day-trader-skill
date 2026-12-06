import concurrent.futures
import json
from pathlib import Path
import tempfile
import unittest

from daytrader.importer import (ImportError, ImportStore, build_snapshot, decimal_value,
                                normalize_row, parse_date, parse_transactions, valid_isin)
from daytrader.depot import SnapshotDepot, TradeRepublicReadOnlyDepot, validate_snapshot

ROOT = Path(__file__).resolve().parents[1]


def row(**changes):
    base = dict(date='2026-12-01T10:00:00+01:00', type='deposit', cash='1000.00', currency='EUR')
    base.update(changes)
    return base


class TransactionParsing(unittest.TestCase):
    def test_real_isin_checksum(self):
        for isin in ('DE0007164600', 'US0378331005', 'IE00B4L5Y983'):
            self.assertTrue(valid_isin(isin))
        for isin in ('DE0007164601', 'ABC', 'DE000716460O', '000007164600'):
            self.assertFalse(valid_isin(isin))

    def test_localized_decimal_requires_disambiguation(self):
        self.assertEqual(decimal_value('1.234,56'), decimal_value('1234.56'))
        self.assertEqual(decimal_value('1,234.56'), decimal_value('1234.56'))
        self.assertEqual(str(decimal_value('1.234', 'de')), '1234')
        self.assertEqual(str(decimal_value('1.234', 'en')), '1.234')
        for bad in ('1.234', '1,234', 'NaN', 'Infinity', '1e20', '1.23.45', '-0.0000000000001'):
            with self.assertRaises(ImportError):
                decimal_value(bad)

    def test_naive_timestamp_requires_explicit_original_zone(self):
        with self.assertRaises(ImportError):
            parse_date('2026-12-01T10:00:00')
        self.assertEqual(parse_date('2026-12-01T10:00:00', 'Europe/Berlin'), '2026-12-01T09:00:00Z')
        self.assertEqual(parse_date('2026-12-01T10:00:00+00:00'), '2026-12-01T10:00:00Z')

    def test_dst_ambiguous_and_nonexistent_times_rejected(self):
        for dt in ('2026-10-25T02:30:00', '2026-03-29T02:30:00'):
            with self.assertRaises(ImportError):
                parse_date(dt, 'Europe/Berlin')
        self.assertEqual(parse_date('2026-10-25T02:30:00+02:00'), '2026-10-25T00:30:00Z')

    def test_pytr_net_cashflow_does_not_subtract_costs_twice(self):
        content = 'Date;Type;Value;Note;ISIN;Shares;Fees;Taxes;ISIN2;Shares2\n2026-12-01T10:00:00;Buy;-441.00;SAP;DE0007164600;2;1.00;0;;\n'
        records, errors = parse_transactions(content, timezone='UTC', assume_eur=True)
        self.assertEqual(errors, [])
        self.assertEqual(records[0]['price'], '220')
        self.assertEqual(records[0]['cash'], '-441.00')
        records, errors = parse_transactions(content)
        self.assertTrue(errors)

    def test_pytr_sell_fee_and_tax_infer_gross_price(self):
        result = normalize_row(dict(Date='2026-12-01T10:00:00Z', Type='Sell', Value='97.00',
                                    ISIN='DE0007164600', Shares='1', Fees='1.00', Taxes='2.00'), assume_eur=True)
        self.assertEqual(result['price'], '100')
        self.assertEqual(result['cash'], '97.00')

    def test_english_and_german_examples(self):
        for name, locale in [('tr-transactions.csv','en'), ('pytr-transactions-de.csv','de')]:
            records, errors = parse_transactions((ROOT/'examples'/name).read_text(),
                decimal_locale=locale, timezone='Europe/Berlin', assume_eur=True)
            self.assertEqual(errors, [])
            snapshot = build_snapshot(records)
            self.assertEqual(snapshot['cash'], '9783.00')
            self.assertEqual(snapshot['realized_pnl'], '3.50')
            self.assertEqual(snapshot['positions'][0]['quantity'], '1')
            self.assertEqual(snapshot['fees'], '2.00')

    def test_json_and_pytr_jsonl(self):
        for fmt, content in [('json', json.dumps([row()])), ('jsonl', json.dumps(row())+'\n')]:
            records, errors = parse_transactions(content, fmt)
            self.assertEqual(errors, [])
            self.assertEqual(records[0]['cash'], '1000.00')

    def test_foreign_currency_never_relabelled(self):
        with self.assertRaises(ImportError):
            normalize_row(row(currency='USD'), assume_eur=True)

    def test_invalid_sign_or_precision_rejected(self):
        for changes in [dict(cash='-10'), dict(cash='10.001'), dict(fee='-1'), dict(fee='1'), dict(tax='1')]:
            with self.assertRaises(ImportError):
                normalize_row(row(**changes))

    def test_standalone_costs_never_count_informational_fields_twice(self):
        for kind in ('fees', 'taxes', 'interest_charge'):
            for costs in (dict(fee='1'), dict(tax='1')):
                with self.subTest(kind=kind, costs=costs), self.assertRaises(ImportError):
                    normalize_row(row(type=kind, cash='-1', **costs))
        records = [normalize_row(row()), normalize_row(row(type='fees',cash='-1')),
                   normalize_row(row(type='taxes',cash='-2'))]
        snap = build_snapshot(records)
        self.assertEqual(snap['fees'], '1.00')
        self.assertEqual(snap['taxes'], '2.00')
        self.assertEqual(snap['cash'], '997.00')

    def test_cash_gross_mismatch_rejected(self):
        with self.assertRaises(ImportError):
            normalize_row(row(type='buy', isin='DE0007164600', quantity='2', price='220', fee='1', cash='-440'))

    def test_capital_actions_rejected_not_silently_skipped(self):
        for changes in [dict(type='Split'), dict(isin2='DE0007164600'), dict(type='transfer_in', isin='DE0007164600', quantity='1', cash='0')]:
            with self.assertRaises(ImportError):
                normalize_row(row(**changes))

    def test_negative_cash_and_short_holdings_rejected(self):
        for record in [row(type='withdrawal', cash='-1'),
                       row(type='sell', isin='DE0007164600', quantity='1', price='1', cash='1')]:
            with self.assertRaises(ImportError):
                build_snapshot([normalize_row(record)])

    def test_same_content_external_ids_are_distinct(self):
        a, b = normalize_row(row(id='first')), normalize_row(row(id='second'))
        self.assertNotEqual(a['fingerprint'], b['fingerprint'])
        self.assertEqual(normalize_row(row(cash='1000.0'))['fingerprint'], normalize_row(row(cash='1000.00'))['fingerprint'])

    def test_fifo_and_income_performance(self):
        records = [row(), row(type='buy', isin='DE0007164600', quantity='2', price='10', fee='1', cash='-21'),
                   row(type='buy', isin='DE0007164600', quantity='1', price='20', fee='1', cash='-21'),
                   row(type='sell', isin='DE0007164600', quantity='2.5', price='30', fee='1', tax='2', cash='72'),
                   row(type='dividend', isin='DE0007164600', cash='3', tax='1')]
        snap = build_snapshot([normalize_row(r) for r in records])
        self.assertEqual(snap['realized_pnl'], '40.50')
        self.assertEqual(snap['positions'][0]['cost_basis'], '10.50')
        self.assertEqual(snap['unrealized_pnl'], '4.50')
        self.assertEqual(snap['income'], '3.00')
        self.assertEqual(snap['total_pnl'], '48.00')

    def test_transfer_in_requires_known_basis_and_transfer_out_relieve_fifo(self):
        a = normalize_row(row(type='transfer_in', isin='DE0007164600', quantity='2', unit_cost='10', cash='0'))
        b = normalize_row(row(type='transfer_out', isin='DE0007164600', quantity='1', cash='0'))
        snap = build_snapshot([a,b])
        self.assertEqual(snap['positions'][0]['cost_basis'], '10.00')
        self.assertEqual(snap['net_contributions'], '10.00')
        self.assertEqual(snap['total_pnl'], '0.00')

    def test_duplicate_and_unknown_headers_rejected(self):
        with self.assertRaises(ImportError):
            parse_transactions('date;date\na;b\n')
        self.assertTrue(parse_transactions('date;unknown\na;b\n')[1])

    def test_timestamp_fraction_order_is_chronological(self):
        later = normalize_row(row(date='2026-12-01T10:00:00.500000Z', type='withdrawal', cash='-1'))
        earlier = normalize_row(row(date='2026-12-01T10:00:00Z', cash='1'))
        self.assertEqual(build_snapshot([later,earlier])['cash'], '0.00')

    def test_invalid_json_unknown_format_and_empty_input(self):
        for content, fmt in [('invalid','json'), ('{}','xml'), ('[]','json'), ('', 'csv')]:
            with self.assertRaises(ImportError):
                parse_transactions(content,fmt)


class ImportLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ImportStore(Path(self.tmp.name)/'real-depot.sqlite')

    def test_connection_context_closes_after_success_and_exception(self):
        import sqlite3
        with self.store._connect() as db:
            self.assertEqual(db.execute('SELECT 1').fetchone(), (1,))
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute('SELECT 1')
        with self.assertRaises(ValueError):
            with self.store._connect() as failed:
                raise ValueError('test rollback')
        with self.assertRaises(sqlite3.ProgrammingError):
            failed.execute('SELECT 1')

    def test_preview_does_not_change_ledger_and_commit_is_exactly_once(self):
        preview = self.store.preview(json.dumps([row()]), 'json')
        self.assertEqual(self.store.snapshot()['cash'], '0.00')
        self.assertTrue(preview['can_commit'])
        self.assertEqual(self.store.commit(preview['preview_id'])['imported'], 1)
        with self.assertRaises(ImportError):
            self.store.commit(preview['preview_id'])
        self.assertEqual(self.store.snapshot()['cash'], '1000.00')

    def test_duplicates_id_conflict_and_identical_distinct_ids(self):
        preview = self.store.preview(json.dumps([row(id='a'),row(id='b')]), 'json')
        self.assertEqual(self.store.commit(preview['preview_id'])['imported'], 2)
        repeat = self.store.preview(json.dumps([row(id='a')]), 'json')
        self.assertEqual(repeat['duplicates'], 1)
        conflict = self.store.preview(json.dumps([row(id='a',cash='2000')]), 'json')
        self.assertTrue(conflict['errors'])
        self.assertEqual(self.store.snapshot()['cash'], '2000.00')

    def test_any_row_error_blocks_entire_batch(self):
        preview = self.store.preview(json.dumps([row(),row(currency='USD')]), 'json')
        self.assertFalse(preview['can_commit'])
        with self.assertRaises(ImportError):
            self.store.commit(preview['preview_id'])
        self.assertEqual(self.store.snapshot()['transaction_count'], 0)

    def test_incomplete_history_blocked(self):
        preview = self.store.preview(json.dumps([row(type='buy',isin='DE0007164600',quantity='1',price='10',cash='-10')]),'json')
        self.assertTrue(preview['errors'])

    def test_concurrent_commit_no_double_accounting(self):
        previews = [self.store.preview(json.dumps([row()]),'json')['preview_id'] for _ in range(2)]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.store.commit, previews))
        self.assertEqual(sum(r['imported'] for r in results), 1)
        self.assertEqual(self.store.snapshot()['cash'], '1000.00')

    def test_commit_revalidates_chronology_after_other_import(self):
        data = [row(), row(type='buy',isin='DE0007164600',quantity='1',price='10',cash='-10')]
        self.store.commit(self.store.preview(json.dumps(data),'json')['preview_id'])
        sale = row(date='2026-12-02T10:00:00Z',type='sell',isin='DE0007164600',quantity='1',price='11',cash='11')
        first = self.store.preview(json.dumps([dict(sale,id='sale-a')]),'json')
        second = self.store.preview(json.dumps([dict(sale,id='sale-b')]),'json')
        self.store.commit(first['preview_id'])
        with self.assertRaises(ImportError):
            self.store.commit(second['preview_id'])
        self.assertEqual(self.store.snapshot()['transaction_count'], 3)


class DepotBoundary(unittest.TestCase):
    def test_snapshot_only_reads_explicit_file(self):
        path = ROOT/'examples/depot-snapshot.json'
        before = path.read_bytes()
        snapshot = SnapshotDepot(path).snapshot()
        self.assertEqual(snapshot['cash'], '9783.00')
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(snapshot['positions'][0]['live_quote'])

    def test_snapshot_invalid_isin_currency_and_duplicate(self):
        raw = json.loads((ROOT/'examples/depot-snapshot.json').read_text())
        for data in [dict(raw,currency='USD'),dict(raw,positions=raw['positions']*2)]:
            with self.assertRaises(ImportError):
                validate_snapshot(data)

    def test_snapshot_unknown_basis_or_fractional_cash_rejected(self):
        raw = json.loads((ROOT/'examples/depot-snapshot.json').read_text())
        for changes in [dict(cash='1.001'), dict(positions=[{'isin':'DE0007164600','quantity':'1'}])]:
            with self.assertRaises(ImportError):
                validate_snapshot(dict(raw,**changes))

    def test_read_adapter_emits_only_exact_allowlisted_payloads(self):
        calls = []
        def fetch(payload):
            calls.append(payload)
            if payload['type'] == 'cash':
                return [{'currencyId':'EUR','amount':'50'}]
            return {'categories':[{'positions':[{'isin':'DE0007164600','netSize':'2','averageBuyIn':'100'}]}]}
        adapter = TradeRepublicReadOnlyDepot(fetch,'ACCOUNT', amounts_in_eur=True)
        snapshot = adapter.snapshot(as_of='2026-12-01T10:00:00Z')
        self.assertEqual(calls,[{'type':'compactPortfolioByType','secAccNo':'ACCOUNT'},{'type':'cash'}])
        self.assertIsNone(snapshot['equity'])
        self.assertIsNone(snapshot['positions'][0]['price'])
        self.assertFalse(hasattr(adapter,'place_order'))
        self.assertFalse(hasattr(adapter,'request'))

    def test_adapter_requires_eur_and_external_capture_time(self):
        with self.assertRaises(ImportError):
            TradeRepublicReadOnlyDepot(lambda x: {},'ACCOUNT')
        adapter = TradeRepublicReadOnlyDepot(lambda x: {},'ACCOUNT',amounts_in_eur=True)
        with self.assertRaises(ImportError):
            adapter.snapshot()


if __name__ == '__main__':
    unittest.main()
