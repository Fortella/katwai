#!/usr/bin/env python3
"""KatWai smoke tests. Run before every publish:
    python3 tests/smoke.py [web_url] [artifact_url]
Needs the two local servers (site/ on :8766, the folder with katwai.html on :8765).
Network to Supabase / TikTok / Google is mocked. Exit code 1 on any failure."""
import json, sys
from playwright.sync_api import sync_playwright

WEB = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8766/'
ART = sys.argv[2] if len(sys.argv) > 2 else 'http://127.0.0.1:8765/katwai.html'
fails, passes = [], 0

def check(name, ok, info=''):
    global passes
    if ok: passes += 1; print('  ✓', name)
    else: fails.append(name); print('  ✗', name, info)

H = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*', 'Content-Type': 'application/json'}

def new_page(b, events, lang='th', vp=(1400, 900), mobile=False):
    ctx = b.new_context(viewport={'width': vp[0], 'height': vp[1]}, is_mobile=mobile, has_touch=mobile)
    pg = ctx.new_page(); errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    def sb(route):
        r = route.request
        if r.method == 'OPTIONS': return route.fulfill(status=200, headers=H)
        if '/rest/v1/kw_events' in r.url:
            events.append(json.loads(r.post_data or '{}')); return route.fulfill(status=201, headers=H, body='')
        if '/functions/v1/tiktok-api' in r.url:
            body = json.loads(r.post_data or '{}')
            if body.get('action') == 'status': return route.fulfill(status=200, headers=H, body=json.dumps({'connected': False}))
            return route.fulfill(status=200, headers=H, body='{}')
        if '/auth/v1/' in r.url:
            return route.fulfill(status=200, headers=H, body=json.dumps({'access_token': 'x', 'refresh_token': 'y', 'expires_in': 3600, 'user': {'id': '00000000-0000-0000-0000-000000000000'}}))
        return route.fulfill(status=200, headers=H, body='[]')
    pg.route('**/*supabase.co/**', sb)
    pg.route('**/generativelanguage.googleapis.com/**', lambda r: r.fulfill(status=404, headers=H, body='{}'))
    pg.add_init_script(f"localStorage.setItem('kw-lang','{lang}');localStorage.setItem('kw-tour','1')")
    return ctx, pg, errs

def hub_tools(pg):
    pg.click('#proBtn'); pg.wait_for_timeout(300)
    btns = pg.eval_on_selector_all('#proB .hub button', 'b=>b.map(x=>x.innerText.split("\\n")[0])')
    return btns

with sync_playwright() as p:
    b = p.chromium.launch()

    print('Artifact edition (Thai)')
    ev = []; ctx, pg, errs = new_page(b, ev)
    pg.goto(ART); pg.wait_for_timeout(2500)
    check('loads with no script errors', not errs, errs[:2])
    check('timeline has the sample project', pg.evaluate("document.querySelectorAll('.blk[data-k=clip]').length") >= 1)
    tools = hub_tools(pg)
    check('Pro hub lists the tools', len(tools) >= 8, tools)
    check('no telemetry outside the web edition', not pg.is_visible('#fbBtn') and not ev)
    ctx.close()

    print('Web edition (Thai)')
    ev = []; ctx, pg, errs = new_page(b, ev)
    pg.goto(WEB); pg.wait_for_timeout(2500)
    check('loads with no script errors', not errs, errs[:2])
    check('feedback button in header', pg.is_visible('#fbBtn'))
    check('media-storage notice shown once', pg.is_visible('#mNote'))
    pg.click('#mNoteX'); check('notice can be dismissed', not pg.is_visible('#mNote'))
    for key, sel in [('hook', None), ('ab', None), ('live', None)]:
        pass
    tools = hub_tools(pg)
    for want in ['Hook', 'A/B', 'ไลฟ์', 'พากย์', 'ป้าย', 'แบรนด์', 'TikTok', 'AI สร้างคลิป', 'AI สร้างรูป']:
        check(f'hub has “{want}”', any(want in t for t in tools), tools)
    # each hub tool opens without errors
    n = pg.eval_on_selector_all('#proB .hub button', 'b=>b.length')
    opened = 0
    for i in range(n):
        if not pg.is_visible('#proB .hub'): hub_tools(pg)
        btn = pg.locator('#proB .hub button').nth(i); label = btn.inner_text().split('\n')[0]
        if 'ถ่าย' in label or 'สอนใช้งาน' in label: continue   # camera / tour need user gestures
        before = len(errs); btn.click(); pg.wait_for_timeout(500)
        if len(errs) == before: opened += 1
        else: check(f'hub tool “{label}” opens', False, errs[-1])
        if 'พากย์' in label:
            pg.select_option('#ttsProv', 'local'); check('local TTS shows commercial-use warning', pg.is_visible('#ttsLic'))
            pg.select_option('#ttsProv', 'google'); check('cloud TTS hides the warning', not pg.is_visible('#ttsLic'))
        pg.evaluate('closePro()')
    check(f'all hub tools open ({opened})', opened >= 8)
    # error logging
    pg.evaluate("setTimeout(()=>{throw new Error('smoke-test boom')},0)"); pg.wait_for_timeout(600)
    e = [x for x in ev if x.get('kind') == 'error' and 'smoke-test boom' in x.get('msg', '')]
    check('uncaught errors are logged', bool(e))
    pg.evaluate("__kwToast('อัปโหลดไม่สำเร็จ (test)')"); pg.wait_for_timeout(500)
    check('error toasts are logged', any(x.get('kind') == 'error' and x['data'].get('type') == 'toast' for x in ev))
    pg.evaluate("__kwToast('บันทึกแล้ว')"); pg.wait_for_timeout(300)
    check('normal toasts are not logged', not any('บันทึกแล้ว' in x.get('msg', '') for x in ev))
    pg.evaluate("__kwToast('อ่านไฟล์ “ลูกค้า สมชาย.mp4” ไม่ได้ ส่งไป a@b.com')"); pg.wait_for_timeout(400)
    leak = [x for x in ev if 'สมชาย' in json.dumps(x, ensure_ascii=False) or 'a@b.com' in json.dumps(x)]
    check('file names and emails are scrubbed from logs', not leak, leak[:1])
    # feedback
    pg.evaluate('closePro()'); pg.click('#fbBtn'); pg.wait_for_timeout(200)
    pg.fill('#fbMsg', 'ทดสอบส่งความเห็น'); pg.click('#fbGo'); pg.wait_for_timeout(600)
    fb = [x for x in ev if x.get('kind') == 'feedback']
    check('feedback is sent', bool(fb) and fb[0]['msg'] == 'ทดสอบส่งความเห็น')
    check('feedback attaches recent errors', bool(fb) and len(fb[0]['data'].get('errors', [])) >= 1)
    # Pro waitlist
    pg.evaluate('closePro()'); pg.click('#proWBtn'); pg.wait_for_timeout(200)
    check('Pro page opens from header', pg.is_visible('#pwGo'))
    pg.click('.pwF input[value=ab]'); pg.click('[name=pwPlan][value=y]'); pg.click('[name=pwUse][value=sell]'); pg.click('#pwGo'); pg.wait_for_timeout(600)
    pr = [x for x in ev if x.get('kind') == 'pro']
    check('Pro reservation is sent', bool(pr) and pr[0]['msg'] == 'y' and pr[0]['data']['features'] == ['ab'], pr[:1])
    check('Pro page shows reserved state', pg.is_visible('.pwDone'))
    pg.evaluate('closePro()'); hub_tools(pg)
    check('Pro tools carry a PRO badge', pg.eval_on_selector_all('#proB .pbadge', 'x=>x.length') >= 4)
    check('hub shows Pro trial banner', pg.is_visible('#pwBanGo'))
    pg.evaluate('closePro()')
    # usage counts on leaving the page
    pg.evaluate("document.dispatchEvent(new Event('visibilitychange'));Object.defineProperty(document,'visibilityState',{value:'hidden',configurable:true});document.dispatchEvent(new Event('visibilitychange'))"); pg.wait_for_timeout(500)
    us = [x for x in ev if x.get('kind') == 'usage']
    check('usage counts are sent when leaving', bool(us) and 'proBtn' in us[-1]['data']['counts'], us[-1:] )
    # opt-out
    pg.evaluate("localStorage.setItem('kw-tele','0')"); k = len(ev)
    pg.evaluate("setTimeout(()=>{throw new Error('after opt-out')},0)"); pg.wait_for_timeout(500)
    check('opt-out stops error logging', len(ev) == k)
    check('no script errors during the run (besides the test ones)', all('boom' in x or 'opt-out' in x for x in errs), errs[:3])
    ctx.close()

    print('Web edition (English)')
    ev = []; ctx, pg, errs = new_page(b, ev, lang='en')
    pg.goto(WEB); pg.wait_for_timeout(2500)
    check('loads with no script errors', not errs, errs[:2])
    tools = hub_tools(pg)
    for want in ['My TikTok videos', 'AI video', 'Hook score']:
        check(f'English hub has “{want}”', any(want in t for t in tools), tools)
    pg.locator('#proB .hub button', has_text='AI video').click(); pg.wait_for_timeout(300)
    body = pg.inner_text('#proB')
    thai = [l for l in body.split('\n') if any('\u0e00' <= c <= '\u0e7f' for c in l)]
    check('AI video panel is fully English', not thai, thai[:3])
    pg.evaluate('closePro()'); pg.click('#proWBtn'); pg.wait_for_timeout(200)
    body = pg.inner_text('#proB'); thai = [l for l in body.split('\n') if any('\u0e00' <= c <= '\u0e7f' for c in l)]
    check('Pro page is fully English', not thai, thai[:3])
    pg.evaluate('closePro()'); pg.click('#fbBtn'); pg.wait_for_timeout(200)
    body = pg.inner_text('#proB'); thai = [l for l in body.split('\n') if any('\u0e00' <= c <= '\u0e7f' for c in l)]
    check('feedback dialog is fully English', not thai, thai[:3])
    ctx.close()

    print('Billing (mocked Stripe backend)')
    def billing(state):
        ev = []; ctx, pg, errs = new_page(b, ev)
        calls = []
        def pbr(route):
            r = route.request
            if r.method == 'OPTIONS': return route.fulfill(status=200, headers=H)
            body = json.loads(r.post_data or '{}'); calls.append(body)
            return route.fulfill(status=200, headers=H, body=json.dumps(state))
        pg.route('**/functions/v1/pro-billing', pbr)
        cfgv = {'payments_open': state.get('configured'), 'test_mode': state.get('test'), 'enforce': state.get('enforce'), 'trial_days': 7, 'price_month': 49, 'price_year': 490}
        pg.route('**/rest/v1/app_config*', lambda route: route.fulfill(status=200, headers=H, body=json.dumps([{'value': cfgv}])) if route.request.method != 'OPTIONS' else route.fulfill(status=200, headers=H))
        return ctx, pg, errs, calls
    base = {'configured': True, 'test': True, 'enforce': False, 'trial_days': 7, 'price_month': 49, 'price_year': 490, 'pro': False}
    ctx, pg, errs, calls = billing(base)
    pg.goto(WEB); pg.wait_for_timeout(2500); pg.click('#proWBtn'); pg.wait_for_timeout(500)
    check('Pro page shows the three plans when payments are on', pg.eval_on_selector_all('.pbBuy [data-plan]', 'x=>x.length') == 3)
    check('test-mode banner is shown', pg.is_visible('.pbTest'))
    check('signed-out users are asked to sign in', pg.is_visible('.pbNote'))
    pg.click('.pbBuy [data-plan=card_month]'); pg.wait_for_timeout(500)
    check('buying while signed out opens the sign-in panel', pg.is_visible('#acct') and not any(c.get('action') == 'checkout' for c in calls))
    check('no script errors on the billing page', not errs, errs[:2])
    ctx.close()
    ctx, pg, errs, calls = billing(dict(base))
    pg.goto(WEB + '?pro=cancel'); pg.wait_for_timeout(2500)
    check('?pro=… is removed from the address after returning', 'pro=' not in pg.url)
    ctx.close()
    ctx, pg, errs, calls = billing(dict(base, enforce=True))
    pg.goto(WEB); pg.wait_for_timeout(2500); hub_tools(pg)
    pg.locator('#proB .hub button:has(.pbadge)').first.click(); pg.wait_for_timeout(500)
    check('locked PRO tool opens the Pro page when the switch is on', pg.is_visible('.pbBuy'))
    check('free trial button offered when enforcing', pg.is_visible('.pbBuy [data-act=trial]'))
    pg.evaluate('closePro()'); hub_tools(pg); pg.click('[data-hub=hook]'); pg.wait_for_timeout(500)
    check('free tools stay open when enforcing', not pg.is_visible('.pbBuy'))
    ctx.close()
    ctx, pg, errs, calls = billing(dict(base, enforce=True, configured=False))
    pg.goto(WEB); pg.wait_for_timeout(2500); hub_tools(pg)
    pg.locator('#proB .hub button:has(.pbadge)').first.click(); pg.wait_for_timeout(500)
    check('nothing is locked while payments are not configured', not pg.is_visible('.pbBuy') and not pg.is_visible('#pwGo'))
    ctx.close()

    print('Mobile (iPhone size)')
    ev = []; ctx, pg, errs = new_page(b, ev, vp=(390, 844), mobile=True)
    pg.goto(WEB); pg.wait_for_timeout(2500)
    check('loads with no script errors', not errs, errs[:2])
    check('no sideways scrolling', pg.evaluate('document.documentElement.scrollWidth<=innerWidth+1'))
    check('bottom navigation visible', pg.is_visible('#mNav'))
    pg.click('#mMore'); pg.wait_for_timeout(200)
    check('feedback reachable from the ⋯ menu', pg.is_visible('#fbBtn'))
    ctx.close()
    b.close()

print(f'\n{passes} passed, {len(fails)} failed')
if fails: print('FAILED:', *fails, sep='\n  - '); sys.exit(1)
