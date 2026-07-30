// Enough of a service worker to make Zeche installable and to survive the
// restaurant wifi. Pages and API calls always try the network first.
const V = 'zeche-v2';
const SHELL = [
  '/static/style.css',
  '/static/app.js',
  '/static/icon-192.png',
  '/static/icon-512.png',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(V).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== V).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/')) return;  // never serve a stale bill

  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((res) => {
      const copy = res.clone();
      caches.open(V).then((c) => c.put(e.request, copy));
      return res;
    })));
    return;
  }

  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
