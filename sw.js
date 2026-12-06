// 찾았대 서비스 워커 — 앱을 꺼 둬도 푸시 알림을 띄우고, 누르면 앱을 연다.
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });

self.addEventListener('push', function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { title: '찾았대', body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (cs) {
    // 앱을 보고 있는 중이면 화면 안 알림으로만 처리
    var vis = cs.filter(function (c) { return c.visibilityState === 'visible' && c.focused; })[0];
    if (vis) { vis.postMessage({ type: 'push', data: d }); return; }
    return self.registration.showNotification(d.title || '찾았대', {
      body: d.body || '', icon: 'icons/icon-192.png', badge: 'icons/favicon-32.png',
      tag: d.tag || undefined, renotify: !!d.tag, data: { url: d.url || './' }
    });
  }));
});

self.addEventListener('notificationclick', function (e) {
  e.notification.close();
  var url = new URL((e.notification.data && e.notification.data.url) || './', self.registration.scope).href;
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (cs) {
    for (var i = 0; i < cs.length; i++) {
      if (cs[i].url.indexOf(self.registration.scope) === 0) { cs[i].postMessage({ type: 'open', url: url }); return cs[i].focus(); }
    }
    return self.clients.openWindow(url);
  }));
});
