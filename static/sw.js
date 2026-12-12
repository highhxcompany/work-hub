/* WorkHub service worker: keeps the app shell available offline. API calls are never cached (money and jobs must be live). */
const CACHE = "workhub-shell-v1";
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(["/", "/style.css", "/app.js", "/icon-192.png"])).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then(r => { if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); } return r; }).catch(() => caches.match(e.request).then(r => r || caches.match("/"))));
});
/* Push: the server sends an empty signed message; we ask it what happened, then show it. */
self.addEventListener("push", e => {
  e.waitUntil((async () => {
    let n = { title: "WorkHub", body: "You have a new update.", link: "#/alerts" };
    try { const sub = await self.registration.pushManager.getSubscription(); if (sub) { const r = await fetch("/api/push/peek", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint: sub.endpoint }) }); if (r.ok) n = await r.json(); } } catch (err) { /* offline: generic text */ }
    await self.registration.showNotification(n.title, { body: n.body, icon: "/icon-192.png", badge: "/icon-192.png", tag: "workhub", renotify: true, data: { link: n.link || "#/alerts" } });
  })());
});
self.addEventListener("notificationclick", e => {
  e.notification.close(); const link = (e.notification.data && e.notification.data.link) || "#/alerts";
  e.waitUntil((async () => { const all = await clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of all) if ("focus" in c) { await c.focus(); c.postMessage({ go: link }); return; }
    await clients.openWindow("/" + link); })());
});
