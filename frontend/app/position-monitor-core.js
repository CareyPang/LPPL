/* 持仓监控 · 纯计算部分
   计划价位由用户在本机填写，只存在浏览器本地（lppl.monitor.v1），不进地址、不上传。
   本文件只把“现价离每一档还差多少、今天有没有碰到”算出来，不产生买卖建议。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PositionMonitorCore = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var KEY = 'lppl.monitor.v1', LOG_KEY = 'lppl.monitor.log.v1', NEAR = 1.5, LOG_MAX = 200;
  var KINDS = {
    down: '回落到价', up: '上涨到价', close_below: '收盘跌破', close_above: '收盘站上'
  };
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var pos = function (v) { var n = Number(v); return v !== null && v !== '' && isFinite(n) && n > 0 ? n : null; };
  var text = function (v, max) { return String(v == null ? '' : v).replace(/\s+/g, ' ').trim().slice(0, max); };

  function symbolOf(code) {
    var v = String(code || '').trim().toLowerCase().replace(/^(sh|sz|bj)/, '');
    if (!/^\d{6}$/.test(v)) return null;
    if (/^92/.test(v) || /^[48]/.test(v)) return 'bj' + v;
    if (/^[69]/.test(v)) return 'sh' + v;
    if (/^[03]/.test(v)) return 'sz' + v;
    return null;
  }

  function normalizeLevel(raw, i) {
    if (!raw || !Object.prototype.hasOwnProperty.call(KINDS, raw.kind)) return null;
    var lo = pos(raw.lo), hi = pos(raw.hi);
    if (lo === null) return null;
    if (raw.kind !== 'down' || hi === lo) hi = null;
    if (hi !== null && hi < lo) { var t = lo; lo = hi; hi = t; }
    return { id: text(raw.id, 24) || 'L' + (i + 1), kind: raw.kind, lo: lo, hi: hi, label: text(raw.label, 24), action: text(raw.action, 80) };
  }
  function normalize(raw) {
    var items = raw && Array.isArray(raw.items) ? raw.items : [], seen = {}, out = [];
    items.forEach(function (it) {
      var sym = symbolOf(it && it.code);
      if (!sym || seen[sym] || out.length >= 30) return;
      seen[sym] = 1;
      var ids = {}, levels = (Array.isArray(it.levels) ? it.levels : []).map(normalizeLevel).filter(Boolean).slice(0, 12);
      levels.forEach(function (l, i) { while (ids[l.id]) l.id = 'L' + (i + 1) + '_' + Object.keys(ids).length; ids[l.id] = 1; });
      out.push({ code: sym.slice(2), symbol: sym, name: text(it.name, 16), note: text(it.note, 120), levels: levels });
    });
    return { version: 1, items: out };
  }
  function parseImport(input) {
    var data;
    try { data = JSON.parse(String(input)); } catch (e) { return { error: '不是有效的配置文本（需要 JSON）' }; }
    var config = normalize(data);
    if (!config.items.length) return { error: '配置里没有可识别的 6 位股票代码' };
    return { config: config };
  }

  /* 日线统计：bars 为已收盘的不复权日线；行情日期晚于最后一根时，把今天的现价、最高、最低并进去 */
  function stats(bars, quote) {
    var rows = (Array.isArray(bars) ? bars : []).filter(function (b) { return b && num(b.close) && num(b.high) && num(b.low); });
    var day = quoteDay(quote), live = false;
    if (quote && num(quote.price) && day && rows.length && rows[rows.length - 1].date < day) {
      rows = rows.concat({ date: day, open: quote.open, high: num(quote.high) ? quote.high : quote.price,
        low: num(quote.low) ? quote.low : quote.price, close: quote.price, volume: null });
      live = true;
    }
    var n = rows.length, closes = rows.map(function (b) { return b.close; });
    var ma = function (k) { if (n < k) return null; var s = 0; for (var i = n - k; i < n; i++) s += closes[i]; return s / k; };
    var ext = function (k, key, fn) { if (n < k) return null; return fn.apply(null, rows.slice(n - k).map(function (b) { return b[key]; })); };
    var closed = live ? rows.slice(0, -1) : rows, last10 = closed.slice(-10);
    var amp = last10.length === 10 ? last10.reduce(function (s, b) { return s + (b.high - b.low); }, 0) / 10 : null;
    var ret = function (k) { return n > k ? (closes[n - 1] / closes[n - 1 - k] - 1) * 100 : null; };
    var hi60 = ext(60, 'high', Math.max), lo60 = ext(60, 'low', Math.min), px = n ? closes[n - 1] : null;
    return { n: n, live: live, asof: n ? rows[n - 1].date : null, rows: rows,
      ma5: ma(5), ma10: ma(10), ma20: ma(20), ma60: ma(60),
      hi20: ext(20, 'high', Math.max), lo20: ext(20, 'low', Math.min), hi60: hi60, lo60: lo60,
      amp10: amp, ret5: ret(5), ret20: ret(20),
      pos60: num(hi60) && num(lo60) && hi60 > lo60 && num(px) ? (px - lo60) / (hi60 - lo60) * 100 : null };
  }

  /* 两个日线来源里取截止日更新的一个；今天的盘中那根去掉（由实时行情补）。
     最后一根比行情日早 12 天以上视为过期，不拿来算均线。 */
  function pickDaily(market, kline, day) {
    var a = (Array.isArray(market) ? market : []).filter(function (b) { return b && typeof b.date === 'string'; });
    var b = (Array.isArray(kline) ? kline : []).filter(function (x) { return x && typeof x.t === 'string'; })
      .map(function (x) { return { date: x.t.slice(0, 10), open: x.o, high: x.h, low: x.l, close: x.c, volume: x.v }; });
    if (day) { a = a.filter(function (x) { return x.date < day; }); b = b.filter(function (x) { return x.date < day; }); }
    var la = a.length ? a[a.length - 1].date : '', lb = b.length ? b[b.length - 1].date : '';
    var bars = la >= lb ? a : b, last = la >= lb ? la : lb;
    if (!bars.length) return { bars: [], asof: null, source: null, stale: false };
    var gap = day ? (Date.parse(day) - Date.parse(last)) / 86400000 : 0;
    return { bars: bars, asof: last, source: la >= lb ? '不复权' : '前复权', stale: gap > 12 };
  }

  /* 30 分钟线：今天的累计成交量、按 30 分钟线估算的成交均价、和此前 5 日同一时段累计量之比 */
  function intraday(bars, day) {
    var byDay = {}, order = [];
    (Array.isArray(bars) ? bars : []).forEach(function (b) {
      if (!b || typeof b.t !== 'string' || !num(b.v)) return;
      var d = b.t.slice(0, 10);
      if (!byDay[d]) { byDay[d] = []; order.push(d); }
      byDay[d].push(b);
    });
    var today = day && byDay[day];
    if (!today || !today.length) return null;
    var k = today.length, sum = function (list) { return list.reduce(function (s, b) { return s + b.v; }, 0); };
    var vol = sum(today), pv = today.reduce(function (s, b) { return s + (b.h + b.l + b.c) / 3 * b.v; }, 0);
    var prior = order.filter(function (d) { return d < day; }).slice(-5).filter(function (d) { return byDay[d].length >= k; });
    var base = prior.length === 5 ? prior.reduce(function (s, d) { return s + sum(byDay[d].slice(0, k)); }, 0) / 5 : null;
    return { day: day, bars: today, last: today[k - 1].t, volume: vol, vwap: vol > 0 ? pv / vol : null,
      ratio: base > 0 ? vol / base : null, recent: order.slice(-5).reduce(function (a, d) { return a.concat(byDay[d]); }, []) };
  }

  function quoteDay(quote) {
    var t = quote && String(quote.time || '');
    return /^\d{14}$/.test(t) ? t.slice(0, 4) + '-' + t.slice(4, 6) + '-' + t.slice(6, 8) : null;
  }
  function quoteClosed(quote) {
    var t = quote && String(quote.time || '');
    return /^\d{14}$/.test(t) && Number(t.slice(8, 12)) >= 1500;
  }
  var pct = function (a, b) { return num(a) && num(b) && b > 0 ? (a / b - 1) * 100 : null; };

  /* 一档计划的状态。state：hit 已触发；zone 在区间内；wait_close 盘中已越线、收盘才算；near 差 1.5% 以内；far 未到；unknown 没有行情 */
  function evaluate(level, quote) {
    if (!quote || !num(quote.price)) return { state: 'unknown', dist: null, text: '没有行情' };
    var p = quote.price, closed = quoteClosed(quote), lo = level.lo, hi = level.hi, trig, dist;
    var low = num(quote.low) ? quote.low : p, high = num(quote.high) ? quote.high : p;
    if (level.kind === 'down') {
      trig = hi === null ? lo : hi; dist = pct(trig, p);
      if (hi !== null && p <= hi && p >= lo) return { state: 'zone', dist: 0, trigger: trig, text: '现价在区间内' };
      if (p < lo) return { state: 'hit', dist: pct(lo, p), trigger: trig, below: true, text: hi === null ? '现价已在该价下方' : '现价已跌到区间下方' };
      if (low <= trig) return { state: 'hit', dist: dist, trigger: trig, text: '今天最低 ' + low.toFixed(2) + ' 碰到过，现价已回到上方' };
      return { state: -dist <= NEAR ? 'near' : 'far', dist: dist, trigger: trig, text: '还差 ' + Math.abs(dist).toFixed(1) + '%' };
    }
    if (level.kind === 'up') {
      trig = lo; dist = pct(trig, p);
      if (p >= trig) return { state: 'hit', dist: dist, trigger: trig, text: '现价已在该价上方' };
      if (high >= trig) return { state: 'hit', dist: dist, trigger: trig, text: '今天最高 ' + high.toFixed(2) + ' 碰到过，现价已回到下方' };
      return { state: dist <= NEAR ? 'near' : 'far', dist: dist, trigger: trig, text: '还差 ' + Math.abs(dist).toFixed(1) + '%' };
    }
    var below = level.kind === 'close_below', crossed = below ? p < lo : p > lo;
    dist = pct(lo, p);
    if (crossed) return closed
      ? { state: 'hit', dist: dist, trigger: lo, text: '收盘' + (below ? '跌破' : '站上') }
      : { state: 'wait_close', dist: dist, trigger: lo, text: '盘中已' + (below ? '跌破' : '站上') + '，收盘才算' };
    return { state: Math.abs(dist) <= NEAR ? 'near' : 'far', dist: dist, trigger: lo, text: (closed ? '收盘未' + (below ? '跌破' : '站上') + '，' : '') + '还差 ' + Math.abs(dist).toFixed(1) + '%' };
  }

  /* 价位梯：计划价位、参考价位（均线、近期高低、今日高低、昨收）和现价按价格从高到低排在一起 */
  function ladder(item, st, quote, intra) {
    var rows = [], add = function (price, type, label, extra) { if (num(price) && price > 0) rows.push(Object.assign({ price: price, type: type, label: label }, extra || {})); };
    (item.levels || []).forEach(function (l) {
      var ev = evaluate(l, quote), name = l.label || KINDS[l.kind];
      add(l.lo, 'plan', name + (l.hi !== null ? '（下沿）' : ''), { level: l, ev: ev });
      if (l.hi !== null) add(l.hi, 'plan', name + '（上沿）', { level: l, ev: ev });
    });
    if (st) {
      add(st.ma5, 'ref', '5 日线'); add(st.ma10, 'ref', '10 日线'); add(st.ma20, 'ref', '20 日线'); add(st.ma60, 'ref', '60 日线');
      add(st.hi20, 'ref', '20 日最高'); add(st.lo20, 'ref', '20 日最低'); add(st.hi60, 'ref', '60 日最高'); add(st.lo60, 'ref', '60 日最低');
    }
    if (quote && num(quote.price)) {
      add(quote.high, 'day', '今日最高'); add(quote.low, 'day', '今日最低'); add(quote.prev_close, 'day', '昨收');
      if (intra && num(intra.vwap)) add(intra.vwap, 'day', '今日均价（估）');
      add(quote.price, 'now', '现价');
    }
    var p = quote && num(quote.price) ? quote.price : null;
    rows.forEach(function (r) { r.dist = r.type === 'now' ? 0 : pct(r.price, p); });
    var rank = { now: 0, plan: 1, day: 2, ref: 3 };
    return rows.sort(function (a, b) { return b.price - a.price || rank[a.type] - rank[b.type]; });
  }

  var ORDER = { hit: 0, zone: 0, wait_close: 1, near: 2, far: 3, unknown: 4 };
  function summarize(items, quotes) {
    var out = { hit: 0, wait_close: 0, near: 0, far: 0, unknown: 0, rows: [] };
    (items || []).forEach(function (it) {
      (it.levels || []).forEach(function (l) {
        var ev = evaluate(l, quotes && quotes[it.symbol]), key = ev.state === 'zone' ? 'hit' : ev.state;
        out[key] += 1; out.rows.push({ item: it, level: l, ev: ev });
      });
    });
    out.rows.sort(function (a, b) { return ORDER[a.ev.state] - ORDER[b.ev.state] || Math.abs(a.ev.dist == null ? 1e9 : a.ev.dist) - Math.abs(b.ev.dist == null ? 1e9 : b.ev.dist); });
    return out;
  }

  /* 触发日志：同一只股票、同一档、同一行情日、同一状态只记一次 */
  function logKey(symbol, level, ev, day) { return [day, symbol, level.id, level.kind, level.lo, level.hi, ev.state].join('|'); }
  function appendLog(log, items, quotes, nowIso) {
    var list = Array.isArray(log) ? log.slice() : [], have = {}, fresh = [];
    list.forEach(function (r) { have[r.key] = 1; });
    (items || []).forEach(function (it) {
      var q = quotes && quotes[it.symbol], day = quoteDay(q);
      if (!day) return;
      (it.levels || []).forEach(function (l) {
        var ev = evaluate(l, q);
        if (ev.state !== 'hit' && ev.state !== 'zone' && ev.state !== 'wait_close') return;
        var key = logKey(it.symbol, l, ev, day);
        if (have[key]) return;
        have[key] = 1;
        var row = { key: key, at: nowIso, day: day, quote_time: q.time, symbol: it.symbol, name: it.name, price: q.price,
          label: l.label || KINDS[l.kind], kind: l.kind, lo: l.lo, hi: l.hi, state: ev.state, text: ev.text, action: l.action };
        list.push(row); fresh.push(row);
      });
    });
    return { log: list.slice(-LOG_MAX), fresh: fresh };
  }

  /* 交易时段（上海时间，周一到周五；不含节假日判断） */
  function session(now) {
    var parts = {};
    new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false })
      .formatToParts(now).forEach(function (p) { parts[p.type] = p.value; });
    var m = Number(parts.hour) % 24 * 60 + Number(parts.minute);
    if (parts.weekday === 'Sat' || parts.weekday === 'Sun') return 'closed';
    if (m >= 555 && m < 690 || m >= 780 && m < 900) return 'open';
    if (m >= 690 && m < 780) return 'noon';
    return m < 555 ? 'pre' : 'closed';
  }

  return { KEY: KEY, LOG_KEY: LOG_KEY, NEAR: NEAR, KINDS: KINDS, symbolOf: symbolOf, normalize: normalize, parseImport: parseImport,
    stats: stats, pickDaily: pickDaily, intraday: intraday, quoteDay: quoteDay, quoteClosed: quoteClosed, evaluate: evaluate, ladder: ladder,
    summarize: summarize, appendLog: appendLog, session: session };
});
