/* 个股页“行情位置”：按 docs/preregistration_price_level_rules.md 登记的固定公式，用已发布日线算前高、前低、均线和三条历史登记规则的触发价位。
   只列客观结构位、触发条件与历史统计（三条规则全市场检验均未通过），不提供买卖或仓位操作建议。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PricePosition = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var R1 = { n: 10, k: 1.5 }, R2 = { n: 60, k: 1.5 };
  var HOLD = 20, COST = 0.003, GAP_DAYS = 45, DEEP = 0.35, START = 0.15, END = 0.12, MIN_REBOUNDS = 5;
  var RULES = [
    { id: 'R1', name: '回踩', test: '平均超额 +1.04%（区间 +0.07% 至 +1.98%），超额为正的占 54.0%，低于 55% 的门槛；熊市为 −1.14%', n: 223504 },
    { id: 'R2', name: '突破', test: '平均超额 −0.36%（区间 −1.39% 至 +0.50%），超额为正的占 40.2%；熊市为 −10.47%', n: 58172 },
    { id: 'R3', name: '反弹减仓', test: '平均超额 −0.64%（区间 −1.82% 至 +1.15%）：触发之后这些股票平均比对照涨得多', n: 14323 },
  ];
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var px = function (v) { return num(v) ? v.toFixed(2) : '—'; };
  var pct = function (v, d) { return num(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(d == null ? 1 : d) + '%' : '—'; };
  var gap = function (v, close) { return num(v) && num(close) && close ? pct(v / close - 1) : '—'; };

  function extreme(bars, from, to, key, pick) {
    if (from < 0) return null;
    var out = bars[from][key];
    for (var i = from + 1; i <= to; i++) out = pick(out, bars[i][key]);
    return out;
  }
  function mean(bars, from, to, f) {
    if (from < 0) return null;
    var s = 0;
    for (var i = from; i <= to; i++) s += f(bars[i]);
    return s / (to - from + 1);
  }
  /* D = bars[i]；前高前低不含 D 日，振幅和均线含 D 日 */
  function levels(bars, i) {
    var hi = function (n) { return extreme(bars, i - n, i - 1, 'high', Math.max); };
    var lo = function (n) { return extreme(bars, i - n, i - 1, 'low', Math.min); };
    var ma = function (n) { return mean(bars, i - n + 1, i, function (b) { return b.close; }); };
    return {
      date: bars[i].date, close: bars[i].close,
      h10: hi(10), l10: lo(10), h20: hi(20), l20: lo(20), h60: hi(60), l60: lo(60),
      amp: mean(bars, i - 19, i, function (b) { return (b.high - b.low) / b.close; }),
      ma20: ma(20), ma60: ma(60), ma120: ma(120),
    };
  }

  /* 与 research/eval/price_level_rules.py 的 trade_return 同口径；不判断涨跌停。
     gapFill=false（R2）：减半一律按目标价记，登记里只有 R1 写了“开盘已高于则按开盘价” */
  function tradeReturn(bars, buy, stop, target, gapFill) {
    var entry = bars[buy].open, half = false, proceeds = 0, last = buy + HOLD - 1;
    if (last >= bars.length) return null;
    for (var d = buy; d <= last; d++) {
      if (d > buy && !half && target != null && bars[d].high >= target) { proceeds += 0.5 * (gapFill === false ? target : Math.max(target, bars[d].open)); half = true; }
      var rest = half ? 0.5 : 1;
      if (d === last) return { ret: (proceeds + rest * bars[d].close) / entry - 1, stopped: false };
      if (bars[d].close < stop) {
        if (d + 1 >= bars.length) return null;
        return { ret: (proceeds + rest * bars[d + 1].open) / entry - 1, stopped: true };
      }
    }
    return null;
  }
  function days(a, b) { return (Date.parse(b) - Date.parse(a)) / 864e5; }
  function continuous(bars, i) { return i + HOLD < bars.length && days(bars[i].date, bars[i + HOLD].date) <= GAP_DAYS; }

  function reboundState(bars, end) {
    var done = [], armed = false, inRebound = false, fired = false, lo = Infinity, peak = Infinity, start = Infinity, hits = [];
    for (var t = 0; t <= end; t++) {
      var b = bars[t];
      if (inRebound) {
        peak = Math.max(peak, b.high);
        if (b.close <= peak * (1 - END)) { done.push(peak / start - 1); inRebound = armed = false; lo = Infinity; continue; }
      } else {
        if (!armed && t >= 249) armed = b.close <= extreme(bars, t - 249, t, 'close', Math.max) * (1 - DEEP);
        if (!armed) continue;
        lo = Math.min(lo, b.low);
        if (b.close < lo * (1 + START)) continue;
        inRebound = true; fired = false; start = lo; peak = b.high;
      }
      if (!fired && done.length >= MIN_REBOUNDS && b.close / start - 1 >= median(done)) { fired = true; hits.push(t); }
    }
    return { done: done, median: done.length >= MIN_REBOUNDS ? median(done) : null, inRebound: inRebound, start: inRebound ? start : null, fired: inRebound && fired, hits: hits };
  }
  function median(list) {
    var s = list.slice().sort(function (a, b) { return a - b; }), m = s.length >> 1;
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  }

  /* 本股历史触发：只统计已走完 20 个交易日的事件 */
  function history(bars, end) {
    var out = { R1: [], R2: [], R3: [], r1Last: -1 }, lastHit = -1e9, prevAbove = false;
    for (var i = 60; i <= end; i++) {
      var L = levels(bars, i), c = bars[i].close, usable = i >= 250 && i + HOLD <= end && continuous(bars, i);
      if (c >= L.l10 && c <= L.l10 * (1 + R1.k * L.amp) && c > bars[i - 1].close && i - lastHit > 10) {
        lastHit = out.r1Last = i;
        var a = usable ? tradeReturn(bars, i + 1, L.l10, L.h10) : null;
        if (a) out.R1.push({ date: L.date, ret: a.ret - COST, stopped: a.stopped });
      }
      var above = c > L.h60;
      if (above && !prevAbove && usable) {
        var b = tradeReturn(bars, i + 1, L.h60 * (1 - R2.k * L.amp), L.h60 > bars[i + 1].open ? L.h60 : null, false);
        if (b) out.R2.push({ date: L.date, ret: b.ret - COST, stopped: b.stopped });
      }
      prevAbove = above;
    }
    reboundState(bars, end).hits.forEach(function (t) {
      if (t >= 250 && t + HOLD <= end && continuous(bars, t)) out.R3.push({ date: bars[t].date, ret: bars[t + HOLD].close / bars[t + 1].open - 1 });
    });
    return out;
  }
  function stat(list) {
    if (!list.length) return { n: 0 };
    var s = 0, win = 0;
    list.forEach(function (e) { s += e.ret; if (e.ret > 0) win++; });
    return { n: list.length, win: win, mean: s / list.length, stopped: list.filter(function (e) { return e.stopped; }).length };
  }

  function view(bars, end) {
    if (!Array.isArray(bars) || !bars.length) return null;
    var i = end == null ? bars.length - 1 : Math.min(end, bars.length - 1);
    if (i < 120) return null;
    var L = levels(bars, i), c = L.close, band = L.l10 * (1 + R1.k * L.amp), rb = reboundState(bars, i);
    var h = history(bars, i), r1 = h.r1Last === i;
    var r2 = c > L.h60 && !(bars[i - 1].close > extreme(bars, i - 61, i - 2, 'high', Math.max));
    return { levels: L, r1: { on: r1, low: L.l10, band: band, high: L.h10 }, r2: { on: r2, high: L.h60, floor: L.h60 * (1 - R2.k * L.amp) },
      r3: { median: rb.median, segments: rb.done.length, inRebound: rb.inRebound, start: rb.start, level: rb.inRebound && rb.median != null ? rb.start * (1 + rb.median) : null, fired: rb.fired },
      history: h, bars: i + 1, first: bars[0].date };
  }

  // “空仓看什么 / 持有看什么”里的价位行：离收盘最近的上下各三个客观结构位，加三条历史登记规则（全市场检验均未通过）的触发条件。
  function stance(v) {
    if (!v) return null;
    var L = v.levels, c = L.close, merged = {};
    [['10 日前高', L.h10], ['20 日前高', L.h20], ['60 日前高', L.h60], ['20 日均线', L.ma20], ['60 日均线', L.ma60], ['120 日均线', L.ma120],
      ['10 日前低', L.l10], ['20 日前低', L.l20], ['60 日前低', L.l60]].forEach(function (r) {
      if (!num(r[1])) return;
      var key = (r[1] >= c ? 'a' : 'b') + px(r[1]); (merged[key] = merged[key] || { price: r[1], names: [] }).names.push(r[0]);
    });
    var all = Object.keys(merged).map(function (k) { return merged[k]; });
    var side = function (list) {
      return list.slice(0, 3).map(function (x) { return x.names.join('、') + ' ' + px(x.price) + '（' + gap(x.price, c) + '）'; }).join('；');
    };
    var above = all.filter(function (x) { return x.price >= c; }).sort(function (a, b) { return a.price - b.price; });
    var below = all.filter(function (x) { return x.price < c; }).sort(function (a, b) { return b.price - a.price; });
    var levelsText = L.date + ' 收盘 ' + px(c) + '。' +
      '\n上方最近结构位：' + (above.length ? side(above) : '前高和均线均在收盘下方') + '。' +
      '\n下方最近结构位：' + (below.length ? side(below) : '前低和均线均在收盘上方') + '。';
    var r1 = 'R1 回踩（历史登记规则，检验未通过）：收盘在 ' + px(v.r1.low) + ' 至 ' + px(v.r1.band) + ' 之间且高于前一日收盘，此前 10 个交易日内未触发，当日' + (v.r1.on ? '满足' : '不满足') + '；规则下沿 ' + px(v.r1.low) + '，上沿 ' + px(v.r1.high) + '（全市场测试段 n=' + RULES[0].n + '，超额为正占 54.0%，检验未通过）。';
    var r2 = 'R2 突破（历史登记规则，检验未通过）：收盘高于 60 日前高 ' + px(v.r2.high) + '，且前一日收盘未高于当时的 60 日前高，当日' + (v.r2.on ? '满足' : '不满足') + '；规则下沿 ' + px(v.r2.floor) + '（全市场测试段 n=' + RULES[1].n + '，超额为正占 40.2%，检验未通过）。';
    var r3 = v.r3.median == null ? 'R3 反弹减仓（历史登记规则，检验未通过）：已结束的反弹段不足 5 段，不计算。'
      : !v.r3.inRebound ? 'R3 反弹减仓（历史登记规则，检验未通过）：历史反弹幅度中位数 ' + pct(v.r3.median) + '，当前不在反弹段内（全市场测试段 n=' + RULES[2].n + '，检验未通过）。'
      : 'R3 反弹减仓（历史登记规则，检验未通过）：本段起点 ' + px(v.r3.start) + '，按历史中位数 ' + pct(v.r3.median) + ' 对应 ' + px(v.r3.level) + '（' + gap(v.r3.level, c) + '），' + (v.r3.fired ? '本段已达到' : '未达到') + '（全市场测试段 n=' + RULES[2].n + '，检验未通过）。';
    var verdict = '\n以上为客观结构位与历史登记规则条件（三条规则全市场检验均未通过），仅供客观结构观察，页面不提供仓位与操作建议。';
    return { flat: levelsText + '\n' + r1 + '\n' + r2 + verdict, holding: levelsText + '\n' + r3 + verdict };
  }

  function badge(level, opts) { var B = (typeof self !== 'undefined' ? self : {}).CPEvidenceBadge; return B ? B.html(level, opts) : ''; }
  function statCell(s, sell, failed) {
    var suffix = failed ? '（检验未通过）' : '';
    if (!s.n) return '0 次' + suffix;
    return s.n + ' 次，' + (sell ? '之后 20 日下跌 ' + (s.n - s.win) + ' 次（占 ' + pct((s.n - s.win) / s.n).replace('+', '') + '）' : '正收益 ' + s.win + ' 次（占 ' + pct(s.win / s.n).replace('+', '') + '）') + '，平均 ' + pct(s.mean) + (s.stopped ? '，跌破规则下沿退出 ' + s.stopped + ' 次' : '') + suffix;
  }
  function html(v, opts) {
    if (!v) return '<p class="note">已发布日线不足 120 个交易日，不计算价位。</p>';
    var levelsOnly = !!(opts && opts.levelsOnly);
    var L = v.levels, c = L.close;
    var row = function (name, value, how) {
      var role = value >= c ? '上方最近结构位' : '下方最近结构位';
      return '<tr><td>' + name + '</td><td>' + px(value) + '</td><td>' + gap(value, c) + '</td><td>' + role + ' · ' + how + '</td></tr>';
    };
    var levelRows = [
      ['60 日前高', L.h60, '此前 60 个交易日最高价'], ['20 日前高', L.h20, '此前 20 个交易日最高价'], ['10 日前高', L.h10, '此前 10 个交易日最高价'],
      ['20 日均线', L.ma20, '近 20 日收盘均价'], ['60 日均线', L.ma60, '近 60 日收盘均价'], ['120 日均线', L.ma120, '近 120 日收盘均价'],
      ['10 日前低', L.l10, '此前 10 个交易日最低价'], ['20 日前低', L.l20, '此前 20 个交易日最低价'], ['60 日前低', L.l60, '此前 60 个交易日最低价'],
    ].sort(function (a, b) { return b[1] - a[1]; });
    var placed = false, body = '';
    levelRows.forEach(function (r) {
      if (!placed && r[1] < c) { body += '<tr class="pp-now"><td>收盘</td><td>' + px(c) + '</td><td>—</td><td>' + esc(L.date) + '</td></tr>'; placed = true; }
      body += row(r[0], r[1], r[2]);
    });
    if (!placed) body += '<tr class="pp-now"><td>收盘</td><td>' + px(c) + '</td><td>—</td><td>' + esc(L.date) + '</td></tr>';
    if (levelsOnly) {
      return '<div class="pp-scroll"><table class="table pp-levels"><thead><tr><th>价位</th><th>点位</th><th>距收盘</th><th>结构位置与算法</th></tr></thead><tbody>' + body + '</tbody></table></div>' +
        '<p class="note">近 20 日平均每天振幅 ' + pct(L.amp).replace('+', '') + '。点位只用 ' + esc(L.date) + ' 及以前的日线算出。' + (opts.historical ? '个股的回踩、突破、反弹规则不套用到指数。' : '回踩、突破、反弹三条登记规则是在个股上检验的，没有通过，这里不套用到指数。') + '</p>';
    }
    var h = v.history, r3 = v.r3;
    var r3Cond = r3.median == null ? '已结束的反弹段 ' + r3.segments + ' 段，不足 5 段，不计算（检验未通过）'
      : !r3.inRebound ? '历史反弹幅度中位数 ' + pct(r3.median) + '；当前不在反弹段内（检验未通过）'
      : '本段起点 ' + px(r3.start) + '，按历史中位数 ' + pct(r3.median) + ' 对应 ' + px(r3.level) + '（' + gap(r3.level, c) + '）（检验未通过）';
    var ruleRow = function (rule, cond, state, s, sell) {
      return '<tr><td>' + rule.id + ' ' + rule.name + ' <span class="muted">（检验未通过）</span> ' + badge('fail', { label: '检验未通过', detail: '全市场测试段（2022-01 至 2025-08，检验未通过）：' + rule.test + '。', n: rule.n }) + '</td><td data-label="触发条件">' + cond + '</td><td data-label="' + esc(v.levels.date) + ' 收盘">' + state + '</td><td data-label="本股历史">' + statCell(s, sell, true) + '</td></tr>';
    };
    return '<div class="pp-scroll"><table class="table pp-levels"><thead><tr><th>价位</th><th>价格</th><th>距收盘</th><th>结构位置与算法</th></tr></thead><tbody>' + body + '</tbody></table></div>' +
      '<p class="note">近 20 日平均每天振幅 ' + pct(L.amp).replace('+', '') + '。价位用 ' + esc(L.date) + ' 及以前的未复权日线算出；窗口内有除权除息时，除权前的价位偏高。以上客观结构位未经回测检验，仅供结构观察。</p>' +
      '<h3 class="pp-sub">历史登记规则的触发价位（全市场检验均未通过） ' + badge('descriptive', { detail: '“本股历史”只统计这只股票在已发布日线（' + esc(v.first) + ' 起）内走完 20 个交易日的触发，样本少，R1、R2 已扣 0.3% 往返成本，未判断涨跌停能否成交。' }) + '</h3>' +
      '<ul class="note pp-explain">' +
      '<li><b>R1 回踩（历史登记规则，检验未通过）</b>：收盘回到近 10 日最低价上方 1.5 倍日均振幅以内且高于前一日收盘，记一次触发（10 个交易日内不重复记）。历史测试口径按次日开盘价计入，涨至近 10 日最高价了结一半，收盘跌破近 10 日最低价则次日开盘退出，最多 20 个交易日。</li>' +
      '<li><b>R2 突破（历史登记规则，检验未通过）</b>：收盘首次高于此前 60 日最高价，记一次触发。历史测试口径按次日开盘价计入，收盘跌回 60 日最高价下方 1.5 倍日均振幅以下则次日开盘退出，最多 20 个交易日。</li>' +
      '<li><b>R3 反弹减仓（历史登记规则，检验未通过）</b>：收盘较近一年最高收盘回撤 35% 以上后，自低点反弹 15% 起算一段反弹；当本段幅度达到该股此前各段反弹中位数（至少 5 段）时记一次触发。历史测试观察触发后 20 个交易日涨跌。</li>' +
      '<li><b>“本股历史”与检验状态</b>：透明列出该股过去触发次数、正收益次数（R3 为之后 20 日下跌次数）和平均涨跌；三条规则在 2022–2025 全市场测试段均检验未通过，已在数值旁明文标注。</li>' +
      '</ul>' +
      '<div class="pp-scroll"><table class="table pp-rules"><thead><tr><th>规则</th><th>触发条件</th><th>' + esc(L.date) + ' 收盘</th><th>本股历史</th></tr></thead><tbody>' +
      ruleRow(RULES[0], '收盘在 ' + px(v.r1.low) + ' 至 ' + px(v.r1.band) + ' 之间且高于前一日收盘；下沿 ' + px(v.r1.low) + '，上沿 ' + px(v.r1.high) + '（检验未通过）', v.r1.on ? '满足' : '不满足', stat(h.R1)) +
      ruleRow(RULES[1], '收盘首次高于 ' + px(v.r2.high) + '；下沿 ' + px(v.r2.floor) + '（检验未通过）', v.r2.on ? '满足' : '不满足', stat(h.R2)) +
      ruleRow(RULES[2], r3Cond, r3.fired ? '本段已达到' : '未达到', stat(h.R3), true) +
      '</tbody></table></div>' +
      '<p class="note">三条历史登记规则在 2022–2025 全市场测试段均检验未通过；以上客观结构位与条件仅供结构观察，页面不提供仓位与操作建议。</p>';
  }

  function calc(v, cost, shares, capital) {
    if (!v || !num(cost) || cost <= 0) return null;
    var c = v.levels.close, out = { pnl: c / cost - 1, rows: [] };
    [['10 日前低', v.levels.l10], ['20 日前低', v.levels.l20], ['60 日前低', v.levels.l60]].forEach(function (r) {
      var move = r[1] / cost - 1, amount = num(shares) && shares > 0 ? (r[1] - cost) * shares : null;
      out.rows.push({ name: r[0], price: r[1], move: move, amount: amount, share: amount != null && num(capital) && capital > 0 ? amount / capital : null });
    });
    return out;
  }
  function calcHtml(r) {
    if (!r) return '<p class="note">填入成本价后显示。</p>';
    var money = function (x) { return x == null ? '—' : (x > 0 ? '+' : x < 0 ? '−' : '') + Math.abs(x).toFixed(0); };
    return '<p class="note">按最新收盘，浮动盈亏 ' + pct(r.pnl) + '。</p><div class="pp-calc-scroll"><table class="table"><thead><tr><th>若收盘到</th><th>价格</th><th>相对成本</th><th>盈亏金额</th><th>占总资金</th></tr></thead><tbody>' +
      r.rows.map(function (x) { return '<tr><td>' + x.name + '</td><td>' + px(x.price) + '</td><td>' + pct(x.move) + '</td><td>' + money(x.amount) + '</td><td>' + pct(x.share, 2) + '</td></tr>'; }).join('') + '</tbody></table></div>';
  }

  function render(el, bars, end, opts) {
    if (!el) return;
    var v = view(bars, end), body = el.querySelector('[data-pp-body]'), form = el.querySelector('[data-pp-calc]'), outEl = el.querySelector('[data-pp-calc-out]');
    el.hidden = !(Array.isArray(bars) && bars.length);
    if (body) body.innerHTML = html(v, opts);
    if (!form || !outEl) return;
    form.hidden = !v;
    var paint = function () {
      var val = function (name) { var x = parseFloat(form.elements[name].value); return isFinite(x) ? x : null; };
      outEl.innerHTML = v ? calcHtml(calc(v, val('cost'), val('shares'), val('capital'))) : '';
    };
    form.oninput = paint; form.onsubmit = function (e) { e.preventDefault(); };
    paint();
  }

  return { levels: levels, tradeReturn: tradeReturn, reboundState: reboundState, history: history, stat: stat, view: view, stance: stance, html: html, calc: calc, calcHtml: calcHtml, render: render, RULES: RULES };
});
