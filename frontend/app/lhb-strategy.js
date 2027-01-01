/* 龙虎榜席位策略看板：按 2024–2026 三年实证将当日龙虎榜分为纯买锁仓精选（含彩田路系双马甲合体高亮）、绿灯持仓、橙灯谨慎（安贞门/做T/彩田清仓）、红灯避雷（拉萨散户）四档。 */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const wan = v => {
    if (!finite(v)) return '—';
    const sign = v > 0 ? '+' : v < 0 ? '−' : '';
    const a = Math.abs(v);
    return a >= 1e8 ? sign + (a / 1e8).toFixed(2) + '亿' : sign + Math.round(a / 1e4) + '万';
  };
  const pct = v => finite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(2) + '%' : '—';

  function renderItem(it, tone) {
    const isCombo = Boolean(it.caitian_combo);
    const isCaitianPick = Boolean(it.caitian_pick || isCombo);
    const isExit = Boolean(it.caitian_exit);
    const itemCls = 'lhb-strat-item' + (isCaitianPick ? ' is-caitian-combo' : '') + (isExit ? ' is-caitian-exit' : '');
    const badgeTone = isCaitianPick ? 'caitian' : tone;
    const hasDistinctName = Boolean(it.name && String(it.name).trim() && String(it.name).trim() !== String(it.code));
    const stockLabel = hasDistinctName
      ? esc(it.name) + ' <small>' + esc(it.code) + '</small>'
      : esc(it.code);
    const extraChips = [];
    if (Array.isArray(it.caitian_seats)) {
      it.caitian_seats.forEach(s => extraChips.push(s));
    }
    if (it.caitian_sweet_spot) extraChips.push('★<15元黄金甜点');
    else if (isCaitianPick && finite(it.close) && it.close < 25) extraChips.push('<25元主板(' + it.close.toFixed(2) + ')');
    if (it.caitian_mode === 'caitian_m2') extraChips.push('M2涨停主升 · 竞价[-2%,+6.5%]');
    else if (it.caitian_mode === 'caitian_m13') extraChips.push('M1/M3非板吸筹 · 竞价[-6%,+3.5%]');
    if (it.eb_positive) extraChips.push('EB动态正期望');
    if (finite(it.r20_pct)) extraChips.push('20日' + pct(it.r20_pct));
    const chips = extraChips.length
      ? '<div class="lhb-strat-chips">' + extraChips.map(s => '<span class="lhb-strat-chip">' + esc(s) + '</span>').join('') + '</div>'
      : '';
    const searchText = [it.code, it.name, it.tag, it.reason].filter(Boolean).join(' ').toLowerCase();
    return '<li class="' + itemCls + '" data-lhb-q="' + esc(searchText) + '">' +
      '<div class="lhb-strat-row">' +
      '<a class="lhb-strat-stock" href="stock.html?code=' + encodeURIComponent(it.code) + '">' + stockLabel + '</a>' +
      '<span class="lhb-strat-badge ' + esc(badgeTone) + '">' + esc(it.tag || '') + '</span>' +
      '<span class="lhb-strat-net ' + (it.net >= 0 ? 'up' : 'dn') + '">净 ' + esc(wan(it.net)) + '</span>' +
      '</div>' +
      chips +
      '<p class="lhb-strat-why">' + esc(it.reason || '') + '</p>' +
      (it.action_hint ? '<p class="lhb-strat-hint">' + esc(it.action_hint) + '</p>' : '') +
      '</li>';
  }

  function renderList(items, tone, emptyText, limit) {
    if (!Array.isArray(items) || !items.length) {
      return '<p class="lhb-strat-empty">' + esc(emptyText) + '</p>';
    }
    if (!limit || items.length <= limit) {
      return '<ul class="lhb-strat-list">' + items.map(it => renderItem(it, tone)).join('') + '</ul>';
    }
    const head = items.slice(0, limit).map(it => renderItem(it, tone)).join('');
    const rest = items.slice(limit).map(it => renderItem(it, tone)).join('');
    return '<ul class="lhb-strat-list">' + head + '</ul>' +
      '<details class="lhb-strat-more"><summary>展开其余 ' + esc(items.length - limit) + ' 只…</summary>' +
      '<ul class="lhb-strat-list">' + rest + '</ul></details>';
  }

  function renderBacktest(bt) {
    if (!bt) return '';
    const holdRows = (bt.hold_rows || []).map(r =>
      '<tr><td>' + esc(r.tier) + '</td><td>' + esc(r.rule) + '</td><td class="r">' + esc(r.n) + '</td><td class="r">' + esc(pct(r.t1_gap_pct)) + '</td><td class="r">' + esc(finite(r.t1_crash_pct) ? r.t1_crash_pct.toFixed(1) + '%' : '—') + '</td><td>' + esc(r.verdict) + '</td></tr>'
    ).join('');
    const buyRows = (bt.buy_rows || []).map(r =>
      '<tr><td>' + esc(r.label) + '</td><td class="r">' + esc(r.n) + '</td><td class="r">' + esc(pct(r.x2_net_pct)) + '</td><td class="r">' + esc(finite(r.wr_pct) ? r.wr_pct.toFixed(1) + '%' : '—') + '</td><td class="r">' + esc(finite(r.pf) ? r.pf.toFixed(2) : '—') + '</td><td class="r">' + esc(pct(r.oos26_pct)) + '</td><td>' + esc(r.note) + '</td></tr>'
    ).join('');
    return '<details class="lhb-strat-bt"><summary>查看 2024–2026 三年全市场实证依据（' + esc(bt.window || '') + '）</summary>' +
      '<p class="lhb-strat-note">' + esc(bt.cost_note || '') + '</p>' +
      '<div class="table-scroll"><table class="lhb-strat-tbl"><thead><tr><th>持仓风控档</th><th>规则</th><th class="r">样本</th><th class="r">T+1均开</th><th class="r">大面(&lt;-5%)</th><th>实证结论</th></tr></thead><tbody>' + holdRows + '</tbody></table></div>' +
      '<div class="table-scroll"><table class="lhb-strat-tbl"><thead><tr><th>空仓纯买线</th><th class="r">可买次</th><th class="r">X2扣费净</th><th class="r">胜率</th><th class="r">PF</th><th class="r">2026样本外</th><th>边界说明</th></tr></thead><tbody>' + buyRows + '</tbody></table></div>' +
      '</details>';
  }

  function render(st) {
    if (!st || st.schema !== 'lhb_strategy.v1') return '';
    const c = st.counts || {};
    const comboPill = (c.caitian_combo || 0) > 0
      ? '<span class="lhb-strat-badge caitian">★ 彩田系合体 ' + esc(c.caitian_combo) + '</span>'
      : '';
    const ebPill = (c.eb_positive || 0) > 0
      ? '<span class="lhb-strat-badge green">EB正期望 ' + esc(c.eb_positive) + '</span>'
      : '';
    const exitPill = (c.caitian_exit || 0) > 0
      ? '<span class="lhb-strat-badge orange">彩田清仓预警 ' + esc(c.caitian_exit) + '</span>'
      : '';
    return '<section class="lhb-strat-wrap" aria-label="龙虎榜席位选股与避雷策略">' +
      '<header class="lhb-strat-head">' +
      '<h3>龙虎榜席位选股与持仓避雷 <span class="lhb-strat-badge warn">前瞻观察·非买卖建议</span></h3>' +
      '<div class="lhb-strat-pills">' +
      comboPill +
      ebPill +
      '<span class="lhb-strat-badge pick">纯买精选 ' + esc(c.picks ?? 0) + '</span>' +
      '<span class="lhb-strat-badge green">绿灯锁仓 ' + esc(c.hold_green ?? 0) + '</span>' +
      exitPill +
      '<span class="lhb-strat-badge orange">橙灯谨慎 ' + esc(c.caution_orange ?? 0) + '</span>' +
      '<span class="lhb-strat-badge red">红灯避雷 ' + esc(c.escape_red ?? 0) + '</span>' +
      '</div></header>' +
      '<div class="lhb-auction-host" data-lhb-auction-host></div>' +
      '<div class="lhb-strat-search"><input type="search" data-lhb-filter placeholder="快查代码 / 股票名 / 席位（如 002467、彩田、安贞门、拉萨）…" aria-label="筛选龙虎榜策略标的"></div>' +
      '<div class="lhb-strat-grid">' +
      '<article class="lhb-strat-card pick"><h4>纯买锁仓精选（彩田路系4马甲+同盟 / 动态EB / 游资×机构共振 · 剔除20日涨&gt;40%透支）</h4>' + renderList(st.picks, 'pick', '今日无同时满足“纯买锁仓 + 零散户 + 零砸盘 + 零做T + 20日涨幅≤40%”的精选标的') + '</article>' +
      '<article class="lhb-strat-card green"><h4>持仓绿灯锁仓（买五零散户/零砸盘/零做T，净买≥3000万）</h4>' + renderList(st.hold_green, 'green', '今日无符合绿灯锁仓结构的龙虎榜标的', 6) + '</article>' +
      '<article class="lhb-strat-card orange"><h4>橙灯谨慎 · 安贞门 / 上塘路 / 强兑现做T / 彩田双席清仓</h4>' + renderList(st.caution_orange, 'orange', '今日未触发安贞门/上塘路/双向做T或彩田双席清仓警报', 6) + '</article>' +
      '<article class="lhb-strat-card red"><h4>红灯避雷 · 拉萨 / 昌都 / 山南 / 浙互散户大本营接盘</h4>' + renderList(st.escape_red, 'red', '今日未触发散户大本营买五≥2家红灯警报', 6) + '</article>' +
      '</div>' +
      renderBacktest(st.backtest) +
      (st.note ? '<p class="lhb-strat-note">' + esc(st.note) + '</p>' : '') +
      '</section>';
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('input', e => {
      const inp = e.target;
      if (!inp || !inp.matches || !inp.matches('[data-lhb-filter]')) return;
      const wrap = inp.closest('.lhb-strat-wrap');
      if (!wrap) return;
      const q = inp.value.trim().toLowerCase();
      wrap.querySelectorAll('.lhb-strat-more').forEach(d => {
        if (q) d.open = true;
      });
      wrap.querySelectorAll('[data-lhb-q]').forEach(li => {
        const hay = li.getAttribute('data-lhb-q') || '';
        li.hidden = Boolean(q && !hay.includes(q));
      });
    });
  }

  const api = { render };
  if (typeof module !== 'undefined') module.exports = api;
  if (typeof window !== 'undefined') G.LhbStrategyPanel = api;
})(typeof window !== 'undefined' ? window : globalThis);
