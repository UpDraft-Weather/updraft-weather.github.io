/* Updraft radar worker.
   The radar files are bzip2-compressed; they are unpacked with seek-bzip 2.0.0 (MIT license, C. Scott Ananian and
   contributors), loaded once from the jsDelivr copy of npm and checked against its SHA-256 fingerprints before use. */
(function () {
const CDN = 'https://cdn.jsdelivr.net/npm/seek-bzip@2.0.0/lib/';
const FILES = {idx: ['index.js', '71e9584b89c6468f5b65b78498e3d37793eff429051820a724bf3a09f87c605e'],
  br: ['bitreader.js', 'c2012c468b89ecf73e83a4454af52758594f59a4a256b21ae7ccba09347350db'],
  st: ['stream.js', '4ec2d27a74d7c16e797a1f70ea11bc73584b407baf8428d54fe6bba19040332d'],
  crc: ['crc32.js', 'c007037841eed8d292137dc69c740be6d8560234f118a4863bbaba359f104b1b']};
const NAMES = {'./bitreader': 'br', './stream': 'st', './crc32': 'crc', '../package.json': 'pkg'};
// a small stand-in for Node's Buffer, enough for the decoder
function Buffer(n) { const a = new Uint8Array(n);
  a.copy = function (t, ts, ss, se) { t.set(this.subarray(ss || 0, se === undefined ? this.length : se), ts || 0); };
  a.toString = function () { let s = ''; for (let i = 0; i < this.length; i++) s += (this[i] < 16 ? '0' : '') + this[i].toString(16); return s; };
  return a; }
let Bunzip = null, bzReady = null;
async function loadBzip() {
  const src = {};
  await Promise.all(Object.entries(FILES).map(async ([k, [f, want]]) => {
    const b = await (await fetch(CDN + f)).arrayBuffer();
    const h = [...new Uint8Array(await crypto.subtle.digest('SHA-256', b))].map(x => x.toString(16).padStart(2, '0')).join('');
    if (h !== want) throw new Error('decoder check failed: ' + f);
    src[k] = new TextDecoder().decode(b);
  }));
  const done = {pkg: {version: '2.0.0', license: 'MIT'}};
  const req = n => { const k = NAMES[n] || n; if (k in done) return done[k];
    const m = {exports: {}}; done[k] = m.exports;
    new Function('module', 'exports', 'require', 'Buffer', src[k])(m, m.exports, req, Buffer);
    return (done[k] = m.exports); };
  return req('idx');
}

/* Updraft full-resolution radar: reads one NEXRAD Level III scan (the radar's own super-res product, straight from
   NOAA's public archive) and hands back a polar grid: 720 half-degree rows by range bins of 1 byte each.
   Products: N0B (153, super-res reflectivity, 0.25 km bins) and N0G (154, super-res velocity). */

function parse(buf) {
  const b = new Uint8Array(buf), dv = new DataView(buf);
  // the text header ("SDUS54 KHGX 240013\r\r\nN0BHGX\r\r\n") is followed by the message header: product code, date ...
  let m = -1;
  for (let i = 0; i < Math.min(80, b.length - 20); i++) {
    const code = dv.getInt16(i), blocks = dv.getInt16(i + 16), div = dv.getInt16(i + 18);
    if ((code === 153 || code === 154 || code === 94 || code === 99) && div === -1 && blocks > 1 && blocks < 10) { m = i; break; }
  }
  if (m < 0) throw new Error('not a radar product');
  const p = m + 18;   // product description block
  const h = o => dv.getInt16(p + o), u = o => dv.getUint16(p + o), I = o => dv.getInt32(p + o);
  const code = h(12), lat = I(2) / 1000, lon = I(6) / 1000, heightFt = h(10);
  const vcp = h(16), volDate = u(22), volTime = dv.getUint32(p + 24), mode = h(14);
  const scanDate = u(28), scanTime = dv.getUint32(p + 30);   // generation time of this product
  const elev = h(40) / 10;                                   // the cut's elevation angle (p3)
  const thr = [h(42), h(44), h(46)];                         // minimum, step, levels (scaled by 10)
  const comp = h(82);                                        // p8: 1 = bzip2
  const usz = (u(84) << 16) | u(86);                         // p9/p10: uncompressed size
  const t = Date.UTC(1970, 0, 1) + (volDate - 1) * 864e5 + volTime * 1e3;
  // the symbology block (compressed with bzip2 for the super-res products)
  let sym, so = 0;
  if (comp === 1) { sym = Bunzip.decode(b.subarray(p + 102), new Uint8Array(usz)); so = 0; }
  else { sym = b; so = m + dv.getInt32(p + 90) * 2; }
  const sv = new DataView(sym.buffer, sym.byteOffset, sym.byteLength);
  // block: divider, id 1, length, layers; layer: divider, length; then the packet
  let q = so + 10 + 6;
  const pkt = sv.getUint16(q);
  if (pkt !== 16 && pkt !== 0xAF1F) throw new Error('packet ' + pkt);
  const first = sv.getInt16(q + 2), nb = sv.getInt16(q + 4), nr = sv.getInt16(q + 12);
  const scale = code === 153 || code === 154 ? 0.25 : 1;   // km per bin (the packet's own "scale" is pixels per bin)
  q += 14;
  const ROWS = 720, out = new Uint8Array(ROWS * nb), filled = new Uint8Array(ROWS);
  for (let r = 0; r < nr; r++) {
    let n, a0, da, data;
    if (pkt === 16) {
      n = sv.getInt16(q); a0 = sv.getInt16(q + 2) / 10; da = sv.getInt16(q + 4) / 10; q += 6;
      data = sym.subarray(q, q + Math.min(n, nb)); q += n + (n & 1);
    } else { // legacy run-length radials (16 levels) — not expected here
      throw new Error('legacy radials');
    }
    if (!(da > 0) || da > 2) da = 0.5;
    const r0 = Math.round(a0 * 2), r1 = Math.max(r0 + 1, Math.round((a0 + da) * 2));
    for (let k = r0; k < r1; k++) { const row = ((k % ROWS) + ROWS) % ROWS; out.set(data, row * nb); filled[row] = 1; }
  }
  // fill any gap row from its neighbour, so no thin wedge of missing data
  for (let k = 0; k < ROWS; k++) if (!filled[k]) { const s = filled[(k + ROWS - 1) % ROWS] ? (k + ROWS - 1) % ROWS : (k + 1) % ROWS; out.copyWithin(k * nb, s * nb, s * nb + nb); }
  // reflectivity: drop lone specks (bugs, birds, ground clutter): a cell of 15 dBZ or more with fewer than 3 such
  // neighbours, the same clean-up the regular radar images get
  if (code === 153) {
    const T = Math.round((150 - thr[0]) / thr[1]) + 2, kill = [];
    for (let k = 0; k < ROWS; k++) { const a = ((k + ROWS - 1) % ROWS) * nb, c = k * nb, d = ((k + 1) % ROWS) * nb;
      for (let i = 1; i < nb - 1; i++) { if (out[c + i] < T) continue;
        const n = (out[a + i - 1] >= T) + (out[a + i] >= T) + (out[a + i + 1] >= T) + (out[c + i - 1] >= T) + (out[c + i + 1] >= T)
          + (out[d + i - 1] >= T) + (out[d + i] >= T) + (out[d + i + 1] >= T);
        if (n < 3) kill.push(c + i); } }
    for (const i of kill) out[i] = 0;
  }
  return {code, lat, lon, heightFt, vcp, mode, t, elev, thr, first: first * scale, binKm: scale, nb, rows: ROWS, data: out, gen: Date.UTC(1970, 0, 1) + (scanDate - 1) * 864e5 + scanTime * 1e3};
}

self.onmessage = async e => {
  const {id, url} = e.data;
  try {
    if (!Bunzip) Bunzip = await (bzReady = bzReady || loadBzip().catch(e => { bzReady = null; throw e; }));
    const r = await fetch(url);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const g = parse(await r.arrayBuffer());
    self.postMessage({id, g}, [g.data.buffer]);
  } catch (err) { self.postMessage({id, err: String(err && err.message || err)}); }
};
})();
