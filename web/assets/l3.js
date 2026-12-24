/* Updraft full-resolution radar.
   Each radar's own super-resolution scans (NEXRAD Level III: 0.5° by 250 m cells, reflectivity and velocity) come
   straight from NOAA's public archive on Amazon, usually 2–4 minutes after the radar finishes the scan. A worker
   unpacks each file; the graphics chip then draws it: for every pixel on screen it works out the distance and
   direction from the radar and looks up that exact radar cell, so storms stay sharp at any zoom, the way the pro
   radar apps draw them. A scan is downloaded once (about 50–150 KB) and kept while it is in the loop. */
(function () {
  const Lf = window.L, S3 = 'https://unidata-nexrad-level3.s3.amazonaws.com/';
  const SRC = document.currentScript && document.currentScript.src || location.href;
  const pad = n => String(n).padStart(2, '0');
  const ymd = d => `${d.getUTCFullYear()}_${pad(d.getUTCMonth() + 1)}_${pad(d.getUTCDate())}`;
  const key = d => `${ymd(d)}_${pad(d.getUTCHours())}_${pad(d.getUTCMinutes())}_${pad(d.getUTCSeconds())}`;

  /* ---------- can this browser do it (graphics chip + background worker) */
  let okv = null;
  function ok() {
    if (okv !== null) return okv;
    try {   // a quick trial of the drawing program, so a phone that can't run it keeps the regular radar images
      const gl = window.Worker && Lf && document.createElement('canvas').getContext('webgl');
      okv = false;
      if (gl) { const sh = (t, src) => { const x = gl.createShader(t); gl.shaderSource(x, src); gl.compileShader(x); return gl.getShaderParameter(x, gl.COMPILE_STATUS) ? x : null; };
        const v = sh(gl.VERTEX_SHADER, VS), f = sh(gl.FRAGMENT_SHADER, FS);
        if (v && f) { const p = gl.createProgram(); gl.attachShader(p, v); gl.attachShader(p, f); gl.linkProgram(p); okv = !!gl.getProgramParameter(p, gl.LINK_STATUS); }
        const lose = gl.getExtension('WEBGL_lose_context'); if (lose) lose.loseContext(); }
    } catch (e) { okv = false; }
    try { if (/[?&]l3=0/.test(location.search)) okv = false; } catch (e) {}   // (for comparing with the old radar)
    return okv;
  }

  /* ---------- the archive: which scans exist, newest last */
  async function list(site, prod, minutes = 70) {
    const now = new Date(), from = new Date(now - minutes * 60e3), out = [];
    for (const d of [...new Set([ymd(from), ymd(now)])]) {
      const r = await fetch(`${S3}?list-type=2&prefix=${site}_${prod}_${d}&start-after=${site}_${prod}_${key(from)}`, {cache: 'no-store', signal: AbortSignal.timeout(9000)});
      if (!r.ok) throw new Error('radar list ' + r.status);
      for (const m of (await r.text()).matchAll(/<Key>([^<]+)<\/Key>/g)) {
        const a = m[1].split('_').slice(2).map(Number), t = new Date(Date.UTC(a[0], a[1] - 1, a[2], a[3], a[4], a[5]));
        if (!isNaN(t) && t >= from) out.push({key: m[1], t});
      }
    }
    return out.sort((a, b) => a.t - b.t);
  }

  /* ---------- downloading and unpacking (in a worker, so the page never stutters) */
  let W = null, wid = 0; const pend = new Map(), CACHE = new Map();
  function worker() {
    if (W) return W;
    W = new Worker(new URL('l3-worker.js' + (SRC.includes('?') ? SRC.slice(SRC.indexOf('?')) : ''), SRC));
    W.onmessage = e => { const {id, g, err} = e.data, x = pend.get(id); if (!x) return; pend.delete(id); err ? x.rej(new Error(err)) : x.res(g); };
    W.onerror = () => { pend.forEach(x => x.rej(new Error('worker'))); pend.clear(); };
    return W;
  }
  function load(k) {
    let p = CACHE.get(k); if (p) return p;
    p = new Promise((res, rej) => { const id = ++wid; pend.set(id, {res, rej}); worker().postMessage({id, url: S3 + k});
      setTimeout(() => { if (pend.has(id)) { pend.delete(id); rej(new Error('timeout')); } }, 30000); });
    p.catch(() => CACHE.delete(k));
    CACHE.set(k, p); if (CACHE.size > 40) CACHE.delete(CACHE.keys().next().value);
    return p;
  }

  /* ---------- drawing */
  const VS = 'attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }';
  const FS = `precision highp float;
uniform vec2 u_size; uniform float u_dpr, u_W, u_mix, u_op;
uniform vec2 u_tlA, u_tlB, u_offA, u_offB;
uniform float u_yA, u_yB, u_ssA, u_ssB;
uniform vec3 u_gA, u_gB, u_bA, u_bB;
uniform sampler2D u_tA, u_tB, u_pA, u_pB;
const float PI = 3.141592653589793;
float codeAt(vec2 css, vec2 tl, float yN, vec3 g, vec3 b, sampler2D t) {
  vec2 d = css + tl;
  float lat = 2.0 * atan(exp(PI * (1.0 - 2.0 * (yN + d.y / u_W)))) - 0.5 * PI;
  float dlon = d.x / u_W * 2.0 * PI, dlat = lat - g.x;
  float sl = sin(0.5 * dlat), sn = sin(0.5 * dlon), cl = cos(lat);
  float s = 12742.0 * asin(min(1.0, sqrt(sl * sl + g.z * cl * sn * sn)));
  float bin = (s - b.x) / b.y;
  if (bin < 0.0 || bin >= b.z) return 0.0;
  float az = degrees(atan(sin(dlon) * cl, sin(dlat) + 2.0 * g.y * cl * sn * sn));
  if (az < 0.0) az += 360.0;
  float row = min(719.0, floor(az * 2.0));
  return floor(texture2D(t, vec2((floor(bin) + 0.5) / b.z, (row + 0.5) / 720.0)).r * 255.0 + 0.5);
}
vec4 colorOf(vec2 css, vec2 tl, float yN, vec3 g, vec3 b, sampler2D t, sampler2D pal, float ss) {
  float c = codeAt(css, tl, yN, g, b, t);
  if (ss > 0.5) {   // zoomed out: one screen pixel covers several radar cells; show the strongest, as the pro apps do
    c = max(c, codeAt(css + vec2(0.3, 0.3), tl, yN, g, b, t));
    c = max(c, codeAt(css + vec2(-0.3, 0.3), tl, yN, g, b, t));
    c = max(c, codeAt(css + vec2(0.0, -0.35), tl, yN, g, b, t));
  }
  vec4 k = texture2D(pal, vec2((c + 0.5) / 256.0, 0.5));
  return vec4(k.rgb * k.a, k.a);
}
void main() {
  vec2 css = vec2(gl_FragCoord.x, u_size.y * u_dpr - gl_FragCoord.y) / u_dpr;
  vec4 B = colorOf(css - u_offB, u_tlB, u_yB, u_gB, u_bB, u_tB, u_pB, u_ssB);
  vec4 A = u_mix < 0.999 ? colorOf(css - u_offA, u_tlA, u_yA, u_gA, u_bA, u_tA, u_pA, u_ssA) : vec4(0.0);
  gl_FragColor = mix(A, B, u_mix) * u_op;
}`;

  const Renderer = Lf.Layer.extend({
    options: {pane: 'l3', padding: .2},
    initialize(o) { Lf.setOptions(this, o); this.op = new Map(); this.cur = null; this.prev = null; this.mix = 1; this.offA = [0, 0]; this.offB = [0, 0]; this.tex = new Map(); this.pals = new Map(); this.fadeNext = false; },
    onAdd() { if (!this._c) this._init(); this.getPane().appendChild(this._c); this._reset(); },
    onRemove() { this._c.remove(); },
    getEvents() { return {viewreset: this._reset, zoom: this._onZoom, zoomanim: this._onAnimZoom, move: this._onMove, moveend: this._reset, resize: this._reset}; },
    _init() {
      const c = this._c = Lf.DomUtil.create('canvas', 'leaflet-zoom-animated l3-canvas'); c.style.pointerEvents = 'none';
      const gl = this.gl = c.getContext('webgl', {premultipliedAlpha: true, alpha: true, antialias: false, preserveDrawingBuffer: true});
      const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
      const pr = this.pr = gl.createProgram(); gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr); gl.useProgram(pr);
      const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      this.U = {}; ['u_size', 'u_dpr', 'u_W', 'u_mix', 'u_op', 'u_tlA', 'u_tlB', 'u_offA', 'u_offB', 'u_yA', 'u_yB', 'u_ssA', 'u_ssB', 'u_gA', 'u_gB', 'u_bA', 'u_bB', 'u_tA', 'u_tB', 'u_pA', 'u_pB']
        .forEach(n => { this.U[n] = gl.getUniformLocation(pr, n); });
      gl.uniform1i(this.U.u_tA, 0); gl.uniform1i(this.U.u_tB, 1); gl.uniform1i(this.U.u_pA, 2); gl.uniform1i(this.U.u_pB, 3);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.clearColor(0, 0, 0, 0);
      c.addEventListener('webglcontextlost', e => { e.preventDefault(); this.lost = true; });
      c.addEventListener('webglcontextrestored', () => { this.lost = false; this._c.remove(); this._c = null; this.tex.clear(); this.pals.clear(); if (this._map) this.onAdd(this._map); });
    },
    _onMove() { if (this._map._animatingZoom) return; cancelAnimationFrame(this._raf); this._raf = requestAnimationFrame(() => this._reset()); },
    _onAnimZoom(e) { this._xf(e.center, e.zoom); },
    _onZoom() { this._xf(this._map.getCenter(), this._map.getZoom()); },
    _xf(center, zoom) {
      const m = this._map, sc = m.getZoomScale(zoom, this._zoom), half = m.getSize().multiplyBy(.5 + this.options.padding);
      const off = half.multiplyBy(-sc).add(m.project(this._center, zoom)).subtract(m._getNewPixelOrigin(center, zoom));
      Lf.DomUtil.setTransform(this._c, off, sc);
    },
    _reset() {
      const m = this._map; if (!m || !this._c) return;
      const sz = m.getSize(), p = sz.multiplyBy(this.options.padding).round(), tl = m.containerPointToLayerPoint(p.multiplyBy(-1)).round();
      this._zoom = m.getZoom(); this._center = m.getCenter(); this._pad = p;
      this.w = sz.x + 2 * p.x; this.h = sz.y + 2 * p.y; this.dpr = Math.min(2, devicePixelRatio || 1);
      Lf.DomUtil.setPosition(this._c, tl);
      const W = Math.round(this.w * this.dpr), H = Math.round(this.h * this.dpr);
      if (this._c.width !== W || this._c.height !== H) { this._c.width = W; this._c.height = H; }
      this._c.style.width = this.w + 'px'; this._c.style.height = this.h + 'px';
      this.world = 256 * Math.pow(2, this._zoom); this.tl = tl.add(m.getPixelOrigin());   // canvas top-left, in world pixels
      this.draw();
    },
    _texFor(f) {
      const gl = this.gl; let t = this.tex.get(f);
      if (!t) {
        t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, f.g.nb, f.g.rows, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, f.g.data);
        [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER].forEach(k => gl.texParameteri(gl.TEXTURE_2D, k, gl.NEAREST));
        [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T].forEach(k => gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE));
        this.tex.set(f, t);
        if (this.tex.size > 32) for (const [k, v] of this.tex) { if (k !== this.cur && k !== this.prev && !(k._map)) { gl.deleteTexture(v); this.tex.delete(k); if (this.tex.size <= 28) break; } }
      }
      return t;
    },
    _palFor(f) {
      const gl = this.gl, k = f.palKey(); let t = this.pals.get(k);
      if (!t) { t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, f.palette());
        [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER].forEach(q => gl.texParameteri(gl.TEXTURE_2D, q, gl.NEAREST));
        [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T].forEach(q => gl.texParameteri(gl.TEXTURE_2D, q, gl.CLAMP_TO_EDGE));
        this.pals.set(k, t); }
      return t;
    },
    _set(sfx, f, unit) {   // one scan's numbers for the shader
      const gl = this.gl, U = this.U, g = f.g, r = Math.PI / 180;
      const lat0 = g.lat * r, x = (g.lon + 180) / 360, y = (1 - Math.log(Math.tan(lat0) + 1 / Math.cos(lat0)) / Math.PI) / 2;
      gl.uniform2f(U['u_tl' + sfx], this.tl.x - x * this.world, this.tl.y - y * this.world);
      gl.uniform1f(U['u_y' + sfx], y);
      gl.uniform3f(U['u_g' + sfx], lat0, Math.sin(lat0), Math.cos(lat0));
      gl.uniform3f(U['u_b' + sfx], g.first, g.binKm, g.nb);
      gl.uniform1f(U['u_ss' + sfx], g.code === 153 && 40075 * Math.cos(lat0) / this.world > g.binKm * 1.2 ? 1 : 0);
      gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, this._texFor(f));
      gl.activeTexture(gl.TEXTURE2 + unit); gl.bindTexture(gl.TEXTURE_2D, this._palFor(f));
    },
    draw(only) {
      if (!this._c || !this.gl || this.lost || !this.w) return;
      const gl = this.gl, U = this.U, B = only || this.cur, A = only ? null : this.prev;
      gl.viewport(0, 0, this._c.width, this._c.height); gl.clear(gl.COLOR_BUFFER_BIT);
      if (!B || !B.g) return;
      gl.uniform2f(U.u_size, this.w, this.h); gl.uniform1f(U.u_dpr, this._c.width / this.w); gl.uniform1f(U.u_W, this.world);
      const op = only ? 1 : this.op.get(B) || 0, mix = A && A.g ? this.mix : 1;
      gl.uniform1f(U.u_op, op); gl.uniform1f(U.u_mix, mix);
      gl.uniform2f(U.u_offB, ...(only ? [0, 0] : this.offB)); gl.uniform2f(U.u_offA, ...this.offA);
      this._set('B', B, 1); this._set('A', mix < 1 ? A : B, 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    },
    /* which scan is on screen: the frames call this as their opacity changes; the answer is settled once they all have */
    setOp(f, o) {
      if (o > 0) this.op.set(f, o); else this.op.delete(f);
      if (o > 0) this._want = f;
      if (this._q) return; this._q = true;
      queueMicrotask(() => { this._q = false;
        let next = this._want && this.op.has(this._want) ? this._want : null;
        if (!next) for (const k of this.op.keys()) next = k;
        this._want = null;
        if (next !== this.cur) {
          const fade = this.fadeNext && this.cur && this.cur.g && next; this.fadeNext = false;
          cancelAnimationFrame(this._an); this.offA = [0, 0]; this.offB = [0, 0];
          if (fade) { this.prev = this.cur; this.cur = next; this._anim(320, null); }
          else { this.prev = null; this.mix = 1; this.cur = next; this.draw(); }
        } else this.draw();
      });
    },
    // the new scan fades in (and, with smooth motion, both scans slide along the storms' motion) over `ms`
    _anim(ms, v) {
      const t0 = performance.now(), dur = v ? v[2] : ms;
      const step = now => {
        const k = Math.min(1, (now - t0) / ms), km = Math.min(1, (now - t0) / dur);
        this.mix = k;
        if (v) { this.offA = [v[0] * km, v[1] * km]; this.offB = [-v[0] * (1 - km), -v[1] * (1 - km)]; }
        this.draw();
        if (k < 1 || km < 1) this._an = requestAnimationFrame(step); else { this.prev = null; this.mix = 1; this.offA = [0, 0]; this.offB = [0, 0]; this.draw(); }
      };
      this._an = requestAnimationFrame(step);
    },
    // (after the scan change has settled, which happens a moment later)
    glide(vx, vy, sec) { queueMicrotask(() => { if (!this.prev) return; cancelAnimationFrame(this._an); this._anim(320, [vx, vy, sec * 1000]); }); },
    // a frame drawn alone into another canvas (for the share video): k = output pixels per screen pixel
    drawTo(g, f, k) {
      if (!f.g || !this._c) return;
      this.draw(f);
      try { g.drawImage(this._c, -this._pad.x * k, -this._pad.y * k, this.w * k, this.h * k); } catch (e) {}
      this.draw();
    }
  });

  let R = null;
  function renderer(map) {
    if (!map.getPane('l3')) { map.createPane('l3'); map.getPane('l3').style.zIndex = 250; map.getPane('l3').style.pointerEvents = 'none'; }
    if (!R || R._map !== map) { R = new Renderer(); R.addTo(map); }
    return R;
  }

  /* one scan in the loop: behaves like the map's other radar frames (added, faded in and out, reports when loaded) */
  const Frame = Lf.Layer.extend({
    initialize(k, t, pal) { this.k = k; this.t = t; this.pal = pal; this.isL3 = true; this.g = null; },
    onAdd(map) {
      this.R = renderer(map);
      if (this.g) { setTimeout(() => this._map && this.fire('load'), 0); return; }
      this.fire('loading');
      load(this.k).then(g => { this.g = g; if (this._map) { this.fire('load'); this.R.draw(); } }).catch(() => this._map && this.fire('tileerror'));
    },
    onRemove() { if (this.R) this.R.setOp(this, 0); },
    setOpacity(o) { this.o = o; if (this.R) this.R.setOp(this, o); return this; },
    getContainer() { return null; },
    palKey() { const g = this.g; return g.code + ':' + g.thr.join(','); },
    palette() { return this.pal(this.g); },
    // the scan around the view as a small grid of values (0–255), for working out how the storms moved
    sample(w, h, sx) {
      const g = this.g, m = this._map; if (!g || !m) return null;
      const out = new Uint8Array(w * h), r = Math.PI / 180, la0 = g.lat * r, lo0 = g.lon * r, cl0 = Math.cos(la0), sl0 = Math.sin(la0);
      for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) {
        const ll = m.containerPointToLatLng([i / sx, j / sx]), la = ll.lat * r, dla = la - la0, dlo = ll.lng * r - lo0;
        const s1 = Math.sin(dla / 2), s2 = Math.sin(dlo / 2), cl = Math.cos(la);
        const d = 12742 * Math.asin(Math.min(1, Math.sqrt(s1 * s1 + cl0 * cl * s2 * s2))), b = Math.floor((d - g.first) / g.binKm);
        if (b < 0 || b >= g.nb) continue;
        let az = Math.atan2(Math.sin(dlo) * cl, Math.sin(dla) + 2 * sl0 * cl * s2 * s2) / r; if (az < 0) az += 360;
        const c = g.data[Math.min(719, Math.floor(az * 2)) * g.nb + b]; out[j * w + i] = c > 96 ? Math.min(255, (c - 96) * 3) : 0;   // ~15 dBZ and up
      }
      return out;
    }
  });

  window.UD = window.UD || {};
  UD.L3 = {ok, list, load, frame: (k, t, pal) => new Frame(k, t, pal), renderer, get R() { return R; }};
})();
