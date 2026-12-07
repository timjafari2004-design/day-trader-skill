"""Essential local reader checks. No broker, credentials or iPhone needed."""
import ast
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from daytrader.tr_local import (ENDPOINT, LocalProbeError, LocalReader, _connect,
                               save_data, secure_prompt, show)
from daytrader.tr_local_data import read_request


class Session:
    def __init__(self):
        self.cookie = 'tr_session=fixture'
        self.forced = 0
        self.reads = 0
    def ensure_fresh(self, force=False):
        if force:
            self.forced += 1
            self.cookie = 'tr_session=renewed-fixture'
    def cookie_header(self):
        return self.cookie
    def record_read_success(self):
        self.reads += 1
    def session_info(self):
        return {'read_success_count':self.reads,'refresh_count':self.forced}


class Socket:
    def __init__(self, error=False):
        self.sent = []
        self.frames = ['connected']
        self.closed = False
        self.error = error
    def send(self, frame):
        self.sent.append(frame)
        if not frame.startswith('sub '):
            return
        _, identifier, raw = frame.split(' ',2)
        payload = json.loads(raw)
        if self.error:
            self.frames.append(identifier+' E '+json.dumps([{'errorCode':'SESSION_EXPIRED','secret':'DO-NOT-LOG'}]))
        elif payload['type'] == 'cash':
            self.frames.append(identifier+' A '+json.dumps([{'currencyId':'EUR','amount':'500.10'}]))
        elif payload['type'] == 'compactPortfolioByType':
            self.frames.append(identifier+' A '+json.dumps({'categories':[{'positions':[{'isin':'DE0007164600','netSize':'1.25','name':'Erfundener Test'}]}]}))
        else:
            self.frames.append(identifier+' A '+json.dumps({'items':[{'id':'test-event','timestamp':'2026-12-07T10:00:00.425+0000','title':'Testbuchung','amount':{'value':-25.05,'currency':'EUR'}}],'cursors':{'after':None}}))
    def recv(self):
        return self.frames.pop(0)
    def settimeout(self, seconds):
        self.timeout = seconds
    def close(self):
        self.closed = True


class LocalReaderTests(unittest.TestCase):
    def test_reads_cash_fractional_positions_and_transactions_without_cost_basis(self):
        session, socket = Session(), Socket()
        reader = LocalReader(session,'fixture-account',connect=lambda cookie:socket)
        snapshot = reader.snapshot()
        self.assertEqual(snapshot['cash']['balances'][0]['amount'],'500.10')
        self.assertEqual(snapshot['portfolio']['positions'][0]['quantity'],'1.25')
        self.assertIsNone(snapshot['portfolio']['positions'][0]['average_cost'])
        self.assertEqual(snapshot['transactions']['items'][0]['currency'],'EUR')
        self.assertEqual(snapshot['transactions']['items'][0]['cash_amount'],'-25.05')
        self.assertEqual(snapshot['transactions']['items'][0]['timestamp'],'2026-12-07T10:00:00.425000Z')
        self.assertTrue(snapshot['transactions']['complete'])
        self.assertNotIn('tr_session',json.dumps(snapshot,default=str))
        payloads = [json.loads(frame.split(' ',2)[2]) for frame in socket.sent if frame.startswith('sub ')]
        self.assertEqual([p['type'] for p in payloads],['cash','compactPortfolioByType','timelineTransactions'])
        self.assertEqual(session.reads,3)

    def test_orders_and_arbitrary_fields_are_blocked_before_any_connection(self):
        connections=[]
        reader=LocalReader(Session(),'fixture-account',connect=lambda cookie:connections.append(cookie))
        for payload in ({'type':'order'},{'type':'cancelOrder'},{'type':'cash','token':'forbidden'},
                        {'type':'compactPortfolioByType','secAccNo':'other-account'}):
            with self.assertRaises(LocalProbeError):
                reader.query(payload)
        self.assertEqual(connections,[])

    def test_normal_refresh_reconnects_and_only_retries_idempotent_read_once(self):
        session=Session();sockets=[Socket(error=True),Socket()]; cookies=[]
        def connect(cookie):
            cookies.append(cookie)
            return sockets[len(cookies)-1]
        reader=LocalReader(session,'fixture-account',connect)
        self.assertEqual(reader.query(read_request('cash'))[0]['amount'],'500.10')
        self.assertEqual(session.forced,1)
        self.assertTrue(sockets[0].closed)
        self.assertNotEqual(cookies[0],cookies[1])
        self.assertTrue(sockets[1].sent[-1].startswith('unsub '))

    def test_connection_failure_does_not_disclose_exception_or_cookie(self):
        def fail(cookie):
            raise RuntimeError(cookie+' PERSONAL-DATA')
        with self.assertRaises(LocalProbeError) as caught:
            LocalReader(Session(),'fixture-account',fail).query(read_request('cash'))
        self.assertEqual(caught.exception.code,'READ_NETWORK')
        self.assertNotIn('fixture',str(caught.exception))
        self.assertNotIn('PERSONAL-DATA',str(caught.exception))

    def test_tls_fixed_target_and_redirects_disabled(self):
        calls=[]
        module=types.ModuleType('websocket')
        module.create_connection=lambda *args,**kwargs:calls.append((args,kwargs))
        with patch('importlib.metadata.version',return_value='1.8.0'),patch.dict(sys.modules,{'websocket':module}):
            _connect('tr_session=fixture')
        args,kwargs=calls[0]
        self.assertEqual(args,(ENDPOINT,))
        self.assertEqual(kwargs['redirect_limit'],0)
        self.assertEqual(kwargs['sslopt']['cert_reqs'],ssl.CERT_REQUIRED)
        self.assertTrue(kwargs['sslopt']['check_hostname'])
        self.assertEqual(kwargs['origin'],'https://app.traderepublic.com')

    def test_hidden_input_refuses_visible_fallback(self):
        import getpass
        with patch('sys.stdin.isatty',return_value=True),patch('getpass.getpass',side_effect=getpass.GetPassWarning()):
            with self.assertRaises(LocalProbeError):
                secure_prompt('PIN: ')
        with patch('sys.stdin.isatty',return_value=False):
            with self.assertRaises(LocalProbeError):
                secure_prompt('PIN: ')

    def test_save_is_opt_in_owner_only_outside_git_and_no_cookie_in_snapshot(self):
        snapshot=LocalReader(Session(),'fixture-account',lambda cookie:Socket()).snapshot()
        snapshot['transactions']['details']={'test-event':{'raw':{'documentUrl':'https://example.invalid/private?token=DO-NOT-SAVE'}}}
        snapshot['portfolio']['raw']['token']='DO-NOT-SAVE'
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'private'/'depot.json'
            save_data(path,snapshot)
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            self.assertNotIn('tr_session',path.read_text())
            self.assertNotIn('DO-NOT-SAVE',path.read_text())
            self.assertNotIn('documentUrl',path.read_text())
            repo=Path(tmp)/'repo';repo.mkdir();(repo/'.git').mkdir();(repo/'.git'/'HEAD').write_text('ref: refs/heads/main\n')
            with self.assertRaises(LocalProbeError):
                save_data(repo/'depot.json',snapshot)

    def test_local_display_and_python39_syntax(self):
        snapshot=LocalReader(Session(),'fixture-account',lambda cookie:Socket()).snapshot()
        output=io.StringIO()
        with redirect_stdout(output):
            show(snapshot)
        self.assertIn('-25.05 EUR',output.getvalue())
        self.assertIn('1.25',output.getvalue())
        self.assertNotIn('tr_session',output.getvalue())
        root=Path(__file__).resolve().parents[1]
        for name in ('tr_local.py','tr_local_auth.py','tr_local_data.py'):
            ast.parse((root/'daytrader'/name).read_text(),feature_version=(3,9))


if __name__=='__main__':
    unittest.main()
