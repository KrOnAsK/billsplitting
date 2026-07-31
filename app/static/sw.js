// Enough of a service worker to make Zeche installable and to survive the
// restaurant wifi. Everything is network first; the cache is only ever the
// fallback for when the network fails.
//
// There is deliberately no version constant. The old one had to be bumped by
// hand on every deploy or browsers kept serving a stale app.js forever — and
// it never got bumped. Network-first makes the cache self-updating: any
// successful response overwrites what's stored under the same URL.
const CACHE = 'zeche';
const SHELL = [
  '/static/style.css',
  '/static/app.js',
  '/static/icon-192.png',
  '/static/icon-512.png',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/')) return;  // never serve a stale bill

  e.respondWith(
    fetch(e.request)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(e.request, copy));
        }
        return res;
      })
      .catch(() => caches.match(e.request))
  );
});
