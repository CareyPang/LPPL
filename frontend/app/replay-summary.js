/* 历史回放汇总：只数已封存的周度结果里出现过几段顶部聚类、之后行情怎么走。描述统计，不重算模型。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLReplaySummary = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  var SCALES = ['6-12m', '12-24m'], HORIZON = 60, HORIZONS = [20, 60, 120];
  var LABELS = { '6-12m': '6–12个月', '12-24m': '12–24个月' };
  function windowOf(frame, scale) {
    // 有按尺度发布的聚类时用主聚类的区间；frame.w 是合格拟合的汇总范围，可能跨出每个聚类。
    var clusters = frame && frame.clusters;
    if (clusters && Object.prototype.hasOwnProperty.call(clusters, scale)) {
      var list = Array.isArray(clusters[scale]) ? clusters[scale] : [];
      var main = list.filter(function (c) { return c && c.rank === 'main'; })[0] || list[0];
      return main && main.q20_date && main.q80_date ? [String(main.q20_date), String(main.q80_date)] : null;
    }
    var w = frame && frame.w && frame.w[scale];
    return Array.isArray(w) && w.length === 2 && w[0] && w[1] ? [String(w[0]), String(w[1])] : null;
  }
  function later(bars, date, horizon) {
    var start = -1;
    for (var i = 0; i < bars.length; i++) if (bars[i].date <= date) start = i; else break;
    if (start < 0 || bars[start].date !== date) return null;
    var base = Number(bars[start].close), rest = bars.slice(start + 1, start + 1 + horizon);
    if (!(base > 0) || !rest.length) return { close: base > 0 ? base : null, days: 0, complete: false, maxPct: null, minPct: null };
    var closes = rest.map(function (bar) { return Number(bar.close); }).filter(Number.isFinite);
    return { close: base, days: rest.length, complete: rest.length >= horizon,
      maxPct: Math.max.apply(null, closes) / base - 1, minPct: Math.min.apply(null, closes) / base - 1 };
  }
  function summarize(history, bars, options) {
    options = options || {};
    var horizon = options.horizon || HORIZON, scales = options.scales || SCALES;
    var frames = (history && Array.isArray(history.frames) ? history.frames : [])
      .filter(function (f) { return f && typeof f.asof === 'string'; })
      .slice().sort(function (a, b) { return a.asof.localeCompare(b.asof); });
    var series = (Array.isArray(bars) ? bars : []).map(function (bar) {
      return { date: String(bar.date || bar.time || '').slice(0, 10), close: bar.close };
    }).filter(function (bar) { return bar.date; }).sort(function (a, b) { return a.date.localeCompare(b.date); });
    var episodes = [];
    scales.forEach(function (scale) {
      var open = null;
      frames.forEach(function (frame) {
        var w = windowOf(frame, scale);
        if (w && !open) {
          open = { scale: scale, scaleLabel: LABELS[scale] || scale, first: frame.asof, last: frame.asof, weeks: 1, window: w,
            later: series.length ? later(series, frame.asof, horizon) : null };
          episodes.push(open);
        } else if (w) { open.weeks++; open.last = frame.asof; }
        else open = null;
      });
    });
    episodes.sort(function (a, b) { return a.first.localeCompare(b.first) || a.scale.localeCompare(b.scale); });
    return { frames: frames.length, from: frames.length ? frames[0].asof : '', to: frames.length ? frames[frames.length - 1].asof : '',
      horizon: horizon, scales: scales.map(function (s) { return LABELS[s] || s; }), episodes: episodes };
  }
  function normalize(bars) {
    return (Array.isArray(bars) ? bars : []).map(function (bar) {
      return { date: String(bar.date || bar.time || '').slice(0, 10), close: Number(bar.close) };
    }).filter(function (bar) { return bar.date; }).sort(function (a, b) { return a.date.localeCompare(b.date); });
  }
  // 某个截止日之后第 20 / 60 / 120 个交易日的收盘相对当日收盘的涨跌；没走满的档不给数。
  function outcomes(bars, date, horizons) {
    var series = normalize(bars), start = -1;
    for (var i = 0; i < series.length; i++) if (series[i].date === date) { start = i; break; }
    if (start < 0 || !(series[start].close > 0)) return null;
    var base = series[start].close, available = series.length - 1 - start;
    return (horizons || HORIZONS).map(function (h) {
      var bar = series[start + h];
      return bar && Number.isFinite(bar.close)
        ? { horizon: h, complete: true, days: h, date: bar.date, pct: bar.close / base - 1 }
        : { horizon: h, complete: false, days: Math.max(0, available), date: '', pct: null };
    });
  }
  function median(values) {
    if (!values.length) return null;
    var sorted = values.slice().sort(function (a, b) { return a - b; }), mid = sorted.length >> 1;
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }
  // 把周度结果分成“当周有顶部区间”和“当周没有”，各数之后走满的周数和涨跌中位数。相邻周的区间重叠，只作描述。
  function compare(history, bars, options) {
    options = options || {};
    var horizons = options.horizons || HORIZONS, scales = options.scales || SCALES, series = normalize(bars);
    var groups = { window: { weeks: 0, by: {} }, none: { weeks: 0, by: {} } };
    (history && Array.isArray(history.frames) ? history.frames : []).forEach(function (frame) {
      if (!frame || typeof frame.asof !== 'string') return;
      var group = groups[scales.some(function (s) { return windowOf(frame, s); }) ? 'window' : 'none'];
      group.weeks++;
      (outcomes(series, frame.asof, horizons) || []).forEach(function (o) {
        if (o.complete) (group.by[o.horizon] = group.by[o.horizon] || []).push(o.pct);
      });
    });
    return ['window', 'none'].map(function (id) {
      return { id: id, label: id === 'window' ? '当周有顶部区间' : '当周没有顶部区间', weeks: groups[id].weeks,
        cells: horizons.map(function (h) {
          var values = groups[id].by[h] || [];
          return { horizon: h, n: values.length, median: median(values) };
        }) };
    });
  }
  function pct(value) {
    if (value == null || !Number.isFinite(value)) return '—';
    return (value > 0 ? '+' : value < 0 ? '−' : '') + Math.abs(value * 100).toFixed(1) + '%';
  }
  function headline(summary) {
    if (!summary.frames) return '';
    var span = '已封存的 ' + summary.frames + ' 个周度结果（' + summary.from + ' 至 ' + summary.to + '）里，';
    return summary.episodes.length
      ? span + summary.scales.join('、') + '两档共出现过 ' + summary.episodes.length + ' 段顶部聚类。'
      : span + summary.scales.join('、') + '两档都没有出现过顶部聚类。';
  }
  function rows(summary) {
    return summary.episodes.map(function (e) {
      var l = e.later;
      return { scale: e.scaleLabel, first: e.first, weeks: '连续 ' + e.weeks + ' 周',
        close: l && l.close != null ? l.close.toFixed(2) : '—', window: e.window[0] + ' 至 ' + e.window[1],
        after: !l ? '行情未覆盖该日' : !l.days ? '之后还没有行情'
          : '最高 ' + pct(l.maxPct) + '，最低 ' + pct(l.minPct) + (l.complete ? '' : '（只过了 ' + l.days + ' 个交易日）') };
    });
  }
  return { summarize: summarize, headline: headline, rows: rows, pct: pct, outcomes: outcomes, compare: compare, HORIZON: HORIZON, HORIZONS: HORIZONS };
});
