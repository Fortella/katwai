// stripe-webhook: Stripe tells us about payments; we set pro_until. verify_jwt: false (Stripe signs instead)
const SB = Deno.env.get('SUPABASE_URL')!.replace(/\/$/, '');
const SRK = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!;
const SK = (Deno.env.get('STRIPE_SECRET_KEY') ?? '').trim();
const API = Deno.env.get('STRIPE_API_BASE') ?? 'https://api.stripe.com';
const WHS = (Deno.env.get('STRIPE_WEBHOOK_SECRET') ?? '').trim();
const DAYS: Record<string, number> = { pp_30: 30, pp_365: 365 };
const H = () => ({ apikey: SRK, Authorization: 'Bearer ' + SRK, 'Content-Type': 'application/json' });
const ok = (b: unknown = { received: true }, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { 'Content-Type': 'application/json' } });

async function hmacHex(secret: string, msg: string) {
  const k = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', k, new TextEncoder().encode(msg));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, '0')).join('');
}
function safeEq(a: string, b: string) { if (a.length !== b.length) return false; let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i); return d === 0; }
async function verify(payload: string, header: string) {
  const parts = Object.fromEntries(header.split(',').map((x) => x.split('=') as [string, string]).filter((x) => x.length === 2).map(([k, v]) => [k.trim(), v]));
  const t = Number(parts.t); if (!t || Math.abs(Date.now() / 1000 - t) > 300) return false;
  const v1s = header.split(',').filter((x) => x.trim().startsWith('v1=')).map((x) => x.trim().slice(3));
  const exp = await hmacHex(WHS, `${t}.${payload}`);
  return v1s.some((v) => safeEq(v, exp));
}
async function get(uid: string) {
  const r = await fetch(`${SB}/rest/v1/pro_status?user_id=eq.${uid}&select=*`, { headers: H() });
  if (!r.ok) throw new Error('db ' + r.status); return (await r.json())[0] || null;
}
async function byCustomer(c: string) {
  const r = await fetch(`${SB}/rest/v1/pro_status?stripe_customer=eq.${encodeURIComponent(c)}&select=*`, { headers: H() });
  if (!r.ok) throw new Error('db ' + r.status); return (await r.json())[0] || null;
}
async function upsert(v: Record<string, unknown>) {
  const r = await fetch(`${SB}/rest/v1/pro_status`, { method: 'POST', headers: { ...H(), Prefer: 'resolution=merge-duplicates,return=minimal' }, body: JSON.stringify({ ...v, updated_at: new Date().toISOString() }) });
  if (!r.ok) throw new Error('db ' + r.status + ' ' + (await r.text()).slice(0, 200));
}
async function firstTime(id: string, type: string) {
  const r = await fetch(`${SB}/rest/v1/stripe_events`, { method: 'POST', headers: { ...H(), Prefer: 'return=minimal' }, body: JSON.stringify({ id, type }) });
  if (r.status === 409) return false;
  if (!r.ok) throw new Error('db ' + r.status); return true;
}
async function forget(id: string) { await fetch(`${SB}/rest/v1/stripe_events?id=eq.${encodeURIComponent(id)}`, { method: 'DELETE', headers: H() }); }
async function sub(id: string) {
  const r = await fetch(API + '/v1/subscriptions/' + id, { headers: { Authorization: 'Bearer ' + SK } });
  if (!r.ok) throw new Error('stripe sub ' + r.status); return await r.json();
}
function subEnd(s: any) { const e = s.current_period_end ?? s.items?.data?.[0]?.current_period_end; return e ? new Date(e * 1000).toISOString() : null; }
async function applySub(s: any, uidHint?: string) {
  const uid = uidHint || s.metadata?.user_id || (await byCustomer(s.customer))?.user_id;
  if (!uid) { console.error('no user for subscription', s.id); return; }
  const active = ['active', 'trialing', 'past_due'].includes(s.status);
  const cur = await get(uid);
  const end = subEnd(s);
  // never shorten time someone already paid for with a PromptPay pass
  const keep = cur?.pro_until && (!end || new Date(cur.pro_until) > new Date(end)) && cur.plan !== 'card_month' ? cur.pro_until : null;
  await upsert({ user_id: uid, stripe_customer: s.customer, stripe_sub: s.id, status: s.status, plan: 'card_month', cancel_at_period_end: !!s.cancel_at_period_end,
    pro_until: keep || (active || s.status === 'canceled' ? end : cur?.pro_until ?? null) });
}
Deno.serve(async (req) => {
  if (req.method !== 'POST') return ok({ error: 'method' }, 405);
  if (!WHS) return ok({ error: 'not_configured' }, 503);
  const payload = await req.text();
  if (!(await verify(payload, req.headers.get('stripe-signature') || ''))) return ok({ error: 'bad_signature' }, 400);
  const ev = JSON.parse(payload);
  if (!(await firstTime(ev.id, ev.type))) return ok({ received: true, duplicate: true });
  try {
    const o = ev.data?.object || {};
    if (ev.type === 'checkout.session.completed' || ev.type === 'checkout.session.async_payment_succeeded') {
      const uid = o.client_reference_id || o.metadata?.user_id; const plan = o.metadata?.plan;
      if (!uid) { console.log('stripe event without KatWai user, skipped', ev.type, ev.id); return ok({ received: true, skipped: 'no_user' }); }
      if (o.mode === 'payment') {
        if (o.payment_status !== 'paid') return ok({ received: true, waiting: o.payment_status });
        const cur = await get(uid); const from = Math.max(Date.now(), cur?.pro_until ? new Date(cur.pro_until).getTime() : 0);
        await upsert({ user_id: uid, stripe_customer: o.customer || cur?.stripe_customer, plan: cur?.stripe_sub && cur?.status === 'active' ? cur.plan : plan, status: cur?.stripe_sub ? cur.status : 'paid',
          pro_until: new Date(from + (DAYS[plan] || 30) * 864e5).toISOString() });
      } else if (o.mode === 'subscription' && o.subscription) {
        await applySub(await sub(o.subscription), uid);
      }
    } else if (ev.type === 'invoice.paid' && (o.subscription || o.parent?.subscription_details?.subscription)) {
      await applySub(await sub(o.subscription || o.parent.subscription_details.subscription));
    } else if (ev.type.startsWith('customer.subscription.')) {
      await applySub(o);
    }
    console.log('stripe event', ev.type, ev.id);
    return ok();
  } catch (e) {
    console.error('stripe-webhook', ev.type, String(e));
    await forget(ev.id);   // let Stripe retry
    return ok({ error: 'retry' }, 500);
  }
});
