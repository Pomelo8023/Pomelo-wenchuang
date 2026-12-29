// 清道夫 Service Worker
// 作用：如果这个源(域名:端口)以前被别的应用注册过 Service Worker 并缓存了页面，
// 这段脚本会在浏览器下次访问时接管、清空所有缓存、注销自己、并刷新页面，
// 让浏览器重新从服务器拿最新的页面。
self.addEventListener('install', function () {
  self.skipWaiting();
});

self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    try {
      const keys = await caches.keys();
      await Promise.all(keys.map(function (k) { return caches.delete(k); }));
    } catch (e) {}
    try { await self.registration.unregister(); } catch (e) {}
    try {
      const list = await self.clients.matchAll({ type: 'window' });
      list.forEach(function (c) { try { c.navigate(c.url); } catch (e) {} });
    } catch (e) {}
  })());
});
