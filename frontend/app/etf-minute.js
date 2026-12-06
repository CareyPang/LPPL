/* 宽基 ETF 每分钟成交额：只读已发布的 minute 存档（全部宽基 ETF 合计，亿元），和此前若干日同一分钟的均值对照。
   只作描述统计：不判断是谁在买卖，不产生信号。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.EtfMinute = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var MIN_BASE = 5, MULT = 2;

  function days(doc) { return doc && doc.days ? Object.keys(doc.days).sort() : []; }

  /* 某一天对照它之前最多 span 个交易日；之前不足 MIN_BASE 天时不给对照 */
  function view(doc, day, span) {
    var all = days(doc), i = all.indexOf(day);
    if (i < 0) return null;
    var today = doc.days[day], prior = all.slice(Math.max(0, i - span), i), ok = prior.length >= MIN_BASE;
    var base = ok ? today.map(function (_, k) { return prior.reduce(function (s, d) { return s + doc.days[d][k]; }, 0) / prior.length; }) : null;
    var total = today.reduce(function (s, v) { return s + v; }, 0), baseTotal = base ? base.reduce(function (s, v) { return s + v; }, 0) : null;
    var high = [], top = null;
    if (base) today.forEach(function (v, k) {
      if (!(base[k] > 0)) return;
      var r = v / base[k];
      if (r >= MULT) high.push(k);
      if (!top || r > top.ratio) top = { k: k, ratio: r };
    });
    return { day: day, minutes: doc.minutes, today: today, base: base, n: prior.length, total: total, baseTotal: baseTotal, high: high, top: top };
  }

  var hm = function (m) { return m.slice(0, 2) + ':' + m.slice(2); };
  var f1 = function (v) { return num(v) ? v.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : '—'; };

  function read(v, hover) {
    if (!v) return '暂无分钟成交数据。';
    if (hover != null && v.minutes[hover]) {
      var b = v.base ? v.base[hover] : null;
      return v.day + ' ' + hm(v.minutes[hover]) + '：成交 ' + v.today[hover].toFixed(2) + ' 亿元' +
        (b > 0 ? '，此前 ' + v.n + ' 日同一分钟平均 ' + b.toFixed(2) + ' 亿元，为 ' + (v.today[hover] / b).toFixed(1) + ' 倍。' : '。');
    }
    var s = v.day + '：全天成交 ' + f1(v.total) + ' 亿元';
    if (!v.base) return s + '。存档只有此前 ' + v.n + ' 个交易日，满 ' + MIN_BASE + ' 日后才给同一分钟的对照。';
    s += '，为此前 ' + v.n + ' 日平均（' + f1(v.baseTotal) + ' 亿元）的 ' + (v.total / v.baseTotal).toFixed(2) + ' 倍；';
    return s + (v.high.length ? '有 ' + v.high.length + ' 分钟达到同一分钟均值的 ' + MULT + ' 倍以上，最高在 ' + hm(v.minutes[v.top.k]) + '（' + v.top.ratio.toFixed(1) + ' 倍）。' : '没有哪一分钟达到同一分钟均值的 ' + MULT + ' 倍。');
  }

  function draw(canvas, v, hover) {
    var w = canvas.clientWidth, h = canvas.clientHeight, dpr = (typeof devicePixelRatio === 'number' && devicePixelRatio) || 1;
    canvas.width = w * dpr; canvas.height = h * dpr;
    var c = canvas.getContext('2d'); c.scale(dpr, dpr); c.clearRect(0, 0, w, h);
    var L = 34, R = 10, T = 8, B = 22, pw = w - L - R, ph = h - T - B;
    c.font = '10px Inter,system-ui,sans-serif'; c.textBaseline = 'middle';
    if (!v || pw <= 0) { c.fillStyle = '#6a6d78'; c.fillText('暂无分钟成交数据', L, h / 2); return null; }
    var n = v.today.length, max = Math.max.apply(null, v.today.concat(v.base || [])) * 1.05 || 1;
    var x = function (i) { return L + (i + 0.5) / n * pw; }, y = function (val) { return T + ph - val / max * ph; };
    var raw = max / 4, mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), f = raw / mag, step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag;
    c.textAlign = 'right';
    for (var t = 0; t <= max; t += step) {
      var gy = Math.round(y(t)) + 0.5;
      c.strokeStyle = '#eef1f6'; c.lineWidth = 1; c.beginPath(); c.moveTo(L, gy); c.lineTo(L + pw, gy); c.stroke();
      c.fillStyle = '#6a6d78'; c.fillText(String(+t.toFixed(4)), L - 6, y(t));
    }
    var bw = Math.max(1, pw / n - 0.6), mark = {};
    v.high.forEach(function (k) { mark[k] = 1; });
    v.today.forEach(function (val, i) { c.fillStyle = mark[i] ? '#b36a00' : '#9db4dc'; c.fillRect(x(i) - bw / 2, y(val), bw, T + ph - y(val)); });
    if (v.base) {
      c.beginPath(); v.base.forEach(function (val, i) { i ? c.lineTo(x(i), y(val)) : c.moveTo(x(i), y(val)); });
      c.strokeStyle = '#131722'; c.lineWidth = 1.2; c.stroke();
    }
    c.fillStyle = '#6a6d78'; c.textBaseline = 'alphabetic'; c.textAlign = 'center';
    ['0930', '1030', '1130', '1400', '1500'].forEach(function (m, k) {
      var i = v.minutes.indexOf(m);
      if (i < 0) return;
      c.textAlign = k === 0 ? 'left' : k === 4 ? 'right' : 'center';
      c.fillText(m === '1130' ? '11:30/13:00' : hm(m), k === 0 ? L : k === 4 ? L + pw : x(i), h - 6);
    });
    if (hover != null && v.today[hover] != null) {
      var hx = Math.round(x(hover)) + 0.5;
      c.strokeStyle = '#9aa0ad'; c.lineWidth = 1; c.beginPath(); c.moveTo(hx, T); c.lineTo(hx, T + ph); c.stroke();
    }
    return { left: L, width: pw };
  }

  function indexAt(geom, n, px) {
    if (!geom || !n) return null;
    return Math.max(0, Math.min(n - 1, Math.floor((px - geom.left) / geom.width * n)));
  }

  return { MIN_BASE: MIN_BASE, MULT: MULT, days: days, view: view, read: read, draw: draw, indexAt: indexAt };
});
