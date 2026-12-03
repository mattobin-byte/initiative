// App shell cached for offline use; session data always fetched fresh when online.
const CACHE = "initiative-v1";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon-512.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin || e.request.method !== "GET") return;
  // Network first, fall back to cache (so the app opens offline at the NEC).
  e.respondWith(fetch(e.request).then(r => {
    const copy = r.clone();
    caches.open(CACHE).then(c => c.put(url.pathname.endsWith("events.json") ? "events.json" : e.request, copy));
    return r;
  }).catch(() => caches.match(url.pathname.endsWith("events.json") ? "events.json" : e.request)));
});
