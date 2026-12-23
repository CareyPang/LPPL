/* 事件驱动记录：财联社点名的消息和相关股票当时有没有涨停。数字都来自生产者，页面不重算。 */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const pct = v => finite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(2) + '%' : '缺';
  const tone = v => finite(v) && v !== 0 ? (v > 0 ? 'dr-red' : 'dr-green') : '';
  const KIND = { move: '盘中消息', filing: '盘后公告', pending: '收盘后消息' };

  function valid(d) {
    return !!d && d.schema === 1 && typeof d.asof === 'string' && Array.isArray(d.events) && Array.isArray(d.pending) &&
      Array.isArray(d.history) && !!d.tally && [...d.events, ...d.pending].every(e => e && Array.isArray(e.stocks));
  }
  function stock(s, past) {
    const state = s.limited === true ? '<span class="dr-tag" data-tone="hot">涨停' + (s.seal_time ? ' ' + esc(String(s.seal_time).slice(0, 5)) + ' 封板' : '') + '</span>'
      : s.touched === true ? '<span class="dr-tag" data-tone="warn">触板未封</span>' : '';
    const next = !past ? '' : s.next_limited === true ? ' <span class="dr-tag" data-tone="hot">次日涨停</span>'
      : s.next_limited === false ? ' <span class="dr-tag" data-tone="plain">次日 ' + pct(s.next_pct) + '</span>'
      : ' <span class="dr-tag" data-tone="plain">次日待回填</span>';
    return '<li><a href="stock.html?code=' + encodeURIComponent(s.code) + '">' + esc(s.name || s.code) + '</a> ' +
      (s.pct === null || s.pct === undefined ? '<small>无成交或未取到</small>' : '<b class="' + tone(s.pct) + '">' + pct(s.pct) + '</b>') + ' ' + state + next + '</li>';
  }
  function event(e, past) {
    const sealed = e.stocks.filter(s => s.limited === true).length;
    return '<article class="ev-item"><header><time>' + esc(String(e.time).slice(5)) + '</time><span class="dr-tag" data-tone="plain">' + esc(KIND[e.kind] || e.kind) + '</span>' +
      (e.kind === 'pending' ? '' : '<span class="ev-count">点名 ' + e.stocks.length + ' 只，涨停 ' + sealed + ' 只</span>') + '</header>' +
      '<h4>' + esc(e.title) + '</h4>' + (e.catalyst ? '<p>' + esc(e.catalyst) + '</p>' : '') +
      '<ul class="ev-stocks">' + e.stocks.map(s => stock(s, past)).join('') + '</ul></article>';
  }
  const list = (rows, empty, past) => rows.length ? rows.map(e => event(e, past)).join('') : '<p class="dr-empty">' + empty + '</p>';
  function tally(t) {
    if (!t.stocks) return '留存从今天开始，还没有可统计的记录。';
    return '留存 ' + esc(t.days) + ' 个交易日：收盘时点名股票 ' + esc(t.stocks) + ' 只，其中涨停 ' + esc(t.limited) + ' 只；已回填次日的 ' +
      esc(t.next_done) + ' 只里，次日涨停 ' + esc(t.next_limited) + ' 只。';
  }
  function render(d) {
    const past = d.history.map(h => '<details class="ev-day"><summary>' + esc(h.date) + '（' + (h.session === 'close' ? '收盘' : '午间') + '记录，' + h.events.length + ' 条）</summary>' +
      list(h.events, '当天没有记录。', true) + '</details>').join('');
    return '<div class="dr-sec"><h3>事件驱动：消息与涨停 <small>' + esc(d.asof) + ' ' + esc(d.session_label) + '记录 · ' + esc(String(d.generated_at).slice(11, 16)) + ' 采集</small></h3>' +
      '<p class="dr-warning" role="note">' + esc(d.note) + '</p>' +
      '<p class="dr-line">' + tally(d.tally) + '</p>' +
      list(d.events, '到采集时为止，财联社电报里没有点名股票的消息。') +
      (d.session === 'close' ? '<h4 class="ev-sub">收盘后的消息（明天待验证）</h4>' + list(d.pending, '收盘后到采集时还没有符合条件的消息。') : '') +
      (past ? '<h4 class="ev-sub">此前的记录</h4>' + past : '') +
      '<p class="dr-src">来源：' + esc(d.source) + '</p></div>';
  }
  function unavailable(reason) {
    return '<p class="dr-warning" role="status">' + (reason === 'unpublished' ? '事件驱动记录尚未发布。每个交易日午间和收盘后各生成一次。' : '事件驱动记录暂时读取不到，请稍后重新读取。') +
      '</p><p><button type="button" data-reload>重新读取</button></p>';
  }
  function mount(root, api) {
    async function load() {
      root.innerHTML = '<p role="status">正在读取事件驱动记录…</p>';
      let res;
      try { res = await api.fetchResult('market/event_review_latest.json'); } catch (_) { res = null; }
      root.innerHTML = valid(res?.data) ? render(res.data) : unavailable(res?.reason);
    }
    root.addEventListener('click', e => { if (e.target.closest('[data-reload]')) load(); });
    load();
  }
  if (typeof module !== 'undefined') module.exports = { valid, render, unavailable };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('event-review');
    if (host && G.LPPL) mount(host, G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
