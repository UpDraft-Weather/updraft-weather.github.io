/* Ask Updraft: a weather assistant that answers plain questions ("Will it rain tomorrow?", "How cold tonight?",
   "Any storms coming?", "What should I wear?") from the same live data the site shows: the National Weather Service
   forecast and alerts, the Storm Prediction Center outlook, radar storm tracks and the hurricane center.
   It runs entirely in the browser (no account, nothing sent anywhere but the weather services) and is loaded only
   when someone opens it. Any town in the US: "Will it snow in Denver this weekend?" */
(() => {
  const $ = UD.$, esc = UD.esc;
  // the AI (a Cloudflare Worker running Cloudflare's free Workers AI: worker/ask-worker.js). Empty = instant answers only.
  const AI_URL = UD.AI_URL ?? 'https://updraft-ai.updraftweather1.workers.dev/';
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

  let Fp = null;   // a forecast already on its way (the AI and the instant answer ask at the same moment)
  async function data(l) {
    if (F && F.loc === l && Date.now() - Fat < 10 * 60e3) return F;
    if (Fp && Fp.l === l) return Fp.p;
    const p = UD.forecast(l).then(x => { if (x) { x.loc = l; F = x; Fat = Date.now(); } Fp = null; return x; }, e => { Fp = null; throw e; });
    Fp = {l, p}; return p;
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
  // activities people plan around the weather (checked before plain rain/temperature questions)
  const ACTS = [
    {k: 'golf', re: /\bgolf/, n: 'golf'},
    {k: 'water', re: /\b(water(ing)? (the |my )?(lawn|grass|yard|garden|plants|flowers)|sprinkler|irrigat)/, n: 'watering'},
    {k: 'bbq', re: /\b(bbq|barbecue|grill|grilling|cookout|picnic|outdoor (party|wedding|event)|party outside|tailgat)/, n: 'a cookout'},
    {k: 'beach', re: /\b(beach|pool|swim|swimming|lake day|sunbath|lay out)/, n: 'the beach'},
    {k: 'mow', re: /\b(mow|mowing|cut (the |my )?grass|yard ?work|lawn work|rake|raking)\b/, n: 'yard work'},
    {k: 'wash', re: /\b(wash (the |my )?(car|truck)|car ?wash)\b/, n: 'washing the car'},
    {k: 'paint', re: /\b(paint(ing)?|stain(ing)?|roof(ing)?|pour(ing)? (concrete|a slab)|concrete|seal(ing)? (the )?(driveway|deck))\b/, n: 'that project'},
    {k: 'plant', re: /\b(plant(ing)?|garden(ing)?|seed(ing)?|fertiliz\w*|transplant)\b/, n: 'planting'},
    {k: 'boat', re: /\b(boat(ing)?|kayak\w*|canoe\w*|paddle\w*|sail(ing)?|jet ?ski\w*)\b/, n: 'boating'},
    {k: 'camp', re: /\b(camp(ing)?|tent)\b/, n: 'camping'},
    {k: 'hunt', re: /\b(hunt(ing)?|deer stand|duck season)\b/, n: 'hunting'},
    {k: 'run', re: /\b(run(ning)?|jog(ging)?|walk(ing)? (the dog)?|bike|biking|cycling|hike|hiking|outdoor workout|play outside|kids outside|park)\b/, n: 'being outside'}];
  function topic(t) {
    if (/^(hi|hello|hey|yo|howdy|sup|good (morning|evening|afternoon))\b/.test(t) && t.split(/\s+/).length <= 3) return 'hello';
    if (/\b(thank|thanks|thx|ty|appreciate)\b/.test(t)) return 'thanks';
    if (/\b(who are you|what are you|are you (a |an )?(bot|ai|real|person|human)|your name)\b/.test(t)) return 'about';
    if (/\b(accurate|accuracy|where.*(data|info)|your source|sources|how do you know)\b/.test(t)) return 'source';
    if (/\b(help|what can you)\b/.test(t)) return 'help';
    if (/\b(hurricanes?|tropical|named storms?|cyclones?)\b/.test(t)) return 'tropics';
    if (/\bmoon\b/.test(t)) return 'moon';
    if (/\b(air quality|aqi|smoke|smoky|haze|hazy|pollution|ozone|pollen|allerg\w*)\b/.test(t)) return 'aqi';
    if (/\b(lightning|thunder)\b/.test(t) && /\b(now|near|close|nearby|around|currently|striking)\b/.test(t)) return 'lightning';
    if (/\b(is it|it's|it is|are we)\s+(raining|storming|pouring|snowing|sprinkling|drizzling|getting rain)\b|\b(raining|snowing) (now|right now|outside|here)\b/.test(t)) return 'raining';
    if (/\bflood/.test(t)) return 'flood';
    if (/\b(tornado(es|s)?|warnings?|watch(es)?|advisor(y|ies)|alerts?|severe|dangerous)\b/.test(t)) return 'severe';
    if (/\b(storm|storms|stormy|thunder|lightning|hail)\b/.test(t)) return 'storms';
    if (/\b(road|roads|drive|driving|commute|travel|fly|flight|flying|airport|trip)\b/.test(t)) return 'travel';
    const a = ACTS.find(x => x.re.test(t)); if (a) return 'act:' + a.k;
    if (/\bwhich day\b|\b(best|nicest|prettiest|worst|wettest|driest|warmest|hottest|coldest|coolest)\b.*\b(day|days|week|weekend)\b/.test(t)) return 'bestday';
    if (/\b(freeze|frost|pipes|below freezing|cover (my |the )?plants|hard freeze)\b/.test(t) && !/freezing (rain|drizzle|fog)/.test(t)) return 'freeze';
    if (/\bhow (much|many inches)\b.*\bsnow|\bsnow\b.*\b(total|inches|accumulat\w*|stick)/.test(t)) return 'snowamt';
    if (/\bhow much\b.*\b(rain|precip)|\b(rain|precip\w*)\b.*\b(total|amount|inches)\b|\b(did we get|have we gotten|did it rain|has it rained|rained|so far)\b/.test(t)) return 'rainamt';
    if (/\b(snow|sleet|ice|icy|flurr\w*|blizzard|wintry|freezing rain)\b/.test(t)) return 'snow';
    if (/\b(rain|raining|umbrella|wet|shower|showers|drizzle|precip\w*|pour\w*|sprinkl\w*)\b/.test(t)) return /\b(when|what time|start|stop|end|until|how long|over)\b/.test(t) ? 'rainwhen' : 'rain';
    if (/\b(fog|foggy|visibility|misty)\b/.test(t)) return 'fog';
    if (/\b(sunny|sunshine|cloud|clouds|cloudy|overcast|clear (sky|skies)|stars|stargaz\w*|see the sun|gloomy)\b/.test(t)) return 'sky';
    if (/\b(wear|jacket|coat|shorts|sweater|dress|hoodie|layers|bundle up)\b/.test(t)) return 'wear';
    if (/\b(wind ?chill|heat index|feels? like|real ?feel)\b/.test(t)) return 'feels';
    if (/\b(warmer|colder|cooler|hotter|chillier)\b/.test(t)) return 'compare';
    if (/\b(wind|windy|gust|gusts|gusty|breez\w*)\b/.test(t)) return 'wind';
    if (/\b(humid|humidity|muggy|dew ?point|sticky)\b/.test(t)) return 'humid';
    if (/\b(pressure|barometer|barometric)\b/.test(t)) return 'pressure';
    if (/\b(uv|sunburn|sunscreen|tan)\b/.test(t)) return 'uv';
    if (/\b(sunrise|sunset|dark|daylight|sun (come|go|rise|set)|get light|get dark)\b/.test(t)) return 'sun';
    if (/\b(fish|fishing|bite|tide|tides|marine|surf)\b/.test(t)) return 'fish';
    if (/\b(radar|where.*rain|rain.*where)\b/.test(t)) return 'radar';
    if (/\b(hot|cold|warm|cool|chilly|temperature|degrees|high|low|freezing)\b/.test(t)) return 'temp';
    if (/\b(weather|forecast|outside|look like|going to be|like out|conditions|nice)\b/.test(t)) return 'summary';
    return null;
  }
  /* "at 3pm", "by noon", "tomorrow morning", "in 2 hours": a specific hour */
  function atHour(t) {
    let m = t.match(/\bin (\d{1,2}|an?|one|two|three|four|five|six|a couple(?: of)?) hours?\b/);
    if (m) { const n = {a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6}[m[1]] || (/couple/.test(m[1]) ? 2 : +m[1]); return {rel: n}; }
    if (/\bnoon\b/.test(t)) return {h: 12, label: 'noon'};
    if (/\bmidnight\b/.test(t)) return {h: 24, label: 'midnight'};
    m = t.match(/\b(?:at|by|around|about|before|after|until|til)\s+(\d{1,2})(?::(\d\d))?\s*(a\.?m\.?|p\.?m\.?)?(?!\s*(?:degrees|°|mph|%|inch))\b/) || t.match(/\b(\d{1,2})(?::(\d\d))?\s*(a\.?m\.?|p\.?m\.?)\b/);
    if (m && +m[1] >= 1 && +m[1] <= 12) { let h = +m[1] % 12; const ap = m[3] ? m[3][0] : null;
      if (ap === 'p') h += 12; else if (!ap && h >= 1 && h <= 6) h += 12;   // "at 3" = 3 PM
      return {h, label: null}; }
    if (/\bmorning\b/.test(t)) return {h: 8, label: 'morning', part: true};
    if (/\bafternoon\b/.test(t)) return {h: 15, label: 'afternoon', part: true};
    if (/\bevening\b/.test(t) && !/\bthis evening\b/.test(t)) return {h: 19, label: 'evening', part: true};
    return null;
  }
  /* everyday spellings people type */
  const tidy = t => t.toLowerCase().replace(/[’']/g, "'")
    .replace(/\b(tmrw|tmrow|tmr|tmw|tomoro|tomorow|tommorow|tommorrow|tomorrrow|2morrow|2moro)\b/g, 'tomorrow').replace(/\btonite\b/g, 'tonight')
    .replace(/\b(wknd|wkend)\b/g, 'weekend').replace(/\brn\b/g, 'right now').replace(/\bgonna\b/g, 'going to').replace(/\bwanna\b/g, 'want to')
    .replace(/\bwhats\b/g, "what's").replace(/\bhows\b/g, "how's").replace(/\btemps?\b/g, 'temperature').replace(/\bthru\b/g, 'through')
    .replace(/\bxmas\b/g, 'christmas').replace(/\bu\b/g, 'you').replace(/\bpls\b|\bplz\b/g, 'please').replace(/\s+/g, ' ').trim();
  // "in Denver", "for Miami, FL", "at 77001"
  const WHEN_TAIL = /\s+(?:(?:this|next|on|by|for|over the|later)\s+)?(?:today|tonight|tomorrow(?:\s+night)?|now|right now|morning|afternoon|evening|weekend|week|(?:mon|tues|wednes|thurs|fri|satur|sun)day(?:\s+night)?)\s*\??$/i;
  function placeIn(text) {
    for (let i = 0; i < 3 && WHEN_TAIL.test(text); i++) text = text.replace(WHEN_TAIL, '');   // "in Denver this weekend" -> "in Denver"
    const m = text.match(/\b(?:in|for|at|near|around)\s+([A-Za-z .'-]+(?:,\s*[A-Za-z]{2,})?|\d{5})\s*\??$/i) || (/\b(drive|driving|fly|flying|flight|trip|headed|heading|going|travel\w*)\b/i.test(text) && text.match(/\bto\s+([A-Za-z .'-]+(?:,\s*[A-Za-z]{2,})?|\d{5})\s*\??$/i));
    if (!m) return null;
    const p = m[1].trim(); if (/^(the |this |next |my |a |an )|^(today|tonight|tomorrow|morning|afternoon|evening|weekend|week|noon|midnight|night|home|work|school|the beach|the lake|me|us|here|you|it|there|town|my house|my area|outside)$/i.test(p) || /^\d{1,2}$/.test(p)) return null;
    // "good day for golf", "for camping", "for the game": an activity or occasion, not a town
    if (topic(tidy(p)) || /^(the )?(game|dinner|lunch|breakfast|church|practice|class|work|school|party|wedding|parade|walk|run|drive|trip|weekend trip|ride|outing|event)s?$/i.test(p)) return null;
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
  const tropics = async () => { const j = await UD.safe(UD.json('https://mapservices.weather.noaa.gov/tropical/rest/services/tropical/NHC_tropical_weather/MapServer/6/query?where=1%3D1&outFields=stormname,stormtype,maxwind&returnGeometry=false&f=json', {ttl: 900}));
    return [...new Map((j && j.features || []).map(f => [f.attributes.stormname, f.attributes])).values()]; };
  const OMQ = l => `latitude=${(+l.lat).toFixed(3)}&longitude=${(+l.lon).toFixed(3)}`;
  // extra Open-Meteo numbers the main forecast doesn't carry: past rain, snow, clouds, visibility, pressure, daylight
  const extra = L => UD.safe(UD.json(`https://api.open-meteo.com/v1/forecast?${OMQ(L)}&hourly=precipitation,snowfall,cloud_cover,visibility,pressure_msl&daily=precipitation_sum,snowfall_sum,sunshine_duration,daylight_duration,sunrise,sunset,temperature_2m_min&past_days=7&forecast_days=8&temperature_unit=fahrenheit&precipitation_unit=inch&wind_speed_unit=mph&timezone=auto`, {ttl: 900}));
  const aqiOf = L => UD.safe(UD.json(`https://air-quality-api.open-meteo.com/v1/air-quality?${OMQ(L)}&current=us_aqi,pm2_5,ozone&hourly=us_aqi&forecast_days=2&timezone=auto`, {ttl: 900}));
  const ts = (x, s) => UD.omTime(s, x.utc_offset_seconds).getTime();
  // every hour Open-Meteo has (8 days), as plain records
  function hours(f) {
    const o = f.om; if (!o) return [];
    if (f._hrs) return f._hrs;
    const H = o.hourly;
    return (f._hrs = H.time.map((t, i) => ({t: ts(o, t), temp: H.temperature_2m[i], feels: H.apparent_temperature[i], pop: H.precipitation_probability[i] || 0, qpf: H.precipitation[i] || 0,
      code: H.weather_code[i], day: !!H.is_day[i], wind: H.wind_speed_10m[i], gust: H.wind_gusts_10m[i], dir: UD.compass(H.wind_direction_10m[i])})));
  }
  const nearestHour = (list, t) => list.reduce((b, h) => !b || Math.abs(h.t - t) < Math.abs(b.t - t) ? h : b, null);
  const mph = s => Math.max(0, ...String(s || '').match(/\d+/g)?.map(Number) || [0]);   // "10 to 20 mph" -> 20
  // the start of a local calendar day, n days from today
  function dayStart(f, n) {
    const o = f.om ? f.om.utc_offset_seconds : 0, today = UD.ymd(Date.now(), f.tz);
    return Date.parse(today + 'T00:00:00Z') - o * 1000 + n * 864e5;
  }
  const dayIndex = (f, w) => !w ? 0 : w.day != null ? w.day : w.dow != null ? ((w.dow - new Date(UD.ymd(Date.now(), f.tz) + 'T12:00:00Z').getUTCDay() + 7) % 7) : w.weekend ? ((6 - new Date(UD.ymd(Date.now(), f.tz) + 'T12:00:00Z').getUTCDay() + 7) % 7) : 0;
  function moon(d = new Date()) {
    const syn = 29.530588853, age = (((d - Date.UTC(2000, 0, 6, 18, 14)) / 864e5) % syn + syn) % syn;
    const k = Math.floor(age / syn * 8 + .5) % 8;
    return {age, name: ['New moon', 'Waxing crescent', 'First quarter', 'Waxing gibbous', 'Full moon', 'Waning gibbous', 'Last quarter', 'Waning crescent'][k],
      icon: ['🌑', '🌒', '🌓', '🌔', '🌕', '🌖', '🌗', '🌘'][k], lit: Math.round((1 - Math.cos(2 * Math.PI * age / syn)) / 2 * 100),
      toFull: ((14.765 - age) + syn) % syn, toNew: (syn - age) % syn};
  }
  const AQI = v => v <= 50 ? ['Good', 'fine for everyone'] : v <= 100 ? ['Moderate', 'fine for most people; unusually sensitive people may want to take it easy outdoors'] : v <= 150 ? ['Unhealthy for sensitive groups', 'people with asthma, heart or lung conditions, kids and older adults should cut back on long or hard activity outside'] : v <= 200 ? ['Unhealthy', 'everyone should cut back on long or hard activity outside'] : v <= 300 ? ['Very unhealthy', 'avoid hard activity outside; stay indoors if you can'] : ['Hazardous', 'stay indoors with windows closed'];
  const span = (a, b, tz) => `${UD.time(a, tz).replace(':00', '')}–${UD.time(b, tz).replace(':00', '')}`;
  // the longest dry, calm stretch of daylight hours in a list
  function stretch(list, ok) {
    let best = null, cur = null;
    for (const h of list) { if (ok(h)) { cur = cur ? {a: cur.a, b: h.t + 3600e3, n: cur.n + 1} : {a: h.t, b: h.t + 3600e3, n: 1}; if (!best || cur.n > best.n) best = cur; } else cur = null; }
    return best;
  }

  let last = null;   // the previous question's topic and day, for follow-ups ("what about Saturday?")
  // "in Denver", "back home": switch place; returns a message if the place can't be found
  async function resolvePlace(text) {
    const t = tidy(text), other = placeIn(text);
    if (other) { const g = await geocode(other); if (!g) return `I couldn't find "${esc(other)}". Try a town and state, like <b>Austin, TX</b>, or a ZIP code.`; place = g; setWhere(); }
    else if (/\b(here|my place|back|home)\b/.test(t) && place !== UD.loc) { place = UD.loc; setWhere(); }
    return null;
  }
  async function answer(text) {
    const t = tidy(text);
    const other = placeIn(text);
    const miss = await resolvePlace(text); if (miss) return [miss];
    let tp = topic(t), w = when(t), unsure = false;
    const hr = atHour(t), follow = /^(and|what about|how about|what of|ok(ay)?,? (and|what about)|also|then|same for)\b/.test(t);
    if (!tp && last && (follow || w || hr || other)) tp = last.tp;
    if (!w && last && (follow || (other && !topic(t)) || (hr && hr.part && !topic(t)))) w = last.w;
    if (!tp && (w || hr || other)) tp = 'summary';
    if (!tp && t.length > 3 && !/\b(help|what can you)\b/.test(t)) { tp = 'summary'; unsure = true; }
    if (tp && !['hello', 'thanks', 'about', 'source', 'help'].includes(tp)) last = {tp, w};
    if (tp === 'thanks') return [`You're welcome! Stay safe out there. ☀️`, ['Will it rain tomorrow?', 'Any storms coming?']];
    if (tp === 'about') return [`I'm <b>Ask Updraft</b>, the weather assistant built into this site. I answer from live data: the National Weather Service forecast and alerts, radar, the Storm Prediction Center and the hurricane center. Ask about rain, storms, temperatures, what to wear, plans like golf or a cookout, or anywhere in the US.`, ['What can you do?', 'Will it rain tomorrow?']];
    if (tp === 'source') return [`Forecasts and alerts come from the <b>National Weather Service</b>; radar from NOAA; severe outlooks from the Storm Prediction Center; hurricanes from the National Hurricane Center; hourly details, air quality and past rain from Open-Meteo. Forecasts are best for the next 2–3 days and less certain after that. For warnings, always follow the NWS and local officials.`];
    if (tp === 'moon') { const m = moon(), d = x => x < 1.5 ? (x < .5 ? 'tonight' : 'tomorrow') : `in ${Math.round(x)} days`;
      return [`${m.icon} <b>${m.name}</b> tonight, ${m.lit}% lit. ${m.name === 'Full moon' ? '' : `Next full moon ${d(m.toFull)}`}${m.name === 'New moon' ? '' : `${m.name === 'Full moon' ? 'Next' : ', next'} new moon ${d(m.toNew)}`}.`, ['Clear skies tonight?', 'When is sunset?']]; }
    if (tp === 'hello') return [`Hi! I can tell you about the weather ${UD.chosen ? 'in <b>' + esc(UD.label(place)) + '</b>' : 'anywhere in the US'}. Ask about rain, temperatures, storms, wind, what to wear, hurricanes or fishing.`, ['Will it rain tomorrow?', 'Any storms coming?', 'What should I wear today?']];
    if (tp === 'help' || !tp) return [`Ask me things like:<br>• Will it rain at 3pm? When will it stop?<br>• How cold tonight? Will it freeze this week?<br>• Any storms or lightning near me?<br>• Good day for golf / a cookout / mowing?<br>• How much rain did we get yesterday?<br>• Air quality, fog, sunset, the moon<br>• The weather in Denver this weekend`, ['Will it rain tomorrow?', 'Good day for golf?', 'Any alerts right now?']];
    if (!UD.chosen && place === UD.loc && !other && tp !== 'tropics') return [`Which place do you mean? Ask with a town (like <b>“Will it rain in Tulsa tomorrow?”</b>) or set your place on the ${link('index.html', 'home page')}.`];
    const L = place;
    if (tp === 'tropics') {
      const s = await tropics();
      return [s.length ? `There ${s.length > 1 ? 'are' : 'is'} <b>${s.length} active tropical system${s.length > 1 ? 's' : ''}</b>: ${s.map(x => `${esc(x.stormtype || '')} ${esc(x.stormname)}`.trim()).join(', ')}. See the cones and the 7-day outlook in the ${link('hurricane.html', 'hurricane center')}.`
        : `No active tropical storms or hurricanes right now. The ${link('hurricane.html', 'hurricane center')} shows the 7-day outlook for new development.`, ['Any alerts right now?', 'Will it rain this week?']];
    }
    if (tp === 'severe' || tp === 'storms') {
      const [a, o] = await Promise.all([UD.safe(UD.alerts(L), []), UD.safe(UD.spc(L))]);
      const out = [];
      const warn = (a || []).filter(x => /warning|emergency/i.test(x.event)), watch = (a || []).filter(x => /(tornado|severe thunderstorm) watch/i.test(x.event)), adv = (a || []).filter(x => !/warning|emergency|(tornado|severe thunderstorm) watch/i.test(x.event));
      if (warn.length) out.push(`⚠️ <b>${esc(warn.map(x => x.event).join(', '))}</b> in effect for ${esc(UD.label(L))}. ${esc(warn[0].headline || '')} ${link('severe.html', 'What to do →')}`);
      else if (watch.length) out.push(`A <b>${esc(watch[0].event)}</b> is in effect: conditions could produce severe storms. Stay alert and have a way to get warnings. ${link('severe.html', 'Details →')}`);
      else if (adv.length) out.push(`No storm watches or warnings, but there's a <b>${esc(adv.map(x => x.event).join(', '))}</b> in effect. ${link('severe.html', 'Details →')}`);
      else out.push(`No watches or warnings for ${esc(UD.label(L))} right now.`);
      if (o) { const d = o.days, risk = d.find(x => x.level >= 1);
        out.push(risk ? `The Storm Prediction Center has a <b>${esc(risk.name)} risk (level ${risk.level} of 5)</b> ${risk.day === 1 ? 'today' : risk.day === 2 ? 'tomorrow' : 'in 3 days'}: ${esc(risk.desc.toLowerCase())}.${risk.day === 1 && (o.torn || o.wind || o.hail) ? ` Odds within 25 miles: tornado ${o.torn}%, damaging wind ${o.wind}%, hail ${o.hail}%.` : ''}`
          : d[0].level === 0 ? 'Thunderstorms are possible today, but no severe weather is expected.' : 'No severe weather is expected in the next 3 days.'); }
      return [out.join('<br><br>'), ['Will it rain tomorrow?', 'Show me the radar', 'How windy is it?']];
    }
    if (tp === 'raining') {
      const [n, zap] = await Promise.all([UD.safe(UD.nowcast(L)), UD.safe(UD.lightningNear(L), false)]);
      if (!n) return [`I can't reach the radar right now. ${link('radar.html?' + UD.locQuery(L), 'Open the live radar →')}`];
      return [`${esc(n.text)} in ${esc(L.name)}.${zap ? ' ⚡ <b>Lightning within about 10 miles</b>: head indoors.' : ''} ${link('radar.html?' + UD.locQuery(L), 'Live radar →')}`, ['When will it stop?', 'Any storms coming?']];
    }
    if (tp === 'lightning') {
      const zap = await UD.safe(UD.lightningNear(L), null);
      return [zap == null ? `I can't reach the lightning data right now. ${link('radar.html?' + UD.locQuery(L), 'Check the radar →')}`
        : zap ? `⚡ <b>Yes, lightning has struck within about 10 miles of ${esc(L.name)} in the last 15 minutes.</b> Get inside a building or a hard-topped car and wait 30 minutes after the last thunder.`
        : `No lightning within about 10 miles of ${esc(L.name)} in the last 15 minutes. If you hear thunder, you're close enough to be struck, so head in.`, ['Any storms coming?', 'Is it raining right now?']];
    }
    if (tp === 'aqi') {
      const a = await aqiOf(L); const v = a && a.current && a.current.us_aqi;
      if (v == null) return ['Air quality data is unavailable right now. Try again in a few minutes.'];
      const [cat, adv] = AQI(v), tom = a.hourly ? Math.max(...a.hourly.us_aqi.slice(24, 48).filter(x => x != null)) : null;
      return [`Air quality in ${esc(L.name)} is <b>${cat}</b> (AQI ${Math.round(v)}): ${adv}.${isFinite(tom) && tom > 0 ? ` Tomorrow should peak around ${Math.round(tom)} (${AQI(tom)[0].toLowerCase()}).` : ''}${/pollen|allerg/.test(t) ? ' Pollen counts aren\'t available here yet; check a local allergy report for those.' : ''}`];
    }
    if (tp === 'flood') {
      const [a, f] = await Promise.all([UD.safe(UD.alerts(L), []), data(L)]);
      const fl = (a || []).filter(x => /flood/i.test(x.event)), r48 = f && f.qpfBetween(Date.now(), Date.now() + 48 * 3600e3);
      return [`${fl.length ? `⚠️ <b>${esc(fl.map(x => x.event).join(', '))}</b> in effect for ${esc(UD.label(L))}. Never drive through water over the road: turn around, don't drown. ${link('severe.html', 'Details →')}` : `No flood watches or warnings for ${esc(UD.label(L))} right now.`} ${r48 != null ? `Rain in the next 48 hours: ${inch(r48)}.` : ''}`, ['How much rain did we get?', 'When will the rain start?']];
    }
    if (tp === 'radar') return [`Here's the ${link('radar.html?' + UD.locQuery(L), 'live radar for ' + UD.label(L))}, with every storm's path and when it reaches you.`, ['Any storms coming?', 'When will the rain start?']];
    if (tp === 'fish') return [`The ${link('fishing.html?' + UD.locQuery(L), 'fishing page')} has today's best bite windows, the 7-day outlook, tides, marine forecasts and river levels for ${esc(UD.label(L))}.`, ['How windy is it tomorrow?', 'Will it rain this weekend?']];

    const f = await data(L);
    if (!f || !f.daily.length) return ['The forecast is unavailable right now. Try again in a minute.'];
    const days = pickDays(f, w), d0 = days[0];
    const c = f.current, tz = f.tz;
    const lead = unsure ? `I'm best with weather questions, so here's what's going on in ${esc(L.name)}. ` : '';
    const dword = n => n === 0 ? 'today' : n === 1 ? 'tomorrow' : UD.dayName(dayStart(f, n) + 12 * 3600e3, tz, {weekday: 'long'});
    const wmo = code => UD.wmoText(code);

    // a specific hour or part of the day
    if (hr && ['rain', 'snow', 'temp', 'feels', 'wind', 'summary', 'sky', 'wear', 'fog', 'humid'].includes(tp)) {
      const H = hours(f), n = dayIndex(f, w);
      if (hr.part) {
        const a = dayStart(f, n) + (hr.label === 'morning' ? 6 : hr.label === 'afternoon' ? 12 : 17) * 3600e3, b = a + (hr.label === 'evening' ? 5 : 6) * 3600e3;
        const R = H.filter(h => h.t >= Math.max(a, Date.now() - 3600e3) && h.t < b);
        if (!R.length) return [`That ${hr.label} has already passed or is beyond the forecast. Try “tomorrow ${hr.label}”.`];
        const t0 = R[0].temp, t1 = R[R.length - 1].temp, pmax = Math.max(...R.map(h => h.pop)), g = Math.max(...R.map(h => h.gust || 0));
        const lbl = (n === 0 ? 'This ' : dword(n)[0].toUpperCase() + dword(n).slice(1) + ' ') + hr.label;
        return [`<b>${esc(lbl)}:</b> ${deg(t0)}${Math.abs(t1 - t0) >= 3 ? ` ${t1 > t0 ? 'warming' : 'cooling'} to ${deg(t1)}` : ''}, ${esc(wmo(R[Math.floor(R.length / 2)].code).toLowerCase())}, ${pmax >= 20 ? `<b>${pct(pmax)}</b> chance of rain` : 'dry'}${g >= 20 ? `, gusts to ${Math.round(g)} mph` : ''}.`, ['What about the afternoon?', 'Will it rain tomorrow?']];
      }
      const T = hr.rel ? Date.now() + hr.rel * 3600e3 : (() => { let x = dayStart(f, n) + hr.h * 3600e3; if (!w && x < Date.now() - 1800e3) x += 864e5; return x; })();
      const h = nearestHour(H, T);
      if (!h || Math.abs(h.t - T) > 2 * 3600e3) return ['That time is beyond the forecast. I can see about a week ahead.'];
      const nd = Math.round((dayStart(f, 0) <= h.t ? Math.floor((h.t - dayStart(f, 0)) / 864e5) : 0));
      const lbl = `${UD.time(h.t, tz).replace(':00', '')} ${dword(nd)}`;
      const rain = `${pct(h.pop)} chance of ${h.temp <= 32 ? 'snow or ice' : 'rain'}${h.qpf >= .01 ? ` (about ${h.qpf.toFixed(2).replace(/^0/, '')}")` : ''}`;
      const temp = `${deg(h.temp)}${h.feels != null && Math.abs(h.feels - h.temp) >= 3 ? ` (feels like ${deg(h.feels)})` : ''}`, wind = `wind ${h.dir} ${Math.round(h.wind)} mph${h.gust >= h.wind + 8 ? `, gusts ${Math.round(h.gust)}` : ''}`;
      const parts = tp === 'rain' || tp === 'snow' ? [rain, temp, esc(wmo(h.code).toLowerCase())] : tp === 'wind' ? [wind, temp] : tp === 'temp' || tp === 'feels' || tp === 'wear' ? [temp, esc(wmo(h.code).toLowerCase()), rain] : [temp, esc(wmo(h.code).toLowerCase()), rain, wind];
      return [`<b>At ${esc(lbl)}:</b> ${parts.join(', ')}.`, ['What about tomorrow?', 'When will the rain start?']];
    }

    // plans: golf, cookouts, the beach, yard work …
    if (tp.startsWith('act:')) {
      const k = tp.slice(4), A = ACTS.find(x => x.k === k), H = hours(f);
      const hrNow = +new Intl.DateTimeFormat('en-US', {hour: 'numeric', hourCycle: 'h23', timeZone: tz}).format(new Date());
      const n = w ? dayIndex(f, w) : hrNow >= 18 ? 1 : 0, a = dayStart(f, n);
      const D = H.filter(h => h.t >= a + 7 * 3600e3 && h.t < a + 20 * 3600e3 && h.t >= Date.now() - 3600e3);
      if (!D.length) return ['That day is beyond the forecast. I can see about a week ahead.'];
      const X = ['mow', 'water', 'plant'].includes(k) ? await extra(L) : null;
      const maxPop = Math.max(...D.map(h => h.pop)), hi = Math.max(...D.map(h => h.temp)), lo = Math.min(...D.map(h => h.temp)), gust = Math.max(...D.map(h => h.gust || 0)), wind = Math.max(...D.map(h => h.wind || 0));
      const storms = D.some(h => h.code >= 95), feels = Math.max(...D.map(h => h.feels ?? h.temp)), day = dword(n);
      const bad = [], meh = [];
      if (storms) bad.push('thunderstorms possible');
      if (maxPop >= 60) bad.push(`rain likely (${maxPop}%)`); else if (maxPop >= 30) meh.push(`a chance of showers (${maxPop}%)`);
      if (k === 'water') {
        const di = X ? X.daily.time.indexOf(UD.ymd(Date.now(), tz)) : -1, past = di > 0 ? X.daily.precipitation_sum.slice(Math.max(0, di - 3), di + 1).reduce((s, v) => s + (v || 0), 0) : null;
        const next = f.qpfBetween(Date.now(), Date.now() + 48 * 3600e3) || 0, tot = (past || 0) + next;
        return [tot >= .5 ? `💧 <b>Skip watering.</b> ${past != null ? `About ${past.toFixed(2).replace(/^0/, '')}" fell in the last few days` : 'Rain has been around'}${next >= .05 ? ` and ${inch(next)} more is expected in the next 2 days` : ''}.`
          : tot >= .25 ? `💧 <b>Probably skip it.</b> ${past != null ? `${past.toFixed(2).replace(/^0/, '')}" in the last few days` : ''}${next >= .05 ? `, ${inch(next)} coming` : ''}: lawns need about an inch a week, so check the soil first.`
          : `💧 <b>Yes, water.</b> ${past != null ? `Only ${past < .01 ? 'a trace' : past.toFixed(2).replace(/^0/, '') + '"'} of rain in the last few days` : 'Little recent rain'} and ${next >= .05 ? inch(next) : 'little'} expected in the next 2 days. Early morning is best.`];
      }
      if (k === 'beach') { if (hi < 78) meh.push(`on the cool side (high ${deg(hi)})`); const al = await UD.safe(UD.alerts(L), []); if ((al || []).some(x => /rip current|beach hazard/i.test(x.event))) bad.push('rip current risk is high: swim near a lifeguard or stay out'); }
      if (k === 'boat') { if (wind >= 18 || gust >= 28) bad.push(`windy and choppy (gusts to ${Math.round(gust)} mph)`); else if (wind >= 12 || gust >= 20) meh.push(`breezy (gusts to ${Math.round(gust)} mph)`); }
      else if (gust >= 35) bad.push(`strong gusts to ${Math.round(gust)} mph`); else if (gust >= 25) meh.push(`gusty (to ${Math.round(gust)} mph)`);
      if (k === 'wash') { const soon = f.daily.slice(n, n + 3).filter(d => (d.pop || 0) >= 40); if (soon.length) meh.push(`rain ${soon.map(d => esc(dayLabel(d, f))).join(' and ')} would undo it`); }
      if (k === 'paint') { if (lo < 50) bad.push(`too cool for most paint and sealers (${deg(lo)}; most need 50° and up)`); const nx = H.filter(h => h.t >= a + 7 * 3600e3 && h.t < a + 31 * 3600e3); if (nx.some(h => h.pop >= 40)) bad.push('rain within 24 hours, before it can cure'); if (wind >= 15) meh.push('windy for spraying'); }
      if (k === 'plant') { const fr = f.daily.slice(n, n + 7).find(d => d.lo != null && d.lo <= 34); if (fr) bad.push(`frost or freeze ${esc(dayLabel(fr, f))} night (low ${deg(fr.lo)}): wait or be ready to cover`); }
      if (k === 'mow' && X) { const now = Date.now(), wetHrs = X.hourly.time.map((s, i) => [ts(X, s), X.hourly.precipitation[i] || 0]).filter(([x]) => x > now - 12 * 3600e3 && x <= now).reduce((s, [, v]) => s + v, 0); if (n === 0 && wetHrs >= .1) meh.push(`the grass may still be wet (${wetHrs.toFixed(2).replace(/^0/, '')}" in the last 12 hours)`); }
      if (k === 'camp') { const nl = f.daily.find(d => UD.ymd(d.date, tz) === UD.ymd(a + 12 * 3600e3, tz)); if (nl && nl.lo != null && nl.lo < 40) meh.push(`a cold night (low ${deg(nl.lo)})`); }
      if (feels >= 100) bad.push(`dangerous heat (feels like ${deg(feels)})`); else if (feels >= 92) meh.push(`hot (feels like ${deg(feels)}): go early or late, bring water`);
      if (hi < 40 && !['hunt', 'plant'].includes(k)) meh.push(`cold (high only ${deg(hi)})`);
      const best = stretch(D, h => h.pop < 25 && (h.gust || 0) < (k === 'boat' ? 20 : 28) && h.code < 95);
      const v = bad.length ? ['🚫', 'Not a great day'] : meh.length ? ['🤔', 'Doable, with a catch'] : ['✅', 'Looks good'];
      const why = [...bad, ...meh];
      return [`${v[0]} <b>${v[1]}</b> for ${esc(A.n)} ${esc(day)}: ${why.length ? why.join('; ') : `${deg(hi)}, ${maxPop < 15 ? 'dry' : `only ${maxPop}% chance of rain`}, ${gust < 15 ? 'light wind' : `gusts to ${Math.round(gust)} mph`}`}.${(bad.length || meh.length) && best && best.n >= 2 ? ` Best window: <b>${span(best.a, best.b, tz)}</b>.` : ''}${k === 'boat' ? ` ${link('fishing.html?' + UD.locQuery(L), 'Marine forecast →')}` : ''}`,
        [n === 0 ? 'What about tomorrow?' : 'What about today?', 'Which day is best this week?']];
    }

    if (tp === 'travel') {
      const H = hours(f), n = w ? dayIndex(f, w) : 0, a = Math.max(dayStart(f, n), Date.now() - 3600e3), D = H.filter(h => h.t >= a && h.t < dayStart(f, n) + 864e5);
      const [al, X] = await Promise.all([UD.safe(UD.alerts(L), []), extra(L)]);
      const why = [];
      const rel = (al || []).filter(x => /winter|ice|snow|blizzard|fog|wind|flood|storm|tornado|hurricane|dust/i.test(x.event)); if (rel.length) why.push(`⚠️ <b>${esc(rel.map(x => x.event).join(', '))}</b>`);
      if (D.some(h => h.temp <= 33 && h.pop >= 30)) why.push('<b>icy roads possible</b> (freezing temperatures with precipitation)');
      if (D.some(h => h.code >= 95)) why.push('thunderstorms');
      const q = D.reduce((s, h) => s + h.qpf, 0); if (q >= .5) why.push(`heavy rain (${inch(q)})`); else if (D.some(h => h.pop >= 50)) why.push('rain: slower roads, wet visibility');
      if (X) { const vis = X.hourly.time.map((s, i) => [ts(X, s), X.hourly.visibility[i]]).filter(([x, v]) => x >= a && x < dayStart(f, n) + 864e5 && v != null); const low = vis.filter(([, v]) => v < 1609);
        if (low.length) why.push(`fog (visibility under a mile around ${UD.time(low[0][0], tz).replace(':00', '')})`); }
      const g = Math.max(0, ...D.map(h => h.gust || 0)); if (g >= 40) why.push(`strong crosswinds (gusts to ${Math.round(g)} mph)`);
      return [why.length ? `For travel ${esc(dword(n))} around ${esc(L.name)}: ${why.join('; ')}. Allow extra time${/fly|flight|airport/.test(t) ? ' and check your flight status with the airline' : ''}.`
        : `🚗 No weather trouble expected for travel ${esc(dword(n))} around ${esc(L.name)}: no ice, fog or storms in the forecast.${/fly|flight|airport/.test(t) ? ' Check your flight status with the airline too, since delays elsewhere can ripple.' : ''}`, ['Any alerts right now?', 'Will it rain tomorrow?']];
    }

    if (tp === 'rainamt' || tp === 'snowamt') {
      const X = await extra(L), snow = tp === 'snowamt';
      const past = /\b(did|got|gotten|rained|snowed|fell|yesterday|last|so far|past|has it)\b/.test(t);
      if (X && past) {
        const di = X.daily.time.indexOf(UD.ymd(Date.now(), tz)), now = Date.now(), key = snow ? 'snowfall' : 'precipitation';
        const today = X.hourly.time.map((s, i) => [ts(X, s), X.hourly[key][i] || 0]).filter(([x]) => x >= dayStart(f, 0) && x <= now).reduce((s, [, v]) => s + v, 0);
        const S = snow ? X.daily.snowfall_sum : X.daily.precipitation_sum, y = di > 0 ? S[di - 1] || 0 : null, wk = di > 0 ? S.slice(Math.max(0, di - 7), di).reduce((s, v) => s + (v || 0), 0) + today : null;
        const fm = v => v < .01 ? 'none' : `${v.toFixed(2).replace(/^0/, '')}"`;
        const which = /yesterday|last night/.test(t) ? `Yesterday: <b>${fm(y)}</b>.` : /week|7 days|past few/.test(t) ? `Last 7 days: <b>${fm(wk)}</b>.` : `Today so far: <b>${fm(today)}</b>. Yesterday: ${fm(y)}. Last 7 days: ${fm(wk)}.`;
        return [`${snow ? 'Snowfall' : 'Rainfall'} in ${esc(L.name)}: ${which} <small>(estimated from radar and models)</small>${snow ? '' : ` ${link('rain.html', 'Rain gauges and totals →')}`}`, ['Will it rain tomorrow?', 'How much rain this week?']];
      }
      const list = w ? days : f.daily.slice(0, 3);
      if (snow) { if (!X) return ['Snow totals are unavailable right now.'];
        const rows = list.map(d => { const i = X.daily.time.indexOf(UD.ymd(d.date, tz)); return [d, i >= 0 ? X.daily.snowfall_sum[i] || 0 : 0]; });
        const tot = rows.reduce((s, [, v]) => s + v, 0);
        return [tot < .1 ? `No accumulating snow in the forecast for ${esc(L.name)} ${esc(w ? w.label : 'the next few days')}.` : rows.filter(([, v]) => v >= .1).map(([d, v]) => `<b>${esc(dayLabel(d, f))}:</b> about ${v.toFixed(1)}" of snow`).join('<br>') + `<br><small>Snow totals shift a lot as storms get closer.</small>`]; }
      const tot = list.reduce((s, d) => s + (d.qpf || 0), 0);
      return [list.length > 1 ? `${list.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${inch(d.qpf)}`).join('<br>')}<br>Total: <b>${inch(tot)}</b>.` : `<b>${esc(dayLabel(list[0], f))}:</b> ${inch(list[0].qpf)} (${pct(list[0].pop)} chance).`, ['How much rain did we get?', 'When will the rain start?']];
    }

    if (tp === 'freeze') {
      const nights = f.daily.filter(d => d.lo != null).slice(0, 7), fz = nights.find(d => d.lo <= 32), fr = nights.find(d => d.lo <= 36), min = nights.reduce((m, d) => d.lo < m.lo ? d : m, nights[0]);
      return [fz ? `🥶 <b>Yes: ${esc(dayLabel(fz, f))} night</b>, low ${deg(fz.lo)}${fz.lo <= 25 ? ' (a hard freeze)' : ''}. Protect pipes, plants and pets.${nights.filter(d => d.lo <= 32).length > 1 ? ` Freezing nights: ${nights.filter(d => d.lo <= 32).map(d => `${esc(dayLabel(d, f))} (${deg(d.lo)})`).join(', ')}.` : ''}`
        : fr ? `No freeze expected, but <b>frost is possible ${esc(dayLabel(fr, f))} night</b> (low ${deg(fr.lo)}). Cover tender plants.`
        : `No freeze or frost in the next 7 days. The coldest night is ${esc(dayLabel(min, f))} at ${deg(min.lo)}.`, ['How cold tonight?', 'Will it snow?']];
    }
    if (tp === 'bestday') {
      const D = f.daily.filter(d => d.hi != null).slice(0, 7), sc = d => 100 - (d.pop || 0) - Math.abs(d.hi - 75) * 1.3 - Math.max(0, mph(d.wind) - 15) * 2;
      const pick = (fn, rev) => D.reduce((b, d) => (rev ? fn(d) < fn(b) : fn(d) > fn(b)) ? d : b, D[0]);
      const r = /worst/.test(t) ? ['worst', pick(sc, true), d => `${pct(d.pop)} chance of rain, high ${deg(d.hi)}`] : /wettest/.test(t) ? ['wettest', pick(d => d.pop || 0), d => `${pct(d.pop)} chance of rain, ${inch(d.qpf)}`]
        : /driest/.test(t) ? ['driest', pick(d => -(d.pop || 0)), d => `${pct(d.pop)} chance of rain`] : /warmest|hottest/.test(t) ? ['warmest', pick(d => d.hi), d => `high ${deg(d.hi)}`]
        : /coldest|coolest/.test(t) ? ['coldest', pick(d => -(d.lo ?? d.hi)), d => `low ${deg(d.lo)}, high ${deg(d.hi)}`] : ['nicest', pick(sc), d => `high ${deg(d.hi)}, ${pct(d.pop)} chance of rain`];
      return [`The ${r[0]} day looks like <b>${esc(dayLabel(r[1], f))}</b>: ${r[2](r[1])}. ${esc(r[1].cond)}.`, ['What about the weekend?', 'Good day for golf?']];
    }
    if (tp === 'compare') {
      const n = w ? dayIndex(f, w) : 1, D = f.daily.filter(d => d.hi != null), a = D[0], b = D.find(d => UD.ymd(d.date, tz) === UD.ymd(dayStart(f, n) + 12 * 3600e3, tz)) || D[1];
      if (!a || !b || a === b) return ['I need two days to compare. Try “Will tomorrow be warmer than today?”'];
      const dlt = Math.round(b.hi - a.hi);
      return [`${esc(dayLabel(b, f))} will be ${Math.abs(dlt) <= 2 ? '<b>about the same</b> as' : `<b>${Math.abs(dlt)}° ${dlt > 0 ? 'warmer' : 'cooler'}</b> than`} ${esc(dayLabel(a, f).toLowerCase())}: high ${deg(b.hi)} vs ${deg(a.hi)}.${b.lo != null && a.lo != null && Math.abs(b.lo - a.lo) >= 5 ? ` Nights ${b.lo > a.lo ? 'warmer' : 'colder'} too (${deg(b.lo)}).` : ''}`];
    }
    if (tp === 'fog' || tp === 'sky' || tp === 'pressure' || tp === 'sun') {
      const X = await extra(L);
      if (!X) return ['That data is unavailable right now. Try again in a minute.'];
      const XH = X.hourly.time.map((s, i) => ({t: ts(X, s), cc: X.hourly.cloud_cover[i], vis: X.hourly.visibility[i], p: X.hourly.pressure_msl[i]}));
      const n = w ? dayIndex(f, w) : 0, di = X.daily.time.indexOf(UD.ymd(dayStart(f, n) + 12 * 3600e3, tz));
      if (tp === 'fog') { const R = XH.filter(h => h.t >= Date.now() - 3600e3 && h.t < Date.now() + 24 * 3600e3 && h.vis != null), low = R.filter(h => h.vis < 1609);
        const cur = f.om && f.om.current && f.om.current.visibility;
        return [`${cur != null ? `Visibility now: about <b>${Math.min(10, cur / 1609).toFixed(cur < 1609 ? 1 : 0)} miles</b>. ` : ''}${low.length ? `🌫️ <b>Fog likely</b> around ${span(low[0].t, low[low.length - 1].t + 3600e3, tz)}, with visibility under a mile. Use low beams and leave extra room.` : 'No dense fog expected in the next 24 hours.'}`]; }
      if (tp === 'pressure') { const now = Date.now(), cur = nearestHour(XH, now), ago = nearestHour(XH, now - 3 * 3600e3);
        if (!cur || cur.p == null) return ['Pressure data is unavailable right now.'];
        const d = cur.p - (ago && ago.p != null ? ago.p : cur.p);
        return [`Pressure is <b>${(cur.p * .02953).toFixed(2)} inHg</b> (${Math.round(cur.p)} mb) and ${Math.abs(d) < .6 ? 'steady' : d > 0 ? '<b>rising</b>: usually fair, drier weather ahead' : '<b>falling</b>: often a sign of a front or storm on the way'}.`]; }
      if (tp === 'sun') { if (di < 0) return ['Sun times are unavailable for that day.'];
        const sr = UD.omTime(X.daily.sunrise[di], X.utc_offset_seconds), ss = UD.omTime(X.daily.sunset[di], X.utc_offset_seconds), dl = X.daily.daylight_duration[di] / 3600, prev = di > 0 ? X.daily.daylight_duration[di - 1] / 60 : null;
        return [`${esc(dword(n)[0].toUpperCase() + dword(n).slice(1))} in ${esc(L.name)}: sunrise <b>${UD.time(sr, tz)}</b>, sunset <b>${UD.time(ss, tz)}</b>. ${Math.floor(dl)} h ${Math.round(dl % 1 * 60)} min of daylight${prev != null ? `, ${Math.abs(Math.round(dl * 60 - prev)) < 1 ? 'about the same as the day before' : `${Math.abs(Math.round(dl * 60 - prev))} min ${dl * 60 > prev ? 'more' : 'less'} than the day before`}` : ''}.`, ['Clear skies tonight?', 'What phase is the moon?']]; }
      // sky: clouds and sunshine
      const night = /\b(tonight|stars|stargaz\w*|night)\b/.test(t), a = dayStart(f, n) + (night ? 20 : 8) * 3600e3, b = a + (night ? 9 : 10) * 3600e3;
      const R = XH.filter(h => h.t >= Math.max(a, Date.now() - 3600e3) && h.t < b && h.cc != null), avg = R.length ? R.reduce((s, h) => s + h.cc, 0) / R.length : null;
      if (avg == null) return ['Cloud data is unavailable for that time.'];
      const word = avg < 15 ? (night ? 'clear' : 'sunny') : avg < 40 ? (night ? 'mostly clear' : 'mostly sunny') : avg < 70 ? 'partly cloudy' : avg < 90 ? 'mostly cloudy' : 'cloudy';
      const sun = !night && di >= 0 ? X.daily.sunshine_duration[di] / 3600 : null;
      return [`${esc(night ? (n === 0 ? 'Tonight' : dword(n) + ' night') : dword(n)[0].toUpperCase() + dword(n).slice(1))}: <b>${word}</b> (about ${Math.round(avg)}% cloud cover)${sun != null && sun >= .5 ? `, around ${Math.round(sun)} hours of sunshine` : ''}.${night && avg < 30 ? ` Good for stargazing; the moon is ${moon().name.toLowerCase()} (${moon().lit}% lit).` : ''}`];
    }
    if (tp === 'feels') {
      if (!w || w.now) return [c ? `It's ${deg(c.temp)} but feels like <b>${deg(c.feels)}</b>${c.feels < c.temp - 2 ? ' with the wind chill' : c.feels > c.temp + 2 ? ' with the humidity (heat index)' : ''}.` : 'Current conditions are unavailable.'];
      const H = hours(f), a = dayStart(f, dayIndex(f, w)), D = H.filter(h => h.t >= a && h.t < a + 864e5);
      if (!D.length) return ['That day is beyond the forecast.'];
      return [`${esc(w.label[0].toUpperCase() + w.label.slice(1))}: feels like <b>${deg(Math.min(...D.map(h => h.feels)))}</b> at the coldest and <b>${deg(Math.max(...D.map(h => h.feels)))}</b> at the warmest.`];
    }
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
        const H = hours(f).filter(h => h.t >= Date.now() - 3600e3), wet = h => h.pop >= 50 || h.qpf >= .02;
        const at = h => { const n = Math.floor((h.t - dayStart(f, 0)) / 864e5); return `${UD.time(h.t, tz).replace(':00', '')}${n === 0 ? '' : ' ' + dword(n)}`; };
        const radar = link('radar.html?' + UD.locQuery(L), 'Watch it on radar →');
        if (!H.length) return ['The hourly forecast is unavailable right now.'];
        if (wet(H[0])) { const e = H.find(h => !wet(h)); const tot = f.qpfBetween(Date.now(), e ? e.t : Date.now() + 24 * 3600e3);
          return [`Rain is likely <b>now</b>${e ? `, tapering off around <b>${at(e)}</b>` : ' and for a while yet'}.${tot >= .05 ? ` Expect ${inch(tot)} more.` : ''} ${radar}`]; }
        const s0 = H.find(wet);
        if (!s0) return [`${/stop|end|over|until/.test(t) ? "It isn't raining now, and " : ''}No rain is expected in the next week.`];
        const e = H.slice(H.indexOf(s0)).find(h => !wet(h)), tot = f.qpfBetween(s0.t, e ? e.t : s0.t + 24 * 3600e3);
        return [`${/stop|end|over|until/.test(t) ? "It isn't raining now. " : ''}Rain should start around <b>${at(s0)}</b> (${pct(s0.pop)} chance)${e ? ` and wind down around <b>${at(e)}</b>` : ''}.${tot >= .05 ? ` Expect ${inch(tot)}.` : ''} ${radar}`];
      }
      case 'wind': {
        if (!w || w.now) return [`Right now: wind ${c && c.wind != null ? `${UD.compass(c.dir)} ${Math.round(c.wind)} mph` : 'unavailable'}${c && c.gust ? `, gusting to ${Math.round(c.gust)} mph` : ''}. ${d0 ? `Today: ${esc(d0.wind)}.` : ''}`];
        return [days.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${esc(d.wind || '—')}`).join('<br>')];
      }
      case 'humid': return [c ? `Humidity is ${pct(c.humidity)} with a dew point of ${deg(c.dew)}: ${c.dew >= 70 ? 'very muggy' : c.dew >= 65 ? 'muggy' : c.dew >= 55 ? 'a little sticky' : 'comfortable'}.` : 'Current conditions are unavailable.'];
      case 'uv': return [f.uv != null ? `Today's UV index peaks at <b>${Math.round(f.uv)}</b> (${f.uv >= 8 ? 'very high: sunscreen and shade at midday' : f.uv >= 6 ? 'high: wear sunscreen' : f.uv >= 3 ? 'moderate' : 'low'}).` : 'The UV forecast is unavailable.'];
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
          return [`${lead}${c ? `<b>${deg(c.temp)}</b> and ${esc((c.cond || '').toLowerCase())} in ${esc(L.name)} right now. ` : ''}${n ? esc(n.detail || n.cond) : ''}`, ['Will it rain tomorrow?', 'This weekend?', 'Any storms coming?']];
        }
        return [days.map(d => `<b>${esc(dayLabel(d, f))}:</b> ${esc(d.detail || d.cond)}`).join('<br><br>')];
      }
    }
  }

  /* ---------------- the AI */
  // all the live weather for a place, compact enough to send with every question
  async function context(L) {
    const [f, al, o, n, zap, aq, X, tr] = await Promise.all([data(L), UD.safe(UD.alerts(L), []), UD.safe(UD.spc(L)), UD.safe(UD.nowcast(L)),
      UD.safe(UD.lightningNear(L), null), aqiOf(L), extra(L), UD.safe(tropics(), [])]);
    if (!f) return null;
    const tz = f.tz, r = (v, d = 0) => v == null || isNaN(v) ? null : +(+v).toFixed(d);
    const when = (x, o) => new Date(x).toLocaleString('en-US', {timeZone: tz, ...o});
    const c = f.current, oc = f.om && f.om.current;
    const XH = X ? X.hourly.time.map((s, i) => ({t: ts(X, s), cc: X.hourly.cloud_cover[i], vis: X.hourly.visibility[i], p: X.hourly.pressure_msl[i]})) : [];
    const ex = t => nearestHour(XH, t) || {};
    const H = hours(f).filter(h => h.t >= Date.now() - 1800e3);
    const rows = [...H.slice(0, 24), ...H.slice(24, 72).filter((_, i) => i % 3 === 2)].map(h => { const e = ex(h.t);
      return `${when(h.t, {weekday: 'short', hour: 'numeric'})}: ${r(h.temp)}F feels ${r(h.feels)}, ${UD.wmoText(h.code)}, pop ${h.pop}%, qpf ${r(h.qpf, 2)}in, wind ${h.dir} ${r(h.wind)} gust ${r(h.gust)}mph${e.cc != null ? `, clouds ${e.cc}%` : ''}${e.vis != null && e.vis < 8000 ? `, visibility ${r(e.vis / 1609, 1)}mi` : ''}`; });
    const di = X ? X.daily.time.indexOf(UD.ymd(Date.now(), tz)) : -1, ps = X && di > 0 ? X.daily.precipitation_sum : null;
    const todaySoFar = X ? X.hourly.time.map((s, i) => [ts(X, s), X.hourly.precipitation[i] || 0]).filter(([x]) => x >= dayStart(f, 0) && x <= Date.now()).reduce((a, [, v]) => a + v, 0) : null;
    const snow7 = X && di > 0 ? X.daily.snowfall_sum.slice(Math.max(0, di - 7), di).reduce((a, v) => a + (v || 0), 0) : 0;
    const sunAt = k => X && di >= 0 ? [0, 1].map(j => X.daily[k][di + j] && when(UD.omTime(X.daily[k][di + j], X.utc_offset_seconds), {weekday: 'short', hour: 'numeric', minute: '2-digit'})).filter(Boolean) : null;
    const m = moon(), now = Date.now(), cur = nearestHour(XH, now), ago = nearestHour(XH, now - 3 * 3600e3);
    return {
      place: UD.label(L), local_time: when(now, {weekday: 'long', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}), forecast_source: f.source,
      days: `today is ${when(now, {weekday: 'long'})}, tomorrow is ${when(now + 864e5, {weekday: 'long'})}, tonight means ${when(now, {weekday: 'long'})} night`,
      current: c ? {temp_f: r(c.temp), feels_like_f: r(c.feels), conditions: c.cond, wind: `${UD.compass(c.dir)} ${r(c.wind)} mph${c.gust ? ` gusting ${r(c.gust)}` : ''}`, humidity_pct: r(c.humidity), dewpoint_f: r(c.dew),
        visibility_mi: oc && oc.visibility != null ? r(Math.min(10, oc.visibility / 1609), 1) : null, pressure_inHg: cur && cur.p ? r(cur.p * .02953, 2) : null,
        pressure_trend_3h: cur && ago && cur.p && ago.p ? (Math.abs(cur.p - ago.p) < .6 ? 'steady' : cur.p > ago.p ? 'rising' : 'falling') : null} : null,
      radar_at_location_now: n ? n.text : null, lightning_within_10mi_last_15min: zap,
      alerts: (al || []).map(a => ({event: a.event, headline: a.headline, ends: a.ends || a.expires ? when(a.ends || a.expires, {weekday: 'short', hour: 'numeric', minute: '2-digit'}) : null, instruction: (a.instruction || '').slice(0, 280) || undefined})),
      severe_outlook_spc: o ? {days: o.days.map(d => `${d.day === 1 ? 'today' : d.day === 2 ? 'tomorrow' : 'day 3'}: ${d.level >= 1 ? `${d.name} risk (level ${d.level} of 5)` : d.level === 0 ? 'general thunderstorms' : 'none'}`), today_odds_within_25mi: o.torn != null ? `tornado ${o.torn}%, damaging wind ${o.wind}%, hail ${o.hail}%` : null} : null,
      hourly: rows,
      daily: f.daily.map(d => `${dayLabel(d, f)}: ${d.hi != null ? 'high ' + r(d.hi) + 'F, ' : ''}${d.lo != null ? 'low ' + r(d.lo) + 'F, ' : ''}pop ${r(d.pop) || 0}%, qpf ${r(d.qpf, 2) || 0}in, wind ${d.wind || '?'}${d.uv != null ? ', UV ' + r(d.uv) : ''}. ${(d.detail || d.cond || '').slice(0, 220)}`),
      rain_already_fallen_in: X ? {today_so_far: r(todaySoFar, 2), yesterday: ps ? r(ps[di - 1], 2) : null, last_7_days: ps ? r(ps.slice(Math.max(0, di - 7), di).reduce((a, v) => a + (v || 0), 0) + todaySoFar, 2) : null, snow_last_7_days: snow7 >= .1 ? r(snow7, 1) : 0} : null,
      snow_forecast_in: X && di >= 0 ? X.daily.snowfall_sum.slice(di, di + 7).map((v, j) => v >= .1 ? `${dword(j)} ${r(v, 1)}` : null).filter(Boolean) : null,
      sunrise: sunAt('sunrise'), sunset: sunAt('sunset'),
      moon: `${m.name}, ${m.lit}% lit, full moon in ${Math.round(m.toFull)} days`,
      air_quality: aq && aq.current ? `US AQI ${r(aq.current.us_aqi)} (${AQI(aq.current.us_aqi)[0]})` : null,
      tropical_systems: tr && tr.length ? tr.map(x => `${x.stormtype || ''} ${x.stormname}`.trim()) : 'none active',
      site_pages: 'Radar (live radar and storm paths), Alerts (warnings), Rainfall (rain totals), Hurricanes, Fishing (tides, marine)'};
    function dword(j) { return j === 0 ? 'today' : j === 1 ? 'tomorrow' : UD.dayName(dayStart(f, j) + 12 * 3600e3, tz, {weekday: 'long'}); }
  }
  // the AI's words, made safe: plain text with **bold**, "- " lists and links to the site's pages
  // tidy the model's lists: a dash left dangling at the end of a line, a line that's only a dash, "- Sunday: … - Monday: …" run together
  const aiTidy = s => String(s).replace(/[ \t]+[-\u2013\u2014][ \t]*$/gm, '').replace(/^[ \t]*[-*\u2022][ \t]*$/gm, '').replace(/[ \t]+-[ \t]+(?=[A-Z][\w ]{1,20}:)/g, '\n- ').replace(/\n{3,}/g, '\n\n').trim();
  const aiHTML = (s, L) => esc(aiTidy(s)).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/^\s*[-*•]\s+/gm, '• ').replace(/\n{2,}/g, '<br><br>').replace(/\n/g, '<br>')
    .replace(/\b(Radar|Alerts|Rainfall|Hurricanes|Fishing) page\b/g, (m0, k) => link({Radar: 'radar.html?' + UD.locQuery(L), Alerts: 'severe.html', Rainfall: 'rain.html', Hurricanes: 'hurricane.html', Fishing: 'fishing.html?' + UD.locQuery(L)}[k], m0));
  const convo = [];   // the conversation so far, for follow-ups
  let aiDown = 0;     // after a failure, use instant answers for a few minutes
  async function askAI(text) {
    if (!AI_URL || Date.now() < aiDown) return null;
    const miss = await resolvePlace(text); if (miss) return [miss];
    if (!UD.chosen && place === UD.loc && !placeIn(text)) return null;   // no place yet: the instant answer asks for one
    const L = place, ctx = await context(L);
    if (!ctx) return null;
    try {
      const ctl = new AbortController(), tm = setTimeout(() => ctl.abort(), 25000);
      const r = await fetch(AI_URL, {method: 'POST', headers: {'Content-Type': 'application/json'}, signal: ctl.signal,
        body: JSON.stringify({q: text, ctx, history: convo.slice(-6)})});
      clearTimeout(tm);
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.answer) { aiDown = Date.now() + (r.status === 429 ? 60e3 : 10 * 60e3); return null; }
      convo.push({role: 'user', content: text}, {role: 'assistant', content: j.answer});
      if (convo.length > 12) convo.splice(0, convo.length - 12);
      return [aiHTML(j.answer, L)];
    } catch (e) { aiDown = Date.now() + 5 * 60e3; return null; }
  }

  let busy = false;
  async function ask(text) {
    text = (text || '').trim(); if (!text || busy) return;
    busy = true; say(esc(text), 'me'); q.value = '';
    const typing = say('<span class="dots"><i></i><i></i><i></i></span>');
    try {
      const local = answer(text).catch(() => null);          // instant answer: suggestions, and the backup
      const ai = await askAI(text).catch(() => null);
      const quick = await local;
      const [html, next] = ai || quick || ['Something went wrong getting that answer. Please try again in a minute.'];
      typing.innerHTML = html; if (next || (quick && quick[1])) sugg(next || quick[1]);
    } catch (e) { console.warn(e); typing.innerHTML = 'Something went wrong getting that answer. Please try again in a minute.'; }
    busy = false; log.scrollTop = log.scrollHeight;
  }
  $('#ask-f', panel).onsubmit = e => { e.preventDefault(); ask(q.value); };
  $('.ask-x', panel).onclick = () => UD.chat.close();
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && panel.classList.contains('open')) UD.chat.close(); });
  setWhere();
  say(`Hi! Ask me anything about the weather${UD.chosen ? ' in <b>' + esc(UD.label(UD.loc)) + '</b>' : ''}, or anywhere in the US.`);
  sugg(UD.chosen ? ['Will it rain today?', 'How cold tonight?', 'Good day for golf?', 'Any storms coming?', 'How much rain did we get?'] : ['Weather in Chicago tomorrow?', 'Any hurricanes?', 'Rain in Miami this weekend?']);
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
