/* 事件预测：三个时点各自冻结的名单和事后回填的结果。数字都来自生产者，页面不重算、不重排。 */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const pct = v => finite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(2) + '%' : '缺';
  const tone = v => finite(v) && v !== 0 ? (v > 0 ? 'dr-red' : 'dr-green') : '';
  const tag = (text, t) => '<span class="dr-tag" data-tone="' + (t || 'plain') + '">' + esc(text) + '</span>';
  const share = (hit, n) => n ? esc(hit) + ' / ' + esc(n) + '（' + (hit / n * 100).toFixed(1) + '%）' : '还没有';
  const KEYS = ['pre', 'noon', 'close'];

  function valid(d) {
    const group = g => g === null || (!!g && typeof g.date === 'string' && ['picks', 'watch', 'out'].every(k => Array.isArray(g[k])));
    return !!d && d.schema === 2 && !!d.current && KEYS.every(k => group(d.current[k] ?? null)) && Array.isArray(d.history) &&
      d.history.every(g => g && group(g)) && !!d.tally && !!d.backtest && Array.isArray(d.backtest.rows) && Array.isArray(d.problems);
  }
  /* 结果只有三种来源：已回填、还没到回填时间、回填时没取到；后两种都显示为待回填，不写成 0。 */
  function auctionBadge(s) {
    if (!finite(s.auction_pct) && !s.auction_gate) return '';
    const g = s.auction_gate || '';
    const toneKey = g === '竞价通过' ? 'hot' : (g === '一字买不到' || g === '高开过热' ? 'warn' : 'plain');
    const txt = (g || '竞价') + (finite(s.auction_pct) ? ' ' + pct(s.auction_pct) : '');
    return tag(txt, toneKey) + ' ';
  }
  function outcome(s, g) {
    const au = g.session === 'noon' ? '' : auctionBadge(s);
    const am = g.session !== 'pre' ? '' : s.am_limited === true ? tag('午间收盘封板', 'hot') : s.am_touched === true ? tag('上午触板', 'warn') : s.am_limited === false ? tag('上午未涨停') : '';
    if (s.limited === null || s.limited === undefined) return au + am + ' ' + tag('收盘待回填');
    const end = s.limited ? tag('收盘涨停', 'hot') : (s.touched === true ? tag('触板未封', 'warn') : '') + ' <b class="' + tone(s.pct) + '">' + pct(s.pct) + '</b>' + (s.miss ? ' <small>' + esc(s.miss) + '</small>' : '');
    return au + am + ' ' + end;
  }
  function news(s) {
    return '<ul class="ef-news">' + s.news.map(n => '<li><time>' + esc(String(n.time).slice(5)) + '</time> <a href="https://www.cls.cn/detail/' + encodeURIComponent(n.id) +
      '" target="_blank" rel="noopener noreferrer">' + esc(n.title) + '</a></li>').join('') + (s.n_news > s.news.length ? '<li><small>共 ' + esc(s.n_news) + ' 条，只列最近 ' + s.news.length + ' 条</small></li>' : '') + '</ul>';
  }
  function polarityBadge(s) {
    if (s.polarity === 'hard_positive') return tag('硬催化 ' + (s.grade || 'B'), 'hot') + ' ';
    if (s.polarity === 'recap') return tag('盘面复述·已降权', 'warn') + ' ';
    return '';
  }
  function row(s, g) {
    const why = '直接点名' + (s.solo ? '（有只点名它一只的消息）' : '') + '；' + esc(g.score_date) + ' 收盘行情打分在首板池第 ' + esc(s.score_rank ?? '—') + ' 名' + (g.score_n ? '（共 ' + esc(g.score_n) + ' 只）' : '');
    return '<tr><td class="r">' + esc(s.order ?? '—') + '</td>' +
      '<td><a href="stock.html?code=' + encodeURIComponent(s.code) + '">' + esc(s.name || s.code) + '</a><br><small>' + esc(s.code) + (s.style ? ' · ' + esc(s.style) : '') + '</small></td>' +
      '<td class="r">' + (finite(s.score) ? (s.score * 100).toFixed(1) : '—') + '</td>' +
      '<td>' + polarityBadge(s) + (s.kinds.length ? s.kinds.map(k => tag(k)).join(' ') : '<small>未归类</small>') + news(s) + '<small>' + why + '</small></td>' +
      (g.session === 'noon' ? '<td class="r">' + (finite(s.ref_pct) ? '<span class="' + tone(s.ref_pct) + '">' + pct(s.ref_pct) + '</span>' : '缺') + '</td>' : '') +
      '<td>' + outcome(s, g) + '</td></tr>';
  }
  function sectorEvents(g) {
    const list = Array.isArray(g.sector_events) ? g.sector_events : [];
    if (!list.length) return '';
    return '<div class="ef-sector-wrap"><h5 class="ef-sector-h">通道 2 · 行业/政策大题材 → 首板先锋映射池 ' + tag('未回测·前瞻观察', 'warn') + '</h5>' +
      list.map(ev => {
        const ax = ev.axes || {};
        const gradeTone = ev.grade === 'S' || ev.grade === 'A' ? 'hot' : 'warn';
        const headlines = (ev.news || []).map(n => '<li><time>' + esc(String(n.time || '').slice(5)) + '</time> ' +
          (n.level ? tag('CLS-' + n.level, 'hot') + ' ' : '') +
          '<a href="https://www.cls.cn/detail/' + encodeURIComponent(n.id) + '" target="_blank" rel="noopener noreferrer">' + esc(n.title) + '</a></li>').join('');
        const rows = (ev.picks || []).map((p, idx) => '<tr><td class="r">' + esc(p.order ?? (idx + 1)) + '</td>' +
          '<td><a href="stock.html?code=' + encodeURIComponent(p.code) + '">' + esc(p.name || p.code) + '</a><br><small>' + esc(p.code) + (p.style ? ' · ' + esc(p.style) : '') + '</small></td>' +
          '<td class="r">' + (finite(p.score) ? (p.score * 100).toFixed(1) : '—') + '</td>' +
          '<td>' + (p.matched_concepts || []).map(c => tag(c)).join(' ') + (p.direct_mention ? ' ' + tag('电报同提', 'hot') : '') +
          '<br><small>PIT历史涨停 ' + esc(p.memory_zt ?? 0) + ' 次' + (p.memory_max_streak ? ' · 最高 ' + esc(p.memory_max_streak) + ' 板' : '') +
          (p.memory_early ? ' · 早盘封板 ' + esc(p.memory_early) + ' 次' : '') + '</small></td>' +
          '<td>' + outcome(p, g) + '</td></tr>').join('');
        return '<article class="ef-sector-card"><header><strong>' + esc(ev.theme_name) + '</strong> ' +
          tag(ev.grade + ' 级 · 天花板 ' + esc(ev.ceiling_score) + ' 分', gradeTone) +
          ' <small>权威 ' + esc(ax.authority ?? '—') + ' · 容量 ' + esc(ax.scale ?? '—') + ' · 首次 ' + esc(ax.novelty ?? '—') + ' · 共振 ' + esc(ax.resonance ?? '—') +
          '（映射首板池共 ' + esc(ev.pool_total ?? 0) + ' 只）</small></header>' +
          (headlines ? '<ul class="ef-news">' + headlines + '</ul>' : '') +
          '<p class="dr-line"><small>' + esc(ev.auction_rule || '') + '</small></p>' +
          '<div class="dr-scroll"><table class="ef-table"><thead><tr><th class="r">序</th><th>首板先锋候选</th><th class="r">首板分</th><th>匹配概念与历史记忆</th><th>结果（' + esc(g.date.slice(5)) + '）</th></tr></thead><tbody>' + rows + '</tbody></table></div></article>';
      }).join('') + '</div>';
  }
  function table(rows, g) {
    return '<div class="dr-scroll"><table class="ef-table"><thead><tr><th class="r">序</th><th>股票</th><th class="r">行情分</th><th>消息和理由</th>' +
      (g.session === 'noon' ? '<th class="r">冻结时涨跌</th>' : '') + '<th>结果（' + esc(g.date.slice(5)) + '）</th></tr></thead><tbody>' + rows.map(s => row(s, g)).join('') + '</tbody></table></div>';
  }
  function excluded(g) {
    if (!g.out.length) return '';
    return '<details class="ef-more"><summary>被点名但不能选的 ' + g.out.length + ' 只</summary><ul class="ef-out">' + g.out.map(s =>
      '<li><a href="stock.html?code=' + encodeURIComponent(s.code) + '">' + esc(s.name || s.code) + '</a> <small>' + esc(s.out_reason || '') + '</small></li>').join('') + '</ul></details>';
  }
  function auctionFocus(g) {
    if (g.session === 'noon') return '';
    const pool = [...(g.picks || []), ...(g.watch || [])].filter(s => s && s.auction_gate === '竞价通过');
    const secPool = (g.sector_events || []).flatMap(ev => (ev.picks || []).filter(p => p && p.auction_gate === '竞价通过').map(p => ({ ...p, theme_name: ev.theme_name })));
    const seen = new Set();
    const list = [];
    for (const s of [...pool, ...secPool]) {
      if (seen.has(s.code)) continue;
      seen.add(s.code);
      list.push(s);
    }
    if (!list.length) return '';
    const chips = list.slice(0, 8).map(s => '<a href="stock.html?code=' + encodeURIComponent(s.code) + '">' + esc(s.name || s.code) + '</a> ' +
      tag(pct(s.auction_pct), 'hot') + (s.theme_name ? ' <small>' + esc(s.theme_name) + '</small>' : '')).join(' · ');
    return '<p class="dr-line"><b>09:25 竞价门控通过（+1.5%~+7.5%，含观察池与题材先锋）</b>：' + chips + '</p>';
  }
  function group(g, past) {
    const hits = g.picks.filter(s => s.limited === true).length;
    const negTag = finite(g.neg_blocked) && g.neg_blocked > 0 ? tag('已拦利空 ' + g.neg_blocked + ' 只', 'warn') : '';
    const state = !g.picks.length ? tag('没有可选的股票') : g.done ? tag('已回填：' + hits + ' / ' + g.picks.length + ' 只涨停', hits ? 'hot' : 'plain') : tag('已冻结，待回填', 'warn');
    const head = '<header><h4>' + esc(g.label) + '名单 → 预测 ' + esc(g.date) + (g.session === 'noon' ? ' 下午' : '') + '</h4>' + state + negTag + (g.tested ? '' : tag('没有回测', 'warn')) + '</header>' +
      '<p class="dr-line">消息窗口 ' + esc(g.window[0]) + ' 至 ' + esc(g.window[1]) + '；' + esc(String(g.frozen_at).slice(0, 16).replace('T', ' ')) + ' 冻结；行情打分用 ' + esc(g.score_date) + ' 收盘。</p>' +
      auctionFocus(g);
    const body = (g.picks.length ? table(g.picks, g) : '<p class="dr-empty">窗口内被点名的股票都不在可选范围。</p>') +
      sectorEvents(g) +
      (g.watch.length ? '<details class="ef-more"><summary>名单以外、被点名且有分数的 ' + g.watch.length + ' 只（只观察，计入“全部点名”的统计）</summary>' + table(g.watch, g) + '</details>' : '') + excluded(g);
    return past ? '<details class="ev-day"><summary>' + esc(g.date) + ' ' + esc(g.label) + '名单：' + (g.done ? hits + ' / ' + g.picks.length + ' 只涨停' : '待回填') + '</summary>' + head + body + '</details>'
      : '<article class="ef-group">' + head + body + '</article>';
  }
  function tally(d) {
    const rows = d.sessions.map(s => {
      const t = d.tally[s.key] || {};
      const p = t.picks || {}, n = t.named || {}, am = t.am || {}, au = t.auction_pass || {};
      return '<tr><td>' + esc(s.label) + ' → ' + esc(s.target) + '</td><td class="r">' + esc(t.days ?? 0) + '</td><td class="r">' + share(p.hit || 0, p.n || 0) + '</td><td class="r">' + esc(p.touched ?? 0) + '</td>' +
        '<td class="r">' + (s.key === 'noon' ? '—' : share(au.hit || 0, au.n || 0)) + '</td>' +
        '<td class="r">' + (s.key === 'pre' ? share(am.hit || 0, am.n || 0) : '—') + '</td><td class="r">' + share(n.hit || 0, n.n || 0) + '</td></tr>';
    }).join('');
    const kinds = d.sessions.flatMap(s => ((d.tally[s.key] || {}).kinds || []).map(k => '<tr><td>' + esc(s.label) + '</td><td>' + esc(k.kind) + '</td><td class="r">' + share(k.hit, k.n) + '</td></tr>')).join('');
    const secRows = d.sector_tally ? d.sessions.map(s => {
      const st = d.sector_tally[s.key] || {}, p = st.picks || {};
      return st.themes ? '<tr><td>' + esc(s.label) + '</td><td class="r">' + esc(st.themes) + '</td><td class="r">' + share(p.hit || 0, p.n || 0) + '</td><td class="r">' + esc(p.touched ?? 0) + '</td></tr>' : '';
    }).join('') : '';
    return '<h4 class="ev-sub">留存至今（冻结后回填，样本少时不能下结论）</h4><div class="dr-scroll"><table class="ef-table"><thead><tr><th>时点</th><th class="r">已回填天数</th><th class="r">名单收盘涨停</th><th class="r">触板未封</th><th class="r">09:25竞价通过涨停</th><th class="r">午间收盘封板</th><th class="r">全部点名收盘涨停</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      (secRows ? '<details class="ef-more"><summary>通道 2 行业/政策首板映射前瞻统计</summary><div class="dr-scroll"><table class="ef-table"><thead><tr><th>时点</th><th class="r">触发题材次</th><th class="r">映射先锋收盘涨停</th><th class="r">触板未封</th></tr></thead><tbody>' + secRows + '</tbody></table></div></details>' : '') +
      (kinds ? '<details class="ef-more"><summary>按消息类别（全部有分数的点名股票，一只股票可属于多类）</summary><div class="dr-scroll"><table class="ef-table"><thead><tr><th>时点</th><th>类别</th><th class="r">收盘涨停</th></tr></thead><tbody>' + kinds + '</tbody></table></div></details>' : '');
  }
  function backtest(b) {
    const cell = v => finite(v) ? v.toFixed(1) + '%' : '—';
    return '<h4 class="ev-sub">历史回放（' + esc(b.range) + '）</h4><p class="dr-line">' + esc(b.note) + '</p><div class="dr-scroll"><table class="ef-table"><thead><tr><th>每天 5 只，下一交易日收盘涨停比例</th><th class="r">盘前消息</th><th class="r">收盘后消息</th><th class="r">午间消息</th></tr></thead><tbody>' +
      b.rows.map(r => '<tr><td>' + esc(r.label) + '</td><td class="r">' + cell(r.pre) + '</td><td class="r">' + cell(r.close) + '</td><td class="r">没有回测</td></tr>').join('') + '</tbody></table></div>';
  }
  function render(d) {
    const now = d.sessions.map(s => d.current[s.key] ? group(d.current[s.key], false)
      : '<article class="ef-group"><header><h4>' + esc(s.label) + '名单 → 预测' + esc(s.target) + '</h4>' + tag('还没有记录') + '</header></article>').join('');
    return '<div class="dr-sec"><h3>事件预测：消息点名的股票会不会涨停 <small>' + esc(String(d.generated_at).slice(0, 16).replace('T', ' ')) + ' 更新</small></h3>' +
      '<p class="dr-warning" role="note">' + esc(d.note) + '</p>' +
      (d.problems.length ? '<p class="dr-warning" role="status">' + d.problems.map(esc).join('；') + '</p>' : '') +
      now + tally(d) + backtest(d.backtest) +
      (d.history.length ? '<h4 class="ev-sub">此前的名单</h4>' + d.history.map(g => group(g, true)).join('') : '') +
      '<p class="dr-src">来源：' + esc(d.source) + '</p></div>';
  }
  function unavailable(reason) {
    return '<p class="dr-warning" role="status">' + (reason === 'unpublished' ? '事件预测尚未发布。每个交易日盘前、午间和收盘后各冻结一次名单。' : '事件预测暂时读取不到，请稍后重新读取。') +
      '</p><p><button type="button" data-reload>重新读取</button></p>';
  }
  function mount(root, api) {
    async function load() {
      root.innerHTML = '<p role="status">正在读取事件预测…</p>';
      let res;
      try { res = await api.fetchResult('market/event_forecast_latest.json'); } catch (_) { res = null; }
      root.innerHTML = valid(res?.data) ? render(res.data) : unavailable(res?.reason);
    }
    root.addEventListener('click', e => { if (e.target.closest('[data-reload]')) load(); });
    load();
  }
  if (typeof module !== 'undefined') module.exports = { valid, render, unavailable };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('event-forecast');
    if (host && G.LPPL) mount(host, G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
