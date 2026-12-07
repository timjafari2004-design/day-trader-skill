"""Essential controls: persistent stop, changed limits, and daily loss guard."""
import tempfile
import unittest
from daytrader.server import Application, AccessError


class OperationsIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Application(self.temp.name, demo=True)

    def buy(self):
        proposal = self.app.post('/api/proposals', {'side':'buy','quantity':'10','stop':'24','target':'28','reason':'Fiktiver Funktionstest'})
        self.app.post('/api/paper/fill', {'proposal_id':proposal['id']})
        return proposal

    def test_stop_survives_restart_and_blocks_both_actions(self):
        p = self.app.post('/api/proposals', {'side':'buy','quantity':'1','stop':'24','target':'28'})
        self.app.post('/api/emergency-stop', {'enabled':True,'reason':'Test'})
        reopened = Application(self.temp.name, demo=True)
        for endpoint, data in [('/api/proposals',{'side':'buy','quantity':'1','stop':'24','target':'28'}),
                               ('/api/paper/fill', {'proposal_id':p['id']})]:
            with self.assertRaises(AccessError):
                reopened.post(endpoint,data)
        reopened.post('/api/emergency-stop', {'enabled':False})
        reopened.post('/api/paper/fill', {'proposal_id':p['id']})
        self.assertEqual(len(reopened.demo_service.snapshot()['trades']),1)

    def test_risk_limits_are_applied_before_proposal_and_fill(self):
        p = self.app.post('/api/proposals', {'side':'buy','quantity':'2','stop':'24','target':'28'})
        self.app.post('/api/settings', {'risk':{'max_position_eur':'10'}})
        with self.assertRaises(ValueError):
            self.app.post('/api/paper/fill', {'proposal_id':p['id']})
        self.assertEqual(self.app.demo_service.snapshot()['cash'],'500.00')
        with self.assertRaises(ValueError):
            self.app.post('/api/proposals', {'side':'buy','quantity':'2','stop':'24','target':'28'})

    def test_daily_loss_rejects_new_buys_without_blocking_exit(self):
        self.buy()
        for _ in range(4):
            self.app.post('/api/demo/step', {})
        sell = self.app.post('/api/proposals', {'side':'sell','quantity':'10'})
        self.app.post('/api/paper/fill', {'proposal_id':sell['id']})
        self.assertEqual(self.app.demo_service.snapshot()['performance']['realized_pnl'],'-6.00')
        self.app.post('/api/settings', {'risk':{'max_daily_loss_eur':'5'}})
        with self.assertRaises(ValueError):
            self.app.post('/api/proposals', {'side':'buy','quantity':'1','stop':'23','target':'28'})

    def test_demo_cannot_enable_live_services(self):
        for data in ({'ai_enabled':True},{'monitor_enabled':True}):
            with self.assertRaises(AccessError):
                self.app.post('/api/settings',data)
        self.assertEqual(self.app.dashboard()['paper']['cash'],'500.00')
