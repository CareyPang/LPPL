/* 个股页“微观分析”：按 docs/microstructure_descriptive_v1.md 登记的口径，用已发布的日线和 30 分钟线算成交量、OBV、
   分钟线买卖失衡（VPIN）和方向熵。全部是描述统计，没有检验过，不产生结论。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.LPPLMicroAnalysis = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var SIGMA_DAYS = 20, VPIN_DAYS = 10, ENTROPY_DAYS = 20, WORD = 3;
  var num = Number.isFinite;

  function phi(z) { // 标准正态分布函数（Abramowitz–Stegun 7.1.26）
    var x = Math.abs(z) / Math.SQRT2, t = 1 / (1 + 0.3275911 * x);
    var erf = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
    return z >= 0 ? 0.5 * (1 + erf) : 0.5 * (1 - erf);
  }
  function mean(values) { return values.length ? values.reduce(function (a, b) { return a + b; }, 0) / values.length : null; }
  function std(values) {
    if (values.length < 2) return null;
    var m = mean(values);
    return Math.sqrt(values.reduce(function (a, b) { return a + (b - m) * (b - m); }, 0) / (values.length - 1));
  }

  function daily(bars) {
    var rows = (Array.isArray(bars) ? bars : []).filter(function (b) { return b && num(b.close) && num(b.volume) && b.volume >= 0; });
    var obv = 0, series = rows.map(function (b, i) {
      if (i) obv += b.close > rows[i - 1].close ? b.volume : b.close < rows[i - 1].close ? -b.volume : 0;
      return { date: b.date, close: b.close, volume: b.volume, obv: obv };
    });
    var n = series.length, last = series[n - 1];
    var avg = function (k) { return n >= k ? mean(series.slice(n - k).map(function (r) { return r.volume; })) : null; };
    var v5 = avg(5), v60 = avg(60);
    var ago = n > 20 ? series[n - 21] : null;
    return { asof: last ? last.date : null, n: n, series: series, volume: last ? last.volume : null,
      volumeRatio: v5 != null && v60 ? v5 / v60 : null,
      obvChange20: ago ? last.obv - ago.obv : null,
      obvShare20: ago ? (last.obv - ago.obv) / (series.slice(n - 20).reduce(function (a, r) { return a + r.volume; }, 0) || NaN) : null,
      priceChange20: ago && ago.close ? last.close / ago.close - 1 : null };
  }

  /* 分钟线没有买卖方向：一根的买量比例 = Φ(这根的涨跌幅 / 此前 20 个交易日各根涨跌幅的标准差)。
     每个交易日一个值：净买比例 = Σ量×(2×买量比例−1) / Σ量；VPIN = 最近 10 个交易日 |净买比例| 的平均。 */
  function intraday(bars) {
    var rows = (Array.isArray(bars) ? bars : []).filter(function (b) {
      return b && typeof b.t === 'string' && num(b.c) && b.c > 0 && num(b.v) && b.v >= 0;
    });
    var days = [], byDay = {};
    rows.forEach(function (b, i) {
      var day = b.t.slice(0, 10), ret = i ? Math.log(b.c / rows[i - 1].c) : null;
      if (!byDay[day]) { byDay[day] = { date: day, bars: [] }; days.push(byDay[day]); }
      byDay[day].bars.push({ ret: ret, v: b.v });
    });
    var series = days.map(function (day, d) {
      var past = [];
      days.slice(Math.max(0, d - SIGMA_DAYS), d).forEach(function (p) { p.bars.forEach(function (b) { if (b.ret != null) past.push(b.ret); }); });
      var sigma = d >= SIGMA_DAYS ? std(past) : null, volume = 0, net = 0;
      day.bars.forEach(function (b) {
        if (b.ret == null || !sigma) return;
        volume += b.v; net += b.v * (2 * phi(b.ret / sigma) - 1);
      });
      return { date: day.date, imbalance: sigma && volume ? net / volume : null,
        signs: day.bars.map(function (b) { return b.ret > 0 ? 'U' : b.ret < 0 ? 'D' : ''; }).join('') };
    });
    series.forEach(function (row, d) {
      var window = series.slice(Math.max(0, d - VPIN_DAYS + 1), d + 1).map(function (r) { return r.imbalance; });
      row.vpin = window.length === VPIN_DAYS && window.every(num) ? mean(window.map(Math.abs)) : null;
      row.entropy = d + 1 >= ENTROPY_DAYS ? entropy(series.slice(d + 1 - ENTROPY_DAYS, d + 1).map(function (r) { return r.signs; }).join('')) : null;
    });
    var last = series[series.length - 1] || {};
    return { asof: last.date || null, days: series.length, first: series.length ? series[0].date : null, series: series,
      imbalance: num(last.imbalance) ? last.imbalance : null, vpin: num(last.vpin) ? last.vpin : null,
      entropy: num(last.entropy) ? last.entropy : null };
  }
  /* 涨 / 跌方向序列里相邻 3 根组成的 8 种片段的香农熵，单位比特，上限 3。平盘的根不计。 */
  function entropy(signs) {
    var counts = {}, total = 0;
    for (var i = 0; i + WORD <= signs.length; i++) { var w = signs.slice(i, i + WORD); counts[w] = (counts[w] || 0) + 1; total += 1; }
    if (total < 100) return null;
    return Object.keys(counts).reduce(function (a, k) { var p = counts[k] / total; return a - p * Math.log2(p); }, 0);
  }

  function pct(v, signed) { return num(v) ? (signed && v > 0 ? '+' : '') + (v * 100).toFixed(1).replace('-', '−') + '%' : '—'; }
  function rows(d, m) {
    var out = [];
    if (d && d.n) {
      out.push({ name: '成交量', value: num(d.volumeRatio) ? '近 5 日均量是近 60 日均量的 ' + d.volumeRatio.toFixed(2) + ' 倍' : '日线不足 60 根',
        basis: '日线，截至 ' + d.asof, key: 'volume' });
      out.push({ name: 'OBV', value: num(d.obvShare20) ? '近 20 日累计变化占同期成交量的 ' + pct(d.obvShare20, true) + '；同期收盘价 ' + pct(d.priceChange20, true) : '日线不足 21 根',
        basis: '日线，截至 ' + d.asof, key: 'obv' });
    }
    if (m && m.days) {
      var span = '30 分钟线，' + m.first + ' 起 ' + m.days + ' 个交易日';
      out.push({ name: '当日净买比例', value: num(m.imbalance) ? pct(m.imbalance, true) + '（按每根涨跌估算，正为偏买）' : '分钟线不足 ' + (SIGMA_DAYS + 1) + ' 个交易日',
        basis: span, key: 'imbalance' });
      out.push({ name: 'VPIN', value: num(m.vpin) ? m.vpin.toFixed(2) + '（近 ' + VPIN_DAYS + ' 日买卖失衡程度，0 到 1）' : '分钟线不足 ' + (SIGMA_DAYS + VPIN_DAYS) + ' 个交易日',
        basis: span, key: 'vpin' });
      out.push({ name: '方向熵', value: num(m.entropy) ? m.entropy.toFixed(2) + ' 比特（近 ' + ENTROPY_DAYS + ' 日，上限 3，越低同方向连续越多）' : '分钟线不足 ' + ENTROPY_DAYS + ' 个交易日',
        basis: span, key: 'entropy' });
    }
    return out;
  }
  function spark(values) {
    var pts = values.filter(num);
    if (pts.length < 2) return '';
    var lo = Math.min.apply(null, pts), hi = Math.max.apply(null, pts), w = 120, h = 28;
    var d = pts.map(function (v, i) {
      return (i ? 'L' : 'M') + (i * w / (pts.length - 1)).toFixed(1) + ' ' + (hi === lo ? h / 2 : h - 2 - (v - lo) * (h - 4) / (hi - lo)).toFixed(1);
    }).join(' ');
    return '<svg class="micro-spark" viewBox="0 0 ' + w + ' ' + h + '" width="' + w + '" height="' + h + '" aria-hidden="true"><path d="' + d + '" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
  }
  function sparks(d, m) {
    var tail = function (list, key) { return list.slice(-60).map(function (r) { return r[key]; }); };
    return { volume: d ? spark(tail(d.series, 'volume')) : '', obv: d ? spark(tail(d.series, 'obv')) : '',
      imbalance: m ? spark(tail(m.series, 'imbalance')) : '', vpin: m ? spark(tail(m.series, 'vpin')) : '', entropy: m ? spark(tail(m.series, 'entropy')) : '' };
  }
  return { daily: daily, intraday: intraday, entropy: entropy, phi: phi, rows: rows, sparks: sparks };
});
