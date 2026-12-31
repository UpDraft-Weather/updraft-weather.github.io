/* Updraft website — shared code: header, location search, data helpers, icons. */
(function () {
'use strict';
const UD = window.UD = {};

UD.LOGO = '<svg viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg" aria-hidden="true"><rect width="48" height="48" rx="13" fill="#3DDCFF"/><g fill="none" stroke="#0A1430" stroke-linecap="round" stroke-linejoin="round"><path d="M13 31 L24 20 L35 31" stroke-width="5"/><path d="M16 39 L24 31 L32 39" stroke-width="5" opacity=".55"/><path d="M18 14 L24 8 L30 14" stroke-width="4" opacity=".8"/></g></svg>';
UD.HOME = {lat: 29.1694, lon: -95.4319, name: 'Angleton', region: 'TX', county: 'Brazoria County'};
UD.TZ_HOME = 'America/Chicago';
UD.REPO = 'UpDraft-Weather/updraft-weather.github.io';
UD.RAW = 'https://raw.githubusercontent.com/' + UD.REPO + '/main/';
UD.UA = {Accept: 'application/geo+json'};

const PAGES = [
  ['index.html', 'Forecast'], ['radar.html', 'Radar & storms'], ['severe.html', 'Alerts'], ['hurricane.html', 'Hurricanes'], ['rain.html', 'Rainfall'],
];
// the rest sit under "More" on wide screens (and are listed in full in the phone menu)
const MORE = [['fishing.html', 'Fishing & marine'], ['discussion.html', 'Forecast discussion'], ['climate.html', 'Climate & records'],
  ['report.html', 'Forecast report card'], ['status.html', 'System status']];

/* ---------------------------------------------------------------- small helpers */
UD.$ = (s, r = document) => r.querySelector(s);
UD.$$ = (s, r = document) => [...r.querySelectorAll(s)];
UD.esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
UD.round = v => v == null || isNaN(v) ? null : Math.round(v);
UD.deg = v => v == null || isNaN(v) ? '—' : Math.round(v) + '°';
UD.store = {
  get(k, d) { try { const v = localStorage.getItem('ud_' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('ud_' + k, JSON.stringify(v)); } catch (e) {} },
};
UD.compass = d => d == null ? '' : ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'][Math.round(d / 22.5) % 16];
UD.time = (d, tz, o = {}) => new Date(d).toLocaleTimeString('en-US', {hour: 'numeric', minute: '2-digit', timeZone: tz || UD.tz, ...o});
UD.hour = (d, tz) => new Date(d).toLocaleTimeString('en-US', {hour: 'numeric', timeZone: tz || UD.tz}).replace(':00', '').replace(' ', '');
UD.dayName = (d, tz, o = {weekday: 'short'}) => new Date(d).toLocaleDateString('en-US', {timeZone: tz || UD.tz, ...o});
UD.ymd = (d, tz) => new Date(d).toLocaleDateString('en-CA', {timeZone: tz || UD.tz});

const memo = {}, inflight = {};
/* fetch JSON with a timeout and a cache. Two callers asking for the same URL at once share one request.
   Lookups that rarely change (ttl of an hour or more: grid points, stations, places) are kept across visits. */
UD.json = async (url, {ttl = 300, headers, timeout = 15000} = {}) => {
  const key = 'c_' + url, keep = ttl >= 3600, box = keep ? localStorage : sessionStorage;
  if (ttl) {
    if (memo[key] && memo[key].t > Date.now() - ttl * 1000) return memo[key].v;
    try { const c = JSON.parse(box.getItem(key)); if (c && c.t > Date.now() - ttl * 1000) return (memo[key] = c).v; } catch (e) {}
  }
  if (inflight[url]) return inflight[url];
  const nws = url.startsWith('https://api.weather.gov/');
  const job = (async () => {
    try {
      let v, err;
      // While the Weather Service is blocking this network (its firewall answers "Access Denied" for a while
      // after heavy use), don't keep knocking: every refused request extends the block. Go to the backups.
      const skip = nws && UD.nwsBlocked();
      for (let i = 0; i < (skip ? 0 : nws ? 2 : 1); i++) {
        if (i) await new Promise(r => setTimeout(r, 2500));
        const ctl = new AbortController(); const tm = setTimeout(() => ctl.abort(), timeout);
        try {
          const r = await fetch(url, {headers, signal: ctl.signal});
          if (!r.ok) throw new Error(r.status + ' ' + url);
          v = await r.json(); err = null; break;
        } catch (e) {
          err = e;
          // a refused request shows up as a network error (the block page carries no permission for browsers)
          if (nws && e.name === 'TypeError') { if (await UD.nwsConfirmBlock(url)) UD.nwsBlock(); break; }
          if (!/^(429|5\d\d) /.test(e.message)) break;   // only busy/server errors are worth one more try
        } finally { clearTimeout(tm); }
      }
      if (skip) err = new Error('NWS blocked for now');
      if (err) {
        if (nws) {
          // alerts: Updraft's own copy (refreshed every few minutes by the storm watch)
          if (url.includes('/alerts/active')) { const m = await UD.safe(alertMirror(url)); if (m) { UD.usedBackup('alerts', m.updated); return m; } }
          // forecasts, conditions, discussion for the home towns: the 30-minute copy
          const m = await UD.safe(nwsMirror());
          if (m && m.data[url]) { UD.usedBackup('forecast', m.updated); return m.data[url]; }
        }
        // anything else: the last copy we had, however old, beats an empty page
        try { const c = JSON.parse(box.getItem(key)) || JSON.parse(localStorage.getItem(key)); if (c && c.v) { if (nws) UD.usedBackup('saved', c.t); return c.v; } } catch (e) {}
        throw err;
      }
      if (ttl) {
        memo[key] = {t: Date.now(), v};
        const txt = JSON.stringify(memo[key]);
        if (!keep || txt.length < 200000) try { box.setItem(key, txt); } catch (e) { if (keep) pruneKept(); }
      }
      return v;
    } finally { delete inflight[url]; }
  })();
  return (inflight[url] = job);
};
/* Weather Service block switch: remembered for 5 minutes on this device */
UD.nwsBlocked = () => { try { return Date.now() - (+localStorage.getItem('nws_block') || 0) < 5 * 60e3; } catch (e) { return false; } };
UD.nwsBlock = () => { try { localStorage.setItem('nws_block', Date.now()); } catch (e) {} };
/* A failed request is only a block when the server did answer, just without permission for browsers. Requests the
   browser cancelled because the visitor left the page, or that failed because the device is offline, are not. */
let leaving = false; addEventListener('pagehide', () => { leaving = true; }); addEventListener('beforeunload', () => { leaving = true; });
UD.nwsConfirmBlock = async url => {
  if (leaving || !navigator.onLine) return false;
  try { await fetch(url, {mode: 'no-cors', cache: 'no-store', signal: AbortSignal.timeout(8000)}); return !leaving; } catch (e) { return false; }
};
let mirrorJob = null;
const nwsMirror = () => mirrorJob || (mirrorJob = fetch(UD.RAW + 'status/nws_mirror.json?t=' + Math.floor(Date.now() / 3e5))
  .then(r => r.ok ? r.json() : null).then(m => m && Date.now() - new Date(m.updated) < 12 * 3600e3 ? m : null).catch(() => null));
/* A small note under the header whenever a page is showing backup data, so nobody mistakes it for live */
UD.usedBackup = (kind, when) => {
  if (UD._bk) return; UD._bk = 1;
  const add = () => {
    const t = when ? new Date(when) : null, ago = t && !isNaN(t) ? Math.max(1, Math.round((Date.now() - t) / 6e4)) : null;
    const el = document.createElement('div'); el.className = 'bknote'; el.setAttribute('role', 'status');
    el.innerHTML = `<div class="wrap"><b>Backup data</b> The National Weather Service isn't answering this device right now, so Updraft is showing its own copy${ago ? `, updated ${ago < 90 ? ago + ' min' : Math.round(ago / 60) + ' hr'} ago` : ''}. It switches back automatically. <a href="status.html">Status</a></div>`;
    const top = document.querySelector('header.top'); top ? top.after(el) : document.body.prepend(el);
  };
  document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', add) : add();
};
/* Backup for active alerts: status/live_alerts.json in the repo holds every active Texas/Louisiana alert.
   Answers the same questions the alerts API does (area=, event=, point=) for places it covers. */
async function alertMirror(url) {
  const q = new URL(url).searchParams, areas = (q.get('area') || '').split(',').filter(Boolean);
  if (areas.some(a => !['TX', 'LA'].includes(a))) return null;
  const r = await fetch(UD.RAW + 'status/live_alerts.json?t=' + Math.floor(Date.now() / 6e4));
  if (!r.ok) return null;
  const m = await r.json();
  if (Date.now() - new Date(m.updated) > 6 * 3600e3) return null; // too old to trust
  let f = m.features;
  const zid = z => String(z).split('/').pop();
  if (areas.length) f = f.filter(x => (x.properties.affectedZones || []).some(z => areas.some(a => zid(z).startsWith(a))));
  if (q.get('event')) { const ev = new Set(q.get('event').split(',')); f = f.filter(x => ev.has(x.properties.event)); }
  if (q.get('point')) {
    const [lat, lon] = q.get('point').split(',').map(Number);
    if (!(lat > 25.5 && lat < 36.8 && lon > -107 && lon < -88.7)) return null; // outside what the copy covers
    let zones = [];
    try { const c = JSON.parse(localStorage.getItem('c_https://api.weather.gov/points/' + lat.toFixed(4) + ',' + lon.toFixed(4)));
      const P = c.v.properties; zones = [P.forecastZone, P.county, P.fireWeatherZone].filter(Boolean).map(zid); } catch (e) {}
    f = f.filter(x => inside(lat, lon, x.geometry) || (x.properties.affectedZones || []).some(z => zones.includes(zid(z))));
  }
  return {type: 'FeatureCollection', features: f, mirror: true, updated: m.updated};
}
/* Alert map: every active watch, warning and advisory in the country, drawn by NOAA's map service in the official
   NWS colors (county- and zone-based alerts included, which carry no outline of their own in the alert feed).
   Tap anywhere for what is in effect there. Used by the alerts page and the home page. */
UD.WWA = 'https://mapservices.weather.noaa.gov/eventdriven/rest/services/WWA/watch_warn_adv/MapServer';
UD.wwaColors = () => UD.json(UD.WWA + '/1?f=json', {ttl: 86400}).then(j => {
  const m = {}; ((j.drawingInfo && j.drawingInfo.renderer && j.drawingInfo.renderer.uniqueValueInfos) || (j.drawingInfo.renderer.uniqueValueGroups || []).flatMap(g => g.classes.map(c => ({value: c.label, symbol: c.symbol})))).forEach(u => {
    const c = u.symbol && u.symbol.color; if (c) m[u.value || u.label] = `rgb(${c[0]},${c[1]},${c[2]})`; });
  return m; });
UD.alertMap = (el, l, {zoom = 6, radar = false} = {}) => {
  const Lf = window.L, esc = UD.esc;
  el.innerHTML = `<div class="am"><div class="am-map"></div>
    <div class="am-bar"><div class="am-scope" role="group" aria-label="Map area"><button type="button" data-z="local">My area</button><button type="button" data-z="region">Region</button><button type="button" data-z="us">Whole US</button></div>
    <label class="am-rad"><input type="checkbox"${radar ? ' checked' : ''}> Radar</label></div><div class="am-key" hidden></div><p class="am-tip dim">Tap the map to see what's in effect there.</p></div>`;
  const map = Lf.map(UD.$('.am-map', el), {scrollWheelZoom: false, zoomControl: true, attributionControl: true}).setView([l.lat, l.lon], zoom);
  if (window.ResizeObserver) new ResizeObserver(() => map.invalidateSize({animate: false})).observe(map.getContainer());
  Lf.tileLayer(UD.BASE, {attribution: UD.ATTR + ' · Alerts: NWS', maxZoom: 14}).addTo(map);
  const rad = Lf.tileLayer.wms('https://opengeo.ncep.noaa.gov/geoserver/conus/conus_bref_qcd/ows', {layers: 'conus_bref_qcd', format: 'image/png', transparent: true, version: '1.3.0', opacity: .55, zIndex: 3});
  const wwa = Lf.tileLayer.wms(UD.WWA.replace('/rest/services/', '/services/') + '/WMSServer', {layers: '0', format: 'image/png', transparent: true, version: '1.3.0', opacity: .62, zIndex: 4}).addTo(map);
  Lf.tileLayer(UD.BASE_LABELS, {pane: 'markerPane'}).addTo(map);
  Lf.circleMarker([l.lat, l.lon], {radius: 7, color: '#fff', weight: 2, fillColor: '#3DDCFF', fillOpacity: 1}).addTo(map);
  if (radar) rad.addTo(map);
  UD.$('.am-rad input', el).onchange = e => e.target.checked ? rad.addTo(map) : map.removeLayer(rad);
  const views = {local: () => map.setView([l.lat, l.lon], 8), region: () => map.setView([l.lat, l.lon], 6), us: () => map.setView([38.5, -96.5], innerWidth < 700 ? 3 : 4)};
  UD.$$('.am-scope button', el).forEach(b => b.onclick = () => { views[b.dataset.z](); UD.$$('.am-scope button', el).forEach(x => x.classList.toggle('on', x === b)); });
  UD.$(`.am-scope [data-z="${zoom >= 8 ? 'local' : zoom >= 5 ? 'region' : 'us'}"]`, el).classList.add('on');
  // tap: what is in effect at that spot
  map.on('click', async e => {
    const pop = Lf.popup({maxWidth: 300}).setLatLng(e.latlng).setContent('<span class="dim">Checking…</span>').openOn(map);
    const q = `${UD.WWA}/1/query?geometry=${e.latlng.lng.toFixed(3)},${e.latlng.lat.toFixed(3)}&geometryType=esriGeometryPoint&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=prod_type,ends,expiration,wfo,url&returnGeometry=false&f=json`;
    const [j, col] = await Promise.all([UD.safe(UD.json(q, {ttl: 60})), UD.safe(UD.wwaColors(), {})]);
    const f = j && j.features ? j.features.map(x => x.attributes).filter((a, i, arr) => arr.findIndex(b => b.prod_type === a.prod_type) === i) : null;
    pop.setContent(!f ? 'Alert details are unavailable right now.' : !f.length ? '<b>No alerts here</b>' :
      f.map(a => { const end = a.ends || a.expiration; return `<div class="am-pop"><i style="background:${(col || {})[a.prod_type] || UD.alertColor(a.prod_type)}"></i><b>${esc(a.prod_type)}</b>${end ? `<br><span class="dim">Until ${esc(UD.dayName(end, UD.tz || UD.TZ_HOME, {weekday: 'short', hour: 'numeric', minute: '2-digit'}))}</span>` : ''}</div>`; }).join('')
      + `<a class="am-more" href="severe.html?${UD.locQuery({lat: +e.latlng.lat.toFixed(4), lon: +e.latlng.lng.toFixed(4), name: 'Selected spot', region: ''})}">Full alerts for this spot →</a>`);
  });
  // key: the alert types in view, worst first, refreshed as the map moves (the page's own alerts are always listed)
  let pinned = [], keyT, keyN = 0;
  const rank = e => (/Tornado|Extreme Wind|Hurricane Warning|Storm Surge Warning/.test(e) ? 0 : 10) + (/Warning/.test(e) ? 0 : /Watch/.test(e) ? 3 : /Advisory/.test(e) ? 6 : 8)
    + (/Marine|Small Craft|Gale|Storm Watch|Storm Warning|Freezing Spray|Hazardous Seas|Surf|Rip Current|Beach/.test(e) ? 2 : 0);
  const drawKey = async () => {
    const n = ++keyN, b = map.getBounds(), q = `${UD.WWA}/1/query?geometry=${[b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(v => v.toFixed(2)).join(',')}`
      + '&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=prod_type&returnDistinctValues=true&returnGeometry=false&f=json';
    const [j, col] = await Promise.all([UD.safe(UD.json(q, {ttl: 120})), UD.safe(UD.wwaColors(), {})]);
    if (n !== keyN) return;
    const seen = j && j.features ? j.features.map(f => f.attributes.prod_type) : [];
    const ev = [...new Set([...pinned, ...seen])].sort((x, y) => rank(x) - rank(y) || pinned.includes(y) - pinned.includes(x) || x.localeCompare(y)), k = UD.$('.am-key', el), more = ev.length - 12;
    k.innerHTML = ev.slice(0, 12).map(e => `<span><i style="background:${(col || {})[e] || UD.alertColor(e)}"></i>${esc(e)}</span>`).join('') + (more > 0 ? `<span class="dim">+${more} more · tap the map</span>` : '');
    k.hidden = !ev.length;
  };
  map.on('moveend', () => { clearTimeout(keyT); keyT = setTimeout(drawKey, 400); });
  drawKey();
  return {map, setKey: events => { pinned = [...new Set(events)]; drawKey(); }};
};
/* Storm Prediction Center convective outlooks (NOAA map service). Day 1–3 risk categories, and the Day 1
   tornado / wind / hail odds. UD.spc(loc) says what applies at one place. */
UD.SPC_URL = id => `https://mapservices.weather.noaa.gov/vector/rest/services/outlooks/SPC_wx_outlks/MapServer/${id}/query?where=1%3D1&outFields=dn,label,label2,fill,stroke,valid,expire,issue&returnGeometry=true&geometryPrecision=3&outSR=4326&f=geojson`;
UD.SPC_LAYERS = {cat: [1, 9, 17], torn: 3, hail: 5, wind: 7, cig: [2, 4, 6]};
UD.SPC_CAT = {TSTM: [0, 'Thunderstorms', 'General thunderstorms'], MRGL: [1, 'Marginal', 'Isolated severe storms possible'],
  SLGT: [2, 'Slight', 'Scattered severe storms possible'], ENH: [3, 'Enhanced', 'Numerous severe storms possible'],
  MDT: [4, 'Moderate', 'Widespread severe storms likely'], HIGH: [5, 'High', 'Widespread, intense severe storms expected']};
UD.spcGeo = id => UD.json(UD.SPC_URL(id), {ttl: 900, timeout: 20000});
UD.spcTime = s => s && s.length >= 12 ? new Date(Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8), +s.slice(8, 10), +s.slice(10, 12))) : null;
UD.spc = async l => {
  const at = (j, pick) => { const hit = (j && j.features || []).filter(f => inside(l.lat, l.lon, f.geometry)); return hit.length ? pick(hit) : null; };
  const [d1, d2, d3, torn, hail, wind, ct, ch, cw] = await Promise.all([...UD.SPC_LAYERS.cat, UD.SPC_LAYERS.torn, UD.SPC_LAYERS.hail, UD.SPC_LAYERS.wind, ...UD.SPC_LAYERS.cig].map(id => UD.safe(UD.spcGeo(id))));
  if (!d1 && !d2 && !d3) return null;
  const days = [d1, d2, d3].map((j, i) => {
    const f = j && j.features && j.features[0], p = f ? f.properties : {};
    const top = at(j, h => h.sort((a, b) => b.properties.dn - a.properties.dn)[0]);
    const c = top && UD.SPC_CAT[top.properties.label];
    return {day: i + 1, valid: UD.spcTime(p.valid), expire: UD.spcTime(p.expire), cat: top ? top.properties.label : null,
      level: c ? c[0] : -1, name: c ? c[1] : 'No severe risk', desc: c ? c[2] : 'No thunderstorms or severe weather expected',
      fill: top ? top.properties.fill : null, stroke: top ? top.properties.stroke : null, ok: !!j};
  });
  // probabilities: the highest percentage that covers the place. Conditional-intensity areas (CIG 1–3) mean any
  // storm that does form there could be strong: EF2+ tornadoes, 2"+ hail or 75+ mph wind.
  const prob = j => { if (!j) return null; const h = (j.features || []).filter(f => inside(l.lat, l.lon, f.geometry)); if (!h.length) return 0;
    return Math.round(100 * Math.max(0, ...h.map(f => parseFloat(f.properties.label)).filter(v => !isNaN(v)))); };
  const sig = j => Math.max(0, ...((j && j.features) || []).filter(f => inside(l.lat, l.lon, f.geometry)).map(f => +(/(\d)/.exec(f.properties.label) || [0, 0])[1]));
  return {days, torn: prob(torn), hail: prob(hail), wind: prob(wind), sig: {torn: sig(ct), hail: sig(ch), wind: sig(cw)}};
};
function inside(lat, lon, g) {
  if (!g) return false;
  const polys = g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : [];
  return polys.some(p => { let c = false; const r = p[0];
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) { const [xi, yi] = r[i], [xj, yj] = r[j];
      if ((yi > lat) !== (yj > lat) && lon < (xj - xi) * (lat - yi) / (yj - yi) + xi) c = !c; }
    return c; });
}
function pruneKept() { try { Object.keys(localStorage).filter(k => k.startsWith('c_')).forEach(k => localStorage.removeItem(k)); } catch (e) {} }
UD.safe = async (p, d = null) => { try { return await p; } catch (e) { console.warn(e); return d; } };

/* ---------------------------------------------------------------- location */
/* Updraft's home region: the six Brazoria County towns of the daily graphic */
UD.TOWNS = [['Angleton', 29.1694, -95.4319], ['Lake Jackson', 29.0339, -95.4344], ['Freeport', 28.9541, -95.3597],
  ['West Columbia', 29.1439, -95.6452], ['Alvin', 29.4238, -95.2441], ['Pearland', 29.5636, -95.286]].map(([name, lat, lon]) => ({name, lat, lon, region: 'TX'}));
UD.km = (a, b, c, d) => { const r = Math.PI / 180, x = Math.sin((c - a) * r / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin((d - b) * r / 2) ** 2; return 12742 * Math.asin(Math.sqrt(x)); };
UD.nearHome = l => !!l && UD.km(l.lat, l.lon, UD.HOME.lat, UD.HOME.lon) < 70;
/* The visitor's place: from the link, else the last one they chose. `UD.chosen` is false on a first visit, when
   pages ask for a location instead of assuming one (UD.loc then holds the home region, for code that needs a place). */
UD.chosen = false;
UD.loc = (() => {
  const q = new URLSearchParams(location.search);
  if (q.get('lat') && q.get('lon') && !isNaN(+q.get('lat')) && !isNaN(+q.get('lon'))) {
    const l = {lat: +q.get('lat'), lon: +q.get('lon'), name: q.get('name') || 'This location', region: q.get('region') || ''};
    UD.store.set('loc', l); UD.chosen = true; return l;
  }
  const l = UD.store.get('loc', null);
  if (l && l.lat != null) { UD.chosen = true; return l; }
  return UD.HOME;
})();
UD.isHome = l => Math.abs(l.lat - UD.HOME.lat) < .001 && Math.abs(l.lon - UD.HOME.lon) < .001;
UD.label = l => l.name + (l.region ? ', ' + l.region : '');
UD.locQuery = l => `lat=${l.lat.toFixed(4)}&lon=${l.lon.toFixed(4)}&name=${encodeURIComponent(l.name)}&region=${encodeURIComponent(l.region || '')}`;
UD.go = (l, page) => {
  UD.store.set('loc', l); recent(l);
  let p = page || location.pathname.split('/').pop() || 'index.html';
  if (/\/app\//.test(location.pathname) && (p === 'index.html' || p === 'more.html' || p === '')) p = 'forecast.html';
  location.href = p + '?' + UD.locQuery(l);
};
function recent(l) {
  const r = UD.store.get('recent', []).filter(x => UD.label(x) !== UD.label(l));
  r.unshift(l); UD.store.set('recent', r.slice(0, 6));
}
UD.saved = () => UD.store.get('saved', []);
UD.toggleSave = l => {
  let s = UD.saved(); const i = s.findIndex(x => UD.label(x) === UD.label(l));
  if (i >= 0) s.splice(i, 1); else s.push(l);
  UD.store.set('saved', s.slice(0, 12)); return i < 0;
};
UD.isSaved = l => UD.saved().some(x => UD.label(x) === UD.label(l));
const ST = {Alabama: 'AL', Alaska: 'AK', Arizona: 'AZ', Arkansas: 'AR', California: 'CA', Colorado: 'CO', Connecticut: 'CT', Delaware: 'DE', Florida: 'FL', Georgia: 'GA', Hawaii: 'HI', Idaho: 'ID', Illinois: 'IL', Indiana: 'IN', Iowa: 'IA', Kansas: 'KS', Kentucky: 'KY', Louisiana: 'LA', Maine: 'ME', Maryland: 'MD', Massachusetts: 'MA', Michigan: 'MI', Minnesota: 'MN', Mississippi: 'MS', Missouri: 'MO', Montana: 'MT', Nebraska: 'NE', Nevada: 'NV', 'New Hampshire': 'NH', 'New Jersey': 'NJ', 'New Mexico': 'NM', 'New York': 'NY', 'North Carolina': 'NC', 'North Dakota': 'ND', Ohio: 'OH', Oklahoma: 'OK', Oregon: 'OR', Pennsylvania: 'PA', 'Rhode Island': 'RI', 'South Carolina': 'SC', 'South Dakota': 'SD', Tennessee: 'TN', Texas: 'TX', Utah: 'UT', Vermont: 'VT', Virginia: 'VA', Washington: 'WA', 'West Virginia': 'WV', Wisconsin: 'WI', Wyoming: 'WY', 'District of Columbia': 'DC', 'Puerto Rico': 'PR'};
UD.stateAb = n => ST[n] || (n && n.length === 2 ? n : n || '');

UD.geocode = async q => {
  q = q.trim(); if (!q) return [];
  if (/^\d{5}$/.test(q)) {
    const z = await UD.safe(UD.json('https://api.zippopotam.us/us/' + q, {ttl: 86400}));
    if (z && z.places) return z.places.map(p => ({lat: +p.latitude, lon: +p.longitude, name: p['place name'], region: p['state abbreviation'], sub: 'ZIP ' + q}));
  }
  const parts = q.split(',').map(s => s.trim());
  const j = await UD.json('https://geocoding-api.open-meteo.com/v1/search?count=10&language=en&format=json&name=' + encodeURIComponent(parts[0]), {ttl: 86400});
  let res = (j.results || []).map(r => ({lat: r.latitude, lon: r.longitude, name: r.name,
    region: r.country_code === 'US' ? (ST[r.admin1] || r.admin1 || '') : (r.country || ''),
    sub: [r.admin2, r.admin1, r.country].filter(Boolean).join(' · '), us: r.country_code === 'US', pop: r.population || 0}));
  if (parts[1]) { const f = parts[1].toLowerCase(); const m = res.filter(r => (r.region + ' ' + r.sub).toLowerCase().includes(f)); if (m.length) res = m; }
  res.sort((a, b) => (b.us - a.us) || (b.pop - a.pop));
  return res.slice(0, 8);
};

/* ---------------------------------------------------------------- header + footer */
UD.TABS = [
  ['index.html', 'Today', '<path d="M8 13a4 4 0 1 1 6.9-2.8"/><path d="M9 20h8a3.5 3.5 0 0 0 .6-7 5 5 0 0 0-9.6 1.4A2.8 2.8 0 0 0 9 20z"/><path d="M8 3v1.5M3 8h1.5M4.5 4.5l1 1"/>'],
  ['radar.html', 'Radar', '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12 18.4 5.6"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/>'],
  ['severe.html', 'Alerts', '<path d="M12 3 2 20h20L12 3z"/><path d="M12 10v4.5"/><path d="M12 17.4v.2"/>'],
  ['index.html#fishing', 'Fishing', '<path d="M3 12c4-5 11-6.5 16-3l3-2.5-1 5.5 1 5.5-3-2.5c-5 3.5-12 2-16-3z"/><circle cx="8" cy="11" r=".9" fill="currentColor"/>'],
  ['more.html', 'More', '<circle cx="5" cy="12" r="1.6" fill="currentColor"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/><circle cx="19" cy="12" r="1.6" fill="currentColor"/>'],
];
UD.APP = /\/app\//.test(location.pathname);
UD.tabbar = active => `<nav class="tabbar" aria-label="App sections">${UD.TABS.map(([h, t, ic]) => `<a href="${h}"${h === active ? ' class="on" aria-current="page"' : ''}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ic}</svg><span>${t}</span></a>`).join('')}</nav>`;
const TAB_OF = {'radar.html': 'radar.html', 'severe.html': 'severe.html', 'forecast.html': 'index.html', 'fishing.html': 'index.html#fishing'};
function appChrome(active) {
  document.body.classList.add('app');
  const page = location.pathname.split('/').pop() || 'index.html';
  const TITLES = {'radar.html': 'Radar & storms', 'severe.html': 'Alerts', 'hurricane.html': 'Hurricanes', 'fishing.html': 'Fishing & marine', 'discussion.html': 'Forecast discussion',
    'climate.html': 'Climate & records', 'report.html': 'Report card', 'more.html': 'More', 'advertise.html': 'Advertise', 'forecast.html': 'Forecast', 'rain.html': 'Rainfall', 'status.html': 'System status'};
  const back = ['hurricane.html', 'discussion.html', 'climate.html', 'report.html', 'advertise.html', 'rain.html', 'status.html'].includes(page);
  const top = document.createElement('header'); top.className = 'top apptop';
  top.innerHTML = `<div class="wrap">${back ? `<a class="aback" href="more.html" aria-label="Back"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg></a>` : `<a class="brand" href="index.html" aria-label="Updraft home">${UD.LOGO}</a>`}
    <b class="atitle">${UD.esc(TITLES[page] || 'Updraft')}</b>
    <button class="aseek" aria-label="Search a location" aria-expanded="false"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg></button>
    <div class="search" role="search" hidden><label><span class="sr">Search a location</span><input id="q" type="search" autocomplete="off" placeholder="City, ZIP or place" aria-controls="qres"></label><div class="results" id="qres" hidden></div></div></div>`;
  document.body.prepend(top);
  const sb = UD.$('.aseek', top), box = UD.$('.search', top);
  sb.onclick = () => { box.hidden = !box.hidden; sb.setAttribute('aria-expanded', !box.hidden); if (!box.hidden) UD.$('#q', top).focus(); };
  searchBox(UD.$('#q', top), UD.$('#qres', top));
  if (new URLSearchParams(location.search).has('search')) { box.hidden = false; sb.setAttribute('aria-expanded', true); setTimeout(() => UD.$('#q', top).focus(), 50); }
  document.body.insertAdjacentHTML('beforeend', UD.tabbar(TAB_OF[page] || 'more.html'));
  // count of active alerts on the Alerts tab, same as the Today screen shows
  UD.safe(UD.alerts(UD.loc)).then(a => { const t = UD.$('.tabbar a[href="severe.html"]'); if (!t || !a || !a.length) return;
    t.insertAdjacentHTML('beforeend', `<span class="badge">${a.length}</span>`); t.style.color = 'var(--orange)'; });
  // the app's home screen is its own page; a forecast for a searched or tapped place opens forecast.html
  document.addEventListener('click', e => {
    const a = e.target.closest('a[href]'); if (!a) return;
    const u = new URL(a.href, location.href);
    if (u.origin === location.origin && /\/app\/(index\.html)?$/.test(u.pathname) && u.search.includes('lat=')) { e.preventDefault(); location.href = 'forecast.html' + u.search; }
  });
}
/* Ask Updraft button: the assistant itself (assets/chat.js) loads only when someone opens it */
UD.askButton = () => {
  if (document.querySelector('.ask-btn')) return;
  const b = document.createElement('button'); b.className = 'ask-btn'; b.type = 'button'; b.setAttribute('aria-label', 'Ask Updraft about the weather');
  b.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z"/></svg><span>Ask</span>';
  b.onclick = () => UD.openChat();
  document.body.append(b);
  if (/[?&]ask\b/.test(location.search)) setTimeout(UD.openChat, 300);
};
let chatLoading = null;
UD.openChat = () => {
  if (UD.chat) return UD.chat.open();
  chatLoading = chatLoading || new Promise((res, rej) => { const e = document.createElement('script'); e.src = 'assets/chat.js?v=' + (UD.VER || '1'); e.onload = res; e.onerror = rej; document.head.append(e); });
  chatLoading.then(() => UD.chat && UD.chat.open()).catch(() => { chatLoading = null; alert('Ask Updraft could not load. Check your connection and try again.'); });
};
UD.VER = ((document.querySelector('script[src*="assets/ud.js"]') || {}).src || '').split('v=')[1] || '';
UD.chrome = (active) => {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', UD.askButton); else UD.askButton();
  const main = document.querySelector('main');
  if (main && !main.id) main.id = 'main';
  if (main) document.body.insertAdjacentHTML('afterbegin', '<a class="skip" href="#main">Skip to content</a>');
  if (UD.APP) { appChrome(active); return; }
  const top = document.createElement('header'); top.className = 'top';
  top.innerHTML = `<div class="wrap">
    <a class="brand" href="index.html">${UD.LOGO}<span>Updraft</span></a>
    <button class="menu-btn" aria-label="Menu" aria-expanded="false"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg></button>
    <nav class="nav" aria-label="Sections">${PAGES.map(([h, t]) => `<a href="${h}"${h === active ? ' class="on" aria-current="page"' : ''}>${UD.esc(t)}</a>`).join('')}
      <details class="more"><summary${MORE.some(m => m[0] === active) ? ' class="on"' : ''}>More</summary><div class="more-m">${MORE.map(([h, t]) => `<a href="${h}"${h === active ? ' class="on" aria-current="page"' : ''}>${UD.esc(t)}</a>`).join('')}</div></details></nav>
    <div class="search" role="search">
      <label><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="rgba(255,255,255,.7)" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg>
      <span class="sr">Search a location</span><input id="q" type="search" autocomplete="off" placeholder="Search city, ZIP or place" aria-controls="qres"></label>
      <div class="results" id="qres" hidden></div>
    </div>
    <a class="btn app" href="../app/">Get the app</a></div>`;
  document.body.prepend(top);
  const dm = UD.$('details.more', top);
  const wide = matchMedia('(min-width:901px)');
  document.addEventListener('click', e => { if (wide.matches && dm.open && !dm.contains(e.target)) dm.open = false; });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && dm.open) { dm.open = false; UD.$('summary', dm).focus(); } });
  const mb = UD.$('.menu-btn', top);
  mb.onclick = () => { const o = top.classList.toggle('open'); mb.setAttribute('aria-expanded', o); dm.open = o; };
  searchBox(UD.$('#q', top), UD.$('#qres', top));

  const f = document.createElement('footer');
  f.innerHTML = `<div class="wrap"><span style="display:flex;align-items:center;gap:8px;color:#fff;font-weight:800">${UD.LOGO.replace('<svg', '<svg width="22" height="22"')} Updraft</span>
    <a href="index.html">Forecast</a><a href="radar.html">Radar</a><a href="../app/">iPhone app</a>
    <a href="https://www.facebook.com/UpDraftWeather1">Facebook</a><a href="status.html">System status</a><a href="../privacy.html">Privacy</a>
    <span style="margin-left:auto">Data: National Weather Service, NOAA, NHC, USGS, Iowa Environmental Mesonet, Open-Meteo. Not an official warning source — always follow the NWS and local officials.</span></div>`;
  document.body.append(f);
};

function searchBox(inp, box) {
  let t, items = [], act = -1;
  const show = html => { box.innerHTML = html; box.hidden = !html; };
  const pick = l => UD.go(l);
  const render = (list, head) => {
    items = list; act = -1;
    show((head ? `<div class="hd">${head}</div>` : '') + list.map((l, i) => `<button data-i="${i}" type="button"><span>📍</span><span>${UD.esc(UD.label(l))}<small>${UD.esc(l.sub || '')}</small></span></button>`).join('')
      + (head === 'Saved & recent' || !list.length ? `<button data-gps type="button"><span>🎯</span><span>Use my current location</span></button>` : ''));
  };
  const idle = () => {
    const s = UD.saved(), r = UD.store.get('recent', []);
    const seen = new Set(); const list = [...s.map(x => ({...x, sub: '★ Saved'})), ...r].filter(x => { const k = UD.label(x); if (seen.has(k)) return false; seen.add(k); return true; });
    render(list.slice(0, 7), 'Saved & recent');
  };
  inp.addEventListener('focus', () => { if (!inp.value) idle(); });
  inp.addEventListener('input', () => {
    clearTimeout(t); const q = inp.value;
    if (q.trim().length < 2) { idle(); return; }
    t = setTimeout(async () => {
      try { const r = await UD.geocode(q); if (inp.value !== q) return; r.length ? render(r) : show('<div class="hd">No places found</div>'); }
      catch (e) { show('<div class="hd">Search is unavailable right now</div>'); }
    }, 220);
  });
  inp.addEventListener('keydown', e => {
    const b = UD.$$('button[data-i]', box);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); act = (act + (e.key === 'ArrowDown' ? 1 : -1) + b.length) % b.length; b.forEach((x, i) => x.classList.toggle('act', i === act)); }
    else if (e.key === 'Enter') { e.preventDefault(); const i = act >= 0 ? act : 0; if (items[i]) pick(items[i]); }
    else if (e.key === 'Escape') { show(''); inp.blur(); }
  });
  box.addEventListener('mousedown', e => e.preventDefault());
  box.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.gps != null) return UD.useGPS(b);
    pick(items[+b.dataset.i]);
  });
  inp.addEventListener('blur', () => setTimeout(() => show(''), 150));
}

/* Place name for a spot: BigDataCloud's free browser lookup (works everywhere), the Weather Service as backup */
UD.placeName = async (lat, lon) => {
  const b = await UD.safe(UD.json(`https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=${lat.toFixed(4)}&longitude=${lon.toFixed(4)}&localityLanguage=en`, {ttl: 86400, timeout: 8000}));
  if (b && (b.city || b.locality)) {
    const us = b.countryCode === 'US', st = (b.principalSubdivisionCode || '').replace(/^US-/, '');
    return {name: b.city || b.locality, region: us ? st : (b.principalSubdivision || b.countryName || '')};
  }
  const pt = await UD.safe(UD.point({lat, lon})), rl = pt && pt.relativeLocation && pt.relativeLocation.properties;
  return rl ? {name: rl.city, region: rl.state} : {name: 'My location', region: ''};
};
UD.useGPS = (btn, page) => {
  const say = t => { if (btn) btn.textContent = t; };
  if (!navigator.geolocation) { say('Location isn\'t available in this browser'); return; }
  say('Finding you…');
  navigator.geolocation.getCurrentPosition(async p => {
    const lat = +p.coords.latitude.toFixed(4), lon = +p.coords.longitude.toFixed(4);
    UD.go({lat, lon, ...(await UD.placeName(lat, lon))}, page);
  }, e => say(e.code === 1 ? 'Location permission was declined. Search for your town instead.' : 'Couldn\'t find you. Search for your town instead.'), {timeout: 12000, maximumAge: 600000});
};
/* "Where are you?" card: shown on a first visit instead of assuming a place */
UD.picker = (el, {title = 'Where are you?', text = 'Updraft works anywhere in the country. Share your location or search for a city, town or ZIP code.', page} = {}) => {
  el.innerHTML = `<div class="picker"><div><h2>${UD.esc(title)}</h2><p class="muted">${UD.esc(text)}</p></div>
    <div class="pk-acts"><button type="button" class="btn" id="pk-gps">Use my location</button>
    <div class="search pk-s" role="search"><label><span class="sr">Search a location</span><input id="pk-q" type="search" autocomplete="off" placeholder="City, ZIP or place" aria-controls="pk-res"></label><div class="results" id="pk-res" hidden></div></div></div>
    <p class="dim pk-home">Or start with Updraft's home region: <a href="index.html?${UD.locQuery(UD.HOME)}">Angleton, TX</a></p></div>`;
  UD.$('#pk-gps', el).onclick = e => UD.useGPS(e.currentTarget, page);
  searchBox(UD.$('#pk-q', el), UD.$('#pk-res', el));
};

/* ---------------------------------------------------------------- NWS + Open-Meteo */
UD.point = l => UD.json(`https://api.weather.gov/points/${(+l.lat).toFixed(4)},${(+l.lon).toFixed(4)}`, {ttl: 86400, headers: UD.UA}).then(j => j.properties);

UD.om = l => UD.json('https://api.open-meteo.com/v1/forecast?latitude=' + l.lat + '&longitude=' + l.lon +
  '&current=temperature_2m,apparent_temperature,relative_humidity_2m,dew_point_2m,weather_code,is_day,wind_speed_10m,wind_direction_10m,wind_gusts_10m,pressure_msl,visibility' +
  '&hourly=temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,is_day,wind_speed_10m,wind_direction_10m,wind_gusts_10m' +
  '&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset,uv_index_max,wind_speed_10m_max,wind_direction_10m_dominant' +
  '&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch&timezone=auto&forecast_days=8', {ttl: 600});

const WMO = {0: 'Clear', 1: 'Mostly clear', 2: 'Partly cloudy', 3: 'Cloudy', 45: 'Fog', 48: 'Freezing fog', 51: 'Light drizzle', 53: 'Drizzle', 55: 'Heavy drizzle',
  56: 'Freezing drizzle', 57: 'Freezing drizzle', 61: 'Light rain', 63: 'Rain', 65: 'Heavy rain', 66: 'Freezing rain', 67: 'Freezing rain', 71: 'Light snow', 73: 'Snow', 75: 'Heavy snow',
  77: 'Snow grains', 80: 'Showers', 81: 'Showers', 82: 'Heavy showers', 85: 'Snow showers', 86: 'Snow showers', 95: 'Thunderstorms', 96: 'Storms with hail', 99: 'Storms with hail'};
UD.wmoText = (c, day = true) => (!day && c <= 1) ? (c ? 'Mostly clear' : 'Clear') : (WMO[c] || '—');
UD.wmoIcon = (c, day = true) => c >= 95 ? 'storm' : c >= 71 && c <= 77 || c === 85 || c === 86 ? 'snow' : c >= 51 ? 'rain' : c >= 45 ? 'fog' : c === 3 ? 'cloud' : c === 2 || c === 1 ? (day ? 'pcloud' : 'pcloudn') : (day ? 'sun' : 'moon');
UD.textIcon = (t, day = true) => {
  t = (t || '').toLowerCase();
  if (/thunder|t-storm|tstm/.test(t)) return 'storm';
  if (/snow|sleet|flurr|wintry|ice/.test(t)) return 'snow';
  if (/rain|shower|drizzle/.test(t)) return 'rain';
  if (/fog|haze|mist|smoke/.test(t)) return 'fog';
  if (/partly|mostly sunny|mostly clear|few clouds|scattered clouds/.test(t)) return day ? 'pcloud' : 'pcloudn';
  if (/cloud|overcast/.test(t)) return 'cloud';
  if (/wind|breezy|blustery/.test(t)) return 'wind';
  return day ? 'sun' : 'moon';
};
const SUN = '<circle cx="32" cy="32" r="12" fill="#FFC94D"/><g stroke="#FFC94D" stroke-width="3.5" stroke-linecap="round"><path d="M32 6v7M32 51v7M6 32h7M51 32h7M13.6 13.6l5 5M45.4 45.4l5 5M13.6 50.4l5-5M45.4 18.6l5-5"/></g>';
const CLOUD = (y = 0, c = '#DCE7F7') => `<path transform="translate(0 ${y})" d="M20 48h26a10 10 0 0 0 0-20 14 14 0 0 0-27-3A11.5 11.5 0 0 0 20 48z" fill="${c}"/>`;
const MOON = '<path d="M40 10a20 20 0 1 0 14 30A17 17 0 0 1 40 10z" fill="#C9D6FF"/>';
const ICONS = {
  sun: SUN, moon: MOON,
  pcloud: '<g transform="translate(-6 -8) scale(.8)">' + SUN + '</g>' + CLOUD(4),
  pcloudn: '<g transform="translate(-4 -6) scale(.75)">' + MOON + '</g>' + CLOUD(4),
  cloud: '<path d="M14 36h20a8 8 0 0 0 0-16 11 11 0 0 0-21-2A9 9 0 0 0 14 36z" fill="#8FA3C7"/>' + CLOUD(4),
  rain: CLOUD(-6, '#B8C6E0') + '<g stroke="#3DDCFF" stroke-width="3.5" stroke-linecap="round"><path d="M24 48l-3 8M34 48l-3 8M44 48l-3 8"/></g>',
  storm: CLOUD(-6, '#9AA9C7') + '<path d="M33 40l-8 12h7l-4 10 11-14h-7l4-8z" fill="#FFC94D"/>',
  snow: CLOUD(-6, '#DCE7F7') + '<g fill="#fff"><circle cx="24" cy="52" r="2.6"/><circle cx="34" cy="56" r="2.6"/><circle cx="44" cy="52" r="2.6"/></g>',
  fog: CLOUD(-8, '#B8C6E0') + '<g stroke="#B8C6E0" stroke-width="3.5" stroke-linecap="round"><path d="M12 48h40M18 56h30"/></g>',
  wind: '<g fill="none" stroke="#DCE7F7" stroke-width="4" stroke-linecap="round"><path d="M8 26h30a7 7 0 1 0-7-7M8 36h40a7 7 0 1 1-7 7M8 46h22"/></g>',
};
UD.icon = k => `<svg viewBox="0 0 64 64" aria-hidden="true">${ICONS[k] || ICONS.cloud}</svg>`;

const mph = (v, unit) => v == null ? null : unit && unit.includes('km_h') ? v / 1.609 : unit && unit.includes('m_s') ? v * 2.237 : v;
const cToF = (v, unit) => v == null ? null : unit && unit.includes('degC') ? v * 9 / 5 + 32 : v;

/* One forecast model for any location: NWS text forecast in the US, Open-Meteo everywhere as backup and for "current". */
UD.confidence = async l => {
  const j = await UD.json(`https://ensemble-api.open-meteo.com/v1/ensemble?latitude=${l.lat.toFixed(2)}&longitude=${l.lon.toFixed(2)}&hourly=temperature_2m,precipitation&models=gfs025&temperature_unit=fahrenheit&precipitation_unit=inch&timezone=auto&forecast_days=8`, {ttl: 3600, keep: true, timeout: 20000});
  const H = j.hourly, keys = Object.keys(H), tk = keys.filter(k => /^temperature_2m(_member\d+)?$/.test(k)), pk = keys.filter(k => /^precipitation(_member\d+)?$/.test(k));
  const days = {};
  H.time.forEach((t, i) => { const d = t.slice(0, 10); (days[d] = days[d] || []).push(i); });
  const out = {};
  for (const [d, ix] of Object.entries(days)) {
    if (ix.length < 20) continue;
    const highs = tk.map(k => Math.max(...ix.map(i => H[k][i]).filter(v => v != null))).filter(isFinite);
    const rains = pk.map(k => ix.reduce((s, i) => s + (H[k][i] || 0), 0));
    if (highs.length < 5) continue;
    const m = highs.reduce((a, b) => a + b, 0) / highs.length, sd = Math.sqrt(highs.reduce((a, b) => a + (b - m) ** 2, 0) / highs.length);
    const wet = rains.filter(r => r >= .05).length / rains.length;
    const split = Math.min(wet, 1 - wet);            // 0 = all runs agree, .5 = a coin flip
    const level = sd <= 2.5 && split <= .2 ? 'high' : sd >= 5 || split >= .35 ? 'low' : 'medium';
    out[d] = {level, sd, wet, runs: highs.length, why: `${highs.length} model runs: highs within ±${Math.max(1, Math.round(sd * 1.5))}°, ${Math.round(wet * 100)}% show rain`};
  }
  return out;
};
UD.forecast = async (l) => {
  const [pt, om] = await Promise.all([UD.safe(UD.point(l)), UD.safe(UD.om(l))]);
  const tz = (pt && pt.timeZone) || (om && om.timezone) || UD.TZ_HOME;
  UD.tz = tz;
  const out = {loc: l, tz, point: pt, om, office: pt && pt.gridId, county: null, current: null, hourly: [], daily: [], source: pt ? 'National Weather Service' : 'Open-Meteo'};
  const jobs = [];
  if (pt) {
    jobs.push(UD.safe(UD.json(pt.forecast, {ttl: 900, headers: UD.UA})).then(j => { if (j) out.nwsDaily = j.properties.periods; }));
    jobs.push(UD.safe(UD.json(pt.forecastHourly, {ttl: 900, headers: UD.UA})).then(j => { if (j) out.nwsHourly = j.properties.periods; }));
    // the Weather Service's own rain amounts (6-hour blocks), so totals match the forecast text
    jobs.push(UD.safe(UD.json(pt.forecastGridData, {ttl: 1800, headers: UD.UA, timeout: 20000})).then(j => {
      const v = j && j.properties && j.properties.quantitativePrecipitation; if (!v || !v.values) return;
      out.qpfBlocks = v.values.map(x => { const [t, d] = x.validTime.split('/'), h = +(/(\d+)H/.exec(d) || [0, 0])[1] + 24 * +(/(\d+)D/.exec(d) || [0, 0])[1];
        return {s: Date.parse(t), h: h || 1, in: (x.value || 0) / 25.4}; }); }));
    jobs.push(UD.safe(UD.json(pt.observationStations + '?limit=3', {ttl: 86400, headers: UD.UA})).then(async j => {
      const sts = (j && j.features || []).slice(0, 2);
      const obs = await Promise.all(sts.map(st => UD.safe(UD.json(st.id + '/observations/latest', {ttl: 300, headers: UD.UA}))));
      for (const [n, st] of sts.entries()) {
        const o = obs[n];
        const p = o && o.properties;
        if (p && p.temperature && p.temperature.value != null && Date.now() - new Date(p.timestamp) < 2 * 3600e3) {
          out.obs = {...p, stationName: st.properties.name, stationId: st.properties.stationIdentifier}; break;
        }
      }
    }));
    if (pt.county) jobs.push(UD.safe(UD.json(pt.county, {ttl: 86400, headers: UD.UA})).then(j => { if (j) out.county = j.properties.name + ' County'; }));
  }
  await Promise.all(jobs);

  /* current */
  const c = om && om.current, o = out.obs;
  if (o) {
    const tu = o.temperature.unitCode;
    out.current = {
      temp: cToF(o.temperature.value, tu), feels: cToF((o.heatIndex && o.heatIndex.value) ?? (o.windChill && o.windChill.value) ?? o.temperature.value, tu),
      cond: o.textDescription || (c && UD.wmoText(c.weather_code, c.is_day)),
      humidity: o.relativeHumidity && o.relativeHumidity.value, dew: cToF(o.dewpoint && o.dewpoint.value, o.dewpoint && o.dewpoint.unitCode),
      wind: mph(o.windSpeed && o.windSpeed.value, o.windSpeed && o.windSpeed.unitCode), dir: o.windDirection && o.windDirection.value,
      gust: mph(o.windGust && o.windGust.value, o.windGust && o.windGust.unitCode),
      pressure: o.barometricPressure && o.barometricPressure.value ? o.barometricPressure.value / 3386.39 : (c ? c.pressure_msl / 33.8639 : null),
      vis: o.visibility && o.visibility.value != null ? o.visibility.value / 1609 : null,
      time: o.timestamp, where: `${o.stationName}`, isDay: c ? !!c.is_day : true,
    };
    if (!out.current.cond && c) out.current.cond = UD.wmoText(c.weather_code, c.is_day);
    if (out.current.wind == null && c) out.current.wind = c.wind_speed_10m;
    out.current.icon = o.textDescription ? UD.textIcon(o.textDescription, out.current.isDay) : UD.wmoIcon(c ? c.weather_code : 3, out.current.isDay);
  } else if (c) {
    out.current = {temp: c.temperature_2m, feels: c.apparent_temperature, cond: UD.wmoText(c.weather_code, c.is_day), humidity: c.relative_humidity_2m,
      dew: c.dew_point_2m, wind: c.wind_speed_10m, dir: c.wind_direction_10m, gust: c.wind_gusts_10m, pressure: c.pressure_msl / 33.8639,
      vis: c.visibility != null ? c.visibility / 1609 : null, time: c.time ? new Date().toISOString() : null, where: 'model analysis', isDay: !!c.is_day,
      icon: UD.wmoIcon(c.weather_code, c.is_day)};
  }

  /* hourly (next 24) */
  if (out.nwsHourly) {
    out.hourly = out.nwsHourly.slice(0, 24).map(h => ({t: h.startTime, temp: h.temperature, pop: h.probabilityOfPrecipitation ? h.probabilityOfPrecipitation.value : null,
      cond: h.shortForecast, icon: UD.textIcon(h.shortForecast, h.isDaytime), wind: h.windSpeed, dir: h.windDirection}));
  } else if (om) {
    const H = om.hourly, now = Date.now(); let k = H.time.findIndex(t => new Date(t + 'Z').getTime() - om.utc_offset_seconds * 1000 >= now - 3600e3);
    if (k < 0) k = 0;
    for (let i = k; i < k + 24 && i < H.time.length; i++) {
      const t = new Date(new Date(H.time[i] + 'Z').getTime() - om.utc_offset_seconds * 1000).toISOString();
      out.hourly.push({t, temp: H.temperature_2m[i], pop: H.precipitation_probability[i], cond: UD.wmoText(H.weather_code[i], H.is_day[i]),
        icon: UD.wmoIcon(H.weather_code[i], H.is_day[i]), wind: Math.round(H.wind_speed_10m[i]) + ' mph', dir: UD.compass(H.wind_direction_10m[i])});
    }
  }

  /* rain amount for any span: NWS amounts when we have them, otherwise Open-Meteo */
  const qpfBetween = (a, b) => {
    if (out.qpfBlocks) return out.qpfBlocks.reduce((s, q) => { const e = q.s + q.h * 3600e3, o = Math.max(0, Math.min(b, e) - Math.max(a, q.s)); return s + q.in * o / (q.h * 3600e3); }, 0);
    if (!om) return null;
    const H = om.hourly; let s = 0;
    H.time.forEach((t, i) => { const ts = new Date(t + 'Z').getTime() - om.utc_offset_seconds * 1000; if (ts >= a && ts < b) s += H.precipitation[i] || 0; });
    return s;
  };
  out.qpfBetween = qpfBetween;
  /* extras from Open-Meteo, matched by hour: rain amount, feels-like, gusts */
  if (om && out.hourly.length) {
    const H = om.hourly, at = new Map();
    H.time.forEach((t, i) => at.set(Math.floor((new Date(t + 'Z').getTime() - om.utc_offset_seconds * 1000) / 3600e3), i));
    for (const h of out.hourly) { const i = at.get(Math.floor(Date.parse(h.t) / 3600e3)); if (i == null) continue;
      h.feels = H.apparent_temperature[i]; h.gust = H.wind_gusts_10m[i];
      if (h.pop == null) h.pop = H.precipitation_probability[i]; }
  }

  /* daily (7) */
  if (out.nwsDaily && out.nwsDaily.length) {
    const P = out.nwsDaily; let i = 0;
    if (!P[0].isDaytime) { // tonight first
      out.daily.push({date: P[0].startTime, name: P[0].name, hi: null, lo: P[0].temperature, pop: P[0].probabilityOfPrecipitation && P[0].probabilityOfPrecipitation.value,
        cond: P[0].shortForecast, icon: UD.textIcon(P[0].shortForecast, false), detail: P[0].detailedForecast, night: P[0].detailedForecast, wind: P[0].windSpeed + ' ' + P[0].windDirection});
      i = 1;
    }
    for (; i < P.length && out.daily.length < 7; i += 2) {
      const d = P[i], n = P[i + 1];
      const pops = [d, n].filter(Boolean).map(x => x.probabilityOfPrecipitation && x.probabilityOfPrecipitation.value || 0);
      out.daily.push({date: d.startTime, name: d.name, hi: d.temperature, lo: n ? n.temperature : null, pop: Math.max(...pops),
        cond: d.shortForecast, icon: UD.textIcon(d.shortForecast, true), detail: d.detailedForecast, night: n && n.detailedForecast, nightName: n && n.name,
        wind: d.windSpeed + ' ' + d.windDirection});
    }
  } else if (om) {
    const D = om.daily;
    for (let i = 0; i < 7; i++) out.daily.push({date: D.time[i] + 'T12:00:00', name: i ? UD.dayName(D.time[i] + 'T12:00:00Z', 'UTC', {weekday: 'long'}) : 'Today',
      hi: D.temperature_2m_max[i], lo: D.temperature_2m_min[i], pop: D.precipitation_probability_max[i], cond: UD.wmoText(D.weather_code[i]), icon: UD.wmoIcon(D.weather_code[i]),
      wind: `${UD.compass(D.wind_direction_10m_dominant[i])} up to ${Math.round(D.wind_speed_10m_max[i])} mph`,
      detail: `${UD.wmoText(D.weather_code[i])}. High ${Math.round(D.temperature_2m_max[i])}°, low ${Math.round(D.temperature_2m_min[i])}°. Wind ${UD.compass(D.wind_direction_10m_dominant[i])} up to ${Math.round(D.wind_speed_10m_max[i])} mph. Rain chance ${D.precipitation_probability_max[i] ?? 0}%.`});
  }
  if (out.hourly[0] && out.current && out.current.temp != null) { out.hourly[0].temp = out.current.temp; out.hourly[0].icon = out.current.icon; }
  out.hourly.forEach(h => { const t = Date.parse(h.t); h.qpf = qpfBetween(t, t + 3600e3); });
  out.daily.forEach(d => { const t = Date.parse(d.date); d.qpf = qpfBetween(t, t + (d.hi == null ? 12 : 24) * 3600e3);
    if (om) { const i = om.daily.time.indexOf(String(d.date).slice(0, 10)); if (i >= 0) d.uv = om.daily.uv_index_max[i]; } });
  out.updated = Date.now();
  if (om) { out.sunrise = om.daily.sunrise[0]; out.sunset = om.daily.sunset[0]; out.uv = om.daily.uv_index_max[0]; out.utcOffset = om.utc_offset_seconds; }
  return out;
};
/* Open-Meteo gives local wall-clock strings; turn one into a real instant. */
UD.omTime = (s, off) => new Date(new Date(s + 'Z').getTime() - off * 1000);
// the biggest single waves to expect over a few hours from a seas forecast ('2–4 ft', '~2 ft', '5–7 ft (to 9)', '3.7 ft').
// Forecast seas are the significant wave height (average of the highest third); the largest wave in a few hours is ~1.9x that.
UD.bigWave = seas => {
  if (!seas || seas === '—') return null;
  if (/1 (ft|foot) or less|less than 1 (ft|foot)/i.test(seas)) return 2;
  const s = String(seas).replace(/(at times|occasionally) to \d+ (ft|feet)|\(to \d+\)/gi, '');
  const hs = [...[...s.matchAll(/(\d+(?:\.\d+)?)\s*[–-]\s*(\d+(?:\.\d+)?)/g)].map(m => +m[2]), ...[...s.matchAll(/(\d+(?:\.\d+)?)(?=\s*(?:ft|feet|foot)\b)/g)].map(m => +m[1])];
  return hs.length ? Math.max(2, Math.round(1.9 * Math.max(...hs))) : null;
};
UD.WAVE_NOTE = 'Seas are the forecast "significant wave height": the average of the bigger third of the waves. The biggest single waves over a few hours run about twice that.';
// a wall-clock time at a place ('2026-12-30 14:39' or '2026-12-30T14:39' in tz) -> the real moment, right across DST changes
UD.zoned = (s, tz) => {
  const g = Date.parse(String(s).replace(' ', 'T').slice(0, 16) + ':00Z');
  const off = t => { const p = {}; new Intl.DateTimeFormat('en-US', {timeZone: tz || undefined, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'})
    .formatToParts(new Date(t)).forEach(x => p[x.type] = x.value); return Date.UTC(+p.year, p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - t; };
  let t = g - off(g); t = g - off(t); return new Date(t);
};

/* ---------------------------------------------------------------- alerts */
UD.ALERT_COLORS = [
  [/tornado warning/i, '#F43F5E'], [/tornado watch/i, '#FB7185'], [/severe thunderstorm warning/i, '#FF8A3D'], [/severe thunderstorm watch/i, '#FDBA74'],
  [/flash flood warning/i, '#22C55E'], [/flood warning/i, '#4ADE80'], [/flood watch|flood advisory/i, '#86EFAC'], [/hurricane warning/i, '#E11D48'],
  [/hurricane watch|storm surge/i, '#F472B6'], [/tropical storm warning/i, '#A855F7'], [/tropical storm watch/i, '#C084FC'], [/heat/i, '#F97316'],
  [/freeze|frost|cold|wind chill|winter|ice/i, '#60A5FA'], [/wind/i, '#FACC15'], [/rip current|beach|coastal|marine|small craft|gale/i, '#38BDF8'],
  [/fog/i, '#94A3B8'], [/special weather|statement/i, '#3DDCFF']];
UD.alertColor = ev => (UD.ALERT_COLORS.find(([r]) => r.test(ev)) || [0, '#FFC94D'])[1];
UD.alertLevel = ev => /warning|emergency/i.test(ev) ? (/tornado|extreme|hurricane|flash flood|emergency/i.test(ev) ? 'danger' : 'warn') : 'warn';
UD.alerts = async l => {
  const j = await UD.json(`https://api.weather.gov/alerts/active?point=${(+l.lat).toFixed(4)},${(+l.lon).toFixed(4)}`, {ttl: 120, headers: UD.UA});
  const order = {Extreme: 0, Severe: 1, Moderate: 2, Minor: 3, Unknown: 4};
  return (j.features || []).map(f => f.properties).filter(p => p.status === 'Actual')
    .sort((a, b) => (order[a.severity] ?? 5) - (order[b.severity] ?? 5));
};
UD.strip = async (l, el) => {
  el.innerHTML = `<div class="wrap"><span class="st"><span class="dot"></span>Checking alerts for ${UD.esc(UD.label(l))}…</span></div>`;
  const a = await UD.safe(UD.alerts(l));
  const when = UD.time(Date.now(), undefined);
  if (a == null) { el.querySelector('.st').innerHTML = '<span class="dot"></span>Alerts are unavailable right now'; return a; }
  if (!a.length) {
    el.className = 'strip';
    el.innerHTML = `<div class="wrap"><span class="st"><span class="dot"></span>No active alerts for ${UD.esc(UD.label(l))}</span><span class="muted">Checked ${when}</span><a class="more" href="severe.html">Severe weather hub →</a></div>`;
  } else {
    const lvl = a.some(x => UD.alertLevel(x.event) === 'danger') ? 'danger' : 'warn';
    el.className = 'strip ' + lvl;
    el.innerHTML = `<div class="wrap"><span class="st"><span class="dot"></span>${UD.esc(a[0].event)}${a.length > 1 ? ` + ${a.length - 1} more` : ''}</span><span class="muted">until ${UD.esc(UD.dayName(a[0].ends || a[0].expires, undefined, {weekday: 'short', hour: 'numeric', minute: '2-digit'}))}</span><a class="more" href="severe.html">See ${a.length > 1 ? 'all alerts' : 'details'} →</a></div>`;
  }
  return a;
};

/* ---------------------------------------------------------------- maps */
UD.BASE = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}';
UD.BASE_LABELS = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}';
UD.ATTR = 'Map &copy; <a href="https://www.esri.com/">Esri</a>, HERE, Garmin, &copy; OpenStreetMap contributors · Radar: NOAA/NWS';
UD.IEM = layer => `https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/${layer}/{z}/{x}/{y}.png`;
UD.radarFrames = () => { const f = []; for (let m = 50; m >= 0; m -= 5) f.push(m); return f; }; // minutes ago
UD.radarLayer = m => 'nexrad-n0q-900913' + (m ? '-m' + String(m).padStart(2, '0') + 'm' : '');

/* Radar color table. NOAA's radar images and point readings use the NWS 256-color table, 0.5 dBZ per step;
   UD.dbzOf turns a pixel back into its reflectivity (null when it isn't a radar color). */
UD.RADAR_PAL_HEX = ['000000000000836c92846e9085718f85718f86738d87758b87758b8877898979878979878a7b858b7d848b7d848c7f828d81808d81808e837e8f857c8f857c90877b918979918979928b77938d759691539894579b975b9d9a60a09d64a3a068a5a36da8a671aaa976adac7ab0af7eb2b283b7b88cbabb90bdbe94bfc199c2c49dc4c7a2c7caa6cacdaaccd0afd2d4b4cfd2b4c9ccb4c6c9b4c3c7b4c0c4b4bdc1b4b9beb4b6bbb4b3b9b4b0b6b4adb3b4aab0b4a4abb4a0a8b49da5b49aa2b497a0b4949db4919ab4949bb59098b48c95b38892b2808cb07c89af7886ae7483ac7080ab6c7daa6779a96376a85f73a75b70a6576da44f67a24b64a14761a0435e9f415b9e4361a24568a6486faa4a76ae4d7db24f84b6518bbb5699c3599fc75ba6cb5eadcf60b4d462bbd865c2dc67c9e06ad0e46fd6e868d6d759d6b352d6a24bd69043d67e3cd66d35d65b11d51811d11710cd1710c81610c4160fbc150fb7140eb3140eaf130eab130da6120da2120d9e110c99110c95100c91100b880f0b840e0a800e0a7c0d0a770d09730c096f0c096b0b08660b08620a095e09327308467d085b88076f9207849d0698a806adb205c1bd05d6c704ead204ffe200ffd800ffd300ffce00ffc900ffc400ffc000ffbb00ffb600ffb100ffac00ffa700ffa200ff9900ff9400ff8f00ff8a00ff8500ff8000ff0000f80000f10000ea0000e30000d50000cd0000c60000bf0000b80000b10000aa0000a300009b00009400008d00007f0000780000710000fffffffff5ffffeaffffdfffffd4ffffc9ffffbeffffb3ffff9dffff92ffff75fffc6bfdf960faf656f7f34bf4f040f1ed36efea2bece720e9e10be3b200ffac00fca400f79b00f49300ef8800ea8300e87900e27200dd6900db05ecf005ecf005ecf005dde005dde005dde005cdd005cdd004bdc004bdc004bdc004aeb004aeb0049ea0049ea0049ea0038e90038e90038e90037e80037e80036f70036f70036f70025f60025f60024f50024f50024f50023f40023f40023f400130300130300120200120200120203a67b53a67b5ffffff', '00000085718f85728f86738d87758b87768b887789897987897a878a7b858b7d848b7e848c7f828d81808d82808e837e8f847c8f857c90877b918879918979928b77938d759691539894579b975b9d9a60a09d64a3a068a5a36da8a671aaa976adac7ab0af7eb2b283b7b88cbabb90bdbe94bfc199c2c49dc4c7a2c7caa6cacdaaccd0afd2d4b4cfd2b4c9ccb4c6c9b4c3c7b4c0c4b4bdc1b4b9beb4b6bbb4b3b9b4b0b6b4adb3b4aab0b4a4abb4a0a8b49da5b49aa2b497a0b4949db4919ab4949bb59098b48c95b38892b2808cb07c89af7886ae7483ac7080ab6c7daa6779a96376a85f73a75b70a6576da44f67a24b64a14761a0435e9f415b9e4361a24568a6486faa4a76ae4d7db24f84b6518bbb5699c3599fc75ba6cb5eadcf60b4d462bbd865c2dc67c9e06ad0e46fd6e868d6d759d6b352d6a24bd69043d67e3cd66d35d65b11d51811d11710cd1710c81610c4160fbc150fb7140eb3140eaf130eab130da6120da2120d9e110c99110c95100c91100b880f0b840e0a800e0a7c0d0a770d09730c096f0c096b0b08660b08620a095e09327308467d085b88076f9207849d0698a806adb205c1bd05d6c704ead204ffe200ffd800ffd300ffce00ffc900ffc400ffc000ffbb00ffb600ffb100ffac00ffa700ffa200ff9900ff9400ff8f00ff8a00ff8500ff8000ff0000f80000f10000ea0000e30000d50000cd0000c60000bf0000b80000b10000aa0000a300009b00009400008d00007f0000780000710000fffffffff5ffffeaffffdfffffd4ffffc9ffffbeffffb3ffff9dffff92ffff75fffc6bfdf960faf656f7f34bf4f040f1ed36efea2bece720e9e10be3b200ffac00fca400f79b00f49300ef8800ea8300e87900e27200dd6900db05ecf005ebf005eaf005dde005dce005dbe005cdd005ccd004bdc004bcc004bbc004aeb004adb0049ea0049da0049ca0038e90038d90038c90037e80037d80036f70036e70036d70025f60025e60024f50024e50024d50023f40023e40023d40013030012f30012020011f20011e203a67b53a66b53a65b53a64b53a63b53a62b5'];
UD.dbzOf = (() => {
  let IDX = null, PAL = null; const NEAR = new Map();
  const init = () => { IDX = new Map(); for (const hex of UD.RADAR_PAL_HEX) for (let i = 1; i < 256; i++) { const k = parseInt(hex.substr(i * 6, 6), 16); if (!IDX.has(k)) IDX.set(k, i); }
    PAL = [...IDX.entries()].map(([k, i]) => [k >> 16, (k >> 8) & 255, k & 255, i]); };
  return (r, g, b) => { if (!IDX) init(); const k = (r << 16) | (g << 8) | b; let i = IDX.get(k);
    if (i === undefined) { i = NEAR.get(k); if (i === undefined) { let bd = 45 * 45; i = 0; for (const [R, G, B, j] of PAL) { const d = (r - R) ** 2 + (g - G) ** 2 + (b - B) ** 2; if (d < bd) { bd = d; i = j; } } NEAR.set(k, i); } }
    return i ? i * .5 - 32.5 : null; };
})();
UD.noaaBlocked = () => { try { return Date.now() - (+sessionStorage.getItem('noaa_block') || 0) < 10 * 60e3; } catch (e) { return false; } };
/* the national radar at one spot right now: dBZ, 0 for nothing there, null when it can't be read */
UD.radarAt = async l => {
  if (UD.noaaBlocked()) return null;
  const la = +l.lat, lo = +l.lon;
  const j = await UD.json(`https://opengeo.ncep.noaa.gov/geoserver/conus/conus_bref_qcd/ows?service=WMS&version=1.3.0&request=GetFeatureInfo&layers=conus_bref_qcd&query_layers=conus_bref_qcd&info_format=application/json&crs=EPSG:4326&bbox=${(la - .01).toFixed(3)},${(lo - .01).toFixed(3)},${(la + .01).toFixed(3)},${(lo + .01).toFixed(3)}&width=3&height=3&i=1&j=1`, {ttl: 120, timeout: 8000});
  const p = j && j.features && j.features[0] && j.features[0].properties;
  if (!p) return null;
  if (!p.ALPHA_BAND) return 0;
  const v = UD.dbzOf(p.RED_BAND, p.GREEN_BAND, p.BLUE_BAND); return v == null ? 0 : v;
};
/* lightning within about 10 miles in the last 15 minutes (NOAA nowCOAST strike density, read from a tiny image) */
UD.lightningNear = async l => {
  const la = +l.lat, lo = +l.lon, dy = .145, dx = .145 / Math.cos(la * Math.PI / 180);
  const img = new Image(); img.crossOrigin = 'anonymous';
  img.src = `https://nowcoast.noaa.gov/geoserver/lightning_detection/ows?service=WMS&request=GetMap&layers=ldn_lightning_strike_density&styles=&format=image/png&transparent=true&version=1.3.0&crs=EPSG:4326&bbox=${(la - dy).toFixed(3)},${(lo - dx).toFixed(3)},${(la + dy).toFixed(3)},${(lo + dx).toFixed(3)}&width=32&height=32&t=${Math.floor(Date.now() / 3e5)}`;
  await Promise.race([img.decode(), new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), 8000))]);
  const c = document.createElement('canvas'); c.width = c.height = 32; const g = c.getContext('2d', {willReadFrequently: true}); g.drawImage(img, 0, 0);
  const d = g.getImageData(0, 0, 32, 32).data; let n = 0;
  for (let y = 0; y < 32; y++) for (let x = 0; x < 32; x++) if (d[(y * 32 + x) * 4 + 3] > 40 && (x - 15.5) ** 2 + (y - 15.5) ** 2 <= 256) n++;   // inside the 10-mile circle
  return n > 0;
};
/* "Rain at your spot": what the radar shows there now, plus the next two hours in 15-minute steps
   (Open-Meteo's 15-minute forecast, which leans on the HRRR model in the US). */
UD.nowcast = async l => {
  const [m, dbz] = await Promise.all([
    UD.safe(UD.json(`https://api.open-meteo.com/v1/forecast?latitude=${(+l.lat).toFixed(3)}&longitude=${(+l.lon).toFixed(3)}&minutely_15=precipitation,precipitation_probability&forecast_minutely_15=10&past_minutely_15=1&current=temperature_2m&temperature_unit=fahrenheit&precipitation_unit=inch&timezone=GMT`, {ttl: 300})),
    UD.safe(UD.radarAt(l))]);
  if (!m && dbz == null) return null;
  const M = m && m.minutely_15, now = Date.now();
  const s = M ? M.time.map((t, i) => ({t: Date.parse(t + 'Z'), in: M.precipitation[i] || 0, p: M.precipitation_probability ? M.precipitation_probability[i] : null})) : [];
  const cur = s.filter(x => x.t + 15 * 60e3 > now).slice(0, 8);
  const temp = m && m.current ? m.current.temperature_2m : null;
  const what = temp != null && temp <= 30 ? 'Snow' : temp != null && temp <= 34 ? 'Wintry mix' : 'Rain';
  const wet = x => x.in >= .01;
  const raining = dbz != null ? dbz >= 20 : !!(cur[0] && cur[0].in >= .02);
  const tm = t => UD.time(t, l.tz);
  let text, tone;
  if (raining) {
    const k = what === 'Rain' ? (dbz >= 50 ? 'Very heavy rain' : dbz >= 40 ? 'Heavy rain' : dbz >= 30 ? 'Moderate rain' : 'Light rain') : what;
    const end = cur.findIndex((x, i) => i > 0 && !wet(x) && (!cur[i + 1] || !wet(cur[i + 1])));
    text = end > 0 ? `${k} now, ending around ${tm(cur[end].t)}` : `${k} now, likely lasting the next 2 hours`; tone = dbz >= 40 ? 'heavy' : 'wet';
  } else {
    const st = cur.findIndex(wet);
    if (st >= 0) { const mins = Math.max(0, Math.round((cur[st].t - now) / 60e3));
      text = mins <= 10 ? `${what} starting any minute` : `${what} likely starting around ${tm(cur[st].t)}, in about ${Math.max(15, Math.round(mins / 5) * 5)} min`; tone = 'soon'; }
    else { text = `No ${what === 'Rain' ? 'rain' : what.toLowerCase()} expected in the next 2 hours`; tone = 'dry'; }
  }
  return {dbz, raining, series: cur, text, tone, what};
};
/* the bar itself (home page, radar page, app): a line of text and eight 15-minute bars; refreshes every 5 minutes */
UD.nowcastBar = (el, l, {label = true, override} = {}) => {
  if (!el) return;
  const draw = async () => {
    const [n, zap] = await Promise.all([UD.safe(UD.nowcast(l)), UD.safe(UD.lightningNear(l), false)]);
    if (!n) { el.hidden = true; return; }
    const o = override && override();   // e.g. a storm from the radar tracker headed for this spot
    const text = (zap ? '⚡ Lightning within 10 miles. ' : '') + (o ? o.text : n.text), tone = zap ? 'heavy' : o ? o.tone : n.tone;
    const mx = Math.max(.1, ...n.series.map(x => x.in));
    el.hidden = false; el.classList.remove('dry', 'soon', 'wet', 'heavy'); el.classList.add('ncb', tone);   // keep the element's own classes
    el.innerHTML = `<div class="ncb-t"><span class="ncb-dot" aria-hidden="true"></span><span>${label ? `<b>${UD.esc(l.name || 'Here')}:</b> ` : ''}${UD.esc(text)}</span></div>`
      + (n.series.length ? `<div class="ncb-bars" role="img" aria-label="Expected precipitation, next 2 hours">${n.series.map((x, i) => `<i style="height:${Math.max(2, Math.round(x.in / mx * 100))}%;opacity:${x.in >= .01 ? Math.max(.45, (x.p ?? 70) / 100) : .25}" title="${UD.time(x.t, l.tz)}: ${x.in.toFixed(2)} in${x.p != null ? ', ' + x.p + '%' : ''}"></i>`).join('')}</div>
        <div class="ncb-x"><span>Now</span><span>+1 h</span><span>+2 h</span></div>` : '');
  };
  draw(); clearInterval(el._t); el._t = setInterval(() => { if (!document.hidden) draw(); }, 5 * 60e3);
  return {refresh: draw};
};

/* ---------------------------------------------------------------- page boot */
UD.boot = (active, fn, {needsLoc = true} = {}) => {
  UD.chrome(active);
  // pages that work without a place (the home page shows its own national overview on a first visit)
  if (['index.html', 'radar.html', 'hurricane.html', 'status.html', 'more.html', 'report.html'].includes(active)) needsLoc = false;
  if (needsLoc && !UD.chosen) {   // first visit: ask where they are instead of guessing
    const go = () => { const m = UD.$('main .wrap') || UD.$('main'); if (!m) return;
      m.innerHTML = '<section id="pk"></section>'; UD.picker(UD.$('#pk'), {page: active.split('#')[0]}); };
    document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', go) : go();
    return;
  }
  document.title = document.title || 'Updraft';
  const run = async () => {
    UD.sponsor();
    // anything still showing a loading placeholder after 20 seconds gets a message and a Retry button
    const slow = setTimeout(() => UD.stuck('Still loading. The weather services may be slow right now.'), 20000);
    try { await fn(UD.loc); }
    catch (e) { console.error(e); UD.stuck("Part of this page didn't load."); }
    finally { clearTimeout(slow); setTimeout(() => UD.stuck('Still loading. The weather services may be slow right now.'), 20000); }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run();
};
/* Replace leftover loading placeholders with a short message and a Retry button */
UD.stuck = msg => {
  UD.$$('main .skeleton').forEach(el => {
    if (el.dataset.stuck) return; el.dataset.stuck = 1;
    const box = document.createElement('div'); box.className = 'stuck'; box.setAttribute('role', 'status');
    box.innerHTML = `<span>${UD.esc(msg)}</span><button type="button" class="btn ghost">Retry</button>`;
    UD.$('button', box).onclick = () => location.reload();
    el.replaceWith(box);
  });
};
/* Sponsor strip: fills any [data-sponsor] element from the site's sponsor.json (written each build).
   With no sponsor, the website shows a small "sponsor Updraft" link and the app shows nothing. */
UD.sponsor = async () => {
  const els = UD.$$('[data-sponsor]'); if (!els.length) return;
  const j = await UD.safe(UD.json('../sponsor.json?t=' + Math.floor(Date.now() / 36e5), {ttl: 3600}));
  const s = j && j[UD.APP ? 'app' : 'web'];
  els.forEach(el => {
    if (s) {
      el.innerHTML = `<span class="k">Sponsor</span><span class="t">Presented by <b>${UD.esc(s.name)}</b>${s.line ? ' · ' + UD.esc(s.line) : ''}</span>${s.url ? '<span class="go">›</span>' : ''}`;
      if (s.url) { el.href = s.url; el.target = '_blank'; el.rel = 'sponsored noopener'; } else el.removeAttribute('href');
      el.hidden = false;
    } else if (!UD.APP && el.dataset.sponsor !== 'quiet') {
      el.innerHTML = '<span class="k">Ad</span><span class="t">Your business here: reach Brazoria County every morning.</span><span class="go">Sponsor Updraft ›</span>';
      el.href = 'advertise.html'; el.hidden = false;
    } else el.hidden = true;
  });
};
UD.fishing = () => UD.json(UD.RAW + 'status/fishing.json?t=' + Math.floor(Date.now() / 3e5), {ttl: 300});
UD.today = () => UD.json('../today.json?t=' + Math.floor(Date.now() / 3e5), {ttl: 300});
UD.fishSvg = c => `<svg viewBox="0 0 40 24" width="26" height="16" style="fill:${c}" aria-hidden="true"><path d="M2 12c6-8 16-10 25-6l9-5-3 11 3 11-9-5C18 22 8 20 2 12z"/><circle cx="10" cy="10.5" r="1.8" fill="#0A1430"/></svg>`;
})();
