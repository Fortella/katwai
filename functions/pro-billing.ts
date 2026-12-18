// pro-billing: status / checkout / portal for KatWai Pro (Stripe). verify_jwt: true
const SB = Deno.env.get('SUPABASE_URL')!.replace(/\/$/, '');
const SRK = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!;
const SK = (Deno.env.get('STRIPE_SECRET_KEY') ?? '').trim();
const API = Deno.env.get('STRIPE_API_BASE') ?? 'https://api.stripe.com';
const APP = 'https://fortella.github.io/katwai/';
const ORIGINS = [/^https:\/\/fortella\.github\.io$/, /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/];
const PLANS: Record<string, { mode: 'subscription' | 'payment'; amount: number; days?: number; label: string; methods: string[] }> = {
  card_month: { mode: 'subscription', amount: 4900, label: 'KatWai Pro รายเดือน', methods: ['card'] },
  pp_30: { mode: 'payment', amount: 4900, days: 30, label: 'KatWai Pro 30 วัน', methods: ['promptpay', 'card'] },
  pp_365: { mode: 'payment', amount: 49000, days: 365, label: 'KatWai Pro 1 ปี', methods: ['promptpay', 'card'] },
};
function cors(req: Request) {
  const o = req.headers.get('origin') || '';
  return {
    'Access-Control-Allow-Origin': ORIGINS.some((r) => r.test(o)) ? o : 'https://fortella.github.io',
    'Access-Control-Allow-Headers': 'authorization, apikey, content-type, x-client-info',
    'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Vary': 'Origin',
  };
}
const json = (req: Request, body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors(req), 'Content-Type': 'application/json' } });
const H = () => ({ apikey: SRK, Authorization: 'Bearer ' + SRK, 'Content-Type': 'application/json' });
async function me(req: Request) {
  const a = req.headers.get('authorization') || '';
  if (!a.startsWith('Bearer ')) return null;
  const r = await fetch(SB + '/auth/v1/user', { headers: { apikey: SRK, Authorization: a } });
  return r.ok ? await r.json() : null;
}
async function row(uid: string) {
  const r = await fetch(`${SB}/rest/v1/pro_status?user_id=eq.${uid}&select=*`, { headers: H() });
  if (!r.ok) throw new Error('db ' + r.status);
  return (await r.json())[0] || null;
}
async function upsert(v: Record<string, unknown>) {
  const r = await fetch(`${SB}/rest/v1/pro_status`, { method: 'POST', headers: { ...H(), Prefer: 'resolution=merge-duplicates,return=minimal' }, body: JSON.stringify({ ...v, updated_at: new Date().toISOString() }) });
  if (!r.ok) throw new Error('db ' + r.status + ' ' + (await r.text()).slice(0, 200));
}
async function config() {
  const r = await fetch(`${SB}/rest/v1/app_config?key=eq.pro&select=value`, { headers: H() });
  return r.ok ? ((await r.json())[0]?.value ?? {}) : {};
}
function form(o: Record<string, unknown>, p = '', out: string[] = []) {
  for (const [k, v] of Object.entries(o)) {
    const key = p ? `${p}[${k}]` : k;
    if (v === undefined || v === null) continue;
    if (Array.isArray(v)) v.forEach((x, i) => typeof x === 'object' ? form(x as Record<string, unknown>, `${key}[${i}]`, out) : out.push(`${encodeURIComponent(`${key}[${i}]`)}=${encodeURIComponent(String(x))}`));
    else if (typeof v === 'object') form(v as Record<string, unknown>, key, out);
    else out.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(v))}`);
  }
  return out.join('&');
}
async function stripe(path: string, body?: Record<string, unknown>) {
  const r = await fetch(API + '/v1/' + path, {
    method: body ? 'POST' : 'GET',
    headers: { Authorization: 'Bearer ' + SK, 'Content-Type': 'application/x-www-form-urlencoded', 'Stripe-Version': '2024-06-20' },
    body: body ? form(body) : undefined,
  });
  const j = await r.json();
  if (!r.ok) { console.error('stripe error', path, JSON.stringify(j.error || j).slice(0, 400)); throw new Error((j.error && j.error.code) || 'stripe_' + r.status); }
  return j;
}
function view(s: any, cfg: any) {
  const now = Date.now(), until = s?.pro_until ? new Date(s.pro_until).getTime() : 0;
  const trialDays = Number(cfg.trial_days ?? 7), ts = s?.trial_started ? new Date(s.trial_started).getTime() : 0;
  const trialUntil = ts ? ts + trialDays * 864e5 : 0;
  return {
    pro: until > now, pro_until: s?.pro_until ?? null, plan: s?.plan ?? null, status: s?.status ?? null,
    cancel_at_period_end: !!s?.cancel_at_period_end, has_sub: !!s?.stripe_sub, can_manage: !!s?.stripe_customer,
    trial_used: !!ts, trial_active: trialUntil > now, trial_until: ts ? new Date(trialUntil).toISOString() : null,
  };
}
Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: cors(req) });
  try {
    const body = await req.json().catch(() => ({}));
    const cfg = await config();
    const configured = /^(sk|rk)_(live|test)_/.test(SK) && cfg.payments_open !== false;
    const base = { configured, test: /^(sk|rk)_test_/.test(SK), enforce: !!cfg.enforce, trial_days: Number(cfg.trial_days ?? 7), price_month: cfg.price_month ?? 49, price_year: cfg.price_year ?? 490 };
    const u = await me(req);
    if (body.action === 'config') return json(req, base);
    if (!u?.id) return json(req, { ...base, error: 'login' }, 401);
    const anon = !!u.is_anonymous || !u.email;
    const s = await row(u.id);
    if (body.action === 'status') return json(req, { ...base, anon, ...view(s, cfg) });
    if (anon) return json(req, { ...base, error: 'need_account' }, 403);
    if (body.action === 'trial') {
      if (s?.trial_started) return json(req, { ...base, ...view(s, cfg), error: 'trial_used' }, 409);
      await upsert({ user_id: u.id, trial_started: new Date().toISOString() });
      return json(req, { ...base, ...view({ ...s, trial_started: new Date().toISOString() }, cfg) });
    }
    if (!configured) return json(req, { ...base, error: 'not_configured' }, 503);
    let cust = s?.stripe_customer as string | undefined;
    if (!cust && body.action !== 'portal') {
      const c = await stripe('customers', { email: u.email, metadata: { user_id: u.id } });
      cust = c.id; await upsert({ user_id: u.id, stripe_customer: cust });
    }
    if (body.action === 'checkout') {
      const p = PLANS[String(body.plan)];
      if (!p) return json(req, { error: 'bad_plan' }, 400);
      if (p.mode === 'subscription' && s?.stripe_sub && s?.status && !['canceled', 'incomplete_expired'].includes(s.status)) return json(req, { error: 'already_subscribed' }, 409);
      const meta = { user_id: u.id, plan: String(body.plan) };
      const price_data: Record<string, unknown> = { currency: 'thb', unit_amount: p.amount, product_data: { name: p.label } };
      if (p.mode === 'subscription') price_data.recurring = { interval: 'month' };
      const sess = await stripe('checkout/sessions', {
        mode: p.mode, customer: cust, client_reference_id: u.id, metadata: meta,
        line_items: [{ price_data, quantity: 1 }], payment_method_types: p.methods, locale: 'th',
        success_url: APP + '?pro=success', cancel_url: APP + '?pro=cancel',
        ...(p.mode === 'subscription' ? { subscription_data: { metadata: meta } } : { payment_intent_data: { metadata: meta } }),
      });
      return json(req, { url: sess.url });
    }
    if (body.action === 'portal') {
      if (!cust) return json(req, { error: 'no_customer' }, 404);
      const ps = await stripe('billing_portal/sessions', { customer: cust, return_url: APP });
      return json(req, { url: ps.url });
    }
    return json(req, { error: 'bad_action' }, 400);
  } catch (e) {
    console.error('pro-billing', String(e));
    return json(req, { error: String((e as Error).message || e).slice(0, 120) }, 500);
  }
});
