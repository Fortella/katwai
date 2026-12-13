/* คัตไว offline cache: the app page is fetched fresh when online (so updates show at once) and served from cache offline;
   fonts, stickers, sounds and icons are cached the first time they load. Requests to other sites (the AI) are never cached. */
const V = 'katwai-v1';
const CORE = ['./', 'index.html', 'manifest.webmanifest', 'fonts/fonts.css', 'icon-192.png', 'icon-512.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open(V).then(c => c.addAll(CORE)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== V).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || u.origin !== location.origin || r.headers.has('range')) return;
  if (r.mode === 'navigate' || u.pathname.endsWith('/') || u.pathname.endsWith('.html')) {
    e.respondWith(fetch(r).then(res => { const c = res.clone(); caches.open(V).then(x => x.put(r, c)); return res; })
      .catch(() => caches.match(r).then(m => m || caches.match('index.html'))));
    return;
  }
  e.respondWith(caches.match(r).then(m => m || fetch(r).then(res => {
    if (res.ok && res.type === 'basic') { const c = res.clone(); caches.open(V).then(x => x.put(r, c)); }
    return res;
  })));
});
