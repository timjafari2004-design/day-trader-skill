"""HTTP integration checks for the private, fictional EUR 500 preview.

These checks use a fresh directory and real loopback HTTP requests. They never
load brokerage credentials or contact market-data services.
"""
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest import mock

from daytrader.server import create_server


class PrivatePreviewHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.server = None
        self.thread = None
        self.start()
        self.addCleanup(self.stop)

    def start(self, public_origin=None):
        self.server = create_server(self.directory, host='127.0.0.1', port=0,
                                    demo=True, require_auth=True, public_origin=public_origin)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.origin = 'http://127.0.0.1:' + str(self.port)

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=3)
            self.server = None

    def request(self, method, path, payload=None, *, cookie=None, token=None, origin=None, host=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        headers = {}
        if host:
            headers['Host'] = host
        if origin is not None:
            headers['Origin'] = origin
        if cookie:
            headers['Cookie'] = cookie
        if token:
            headers['X-CSRF-Token'] = token
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(payload)
        else:
            body = None
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read().decode('utf-8')
            received = dict(response.getheaders())
            data = json.loads(raw) if received.get('Content-Type','').startswith('application/json') else raw
            return response.status, received, data
        finally:
            connection.close()

    def access_code(self):
        return (self.directory/'auth/access-code.txt').read_text().strip()

    def login(self, *, origin=None, host=None):
        status, headers, data = self.request('POST', '/api/login', {'code':self.access_code()},
                                             origin=origin or self.origin, host=host)
        self.assertEqual(status, 200, data)
        self.assertIn('Set-Cookie', headers)
        cookie = headers['Set-Cookie'].split(';',1)[0]
        status, _, dashboard = self.request('GET','/api/dashboard',cookie=cookie,host=host)
        self.assertEqual(status,200,dashboard)
        return cookie, dashboard['csrf_token'], dashboard

    def test_unauthorized_api_and_export_do_not_leak_account(self):
        for path in ('/api/dashboard','/api/export','/api/decisions'):
            with self.subTest(path=path):
                status, headers, body = self.request('GET',path)
                self.assertEqual(status,401,body)
                self.assertEqual(headers['Cache-Control'],'no-store')
                self.assertNotIn('500.00',json.dumps(body))
                self.assertNotIn('positions',body)
                self.assertNotIn('csrf_token',body)
        for path in ('/api/proposals','/api/paper/fill','/api/demo/step','/api/import/preview'):
            with self.subTest(path=path):
                status, _, body = self.request('POST',path,{})
                self.assertEqual(status,401,body)

    def test_root_redirects_and_login_page_is_public(self):
        status, headers, _ = self.request('GET','/')
        self.assertIn(status,(302,303,307))
        self.assertEqual(headers['Location'],'/login')
        status, _, page = self.request('GET','/login')
        self.assertEqual(status,200)
        self.assertIn('Zugang',page)
        self.assertNotIn(self.access_code(),page)

    def test_wrong_code_and_foreign_origin_cannot_create_session(self):
        status, headers, _ = self.request('POST','/api/login',{'code':'wrong-code'},origin=self.origin)
        self.assertIn(status,(401,403))
        self.assertNotIn('Set-Cookie',headers)
        status, headers, _ = self.request('POST','/api/login',{'code':self.access_code()},origin='https://evil.invalid')
        self.assertEqual(status,403)
        self.assertNotIn('Set-Cookie',headers)
        status, _, _ = self.request('POST','/api/login',{'code':self.access_code()},host='evil.invalid',origin='https://evil.invalid')
        self.assertEqual(status,403)

    def test_login_cookie_and_fictional_initial_balance(self):
        cookie, token, dashboard = self.login()
        self.assertTrue(cookie)
        self.assertTrue(token)
        self.assertTrue(dashboard['demo'])
        self.assertEqual(dashboard['paper']['cash'],'500.00')
        self.assertEqual(dashboard['paper']['equity'],'500.00')
        self.assertEqual(dashboard['paper']['positions'],[])
        self.assertEqual(len(dashboard['skills']),11)
        self.assertEqual(len({item['name'] for item in dashboard['skills']}),11)
        _, headers, _ = self.request('POST','/api/login',{'code':self.access_code()},origin=self.origin)
        flags = headers['Set-Cookie'].lower()
        self.assertIn('httponly',flags)
        self.assertIn('samesite=strict',flags)
        self.assertIn('path=/',flags)
        self.assertNotIn('; secure',flags)

    def test_all_mutations_require_session_csrf_and_same_origin(self):
        cookie, token, _ = self.login()
        for headers in ({}, {'token':'wrong'}, {'token':token,'origin':'https://evil.invalid'}):
            with self.subTest(headers=headers):
                status, _, _ = self.request('POST','/api/demo/step',{},cookie=cookie,**headers)
                self.assertEqual(status,403)
        status, _, _ = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(status,200)

    def test_csrf_tokens_are_bound_to_each_session(self):
        first, first_token, _ = self.login()
        second, second_token, _ = self.login()
        self.assertNotEqual(first,second)
        self.assertNotEqual(first_token,second_token)
        status, _, _ = self.request('POST','/api/demo/step',{},cookie=second,token=first_token,origin=self.origin)
        self.assertEqual(status,403)
        status, _, result = self.request('POST','/api/demo/step',{},cookie=second,token=second_token,origin=self.origin)
        self.assertEqual(status,200,result)

    def test_demo_rejects_real_transaction_import(self):
        cookie, token, _ = self.login()
        for path in ('/api/import/preview','/api/import/commit'):
            status, _, body = self.request('POST',path,{},cookie=cookie,token=token,origin=self.origin)
            self.assertEqual(status,403,body)

    def test_export_requires_session_and_contains_fictional_balance(self):
        cookie, _, _ = self.login()
        status, headers, exported = self.request('GET','/api/export',cookie=cookie)
        self.assertEqual(status,200,exported)
        self.assertIn('attachment',headers.get('Content-Disposition',''))
        self.assertEqual(exported['paper']['cash'],'500.00')
        self.assertNotIn(self.access_code(),json.dumps(exported))
        self.assertNotIn('csrf_token',exported)

    def test_logout_revokes_cookie_and_needs_csrf(self):
        cookie, token, _ = self.login()
        status, _, _ = self.request('POST','/api/logout',{},cookie=cookie,origin=self.origin)
        self.assertEqual(status,403)
        status, _, body = self.request('POST','/api/logout',{},cookie=cookie,token=token,origin=self.origin)
        self.assertEqual(status,200,body)
        status, _, _ = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(status,401)

    def post_authenticated(self, path, payload, cookie, token, expected=200):
        status, _, result = self.request('POST',path,payload,cookie=cookie,token=token,origin=self.origin)
        self.assertEqual(status,expected,result)
        return result

    def test_buy_step_sell_profit_and_decisions_persist_on_restart(self):
        cookie, token, _ = self.login()
        proposal = self.post_authenticated('/api/proposals',
            {'side':'buy','quantity':'10','stop':'24','target':'28','reason':'Integration Gewinnfall'},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':proposal['id']},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':proposal['id']},cookie,token,expected=400)
        self.post_authenticated('/api/demo/step',{},cookie,token)
        sale = self.post_authenticated('/api/proposals',
            {'side':'sell','quantity':'10','reason':'Manueller Demo-Ausstieg'},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':sale['id']},cookie,token)
        _, _, before = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(before['paper']['cash'],'505.00')
        self.assertEqual(before['paper']['performance']['realized_pnl'],'5.00')
        self.assertEqual(before['paper']['performance']['fees'],'2.00')
        self.assertEqual(before['paper']['positions'],[])
        kinds = [item['kind'] for item in before['decisions']]
        self.assertEqual(kinds.count('proposal'),2)
        self.assertEqual(kinds.count('fill'),2)
        self.assertIn('step',kinds)
        self.stop()
        self.start()
        _, _, after = self.login()
        self.assertEqual(after['paper']['cash'],'505.00')
        self.assertEqual(after['demo_scenario']['step'],1)
        self.assertEqual({item['id'] for item in before['decisions']},
                         {item['id'] for item in after['decisions']})

    def test_loss_case_is_realized_after_explicit_manual_exit(self):
        cookie, token, _ = self.login()
        proposal = self.post_authenticated('/api/proposals',
            {'side':'buy','quantity':'10','stop':'24','target':'28'},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':proposal['id']},cookie,token)
        for _ in range(4):
            self.post_authenticated('/api/demo/step',{},cookie,token)
        sale = self.post_authenticated('/api/proposals',{'side':'sell','quantity':'10'},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':sale['id']},cookie,token)
        _, _, dashboard = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(dashboard['paper']['cash'],'494.00')
        self.assertEqual(dashboard['paper']['performance']['realized_pnl'],'-6.00')
        self.assertEqual(dashboard['paper']['performance']['fees'],'2.00')

    def test_declined_expired_and_real_instrument_proposals_cannot_fill(self):
        cookie, token, _ = self.login()
        args = {'side':'buy','quantity':'2','stop':'24','target':'28'}
        self.post_authenticated('/api/proposals',dict(args,isin='DE0007164600'),cookie,token,expected=400)
        self.post_authenticated('/api/proposals',dict(args,quantity='20'),cookie,token,expected=400)
        first = self.post_authenticated('/api/proposals',args,cookie,token)
        self.post_authenticated('/api/proposals/decline',
            {'proposal_id':first['id'],'reason':'Nicht gewählt'},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':first['id']},cookie,token,expected=400)
        second = self.post_authenticated('/api/proposals',args,cookie,token)
        self.post_authenticated('/api/demo/step',{},cookie,token)
        self.post_authenticated('/api/paper/fill',{'proposal_id':second['id']},cookie,token,expected=400)
        _, _, dashboard = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(dashboard['paper']['cash'],'500.00')
        self.assertEqual(dashboard['paper']['positions'],[])
        self.assertIn('decline',{entry['kind'] for entry in dashboard['decisions']})
        self.assertIn('expired',{entry['status'] for entry in dashboard['proposals']})

    def test_all_eleven_skills_run_offline_without_executing_trades(self):
        cookie, token, dashboard = self.login()
        outbound = []
        connect = socket.socket.connect
        def loopback_only(sock, address):
            if not isinstance(address,tuple) or address[0] not in ('127.0.0.1','::1','localhost'):
                outbound.append(address)
                raise OSError('External connections forbidden in private-preview test')
            return connect(sock,address)
        with mock.patch.object(socket.socket,'connect',loopback_only):
            for skill in dashboard['skills']:
                with self.subTest(skill=skill['name']):
                    result = self.post_authenticated('/api/skills/run',
                        {'skill':skill['name'],'parameters':{}},cookie,token)
                    self.assertEqual(result['skill'],skill['name'])
        self.assertEqual(outbound,[])
        _, _, after = self.request('GET','/api/dashboard',cookie=cookie)
        self.assertEqual(after['paper']['cash'],'500.00')
        self.assertEqual(after['paper']['positions'],[])
        recorded = [item for item in after['decisions'] if item['kind']=='skill']
        self.assertEqual(len(recorded),11)
        self.assertEqual({item['payload']['skill'] for item in recorded},
                         {item['name'] for item in dashboard['skills']})

    def test_secure_cookie_on_configured_https_origin(self):
        self.stop()
        self.start(public_origin='https://private-preview.example')
        status, headers, body = self.request('POST','/api/login',{'code':self.access_code()},
            host='private-preview.example',origin='https://private-preview.example')
        self.assertEqual(status,200,body)
        self.assertIn('; secure',headers['Set-Cookie'].lower())
        self.assertIn('httponly',headers['Set-Cookie'].lower())

    def test_restart_keeps_access_code_and_demo_account(self):
        code = self.access_code()
        self.login()
        self.stop()
        self.start()
        self.assertEqual(self.access_code(),code)
        _, _, dashboard = self.login()
        self.assertEqual(dashboard['paper']['cash'],'500.00')


if __name__ == '__main__':
    unittest.main()
