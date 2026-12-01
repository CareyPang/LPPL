/* 指数页“ETF 期权持仓”：只读已发布的 nt_etf.options，列对应 ETF 期权的持仓分布和隐含波动率，不产生结论。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.IndexOptions = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var price = function (v) { return num(v) ? v.toFixed(3) : '—'; };
  var lots = function (v) { return num(v) ? (v >= 1e4 ? (v / 1e4).toFixed(1) + ' 万张' : Math.round(v) + ' 张') : '—'; };
  var dist = function (strike, spot) {
    if (!num(strike) || !num(spot) || !spot) return '';
    var d = (strike / spot - 1) * 100;
    return (d > 0 ? '+' : '') + d.toFixed(1) + '%';
  };

  /* asof：页面正在看的日期；给了就只返回不晚于它的读数 */
  function find(options, sym, asof) {
    var list = (options && options.underlyings) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].index === sym) return asof && !(list[i].asof <= asof) ? null : list[i];
    }
    return null;
  }

  function wallText(walls, spot) {
    if (!walls || !walls.length) return '—';
    return walls.map(function (w) { return price(w.strike) + '（' + dist(w.strike, spot) + '，' + lots(w.oi) + '）'; }).join('<br>');
  }

  function bars(expiry, spot) {
    var rows = expiry.strikes || [], max = 0;
    rows.forEach(function (r) { max = Math.max(max, r[1], r[2]); });
    if (!rows.length || !max) return '';
    var near = rows.reduce(function (a, r) { return Math.abs(r[0] - spot) < Math.abs(a - spot) ? r[0] : a; }, rows[0][0]);
    return '<div class="opt-bars" role="img" aria-label="各行权价认购与认沽持仓">' +
      '<div class="opt-row opt-head"><span>认沽</span><span>行权价</span><span>认购</span></div>' +
      rows.slice().reverse().map(function (r) {
        return '<div class="opt-row' + (r[0] === near ? ' opt-near' : '') + '">' +
          '<span class="opt-put"><i style="width:' + (r[2] / max * 100).toFixed(1) + '%"></i></span>' +
          '<span class="opt-k">' + price(r[0]) + '</span>' +
          '<span class="opt-call"><i style="width:' + (r[1] / max * 100).toFixed(1) + '%"></i></span></div>';
      }).join('') + '</div>';
  }

  /* u：一个标的；which：到期月份序号；band：行权价离现价的取值范围（小数） */
  function html(u, which, band) {
    if (!u || !u.expiries || !u.expiries.length) return '';
    var i = Math.min(Math.max(which || 0, 0), u.expiries.length - 1), e = u.expiries[i];
    var tabs = u.expiries.length > 1 ? '<div class="opt-tabs" role="tablist" aria-label="到期月份">' + u.expiries.map(function (x, k) {
      return '<button type="button" role="tab" data-opt-expiry="' + k + '" aria-selected="' + (k === i) + '">' + esc(x.month.slice(5)) + ' 月</button>';
    }).join('') + '</div>' : '';
    var range = num(e.range_pct) ? '±' + (e.range_pct * 100).toFixed(1) + '%' : '—';
    var li = function (k, v) { return '<li><span class="k">' + k + '</span><span class="v">' + v + '</span></li>'; };
    return tabs +
      '<p class="ph-tip">' + esc(u.name) + ' 收盘 ' + price(u.spot) + '，' + esc(e.expire_day) + ' 到期，还有 ' + e.days + ' 天。数据日 ' + esc(u.asof) + '。</p>' +
      '<ul class="kv">' +
      li('认购持仓最多的行权价', wallText(e.call_walls, u.spot)) +
      li('认沽持仓最多的行权价', wallText(e.put_walls, u.spot)) +
      li('认沽 ÷ 认购持仓', num(e.put_call_oi) ? e.put_call_oi.toFixed(2) : '—') +
      li('平值隐含波动率（年化）', num(e.atm_iv) ? (e.atm_iv * 100).toFixed(1) + '%' : '—') +
      li('期权价格对应的到期前涨跌范围', range) +
      '</ul>' + bars(e, u.spot) +
      '<p class="ph-tip">行权价是 ETF 价格，括号里是离现价的距离，指数可按同样的百分比换算。涨跌范围是把隐含波动率按剩余天数折算的一倍标准差，反映期权价格里包含的波动幅度，不含方向。持仓只说明合约集中在哪里，看不到买卖双方是谁。' +
      (num(band) ? '上面的行权价和分布图只取现价上下 ' + Math.round(band * 100) + '% 以内，持仓比按全部合约算。' : '') + '</p>';
  }

  return { find: find, html: html };
});
