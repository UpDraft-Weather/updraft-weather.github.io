/* Updraft app: open instantly and keep working with weak or no signal.
   - Pages: network first (always the newest), saved copy when offline.
   - Shared files, icons and the map library: served from the phone right away, refreshed in the background.
   - Weather data always comes fresh from the National Weather Service and other sources; it is never cached here. */
// Phone notifications (OneSignal web push) are handled by this same worker.
try { importScripts('https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.sw.js'); } catch (e) {}

const VER = '__WEB_VERSION__';
const CACHE = 'updraft-app-' + VER;
const SHELL = ['./', './index.html', './manifest.webmanifest', './apple-touch-icon.png', './icon-192.png', './icon-512.png',
  './radar.html', './severe.html', './more.html', './forecast.html',
  './assets/ud.css?v=' + VER, './assets/ud.js?v=' + VER,
  'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css', 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js'];
const STATIC = /\.(css|js|png|svg|webp|woff2?|webmanifest)$/;
const LIBS = /^https:\/\/(cdnjs\.cloudflare\.com|fonts\.(googleapis|gstatic)\.com|cdn\.jsdelivr\.net)\//;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => Promise.all(SHELL.map(u => c.add(u).catch(() => {})))).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k.startsWith('updraft-app-') && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

const put = (req, res) => { if (res && (res.ok || res.type === 'opaque')) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); } return res; };

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const same = url.origin === location.origin;
  // libraries and our own static files: from the phone at once, refreshed quietly
  if (LIBS.test(req.url) || (same && STATIC.test(url.pathname) && !/today\.(png|webp)$/.test(url.pathname))) {
    e.respondWith(caches.match(req).then(hit => {
      const net = fetch(req).then(r => put(req, r)).catch(() => hit);
      return hit || net;
    }));
    return;
  }
  if (!same) return;  // weather data, radar tiles and maps: straight to the network
  // pages: newest from the network, saved copy offline
  e.respondWith(fetch(req).then(r => put(req, r))
    .catch(() => caches.match(req, {ignoreSearch: true}).then(r => r || caches.match('./index.html'))));
});
