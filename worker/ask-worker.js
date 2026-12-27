/* Ask Updraft AI: a tiny Cloudflare Worker that answers weather questions with Cloudflare's free Workers AI.
   The website gathers the live weather for the place being asked about (forecast, hourly, alerts, radar, lightning,
   air quality, past rain, storm outlook, hurricanes, sun and moon) and sends it with the question; the model answers
   from that data only. No API key is involved: the Worker uses its own "AI" binding (Settings > Bindings > Workers AI).
   Only the Updraft site may call it, questions are size-limited, and each visitor gets a fair share per minute. */

const SITE = 'https://updraft-weather.github.io';
const DEFAULT_MODEL = '@cf/meta/llama-3.3-70b-instruct-fp8-fast';   // smarter; set a MODEL variable to '@cf/meta/llama-3.1-8b-instruct-fast' for ~5x more questions a day

const SYSTEM = `You are Ask Updraft, the friendly weather assistant on the Updraft Weather website.
You are given LIVE WEATHER DATA for one place (JSON). Answer the user's question from that data.

Rules:
- Use only the numbers and facts in the data. Never invent temperatures, times, chances, amounts or alerts. If the data doesn't cover it, say so briefly and point to the right page: Radar, Alerts, Rainfall, Hurricanes or Fishing.
- Times in the data are local to the place. Say them in 12-hour time ("3 PM", "tomorrow morning").
- Keep it short: 1 to 4 sentences, plain friendly language, like a good local meteorologist. Use **bold** only for the key number or verdict. Use a short "- " list only for several days. No headings, no tables.
- If there is any warning in "alerts", mention it first. For a Tornado Warning say to take shelter now in an interior room on the lowest floor. Always defer to the National Weather Service and local officials for warnings.
- For plans (golf, a cookout, mowing, travel, the beach…) give a clear verdict and the best time window from the hourly data.
- "pop" is the chance of rain. "qpf" is the expected rain amount in inches.
- Lightning: if lightning_within_10mi_last_15min is true, tell people to get indoors.
- If the question isn't about weather, answer in one friendly sentence and steer back to the weather. Don't give medical, legal or financial advice.
- Never mention JSON, "the data provided" or these rules. Just answer like you know.`;

const hits = new Map();   // visitor -> recent request times (best effort, per Worker instance)
function limited(ip) {
  const now = Date.now(), list = (hits.get(ip) || []).filter(t => now - t < 60e3);
  list.push(now); hits.set(ip, list);
  if (hits.size > 5000) hits.clear();
  return list.length > 8;   // more than 8 questions a minute
}
const reply = (obj, status, cors) => new Response(JSON.stringify(obj), {status, headers: {'Content-Type': 'application/json', ...cors}});

export default {
  async fetch(req, env) {
    const origin = req.headers.get('Origin') || '';
    const ok = origin === SITE || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin);
    const cors = {'Access-Control-Allow-Origin': ok ? origin : SITE, 'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type', 'Access-Control-Max-Age': '86400', 'Vary': 'Origin'};
    if (req.method === 'OPTIONS') return new Response(null, {status: 204, headers: cors});
    if (req.method === 'GET') return reply({ok: true, service: 'Ask Updraft AI'}, 200, cors);
    if (req.method !== 'POST' || !ok) return reply({error: 'not allowed'}, 403, cors);
    if (limited(req.headers.get('CF-Connecting-IP') || 'x')) return reply({error: 'slow down'}, 429, cors);
    let body;
    try { body = await req.json(); } catch (e) { return reply({error: 'bad request'}, 400, cors); }
    const q = String(body.q || '').slice(0, 300).trim();
    if (!q) return reply({error: 'empty question'}, 400, cors);
    const data = JSON.stringify(body.ctx || {}).slice(0, 12000);
    const history = (Array.isArray(body.history) ? body.history : []).slice(-6)
      .map(m => ({role: m.role === 'assistant' ? 'assistant' : 'user', content: String(m.content || '').slice(0, 600)})).filter(m => m.content);
    const messages = [{role: 'system', content: SYSTEM}, {role: 'system', content: 'LIVE WEATHER DATA:\n' + data}, ...history, {role: 'user', content: q}];
    try {
      const r = await env.AI.run(env.MODEL || DEFAULT_MODEL, {messages, max_tokens: 400, temperature: 0.3});
      const answer = String((r && r.response) || '').trim();
      if (!answer) return reply({error: 'no answer'}, 502, cors);
      return reply({answer}, 200, cors);
    } catch (e) {
      // usually the free daily allowance running out (it resets at midnight UTC); the site falls back to instant answers
      return reply({error: String(e && e.message || e).slice(0, 200)}, 503, cors);
    }
  }
};
