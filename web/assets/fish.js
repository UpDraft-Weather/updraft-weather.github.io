/* Updraft fishing & marine for any place in the US (the home region keeps its own, fuller page).
   Bite times come from the moon and sun (solunar theory, computed here with SunCalc), tides from the nearest NOAA
   station, waves and water temperature from Open-Meteo's marine model, wind and pressure from Open-Meteo, marine
   forecasts from the National Weather Service and river levels from USGS gauges. Inland places get everything except
   tides and the marine forecast. */
UD.fishAnywhere = async L => {
  const $ = UD.$, esc = UD.esc, wrap = $('main .wrap');
  document.title = `Fishing near ${UD.label(L)} — Updraft`;
  wrap.innerHTML = `
  <div class="page-h"><div><span class="kicker">Fishing &amp; marine</span><h1 style="margin-top:4px">Fishing near ${esc(UD.label(L))}</h1>
    <p>A daily fishing report with the best bite times, the week's outlook, and tides, waves, marine forecasts and river levels where they apply.</p></div>
    <span class="dim" id="upd" style="font-size:13px"></span></div>
  <div class="dayp" id="dayp" role="tablist" aria-label="Day"></div>
  <section class="bite" id="bite"><div class="v skeleton">Loading the outlook</div></section>
  <section class="card" id="repc"><div class="card-h"><h2 id="reph">Fishing report</h2><span class="dim" style="font-size:13px">Updraft's read of the moon, weather, tides and water</span></div>
    <div class="wr" id="wr" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px"></div>
    <div id="rept" style="font-size:15.5px;line-height:1.6"><div class="skeleton" style="height:70px"></div></div></section>
  <section class="two">
    <div class="card tide" id="tidec"><div class="card-h"><h2>Tides · <span id="tst">finding the nearest station</span></h2><span class="dim" id="tnow" style="font-size:13px"></span></div>
      <svg id="tsvg" viewBox="0 0 800 220" role="img" aria-label="Tide chart"></svg><div class="chips" id="tchips" style="margin-top:10px"></div></div>
    <div class="card"><div class="card-h"><h2>Conditions</h2></div><div class="stats" id="cond" style="grid-template-columns:repeat(2,minmax(0,1fr))"><div class="skeleton" style="height:60px"></div><div class="skeleton" style="height:60px"></div></div>
      <div style="margin-top:16px"><span class="kicker">Solunar</span><div class="chips" id="sol" style="margin-top:8px"></div></div></div>
  </section>
  <section class="card"><div class="card-h"><h2>7-day fishing outlook</h2><span class="dim" style="font-size:13px">Rated from moon phase, wind, pressure trend and rain</span></div><div class="scroll-x" id="week"><div class="skeleton" style="height:160px"></div></div></section>
  <section class="two">
    <div class="card mz" id="mzc"><div class="card-h"><h2>Marine forecast</h2><span class="dim" id="mzt" style="font-size:13px"></span></div><div class="tabs" id="mtabs"></div><div id="mzb" style="margin-top:8px"><p class="dim">Looking for nearby marine zones…</p></div></div>
    <div class="card"><div class="card-h"><h2>Rivers &amp; streams</h2><a href="https://waterdata.usgs.gov/">USGS →</a></div><div class="riv" id="riv"><p class="dim">Finding river gauges…</p></div>
      <p class="dim" style="font-size:13px;margin:14px 0 0">Always check your <a href="https://www.takemefishing.org/fishing/fishing-licenses-and-regulations/">state's fishing license and regulations</a> before you go.</p></div>
  </section>`;
  UD.strip(L, $('#strip'));

  const sc = window.SunCalc || await new Promise(res => { const e = document.createElement('script'); e.src = 'https://cdnjs.cloudflare.com/ajax/libs/suncalc/1.9.0/suncalc.min.js'; e.onload = () => res(window.SunCalc); e.onerror = () => res(null); document.head.append(e); });

  /* weather: wind, pressure, rain, sun times (Open-Meteo, in the place's own time zone) */
  const W = await UD.safe(UD.json(`https://api.open-meteo.com/v1/forecast?latitude=${L.lat}&longitude=${L.lon}&hourly=wind_speed_10m,wind_gusts_10m,wind_direction_10m,pressure_msl,precipitation_probability,temperature_2m&daily=sunrise,sunset,temperature_2m_max,weather_code,precipitation_probability_max&forecast_days=7&past_days=1&timezone=auto&wind_speed_unit=mph&temperature_unit=fahrenheit`, {ttl: 1800}));
  if (!W) { $('#bite').innerHTML = '<p class="err">The fishing outlook is unavailable right now. Try again in a few minutes.</p>'; return; }
  const tz = W.timezone, off = W.utc_offset_seconds * 1000, today = UD.ymd(Date.now(), tz);
  const loc = s => UD.zoned(s, tz);   // Open-Meteo local time string -> Date
  const H = W.hourly.time.map((t, i) => ({t: loc(t), w: W.hourly.wind_speed_10m[i], g: W.hourly.wind_gusts_10m[i], d: W.hourly.wind_direction_10m[i], p: W.hourly.pressure_msl[i], r: W.hourly.precipitation_probability[i], tf: W.hourly.temperature_2m[i]}));
  const days = W.daily.time.map((d, i) => ({date: d, rise: loc(W.daily.sunrise[i]), set: loc(W.daily.sunset[i]), hi: W.daily.temperature_2m_max[i], code: W.daily.weather_code[i], rain: W.daily.precipitation_probability_max[i]})).filter(d => d.date >= today);
  const tm = d => UD.time(d, tz), hm = d => tm(d).replace(':00', '').replace(' AM', 'a').replace(' PM', 'p');

  /* solunar: majors when the moon is overhead or underfoot (2 h), minors at moonrise and moonset (1 h) */
  const startOf = ymd => UD.zoned(ymd + ' 00:00', tz).getTime();   // local midnight
  // majors: 2 h around the moon's highest point (overhead) and lowest (underfoot); minors: 1 h around moonrise and moonset.
  // Only events that really happen on the day count: about twice a month the moon skips one of them.
  function solunar(d) {
    if (!sc) return {major: [], minor: [], moon: null};
    const t0 = startOf(d.date), t1 = startOf(UD.ymd(t0 + 36 * 36e5, tz)), alt = t => sc.getMoonPosition(new Date(t), L.lat, L.lon).altitude;
    const S = [];
    for (let t = t0 - 20 * 6e4; t <= t1 + 20 * 6e4; t += 10 * 6e4) S.push({t, a: alt(t)});
    const peak = (t, sign) => { let a = t - 10 * 6e4, b = t + 10 * 6e4;   // golden-section search to the minute
      while (b - a > 3e4) { const m1 = a + (b - a) * .382, m2 = a + (b - a) * .618; if (sign * alt(m1) > sign * alt(m2)) b = m2; else a = m1; }
      return (a + b) / 2; };
    const ext = [], cross = [], h0 = .133 * Math.PI / 180;
    for (let i = 1; i < S.length - 1; i++) {
      if (S[i].a > S[i - 1].a && S[i].a >= S[i + 1].a) ext.push({t: peak(S[i].t, 1), kind: 'Moon overhead'});
      if (S[i].a < S[i - 1].a && S[i].a <= S[i + 1].a) ext.push({t: peak(S[i].t, -1), kind: 'Moon underfoot'});
    }
    for (let i = 1; i < S.length; i++) { const a = S[i - 1].a - h0, b = S[i].a - h0;
      if ((a < 0) !== (b < 0)) cross.push({t: S[i - 1].t + (S[i].t - S[i - 1].t) * a / (a - b), up: b > 0}); }
    const inDay = x => x.t >= t0 && x.t < t1;
    const win = (c, h, kind) => ({start: new Date(c - h * 36e5 / 2), end: new Date(c + h * 36e5 / 2), center: new Date(c), kind});
    const major = ext.filter(inDay).map(x => win(x.t, 2, x.kind)).sort((a, b) => a.center - b.center);
    const minor = cross.filter(inDay).map(c => win(c.t, 1, c.up ? 'Moonrise' : 'Moonset'));
    const il = sc.getMoonIllumination(new Date(t0 + 12 * 36e5));
    return {major, minor, moon: il};
  }
  const rate = sc => sc >= 75 ? ['Great', 5, '#34D399'] : sc >= 60 ? ['Good', 4, '#8BE36B'] : sc >= 45 ? ['Fair', 3, '#FFC94D'] : sc >= 30 ? ['Poor', 2, '#FF8A3D'] : ['Stay in', 1, '#F43F5E'];
  const moonName = p => p < .03 || p > .97 ? ['New moon', '🌑'] : p < .22 ? ['Waxing crescent', '🌒'] : p < .28 ? ['First quarter', '🌓'] : p < .47 ? ['Waxing gibbous', '🌔'] : p < .53 ? ['Full moon', '🌕'] : p < .72 ? ['Waning gibbous', '🌖'] : p < .78 ? ['Last quarter', '🌗'] : ['Waning crescent', '🌘'];

  // 'Coastal waters from Destin to Pensacola FL out 20 NM' -> 'Destin to Pensacola · out 20 nm'
  const zoneName = n => { const dist = (n.match(/out (\d+) NM/i) || [])[1], band = n.match(/from (\d+) to (\d+) NM/i);
    let p = n.replace(/^(Coastal waters|Waters|Coastal Waters)\s+from\s+/i, '').replace(/\s+(out \d+ NM|from \d+ to \d+ NM).*$/i, '').replace(/\s+[A-Z]{2}(?=\s+to\s|$)/g, '').replace(/\bCounty\b/g, 'Co.');
    if (p.length > 42) p = p.slice(0, 41) + '…';
    return p + (band ? ` · ${band[1]}–${band[2]} nm` : dist ? ` · out ${dist} nm` : ''); };
  // the NWS zone forecast's seas for each date: {max, txt}
  function seasByDay(periods) {
    // offices write 'Thursday' or 'Thu', 'Seas 5 to 8 feet' or 'Seas 5 to 8 ft' ('Waves …' on the Great Lakes)
    const names = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'], out = {}, night = {};
    let cur = today;
    for (const p of periods) {
      const n = p.name.replace(/ Night$/i, '').trim(), isNight = / Night$|^Tonight$|^Overnight$|^This Evening$|^Rest Of Tonight$/i.test(p.name);
      const k = names.findIndex(x => x.toLowerCase() === n.toLowerCase() || (n.length >= 3 && x.slice(0, 3).toLowerCase() === n.slice(0, 3).toLowerCase() && n.length <= 4));
      if (k >= 0) { for (let i = 0; i < 8; i++) { const ymd = UD.ymd(startOf(today) + (i * 24 + 12) * 36e5, tz); if (ymd >= cur && UD.dayName(ymd + 'T12:00', tz, {weekday: 'long'}) === names[k]) { cur = ymd; break; } } }
      const sent = (p.detailedForecast.match(/(?:^|\.\s+)((?:Combined )?(?:Seas|Waves) [^.]*)/i) || [])[1];
      if (!sent || !/\d|foot or less/i.test(sent)) continue;
      const U = '(?:feet|foot|ft)\\b', small = /(1 foot|1 ft) or less|less than 1 (foot|ft)/i.test(sent);
      const rng = sent.match(new RegExp(`(\\d+) to (\\d+) ${U}`, 'i')), one = sent.match(new RegExp(`(?:around |^(?:Combined )?(?:Seas|Waves) )(\\d+) ${U}`, 'i')), occ = sent.match(new RegExp(`(?:occasionally|at times) to (\\d+) ${U}`, 'i'));
      if (!small && !rng && !one) continue;
      const max = small ? 1 : Math.max(+(rng ? rng[2] : one[1]), occ ? +occ[1] : 0);   // feet only, never the wave period
      const txt = small ? '1 ft or less' : (rng ? `${rng[1]}–${rng[2]} ft` : `~${one[1]} ft`) + (occ ? ` (to ${occ[1]})` : '');
      (isNight ? night : out)[cur] = (isNight ? night : out)[cur] || {max, txt};
    }
    Object.keys(night).forEach(k => { if (!out[k]) out[k] = night[k]; });
    return out;
  }

  /* rate each day 0–100 */
  days.forEach(d => {
    d.sol = solunar(d);
    const t0 = d.rise.getTime() - 36e5, t1 = d.set.getTime() + 36e5, hrs = H.filter(h => h.t >= t0 && h.t <= t1);
    const wind = hrs.length ? hrs.reduce((a, h) => a + h.w, 0) / hrs.length : null, gust = hrs.length ? Math.max(...hrs.map(h => h.g)) : null;
    const p0 = H.find(h => h.t >= d.rise.getTime() - 12 * 36e5), p1 = H.find(h => h.t >= d.rise.getTime() + 6 * 36e5);
    const dp = p0 && p1 ? p1.p - p0.p : 0;
    let s = 50; const why = [];
    const ph = d.sol.moon ? d.sol.moon.phase : .25, nearNF = Math.min(ph, Math.abs(ph - .5), 1 - ph);
    if (nearNF < .07) { s += 14; why.push(ph > .4 && ph < .6 ? 'full moon' : 'new moon'); } else if (nearNF < .14) s += 7;
    if (wind != null) { if (wind < 8) { s += 14; why.push('light wind'); } else if (wind < 12) s += 7; else if (wind < 16) s -= 2; else if (wind < 20) { s -= 12; why.push('breezy'); } else { s -= 26; why.push('windy'); } }
    if (dp <= -1 && dp >= -5) { s += 10; why.push('falling pressure'); } else if (dp > 4) { s -= 10; why.push('rising pressure after a front'); } else if (dp < -5) { s -= 4; why.push('storm system'); }
    if (gust != null) { if (gust >= 40) { s -= 18; why.push('strong gusts'); } else if (gust >= 30) { s -= 9; why.push('gusty'); } }
    if (d.rain >= 90) { s -= 18; why.push('rain'); } else if (d.rain >= 70) { s -= 10; why.push('rain likely'); }
    if (d.hi != null) { if (d.hi < 32) { s -= 22; why.push('below freezing'); } else if (d.hi < 45) { s -= 6; why.push('cold'); } else if (d.hi > 96) { s -= 8; why.push('very hot'); } }
    const dawnDusk = w => [d.rise, d.set].some(x => Math.abs(w.center - x) < 75 * 6e4);
    const best = d.sol.major.find(dawnDusk) || d.sol.minor.find(dawnDusk) || d.sol.major.find(w => w.center > d.rise && w.center < d.set) || d.sol.major[0];
    if (best && dawnDusk(best)) { s += 10; why.push('bite window at ' + (Math.abs(best.center - d.rise) < Math.abs(best.center - d.set) ? 'sunrise' : 'sunset')); }
    d.score = d.land = Math.max(5, Math.min(98, Math.round(s))); d.wind = wind; d.gust = gust; d.best = best; d.why = why;
    const dw = hrs.length ? hrs[Math.floor(hrs.length / 2)].d : null;
    d.windTxt = wind == null ? '—' : `${dw != null ? UD.compass(dw) + ' ' : ''}${Math.round(wind)} mph${gust > wind + 8 ? ', gusts ' + Math.round(gust) : ''}`;
  });

  /* nearest NOAA tide station, waves and water temperature */
  const TS = await UD.safe(UD.json('assets/tides.json', {ttl: 7 * 86400}));
  const near = (TS || []).map(([id, name, la, lo, st]) => ({id, name, la, lo, st, d: UD.km(L.lat, L.lon, la, lo)})).sort((a, b) => a.d - b.d)[0];
  const coastal = near && near.d < 60;
  const sea = coastal ? {lat: near.la, lon: near.lo} : L;
  const M = await UD.safe(UD.json(`https://marine-api.open-meteo.com/v1/marine?latitude=${sea.lat}&longitude=${sea.lon}&hourly=wave_height,sea_surface_temperature&daily=wave_height_max&forecast_days=7&timezone=auto&length_unit=imperial`, {ttl: 1800}));
  const wave = M && M.daily && M.daily.wave_height_max ? Object.fromEntries(M.daily.time.map((t, i) => [t, M.daily.wave_height_max[i]])) : {};
  // water temperature: a NOAA station's thermometer when it has reported in the last 6 hours, else the marine model now
  let sstF = null, sstSrc = '';
  if (M && M.hourly && M.hourly.sea_surface_temperature) {   // the marine model gives °C
    const i = M.hourly.time.map(t => Math.abs(UD.zoned(t, M.timezone || tz) - Date.now())).reduce((b, v, k, a) => v < a[b] ? k : b, 0), v = M.hourly.sea_surface_temperature[i];
    if (v != null) { sstF = v * 9 / 5 + 32; sstSrc = 'ocean model estimate'; }
  }
  if (coastal) {
    const j = await UD.safe(UD.json(`https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?station=${near.id}&product=water_temperature&date=latest&units=english&time_zone=gmt&format=json&application=updraft`, {ttl: 600, timeout: 8000}));
    const r = j && j.data && j.data[0];
    if (r && Date.now() - Date.parse(r.t.replace(' ', 'T') + ':00Z') < 6 * 36e5) { sstF = +r.v; sstSrc = 'NOAA ' + near.name; }
  }
  function seaScore() {
    days.forEach(d => { d.score = d.land; d.why = d.why.filter(w => w !== 'rough seas');
      if (d.wave != null && d.wave > 5) { d.score -= 10; d.why.push('rough seas'); } d.rating = rate(d.score); });
  }
  const waveTxt = d => d.waveTxt || (d.wave != null ? d.wave.toFixed(1) + ' ft' : '');
  days.forEach(d => { d.wave = coastal && wave[d.date] != null ? wave[d.date] : null; });
  seaScore();
  const hasWaves = days.some(d => d.wave != null);

  let sel = 0;
  function paint() {
    const d = days[sel], [mn, me] = d.sol.moon ? moonName(d.sol.moon.phase) : ['', ''];
    $('#dayp').innerHTML = days.map((x, i) => `<button role="tab" aria-selected="${i === sel}" class="${i === sel ? 'on' : ''}" data-i="${i}">${x.date === today ? 'Today' : UD.dayName(x.date + 'T12:00', tz, {weekday: 'short'})} ${x.sol.moon ? moonName(x.sol.moon.phase)[1] : ''}</button>`).join('');
    UD.$$('#dayp button').forEach(b => b.onclick = () => { sel = +b.dataset.i; paint(); });
    let w = d.best;
    if (d.date === today && w && w.end < Date.now()) w = [...d.sol.major, ...d.sol.minor].filter(x => x.end > Date.now()).sort((a, b) => a.start - b.start)[0] || w;
    const live = w && w.start <= Date.now() && w.end > Date.now();
    $('#bite').innerHTML = `<div class="moon" aria-hidden="true">${me}</div><div style="flex:1 1 300px"><span class="kicker">${live ? 'Bite window open now' : d.date === today ? 'Next bite window' : 'Best bite ' + esc(UD.dayName(d.date + 'T12:00', tz, {weekday: 'long'}))}</span>
      <div class="v">${w ? `${hm(w.start)}–${hm(w.end)}` : '—'}</div><div class="muted" style="margin-top:4px">${w ? esc(w.kind.toLowerCase()) + ' · ' : ''}${esc(mn)}${d.sol.moon ? `, ${Math.round(d.sol.moon.fraction * 100)}% lit` : ''}</div></div>
      <div class="stats" style="grid-template-columns:repeat(3,minmax(90px,1fr));flex:1 1 320px"><div class="stat"><div class="k">Outlook</div><div class="v" style="color:${d.rating[2]}">${d.rating[0]}</div><small>${esc(d.why.slice(0, 2).join(', ') || 'typical conditions')}</small></div>
      <div class="stat"><div class="k">Wind</div><div class="v">${esc(d.windTxt)}</div></div><div class="stat"><div class="k">${d.wave != null ? 'Seas' : 'High'}</div><div class="v">${d.wave != null ? esc(waveTxt(d)) : UD.deg(d.hi)}</div>${d.wave != null ? `<small>${UD.bigWave(waveTxt(d)) ? `biggest waves ~${UD.bigWave(waveTxt(d))} ft · ` : ''}${d.waveTxt ? 'NWS marine forecast' : 'wave model'}</small>` : ''}</div></div>`;
    $('#sol').innerHTML = [...d.sol.major.map(x => ['Major', x]), ...d.sol.minor.map(x => ['Minor', x])].sort((a, b) => a[1].start - b[1].start)
      .map(([k, x]) => `<span>${k} <b>${hm(x.start)}–${hm(x.end)}</b></span>`).join('') + `<span>Sunrise <b>${tm(d.rise)}</b></span><span>Sunset <b>${tm(d.set)}</b></span>`;
    report();
  }

  /* the written report and the rating for each kind of water. Tides, rivers and advisories fill in as they load. */
  let tideHL = [], rivers = null, adv = [], nm = t => t;
  const list = a => a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1];
  const GOOD = ['full moon', 'new moon', 'light wind', 'falling pressure'];
  function report() {
    const d = days[sel], dayWord = d.date === today ? 'Today' : UD.dayName(d.date + 'T12:00', tz, {weekday: 'long'});
    const riverUp = rivers && rivers.filter(r => !r.tidal && r.then > 0 && (r.now - r.then) / r.then > .5);
    const riverScore = d.land + (riverUp && riverUp.length ? -15 : 0);
    const W8 = d.wave;
    const waters = coastal ? [
      ['Inshore & bay', d.land - (d.wind > 15 ? 4 : 0)],
      W8 != null ? ['Surf & beach', d.land + (W8 > 5 ? -18 : W8 > 4 ? -8 : W8 >= 1.5 ? 6 : 0)] : null,
      W8 != null ? ['Offshore', d.land + (W8 < 2 ? 8 : W8 < 3 ? 2 : W8 < 4 ? -12 : W8 < 6 ? -28 : -45) - (d.gust > 25 ? 12 : 0) - (adv.length ? 15 : 0)] : null,
      ['Rivers & creeks', riverScore]] : [['Lakes & ponds', d.land - (d.wind > 15 ? 4 : 0)], ['Rivers & streams', riverScore]];
    $('#wr').innerHTML = waters.filter(Boolean).map(([n, v]) => { const r = rate(Math.max(5, Math.min(98, Math.round(v))));
      return `<div class="stat"><div class="k">${esc(n)}</div><div class="v" style="color:${r[2]};font-size:20px">${r[0]}</div><small aria-hidden="true">${'🐟'.repeat(r[1])}</small></div>`; }).join('');
    $('#reph').textContent = `${dayWord === 'Today' ? "Today's" : dayWord + "'s"} fishing report`;
    const bad = d.why.filter(w => !GOOD.includes(w) && !/^bite window/.test(w));
    const pos = d.why.filter(w => GOOD.includes(w));
    const badTxt = bad.map(w => w === 'strong gusts' || w === 'gusty' ? `gusts to ${Math.round(d.gust)} mph` : w === 'rain' ? `a ${d.rain}% rain chance` : w === 'rough seas' ? `${waveTxt(d)} seas` : w === 'below freezing' ? `a high of only ${Math.round(d.hi)}°` : w === 'cold' ? `a cold high of ${Math.round(d.hi)}°` : w === 'rain likely' ? `a ${d.rain}% rain chance` : w === 'breezy' || w === 'windy' ? `${Math.round(d.wind)} mph winds` : w === 'storm system' ? 'a passing storm system' : w === 'rising pressure after a front' ? 'rising pressure behind a front' : w);
    const out = [];
    out.push(`<b style="color:${d.rating[2]}">${d.rating[0]} day</b> to fish near ${esc(L.name)}. ${pos.length ? `The ${list(pos)} ${pos.length > 1 ? 'help' : 'helps'}` : 'Nothing stands out in the fish\'s favor'}${badTxt.length ? `${pos.length ? ', but ' : ', and '}${list(badTxt)} ${badTxt.length > 1 ? 'work' : 'works'} against it.` : '.'}`);
    if (d.best) { const nearSun = [d.rise, d.set].find(x => Math.abs(d.best.center - x) < 75 * 6e4);
      out.push(`Best bite: <b>${hm(d.best.start)}–${hm(d.best.end)}</b> (${esc(d.best.kind.toLowerCase())})${nearSun ? `, right around ${nearSun === d.rise ? 'sunrise' : 'sunset'}, when fish feed most` : ''}.`); }
    const T = tideHL.filter(t => UD.ymd(t.t, tz) === d.date);
    if (coastal && T.length) {
      const line = T.map(t => `${t.H ? 'high' : 'low'} ${hm(t.t)} (${t.v.toFixed(1)} ft)`).join(', ');
      const close = d.best && T.find(t => Math.abs(t.t - d.best.center) < 100 * 6e4);
      out.push(`Tides: ${line}. ${close ? `The ${close.H ? 'incoming tide into the high' : 'outgoing tide into the low'} at ${hm(close.t)} lines up with the bite window: a strong combination.` : 'Fish the moving water in the couple of hours before and after each change; slack tide is usually slow.'}`);
    }
    const water = [];
    if (coastal && W8 != null) water.push(`seas ${d.waveTxt ? esc(d.waveTxt) : 'around ' + W8.toFixed(1) + ' ft'}${UD.bigWave(waveTxt(d)) ? ` (biggest waves around ${UD.bigWave(waveTxt(d))} ft)` : ''}${W8 > 4 ? ', so small boats should think twice about going out' : W8 < 2 ? ', calm enough for small boats and kayaks' : ''}`);
    if (sstF != null && d.date === today) water.push(`water near ${Math.round(sstF)}°${sstF < 60 ? ': fish slower and a little deeper' : sstF > 86 ? ': go early or late, when it is cooler' : ''}`);
    water.forEach(x => out.push(x[0].toUpperCase() + x.slice(1) + '.'));
    if (!coastal && d.hi != null && d.hi < 32) out.push('Below freezing all day: if the lakes are iced over, only go out on ice you know is safe (at least 4 inches of clear ice to walk on).');
    if (adv.length && d.date === today) out.push(`<b style="color:#FFC94D">${esc(list(adv))} in effect</b> for nearby waters.`);
    if (riverUp && riverUp.length) out.push(`Rivers are rising fast (${esc(nm(riverUp[0].name))}): expect muddy, fast water, and fish the slack edges.`);
    else if (rivers && rivers.some(r => !r.tidal)) out.push('Nearby rivers are holding steady.');
    $('#rept').innerHTML = out.map(x => `<p style="margin:0 0 8px">${x}</p>`).join('');
  }
  paint();
  const paintWeek = () => $('#week').innerHTML = `<table class="t"><thead><tr><th>Day</th><th>Outlook</th><th>Best bite</th><th>Wind</th><th>${hasWaves ? 'Seas' : 'High'}</th><th>Rain</th></tr></thead><tbody>${days.map(d => `<tr>
    <td><b>${d.date === today ? 'Today' : esc(UD.dayName(d.date + 'T12:00', tz, {weekday: 'short'}))}</b> ${d.sol.moon ? moonName(d.sol.moon.phase)[1] : ''}</td>
    <td style="color:${d.rating[2]};font-weight:700">${d.rating[0]} <span aria-hidden="true">${'🐟'.repeat(d.rating[1])}</span></td>
    <td>${d.best ? `${hm(d.best.start)}–${hm(d.best.end)}` : '—'}</td><td>${esc(d.windTxt)}</td><td>${d.wave != null ? esc(waveTxt(d)) + (UD.bigWave(waveTxt(d)) ? `<div class="dim" style="font-size:12.5px">biggest ~${UD.bigWave(waveTxt(d))} ft</div>` : '') : UD.deg(d.hi)}</td><td>${d.rain != null ? d.rain + '%' : '—'}</td></tr>`).join('')}</tbody></table>${hasWaves ? `<p class="dim" style="font-size:13px;margin:8px 0 0">${days.some(d => d.waveTxt) ? 'Seas from the NWS marine forecast; later days from a wave model. ' : ''}${esc(UD.WAVE_NOTE)}</p>` : ''}`;
  paintWeek();
  const cur = H.filter(h => h.t <= Date.now()).pop() || H[0];
  const p3 = H.find(h => h.t >= Date.now() - 3 * 36e5);
  const trend = cur && p3 ? cur.p - p3.p : 0;
  $('#cond').innerHTML = [['Air', UD.deg(cur.tf)], ['Wind', `${UD.compass(cur.d)} ${Math.round(cur.w)} mph`], ['Pressure', `${(cur.p * .02953).toFixed(2)} in · ${trend < -.7 ? 'falling' : trend > .7 ? 'rising' : 'steady'}`],
    [coastal && sstF != null ? 'Water temp' : 'Gusts', coastal && sstF != null ? UD.deg(sstF) + `<small style="display:block;font-size:12px;font-weight:500;color:var(--muted)">${esc(sstSrc)}</small>` : `${Math.round(cur.g)} mph`]].map(([k, v]) => `<div class="stat"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');
  $('#upd').textContent = 'Updated ' + UD.time(Date.now(), tz);

  /* tides */
  if (!coastal) {
    $('#tidec').remove();   // lakes and rivers have no tides; the conditions card takes the row
    const two = $('#cond').closest('.two'); if (two) two.style.gridTemplateColumns = '1fr';
  } else {
    $('#tst').textContent = `${near.name}${near.st ? ', ' + near.st : ''}`;
    const ymd = today.replace(/-/g, ''), yest = UD.ymd(startOf(today) - 12 * 36e5, tz).replace(/-/g, '');
    const co = (p, begin, range) => `https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?station=${near.id}&begin_date=${begin}&range=${range}&datum=MLLW&units=english&time_zone=lst_ldt&format=json&application=updraft&${p}`;
    const [curve, hiloW] = await Promise.all([UD.safe(UD.json(co('product=predictions&interval=6', ymd, 24), {ttl: 3600})), UD.safe(UD.json(co('product=predictions&interval=hilo', yest, 192), {ttl: 3600}))]);
    const ct = s => UD.zoned(s, tz);
    const HL = ((hiloW && hiloW.predictions) || []).map(p => ({t: ct(p.t), v: +p.v, H: p.type === 'H'}));
    tideHL = HL; report();
    const hilo = hiloW && hiloW.predictions && {predictions: hiloW.predictions.filter(p => UD.ymd(ct(p.t), tz) === today)};
    // NOAA's secondary stations publish only highs and lows: draw today's curve between them (cosine interpolation)
    let P = curve && curve.predictions ? curve.predictions.map(p => ({t: ct(p.t), v: +p.v})) : null, drawn = false;
    if (!P && HL.length > 1) {
      P = []; const a = startOf(today), b = startOf(UD.ymd(a + 36 * 36e5, tz));
      for (let t = a; t <= b; t += 6 * 6e4) { const k = HL.findIndex(e => e.t > t); if (k < 1) continue; const e0 = HL[k - 1], e1 = HL[k];
        P.push({t: new Date(t), v: (e0.v + e1.v) / 2 + (e0.v - e1.v) / 2 * Math.cos(Math.PI * (t - e0.t) / (e1.t - e0.t))}); }
      if (P.length < 20) P = null; else drawn = true;
    }
    if (P) {
      const vs = P.map(p => p.v), mn = Math.min(...vs) - .2, mx = Math.max(...vs) + .2, t0 = P[0].t.getTime(), t1 = P[P.length - 1].t.getTime();
      const draw = () => { const svg = $('#tsvg'); if (!svg) return; const Wd = Math.max(300, svg.clientWidth || 800); svg.setAttribute('viewBox', `0 0 ${Wd} 220`);
        const X = t => (t - t0) / (t1 - t0) * (Wd - 8) + 4, Y = v => 24 + (1 - (v - mn) / (mx - mn)) * 166, path = P.map((p, i) => `${i ? 'L' : 'M'}${X(p.t.getTime()).toFixed(1)},${Y(p.v).toFixed(1)}`).join('');
        const hl = (hilo && hilo.predictions || []).map(p => { const x = X(ct(p.t).getTime()), y = Y(+p.v); return `<circle cx="${x}" cy="${y}" r="4.5" fill="${p.type === 'H' ? '#3DDCFF' : '#FF8A3D'}"/><text x="${Math.min(Wd - 44, Math.max(4, x - 20))}" y="${p.type === 'H' ? y - 10 : y + 18}" fill="#fff" font-size="12" font-weight="700">${(+p.v).toFixed(1)} ft</text>`; }).join('');
        const nx = X(Date.now()); let marks = '';
        for (let h = 0; h <= 24; h += 6) { const x = X(t0 + h * 36e5); marks += `<line x1="${x}" x2="${x}" y1="14" y2="200" stroke="rgba(255,255,255,.07)"/><text x="${Math.min(Wd - 26, Math.max(4, x - 10))}" y="215" fill="rgba(255,255,255,.5)" font-size="11">${hm(new Date(t0 + h * 36e5))}</text>`; }
        svg.innerHTML = `<defs><linearGradient id="wg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#3DDCFF" stop-opacity=".45"/><stop offset="1" stop-color="#3DDCFF" stop-opacity="0"/></linearGradient></defs>${marks}<path d="${path}L${Wd - 4},200L4,200Z" fill="url(#wg)"/><path d="${path}" fill="none" stroke="#3DDCFF" stroke-width="2.5"/>${hl}${nx > 4 && nx < Wd - 4 ? `<line x1="${nx}" x2="${nx}" y1="14" y2="200" stroke="#FFC94D" stroke-width="2" stroke-dasharray="4 4"/><text x="${Math.min(Wd - 32, nx + 6)}" y="14" fill="#FFC94D" font-size="12" font-weight="800">Now</text>` : ''}`; };
      draw(); let rt; addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(draw, 200); });
      $('#tchips').innerHTML = (hilo && hilo.predictions || []).map(p => `<span>${p.type === 'H' ? '⬆ High' : '⬇ Low'} <b>${tm(ct(p.t))}</b> · ${(+p.v).toFixed(1)} ft</span>`).join('');
      $('#tnow').textContent = `NOAA station ${near.id} · ${Math.round(near.d * .621)} mi away`;
      if (drawn) $('#tchips').insertAdjacentHTML('afterend', '<p class="dim" style="font-size:12.5px;margin:8px 0 0">NOAA predicts only the highs and lows here; the curve between them is drawn from those.</p>');
    } else { const sv = $('#tsvg'); if (sv) sv.outerHTML = '<p class="err">Tide predictions are unavailable right now.</p>'; }
  }

  /* marine forecast: NWS coastal zones at and around the tide station */
  if (!coastal) $('#mzc').hidden = true;
  else {
    const pts = [[0, 0], [.12, 0], [-.12, 0], [0, .12], [0, -.12], [.25, .25], [-.25, -.25], [.25, -.25], [-.25, .25]].map(([a, b]) => [near.la + a, near.lo + b]);
    const zones = [];
    for (const [la, lo] of pts) {
      if (zones.length >= 4) break;
      const j = await UD.safe(UD.json(`https://api.weather.gov/zones?type=coastal&point=${la.toFixed(3)},${lo.toFixed(3)}`, {headers: UD.UA, ttl: 30 * 86400, timeout: 10000}));
      (j && j.features || []).forEach(f => { if (!zones.some(z => z[0] === f.properties.id)) zones.push([f.properties.id, f.properties.name]); });
    }
    if (!zones.length) { $('#mzb').innerHTML = '<p class="muted">No NWS marine forecast zone covers this stretch of water.</p>'; }
    else {
      let mz = zones[0][0];
      UD.safe(UD.json(`https://api.weather.gov/alerts/active/zone/${mz}`, {headers: UD.UA, ttl: 300})).then(j => {
        adv = [...new Set((j && j.features || []).map(f => f.properties.event))]; if (adv.length) report(); });
      const paintMZ = async () => {
        $('#mtabs').innerHTML = zones.map(([z, n]) => `<button class="${z === mz ? 'on' : ''}" data-z="${z}" title="${esc(n)}">${esc(zoneName(n))}</button>`).join('');
        UD.$$('#mtabs button').forEach(b => b.onclick = () => { mz = b.dataset.z; paintMZ(); });
        $('#mzb').innerHTML = '<p class="dim">Loading…</p>';
        const j = await UD.safe(UD.json(`https://api.weather.gov/zones/coastal/${mz}/forecast`, {headers: UD.UA, ttl: 1200}));
        if (!j) { $('#mzb').innerHTML = '<p class="err">The marine forecast is unavailable right now.</p>'; return; }
        $('#mzt').textContent = 'Issued ' + UD.dayName(j.properties.updated, tz, {weekday: 'short', hour: 'numeric', minute: '2-digit'});
        $('#mzb').innerHTML = j.properties.periods.slice(0, 6).map(p => `<div class="per"><b>${esc(p.name)}</b><span class="muted">${esc(p.detailedForecast)}</span></div>`).join('');
      };
      paintMZ();
      // seas for each day from the NWS forecast for the water nearest the tide station (the official forecast wins over the model)
      const fz = await UD.safe(UD.json(`https://api.weather.gov/zones/coastal/${zones[0][0]}/forecast`, {headers: UD.UA, ttl: 1200}));
      const bySea = seasByDay(fz && fz.properties && fz.properties.periods || []);
      let any = false;
      days.forEach(d => { const x = bySea[d.date]; if (x) { d.wave = x.max; d.waveTxt = x.txt; any = true; } });
      if (any) { seaScore(); paint(); paintWeek(); }
    }
  }

  /* rivers: the nearest USGS stream gauges with flow, and how it changed in a day */
  const b = [L.lon - .35, L.lat - .3, L.lon + .35, L.lat + .3].map(v => v.toFixed(3)).join(',');
  const R = await UD.safe(UD.json(`https://waterservices.usgs.gov/nwis/iv/?format=json&bBox=${b}&parameterCd=00060&siteStatus=active&siteType=ST&period=P1D`, {ttl: 1800, timeout: 25000}));
  rivers = ((R && R.value && R.value.timeSeries) || []).map(s => { const pts = s.values[0].value.filter(x => x.value !== '' && +x.value > -9e5), all = pts.map(x => +x.value), v = all.filter(x => x >= 0), g = s.sourceInfo.geoLocation.geogLocation;
    const lastAt = pts.length ? Date.parse(pts[pts.length - 1].dateTime) : 0;
    // a tidal gauge: flow reverses (negative values) or swings several-fold within the day, so a 24-hour change means nothing
    const tidal = all.some(x => x < 0) || (v.length > 4 && Math.max(...v) > 4 * Math.max(1, Math.min(...v)));
    return v.length ? {name: s.sourceInfo.siteName, now: v[v.length - 1], then: v[0], tidal, at: lastAt, d: UD.km(L.lat, L.lon, g.latitude, g.longitude), id: s.sourceInfo.siteCode[0].value} : null; })
    .filter(Boolean).sort((a, b) => a.d - b.d).slice(0, 4);
  nm = t => t.toLowerCase().replace(/\b\w/g, c => c.toUpperCase()).replace(/\b(Nr|Near|At|Abv|Above|Blw|Below)\b/g, m => ({Nr: 'near', Near: 'near', At: 'at', Abv: 'above', Above: 'above', Blw: 'below', Below: 'below'})[m]).replace(/,? ?(Tx|La|Fl|Ca|[A-Z][a-z])$/, m => m.toUpperCase());
  $('#riv').innerHTML = rivers.length ? rivers.map(r => { const pct = r.then > 0 ? (r.now - r.then) / r.then * 100 : 0, tr = pct > 25 ? 'rising' : pct < -20 ? 'falling' : 'steady';
    const old = Date.now() - r.at > 3 * 36e5 ? ` · last reading ${UD.dayName(r.at, tz, {weekday: 'short', hour: 'numeric', minute: '2-digit'})}` : '';
    return `<div style="padding:10px 0;border-top:1px solid rgba(255,255,255,.06)"><b><a href="https://waterdata.usgs.gov/monitoring-location/${r.id}/">${esc(nm(r.name))}</a></b><div class="muted" style="font-size:13.5px">${r.tidal ? 'Tidal gauge · flow follows the tide' : `${Math.round(r.now).toLocaleString()} cfs · ${tr} (${pct >= 0 ? '+' : ''}${Math.round(pct)}% in 24 h)`}${old} · ${Math.round(r.d * .621)} mi away</div></div>`; }).join('')
    : R ? '<p class="muted" style="margin:0">No active river gauges within about 20 miles.</p>' : '<p class="muted" style="margin:0">River gauge data is unavailable right now. Try again in a few minutes.</p>';
  report();
};
