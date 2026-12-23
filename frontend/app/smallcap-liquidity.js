/* 小盘股流动性对照表：只读已发布的 market/smallcap_latest.json，不在前端重算。
   没有做过历史检验，只把现在的读数和 2024 年 1–2 月放在一起。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.SmallcapLiquidity = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var E = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var SIGNED = { r20: true, rel20: true };

  function value(v, m) {
    if (!num(v)) return '—';
    var text = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: m.digits, maximumFractionDigits: m.digits });
    var sign = v < 0 ? '−' : (SIGNED[m.key] && v > 0 ? '+' : '');
    return sign + text + (m.unit === '%' ? '%' : ' ' + m.unit);
  }

  function range(pair, m) {
    if (!Array.isArray(pair) || !num(pair[0]) || !num(pair[1])) return '—';
    return pair[0] === pair[1] ? value(pair[0], m) : value(pair[0], m) + ' 至 ' + value(pair[1], m);
  }

  function rank(m, since) {
    if (!num(m.rank_pct)) return '—';
    return '高于或等于 ' + since + ' 以来 ' + m.rank_pct + '% 的交易日';
  }

  function table(data) {
    var periods = data.periods || [];
    var head = '<tr><th>读数</th><th class="r">' + E(data.asof) + '</th><th>在历史上的位置</th>' +
      periods.map(function (p) { return '<th class="r">' + E(p.label) + '</th>'; }).join('') + '</tr>';
    var body = (data.metrics || []).map(function (m) {
      return '<tr><td>' + E(m.label) + '</td><td class="r"><strong>' + E(value(m.now, m)) + '</strong></td><td>' + E(rank(m, data.since)) + '</td>' +
        periods.map(function (p) { return '<td class="r">' + E(range((m.refs || {})[p.key], m)) + '</td>'; }).join('') + '</tr>';
    }).join('');
    return '<div class="table-scroll"><table class="smallcap-table"><thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>';
  }

  function recent(data) {
    var cols = (data.metrics || []).filter(function (m) { return m.key !== 'rel_pct'; });
    var rows = (data.recent || []).map(function (r) {
      return '<tr><td>' + E(r.date) + '</td>' + cols.map(function (m) { return '<td class="r">' + E(value(r[m.key], m)) + '</td>'; }).join('') + '</tr>';
    }).join('');
    if (!rows) return '';
    return '<details class="smallcap-recent"><summary>最近 ' + (data.recent || []).length + ' 个交易日逐日读数</summary><div class="table-scroll"><table><thead><tr><th>日期</th>' +
      cols.map(function (m) { return '<th class="r">' + E(m.short || m.label) + '</th>'; }).join('') + '</tr></thead><tbody>' + rows + '</tbody></table></div></details>';
  }

  /* 两融平均担保比例：另一个来源、晚一天公布，日期单独标；只作背景读数。 */
  function margin(m) {
    if (!m || !num(m.ratio) || !m.asof) return '<h3>两融平均担保比例</h3><p class="note">担保比例数据未取到。</p>';
    var pct = function (v) { return num(v) ? v.toFixed(1) + '%' : '—'; };
    var yi = function (v) { return num(v) ? Math.round(v).toLocaleString('en-US') + ' 亿元' : '—'; };
    var below = (m.below || []).map(function (b) { return '低于 ' + E(b.level) + '% 的交易日占 ' + E(pct(b.pct)); }).join('，');
    var rows = (m.recent || []).map(function (r) {
      return '<tr><td>' + E(r.date) + '</td><td class="r">' + E(pct(r.ratio)) + '</td><td class="r">' + E(yi(r.balance_yi)) + '</td></tr>';
    }).join('');
    return '<h3>两融平均担保比例</h3>' +
      '<p class="note">' + E(m.note) + '</p>' +
      '<div class="table-scroll"><table class="margin-table"><thead><tr><th>读数</th><th class="r">' + E(m.asof) + '</th><th>在历史上的位置（' + E(m.since) + ' 以来 ' + E(m.n) + ' 个交易日）</th></tr></thead><tbody>' +
      '<tr><td>平均维持担保比例</td><td class="r"><strong>' + E(pct(m.ratio)) + '</strong></td><td>' +
      (num(m.rank_pct) ? '高于或等于 ' + E(m.rank_pct) + '% 的交易日；' : '') + '中位数 ' + E(pct(m.median)) +
      (m.low ? '，最低 ' + E(pct(m.low.ratio)) + '（' + E(m.low.date) + '）' : '') + (below ? '；' + below : '') + '</td></tr>' +
      '<tr><td>两融余额</td><td class="r">' + E(yi(m.balance_yi)) + '</td><td>—</td></tr></tbody></table></div>' +
      '<p class="note">来源：' + E(m.source) + '，截至 ' + E(m.asof) + '。没有回测。</p>' +
      (rows ? '<details class="smallcap-recent"><summary>最近 ' + (m.recent || []).length + ' 个交易日担保比例</summary><div class="table-scroll"><table><thead><tr><th>日期</th><th class="r">担保比例</th><th class="r">两融余额</th></tr></thead><tbody>' + rows + '</tbody></table></div></details>' : '');
  }

  function html(data) {
    if (!data || data.schema !== 'smallcap_liquidity_v1' || !Array.isArray(data.metrics)) return '<p class="fail">小盘股流动性数据未加载。</p>';
    var errors = (data.errors || []).length ? '<p class="note">当日有读数没有取到：' + E(data.errors.join('；')) + '</p>' : '';
    return '<p class="note">' + E(data.note) + '</p>' + errors + table(data) +
      '<p class="note">三段对照期各列是该段内的最低值至最高值。隐含波动率由中金所中证1000 股指期权的结算价反推；贴水是期货比现货低的幅度，按年折算；跌停和跌超 7% 只数只算沪深 A 股。</p>' +
      recent(data) + ('margin' in data ? margin(data.margin) : '');
  }

  return { value: value, range: range, rank: rank, margin: margin, html: html };
});
