/* 持仓监控 · 页面
   行情、日线、30 分钟线都走 window.LPPL 已有的只读接口；计划价位只存在本机浏览器。 */
(function () {
  'use strict';
  var C = window.PositionMonitorCore, L = window.LPPL, root = document.getElementById('pm-root');
  if (!C || !root) return;
  var INDEX = [['sh000001', '上证指数'], ['sz399006', '创业板指'], ['sh000688', '科创50'], ['sh000852', '中证1000']];
  var state = { config: read(C.KEY, { items: [] }), log: read(C.LOG_KEY, []), quotes: {}, daily: {}, intra: {}, names: {},
    errors: {}, quoteError: '', quoteRetries: 0, fetchedAt: null, editing: null, panel: null, notice: '', timer: null, busy: false };
  state.config = C.normalize(state.config);
  if (!Array.isArray(state.log)) state.log = [];
  state.seen = {}; state.log.forEach(function (r) { if (r && r.key) state.seen[r.key] = 1; });

  function storage() { try { var s = window.localStorage; s.getItem(C.KEY); return s; } catch (e) { return null; } }
  function read(key, fallback) { try { var s = storage(); return s ? JSON.parse(s.getItem(key) || 'null') || fallback : fallback; } catch (e) { return fallback; } }
  function write(key, value) { try { var s = storage(); if (!s) return false; s.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; } }
  function saveConfig() { state.config = C.normalize(state.config); if (!write(C.KEY, state.config)) state.notice = '浏览器不允许本地存储，关闭页面后计划不会保留。'; }

  var esc = function (v) { return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var f2 = function (v) { return num(v) ? v.toFixed(2) : '—'; };
  var sp = function (v, d) { return num(v) ? (v > 0 ? '+' : '') + v.toFixed(d == null ? 2 : d) + '%' : '—'; };
  var dir = function (v) { return !num(v) || v === 0 ? '' : v > 0 ? ' up' : ' dn'; };
  var vol = function (v) { return !num(v) ? '—' : v >= 1e8 ? (v / 1e8).toFixed(2) + ' 亿股' : (v / 1e4).toFixed(0) + ' 万股'; };
  var qtime = function (q) { var t = q && String(q.time || ''); return /^\d{14}$/.test(t) ? t.slice(4, 6) + '-' + t.slice(6, 8) + ' ' + t.slice(8, 10) + ':' + t.slice(10, 12) + ':' + t.slice(12, 14) : '—'; };
  var STATE_TEXT = { hit: '已触发', zone: '在区间内', wait_close: '等收盘确认', near: '接近', far: '未到', unknown: '无行情' };
  var SESSION_TEXT = { open: '交易中 · 每 15 秒刷新', noon: '午间休市 · 每分钟刷新', pre: '未开盘 · 每分钟刷新', closed: '已收盘 · 每 5 分钟刷新' };
  var levelRange = function (l) { return l.hi !== null ? f2(l.lo) + '–' + f2(l.hi) : f2(l.lo); };

  /* ---------- 取数 ---------- */
  function loadQuotes() {
    var symbols = INDEX.map(function (x) { return x[0]; }).concat(state.config.items.map(function (x) { return x.symbol; }));
    if (!L || typeof L.quote !== 'function') { state.quoteError = '行情接口不可用'; return Promise.resolve(); }
    return L.quote(symbols).then(function (res) {
      state.quotes = Object.assign({}, state.quotes, (res && res.quotes) || {});
      state.missing = (res && res.missing) || []; state.quoteError = ''; state.quoteRetries = 0;
      state.missing.forEach(function (sym) { delete state.quotes[sym]; });   // 这次没取到的不沿用旧价
      state.fetchedAt = new Date();
    }).catch(function (e) { state.quoteError = '行情没有取到：' + (e && e.message || '网络错误') + '。正在自动重试，下面是上一次取到的数据。'; });
  }
  function loadBars(item, force) {
    var jobs = [];
    if (force || !state.daily[item.symbol]) {
      var got = { m: null, k: null, err: '' };
      jobs.push(Promise.all([
        L.stock.market(item.code).then(function (d) { got.m = d.price || []; if (d.name) state.names[item.symbol] = d.name; }).catch(function (e) { got.err = e && e.message || '网络错误'; }),
        L.stock.kline(item.code, 'd').then(function (d) { got.k = d.bars || []; }).catch(function () { /* 备用来源，取不到就只用第一个 */ })
      ]).then(function () {
        if (!got.m && !got.k) { state.errors[item.symbol] = '日线没有取到：' + got.err; return; }
        var prev = state.daily[item.symbol] || {};
        state.daily[item.symbol] = { m: got.m || prev.m || null, k: got.k || prev.k || null }; delete state.errors[item.symbol];
      }));
    }
    jobs.push(L.stock.kline(item.code, '30').then(function (d) { state.intra[item.symbol] = d.bars || []; }).catch(function () { /* 30 分钟线缺失时相关格显示为缺 */ }));
    return Promise.all(jobs);
  }
  var tick = 0;
  function refresh(full) {
    if (state.busy) return; state.busy = true;
    var jobs = [loadQuotes()];
    if (full || tick % 20 === 0) state.config.items.forEach(function (it) { jobs.push(loadBars(it, full)); });
    else state.config.items.forEach(function (it) {
      var got = state.daily[it.symbol], day = C.quoteDay(state.quotes[it.symbol]);
      var bad = state.errors[it.symbol] || got && day && C.pickDaily(got.m, got.k, day).stale;   // 没取到或过期的，每 4 次刷新重试一次
      if (!got && !state.errors[it.symbol]) jobs.push(loadBars(it)); else if (bad && tick % 4 === 0) jobs.push(loadBars(it, true));
    });
    tick += 1;
    Promise.all(jobs).then(function () {
      state.busy = false;
      var res = C.appendLog(state.log, state.config.items, state.quotes, new Date().toISOString());
      // 本页已经记过的不再记：清空日志后（包括在另一个标签页清空）不会马上又写回来、重复通知
      var fresh = res.fresh.filter(function (r) { return !state.seen[r.key]; });
      res.log.forEach(function (r) { state.seen[r.key] = 1; });
      if (fresh.length) { state.log = state.log.concat(fresh).slice(-200); write(C.LOG_KEY, state.log); notify(fresh); }
      if (!state.editing && !state.panel) render(); else renderTop();
      schedule();
    });
  }
  function schedule() {
    clearTimeout(state.timer);
    var ms;
    if (state.quoteError && state.quoteRetries < 2) {
      ms = state.quoteRetries === 0 ? 1500 : 3000;
      state.quoteRetries += 1;
    } else {
      var s = C.session(new Date());
      ms = s === 'open' ? 15000 : s === 'closed' ? 300000 : 60000;
    }
    state.timer = setTimeout(function () { if (!document.hidden) refresh(false); else schedule(); }, ms);
  }
  function notify(rows) {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    rows.slice(0, 3).forEach(function (r) {
      try { new Notification((r.name || r.symbol) + ' ' + f2(r.price) + '：' + r.label + ' ' + (r.hi != null ? f2(r.lo) + '–' + f2(r.hi) : f2(r.lo)), { body: r.text + (r.action ? '。你写的做法：' + r.action : ''), tag: r.key }); } catch (e) { /* 通知失败不影响页面 */ }
    });
  }

  /* ---------- 画图 ---------- */
  function candles(st, item, quote) {
    var rows = st.rows.slice(-60);
    if (rows.length < 5) return '<p class="pm-empty">日线不足，无法画图。</p>';
    var W = 560, H = 230, padL = 6, padR = 52, padT = 8, padB = 18, plans = [];
    item.levels.forEach(function (l) { plans.push({ p: l.lo, l: l }); if (l.hi !== null) plans.push({ p: l.hi, l: l }); });
    var hi = Math.max.apply(null, rows.map(function (b) { return b.high; })), lo = Math.min.apply(null, rows.map(function (b) { return b.low; }));
    plans.forEach(function (x) { if (x.p < hi * 1.25 && x.p > lo * 0.75) { hi = Math.max(hi, x.p); lo = Math.min(lo, x.p); } });
    var span = hi - lo || 1; hi += span * 0.04; lo -= span * 0.04;
    var y = function (p) { return padT + (hi - p) / (hi - lo) * (H - padT - padB); }, step = (W - padL - padR) / rows.length, bw = Math.max(1.5, step * 0.62);
    var out = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="pm-k" role="img" aria-label="近 60 个交易日 K 线和计划价位">';
    for (var g = 0; g <= 4; g++) { var gp = lo + (hi - lo) * g / 4; out += '<line class="g" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(gp).toFixed(1) + '" y2="' + y(gp).toFixed(1) + '"/><text class="ax" x="' + (W - padR + 4) + '" y="' + (y(gp) + 3).toFixed(1) + '">' + gp.toFixed(2) + '</text>'; }
    item.levels.forEach(function (l) {
      if (l.hi !== null && l.hi <= hi && l.lo >= lo) out += '<rect class="zone ' + l.kind + '" x="' + padL + '" width="' + (W - padL - padR) + '" y="' + y(l.hi).toFixed(1) + '" height="' + Math.max(1, y(l.lo) - y(l.hi)).toFixed(1) + '"/>';
    });
    [['ma10', 10], ['ma20', 20]].forEach(function (m) {
      var all = st.rows, k = m[1], pts = [];
      rows.forEach(function (b, i) { var idx = all.length - rows.length + i; if (idx + 1 < k) return; var s = 0; for (var j = idx - k + 1; j <= idx; j++) s += all[j].close; pts.push((padL + step * (i + 0.5)).toFixed(1) + ',' + y(s / k).toFixed(1)); });
      if (pts.length > 1) out += '<polyline class="' + m[0] + '" points="' + pts.join(' ') + '"/>';
    });
    rows.forEach(function (b, i) {
      var x = padL + step * (i + 0.5), up = b.close >= (num(b.open) ? b.open : b.close), o = num(b.open) ? b.open : b.close;
      out += '<g class="' + (up ? 'cu' : 'cd') + (st.live && i === rows.length - 1 ? ' live' : '') + '"><line x1="' + x.toFixed(1) + '" x2="' + x.toFixed(1) + '" y1="' + y(b.high).toFixed(1) + '" y2="' + y(b.low).toFixed(1) + '"/><rect x="' + (x - bw / 2).toFixed(1) + '" width="' + bw.toFixed(1) + '" y="' + y(Math.max(o, b.close)).toFixed(1) + '" height="' + Math.max(1, Math.abs(y(o) - y(b.close))).toFixed(1) + '"/></g>';
    });
    plans.forEach(function (x) {
      if (x.p > hi || x.p < lo) return;
      out += '<line class="plan ' + x.l.kind + '" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(x.p).toFixed(1) + '" y2="' + y(x.p).toFixed(1) + '"/><text class="pl ' + x.l.kind + '" x="' + (W - padR + 4) + '" y="' + (y(x.p) + 3).toFixed(1) + '">' + x.p.toFixed(2) + '</text>';
    });
    if (quote && num(quote.price)) out += '<line class="nowl" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(quote.price).toFixed(1) + '" y2="' + y(quote.price).toFixed(1) + '"/>';
    out += '<text class="ax" x="' + padL + '" y="' + (H - 4) + '">' + esc(rows[0].date) + '</text><text class="ax" text-anchor="end" x="' + (W - padR) + '" y="' + (H - 4) + '">' + esc(rows[rows.length - 1].date) + (st.live ? '（盘中）' : '') + '</text></svg>';
    return out;
  }
  function minuteChart(intra, item, quote) {
    if (!intra || intra.recent.length < 4) return '<p class="pm-empty">没有取到 30 分钟线。</p>';
    var rows = intra.recent, W = 560, H = 150, padL = 6, padR = 52, padT = 8, padB = 18;
    var hi = Math.max.apply(null, rows.map(function (b) { return b.h; })), lo = Math.min.apply(null, rows.map(function (b) { return b.l; }));
    var span = hi - lo || 1; hi += span * 0.06; lo -= span * 0.06;
    var y = function (p) { return padT + (hi - p) / (hi - lo) * (H - padT - padB); }, step = (W - padL - padR) / rows.length, bw = Math.max(1.5, step * 0.6);
    var out = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="pm-k" role="img" aria-label="近 5 个交易日 30 分钟线">', prev = '';
    for (var g = 0; g <= 3; g++) { var gp = lo + (hi - lo) * g / 3; out += '<line class="g" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(gp).toFixed(1) + '" y2="' + y(gp).toFixed(1) + '"/><text class="ax" x="' + (W - padR + 4) + '" y="' + (y(gp) + 3).toFixed(1) + '">' + gp.toFixed(2) + '</text>'; }
    rows.forEach(function (b, i) {
      var x = padL + step * (i + 0.5), d = b.t.slice(5, 10);
      if (d !== prev) { out += '<line class="sep" x1="' + (x - step / 2).toFixed(1) + '" x2="' + (x - step / 2).toFixed(1) + '" y1="' + padT + '" y2="' + (H - padB) + '"/><text class="ax" x="' + (x - step / 2 + 2).toFixed(1) + '" y="' + (H - 4) + '">' + d + '</text>'; prev = d; }
      out += '<g class="' + (b.c >= b.o ? 'cu' : 'cd') + '"><line x1="' + x.toFixed(1) + '" x2="' + x.toFixed(1) + '" y1="' + y(b.h).toFixed(1) + '" y2="' + y(b.l).toFixed(1) + '"/><rect x="' + (x - bw / 2).toFixed(1) + '" width="' + bw.toFixed(1) + '" y="' + y(Math.max(b.o, b.c)).toFixed(1) + '" height="' + Math.max(1, Math.abs(y(b.o) - y(b.c))).toFixed(1) + '"/></g>';
    });
    item.levels.forEach(function (l) { [l.lo, l.hi].forEach(function (p) { if (p !== null && p <= hi && p >= lo) out += '<line class="plan ' + l.kind + '" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(p).toFixed(1) + '" y2="' + y(p).toFixed(1) + '"/><text class="pl ' + l.kind + '" x="' + (W - padR + 4) + '" y="' + (y(p) + 3).toFixed(1) + '">' + p.toFixed(2) + '</text>'; }); });
    return out + '</svg>';
  }

  /* ---------- 各块 ---------- */
  function topHtml() {
    var s = C.session(new Date()), sum = C.summarize(state.config.items, state.quotes);
    var idx = INDEX.map(function (x) { var q = state.quotes[x[0]]; return '<div class="pm-idx"><span>' + x[1] + '</span><b class="m">' + (q ? f2(q.price) : '—') + '</b><em class="m' + dir(q && q.pct) + '">' + (q ? sp(q.pct) : '缺') + '</em></div>'; }).join('');
    var any = state.config.items.map(function (it) { return state.quotes[it.symbol]; }).filter(Boolean)[0] || state.quotes[INDEX[0][0]];
    var perm = !('Notification' in window) ? '<span class="pm-pill">此浏览器不支持通知</span>'
      : Notification.permission === 'granted' ? '<span class="pm-pill ok">触发时弹通知：已开</span>'
      : '<button type="button" class="pm-btn" data-act="notify">开启触发通知</button>';
    return '<div class="pm-bar"><div class="pm-status"><span class="pm-pill ' + s + '"><i></i>' + SESSION_TEXT[s] + '</span>' +
      '<span class="pm-pill">行情时间 <b class="m">' + qtime(any) + '</b>（腾讯）</span>' + perm +
      '<button type="button" class="pm-btn" data-act="refresh">立即刷新</button></div><div class="pm-idxs">' + idx + '</div></div>' +
      (state.quoteError ? '<p class="pm-warn">' + esc(state.quoteError) + '</p>' : '') + (state.notice ? '<p class="pm-warn">' + esc(state.notice) + '</p>' : '') +
      '<div class="pm-sum"><div class="pm-kpi hit"><b class="m">' + sum.hit + '</b><span>已触发 / 在区间内</span></div><div class="pm-kpi wait"><b class="m">' + sum.wait_close + '</b><span>盘中越线，等收盘确认</span></div>' +
      '<div class="pm-kpi near"><b class="m">' + sum.near + '</b><span>接近（差 ' + C.NEAR + '% 以内）</span></div><div class="pm-kpi"><b class="m">' + sum.far + '</b><span>未到</span></div>' +
      '<div class="pm-kpi"><b class="m">' + state.config.items.length + '</b><span>监控股票</span></div></div>' + boardHtml(sum);
  }
  function boardHtml(sum) {
    if (!sum.rows.length) return '';
    var body = sum.rows.map(function (r) {
      var q = state.quotes[r.item.symbol], nm = r.item.name || state.names[r.item.symbol] || r.item.code;
      return '<tr class="s-' + r.ev.state + '"><td><a href="#pm-' + r.item.symbol + '">' + esc(nm) + '</a><small class="m">' + r.item.code + '</small></td><td class="m r">' + (q ? f2(q.price) : '—') + '</td><td class="m r' + dir(q && q.pct) + '">' + (q ? sp(q.pct) : '—') + '</td>' +
        '<td>' + esc(r.level.label || C.KINDS[r.level.kind]) + '<small>' + C.KINDS[r.level.kind] + '</small></td><td class="m r">' + levelRange(r.level) + '</td><td class="m r">' + (r.ev.dist == null ? '—' : sp(r.ev.dist, 1)) + '</td>' +
        '<td><span class="pm-tag ' + r.ev.state + '">' + STATE_TEXT[r.ev.state] + '</span></td><td class="pm-act">' + esc(r.ev.text) + (r.level.action ? '<small>你写的做法：' + esc(r.level.action) + '</small>' : '') + '</td></tr>';
    }).join('');
    return '<section class="pm-card"><h2>全部计划价位<small>按离触发的远近排序；“到价位的距离”= 价位 ÷ 现价 − 1</small></h2><div class="pm-scroll"><table class="pm-table"><thead><tr><th>股票</th><th class="r">现价</th><th class="r">今日</th><th>计划</th><th class="r">价位</th><th class="r">到价位的距离</th><th>状态</th><th>说明</th></tr></thead><tbody>' + body + '</tbody></table></div></section>';
  }
  function cardHtml(item) {
    var q = state.quotes[item.symbol], got = state.daily[item.symbol], name = item.name || state.names[item.symbol] || item.code;
    var today = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10);
    var dl = got ? C.pickDaily(got.m, got.k, C.quoteDay(q) || today) : null, old = dl && (dl.stale || !dl.bars.length);
    var st = dl && !old ? C.stats(dl.bars, q) : null, intra = C.intraday(state.intra[item.symbol], C.quoteDay(q));
    var head = '<header class="pm-h"><div><h2>' + esc(name) + '<small class="m">' + item.symbol.toUpperCase() + '</small></h2>' + (item.note ? '<p>' + esc(item.note) + '</p>' : '') + '</div>' +
      '<div class="pm-px"><b class="m' + dir(q && q.pct) + '">' + (q ? f2(q.price) : '—') + '</b><em class="m' + dir(q && q.pct) + '">' + (q ? (q.change > 0 ? '+' : '') + f2(q.change) + '　' + sp(q.pct) : '没有行情') + '</em><small class="m">' + qtime(q) + '</small></div>' +
      '<div class="pm-tools"><a class="pm-btn" href="chart.html?code=' + item.code + '&kind=stock&from=monitor.html">K 线页</a><button type="button" class="pm-btn" data-act="edit" data-sym="' + item.symbol + '">编辑计划</button><button type="button" class="pm-btn danger" data-act="remove" data-sym="' + item.symbol + '">移除</button></div></header>';
    if (state.editing === item.symbol) return '<article class="pm-card pm-stock" id="pm-' + item.symbol + '">' + head + editHtml(item) + '</article>';
    var cell = function (k, v, sub, cls) { return '<div class="pm-cell"><span>' + k + '</span><b class="m' + (cls || '') + '">' + v + '</b>' + (sub ? '<small class="m">' + sub + '</small>' : '') + '</div>'; };
    var rel = function (v) { return q && num(v) ? '现价' + (q.price >= v ? '高 ' : '低 ') + Math.abs((q.price / v - 1) * 100).toFixed(1) + '%' : ''; };
    var grid = '<div class="pm-grid">' +
      cell('今开', q ? f2(q.open) : '—', q && num(q.open) && num(q.prev_close) ? '较昨收 ' + sp((q.open / q.prev_close - 1) * 100) : '') +
      cell('最高', q ? f2(q.high) : '—', q && num(q.high) ? '现价距高点 ' + sp((q.price / q.high - 1) * 100) : '') +
      cell('最低', q ? f2(q.low) : '—', q && num(q.low) ? '现价距低点 ' + sp((q.price / q.low - 1) * 100) : '') +
      cell('昨收', q ? f2(q.prev_close) : '—', q && num(q.high) && num(q.low) && num(q.prev_close) ? '今日振幅 ' + ((q.high - q.low) / q.prev_close * 100).toFixed(2) + '%' : '') +
      cell('今日均价（估）', intra ? f2(intra.vwap) : '缺', intra ? rel(intra.vwap) : '30 分钟线没取到') +
      cell('量比（估）', intra && num(intra.ratio) ? intra.ratio.toFixed(2) : '缺', intra ? '截至 ' + intra.last.slice(11, 16) + '，' + vol(intra.volume) : '') +
      cell('5 日线', st ? f2(st.ma5) : '—', st ? rel(st.ma5) : '') + cell('10 日线', st ? f2(st.ma10) : '—', st ? rel(st.ma10) : '') +
      cell('20 日线', st ? f2(st.ma20) : '—', st ? rel(st.ma20) : '') + cell('60 日线', st ? f2(st.ma60) : '—', st ? rel(st.ma60) : '') +
      cell('20 日最高 / 最低', st ? f2(st.hi20) + ' / ' + f2(st.lo20) : '—', '') + cell('60 日最高 / 最低', st ? f2(st.hi60) + ' / ' + f2(st.lo60) : '—', st && num(st.pos60) ? '现价在区间的 ' + st.pos60.toFixed(0) + '% 处' : '') +
      cell('近 10 日日均振幅', st && num(st.amp10) ? f2(st.amp10) + ' 元' : '—', st && num(st.amp10) && q ? '约为现价的 ' + (st.amp10 / q.price * 100).toFixed(1) + '%' : '') +
      cell('5 日 / 20 日涨跌', st ? sp(st.ret5, 1) + ' / ' + sp(st.ret20, 1) : '—', st && st.live ? '含今日现价' : '') + '</div>';
    var plan = item.levels.length ? '<div class="pm-scroll"><table class="pm-table"><thead><tr><th>计划</th><th>条件</th><th class="r">价位</th><th class="r">距离</th><th>状态</th><th>说明 / 你写的做法</th></tr></thead><tbody>' + item.levels.map(function (l) {
      var ev = C.evaluate(l, q);
      return '<tr class="s-' + ev.state + '"><td>' + esc(l.label || '—') + '</td><td>' + C.KINDS[l.kind] + '</td><td class="m r">' + levelRange(l) + '</td><td class="m r">' + (ev.dist == null ? '—' : sp(ev.dist, 1)) + '</td><td><span class="pm-tag ' + ev.state + '">' + STATE_TEXT[ev.state] + '</span></td><td class="pm-act">' + esc(ev.text) + (l.action ? '<small>' + esc(l.action) + '</small>' : '') + '</td></tr>';
    }).join('') + '</tbody></table></div>' : '<p class="pm-empty">还没有计划价位，点“编辑计划”添加。</p>';
    var lad = C.ladder(item, st, q, intra), ladHtml = lad.length ? '<ol class="pm-ladder">' + lad.map(function (r) {
      var tag = r.type === 'plan' ? '<span class="pm-tag ' + r.ev.state + '">' + STATE_TEXT[r.ev.state] + '</span>' : '';
      return '<li class="t-' + r.type + (r.level ? ' ' + r.level.kind : '') + '"><b class="m">' + f2(r.price) + '</b><span>' + esc(r.label) + (r.level ? '<small>' + C.KINDS[r.level.kind] + '</small>' : '') + '</span>' + tag + '<em class="m">' + (r.type === 'now' ? (q ? sp(q.pct) : '') : sp(r.dist, 1)) + '</em></li>';
    }).join('') + '</ol>' : '<p class="pm-empty">没有行情，无法排价位。</p>';
    var warn = state.errors[item.symbol] ? '<p class="pm-warn">' + esc(state.errors[item.symbol]) + '</p>' : old ? '<p class="pm-warn">日线只取到 ' + esc(dl.asof || '—') + '，已经过期，均线、高低点和 K 线暂不显示；现价和计划价位不受影响。点“立即刷新”重试。</p>' : (state.missing || []).indexOf(item.symbol) >= 0 ? '<p class="pm-warn">这只股票没有取到行情（可能停牌）。</p>' : '';
    return '<article class="pm-card pm-stock" id="pm-' + item.symbol + '">' + head + warn + grid +
      '<div class="pm-cols"><div><h3>计划价位</h3>' + plan + '<h3>近 60 个交易日<small>蓝线 10 日线，橙线 20 日线，虚线为计划价位，灰线为现价' + (st && st.live ? '；最后一根是今天盘中' : '') + '</small></h3>' + (st ? candles(st, item, q) : '<p class="pm-empty">' + (state.errors[item.symbol] ? '日线没有取到。' : old ? '日线过期，暂不显示。' : '正在取日线…') + '</p>') +
      '<h3>近 5 个交易日 30 分钟线</h3>' + minuteChart(intra, item, q) + '</div>' +
      '<div><h3>价位梯<small>从高到低；右侧是该价位相对现价的距离</small></h3>' + ladHtml + '</div></div></article>';
  }
  function editHtml(item) {
    var opt = function (v) { return Object.keys(C.KINDS).map(function (k) { return '<option value="' + k + '"' + (k === v ? ' selected' : '') + '>' + C.KINDS[k] + '</option>'; }).join(''); };
    var row = function (l) { return '<tr><td><input name="label" maxlength="24" value="' + esc(l.label) + '" placeholder="如：第一档"></td><td><select name="kind">' + opt(l.kind) + '</select></td><td><input name="lo" inputmode="decimal" value="' + (l.lo || '') + '" placeholder="价位"></td><td><input name="hi" inputmode="decimal" value="' + (l.hi || '') + '" placeholder="区间上沿（可空）"></td><td><input name="action" maxlength="80" value="' + esc(l.action) + '" placeholder="到了以后自己打算怎么做"></td><td><button type="button" class="pm-btn danger" data-act="del-row">删</button></td></tr>'; };
    return '<form class="pm-edit" data-sym="' + item.symbol + '"><label>备注<input name="note" maxlength="120" value="' + esc(item.note) + '" placeholder="例如：已卖出一半，等接回"></label>' +
      '<div class="pm-scroll"><table class="pm-table"><thead><tr><th>名称</th><th>条件</th><th>价位</th><th>区间上沿</th><th>做法（只给自己看）</th><th></th></tr></thead><tbody>' + (item.levels.length ? item.levels : [{ kind: 'down', label: '', action: '' }]).map(row).join('') + '</tbody></table></div>' +
      '<p class="pm-hint">“回落到价”填区间时，价格跌进区间上沿就算碰到；“收盘跌破 / 站上”在 15:00 以前只显示“等收盘确认”。每只最多 12 档。</p>' +
      '<div class="pm-row"><button type="button" class="pm-btn" data-act="add-row">加一档</button><button type="submit" class="pm-btn primary">保存</button><button type="button" class="pm-btn" data-act="cancel">取消</button></div></form>';
  }
  function logHtml() {
    var rows = state.log.slice().reverse().slice(0, 60);
    return '<section class="pm-card"><h2>触发日志<small>只存在本机，最多保留 200 条；同一档同一天同一状态只记一次，记的是本页打开期间看到的</small>' + (rows.length ? '<button type="button" class="pm-btn danger" data-act="clear-log">清空</button>' : '') + '</h2>' +
      (rows.length ? '<div class="pm-scroll"><table class="pm-table"><thead><tr><th>行情时间</th><th>股票</th><th class="r">当时现价</th><th>计划</th><th class="r">价位</th><th>状态</th><th>说明</th></tr></thead><tbody>' + rows.map(function (r) {
        return '<tr><td class="m">' + qtime({ time: r.quote_time }) + '</td><td>' + esc(r.name || r.symbol) + '</td><td class="m r">' + f2(r.price) + '</td><td>' + esc(r.label) + '</td><td class="m r">' + (r.hi != null ? f2(r.lo) + '–' + f2(r.hi) : f2(r.lo)) + '</td><td><span class="pm-tag ' + esc(r.state) + '">' + (STATE_TEXT[r.state] || '') + '</span></td><td class="pm-act">' + esc(r.text) + '</td></tr>';
      }).join('') + '</tbody></table></div>' : '<p class="pm-empty">还没有触发记录。</p>') + '</section>';
  }
  function manageHtml() {
    var panel = state.panel === 'io' ? '<div class="pm-io"><p class="pm-hint">导出的文本可以存下来或发到另一台设备再导入。导入会<strong>覆盖</strong>当前全部股票和计划。</p><textarea id="pm-io" rows="8" spellcheck="false">' + esc(JSON.stringify(state.config, null, 1)) + '</textarea><div class="pm-row"><button type="button" class="pm-btn primary" data-act="import">导入文本框里的配置</button><button type="button" class="pm-btn" data-act="close-io">关闭</button></div></div>' : '';
    return '<section class="pm-card pm-manage"><form class="pm-add"><label>添加股票<input name="code" inputmode="numeric" maxlength="8" placeholder="6 位代码，如 300502" required></label><button type="submit" class="pm-btn primary">添加</button><button type="button" class="pm-btn" data-act="io">导入 / 导出配置</button></form>' + panel +
      '<p class="pm-hint">股票和价位都由你自己填写，只保存在这台设备的浏览器里，不上传、不进网址。本页只提示“现价离你写的价位还有多远、今天有没有碰到”，不给买卖建议；价位本身没有经过回测。行情来自腾讯，日线不复权（除权除息日前后的均线和高低点会失真）；量比和均价按 30 分钟线估算，和行情软件的数字会有出入。</p></section>';
  }
  function renderTop() { var el = document.getElementById('pm-top'); if (el) el.innerHTML = topHtml(); }
  function render() {
    var keep = window.scrollY;
    root.innerHTML = '<div id="pm-top">' + topHtml() + '</div>' + (state.config.items.length ? state.config.items.map(cardHtml).join('') : '<section class="pm-card"><p class="pm-empty">还没有监控的股票。在下面输入代码添加，或导入一份配置。</p></section>') + manageHtml() + logHtml();
    window.scrollTo(0, keep);
  }

  /* ---------- 交互 ---------- */
  var find = function (sym) { return state.config.items.filter(function (x) { return x.symbol === sym; })[0]; };
  root.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]'); if (!b) return;
    var act = b.dataset.act, sym = b.dataset.sym;
    if (act === 'refresh') refresh(true);
    else if (act === 'notify') Notification.requestPermission().then(render);
    else if (act === 'edit') { state.editing = sym; render(); }
    else if (act === 'cancel') { state.editing = null; render(); }
    else if (act === 'remove') { if (window.confirm('移除这只股票和它的全部计划价位？')) { state.config.items = state.config.items.filter(function (x) { return x.symbol !== sym; }); saveConfig(); render(); } }
    else if (act === 'add-row') { var tb = b.closest('form').querySelector('tbody'); if (tb.rows.length < 12) { var tr = tb.rows[0].cloneNode(true); tr.querySelectorAll('input').forEach(function (i) { i.value = ''; }); tb.appendChild(tr); } }
    else if (act === 'del-row') { var body = b.closest('tbody'); if (body.rows.length > 1) b.closest('tr').remove(); else b.closest('tr').querySelectorAll('input').forEach(function (i) { i.value = ''; }); }
    else if (act === 'io') { state.panel = 'io'; render(); }
    else if (act === 'close-io') { state.panel = null; render(); }
    else if (act === 'import') {
      var res = C.parseImport(document.getElementById('pm-io').value);
      if (res.error) { state.notice = res.error; renderTop(); return; }
      state.config = res.config; state.panel = null; state.notice = ''; saveConfig(); render(); refresh(true);
    } else if (act === 'clear-log') { state.log = []; write(C.LOG_KEY, []); render(); }
  });
  root.addEventListener('submit', function (e) {
    e.preventDefault();
    var form = e.target;
    if (form.classList.contains('pm-add')) {
      var sym = C.symbolOf(form.code.value);
      if (!sym) { state.notice = '请输入 6 位沪深京股票代码。'; renderTop(); return; }
      if (!find(sym)) { state.config.items.push({ code: sym.slice(2), levels: [] }); saveConfig(); }
      state.notice = ''; state.editing = sym; render(); refresh(false);
    } else if (form.classList.contains('pm-edit')) {
      var item = find(form.dataset.sym); if (!item) return;
      var bad = Array.prototype.some.call(form.querySelectorAll('tbody tr'), function (tr) {
        var lo = Number(tr.querySelector('[name=lo]').value), hi = tr.querySelector('[name=hi]').value.trim();
        if (!Array.prototype.some.call(tr.querySelectorAll('input'), function (i) { return i.value.trim() !== ''; })) return false;   // 整行留空 = 删掉这一档
        return !(isFinite(lo) && lo > 0) || hi !== '' && !(Number(hi) > 0);
      });
      if (bad) { state.notice = '有一档的价位不是大于 0 的数字，没有保存；请改正或删除这一档。'; renderTop(); return; }
      item.note = form.note.value;
      item.levels = Array.prototype.map.call(form.querySelectorAll('tbody tr'), function (tr, i) {
        var v = function (n) { return tr.querySelector('[name=' + n + ']').value; };
        return { id: 'L' + (i + 1), kind: v('kind'), lo: v('lo'), hi: v('hi'), label: v('label'), action: v('action') };
      });
      if (!item.name && state.names[item.symbol]) item.name = state.names[item.symbol];
      state.notice = ''; saveConfig(); state.editing = null; render(); refresh(false);
    }
  });
  window.addEventListener('storage', function (e) {   // 另一个标签页改了计划：没在编辑时跟着更新
    if (e.key !== C.KEY && e.key !== C.LOG_KEY) return;
    if (e.key === C.LOG_KEY) { state.log = read(C.LOG_KEY, []); if (!Array.isArray(state.log)) state.log = []; if (!state.editing && !state.panel) render(); return; }
    else if (state.editing || state.panel) { state.notice = '另一个页面改了计划，这里保存会覆盖它；想保留请先刷新本页。'; renderTop(); return; }
    else state.config = C.normalize(read(C.KEY, { items: [] }));
    render(); refresh(false);
  });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(false); });
  render(); refresh(true);
})();
