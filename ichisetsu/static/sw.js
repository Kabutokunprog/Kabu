// 今日の一節：通知を受け取って表示し、タップでアプリを開く
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = {body: event.data && event.data.text()}; }
  const title = data.title || "📖 今日の一節";
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || "今日の日記を書きましょう。",
    icon: "/ichisetsu/static/icon-180.png",
    badge: "/ichisetsu/static/icon-180.png",
    tag: "ichisetsu-daily",
    data: {url: data.url || "/ichisetsu/"},
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/ichisetsu/";
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({type: "window", includeUncontrolled: true});
    for (const c of all) {
      if (c.url.includes("/ichisetsu/") && "focus" in c) { c.navigate(url); return c.focus(); }
    }
    return self.clients.openWindow(url);
  })());
});
