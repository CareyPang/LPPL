/* 首页“市场状态”一行：只把已发布的宽度与估值读数排成四格，不做判断。 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.HomeMarket = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const num = (v) => typeof v === 'number' && Number.isFinite(v);
  const pct = (v, k) => (num(v) ? (v * 100).toFixed(k == null ? 0 : k) + '%' : '—');
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /** 从 breadth_latest 与 bottom_signal_latest 取读数；缺哪项就留空，不补值。 */
  function cells(breadth, bottom) {
    const L = (breadth && breadth.latest) || {};
    const S = (breadth && breadth.state) || {};
    const sameDay = S.latest && S.latest.date === L.date;
    const label = sameDay && S.labels ? S.labels[S.latest.state] || '' : '';
    const C = (bottom && bottom.current) || {};
    return {
      breadthDate: L.date || '',
      valuationDate: C.date || (bottom && bottom.asof) || '',
      state: label,
      items: [
        { k: '上涨股票占比', v: pct(L.red, 1), sub: num(L.lu) && num(L.ld) ? '涨停 ' + L.lu + ' · 跌停 ' + L.ld : '' },
        { k: '站上 20 日均线占比', v: pct(L.P20, 1), sub: num(L.P60) ? '60 日 ' + pct(L.P60, 1) : '' },
        { k: '破净股占比分位', v: pct(C.pbn_pct), sub: num(C.pbn_ratio) ? '当前占比 ' + pct(C.pbn_ratio, 1) : '' },
        { k: '股债利差分位', v: pct(C.erp_pct), sub: num(C.erp) ? '当前利差 ' + pct(C.erp, 2) : '' },
      ],
    };
  }

  function html(breadth, bottom) {
    const c = cells(breadth, bottom);
    if (c.items.every((x) => x.v === '—')) return '<p class="hm-empty">市场状态数据暂未读取到。</p>';
    const dates = [c.breadthDate && '宽度截至 ' + c.breadthDate, c.valuationDate && '估值截至 ' + c.valuationDate].filter(Boolean).join(' · ');
    return '<p class="hm-d">' + (c.state ? '当日宽度状态：' + esc(c.state) + '。' : '') + esc(dates) + '</p>' +
      '<dl class="hm-mk">' + c.items.map((x) => '<div><dt>' + esc(x.k) + '</dt><dd>' + esc(x.v) + '</dd>' + (x.sub ? '<small>' + esc(x.sub) + '</small>' : '') + '</div>').join('') + '</dl>';
  }

  return { cells, html };
});
