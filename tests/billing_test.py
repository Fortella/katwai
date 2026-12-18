#!/usr/bin/env python3
"""Local test of pro-billing + stripe-webhook edge functions against a fake Supabase REST + fake Stripe API.
Run: python3 tests/billing_test.py   (needs deno at /tmp/denoi/node_modules/.bin/deno)"""
import json, threading, time, hmac, hashlib, subprocess, os, sys, urllib.request, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
DENO = '/tmp/denoi/node_modules/.bin/deno'; FN = os.path.dirname(os.path.abspath(__file__)) + '/../functions/'
U = '11111111-1111-1111-1111-111111111111'; WHS = 'whsec_localtest'
DB = {'pro_status': {}, 'stripe_events': set(), 'cfg': {'enforce': False, 'trial_days': 7, 'price_month': 49, 'price_year': 490}}
STRIPE = {'sessions': [], 'sub': {'id': 'sub_1', 'customer': 'cus_1', 'status': 'active', 'cancel_at_period_end': False, 'current_period_end': int(time.time()) + 30 * 86400, 'metadata': {'user_id': U}}}

class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(b)
    def q(self): return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
    def body(self): n = int(self.headers.get('content-length') or 0); return self.rfile.read(n).decode() if n else ''
    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path; q = self.q()
        if p == '/auth/v1/user':
            a = self.headers.get('authorization', '')
            if a == 'Bearer real': return self.send(200, {'id': U, 'email': 'a@example.com', 'is_anonymous': False})
            if a == 'Bearer anon': return self.send(200, {'id': '2' * 8 + U[8:], 'is_anonymous': True})
            return self.send(401, {})
        if p == '/rest/v1/app_config': return self.send(200, [{'value': DB['cfg']}])
        if p == '/rest/v1/pro_status':
            if 'user_id' in q: v = q['user_id'][0][3:]; return self.send(200, [DB['pro_status'][v]] if v in DB['pro_status'] else [])
            if 'stripe_customer' in q: v = q['stripe_customer'][0][3:]; return self.send(200, [r for r in DB['pro_status'].values() if r.get('stripe_customer') == v])
        if p.startswith('/v1/subscriptions/'): return self.send(200, STRIPE['sub'])
        self.send(404, {})
    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path; b = self.body()
        if p == '/rest/v1/pro_status':
            r = json.loads(b); DB['pro_status'].setdefault(r['user_id'], {}).update(r); return self.send(201, {})
        if p == '/rest/v1/stripe_events':
            r = json.loads(b)
            if r['id'] in DB['stripe_events']: return self.send(409, {})
            DB['stripe_events'].add(r['id']); return self.send(201, {})
        if p == '/v1/customers': return self.send(200, {'id': 'cus_1'})
        if p == '/v1/checkout/sessions': STRIPE['sessions'].append(urllib.parse.parse_qs(b)); return self.send(200, {'url': 'https://checkout.stripe.com/c/test'})
        if p == '/v1/billing_portal/sessions': return self.send(200, {'url': 'https://billing.stripe.com/p/test'})
        self.send(404, {})
    def do_DELETE(self):
        p = urllib.parse.urlparse(self.path).path
        if p == '/rest/v1/stripe_events': DB['stripe_events'].discard(self.q()['id'][0][3:]); return self.send(204, {})
        self.send(404, {})

srv = ThreadingHTTPServer(('127.0.0.1', 9911), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, SUPABASE_URL='http://127.0.0.1:9911', SUPABASE_SERVICE_ROLE_KEY='srk', STRIPE_SECRET_KEY='sk_test_local', STRIPE_WEBHOOK_SECRET=WHS, STRIPE_API_BASE='http://127.0.0.1:9911')
procs = [subprocess.Popen([DENO, 'run', '--allow-net', '--allow-env', f'--port={port}' if False else '--quiet', FN + f], env=dict(env, PORT=str(port)), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
         for f, port in []]
# Deno.serve uses port 8000 by default; run each with its own port via the DENO_SERVE_ADDRESS env
procs = [subprocess.Popen([DENO, 'run', '--allow-net', '--allow-env', '--quiet', FN + f], env=dict(env, DENO_SERVE_ADDRESS=f'tcp:127.0.0.1:{port}'), stderr=subprocess.PIPE)
         for f, port in [('pro-billing.ts', 9921), ('stripe-webhook.ts', 9922)]]
time.sleep(4)
fails = []; npass = 0
def check(n, ok, info=''):
    global npass
    if ok: npass += 1; print('  ✓', n)
    else: fails.append(n); print('  ✗', n, info)
def call(port, body, headers=None, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(f'http://127.0.0.1:{port}/', data=data, method='POST', headers=dict({'Content-Type': 'application/json', 'Origin': 'https://fortella.github.io'}, **(headers or {})))
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b'{}')
def hook(ev, secret=WHS, ts=None):
    payload = json.dumps(ev).encode(); ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f'{ts}.'.encode() + payload, hashlib.sha256).hexdigest()
    return call(9922, None, {'Stripe-Signature': f't={ts},v1={sig}'}, payload)
def pro(): return DB['pro_status'].get(U, {})
import calendar
def days_left(): return (calendar.timegm(time.strptime(pro()['pro_until'][:19], '%Y-%m-%dT%H:%M:%S')) - time.time()) / 86400

print('pro-billing')
s, j = call(9921, {'action': 'config'}); check('config works without sign-in', s == 200 and j['configured'] and j['test'] and j['price_month'] == 49)
s, j = call(9921, {'action': 'status'}); check('status needs sign-in', s == 401)
s, j = call(9921, {'action': 'checkout', 'plan': 'pp_30'}, {'Authorization': 'Bearer anon'}); check('anonymous users cannot buy', s == 403 and j['error'] == 'need_account')
s, j = call(9921, {'action': 'checkout', 'plan': 'bad'}, {'Authorization': 'Bearer real'}); check('unknown plan rejected', s == 400)
s, j = call(9921, {'action': 'checkout', 'plan': 'card_month'}, {'Authorization': 'Bearer real'})
f = STRIPE['sessions'][-1]
check('monthly card checkout', s == 200 and j['url'].startswith('https://checkout.stripe.com') and f['mode'] == ['subscription'] and f['line_items[0][price_data][unit_amount]'] == ['4900'] and f['line_items[0][price_data][recurring][interval]'] == ['month'] and f['payment_method_types[0]'] == ['card'], f)
check('session carries the user for the webhook', f['client_reference_id'] == [U] and f['subscription_data[metadata][user_id]'] == [U])
s, j = call(9921, {'action': 'checkout', 'plan': 'pp_365'}, {'Authorization': 'Bearer real'}); f = STRIPE['sessions'][-1]
check('PromptPay 1-year checkout', f['mode'] == ['payment'] and f['line_items[0][price_data][unit_amount]'] == ['49000'] and f['payment_method_types[0]'] == ['promptpay'])
check('customer saved once', pro().get('stripe_customer') == 'cus_1')
s, j = call(9921, {'action': 'status'}, {'Authorization': 'Bearer real'}); check('status before paying: not Pro', s == 200 and j['pro'] is False)

print('stripe-webhook')
ev = {'id': 'evt_1', 'type': 'checkout.session.completed', 'data': {'object': {'mode': 'payment', 'payment_status': 'paid', 'client_reference_id': U, 'customer': 'cus_1', 'metadata': {'user_id': U, 'plan': 'pp_30'}}}}
s, j = hook(ev, secret='whsec_wrong'); check('bad signature rejected', s == 400 and not pro().get('pro_until'))
s, j = hook(ev, ts=int(time.time()) - 1000); check('old signature rejected', s == 400)
s, j = hook(ev); check('PromptPay 30 days → Pro for 30 days', s == 200 and 29.9 < days_left() < 30.1, pro())
s, j = hook(ev); check('same event twice is ignored', j.get('duplicate') and 29.9 < days_left() < 30.1)
ev2 = dict(ev, id='evt_2'); ev2['data'] = {'object': dict(ev['data']['object'], metadata={'user_id': U, 'plan': 'pp_365'})}
s, j = hook(ev2); check('buying 1 year while Pro extends from the end date', 394.9 < days_left() < 395.1, pro())
s, j = call(9921, {'action': 'status'}, {'Authorization': 'Bearer real'}); check('status shows Pro', j['pro'] is True)
ev3 = {'id': 'evt_3', 'type': 'checkout.session.completed', 'data': {'object': {'mode': 'payment', 'payment_status': 'unpaid', 'client_reference_id': U, 'metadata': {'user_id': U, 'plan': 'pp_30'}}}}
before = pro()['pro_until']; s, j = hook(ev3); check('unpaid PromptPay does not add time', pro()['pro_until'] == before)
# subscription flow for a fresh user
DB['pro_status'].pop(U)
evs = {'id': 'evt_4', 'type': 'checkout.session.completed', 'data': {'object': {'mode': 'subscription', 'subscription': 'sub_1', 'client_reference_id': U, 'customer': 'cus_1', 'metadata': {'user_id': U, 'plan': 'card_month'}}}}
s, j = hook(evs); check('card subscription → Pro until period end', s == 200 and pro().get('stripe_sub') == 'sub_1' and 29.9 < days_left() < 30.1 and pro()['status'] == 'active', pro())
STRIPE['sub'] = dict(STRIPE['sub'], current_period_end=int(time.time()) + 61 * 86400)
s, j = hook({'id': 'evt_5', 'type': 'invoice.paid', 'data': {'object': {'subscription': 'sub_1', 'customer': 'cus_1'}}}); check('monthly renewal extends Pro', 60.9 < days_left() < 61.1)
s, j = hook({'id': 'evt_6', 'type': 'customer.subscription.updated', 'data': {'object': dict(STRIPE['sub'], cancel_at_period_end=True)}}); check('cancelling keeps Pro to period end', pro()['cancel_at_period_end'] is True and 60.9 < days_left() < 61.1)
s, j = hook({'id': 'evt_7', 'type': 'customer.subscription.deleted', 'data': {'object': dict(STRIPE['sub'], status='canceled', current_period_end=int(time.time()) - 60)}}); check('ended subscription → not Pro', pro()['status'] == 'canceled' and days_left() < 0)
s, j = call(9921, {'action': 'checkout', 'plan': 'card_month'}, {'Authorization': 'Bearer real'}); check('can subscribe again after cancelling', s == 200)
s, j = call(9921, {'action': 'portal'}, {'Authorization': 'Bearer real'}); check('manage subscription link', s == 200 and 'billing.stripe.com' in j['url'])
s, j = call(9921, {'action': 'trial'}, {'Authorization': 'Bearer real'}); check('free trial starts once', s == 200 and j['trial_active'])
s, j = call(9921, {'action': 'trial'}, {'Authorization': 'Bearer real'}); check('second free trial refused', s == 409)

for p in procs: p.terminate()
srv.shutdown()
print(f'\n{npass} passed, {len(fails)} failed')
if fails: print('FAILED:', *fails, sep='\n  - '); [print(p.stderr.read().decode()[-800:]) for p in procs]; sys.exit(1)
