/* 条件清单：把已发布的顶部区间、底分、底部信号、止跌检查列成“空仓看几条 / 持有看几条、现在满足几条”。
   只计数、不加权，不重算模型；历史频率只在最新视图显示，回放时不带出事后汇总。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLConditionChecklist = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  var MAIN = ['6-12m', '12-24m'];
  var STATE = { met: '满足', unmet: '不满足', unknown: '没有数据' };
  function pct(value, digits) {
    return value == null || !Number.isFinite(Number(value)) ? '—' : (Number(value) * 100).toFixed(digits == null ? 0 : digits) + '%';
  }
  function topItem(decision, history, historical) {
    var scales = (decision.top && decision.top.scales || []).filter(function (s) { return MAIN.indexOf(s.scale) >= 0; });
    var withWindow = scales.filter(function (s) { return s.status === 'window'; });
    var computed = scales.filter(function (s) { return s.status !== 'not_computed'; });
    var state = withWindow.length ? 'met' : computed.length === MAIN.length ? 'unmet' : 'unknown';
    var now = withWindow.length ? withWindow.map(function (s) {
      return s.label + ' ' + s.windows.map(function (b) { return b.q20_date + ' 至 ' + b.q80_date; }).join('、');
    }).join('；') : state === 'unmet' ? '两档都算过，没有顶部区间' : '有尺度这次没有计算';
    var summary = !historical && history && history.episode_summary || {};
    var parts = MAIN.map(function (scale) {
      var s = summary[scale];
      if (!s || !(s.n_episodes > 0)) return '';
      return ({ '6-12m': '6–12个月', '12-24m': '12–24个月' })[scale] + ' 出现过 ' + s.n_episodes + ' 段，区间前后 ' + s.buffer_days +
        ' 天内见顶的占 ' + pct(s.hit_rate_buffered, 1) + '，随机对照 ' + pct(s.null_hit_rate_buffered, 1);
    }).filter(Boolean);
    var evidence = history && history.scale_evidence && history.scale_evidence['6-12m'] || 'none';
    return { id: 'top_window', label: '6–12个月或 12–24个月有顶部区间', state: state, now: now,
      freq: historical ? '回放时不显示事后汇总' : parts.length ? parts.join('；') + '。' : '没有历史统计', evidence: evidence };
  }
  function scoreItem(decision, historical) {
    var b = decision.bottom || {};
    var state = b.score == null ? 'unknown' : b.status === 'candidate' ? 'met' : 'unmet';
    var now = b.score == null ? '这一天没有已发布的底分' : (b.gate ? b.gate.label : b.score + ' 分') + '（' + b.asof + '）';
    var s = b.summary;
    return { id: 'bottom_score', label: '底部条件分达到 60 分', state: state, now: now,
      freq: historical ? '回放时不显示事后汇总' : s ? '历史上 ' + s.n + ' 次，50 周后上涨的占 ' + pct(s.winRate50w) +
        (s.baselineWinRate50w != null ? '，任意一天对照 ' + pct(s.baselineWinRate50w) : '') + '。' : '没有历史统计',
      evidence: 'descriptive' };
  }
  function signalItem(signal, historical, asof) {
    var label = '股债利差和破净股占比同时在高分位（全市场，沪深300 口径）';
    var c = signal && signal.current;
    if (historical || !c) return { id: 'bottom_signal', label: label, state: 'unknown',
      now: historical ? '只有最新一天的记录，回放时不显示' : '没有读到', freq: historical ? '回放时不显示事后汇总' : '没有历史统计', evidence: 'descriptive' };
    // 只在记录日期和本页数据日期是同一天时计数，别的日期的读数只列出、不算满足或不满足。
    var sameDay = !asof || c.date === asof;
    var s = signal.summary || {}, base = signal.baseline || {};
    return { id: 'bottom_signal', label: label, state: !sameDay ? 'unknown' : c.signal === true ? 'met' : 'unmet',
      now: '股债利差分位 ' + pct(c.erp_pct) + '，破净占比分位 ' + pct(c.pbn_pct) + '（' + c.date + (sameDay ? '' : '，和本页数据日期 ' + asof + ' 不是同一天，不计数') + '）',
      freq: s.n_with_250d > 0 ? '历史上 ' + s.n_with_250d + ' 次，250 个交易日后上涨的占 ' + pct(s.share_up_250) +
        (base.share_up_250 != null ? '，任意一天对照 ' + pct(base.share_up_250) : '') + '。' : '没有历史统计',
      evidence: 'descriptive' };
  }
  function coolingItem(decision, wanted) {
    var c = decision.cooling || {}, known = ['blocked', 'clear', 'watch'].indexOf(c.status) >= 0;
    var text = ({ blocked: '未通过', clear: '通过', watch: '部分通过' })[c.status];
    return { id: wanted === 'clear' ? 'cooling_clear' : 'cooling_blocked',
      label: wanted === 'clear' ? '止跌检查通过' : '止跌检查未通过',
      state: !known ? 'unknown' : c.status === wanted ? 'met' : 'unmet',
      now: known ? '止跌检查' + text : '这一天的结果没有附带止跌检查', freq: '没有历史统计', evidence: 'none' };
  }
  function side(items) {
    return { items: items, total: items.length,
      met: items.filter(function (i) { return i.state === 'met'; }).length,
      unknown: items.filter(function (i) { return i.state === 'unknown'; }).length };
  }
  function build(input) {
    var decision = input && input.decision;
    if (!decision || !decision.stance) return null;
    var historical = !!input.historical, top = topItem(decision, input.history, historical);
    return {
      historical: historical,
      flat: side([scoreItem(decision, historical), signalItem(input.bottomSignal, historical, input.asof), coolingItem(decision, 'clear')]),
      holding: side([top, coolingItem(decision, 'blocked')])
    };
  }
  function headline(name, s) {
    return name + '看 ' + s.total + ' 条，现在满足 ' + s.met + ' 条' + (s.unknown ? '，' + s.unknown + ' 条没有数据' : '') + '。';
  }
  function render(doc, view, options) {
    var host = doc.getElementById('condition-checklist');
    if (!host) return false;
    host.replaceChildren();
    host.hidden = !view;
    if (!view) return false;
    var badge = options && options.badge;
    function node(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
    host.appendChild(node('h3', 'condition-title', '条件清单'));
    [['flat', '空仓'], ['holding', '持有']].forEach(function (pair) {
      var s = view[pair[0]], block = node('section', 'condition-side');
      block.dataset.side = pair[0]; block.dataset.met = String(s.met); block.dataset.total = String(s.total);
      block.appendChild(node('p', 'condition-count', headline(pair[1], s)));
      var list = node('ul', 'condition-list');
      s.items.forEach(function (item) {
        var row = node('li', 'condition-item');
        row.dataset.id = item.id; row.dataset.state = item.state;
        var head = node('div', 'condition-head');
        head.append(node('span', 'condition-state', STATE[item.state]), node('b', '', item.label));
        if (!view.historical && badge && typeof badge.html === 'function') { var holder = node('span', 'condition-badge'); holder.innerHTML = badge.html(item.evidence); head.appendChild(holder); }
        row.append(head, node('p', 'condition-now', '现在：' + item.now + '。'), node('p', 'condition-freq', '历史频率：' + item.freq));
        list.appendChild(row);
      });
      block.appendChild(list);
      host.appendChild(block);
    });
    if (view.historical) host.appendChild(node('p', 'condition-note', '证据等级和历史频率都是事后评测的结果，回放时不显示。'));
    host.appendChild(node('p', 'condition-note', '满足几条只是计数，各条没有加权，也没有检验过“满足得越多结果越好”。' +
      '历史频率用的是全部历史，包含开发段，不是样本外结果。不构成买卖依据。'));
    return true;
  }
  return { build: build, render: render, headline: headline };
});
