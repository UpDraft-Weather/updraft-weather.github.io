/* Ask Updraft: a weather assistant that answers plain questions ("Will it rain tomorrow?", "How cold tonight?",
   "Any storms coming?", "What should I wear?") from the same live data the site shows: the National Weather Service
   forecast and alerts, the Storm Prediction Center outlook, radar storm tracks and the hurricane center.
   It runs entirely in the browser (no account, nothing sent anywhere but the weather services) and is loaded only
   when someone opens it. Any town in the US: "Will it snow in Denver this weekend?" */
(() => {
  const $ = UD.$, esc = UD.esc;
  const panel = document.createElement('div');
  panel.className = 'ask'; panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'Ask Updraft');
  panel.innerHTML = `<div class="ask-h"><span class="ask-logo">${UD.LOGO}</span><div><b>Ask Updraft</b><small id="ask-where"></small></div><button class="ask-x" aria-label="Close">✕</button></div>
    <div class="ask-log" id="ask-log" aria-live="polite"></div>
    <div class="ask-sugg" id="ask-sugg"></div>
    <form class="ask-f" id="ask-f"><input id="ask-q" type="text" autocomplete="off" autocapitalize="sentences" enterkeyhint="send" maxlength="200" placeholder="Ask about the weather…" aria-label="Your question"><button type="button" class="ask-mic" id="ask-mic" aria-label="Ask out loud" hidden><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg></button><button class="ask-send" aria-label="Send">➤</button></form>
    <p class="ask-note"><span class="long">Answers come from the National Weather Service and other official data. </span>For warnings, always follow the NWS and local officials.</p>`;
  document.body.append(panel);
  const log = $('#ask-log', panel), q = $('#ask-q', panel);
  let place = UD.loc, F = null, Fat = 0;
  const say = (html, who = 'bot') => { const m = document.createElement('div'); m.className = 'msg ' + who; m.innerHTML = html; log.append(m); log.scrollTop = log.scrollHeight; return m; };
  const sugg = list => { $('#ask-sugg', panel).innerHTML = list.map(t => `<button type="button">${esc(t)}</button>`).join(''); UD.$$('#ask-sugg button', panel).forEach(b => b.onclick = () => ask(b.textContent)); };
  const setWhere = () => { $('#ask-where', panel).textContent = UD.chosen || place !== UD.loc ? UD.label(place) : 'Set your place for local answers'; };

  async function data(l) {
    if (F && F.loc === l && Date.now() - Fat < 10 * 60e3) return F;
    F = await UD.forecast(l); F.loc = l; Fat = Date.now(); return F;
  }
  /* ---------------- understanding the question */
  const DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
  function when(t) {
    if (/\b(right now|currently|now|at the moment)\b/.test(t)) return {now: true, label: 'right now'};
    if (/\btonight|this evening|overnight\b/.test(t)) return {day: 0, night: true, label: 'tonight'};
    if (/\btomorrow night\b/.test(t)) return {day: 1, night: true, label: 'tomorrow night'};
    if (/\btomorrow\b/.test(t)) return {day: 1, label: 'tomorrow'};
    if (/\b(this )?weekend\b/.test(t)) return {weekend: true, label: 'this weekend'};
    if (/\b(this week|week|next few days|next 7 days|7.day|coming days)\b/.test(t)) return {week: true, label: 'this week'};
    const d = DAYS.find(x => t.includes(x)); if (d) return {dow: DAYS.indexOf(d), label: d[0].toUpperCase() + d.slice(1)};
    if (/\b(this afternoon|this morning|today|later)\b/.test(t)) return {day: 0, label: 'today'};
    return null;
  }
  function topic(t) {
    if (/^(hi|hello|hey|yo|good (morning|evening|afternoon))\b/.test(t)) return 'hello';
    if (/\b(help|what can you)\b/.test(t)) return 'help';
    if (/\b(hurricane|tropical|named storm|cyclone)\b/.test(t)) return 'tropics';
    if (/\b(tornado|warning|watch|advisor|alert|severe|dangerous|safe)\b/.test(t)) return 'severe';
    if (/\b(storm|thunder|lightning|hail)\b/.test(t)) return 'storms';
    if (/\b(snow|sleet|ice|freez|flurr|blizzard)\b/.test(t)) return 'snow';
    if (/\b(rain|umbrella|wet|shower|drizzle|precip|pour)\b/.test(t)) return /\b(when|what time|start|stop|end|until)\b/.test(t) ? 'rainwhen' : 'rain';
    if (/\b(wear|jacket|coat|shorts|sweater|dress)\b/.test(t)) return 'wear';
    if (/\b(wind|windy|gust|breez)\b/.test(t)) return 'wind';
    if (/\b(humid|muggy|dew ?point|sticky)\b/.test(t)) return 'humid';
    if (/\b(uv|sunburn|sunscreen)\b/.test(t)) return 'uv';
    if (/\b(sunrise|sunset|dark|daylight)\b/.test(t)) return 'sun';
    if (/\b(fish|fishing|bite|tide|boat|marine|surf)\b/.test(t)) return 'fish';
    if (/\b(radar|where.*rain|rain.*where)\b/.test(t)) return 'radar';
    if (/\b(hot|cold|warm|cool|chilly|temp|temperature|degrees|high|low|feel)\b/.test(t)) return 'temp';
    if (/\b(weather|forecast|outside|look like|going to be)\b/.test(t)) return 'summary';
    return null;
  }
  // "in Denver", "for Miami, FL", "at 77001"
  const WHEN_TAIL = /\s+(?:(?:this|next|on|by|for|over the|later)\s+)?(?:today|tonight|tomorrow(?:\s+night)?|now|right now|morning|afternoon|evening|weekend|week|(?:mon|tues|wednes|thurs|fri|satur|sun)day(?:\s+night)?)\s*\??$/i;
  function placeIn(text) {
    for (let i = 0; i < 3 && WHEN_TAIL.test(text); i++) text = text.replace(WHEN_TAIL, '');   // "in Denver this weekend" -> "in Denver"
    const m = text.match(/\b(?:in|for|at|near|around)\s+([A-Za-z .'-]+(?:,\s*[A-Za-z]{2,})?|\d{5})\s*\??$/i);
    if (!m) return null;
    const p = m[1].trim(); if (/^(the |this |next |my )|^(today|tonight|tomorrow|morning|afternoon|evening|weekend|week)$/i.test(p)) return null;
    return p;
  }
  async function geocode(p) {
    if (/^\d{5}$/.test(p)) { const z = await UD.safe(UD.json('https://api.zippopotam.us/us/' + p, {ttl: 86400})); const r = z && z.places && z.places[0];
      return r ? {name: r['place name'], region: r['state abbreviation'], lat: +(+r.latitude).toFixed(4), lon: +(+r.longitude).toFixed(4)} : null; }
    const [n, st] = p.split(',').map(x => x.trim());
    const j = await UD.safe(UD.json('https://geocoding-api.open-meteo.com/v1/search?count=10&language=en&format=json&name=' + encodeURIComponent(n), {ttl: 86400}));
    let r = (j && j.results || []).filter(x => x.country_code === 'US');
    if (st) { const s = st.toLowerCase(); r.sort((a, b) => (((b.admin1 || '').toLowerCase() === s || UD.stateAb(b.admin1).toLowerCase() === s) - ((a.admin1 || '').toLowerCase() === s || UD.stateAb(a.admin1).toLowerCase() === s))); }
    r = r[0]; return r ? {name: r.name, region: UD.stateAb(r.admin1), lat: +r.latitude.toFixed(4), lon: +r.longitude.toFixed(4)} : null;
  }

  /* ---------------- answers */
  const deg = v => v == null ? '—' : Math.round(v) + '°';
  const pct = v => (v == null ? 0 : Math.round(v)) + '%';
  const inch = v => v == null || v < .01 ? 'little or no rain' : v < .1 ? 'under a tenth of an inch' : `about ${v.toFixed(v < 1 ? 2 : 1).replace(/^0/, '')}"`;
  function pickDays(f, w) {
    const D = f.daily; if (!D.length) return [];
    if (!w || w.now) return [D[0]];
    if (w.week) return D.slice(0, 7);
    if (w.weekend) return D.filter(d => { const x = new Date(d.date).getDay(); return x === 6 || x === 0; }).slice(0, 2);
    if (w.dow != null) return D.filter(d => new Date(d.date).getDay() === w.dow).slice(0, 1);
    if (w.day === 0) return [D[0]];
    // "tomorrow": the first entry that starts on a later calendar day
    // (asked in the small hours, people mean the coming daytime: at 12:30 AM Wednesday, "tomorrow" is Wednesday)
    const t0 = UD.ymd(Date.now(), f.tz), hr = +new Intl.DateTimeFormat('en-US', {hour: 'numeric', hourCycle: 'h23', timeZone: f.tz || undefined}).format(new Date());
    if (hr < 4) { const d = D.find(d => UD.ymd(d.date, f.tz) === t0 && d.hi != null); if (d) return [d]; }
    return D.filter(d => UD.ymd(d.date, f.tz) > t0).slice(0, 1);
  }
  const dayLabel = (d, f) => { const t0 = UD.ymd(Date.now(), f.tz), y = UD.ymd(d.date, f.tz); return y === t0 ? (d.hi == null ? 'Tonight' : 'Today') : d.name || UD.dayName(d.date, f.tz, {weekday: 'long'}); };
  const firstRainHour = f => f.hourly.find(h => (h.pop || 0) >= 40 || (h.qpf || 0) >= .02);
  const link = (href, text) => `<a href="${href}">${esc(text)}</a>`;

  async function answer(text) {
    const t = text.toLowerCase().replace(/[’']/g, "'");
    const other = placeIn(text);
    if (other) { const g = await geocode(other); if (!g) return [`I couldn't find "${esc(other)}". Try a town and state, like <b>Austin, TX</b>, or a ZIP code.`]; place = g; setWhere(); }
    else if (/\b(here|my place|back)\b/.test(t) && place !== UD.loc) { place = UD.loc; setWhere(); }
    const tp = topic(t), w = when(t);
    if (tp === 'hello') return [`Hi! I can tell you about the weather ${UD.chosen ? 'in <b>' + esc(UD.label(place)) + '</b>' : 'anywhere in the US'}. Ask about rain, temperatures, storms, wind, what to wear, hurricanes or fishing.`, ['Will it rain tomorrow?', 'Any storms coming?', 'What should I wear today?']];
    if (tp === 'help' || (!tp && !w)) return [`Try questions like:<br>• Will it rain this weekend?<br>• How cold will it get tonight?<br>• Any severe weather coming?<br>• When will the rain start?<br>• What's the weather in Denver tomorrow?`, ['Will it rain tomorrow?', 'Any alerts right now?', 'How windy is it?']];
    if (!UD.chosen && place === UD.loc && !other && tp !== 'tropics') return [`Which place do you mean? Ask with a town (like <b>“Will it rain in Tulsa tomorrow?”</b>) or set your place on the ${link('index.html', 'home page')}.`];
    const L = place;
    if (tp === 'tropics') {
      const j = await UD.safe(UD.json('https://mapservices.weather.noaa.gov/tropical/rest/services/tropical/NHC_tropical_weather/MapServer/6/query?where=1%3D1&outFields=stormname,stormtype,maxwind&returnGeometry=false&f=json', {ttl: 900}));
      const s = [...new Map((j && j.features || []).map(f => [f.attributes.stormname, f.attributes])).values()];
      return [s.length ? `There ${s.length > 1 ? 'are' : 'is'} <b>${s.length} active tropical system${s.length > 1 ? 's' : ''}</b>: ${s.map(x => `${esc(x.stormtype || '')} ${esc(x.stormname)}`.trim()).join(', ')}. See the cones and the 7-day outlook in the ${link('hurricane.html', 'hurricane center')}.`
        : `No active tropical storms or hurricanes right now. The ${link('hurricane.html', 'hurricane center')} shows the 7-day outlook for new development.`, ['Any alerts right now?', 'Will it rain this week?']];
    }
    if (tp === 'severe' || tp === 'storms') {
      const [a, o] = await Promise.all([UD.safe(UD.alerts(L), []), UD.safe(UD.spc(L))]);
      const out = [];
      const warn = (a || []).filter(x => /warning|emergency/i.test(x.event)), watch = (a || []).filter(x => /watch/i.test(x.event)), adv = (a || []).filter(x => !/warning|emergency|watch/i.test(x.event));
      if (warn.length) out.push(`⚠️ <b>${esc(warn.map(x => x.event).join(', '))}</b> in effect for ${esc(UD.label(L))}. ${esc(warn[0].headline || '')} ${link('severe.html', 'What to do →')}`);
      else if (watch.length) out.push(`A <b>${esc(watch[0].event)}</b> is in effect: conditions could produce severe storms. Stay alert and have a way to get warnings. ${link('severe.html', 'Details →')}`);
      else if (adv.length) out.push(`No warnings, but there's a <b>${esc(adv.map(x => x.event).join(', '))}</b>. ${link('severe.html', 'Details →')}`);
      else out.push(`No watches or warnings for ${esc(UD.label(L))} right now.`);
      if (o) { const d = o.days, risk = d.find(x => x.level >= 1);
        out.push(risk ? `The Storm Prediction Center has a <b>${esc(risk.name)} risk (level ${risk.level} of 5)</b> ${risk.day === 1 ? 'today' : risk.day === 2 ? 'tomorrow' : 'in 3 days'}: ${esc(risk.desc.toLowerCase())}.${risk.day === 1 && (o.torn || o.wind || o.hail) ? ` Odds within 25 miles: tornado ${o.torn}%, damaging wind ${o.wind}%, hail ${o.hail}%.` : ''}`
          : d[0].level === 0 ? 'Thunderstorms are possible today, but no severe weather is expected.' : 'No severe weather is expected in the next 3 days.'); }
      return [out.join('<br><br>'), ['Will it rain tomorrow?', 'Show me the radar', 'How windy is it?']];
    }
    if (tp === 'radar') return [`Here's the ${link('radar.html?' + UD.locQuery(L), 'live radar for ' + UD.label(L))}, with every storm's path and when it reaches you.`, ['Any storms coming?', 'When will the rain start?']];
    if (tp === 'fish') return [`The ${link('fishing.html?' + UD.locQuery(L), 'fishing page')} has today's best bite windows, the 7-day outlook, tides, marine forecasts and river levels for ${esc(UD.label(L))}.`, ['How windy is it tomorrow?', 'Will it rain this weekend?']];

    const f = await data(L);
    if (!f || !f.daily.length) return ['The forecast is unavailable right now. Try again in a minute.'];
    const days = pickDays(f, w), d0 = days[0];
    const c = f.current;
    switch (tp) {
      case 'rain': case 'snow': {
        if (w && w.now) { const h = f.hourly[0]; return [`${c && c.cond ? esc(c.cond) + '. ' : ''}${h && (h.pop || 0) >= 50 ? 'Rain is likely this hour.' : 'No rain expected this hour.'} ${link('radar.html?' + UD.locQuery(L), 'Live radar →')}`]; }
        const isSnow = tp === 'snow';
        const lines = days.map(d => { const snowy = /snow|sleet|freezing|ice|flurr|wintry/i.test(d.cond + ' ' + (d.detail || ''));
          if (isSnow) return `<b>${esc(dayLabel(d, f))}:</b> ${snowy ? esc(d.cond) + ` (${pct(d.pop)} chance)` : 'no snow or ice in the forecast'}${d.lo != null && d.lo <= 32 ? `, low ${deg(d.lo)}` : ''}.`;
          return `<b>${esc(dayLabel(d, f))}:</b> ${pct(d.pop)} chance of rain${(d.pop || 0) >= 30 ? `, ${inch(d.qpf)}` : ''}. ${esc(d.cond)}.`; });
        const wet = days.some(d => (d.pop || 0) >= 50);
        const tip = !isSnow && days.length === 1 ? (d0.pop >= 60 ? ' Bring an umbrella.' : d0.pop >= 30 ? ' Maybe keep an umbrella handy.' : ' You can leave the umbrella at home.') : '';
        return [lines.join('<br>') + tip, wet ? ['When will the rain start?', 'Any storms coming?'] : ['What about this weekend?', 'How warm will it get?']];
      }
      case 'rainwhen': {
        const h = firstRainHour(f);
        if (!h) { const d = f.daily.find(x => (x.pop || 0) >= 40); return [d ? `No rain in the next 24 hours. The next good chance is <b>${esc(dayLabel(d, f))}</b> (${pct(d.pop)}).` : 'No rain is expected in the next several days.']; }
        const start = new Date(h.t), dry = f.hourly.slice(f.hourly.indexOf(h)).find(x => (x.pop || 0) < 25), tot = f.qpfBetween(Date.now(), Date.now() + 24 * 3600e3);
        return [`Rain ${Date.parse(h.t) - Date.now() < 3600e3 ? 'is likely <b>now</b>' : `should start around <b>${UD.time(start, f.tz)}</b>`} (${pct(h.pop)} chance)${dry ? `, tapering off around <b>${UD.time(new Date(dry.t), f.tz)}</b>` : ''}. ${tot >= .05 ? `Expect ${inch(tot)} in the next 24 hours.` : ''} ${link('radar.html?' + UD.locQuery(L), 'Watch it on radar →')}`];
      }
      case 'wind': {
        if (!w || w.now) return [`Right now: wind ${c && c.wind != null ? `${UD.compass(c.dir)} ${Math.round(c.wind)} mph` : 'unavailable'}${c && c.gust ? `, gusting to ${Math.round(c.gust)} mph` : ''}. ${d0 ? `Today: ${esc(d0.wind)}.` : ''}`];
        return [days.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${esc(d.wind || '—')}`).join('<br>')];
      }
      case 'humid': return [c ? `Humidity is ${pct(c.humidity)} with a dew point of ${deg(c.dew)}: ${c.dew >= 70 ? 'very muggy' : c.dew >= 65 ? 'muggy' : c.dew >= 55 ? 'a little sticky' : 'comfortable'}.` : 'Current conditions are unavailable.'];
      case 'uv': return [f.uv != null ? `Today's UV index peaks at <b>${Math.round(f.uv)}</b> (${f.uv >= 8 ? 'very high: sunscreen and shade at midday' : f.uv >= 6 ? 'high: wear sunscreen' : f.uv >= 3 ? 'moderate' : 'low'}).` : 'The UV forecast is unavailable.'];
      case 'sun': return [f.sunrise ? `Sunrise <b>${UD.time(UD.omTime(f.sunrise, f.utcOffset), f.tz)}</b>, sunset <b>${UD.time(UD.omTime(f.sunset, f.utcOffset), f.tz)}</b> today in ${esc(L.name)}.` : 'Sun times are unavailable right now.'];
      case 'wear': {
        const hi = d0.hi ?? (c && c.temp), lo = d0.lo, wet = (d0.pop || 0) >= 50, windy = /\b(2\d|3\d|4\d)\b/.test(d0.wind || '');
        const top = hi == null ? 'layers' : hi >= 85 ? 'shorts and a T-shirt' : hi >= 72 ? 'light clothes' : hi >= 60 ? 'a light jacket or long sleeves' : hi >= 45 ? 'a warm jacket' : hi >= 32 ? 'a heavy coat' : 'a heavy coat, hat and gloves';
        return [`${esc(dayLabel(d0, f))}: high ${deg(hi)}${lo != null ? `, low ${deg(lo)}` : ''}. Go with <b>${top}</b>${wet ? ', and bring a rain jacket or umbrella' : ''}${windy ? '; it will be windy' : ''}${lo != null && hi != null && hi - lo >= 20 ? '. Big swing between morning and afternoon, so layers help' : ''}.`];
      }
      case 'temp': {
        if (w && w.now || (!w && /\b(now|feel)\b/.test(t))) return [c ? `It's <b>${deg(c.temp)}</b> in ${esc(L.name)} right now${c.feels != null && Math.abs(c.feels - c.temp) >= 3 ? `, feeling like ${deg(c.feels)}` : ''}. ${esc(c.cond || '')}.` : 'Current conditions are unavailable.'];
        if (w && w.night) { const n = f.daily.find(d => d.hi == null) || d0; return [`Low around <b>${deg(n.lo)}</b> ${esc(w.label)}${n.lo != null && n.lo <= 32 ? ': below freezing, so protect pipes, plants and pets' : ''}.`]; }
        return [days.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${d.hi != null ? `high ${deg(d.hi)}` : ''}${d.lo != null ? `${d.hi != null ? ', ' : ''}low ${deg(d.lo)}` : ''}. ${esc(d.cond)}.`).join('<br>')];
      }
      default: {   // summary
        if (w && w.now || !w) {
          const n = f.daily[0];
          return [`${c ? `<b>${deg(c.temp)}</b> and ${esc((c.cond || '').toLowerCase())} in ${esc(L.name)} right now. ` : ''}${n ? esc(n.detail || n.cond) : ''}`, ['Will it rain tomorrow?', 'This weekend?', 'Any storms coming?']];
        }
        return [days.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${esc(d.detail || d.cond)}`).join('<br><br>')];
      }
    }
  }

  let busy = false;
  async function ask(text) {
    text = (text || '').trim(); if (!text || busy) return;
    busy = true; say(esc(text), 'me'); q.value = '';
    const typing = say('<span class="dots"><i></i><i></i><i></i></span>');
    try {
      const [html, next] = await answer(text);
      typing.innerHTML = html; if (next) sugg(next);
    } catch (e) { console.warn(e); typing.innerHTML = 'Something went wrong getting that answer. Please try again in a minute.'; }
    busy = false; log.scrollTop = log.scrollHeight;
  }
  $('#ask-f', panel).onsubmit = e => { e.preventDefault(); ask(q.value); };
  $('.ask-x', panel).onclick = () => UD.chat.close();
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && panel.classList.contains('open')) UD.chat.close(); });
  setWhere();
  say(`Hi! Ask me anything about the weather${UD.chosen ? ' in <b>' + esc(UD.label(UD.loc)) + '</b>' : ''}, or anywhere in the US.`);
  sugg(UD.chosen ? ['Will it rain today?', 'How cold tonight?', 'Any storms coming?', 'What should I wear?'] : ['Weather in Chicago tomorrow?', 'Any hurricanes?', 'Rain in Miami this weekend?']);
  /* ---------------- phones */
  const phone = () => matchMedia('(max-width: 560px), (pointer: coarse)').matches;
  // keep the panel exactly the size of what's visible above the keyboard (iPhone and Android resize differently)
  const vv = window.visualViewport;
  const fit = () => {
    if (!panel.classList.contains('open') || !vv || !matchMedia('(max-width: 560px)').matches) { panel.style.height = panel.style.top = ''; return; }
    panel.style.height = vv.height + 'px'; panel.style.top = vv.offsetTop + 'px';
    log.scrollTop = log.scrollHeight;
  };
  if (vv) { vv.addEventListener('resize', fit); vv.addEventListener('scroll', fit); }
  // speak a question (Chrome on Android, Safari on iPhone)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition, mic = $('#ask-mic', panel);
  if (SR) {
    mic.hidden = false; let rec = null;
    mic.onclick = () => {
      if (rec) { rec.stop(); return; }
      rec = new SR(); rec.lang = 'en-US'; rec.interimResults = true; rec.maxAlternatives = 1;
      mic.classList.add('on'); q.placeholder = 'Listening…';
      rec.onresult = e => { const r = e.results[e.results.length - 1]; q.value = r[0].transcript; if (r.isFinal) { rec.stop(); ask(q.value); } };
      rec.onend = rec.onerror = () => { mic.classList.remove('on'); q.placeholder = 'Ask about the weather…'; rec = null; };
      try { rec.start(); } catch (e) { rec = null; mic.classList.remove('on'); }
    };
  }
  // the phone's back button / swipe closes the chat instead of leaving the page
  let pushed = false;
  addEventListener('popstate', () => { if (pushed && panel.classList.contains('open')) { pushed = false; UD.chat.close(true); } });
  UD.chat = {
    open() {
      panel.classList.add('open'); document.body.classList.add('ask-on');
      if (phone()) { if (!pushed) { history.pushState({ask: 1}, ''); pushed = true; } fit(); }
      else setTimeout(() => q.focus(), 60);   // on phones the keyboard waits until they tap the box, so the suggestions stay in view
    },
    setPlace(l) { if (l && (!place || l.lat !== place.lat || l.lon !== place.lon)) { place = l; setWhere(); } },   // the app's place changed
    close(fromBack) {
      panel.classList.remove('open'); document.body.classList.remove('ask-on'); q.blur(); fit();
      if (pushed && !fromBack) { pushed = false; history.back(); }
      const b = $('.ask-btn'); if (b && !phone()) b.focus();
    },
  };
})();
