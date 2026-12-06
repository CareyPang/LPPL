/* 宽基 ETF 份额与指数背离度：只读已发布的 divergence 行 [日期, 5 日资金流比例, 沪深300 5 日涨跌, 背离度, 分位]，不在前端重算。
   登记检验 etf_divergence_v1 两个方向都未通过，这里只作描述统计。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.EtfDivergence = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var VERDICT = '之后涨跌已检验（2021-01 至 2026-09）：背离度最高的 2.5% 出现 43 天、计 12 个事件，最低的 2.5% 出现 59 天、计 12 个事件，两个方向都未通过。';

  function rows(div) {
    return ((div && div.rows) || []).filter(function (r) { return r && r[0] && num(r[3]); })
      .map(function (r) { return { d: r[0], flow: num(r[1]) ? r[1] : null, ret: num(r[2]) ? r[2] : null, div: r[3], pct: num(r[4]) ? r[4] : null }; });
  }

  function sliceRange(list, range) {
    if (!list.length || range === 'all') return list;
    var end = new Date(list[list.length - 1].d + 'T00:00:00Z');
    end.setUTCMonth(end.getUTCMonth() - (range === '6m' ? 6 : range === '3y' ? 36 : 12));
    var from = end.toISOString().slice(0, 10);
    return list.filter(function (r) { return r.d >= from; });
  }

  var signed = function (v, k) { return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(k); };
  var pctText = function (v) { return num(v) ? signed(v * 100, 2) + '%' : '—'; };

  /* 一行读数：只陈述数值，不写方向 */
  function read(r, since) {
    if (!r) return '暂无背离度数据。';
    var where = r.pct == null ? '历史不足 120 个交易日，暂不算分位' : '高于' + (since ? ' ' + since + '以来' : '此前') + ' ' + Math.round(r.pct * 100) + '% 的交易日';
    return r.d + '：背离度 ' + signed(r.div, 2) + '（' + where + '）；近 5 日资金流比例 ' + pctText(r.flow) + '，沪深300 近 5 日 ' + pctText(r.ret) + '。';
  }

  function draw(canvas, list, hover, tail) {
    var w = canvas.clientWidth, h = canvas.clientHeight, dpr = (typeof devicePixelRatio === 'number' && devicePixelRatio) || 1;
    canvas.width = w * dpr; canvas.height = h * dpr;
    var c = canvas.getContext('2d'); c.scale(dpr, dpr); c.clearRect(0, 0, w, h);
    var L = 34, R = 10, T = 8, B = 22, pw = w - L - R, ph = h - T - B;
    c.font = '10px Inter,system-ui,sans-serif'; c.textBaseline = 'middle';
    if (!list.length || pw <= 0) { c.fillStyle = '#6a6d78'; c.fillText('暂无背离度数据', L, h / 2); return null; }
    var m = Math.max.apply(null, list.map(function (r) { return Math.abs(r.div); })) * 1.08 || 1;
    var x = function (i) { return L + (list.length > 1 ? i / (list.length - 1) : 0.5) * pw; };
    var y = function (v) { return T + ph / 2 - v / m * ph / 2; };
    var step = m > 4 ? 2 : 1;
    c.textAlign = 'right';
    for (var t = -Math.floor(m / step) * step; t <= m; t += step) {
      var gy = Math.round(y(t)) + 0.5;
      c.strokeStyle = t === 0 ? '#9aa0ad' : '#eef1f6'; c.lineWidth = 1; c.beginPath(); c.moveTo(L, gy); c.lineTo(L + pw, gy); c.stroke();
      c.fillStyle = '#6a6d78'; c.fillText(signed(t, 0), L - 6, y(t));
    }
    c.beginPath(); list.forEach(function (r, i) { i ? c.lineTo(x(i), y(r.div)) : c.moveTo(x(i), y(r.div)); });
    c.strokeStyle = '#131722'; c.lineWidth = 1.2; c.stroke();
    /* 当日分位落在两端的日子打点，只标位置 */
    var cut = num(tail) ? tail : 0.025;
    c.fillStyle = '#b36a00';
    list.forEach(function (r, i) { if (r.pct != null && (r.pct >= 1 - cut || r.pct <= cut)) { c.beginPath(); c.arc(x(i), y(r.div), 2.2, 0, 6.3); c.fill(); } });
    c.fillStyle = '#6a6d78'; c.textBaseline = 'alphabetic';
    var n = Math.min(5, list.length, Math.max(2, Math.floor(pw / 78))), seen = {};
    for (var k = 0; k < n; k++) {
      var i = n > 1 ? Math.round(k * (list.length - 1) / (n - 1)) : 0;
      if (seen[i]) continue; seen[i] = 1;
      c.textAlign = k === 0 ? 'left' : k === n - 1 ? 'right' : 'center';
      c.fillText(list[i].d, x(i), h - 6);
    }
    if (hover != null && list[hover]) {
      var hx = Math.round(x(hover)) + 0.5;
      c.strokeStyle = '#9aa0ad'; c.beginPath(); c.moveTo(hx, T); c.lineTo(hx, T + ph); c.stroke();
      c.fillStyle = '#131722'; c.beginPath(); c.arc(x(hover), y(list[hover].div), 3, 0, 6.3); c.fill();
    }
    return { left: L, width: pw };
  }

  return { VERDICT: VERDICT, rows: rows, sliceRange: sliceRange, read: read, draw: draw };
});
