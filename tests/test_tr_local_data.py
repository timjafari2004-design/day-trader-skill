"""Concrete source-shaped TR responses; synthetic local data, no credentials."""
import ast
import asyncio
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from daytrader.tr_local_data import (
    LocalDataError, normalize_cash, normalize_portfolio, normalize_timeline_page,
    normalize_transaction_details, read_history, read_history_async,
    read_request, token_expiry,
)


def event(identifier='e1', **changes):
    data = {'id':identifier,'timestamp':'2026-12-07T10:00:00.000+0100',
            'title':'SAP SE','subtitle':'Kauf','eventType':'TRADE_INVOICE',
            'amount':{'value':-51.0,'currencyId':'EUR'},
            'action':{'type':'timelineDetail','payload':identifier}}
    data.update(changes)
    return data


def page(items, after=None):
    return {'items':items,'cursors':{'after':after}}


class LocalReadData(unittest.TestCase):
    def test_python39_parse_and_no_runtime_dependency(self):
        path = Path(__file__).resolve().parents[1]/'daytrader/tr_local_data.py'
        ast.parse(path.read_text(),feature_version=(3,9))

    def test_only_source_backed_read_payloads(self):
        self.assertEqual(read_request('cash'),{'type':'cash'})
        self.assertEqual(read_request('portfolio',account_number='local-account'),
                         {'type':'compactPortfolioByType','secAccNo':'local-account'})
        self.assertEqual(read_request('transactions'),{'type':'timelineTransactions','after':None})
        self.assertEqual(read_request('transactions',after='opaque-cursor'),
                         {'type':'timelineTransactions','after':'opaque-cursor'})
        self.assertEqual(read_request('transaction_details',event_id='e1'),
                         {'type':'timelineDetailV2','id':'e1'})
        for request in [('createOrder',{}),('cancelOrder',{}),('portfolio',{}),
                        ('cash',{'event_id':'e1'}),('transactions',{'after':'\n'})]:
            with self.subTest(request=request),self.assertRaises(LocalDataError):
                read_request(request[0],**request[1])

    def test_all_cash_currencies_preserved_without_fake_eur_conversion(self):
        result = normalize_cash([{'currencyId':'EUR','amount':'10.20'},
                                 {'currencyId':'USD','amount':'-2.5'}])
        self.assertEqual(result['balances'][0]['amount'],'10.20')
        self.assertEqual(result['balances'][1]['currency'],'USD')
        self.assertEqual(result['balances'][1]['amount'],'-2.5')
        with self.assertRaises(LocalDataError):
            normalize_cash({'amount':'10'})

    def test_unknown_cash_amount_keeps_row_and_huge_exponents_are_safe(self):
        for value in (None,'NaN','1e-1000000000'):
            result = normalize_cash([{'currencyId':'EUR','amount':value}])
            self.assertIsNone(result['balances'][0]['amount'])
            self.assertTrue(result['warnings'])

    def test_missing_cost_basis_never_hides_a_real_position(self):
        raw = {'categories':[{'positions':[{'isin':'DE0007164600','netSize':'2.5'}]}]}
        result = normalize_portfolio(raw)
        self.assertEqual(len(result['positions']),1)
        position = result['positions'][0]
        self.assertEqual(position['isin'],'DE0007164600')
        self.assertEqual(position['quantity'],'2.5')
        self.assertTrue(position['isin_valid'])
        for key in ('average_cost','currency','price','market_value','unrealized_pnl'):
            self.assertIsNone(position[key])
        self.assertIs(result['raw'],raw)
        self.assertTrue(result['warnings'])

    def test_old_field_inside_verified_category_preserved_and_bad_isin_visible(self):
        raw = {'categories':[{'positions':[{'instrumentId':'changed-format','netSize':'0','averageBuyIn':'5'}]}]}
        result = normalize_portfolio(raw)
        self.assertEqual(result['positions'][0]['isin'],'changed-format')
        self.assertFalse(result['positions'][0]['isin_valid'])
        self.assertEqual(result['positions'][0]['quantity'],'0')
        self.assertEqual(result['positions'][0]['average_cost'],'5')
        with self.assertRaises(LocalDataError):
            normalize_portfolio({'positions':[]})

    def test_timeline_offset_normalized_and_unknown_fields_kept_raw(self):
        original=event(newUnknownField={'probe':True})
        parsed=normalize_timeline_page(page([original]))
        item=parsed['items'][0]
        self.assertEqual(item['timestamp'],'2026-12-07T09:00:00Z')
        self.assertEqual(item['cash_amount'],'-51.0')
        self.assertTrue(item['has_details'])
        self.assertIn('newUnknownField',item['raw'])
        with self.assertRaises(LocalDataError):
            normalize_timeline_page({'items':[]})

    def test_transaction_currency_current_legacy_and_conflict(self):
        for amount in ({'currency':'EUR','value':-75.6}, {'currencyId':'USD','value':1}):
            result=normalize_timeline_page(page([event(amount=amount)]))['items'][0]
            self.assertEqual(result['currency'],amount.get('currency') or amount.get('currencyId'))
            self.assertEqual(result['warnings'],[])
        result=read_history(lambda payload:page([event(amount={
            'currency':'EUR','currencyId':'USD','value':-75.6})]))
        self.assertIsNone(result['items'][0]['currency'])
        self.assertEqual(result['items'][0]['cash_amount'],'-75.6')
        self.assertTrue(result['warnings'])
        self.assertEqual(result['items'][0]['raw']['amount']['currency'],'EUR')

    def test_paginate_full_history_deduplicates_page_overlap(self):
        requests=[]
        def query(payload):
            requests.append(payload)
            return page([event('one'),event('two')],'next') if payload['after'] is None else page([event('two'),event('three')])
        result=read_history(query)
        self.assertTrue(result['complete'])
        self.assertEqual(result['reason'],'end_of_history')
        self.assertEqual(result['pages'],2)
        self.assertEqual([item['id'] for item in result['items']],['one','two','three'])
        self.assertEqual(requests,[{'type':'timelineTransactions','after':None},
                                   {'type':'timelineTransactions','after':'next'}])

    def test_page_limit_is_explicit_incomplete_with_resume_cursor(self):
        result=read_history(lambda payload:page([event()],'resume'),max_pages=1)
        self.assertFalse(result['complete'])
        self.assertEqual(result['reason'],'page_limit')
        self.assertEqual(result['next_cursor'],'resume')
        self.assertEqual(result['pages'],1)

    def test_repeated_cursor_stops_without_claiming_complete_history(self):
        calls=[]
        def query(payload):
            calls.append(payload)
            return page([event()],'cycle')
        result=read_history(query)
        self.assertFalse(result['complete'])
        self.assertEqual(result['reason'],'repeated_cursor')
        self.assertEqual(len(calls),2)
        self.assertTrue(result['warnings'])

    def test_empty_page_with_next_cursor_is_not_end_of_history(self):
        result=read_history(lambda payload:page([],'more'),max_pages=1)
        self.assertFalse(result['complete'])
        self.assertEqual(result['next_cursor'],'more')

    def test_details_only_for_matching_detail_action_no_document_download(self):
        requests=[]
        def query(payload):
            requests.append(payload)
            if payload['type']=='timelineTransactions':
                return page([event('yes'),event('no',action={'type':'openExternalUrl','payload':'https://invalid'})])
            return {'sections':[{'type':'documents','title':'Dokumente','data':[
                {'title':'Abrechnung','detail':{'text':'Original'},'action':{'payload':'https://invalid/signed-document'}}]}]}
        result=read_history(query,details=True)
        self.assertTrue(result['complete'])
        self.assertEqual(list(result['details']),['yes'])
        self.assertEqual(requests[-1],{'type':'timelineDetailV2','id':'yes'})
        self.assertEqual(len(requests),2)
        self.assertEqual(result['details']['yes']['fields'][0]['title'],'Abrechnung')
        with self.assertRaises(LocalDataError):
            normalize_transaction_details({})

    def test_transport_exception_is_sanitized(self):
        def broken(payload):
            raise RuntimeError('SECRET-TEST-TOKEN')
        with self.assertRaises(LocalDataError) as raised:
            read_history(broken)
        self.assertNotIn('SECRET-TEST-TOKEN',str(raised.exception))

    def test_limits_refuse_invalid_types(self):
        for limit in (0,-1,True,10001,'10'):
            with self.assertRaises(LocalDataError):
                read_history(lambda payload:page([]),max_pages=limit)

    def test_async_history_same_schema_and_details(self):
        requests=[]
        async def query(payload):
            requests.append(payload)
            return page([event()]) if payload['type']=='timelineTransactions' else {'sections':[]}
        result=asyncio.run(read_history_async(query,details=True))
        self.assertTrue(result['complete'])
        self.assertIn('e1',result['details'])
        self.assertEqual(len(requests),2)

    def test_expiry_is_only_unverified_hint_and_never_contains_token(self):
        data=base64.urlsafe_b64encode(json.dumps({'exp':1700000000,'privateClaim':'secret'}).encode()).decode().rstrip('=')
        token='header.'+data+'.signature'
        result=token_expiry(token,datetime(2026,12,7,tzinfo=timezone.utc))
        self.assertTrue(result['known'])
        self.assertFalse(result['verified'])
        self.assertTrue(result['expired'])
        self.assertNotIn('secret',json.dumps(result))
        self.assertNotIn(token,json.dumps(result))
        self.assertFalse(token_expiry('invalid')['known'])


if __name__=='__main__':
    unittest.main()
