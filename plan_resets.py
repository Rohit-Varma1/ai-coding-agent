"""Explicit plan resets. Offers and receipts are durable; no background path ever spends a reset.

A confirmation names one account and one single-use grant. A lost reply keeps that attempt open.
Only a deliberate Retry can resend its original provider key, never a different grant.
"""
import asyncio
from contextlib import contextmanager
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
import uuid

STORE = Path.home() / '.config' / 'claude-agent' / 'runs' / 'plan-resets'
ENGINES = ('claude', 'chatgpt')
OFFER_SECONDS = 300
RETRY_SECONDS = 600


class Unavailable(Exception):
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _date(value):
    if value is None:
        return None
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return float(value)
    return datetime.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def _file(engine):
    if engine not in ENGINES:
        raise Unavailable('Choose Claude or ChatGPT.', 400)
    return STORE / (engine + '.json')


def _load(engine, directory=None):
    try:
        path = _file(engine)
        data = json.loads((Path(directory) / path.name if directory is not None else path).read_text())
        if data.get('version') != 1 or not isinstance(data.get('attempts'), list):
            raise ValueError()
        return data
    except FileNotFoundError:
        return {'version': 1, 'fence': 0, 'attempts': []}
    except (OSError, ValueError, AttributeError):
        raise Unavailable('The saved reset history could not be read. No new reset will be sent.', 503)


def _save(engine, data):
    path = _file(engine)
    tmp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(STORE, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def _locked(engine):
    _file(engine)
    STORE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(STORE / (engine + '.lock'), 'a+') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Unavailable('Another reset check is in progress. Check its result shortly.', 409)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def fence(engine, directory=None):
    """Usage reads begun before this time must not resurrect a balance from before a reset."""
    try:
        return float(_load(engine, directory).get('fence') or 0)
    except (Unavailable, TypeError, ValueError):
        return 0  # a broken ledger blocks spending, but must not take ordinary usage down


def refresh_hold(engine, directory=None):
    try:
        return float(_load(engine, directory).get('reading_until') or 0)
    except (Unavailable, TypeError, ValueError):
        return 0


def _public(a):
    keys = ('ticket', 'engine', 'kind', 'count', 'expires', 'effect', 'usage', 'created')
    offer = {k: a.get(k) for k in keys}
    return {'offer': offer, 'phase': a['phase'], 'msg': a.get('msg', ''),
            'remaining': a.get('remaining'), 'view': a.get('view'),
            'can_retry': a['phase'] == 'unknown' and time.time() - a.get('sent', 0) < RETRY_SECONDS,
            'can_dismiss': a['phase'] == 'unknown'}


def pending():
    out = []
    for engine in ENGINES:
        try:
            out.extend(_public(a) for a in _load(engine)['attempts'] if a['phase'] == 'unknown')
        except (Unavailable, KeyError, TypeError):
            continue
    return out


def _usable(g, now):
    return g.get('available') is True and g.get('single') is True and not g.get('paused') and \
        (g.get('starts') is None or g['starts'] <= now) and (g.get('expires') is None or g['expires'] > now)


def _signature(g):
    return _hash({k: g.get(k) for k in ('id', 'kind', 'expires', 'starts', 'effect', 'single')})


def _remaining(snapshot, kind):
    return snapshot['counts'].get(kind, 0)


def _refresh(a, session):
    """A balance alone never proves which application spent a reset."""
    try:
        snap = session.read()
        if snap['account'] != a['account']:
            return
        a['remaining'] = _remaining(snap, a['kind'])
        a['view'] = snap['view']
    except Exception:
        a['remaining'] = None
        a['view'] = None
        a['msg'] += ' Usage has not refreshed yet.'


def _prepare(engine, kind):
    if kind not in ({'Fable', 'Weekly'} if engine == 'claude' else {'Full'}):
        raise Unavailable('Choose one of the reset types shown.', 400)
    with _locked(engine):
        data = _load(engine)
        with session_for(engine) as session:
            snap = session.read()
        for a in data['attempts']:
            if a['account'] == snap['account'] and a['phase'] == 'unknown':
                return _public(a)
        now = time.time()
        candidates = [g for g in snap['grants'] if g['kind'] == kind and _usable(g, now)]
        if not candidates:
            raise Unavailable('No usable reset of this kind is available right now. Nothing was sent.')
        candidates.sort(key=lambda g: (g.get('expires') or float('inf'), not g.get('next', False)))
        g = candidates[0]
        for a in data['attempts']:
            if a['phase'] == 'ready' and a['account'] == snap['account'] and a['signature'] == _signature(g) \
                    and now - a['created'] < OFFER_SECONDS and a['count'] == _remaining(snap, kind):
                return _public(a)
        a = {'ticket': engine + ':' + uuid.uuid4().hex, 'engine': engine, 'kind': kind,
             'account': snap['account'], 'grant': g['id'], 'key': str(uuid.uuid4()), 'signature': _signature(g),
             'created': now, 'phase': 'ready', 'count': _remaining(snap, kind), 'expires': g.get('expires'),
             'effect': g['effect'], 'usage': [r for r in snap['view']['rows'] if r['name'] in g['rows'] and r.get('pct') is not None]}
        # Unresolved attempts are never pruned. Old offers cannot be confirmed after five minutes.
        data['attempts'] = [x for x in data['attempts'] if x['phase'] == 'unknown' or now - x['created'] < 30 * 86400]
        data['attempts'].append(a)
        _save(engine, data)
        return _public(a)


def _attempt(action, ticket, acknowledged=False):
    m = re.fullmatch(r'(claude|chatgpt):[a-f0-9]{32}', str(ticket))
    if not m:
        raise Unavailable('That reset confirmation is not valid.', 400)
    engine = m[1]
    with _locked(engine):
        data = _load(engine)
        a = next((x for x in data['attempts'] if x['ticket'] == ticket), None)
        if a is None:
            raise Unavailable('That reset confirmation has expired. Open it again.', 404)
        if action == 'confirm' and a['phase'] != 'ready':
            return _public(a)  # duplicate delivery, including a server that died after sending
        if action in ('retry', 'dismiss') and a['phase'] != 'unknown':
            return _public(a)
        if action == 'retry' and time.time() - a.get('sent', 0) >= RETRY_SECONDS:
            a['msg'] = 'This attempt is too old to retry here. Check your provider usage before closing it.'
            _save(engine, data)
            return _public(a)
        with session_for(engine) as session:
            snap = session.read()
            if snap['account'] != a['account']:
                raise Unavailable('The signed-in account changed. This reset was not sent to the new account.')
            if action == 'status':
                a['remaining'], a['view'] = _remaining(snap, a['kind']), snap['view']
                _save(engine, data)
                return _public(a)  # read only, even if the balance changed elsewhere
            if action == 'dismiss':
                if acknowledged is not True:
                    raise Unavailable('First check your usage in the provider app.', 400)
                a.update(phase='closed', msg='Uncertain attempt closed after your check. No new reset was sent.',
                         remaining=_remaining(snap, a['kind']), view=snap['view'])
                _save(engine, data)
                return _public(a)
            if action == 'confirm':
                if any(x['phase'] == 'unknown' and x['account'] == a['account'] for x in data['attempts']):
                    raise Unavailable('Check the earlier reset attempt before using another reset.')
                g = next((g for g in snap['grants'] if g['id'] == a['grant']), None)
                if time.time() - a['created'] >= OFFER_SECONDS or a['created'] < data['fence'] or g is None or not _usable(g, time.time()) \
                        or _signature(g) != a['signature'] or _remaining(snap, a['kind']) != a['count']:
                    a.update(phase='error', msg='The reset balance or eligibility changed. Open a new confirmation. Nothing was sent.',
                             remaining=_remaining(snap, a['kind']), view=snap['view'])
                    _save(engine, data)
                    return _public(a)
            if action == 'retry':
                g = next((g for g in snap['grants'] if g['id'] == a['grant']), None)
                if g is not None and (not g.get('single') or _signature(g) != a['signature']):
                    raise Unavailable('The reset grant changed. Check provider usage before closing this attempt.')
            # This durable write MUST succeed before touching the provider. Keep the same ID on every retry.
            a.update(phase='unknown', msg='The result is not confirmed yet. Check it before using another reset.')
            a.setdefault('sent', time.time())
            data['fence'] = time.time()
            data['reading_until'] = time.time() + 45  # ordinary polling waits for this request and its refresh
            _save(engine, data)
            try:
                result = session.consume(a['grant'], a['key'])
                outcome = result.get('outcome')
                if outcome == 'reset':
                    a.update(phase='success', msg='The provider confirmed the reset.')
                elif outcome == 'used':
                    a.update(phase='used', msg='The provider says this reset has already been used. It may have been used elsewhere.')
                elif outcome == 'nothing':
                    if action != 'retry':
                        a.update(phase='unchanged', msg='The provider says there is nothing to reset.')
                elif outcome == 'refused' and action != 'retry':
                    a.update(phase='error', msg=result.get('msg') or 'The provider declined this reset.')
                else:
                    a['msg'] = result.get('msg') or 'The provider did not confirm the reset. Check the result before retrying.'
            except Exception:
                a['msg'] = 'The connection ended without a confirmed result. Check the result before retrying.'
            data['fence'] = time.time()
            _save(engine, data)  # receipt survives even if reading the new usage fails
            _refresh(a, session)
            data['reading_until'] = 0
            _save(engine, data)
            return _public(a)


def handle(action, body):
    try:
        if action == 'prepare':
            return 200, _prepare(body.get('engine'), body.get('kind'))
        if action in ('confirm', 'status', 'retry', 'dismiss'):
            return 200, _attempt(action, body.get('ticket'), body.get('acknowledged'))
        return 404, {'msg': 'Unknown reset action.'}
    except Unavailable as e:
        return e.code, {'msg': str(e)}
    except Exception:
        return 503, {'msg': 'Could not finish this reset check. If you already confirmed, check that attempt’s result before retrying.'}


class ClaudeSession:
    def __enter__(self):
        import plan
        self.token, why = plan._login()
        if not self.token:
            raise Unavailable(why or 'Sign in to Claude first.', 401)
        self.agent = plan._usage_agent()
        self.identity = None
        return self

    def __exit__(self, *exc):
        self.token = None

    def request(self, path, body=None):
        import plan
        if plan._read_shared().get('slow_until', 0) > time.time():
            raise Unavailable('Claude asked ai to wait before checking again. Try later.', 429)
        headers = {'Authorization': 'Bearer ' + self.token, 'anthropic-beta': 'oauth-2025-04-20',
                   'User-Agent': self.agent, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache'}
        req = urllib.request.Request('https://api.anthropic.com' + path, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=25 if body is not None else 10) as r:
                data = json.loads(r.read(1024 * 1024))
            if not isinstance(data, dict):
                raise ValueError('Unexpected response')
            return data
        except urllib.error.HTTPError as e:
            code = e.code
            e.close()
            if code == 429:
                with plan._REAL_LOCK, plan._SharedLock():
                    plan._pull(plan._read_shared())
                    plan._REAL['slow_until'] = plan._REAL['next'] = time.time() + plan.SLOW_DOWN_AFTER
                    plan._push()
            raise Unavailable({401: 'Claude needs you to sign in again.', 403: 'Claude declined access.',
                               429: 'Claude asked ai to wait before trying again.'}.get(code, 'Claude did not confirm the request.'), code)

    def read(self):
        import plan
        if self.identity is None:
            profile = self.request('/api/oauth/profile')
            org, account = profile.get('organization', {}).get('uuid'), profile.get('account', {}).get('uuid')
            if not org or not account:
                raise Unavailable('Claude did not identify the signed-in account.')
            self.org = str(uuid.UUID(org))
            self.identity = _hash([account, org])
        started = time.time()
        data = self.request('/api/oauth/usage?cedar_ember=1')
        block = data.get('cedar_ember') or {}
        balance = plan.reset_balance(plan.reset_grants(data), time.time())
        rows = plan.limits(data)
        if balance is None or rows is None:
            raise Unavailable('Claude did not provide an eligible reset balance.')
        plan.remember_usage(data, started)
        grants = []
        for g in block['grants']:
            clears = set(g.get('clears') or [])
            if clears == {'seven_day_overage_included'}:
                kind, affected = 'Fable', ['Week · Fable']
                effect = 'Returns the usage spent on Fable this week. Usage from other models stays.'
            elif clears == {'seven_day', 'seven_day_overage_included'}:
                kind, affected = 'Weekly', ['Week', 'Week · Fable']
                effect = 'Refills the weekly allowance, including Fable. Your scheduled reset day stays the same.'
            else:
                continue  # never guess a new reset's scope
            if not re.fullmatch(r'[a-z0-9_-]{1,40}', g.get('id') or ''):
                continue
            grants.append({'id': g['id'], 'kind': kind, 'single': type(g.get('resets_total')) is int and g['resets_total'] == 1,
                           'available': g.get('resets_left') == 1 and g.get('usable_now') is True,
                           'starts': _date(g.get('starts_at')), 'expires': _date(g.get('ends_at')),
                           'paused': g.get('paused') is True, 'effect': effect, 'rows': affected,
                           'next': g['id'] == block.get('next_grant_id')})
        return {'account': self.identity, 'grants': grants,
                'counts': {x['name']: x['count'] for x in balance['groups']},
                'view': {'source': 'claude', 'rows': rows, 'resets': balance, 'as_of': time.time(), 'why': None}}

    def consume(self, grant, key):
        if not re.fullmatch(r'[a-z0-9_-]{1,40}', grant) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', key):
            raise Unavailable('Invalid reset identifier.', 400)
        try:
            data = self.request('/api/organizations/' + self.org + '/reset_rate_limits',
                                {'program': 'cedar_ember', 'grant_id': grant, 'request_id': key})
        except Unavailable as e:
            if e.code in (401, 403, 429):
                return {'outcome': 'refused', 'msg': str(e)}
            raise
        result = data.get('result')
        outcome = {'reset': 'reset', 'already_used': 'used', 'not_limited': 'nothing',
                   'ineligible': 'refused', 'cooldown': 'refused'}.get(result, 'unknown')
        message = {'cooldown': 'Claude says another reset is still settling. Wait before trying again.',
                   'ineligible': 'Claude says this reset is not eligible right now.',
                   'unavailable': 'Claude could not confirm this reset. Check its result before retrying.'}.get(result, '')
        reason = data.get('reason')
        if result == 'unavailable' and reason in ('paused', 'expired', 'unknown_grant', 'not_next_grant', 'grant_id_required'):
            outcome = 'refused'
            message = {'paused':'Claude has paused this reset.', 'expired':'This reset has expired.',
                       'unknown_grant':'Claude no longer recognizes this reset.',
                       'not_next_grant':'Claude requires an earlier reset to be used first. Choose a new confirmation.',
                       'grant_id_required':'Claude declined the reset identifier.'}[reason]
        return {'outcome': outcome, 'msg': message}


class _Loop:
    """A private loop for a server request thread, including Python 3.10 installs."""
    def __init__(self):
        self.loop = asyncio.new_event_loop()

    def run(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    def close(self):
        async def finish():
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        self.run(finish())
        self.run(self.loop.shutdown_asyncgens())
        self.run(self.loop.shutdown_default_executor())
        self.loop.close()


class ChatGPTSession:
    def __enter__(self):
        import codex_agent
        self.loop = _Loop()
        self.srv = codex_agent.AppServer(Path(__file__).parent, codex_agent._no_requests)
        try:
            self.loop.run(self.srv.start())
            self.loop.run(codex_agent._hello(self.srv))
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.loop.run(self.srv.close())
        finally:
            self.loop.close()

    def read(self):
        import codex_agent
        import webapp
        started = time.time()
        account = self.loop.run(self.srv.request('account/read', {}, timeout=15)).get('account') or {}
        if account.get('type') != 'chatgpt':
            raise Unavailable('Sign in to your ChatGPT plan in ai first.', 401)
        data = self.loop.run(self.srv.request('account/rateLimits/read', {}, timeout=15))
        account_id = data.get('accountId')
        summary = data.get('rateLimitResetCredits')
        if not isinstance(account_id, str) or not account_id or not isinstance(summary, dict) or not isinstance(summary.get('credits'), list):
            raise Unavailable('ChatGPT did not identify the account and its available resets.')
        snap = (data.get('rateLimitsByLimitId') or {}).get('codex') or data.get('rateLimits') or {}
        codex_agent.save_limits(snap, codex_agent.reset_credits(data), observed_at=started)
        rows, grants = webapp._gpt_rows(snap), []
        for c in summary['credits']:
            if not isinstance(c, dict) or c.get('resetType') != 'codexRateLimits' or not isinstance(c.get('id'), str) or not c['id'].strip():
                continue
            grants.append({'id': c['id'], 'kind': 'Full', 'single': True, 'available': c.get('status') == 'available',
                           'starts': _date(c.get('grantedAt')), 'expires': _date(c.get('expiresAt')),
                           'rows': [r['name'] for r in rows],
                           'effect': 'Refills the ChatGPT coding limits covered by this reset.'})
        count = summary.get('availableCount')
        if type(count) is not int or count < 0:
            raise Unavailable('ChatGPT did not provide a usable reset count.')
        ends = [g['expires'] for g in grants if g['available'] and g['expires'] is not None and g['expires'] > time.time()]
        view = {'signed_in': True, 'rows': rows, 'resets': {'count': count, 'expires': min(ends) if ends else None},
                'as_of': time.time(), 'why': None, 'plan': account.get('planType')}
        return {'account': _hash(account_id), 'grants': grants, 'counts': {'Full': count}, 'view': view}

    def consume(self, grant, key):
        result = self.loop.run(self.srv.request('account/rateLimitResetCredit/consume',
                                               {'creditId': grant, 'idempotencyKey': key}, timeout=25))
        return {'outcome': {'reset': 'reset', 'alreadyRedeemed': 'used', 'nothingToReset': 'nothing',
                            'noCredit': 'refused'}.get(result.get('outcome'), 'unknown')}


def session_for(engine):
    return ClaudeSession() if engine == 'claude' else ChatGPTSession()
