"""Reset spending is simulated. No test may reach a real provider or login."""
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import plan_resets as resets
import remote
import webapp


class FakeSession:
    def __init__(self):
        now = time.time()
        self.snapshot = {'account': 'account-a', 'counts': {'Fable': 3, 'Weekly': 1, 'Full': 1},
                         'view': {'rows': [{'name': 'Week · Fable', 'pct': 35}], 'resets': {'count': 4}},
                         'grants': []}
        for kind, n in (('Fable', 3), ('Weekly', 1), ('Full', 1)):
            for i in range(n):
                self.snapshot['grants'].append({'id': f'{kind.lower()}-{i}', 'kind': kind, 'single': True,
                                               'available': True, 'starts': now-60, 'expires': now+3600,
                                               'effect': kind + ' effect', 'rows': ['Week · Fable']})
        self.sent = []
        self.outcome = 'reset'
        self.fail_read = False
        self.on_consume = None

    def __enter__(self): return self
    def __exit__(self, *args): pass

    def read(self):
        if self.fail_read:
            raise OSError('read unavailable')
        return copy.deepcopy(self.snapshot)

    def consume(self, grant, key):
        self.sent.append((grant, key))
        if self.on_consume:
            self.on_consume()
        if self.outcome in ('reset', 'lost'):
            g = next(g for g in self.snapshot['grants'] if g['id'] == grant)
            if not g['available']:
                return {'outcome': 'used'}
            g['available'] = False
            self.snapshot['counts'][g['kind']] -= 1
        if self.outcome == 'lost':
            raise TimeoutError('reply lost after spending')
        return {'outcome': self.outcome}


class ResetAttempts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fake = FakeSession()
        self.patches = [mock.patch.object(resets, 'STORE', Path(self.temp.name)/'attempts'),
                        mock.patch.object(resets, 'session_for', return_value=self.fake),
                        mock.patch('urllib.request.urlopen', side_effect=AssertionError('Real network forbidden'))]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)

    def prepare(self, engine='claude', kind='Fable'):
        code, reply = resets.handle('prepare', {'engine': engine, 'kind': kind})
        self.assertEqual(code, 200, reply)
        return reply

    def act(self, action, offer, **extra):
        return resets.handle(action, {'ticket': offer['offer']['ticket'], **extra})

    def test_prepare_cancel_and_get_never_spend(self):
        for engine, kind in (('claude','Fable'), ('claude','Weekly'), ('chatgpt','Full')):
            offer = self.prepare(engine, kind)
            self.assertEqual(offer['phase'], 'ready')
            self.assertEqual(offer['offer']['kind'], kind)
            self.assertGreater(offer['offer']['expires'], time.time())
            self.assertNotIn('account', offer['offer'])
            self.assertNotIn('key', offer['offer'])
        self.assertIsNone(webapp.get(None, '/api/plan/reset/confirm', {}))
        self.assertEqual(self.fake.sent, [])

    def test_each_kind_spends_only_its_chosen_grant(self):
        for engine, kind in (('claude','Fable'), ('claude','Weekly'), ('chatgpt','Full')):
            offer = self.prepare(engine, kind)
            code, receipt = self.act('confirm', offer)
            self.assertEqual((code, receipt['phase']), (200, 'success'))
            self.assertTrue(self.fake.sent[-1][0].startswith(kind.lower()))
            self.assertEqual(receipt['remaining'], offer['offer']['count']-1)

    def test_two_tabs_and_duplicate_confirmation_reuse_one_attempt(self):
        a, b = self.prepare(), self.prepare()
        self.assertEqual(a['offer']['ticket'], b['offer']['ticket'])
        self.act('confirm', a)
        self.act('confirm', b)
        self.assertEqual(len(self.fake.sent), 1)

    def test_offer_changed_by_other_reset_requires_new_confirmation(self):
        a, b = self.prepare(), self.prepare(kind='Weekly')
        self.act('confirm', a)
        _, got = self.act('confirm', b)
        self.assertEqual(got['phase'], 'error')
        self.assertEqual(len(self.fake.sent), 1)

    def test_account_swap_never_spends_on_new_account(self):
        offer = self.prepare()
        self.fake.snapshot['account'] = 'account-b'
        code, reply = self.act('confirm', offer)
        self.assertEqual(code, 409)
        self.assertIn('account changed', reply['msg'])
        self.assertEqual(self.fake.sent, [])

    def test_stale_spent_expired_paused_or_changed_grant_not_substituted(self):
        for change in ({'available':False}, {'expires':1}, {'paused':True}, {'single':False}, {'effect':'changed'}):
            with self.subTest(change=change):
                self.fake = FakeSession()
                with mock.patch.object(resets, 'session_for', return_value=self.fake):
                    offer = self.prepare()
                    self.fake.snapshot['grants'][0].update(change)
                    _, got = self.act('confirm', offer)
                    self.assertEqual(got['phase'], 'error')
                    self.assertEqual(self.fake.sent, [])

    def test_offer_timeout_and_balance_change(self):
        a = self.prepare()
        with mock.patch.object(resets.time, 'time', return_value=time.time()+301):
            _, got = self.act('confirm', a)
        self.assertEqual(got['phase'], 'error')
        b = self.prepare()
        self.fake.snapshot['counts']['Fable'] = 2
        _, got = self.act('confirm', b)
        self.assertEqual(got['phase'], 'error')
        self.assertEqual(self.fake.sent, [])

    def test_lost_reply_balance_drop_is_not_a_success_claim(self):
        offer = self.prepare()
        self.fake.outcome = 'lost'
        _, lost = self.act('confirm', offer)
        self.assertEqual(lost['phase'], 'unknown')
        self.assertEqual(lost['remaining'], 2)
        _, checked = self.act('status', offer)
        self.assertEqual(checked['phase'], 'unknown')
        self.assertEqual(len(self.fake.sent), 1)  # status NEVER consumes
        again = self.prepare(kind='Weekly')
        self.assertEqual(again['offer']['ticket'], offer['offer']['ticket'])
        _, duplicate = self.act('confirm', offer)
        self.assertEqual(duplicate['phase'], 'unknown')
        self.assertEqual(len(self.fake.sent), 1)
        _, retried = self.act('retry', offer)
        self.assertEqual(retried['phase'], 'used')
        self.assertEqual(self.fake.sent[0], self.fake.sent[1])
        self.assertEqual(retried['remaining'], 2)

    def test_process_loss_after_durable_write_survives_reload(self):
        offer = self.prepare()
        def crash(): raise KeyboardInterrupt()
        self.fake.on_consume = crash
        with self.assertRaises(KeyboardInterrupt): self.act('confirm', offer)
        self.assertEqual(resets.pending()[0]['offer']['ticket'], offer['offer']['ticket'])
        self.fake.on_consume = None
        _, got = self.act('confirm', offer)
        self.assertEqual(got['phase'], 'unknown')
        self.assertEqual(len(self.fake.sent), 1)

    def test_too_old_retry_never_spends_and_explicit_ack_can_close(self):
        offer = self.prepare()
        self.fake.outcome = 'lost'
        self.act('confirm', offer)
        with mock.patch.object(resets.time, 'time', return_value=time.time()+601):
            _, got = self.act('retry', offer)
        self.assertFalse(got['can_retry'])
        self.assertEqual(self.act('dismiss', offer)[0], 400)
        _, closed = self.act('dismiss', offer, acknowledged=True)
        self.assertEqual(closed['phase'], 'closed')
        self.assertEqual(resets.pending(), [])
        self.assertEqual(len(self.fake.sent), 1)

    def test_provider_outcomes_and_refresh_failure(self):
        for outcome, phase in (('used','used'), ('nothing','unchanged'), ('refused','error'), ('odd','unknown')):
            with self.subTest(outcome=outcome):
                resets._file('claude').unlink(missing_ok=True)
                a = self.prepare()
                self.fake.outcome = outcome
                _, r = self.act('confirm', a)
                self.assertEqual(r['phase'], phase)
        resets._file('claude').unlink()
        a = self.prepare()
        self.fake.outcome = 'reset'
        self.fake.on_consume = lambda: setattr(self.fake,'fail_read',True)
        _, r = self.act('confirm', a)
        self.assertEqual(r['phase'], 'success')
        self.assertIsNone(r['remaining'])
        self.assertIn('not refreshed', r['msg'])

    def test_cannot_send_if_durable_save_fails_or_history_is_broken(self):
        a = self.prepare()
        with mock.patch.object(resets, '_save', side_effect=OSError('disk full')):
            self.assertEqual(self.act('confirm',a)[0],503)
        self.assertEqual(self.fake.sent, [])
        resets._file('claude').write_text('broken')
        self.assertEqual(resets.handle('prepare',{'engine':'claude','kind':'Fable'})[0],503)
        self.assertEqual(self.fake.sent, [])

    def test_cross_process_lock_prevents_a_second_sender(self):
        a = self.prepare()
        script = ('import json,sys;from pathlib import Path;import plan_resets as r;'
                  'r.STORE=Path(sys.argv[1]);'
                  'r.session_for=lambda _:(_ for _ in ()).throw(AssertionError("Provider forbidden"));'
                  'print(json.dumps(r.handle("confirm",{"ticket":sys.argv[2]})))')
        with resets._locked('claude'):
            out = subprocess.run([sys.executable,'-c',script,str(resets.STORE),a['offer']['ticket']],
                                 cwd=Path(resets.__file__).parent,capture_output=True,text=True,check=True,timeout=10)
        self.assertEqual(json.loads(out.stdout)[0],409)
        self.assertEqual(self.fake.sent, [])

    def test_invalid_ticket_type_and_multi_use_grants(self):
        for ticket in ('', '../claude.json', 'chatgpt:nope', 'claude:'+'x'*32):
            self.assertEqual(resets.handle('confirm',{'ticket':ticket})[0],400)
        for g in self.fake.snapshot['grants']: g['single'] = False
        self.assertEqual(resets.handle('prepare',{'engine':'claude','kind':'Fable'})[0],409)


class RequestBoundary(unittest.TestCase):
    def test_json_same_origin_fetch_only(self):
        good = {'X-Ai-Reset':'1','Content-Type':'application/json','Sec-Fetch-Site':'same-origin'}
        self.assertTrue(remote.reset_request_allowed(good))
        for change in ({'X-Ai-Reset':''}, {'Content-Type':'text/plain'}, {'Sec-Fetch-Site':'cross-site'},
                       {'Sec-Fetch-Site':'same-site'}, {'Origin':'null'}):
            self.assertFalse(remote.reset_request_allowed({**good, **change}))

    def test_route_preserves_provider_errors_and_get_has_no_reset_actions(self):
        with mock.patch.object(resets,'handle',return_value=(429,{'msg':'wait'})) as handler:
            response = webapp.post(None,'/api/plan/reset/prepare',{'engine':'claude'},None)
            self.assertEqual(response[0],429)
            self.assertEqual(json.loads(response[1]),{'msg':'wait'})
            self.assertIsNone(webapp.get(None,'/api/plan/reset/confirm',{}))
            handler.assert_called_once()


if __name__ == '__main__':
    unittest.main()
