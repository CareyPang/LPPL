/* 个股页“当前情况”：按 docs/preregistration_holding_situation.md 登记的固定算法，用已发布日线算
   区间位置、日线笔和中枢，列出客观结构位与结构变化条件，并附同一种情况在历史上之后 20 日的涨跌描述统计。
   四条登记规则 H1–H4 的历史检验结论来自 holding-situation-stats.js，未通过项明文标注；历史回放严格隐藏事后统计。 */
(function (root, factory) {
  var stats = typeof module === 'object' && module.exports ? require('./holding-situation-stats.js') : root.HoldingSituationStats;
  var api = factory(stats || null);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.HoldingSituation = api;
})(typeof self !== 'undefined' ? self : this, function (STATS) {
  'use strict';
  var WINDOW = 120, B = 3, RECENT = 20, MIN_BARS = 250, HOLD = 20;
  var POSITIONS = ['lower', 'middle', 'upper'], CENTRES = ['none', 'below', 'inside', 'above'], DIRECTIONS = ['down', 'up'];
  var POSITION_TEXT = { lower: '下沿', middle: '中部', upper: '上沿' };
  var CENTRE_TEXT = { none: '还没有形成中枢', below: '在最近中枢下方', inside: '在最近中枢内部', above: '在最近中枢上方' };
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var px = function (v) { return num(v) ? v.toFixed(2) : '—'; };
  var pct = function (v, d) { return num(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(d == null ? 1 : d) + '%' : '—'; };
  var share = function (v) { return num(v) ? (v * 100).toFixed(0) + '%' : '—'; };
  var gap = function (v, close) { return num(v) && num(close) && close ? pct(v / close - 1) : '—'; };
  var md = function (date) { return String(date || '').slice(5); };

  /* 与 research/features/chan_structure.py 的 chan() 逐行对应；只用 bars[0..end] */
  function chan(bars, end, b) {
    b = b == null ? B : b;
    var n = (end == null ? bars.length - 1 : end) + 1;
    var zgOut = new Array(n), zdOut = new Array(n), direction = new Array(n), buy3 = [], sell3 = [];
    var merged = [], ends = [], strokes = [], zg = NaN, zd = NaN, active = false, floor = 0;
    function onStroke(t) {
      var i = strokes.length - 1, s = strokes[i];
      if (active) {
        var p = strokes[i - 1];
        if (p.dir === 1 && p.high > zg && s.dir === -1 && s.low > zg) { buy3.push(t); active = false; floor = i; }
        else if (p.dir === -1 && p.low < zd && s.dir === 1 && s.high < zd) { sell3.push(t); active = false; floor = i; }
      }
      if (!active && i - 2 >= floor) {
        var three = strokes.slice(i - 2);
        var top = Math.min(three[0].high, three[1].high, three[2].high), bottom = Math.max(three[0].low, three[1].low, three[2].low);
        if (top > bottom) { zg = top; zd = bottom; active = true; }
      }
    }
    function onFractal(kind, k, price, day, t) {
      if (!ends.length) { ends.push({ kind: kind, k: k, price: price, day: day }); return; }
      var last = ends[ends.length - 1];
      if (kind === last.kind) {
        if ((price - last.price) * kind > 0) ends[ends.length - 1] = { kind: kind, k: k, price: price, day: day };
        return;
      }
      if (k - last.k < b + 1 || (price - last.price) * kind <= 0) return;
      ends.push({ kind: kind, k: k, price: price, day: day });
      if (ends.length >= 3) {
        var a = ends[ends.length - 3], e = ends[ends.length - 2];
        strokes.push({ dir: e.kind, low: Math.min(a.price, e.price), high: Math.max(a.price, e.price), start: a.day, end: e.day, confirmed: t });
        onStroke(t);
      }
    }
    for (var t = 0; t < n; t++) {
      var h = bars[t].high, lo = bars[t].low, m = merged.length ? merged[merged.length - 1] : null;
      if (m && ((h <= m[0] && lo >= m[1]) || (h >= m[0] && lo <= m[1]))) {
        var pick = merged.length < 2 || m[0] > merged[merged.length - 2][0] ? Math.max : Math.min;
        var nh = pick(h, m[0]), nl = pick(lo, m[1]);
        merged[merged.length - 1] = [nh, nl, nh !== m[0] ? t : m[2], nl !== m[1] ? t : m[3]];
      } else {
        merged.push([h, lo, t, t]);
        if (merged.length >= 3) {
          var x = merged[merged.length - 3], y = merged[merged.length - 2], z = merged[merged.length - 1], k = merged.length - 2;
          if (y[0] > x[0] && y[0] > z[0] && y[1] > x[1] && y[1] > z[1]) onFractal(1, k, y[0], y[2], t);
          else if (y[0] < x[0] && y[0] < z[0] && y[1] < x[1] && y[1] < z[1]) onFractal(-1, k, y[1], y[3], t);
        }
      }
      zgOut[t] = zg; zdOut[t] = zd; direction[t] = strokes.length ? strokes[strokes.length - 1].dir : 0;
    }
    var pending = ends.length ? ends[ends.length - 1] : null;
    return { zg: zgOut, zd: zdOut, direction: direction, buy3: buy3, sell3: sell3, strokes: strokes,
      pending: pending ? { kind: pending.kind, price: pending.price, day: pending.day } : null };
  }

  function cellKey(position, centre, direction) { return position + '|' + centre + '|' + direction; }

  /* 把未复权日线折成以第 i 天价格为基准的前复权日线。price_history 里有后复权开高低收的日子直接用它除以第 i 天的复权因子；
     只有后复权收盘的日子用当天的因子（后复权收盘 / 未复权收盘）乘未复权价，因子只在变化超出四舍五入误差时才换；
     没覆盖到的日期沿用最近一个因子；重合不足 MIN_BARS 天就不复权。 */
  function adjust(bars, ph, end) {
    if (!Array.isArray(bars) || !bars.length || !ph || !Array.isArray(ph.dates) || !Array.isArray(ph.close)) return { bars: bars, adjusted: false };
    var at = {}, i = end == null ? bars.length - 1 : Math.min(end, bars.length - 1), seen = 0, first = null, f = [], last = null, tol = 0;
    var full = ['open', 'high', 'low'].every(function (k) { return Array.isArray(ph[k]); });
    ph.dates.forEach(function (d, k) { if (num(ph.close[k]) && ph.close[k] > 0) at[d] = k; });
    for (var t = 0; t < bars.length; t++) {
      var k = at[bars[t].date];
      if (k != null && bars[t].close > 0) {
        var r = ph.close[k] / bars[t].close, e = 0.006 / bars[t].close + 0.006 / ph.close[k];
        if (last == null || Math.abs(r / last - 1) > tol + e) { last = r; tol = e; }
        seen++; if (first == null) first = t;
      }
      f.push(last);
    }
    if (seen < MIN_BARS || f[i] == null) return { bars: bars, adjusted: false };
    for (t = 0; t < first; t++) f[t] = f[first];
    var out = bars.map(function (b, n) {
      var k = at[b.date], q = f[n] / f[i];
      if (full && k != null && [ph.open[k], ph.high[k], ph.low[k]].every(function (x) { return num(x) && x > 0; })) {
        return Object.assign({}, b, { open: ph.open[k] / f[i], high: ph.high[k] / f[i], low: ph.low[k] / f[i], close: ph.close[k] / f[i] });
      }
      return Object.assign({}, b, { open: b.open * q, high: b.high * q, low: b.low * q, close: b.close * q });
    });
    return { bars: out, adjusted: true, from: bars[first].date };
  }

  function quant(sorted, q) { var x = (sorted.length - 1) * q, a = Math.floor(x); return sorted[a] + (sorted[Math.min(a + 1, sorted.length - 1)] - sorted[a]) * (x - a); }
  /* 这只股票自己在第 i 天以前、和当天同一种情况的日子之后 HOLD 日的涨跌；只用到第 i 天为止的数据 */
  function ownHistory(bars, s, i, key) {
    var r = [], maxq = [], minq = [];
    for (var t = 0; t + HOLD <= i; t++) {
      while (maxq.length && bars[maxq[maxq.length - 1]].high <= bars[t].high) maxq.pop();
      while (minq.length && bars[minq[minq.length - 1]].low >= bars[t].low) minq.pop();
      maxq.push(t); minq.push(t);
      if (maxq[0] <= t - WINDOW) maxq.shift();
      if (minq[0] <= t - WINDOW) minq.shift();
      if (t < MIN_BARS || !s.direction[t]) continue;
      var hi = bars[maxq[0]].high, lo = bars[minq[0]].low, c = bars[t].close;
      if (!(hi > lo)) continue;
      var p = (c - lo) / (hi - lo), zg = s.zg[t], zd = s.zd[t];
      var k = cellKey(POSITIONS[p < 1 / 3 ? 0 : p > 2 / 3 ? 2 : 1], CENTRES[!num(zg) ? 0 : c < zd ? 1 : c > zg ? 3 : 2], DIRECTIONS[s.direction[t] === 1 ? 1 : 0]);
      if (k === key) r.push(bars[t + HOLD].close / c - 1);
    }
    if (!r.length) return { n: 0 };
    r.sort(function (a, b) { return a - b; });
    return { n: r.length, median: quant(r, 0.5), q25: quant(r, 0.25), q75: quant(r, 0.75), down_share: r.filter(function (x) { return x < 0; }).length / r.length };
  }

  function view(raw, end, ph) {
    if (!Array.isArray(raw) || !raw.length) return null;
    var adj = adjust(raw, ph, end), bars = adj.bars;
    var i = end == null ? bars.length - 1 : Math.min(end, bars.length - 1);
    if (i + 1 < MIN_BARS) return null;
    var high = -Infinity, low = Infinity;
    for (var t = i - WINDOW + 1; t <= i; t++) { high = Math.max(high, bars[t].high); low = Math.min(low, bars[t].low); }
    var c = bars[i].close, p = high > low ? (c - low) / (high - low) : null;
    var s = chan(bars, i), zg = s.zg[i], zd = s.zd[i], dir = s.direction[i];
    if (p == null || !dir) return null;
    var position = POSITIONS[p < 1 / 3 ? 0 : p > 2 / 3 ? 2 : 1];
    var centre = CENTRES[!num(zg) ? 0 : c < zd ? 1 : c > zg ? 3 : 2];
    var lastOf = function (list) { var d = list.length ? list[list.length - 1] : -1; return d >= 0 && i - d <= RECENT ? bars[d].date : null; };
    var stroke = s.strokes[s.strokes.length - 1], key = cellKey(position, centre, DIRECTIONS[dir === 1 ? 1 : 0]);
    return {
      date: bars[i].date, close: c, first: bars[0].date, high: high, low: low, p: p, position: position,
      zg: num(zg) ? zg : null, zd: num(zd) ? zd : null, centre: centre, direction: dir,
      stroke: { dir: stroke.dir, low: stroke.low, high: stroke.high, start: bars[stroke.start].date, end: bars[stroke.end].date, confirmed: bars[stroke.confirmed].date },
      pending: s.pending ? { kind: s.pending.kind, price: s.pending.price, date: bars[s.pending.day].date } : null,
      buy3: lastOf(s.buy3), sell3: lastOf(s.sell3),
      // H1 的退出价是三买确认当天的中枢上沿；之后又形成新中枢就不再是同一个价位
      buy3Zg: s.buy3.length && s.zg[s.buy3[s.buy3.length - 1]] === zg,
      h4: num(zd) && c < zd && i > 0 && bars[i - 1].close >= zd,
      adjusted: adj.adjusted, own: ownHistory(bars, s, i, key), since: since(bars, stroke.end, i),
      cell: key, regimes: STATS && STATS.regimes ? STATS.regimes.map(function (r) { return { name: r.name, stats: r.cells[key] || null }; }) : [], stats: STATS && STATS.cells ? STATS.cells[key] || null : null, base: STATS ? STATS.every_stock_day || null : null,
    };
  }

  // 最近一笔已确认的笔结束之后到第 i 天：还没确认成笔的这一段走到了哪里
  function since(bars, from, i) {
    if (i <= from) return null;
    var hi = from + 1, lo = from + 1;
    for (var t = from + 1; t <= i; t++) { if (bars[t].high > bars[hi].high) hi = t; if (bars[t].low < bars[lo].low) lo = t; }
    return { days: i - from, high: bars[hi].high, highDate: bars[hi].date, low: bars[lo].low, lowDate: bars[lo].date };
  }

  function now(v, plain) {
    var stroke = v.stroke.dir === 1
      ? '向上（' + md(v.stroke.start) + ' 的 ' + px(v.stroke.low) + ' 到 ' + md(v.stroke.end) + ' 的 ' + px(v.stroke.high) + '）'
      : '向下（' + md(v.stroke.start) + ' 的 ' + px(v.stroke.high) + ' 到 ' + md(v.stroke.end) + ' 的 ' + px(v.stroke.low) + '）';
    return [
      '近 120 日区间 ' + px(v.low) + ' 至 ' + px(v.high) + '，收盘 ' + px(v.close) + ' 在区间的' + POSITION_TEXT[v.position] + '（从下往上 ' + share(v.p) + ' 处）',
      v.zg == null ? '日线' + CENTRE_TEXT.none : '最近中枢 ' + px(v.zd) + ' 至 ' + px(v.zg) + '，收盘' + CENTRE_TEXT[v.centre],
      '最近一笔已确认的笔' + stroke,
    ].concat(v.since ? ['这一笔之后的 ' + v.since.days + ' 个交易日还没有确认成新的笔：最高到过 ' + px(v.since.high) + '（' + md(v.since.highDate) + '），最低到过 ' + px(v.since.low) + '（' + md(v.since.lowDate) + '）'] : []).concat(v.buy3 ? [md(v.buy3) + ' 确认出三买位置' + (plain ? '' : ruleTag('H1'))] : [], v.sell3 ? [md(v.sell3) + ' 确认出三卖位置' + (plain ? '' : ruleTag('H2'))] : []);
  }

  /* 每条：条件触发 → 客观结构位与结构变化说明，不提供买卖或仓位操作建议。 */
  function paths(v) {
    var c = v.close, out = [], add = function (cond, price, means, rule) { out.push({ cond: cond, price: price, gap: price / c - 1, means: means, rule: rule || null }); };
    if (v.centre === 'above') {
      add('收盘跌回 ' + px(v.zg) + ' 以下', v.zg, '回到中枢内部，离开中枢的这一段未能站稳（中枢上沿 ZG 客观结构位）', v.buy3 && v.buy3Zg ? 'H1' : null);
      add('收盘跌破 ' + px(v.zd), v.zd, '从中枢上方落到中枢下方（中枢下沿 ZD 客观结构位）');
    } else if (v.centre === 'inside') {
      add('收盘高于 ' + px(v.zg), v.zg, '向上离开中枢（中枢上沿 ZG 客观结构位）；后续回落不破 ' + px(v.zg) + ' 并经确认，才算三买结构');
      add('收盘跌破 ' + px(v.zd), v.zd, '向下离开中枢（中枢下沿 ZD 客观结构位）', 'H4');
    } else if (v.centre === 'below') {
      add('收盘回到 ' + px(v.zd) + ' 以上', v.zd, '回到中枢内部，向下离开未延续（中枢下沿 ZD 客观结构位）');
      add('收盘高于 ' + px(v.zg), v.zg, '从中枢下方回到中枢上方（中枢上沿 ZG 客观结构位）');
    }
    if (v.pending && v.pending.kind === 1 && v.pending.price > c) add('最高价超过 ' + px(v.pending.price), v.pending.price, md(v.pending.date) + ' 的阶段高点不再是本段最高点；后续形成更高顶分型时本段终点上移');
    if (v.pending && v.pending.kind === -1 && v.pending.price < c) add('最低价跌破 ' + px(v.pending.price), v.pending.price, md(v.pending.date) + ' 的阶段低点不再是本段最低点；后续形成更低底分型时本段终点下移');
    if (v.high > c) add('最高价超过 ' + px(v.high), v.high, '超过近 120 日高点，区间上移');
    if (v.low < c) add('最低价跌破 ' + px(v.low), v.low, '低于近 120 日低点，区间下移');
    return out.sort(function (a, b) { return b.price - a.price; });
  }

  function statText(s, base) {
    if (!s || !s.n) return '这种情况在历史样本里没有足够的记录。';
    var one = function (x) { return '涨跌中位数 ' + pct(x.median) + '，中间一半在 ' + pct(x.q25) + ' 至 ' + pct(x.q75) + '，下跌的占 ' + share(x.down_share) + '，期间最大回撤超过 15% 的占 ' + share(x.dd15_share); };
    return '同样情况（' + s.n.toLocaleString('en-US') + ' 个股票日）之后 20 个交易日：' + one(s) + (num(s.rel_median) ? '，和同一天全市场中位数相比的中位数是 ' + pct(s.rel_median, 2) : '') + '。' + (base && base.n ? '全部股票日：' + one(base) + '。' : '');
  }

  function ruleOf(id) { return STATS && STATS.rules ? STATS.rules.filter(function (r) { return r.id === id; })[0] : null; }
  function ruleTag(id) { var r = ruleOf(id); return r ? '（' + id + ' ' + r.name + '条件，' + (r.passed ? r.verdict : '检验未通过') + '）' : ''; }

  // “持有看什么”里的“情况”一行
  function stance(v) {
    if (!v) return null;
    var lines = [v.date + '：' + now(v).join('；') + '。'];
    paths(v).forEach(function (p) { lines.push(p.cond + '（' + pct(p.gap) + '）：' + p.means + (p.rule ? ruleTag(p.rule) : '') + '。'); });
    lines.push(statText(v.stats, v.base));
    lines.push('以上为中枢 ZG/ZD 客观结构位、结构变化条件与 24 格历史描述统计（笔与中枢需后续 K 线确认，具滞后性；H1–H4 规则均检验未通过），仅供客观结构观察，页面不提供仓位与操作建议。' + (v.adjusted ? '价位是前复权价。' : '价位用未复权日线算出。'));
    return lines.join('\n');
  }

  function badge(level, opts) { var Bd = (typeof self !== 'undefined' ? self : {}).CPEvidenceBadge; return Bd ? Bd.html(level, opts) : ''; }
  // replay：回放某个历史日期时只列当天的结构和价位；全市场统计和检验结论是事后算的，不显示
  function html(v, replay) {
    if (!v) return '<p class="note">已发布日线不足 250 个交易日，或还没有已确认的笔，不判定当前情况。</p>';
    var range = STATS && STATS.window ? STATS.window[0].slice(0, 7) + ' 至 ' + STATS.window[1].slice(0, 7) : '';
    var s = v.stats, b = v.base;
    var statRow = function (name, x) {
      return x && x.n ? '<tr><td>' + name + '</td><td>' + x.n.toLocaleString('en-US') + '</td><td>' + pct(x.median) + '</td><td>' + pct(x.q25) + ' 至 ' + pct(x.q75) + '</td><td>' + share(x.down_share) + '</td><td>' + (num(x.dd15_share) ? share(x.dd15_share) : '—') + '</td><td>' + (num(x.rel_median) && name !== '全部股票日' ? pct(x.rel_median, 2) : '—') + '</td></tr>' : '';
    };
    var rules = STATS && STATS.rules ? STATS.rules : [];
    if (replay) {
      return '<ul class="hs-now">' + now(v, true).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>' +
        '<div class="hs-scroll"><table class="table hs-paths"><thead><tr><th>如果</th><th>距收盘</th><th>结构变化说明</th></tr></thead><tbody>' +
        paths(v).map(function (p) { return '<tr><td>' + esc(p.cond) + '</td><td>' + pct(p.gap) + '</td><td>' + esc(p.means) + '</td></tr>'; }).join('') + '</tbody></table></div>' +
        '<p class="note">这是 ' + esc(v.date) + ' 当天的客观结构位与结构变化条件。同样情况的历史统计和规则检验结论是事后算的，回放时不显示。</p>';
    }
    return '<ul class="hs-now">' + now(v).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>' +
      '<div class="hs-scroll"><table class="table hs-paths"><thead><tr><th>如果</th><th>距收盘</th><th>结构变化说明</th></tr></thead><tbody>' +
      paths(v).map(function (p) {
        var r = p.rule && ruleOf(p.rule);
        var failText = r && !r.passed ? '（' + p.rule + ' 检验未通过）' : '';
        return '<tr><td>' + esc(p.cond) + '</td><td>' + pct(p.gap) + '</td><td>' + esc(p.means) + failText + (r ? ' ' + badge(r.passed ? 'pass' : 'fail', { label: p.rule + ' ' + r.verdict, detail: r.detail, n: r.n }) : '') + '</td></tr>';
      }).join('') + '</tbody></table></div>' +
      '<h3 class="pp-sub">历史上同样情况之后 20 个交易日 ' + badge('descriptive', { detail: '全市场沪深 A 股 ' + range + ' 每个股票日按同一算法归入 24 种情况后的统计（后复权）。本页的情况是用这只股票已发布的日线（' + esc(v.first) + ' 起）算的，' + (v.adjusted ? '已按复权因子折成以当天价格为基准的前复权价，和检验用的后复权口径一致。' : '这只股票没有已发布的复权数据，用的是未复权日线，窗口内有除权除息时结构会有出入。'), n: s ? s.n : 0 }) + '</h3>' +
      (s && s.n ? '<div class="hs-scroll"><table class="table hs-stats"><thead><tr><th></th><th>股票日</th><th>涨跌中位数</th><th>中间一半</th><th>下跌占比</th><th>最大回撤超 15%</th><th>比同日全市场中位数</th></tr></thead><tbody>' +
        statRow('同样情况', s) + (v.regimes || []).map(function (r) { return statRow('其中' + r.name, r.stats); }).join('') + statRow('全部股票日', b) + (v.own && v.own.n >= 20 ? statRow('本股同样情况', v.own) : '<tr><td>本股同样情况</td><td>' + (v.own ? v.own.n : 0) + '</td><td colspan="5">不足 20 个，不列统计</td></tr>') + '</tbody></table></div>' +
        '<p class="note">“本股同样情况”是这只股票自己在 ' + esc(v.date) + ' 以前处在同一种情况的日子（' + (v.own && v.own.n ? v.own.n : 0) + ' 个，相邻的日子互相重叠，不是独立样本）。该表仅描述历史同类结构的收益分布，不构成投资或买卖建议。</p>' : '<p class="note">这种情况在历史样本里没有足够的记录。</p>') +
      (rules.length ? '<h3 class="pp-sub">四条登记规则的检验结论（均检验未通过）</h3><div class="hs-scroll"><table class="table hs-rules"><thead><tr><th>规则</th><th>条件</th><th>判定段结果</th></tr></thead><tbody>' +
        rules.map(function (r) { return '<tr><td>' + r.id + ' ' + esc(r.name) + (!r.passed ? ' <span class="muted">（检验未通过）</span>' : '') + ' ' + badge(r.passed ? 'pass' : 'fail', { label: r.passed ? r.verdict : '检验未通过', detail: r.detail, n: r.n }) + '</td><td>' + esc(r.cond) + '</td><td>' + esc(r.result) + (!r.passed ? '（检验未通过）' : '') + '</td></tr>'; }).join('') +
        '</tbody></table></div>' : '') +
      '<p class="note">笔至少 5 根合并后的 K 线，中枢是连续三笔的重叠区间，只用已确认的笔，所以结构比行情晚几天到十几天；还没确认的这一段单独列在上面。' + (v.adjusted ? '价位是前复权价，除权除息之前的价位和当时的成交价不同。' : '') + '以上客观结构位与历史统计仅供客观结构观察，页面不提供仓位与操作建议。</p>';
  }

  function render(el, bars, end, ph) {
    if (!el) return;
    var v = view(bars, end, ph);
    var body = el.querySelector('[data-hs-body]');
    if (body) body.innerHTML = html(v, end != null);
  }

  return { chan: chan, adjust: adjust, view: view, now: now, paths: paths, statText: statText, stance: stance, html: html, render: render };
});
