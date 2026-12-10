"""Provider contracts and stale-cache protection; all provider traffic is replaced."""
import copy
from contextlib import nullcontext
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

import codex_agent
import plan
import plan_resets as r
import webapp
from test_claude_resets import ANSWER, GRANTS, NOW


class ProviderContracts(unittest.TestCase):
    def test_claude_account_comes_from_same_token_profile_and_grant_is_exact(self):
        raw = copy.deepcopy(ANSWER)
        for g in raw['cedar_ember']['grants']:
            g.update(resets_total=1, usable_now=True)
        profile = {'account':{'uuid':'account-a'},'organization':{'uuid':'00000000-0000-0000-0000-000000000001'}}
        responses = [profile,raw,{'result':'reset'}]
        with mock.patch.object(plan,'_login',return_value=('test-token',None)), \
             mock.patch.object(plan,'_usage_agent',return_value='cli-test'), \
             mock.patch.object(plan,'_read_shared',return_value={}), \
             mock.patch.object(plan,'remember_usage'), \
             mock.patch('urllib.request.urlopen',side_effect=[io.BytesIO(json.dumps(x).encode()) for x in responses]) as url:
            with r.ClaudeSession() as s:
                snap=s.read()
                self.assertEqual(snap['counts'],{'Fable':3,'Weekly':1})
                self.assertEqual(s.consume('fable-0','request-123')['outcome'],'reset')
        reqs=[call.args[0] for call in url.call_args_list]
        self.assertTrue(reqs[0].full_url.endswith('/api/oauth/profile'))
        self.assertTrue(reqs[1].full_url.endswith('/api/oauth/usage?cedar_ember=1'))
        self.assertEqual(reqs[2].full_url,'https://api.anthropic.com/api/organizations/00000000-0000-0000-0000-000000000001/reset_rate_limits')
        self.assertEqual(json.loads(reqs[2].data),{'program':'cedar_ember','grant_id':'fable-0','request_id':'request-123'})
        self.assertEqual({req.get_header('Authorization') for req in reqs},{'Bearer test-token'})

    def test_claude_outcome_mapping_does_not_guess_success(self):
        s=r.ClaudeSession();s.org='test'
        for outcome, expected in (('reset','reset'),('already_used','used'),('not_limited','nothing'),
                                  ('cooldown','refused'),('ineligible','refused'),('unavailable','unknown'),('new','unknown')):
            with mock.patch.object(s,'request',return_value={'result':outcome}):
                self.assertEqual(s.consume('grant','key')['outcome'],expected)

    def test_429_sets_shared_backoff_and_cooldown_makes_no_request(self):
        s=r.ClaudeSession();s.token='test';s.agent='test'
        with mock.patch.dict(plan._REAL,{},clear=False), mock.patch.object(plan,'_read_shared',return_value={}), \
             mock.patch.object(plan,'_SharedLock',return_value=nullcontext()), mock.patch.object(plan,'_pull'), \
             mock.patch.object(plan,'_push') as push, mock.patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError('test',429,'slow',{},io.BytesIO())):
            with self.assertRaises(r.Unavailable):s.request('/api/oauth/profile')
            self.assertGreater(plan._REAL['slow_until'],time.time()+500)
            push.assert_called_once()
        with mock.patch.object(plan,'_read_shared',return_value={'slow_until':time.time()+50}), mock.patch('urllib.request.urlopen') as url:
            with self.assertRaises(r.Unavailable):s.request('/api/oauth/profile')
            url.assert_not_called()

    def test_chatgpt_always_supplies_credit_id_and_same_key(self):
        s=r.ChatGPTSession();s.loop=r._Loop();s.srv=mock.Mock()
        s.srv.request=mock.AsyncMock(return_value={'outcome':'alreadyRedeemed'})
        try:
            self.assertEqual(s.consume('specific-credit','attempt-key'),{'outcome':'used'})
            s.consume('specific-credit','attempt-key')
        finally:s.loop.close()
        for call in s.srv.request.call_args_list:
            self.assertEqual(call.args,('account/rateLimitResetCredit/consume',{'creditId':'specific-credit','idempotencyKey':'attempt-key'}))


class Freshness(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        for module,name in ((plan,'FILE'),(plan,'SHARED'),(plan,'SHARED_LOCK'),(plan,'READINGS'),
                            (codex_agent,'LIMITS_FILE'),(codex_agent,'ACCOUNT_FILE')):
            p=mock.patch.object(module,name,self.root/name);p.start();self.addCleanup(p.stop)
        p=mock.patch.object(r,'STORE',self.root/'plan-resets');p.start();self.addCleanup(p.stop)
        p=mock.patch.dict(plan._REAL,{'next':0,'slow_until':0,'early_for':None,'asking':False,'good':None,
                                    'good_at':0,'good_resets':None,'why':None,'keychain_rest_until':0,'at':0},clear=True)
        p.start();self.addCleanup(p.stop)

    def mark(self,engine,at):
        with r._locked(engine):r._save(engine,{'version':1,'attempts':[],'fence':at})

    def test_late_pre_reset_claude_reply_is_hidden_then_fresh_read_replaces_it(self):
        with mock.patch.object(plan.time,'time',return_value=NOW) as clock, \
             mock.patch.object(plan,'_login',return_value=('test',None)), mock.patch.object(plan,'_usage_agent',return_value='test'):
            def late(*args,**kwargs):
                self.mark('claude',NOW+1);clock.return_value=NOW+2
                return io.BytesIO(json.dumps(ANSWER).encode())
            with mock.patch('urllib.request.urlopen',side_effect=late):plan._ask()
            with mock.patch.object(plan.threading,'Thread'):
                got=plan.real(wait=0)
            self.assertTrue(got['reset_pending'])
            self.assertIsNone(got['good_resets'])
            clock.return_value=NOW+4
            plan.remember_usage(ANSWER,NOW+3)
            got=plan.real(wait=0)
            self.assertNotIn('reset_pending',got)
            self.assertEqual(plan.reset_balance(got['good_resets'],NOW)['count'],4)

    def test_chatgpt_job_notification_cannot_make_old_credits_fresh(self):
        with mock.patch.object(codex_agent.time,'time',return_value=NOW+2):
            codex_agent.save_limits({'primary':{'usedPercent':90,'windowDurationMins':10080}},
                                    {'count':1,'expires':[NOW+9999],'title':'Full reset'},observed_at=NOW)
            self.mark('chatgpt',NOW+1)
            codex_agent.save_limits({'primary':{'usedPercent':91,'windowDurationMins':10080}})
            saved=json.loads(codex_agent.LIMITS_FILE.read_text())
            self.assertEqual(saved['resets_at'],NOW)
            codex_agent.ACCOUNT_FILE.write_text(json.dumps({'signed_in':True,'at':NOW,'plan':'pro'}))
            with mock.patch.object(codex_agent,'login_state',return_value=None), mock.patch('threading.Thread'):
                got=webapp.chatgpt_status()
            self.assertIsNone(got['resets'])
            self.assertIn('waiting',got['why'])
            codex_agent.save_limits({'primary':{'usedPercent':0,'windowDurationMins':10080}},
                                    {'count':0,'expires':[],'title':''},observed_at=NOW+2)
            with mock.patch.object(codex_agent,'login_state',return_value=None), mock.patch('threading.Thread'):
                got=webapp.chatgpt_status()
            self.assertIsNone(got['why'])
            self.assertEqual(got['rows'][0]['pct'],0)

    def test_legacy_cache_without_read_timestamp_is_not_fresh_after_reset(self):
        self.mark('chatgpt',NOW)
        codex_agent.LIMITS_FILE.write_text(json.dumps({'at':NOW+10,'resets':{'count':1,'expires':[]},
                                                      'limits':{'primary':{'usedPercent':90}}}))
        codex_agent.ACCOUNT_FILE.write_text(json.dumps({'at':NOW+10,'signed_in':True}))
        with mock.patch.object(codex_agent,'login_state',return_value=None), mock.patch('threading.Thread'):
            got=webapp.chatgpt_status()
        self.assertIsNone(got['resets'])
        self.assertEqual(got['rows'],[])

    def test_regular_usage_poll_waits_while_reset_request_is_in_flight(self):
        with r._locked('claude'):
            r._save('claude',{'version':1,'attempts':[],'fence':NOW,'reading_until':NOW+45})
        with mock.patch.object(plan.time,'time',return_value=NOW+1), mock.patch.object(plan.threading,'Thread') as thread:
            got=plan.real(wait=0)
        thread.assert_not_called()
        self.assertTrue(got['reset_pending'])


if __name__=='__main__':unittest.main()
