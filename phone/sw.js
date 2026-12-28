// hops on the phone: the service worker, here only for alerts (it keeps no copy of the page or the cards).
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("push", e => {
  let d = {};
  try { d = e.data.json(); } catch (_) {}
  e.waitUntil((async () => {
    await self.registration.showNotification(d.title || "A hop to verify", { body: d.body || "", tag: "hops", renotify: true });
    if (navigator.setAppBadge && d.n != null) await navigator.setAppBadge(d.n).catch(() => {});
  })());
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: "window" });
    if (all.length) return all[0].focus();
    return self.clients.openWindow("/");
  })());
});
