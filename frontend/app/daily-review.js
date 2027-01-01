/* 每日复盘和龙头页的涨停候选：题材与资金、类型回测、当天各类型选出的股票、次日涨停打分第一的一只。数字都来自生产者，页面不重算。 */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const MIN_FORWARD = 20;
  const pct = (v, d = 2) => finite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(d) + '%' : '—';
  const share = (v, d = 1) => finite(v) ? (v * 100).toFixed(d) + '%' : '—';
  const tone = v => finite(v) && v !== 0 ? (v > 0 ? 'dr-red' : 'dr-green') : '';
  const yi = v => finite(v) ? (v < 0 ? '−' : '') + (Math.abs(v) >= 1e8 ? (Math.abs(v) / 1e8).toFixed(1) + ' 亿' : (Math.abs(v) / 1e4).toFixed(0) + ' 万') : '缺';
  const link = (code, name) => '<a href="stock.html?code=' + encodeURIComponent(code) + '">' + esc(name || code) + '</a> <small>' + esc(code) + '</small>';
  const SCORED = ['Z1', 'Z2', 'L3', 'L5', 'S5'];
  const CAND = { L5: ['连板候选', '今天已经涨停，明天可能继续涨停', '全部涨停股'], S5: ['首板候选', '今天没有涨停，明天可能涨停', '全部没涨停的股票'] };
  const SORTS = [['daymean', '每个交易日平均'], ['win', '合并胜率'], ['excess', '比当天全市场多']];

  function valid(d) {
    return !!d && d.schema === 'daily_review_v1' && typeof d.asof === 'string' && Array.isArray(d.rules) &&
      d.rules.every(r => r && typeof r.key === 'string' && Array.isArray(r.picks) && Array.isArray(r.recent) && r.forward) &&
      !!d.backtest && Array.isArray(d.backtest.types) && !!d.backtest.limit_model && !!d.regime;
  }
  const tile = (k, v, sub) => '<div class="dr-tile"><span>' + k + '</span><b>' + v + '</b>' + (sub ? '<small>' + sub + '</small>' : '') + '</div>';
  function overview(m, regime) {
    if (!m) return '<p class="dr-miss">当天的盘后数据没有取到，下面只有按日线算出的部分。</p>';
    const diff = finite(m.amount) && finite(m.amount_prev) ? m.amount - m.amount_prev : null;
    return '<div class="dr-tiles">' +
      tile('上涨 / 下跌', esc(m.up ?? '缺') + ' / ' + esc(m.down ?? '缺')) +
      tile('成交额', yi(m.amount), finite(diff) ? '比上一日 ' + (diff >= 0 ? '多 ' : '少 ') + yi(Math.abs(diff)) : '') +
      tile('涨停 / 跌停', esc(m.sealed ?? '缺') + ' / ' + esc(m.limit_down ?? '缺'), '最高 ' + esc(m.max_streak ?? '缺') + ' 板') +
      tile('炸板率', share(m.break_rate, 0), '炸板 ' + esc(m.broken ?? '缺') + ' 只') +
      tile('昨日涨停股今天', finite(m.prev_sealed_mean_pct) ? pct(m.prev_sealed_mean_pct / 100) : '缺', finite(m.prev_sealed_n) ? esc(m.prev_sealed_n) + ' 只的平均' : '') +
      tile('全市场 20 日（等权）', pct(regime.m20, 1), regime.weak ? '已低于 −10%' : '没有低于 −10%') +
      (m.margin ? tile('融资余额', yi(m.margin.balance), esc(m.margin.date) + '，20 日 ' + (finite(m.margin.change_20d) ? (m.margin.change_20d >= 0 ? '增 ' : '减 ') + yi(Math.abs(m.margin.change_20d)) : '缺')) : tile('融资余额', '缺', '交易所数据没有取到')) +
      '</div>';
  }
  function themes(m) {
    if (!m) return '';
    if (!m.themes.length) return '<p class="dr-empty">当天没有两只以上涨停共用的原因标签。</p>';
    const top = Math.max(...m.themes.map(t => t.sealed));
    return '<div class="dr-themes">' + m.themes.map(t => '<article class="dr-theme"><header><b>' + esc(t.tag) + '</b><span>' + esc(t.sealed) + ' 只涨停 · 最高 ' + esc(t.max_streak) + ' 板</span></header>' +
      '<div class="dr-bar" aria-hidden="true"><i style="width:' + Math.round(t.sealed / top * 100) + '%"></i></div>' +
      '<dl><div><dt>涨停股成交额</dt><dd>' + yi(t.amount) + '</dd></div><div><dt>封单合计</dt><dd>' + yi(t.seal_fund) + '</dd></div>' +
      '<div><dt>板数最高</dt><dd>' + link(t.highest.code, t.highest.name) + ' ' + esc(t.highest.streak) + ' 板</dd></div>' +
      '<div><dt>成交额最大</dt><dd>' + link(t.largest.code, t.largest.name) + ' ' + yi(t.largest.amount) + '</dd></div></dl>' +
      '<p>' + t.names.map(esc).join('、') + '</p></article>').join('') + '</div>' +
      '<p class="dr-src">标签是同花顺给的涨停原因，一只股票可以带多个标签，各题材不能相加。</p>';
  }
  function flowList(title, rows) {
    if (!rows.length) return '<section><h5>' + title + '</h5><p class="dr-miss">没有取到。</p></section>';
    const top = Math.max(...rows.map(r => Math.abs(r.net)));
    return '<section><h5>' + title + '</h5>' + rows.map(r => '<div class="dr-flow"><span>' + esc(r.name) + '</span><div class="dr-bar ' + (r.net >= 0 ? 'in' : 'out') + '" aria-hidden="true"><i style="width:' + Math.round(Math.abs(r.net) / top * 100) + '%"></i></div>' +
      '<b class="' + tone(r.net) + '">' + yi(r.net) + '</b><small class="' + tone(r.pct) + '">' + (finite(r.pct) ? pct(r.pct / 100) : '') + '</small></div>').join('') + '</section>';
  }
  function flows(m) {
    if (!m) return '';
    const f = m.flow;
    return '<div class="dr-two">' + flowList('概念：净流入最多', f.concept.in) + flowList('概念：净流出最多', f.concept.out) +
      flowList('行业：净流入最多', f.industry.in) + flowList('行业：净流出最多', f.industry.out) + '</div>' +
      '<p class="dr-src">主力净额是数据源（' + esc(f.provider || '未知') + '）按大单统计的口径，各家数字不同，不代表真实的资金进出。</p>';
  }
  function news(m) {
    if (!m || !m.news.length) return '<p class="dr-miss">当天的快讯没有取到。</p>';
    return '<ul class="dr-news">' + m.news.map(n => '<li><small>' + esc(n.time || '') + ' · ' + esc(n.source || '') + '</small>' +
      (typeof n.url === 'string' && /^https:\/\//.test(n.url) ? '<a href="' + esc(n.url) + '" target="_blank" rel="noopener">' + esc(n.title) + '</a>' : '<span>' + esc(n.title) + '</span>') + '</li>').join('') + '</ul>' +
      '<p class="dr-src">快讯按时间列出，没有判断利好利空，也没有检验过它和之后涨跌的关系。</p>';
  }
  function typesTable(b, sort) {
    const rows = b.types.slice().sort((x, y) => (y[sort] ?? -9) - (x[sort] ?? -9)).map(t => '<tr><td class="dr-wrap">' + esc(t.type) + '</td><td class="r">' + esc(t.n.toLocaleString('en-US')) + '</td>' +
      '<td class="r">' + share(t.win) + '</td><td class="r ' + tone(t.mean) + '">' + pct(t.mean) + '</td><td class="r ' + tone(t.daymean) + '">' + pct(t.daymean) + '</td>' +
      '<td class="r ' + tone(t.excess) + '">' + pct(t.excess) + '</td><td class="r">' + (finite(t.wl) ? t.wl.toFixed(2) : '—') + '</td><td class="r">' + pct(t.p5, 1) + '</td>' +
      t.seg.map(s => '<td class="r ' + tone(s) + '">' + pct(s) + '</td>').join('') + '</tr>').join('');
    const stable = b.combos.stable;
    return '<p class="dr-line">' + esc(b.range[0]) + ' 至 ' + esc(b.range[1]) + '，' + esc(b.sessions) + ' 个交易日。信号日收盘后选出，次日开盘买（开盘涨停放弃），第 ' + esc(b.hold) + ' 个交易日收盘卖，扣 ' + share(b.cost) + ' 成本。' +
      '“每个交易日平均”把一天当一个样本，避免某几天几百只信号撑起胜率。</p>' +
      '<div class="dr-seg" role="group" aria-label="排序">' + SORTS.map(([k, t]) => '<button type="button" data-sort="' + k + '" aria-pressed="' + (k === sort) + '">按' + t + '</button>').join('') + '</div>' +
      '<div class="dr-scroll dr-tall"><table><thead><tr><th>类型</th><th class="r">笔数</th><th class="r">合并胜率</th><th class="r">合并平均</th><th class="r">每个交易日平均</th><th class="r">比当天全市场多</th><th class="r">盈亏比</th><th class="r">最差 5%</th>' +
      b.segments.map(s => '<th class="r">' + esc(s) + '</th>').join('') + '</tr></thead><tbody>' + rows + '</tbody></table></div>' +
      '<p class="dr-line">再按次日开盘位置和持有 2、3、5、10 日拆开，共 ' + esc(b.combos.tested) + ' 个组合；三个时段都为正的有 ' + stable.length + ' 个' +
      (stable.length ? '：' + stable.map(c => esc(c.type) + '（' + esc(c.gap) + '，持有 ' + esc(c.hold) + ' 日）').join('；') : '') + '。</p>';
  }
  function regimeTable(b) {
    const cell = s => s ? '<td class="r ' + tone(s.daymean) + '">' + pct(s.daymean) + '</td><td class="r">' + share(s.daywin) + '</td><td class="r">' + esc(s.days) + '</td>' : '<td class="r">—</td><td class="r">—</td><td class="r">—</td>';
    return '<div class="dr-scroll"><table><thead><tr><th rowspan="2">类型</th><th colspan="3" class="c">全部交易日</th><th colspan="3" class="c">' + esc(b.regime.rule) + '时</th></tr>' +
      '<tr><th class="r">每日平均</th><th class="r">赚钱的交易日</th><th class="r">交易日数</th><th class="r">每日平均</th><th class="r">赚钱的交易日</th><th class="r">交易日数</th></tr></thead><tbody>' +
      b.regime.rows.map(r => '<tr><td class="dr-wrap">' + esc(r.type) + '</td>' + cell(r.all) + cell(r.weak) + '</tr>').join('') + '</tbody></table></div>' +
      '<p class="dr-line">高胜率集中在大跌之后，而那些日子买任何股票胜率都高：它来自时点，不来自类型。</p>';
  }
  function fwd(f) {
    if (!f.picked) return '还没有记录';
    return '自 ' + esc(f.since) + ' 选出 ' + esc(f.picked) + ' 只，已出结果 ' + esc(f.completed) + ' 笔' +
      (f.completed >= MIN_FORWARD ? '，次日开盘买入持有 1 日扣成本后平均 <span class="' + tone(f.mean_net) + '">' + pct(f.mean_net) + '</span>' : '（不足 ' + MIN_FORWARD + ' 笔，暂不显示收益）');
  }
  function todayTable(d) {
    const reg = (d.registered || []).map(r => '<tr><td>' + esc(r.key) + '　' + esc(r.name) + '</td><td class="dr-wrap">' + (r.names.length ? r.names.map(esc).join('、') : '当天没有') + '</td>' +
      '<td><span class="dr-tag" data-tone="warn">检验未通过</span> 扣成本后平均 <span class="' + tone(r.net_mean) + '">' + pct(r.net_mean) + '</span></td></tr>').join('');
    const mine = d.rules.filter(r => r.key === 'E' || r.key === 'F').map(r => '<tr><td>' + esc(r.key) + '　' + esc(r.name) + '</td><td class="dr-wrap">' +
      (r.picks.length ? r.picks.map(p => link(p.code, p.name)).join('、') + (r.picked_total > r.picks.length ? ' 等 ' + esc(r.picked_total) + ' 只' : '') : '当天没有') + '</td>' +
      '<td><span class="dr-tag" data-tone="warn">探索，未登记</span> ' + (r.key === 'F' && !d.regime.weak ? '今天不满足“' + esc(d.regime.rule) + '”' : fwd(r.forward)) + '</td></tr>').join('');
    return (d.registered ? '' : '<p class="dr-miss">当天四种登记风格的选股没有取到。</p>') +
      '<div class="dr-scroll"><table><thead><tr><th>类型</th><th>当天选出</th><th>检验情况</th></tr></thead><tbody>' + reg + mine + '</tbody></table></div>';
  }
  function gauge(p) {
    const v = finite(p) ? Math.max(0, Math.min(1, p)) : 0;
    return '<div class="dr-gauge" role="img" aria-label="模型打分 ' + share(p, 0) + '"><svg viewBox="0 0 120 70"><path d="M10 60 A50 50 0 0 1 110 60" pathLength="100" class="bg"/>' +
      '<path d="M10 60 A50 50 0 0 1 110 60" pathLength="100" stroke-dasharray="' + (v * 100).toFixed(1) + ' 100" class="fg"/></svg><b>' + share(p, 0) + '</b><span>模型打分</span></div>';
  }
  function pickCard(rule, stats, primary) {
    const p = rule.picks[0], t = stats.test, f = rule.forward;
    const head = '<header><span class="dr-tag" data-tone="' + (primary ? 'hot' : 'plain') + '">' + (primary ? '打分第一' : '去掉一字板后的第一') + '</span></header>';
    if (!p) return '<article class="dr-pick">' + head + '<p class="dr-empty">当天没有符合条件的涨停股。</p></article>';
    const judged = f.judged ? '留存以来 ' + esc(f.judged) + ' 次里次日涨停 ' + esc(f.hits) + ' 次' + (f.unbuyable ? '，开盘就封住买不到 ' + esc(f.unbuyable) + ' 次' : '') + '。' : '留存从 ' + esc(f.since || '今天') + ' 开始，还没有到期的结果。';
    return '<article class="dr-pick' + (primary ? ' primary' : '') + '">' + head +
      '<div class="dr-pick-main">' + gauge(p.score) + '<div><h4>' + link(p.code, p.name) + '</h4>' +
      '<p class="dr-line">收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '，' + esc(p.streak) + ' 连板' + (p.oneword ? '，一字板' : '') + '，成交 ' + yi(p.amount) +
      '，同行业涨停 ' + esc(p.industry_sealed) + ' 只' + (finite(p.volume_ratio) ? '，成交额是 20 日均额的 ' + p.volume_ratio.toFixed(1) + ' 倍' : '') + '。</p>' +
      (p.reason ? '<p class="dr-line">涨停原因（同花顺）：' + esc(p.reason) + '</p>' : '') + '</div></div>' +
      '<dl class="dr-kv"><div><dt>历史上这样选出的一只，次日涨停</dt><dd>' + share(t.hit) + '<small>（全部涨停股 ' + share(t.base) + '）</small></dd></div>' +
      '<div><dt>次日开盘没封住、买得到</dt><dd>' + share(t.buyable) + '</dd></div>' +
      '<div><dt>买得到的那些，次日涨停</dt><dd>' + share(t.hit_buyable) + '</dd></div>' +
      '<div><dt>开盘买、再下一日收盘卖，扣成本后平均</dt><dd class="' + tone(t.net_mean) + '">' + pct(t.net_mean) + '<small>（胜率 ' + share(t.net_win) + '）</small></dd></div></dl>' +
      '<p class="dr-line">' + judged + '</p></article>';
  }
  function candState(key, p) {
    if (key === 'L5') return esc(p.streak) + ' 连板' + (p.oneword ? '，一字板' : '');
    return [p.touched ? '盘中触板没封住' : '', p.prev_streak ? '昨天 ' + esc(p.prev_streak) + ' 连板后断板' : '', finite(p.last_limit_days) && p.last_limit_days > 1 && p.last_limit_days <= 10 ? esc(p.last_limit_days) + ' 个交易日前涨停过' : ''].filter(Boolean).join('，') || '近 10 日没有涨停';
  }
  const bar = (p, top) => '<div class="dr-score"><div class="dr-bar" aria-hidden="true"><i style="width:' + (finite(p) && top > 0 ? Math.round(p / top * 100) : 0) + '%"></i></div><b>' + share(p, 0) + '</b></div>';
  function candStats(c) {
    const t = c.test, base = CAND[c.key][2];
    return '<dl class="dr-kv dr-kv4"><div><dt>历史上前 ' + esc(c.top_n) + ' 只，次日涨停</dt><dd>' + share(t.hit) + '<small>（' + base + ' ' + share(t.base) + '）</small></dd></div>' +
      '<div><dt>一天里至少中一只</dt><dd>' + share(t.day_any) + '</dd></div>' +
      '<div><dt>次日开盘买得到</dt><dd>' + share(t.buyable) + '</dd></div>' +
      '<div><dt>开盘买、再下一日收盘卖，扣成本后平均</dt><dd class="' + tone(t.net_mean) + '">' + pct(t.net_mean) + '<small>（胜率 ' + share(t.net_win) + '）</small></dd></div></dl>';
  }
  function riskFlags(p) {
    const flags = Array.isArray(p.risk_flags) ? p.risk_flags : [];
    return flags.length ? '<p class="dr-flags">' + flags.map(f => '<span class="dr-tag" data-tone="warn">' + esc(f) + '</span>').join(' ') + '</p>' : '';
  }
  function candToday(c, rule) {
    if (!rule || !rule.picks.length) return '<p class="dr-empty">当天没有符合条件的股票。</p>';
    const top = Math.max(...rule.picks.map(p => finite(p.score) ? p.score : 0));
    return '<ol class="dr-cand">' + rule.picks.map((p, i) => '<li><span class="dr-rank">' + (i + 1) + '</span><div><h4>' + link(p.code, p.name) + '</h4>' +
      '<p>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '（<span class="' + tone(p.pct) + '">' + (finite(p.pct) ? pct(p.pct / 100) : '—') + '</span>），' + candState(c.key, p) + '，同行业涨停 ' + esc(p.industry_sealed) + ' 只，成交 ' + yi(p.amount) + (p.style ? ' <span class="dr-tag" data-tone="plain">' + esc(p.style) + '</span>' : '') + '</p>' +
      (p.reason ? '<p>涨停原因（同花顺）：' + esc(p.reason) + '</p>' : '') + riskFlags(p) + '</div>' + bar(p.score, top) + '</li>').join('') + '</ol>';
  }
  function lR7Block(d) {
    const r7 = d.l_r7;
    if (!r7) return '';
    const reg = d.market_regime || {};
    const ho = r7.holdout || {}, s7 = ho.L_R7 || {}, s8 = ho.L_R8 || {}, st8 = (ho.slippage_stress || {})['L-R8'] || {};
    const upg = ho.regime_x2_upgrade || null;
    const hasCleanField = Array.isArray(r7.clean_picks);
    const activePicks = hasCleanField ? r7.clean_picks : (r7.picks || []);
    const vetoedPicks = Array.isArray(r7.vetoed_picks) ? r7.vetoed_picks : [];
    const allForTop = (r7.picks && r7.picks.length ? r7.picks : activePicks);
    const top = allForTop.length ? Math.max(...allForTop.map(p => finite(p.score) ? p.score : 0)) : 0;
    const statsHtml = ho.range ? '<dl class="dr-kv dr-kv4">' +
      '<div><dt>留存段 L-R7 买得到且涨停（可买 ' + share(s7.buyable) + '）</dt><dd>' + share(s7.BH) + '<small>（' + esc(s7.days ?? '—') + ' / ' + esc(ho.days ?? '—') + ' 天出手）</small></dd></div>' +
      '<div><dt>L-R8（次日 9:25 +2%~+6%）买入后涨停</dt><dd>' + share(s8.BHb) + '<small>（样本 ' + esc(s8.bought ?? '—') + ' 只）</small></dd></div>' +
      '<div><dt>L-R8 基线（T+2死卖）扣 0.3%（胜率 ' + share(s8.win_03) + '）</dt><dd class="' + tone(s8.net_03) + '">' + pct(s8.net_03) + '<small>（盈亏比 1.11，亏均 ' + pct(s8.loss_03, 1) + '）</small></dd></div>' +
      '<div><dt>含滑点压力测试（双边 0.6% / 0.8%）</dt><dd><span class="' + tone(st8['0.6%'] && st8['0.6%'].mean) + '">' + pct(st8['0.6%'] && st8['0.6%'].mean) + '</span> / <span class="' + tone(st8['0.8%'] && st8['0.8%'].mean) + '">' + pct(st8['0.8%'] && st8['0.8%'].mean) + '</span></dd></div></dl>' : '';
    const upgHtml = upg && upg.val_23_24 && upg.recheck_25_26
      ? '<div class="dr-upg"><b>退潮硬停手 + 纯 X2 封板骑行（最新全市场回测）</b>：' +
        '<span>调参 17–22：<b>' + pct(upg.tune_17_22.mean_03) + '</b>（盈亏比 ' + esc(upg.tune_17_22.pl_03) + '）</span> · ' +
        '<span>验证 23–24：<b class="' + tone(upg.val_23_24.mean_03) + '">' + pct(upg.val_23_24.mean_03) + '</b>（盈亏比 ' + esc(upg.val_23_24.pl_03) + '，' + esc(upg.val_23_24.pos_years) + ' 正年）</span> · ' +
        '<span>25–26 历史重算：<b class="' + tone(upg.recheck_25_26.mean_03) + '">' + pct(upg.recheck_25_26.mean_03) + '</b>（扣 0.6% 滑点 ' + pct(upg.recheck_25_26.mean_06) + '，盈亏比 ' + esc(upg.recheck_25_26.pl_03) + '）</span>' +
        '<small>不采用 T+2 早盘盲割或盘中 −5% 紧止损（回测均拉低期望）；仍须分仓防隔夜核按钮。</small></div>'
      : '';
    const dm = r7.dual_modes || null;
    const dmHtml = dm && dm.win_mode && dm.x2_mode
      ? '<div class="dr-dual-modes">' +
        [dm.win_mode, dm.x2_mode].map(m => {
          const v = m.val_23_24 || {}, rc = m.recheck_25_26 || {};
          return '<div class="dr-mode-box"><b>' + esc(m.name) + '</b>' +
            '<p>' + esc(m.entry_rule) + '；' + esc(m.exit_rule) + '</p>' +
            '<p class="dr-mode-num">23–24 验证：胜率 <b>' + share(v.win_03) + '</b> · 均收 <b class="' + tone(v.mean_03) + '">' + pct(v.mean_03) + '</b>（盈亏比 ' + esc(v.pl_03) + '）｜' +
            '25–26 历史重算：胜率 <b>' + share(rc.win_03) + '</b> · 扣 0.6% 滑点 <b class="' + tone(rc.mean_06) + '">' + pct(rc.mean_06) + '</b></p>' +
            '<small>' + esc(m.tradeoff || '') + '</small></div>';
        }).join('') + '</div>'
      : '';
    const g1StopNote = reg.block_entry
      ? '<p class="dr-g1-inline" role="alert"><b>今日已触发 G1 退潮硬停手</b>：下方名单仅作盘后复盘归档，次日禁开新仓。</p>'
      : (r7.early_brake || reg.early_brake)
        ? '<p class="dr-g1-inline" role="status"><b>打板退潮早刹预警</b>：' + esc(reg.early_brake_reason || ('全市场炸板率 ' + (finite(r7.bomb_rate) ? share(r7.bomb_rate, 1) : '≥40%') + ' 偏高')) + '——实证高炸板期接力期望下降，仅重点观察带「效用高确信 / 低振幅干净板 / 龙虎榜共振」标签的核心。</p>'
        : '';
    const uUpg = r7.utility_upgrade || null;
    const uUpgHtml = uUpg && (uUpg.clean_seal_desc || uUpg.utility_gbm_desc)
      ? '<div class="dr-upg"><b>多因子与单调效用树增强（胜率+盈亏比双升校验）</b>：' +
        (uUpg.clean_seal_desc ? '<span>' + esc(uUpg.clean_seal_desc) + '</span>' : '') +
        (uUpg.clean_seal_desc && uUpg.utility_gbm_desc ? ' · ' : '') +
        (uUpg.utility_gbm_desc ? '<span>' + esc(uUpg.utility_gbm_desc) + '</span>' : '') +
        '</div>'
      : '';
    const convictionBadges = p => Array.isArray(p.conviction_tags) && p.conviction_tags.length
      ? ' ' + p.conviction_tags.map(t => '<span class="dr-tag" data-tone="' + (String(t).includes('★') ? 'hot' : 'cool') + '">' + esc(t) + '</span>').join(' ')
      : '';
    const listHtml = activePicks.length
      ? '<ol class="dr-cand">' + activePicks.map((p, i) => '<li><span class="dr-rank">' + (i + 1) + '</span><div><h4>' + link(p.code, p.name) +
        (i === 0 ? ' <span class="dr-tag" data-tone="cool">#1 唯一龙头观察</span>' : '') + convictionBadges(p) + '</h4>' +
        '<p>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '（<span class="' + tone(p.pct) + '">' + (finite(p.pct) ? pct(p.pct / 100) : '—') + '</span>），' + esc(p.streak) + ' 连板' + (p.oneword ? '，一字板' : '') + (p.first_seal ? '，首封 ' + esc(p.first_seal) : '') + (finite(p.amplitude_pct) ? '，振幅 ' + p.amplitude_pct.toFixed(1) + '%' : '') + '，同行业涨停 ' + esc(p.industry_sealed) + ' 只，成交 ' + yi(p.amount) + (p.style ? ' <span class="dr-tag" data-tone="plain">' + esc(p.style) + '</span>' : '') + '</p>' +
        (p.reason ? '<p>涨停原因（同花顺）：' + esc(p.reason) + '</p>' : '') + riskFlags(p) + '</div>' + bar(p.score, top) + '</li>').join('') + '</ol>'
      : vetoedPicks.length
        ? '<p class="dr-empty"><b>今日过打分门槛的 ' + esc(vetoedPicks.length) + ' 只连板标的均被风控硬否决拦截</b>（成交额&lt;3亿 / 14:30后尾盘板 / 同业独苗 / 触发异动 / 龙虎榜排雷）——按纪律空仓观察，不推带病标的。</p>'
        : '<p class="dr-empty">今日无达到门槛（L_bh ≥ ' + esc(r7.threshold) + '）的连板标的——按规则空仓观察，不硬凑名单。</p>';
    const vetoHtml = vetoedPicks.length
      ? '<details class="dr-veto-fold"><summary>已由风控与龙虎榜硬否决拦截 ' + esc(vetoedPicks.length) + ' 只（点击查看排雷原因）</summary>' +
        '<ol class="dr-cand">' + vetoedPicks.map((p, i) => '<li><span class="dr-rank dr-rank-veto">拦</span><div><h4>' + link(p.code, p.name) + ' <span class="dr-tag" data-tone="warn">风控否决</span></h4>' +
        '<p>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '，' + esc(p.streak) + ' 连板，成交 ' + yi(p.amount) + (p.first_seal ? '，首封 ' + esc(p.first_seal) : '') + '</p>' +
        '<p class="dr-veto-why">拦截原因：<b>' + esc((p.veto_reasons || p.risk_flags || []).join('；')) + '</b></p></div>' + bar(p.score, top) + '</li>').join('') + '</ol></details>'
      : '';
    const f = r7.forward || {}, xf = r7.x2_forward || {};
    const fwdLine = f.judged
      ? 'L-R7 前瞻已核对 ' + esc(f.judged) + ' 只，次日涨停 ' + esc(f.hits) + ' 只（' + share(f.hits / f.judged) + '）' + (xf.completed ? '；X2 纪律已完结 ' + esc(xf.completed) + ' 笔' : '') + '。'
      : 'L-R7 前瞻从 ' + esc(f.since || d.asof) + ' 开始留存，样本不足前不下结论。';
    return '<article class="dr-col dr-r7"><header><h3>连板精选（L-R7 / L-R8 · 过门槛才出）</h3>' +
      '<span class="dr-tag" data-tone="hot">留存段通过（L_bh ≥ ' + esc(r7.threshold) + '，最多 ' + esc(r7.max_picks) + ' 只）</span>' +
      (reg.block_entry ? '<span class="dr-tag" data-tone="hot">退潮日仅观察·次日停手</span>' : '') +
      '<span class="dr-tag" data-tone="warn">非买入建议</span></header>' +
      statsHtml + upgHtml + uUpgHtml + dmHtml + g1StopNote + listHtml + vetoHtml +
      '<p class="dr-line"><b>执行与 T+1 纪律</b>：' + esc(r7.open_rule || '') + '；' + esc(r7.exit_rule || '') + '</p>' +
      '<p class="dr-src">' + esc(r7.slippage_note || '') + ' ' + fwdLine + '</p></article>';
  }
  function regimeBanner(d) {
    const reg = d.market_regime;
    if (!reg || !reg.phase || reg.phase === '未知') return '';
    const metrics = (finite(reg.breadth) ? '全市场非 ST 上涨占比 <b>' + share(reg.breadth, 1) + '</b>' : '') +
      (finite(reg.sealed) || finite(reg.limit_down) ? ' · 涨停 ' + esc(reg.sealed ?? '—') + ' 家 / 跌停 ' + esc(reg.limit_down ?? '—') + ' 家' : '');
    if (reg.block_entry) {
      return '<div class="dr-regime dr-regime-block" role="alert"><strong>退潮硬停手已触发（次日两条路线均禁开新仓）</strong>' +
        '<p>市场阶段：<b>' + esc(reg.phase) + '</b>（' + esc(reg.reason || '满足退潮停手条件') + '）' + (metrics ? ' · ' + metrics : '') +
        '。下方路线一与路线二名单仅作盘后复盘观察，不作次日开仓参考。</p></div>';
    }
    return '<div class="dr-regime dr-regime-ok" role="status"><strong>市场环境门控：' + esc(reg.phase) + '（未触发退潮停手）</strong>' +
      '<p>' + (metrics || '盘面情绪正常') + ' · 退潮停手红线：上涨占比 &lt; 30% 或跌停 ≥ 20 且跌停 &gt; 涨停。下方已将连板加速与回调反包严格分轨展示。</p></div>';
  }
  function trackTabs(activeTrack, d) {
    const r7Src = d.l_r7 && Array.isArray(d.l_r7.clean_picks) ? d.l_r7.clean_picks : (d.l_r7 && Array.isArray(d.l_r7.picks) ? d.l_r7.picks : []);
    const r7Cnt = r7Src.length;
    const pb = d.pullback_watch || {};
    const yCnt = pb.leaderlab_young && Array.isArray(pb.leaderlab_young.picks) ? pb.leaderlab_young.picks.length : 0;
    const dhCnt = pb.dh ? ((pb.dh.D || []).length + (pb.dh.H || []).length) : 0;
    const pbCnt = yCnt + dhCnt;
    return '<div class="dr-track-tabs" role="tablist" aria-label="短线龙头路线切换">' +
      '<button type="button" role="tab" class="dr-track-tab is-accel" data-track="accel" aria-selected="' + (activeTrack === 'accel') + '">' +
      '<span class="dr-tag" data-tone="hot">路线一 · 连板加速线</span>' +
      '<b>顺势高开接力（今日主选 ' + esc(r7Cnt) + ' 只）</b>' +
      '<small>主策略：L-R7 / L-R8（次日 09:25 高开 +2%～+6% 确认 · 纯 X2 骑行）</small></button>' +
      '<button type="button" role="tab" class="dr-track-tab is-pullback" data-track="pullback" aria-selected="' + (activeTrack === 'pullback') + '">' +
      '<span class="dr-tag" data-tone="cool">路线二 · 强势回调 / 断板反包线</span>' +
      '<b>逆势低开早修（今日观察 ' + esc(pbCnt) + ' 只）</b>' +
      '<small>主策略：LeaderLab 早修 + D/H 反包（低开/平开探低转强 · 严禁追高开 &gt;+1.5%）</small></button>' +
      '</div>';
  }
  function pullbackYoungCard(pb) {
    const y = pb && pb.leaderlab_young;
    if (!y) return '<article class="dr-col dr-pb-card"><header><h3>LeaderLab 强势回调早修池（young）</h3><span class="dr-tag" data-tone="warn">暂无数据</span></header><p class="dr-empty">当前复盘未附带强势回调观察池，下一个交易日收盘后更新。</p></article>';
    const picks = Array.isArray(y.picks) ? y.picks : [];
    const listHtml = picks.length
      ? '<ol class="dr-cand">' + picks.map((p, i) => '<li><span class="dr-rank dr-rank-cool">' + (i + 1) + '</span><div><h4>' + link(p.code, p.name) +
        (p.high_vol_trap ? ' <span class="dr-tag" data-tone="warn">高波动回撤(ATR ' + (finite(p.atr_pct) ? p.atr_pct.toFixed(1) + '%' : '≥6.5%') + ')</span>' : '') + '</h4>' +
        '<p>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '（<span class="' + tone(p.pct) + '">' + (finite(p.pct) ? pct(p.pct / 100) : '—') + '</span>），成交 ' + yi(p.amount) +
        '，峰后 <b>' + esc(p.days_from_peak ?? '—') + '</b> 日回撤 <b>−' + (finite(p.drawdown_pct) ? p.drawdown_pct.toFixed(1) : '—') + '%</b>' +
        (finite(p.vol_vs_peak) ? '，量/峰量 ' + p.vol_vs_peak.toFixed(2) + 'x' : '') + '</p>' +
        '<p>MA5 ' + (finite(p.ma5) ? p.ma5.toFixed(2) : '—') + ' · MA20 ' + (finite(p.ma20) ? p.ma20.toFixed(2) : '—') +
        (finite(p.stop_ref_atr) ? ' · <span class="dr-tag" data-tone="cool">0.8×ATR10 防守参考 ' + p.stop_ref_atr.toFixed(2) + '</span>' : '') + '</p></div>' +
        '<div class="dr-score"><b>−' + (finite(p.drawdown_pct) ? p.drawdown_pct.toFixed(1) : '—') + '%</b><small>峰后回撤</small></div></li>').join('') + '</ol>'
      : '<p class="dr-empty">今日无同时满足“近10日双强龙头 + 峰后1–8日回撤5%–15% + 守MA20缩量 + 成交前300”的早修标的。</p>';
    const ev = y.mode_eval || {};
    return '<article class="dr-col dr-pb-card"><header><h3>LeaderLab 强势回调早修池（最多 3 只）</h3>' +
      '<span class="dr-tag" data-tone="cool">低开/平开早修</span>' +
      '<span class="dr-tag" data-tone="warn">09:25 禁直买 · 须等 09:40 分时确认</span></header>' +
      listHtml +
      '<p class="dr-line"><b>09:40 分时观察纪律</b>：' + esc(y.entry_rule || '') + '</p>' +
      (ev.broad_desc ? '<p class="dr-src">' + esc(ev.strict5_desc || '') + '；' + esc(ev.broad_desc) + '。</p>' : '') +
      '<p class="dr-src">' + esc(y.note || '') + '</p></article>';
  }
  function dhListHtml(title, rows, isD) {
    if (!rows || !rows.length) return '<section class="dr-dh-sub"><h5>' + title + '</h5><p class="dr-empty">当天没有入选标的。</p></section>';
    return '<section class="dr-dh-sub"><h5>' + title + '（' + rows.length + ' 只）</h5><ol class="dr-cand">' + rows.map((s, i) => {
      const tags = [
        s.above20 ? '<span class="dr-tag" data-tone="cool">20日线上</span>' : '',
        s.trend ? '<span class="dr-tag" data-tone="cool">上升趋势</span>' : '',
        s.macd0 ? '<span class="dr-tag" data-tone="plain">MACD零上</span>' : '',
        finite(s.flow1) && s.flow1 > 0 ? '<span class="dr-tag" data-tone="hot">主力净流入 ' + yi(s.flow1) + '</span>' : '',
      ].filter(Boolean).join(' ');
      const meta = isD
        ? '满足 ' + esc(s.dscore ?? '—') + '/10 项' + (s.miss && s.miss.length ? '（缺 ' + esc(s.miss.join(',')) + '）' : '')
        : '近20日涨停 ' + esc(s.nl20 ?? '—') + ' 次' + (s.h_bt ? ' · 含市值量能' : '');
      return '<li><span class="dr-rank dr-rank-cool">' + (i + 1) + '</span><div><h4>' + link(s.code, s.name) + '</h4>' +
        '<p>收盘 ' + (finite(s.close) ? s.close.toFixed(2) : '—') + '（<span class="' + tone(s.pct) + '">' + (finite(s.pct) ? pct(s.pct / 100) : '—') + '</span>），流通 ' + (finite(s.cap) ? s.cap.toFixed(1) + ' 亿' : '—') +
        '，此前 ' + esc(s.streak ?? '—') + ' 板 · 断板 ' + esc(s.gap_days ?? '—') + ' 日' +
        (finite(s.limit_low) ? ' · 涨停日低点 <b>' + s.limit_low.toFixed(2) + '</b>' : '') + '</p>' +
        '<p>' + meta + (tags ? ' ' + tags : '') + '</p></div>' +
        '<div class="dr-score"><b>' + (isD ? esc(s.dscore ?? '—') + '/10' : esc(s.nl20 ?? '—') + '板') + '</b><small>' + (isD ? 'D 拟合项' : '20日涨停') + '</small></div></li>';
    }).join('') + '</ol></section>';
  }
  function pullbackDhCard(pb, asof) {
    const dh = pb && pb.dh;
    if (!dh) {
      return '<article class="dr-col dr-pb-card"><header><h3>断板反包观察池（D 低位吸筹 / H 辨识度）</h3>' +
        '<span class="dr-tag" data-tone="warn">未取到当日 D/H 存档</span></header>' +
        '<p class="dr-empty">当日短线断板反包任务尚未生成存档，盘后补跑完成后自动展示。</p></article>';
    }
    const staleTag = dh.stale || (dh.date && dh.date !== asof)
      ? '<span class="dr-tag" data-tone="warn">存档日 ' + esc(dh.date) + '（非 ' + esc(asof) + '）</span>'
      : '<span class="dr-tag" data-tone="cool">存档日 ' + esc(dh.date) + '</span>';
    return '<article class="dr-col dr-pb-card"><header><h3>断板反包观察池（D 低位吸筹 / H 辨识度）</h3>' +
      staleTag + '<span class="dr-tag" data-tone="warn">分时买点未回测 · 禁开盘盲买</span></header>' +
      dhListHtml('D · 低位吸筹（10 项达标 ≥ 9）', dh.D, true) +
      dhListHtml('H · 辨识度（资金痕迹 + 资金记忆）', dh.H, false) +
      '<p class="dr-src">' + esc(dh.note || '') + ' 日线开盘盲买历史收益为负，仅作分时急砸承接前瞻观察。</p></article>';
  }
  function pullbackTrack(d, hidden) {
    const pb = d.pullback_watch;
    if (!pb) return '<section class="dr-track dr-track-pullback"' + (hidden ? ' hidden' : '') + ' aria-label="路线二：强势回调与断板反包"><p class="dr-empty">当前复盘尚未附带路线二（强势回调 / 断板反包）观察池，下一个交易日收盘后更新。</p></section>';
    return '<section class="dr-track dr-track-pullback"' + (hidden ? ' hidden' : '') + ' aria-label="路线二：强势回调与断板反包">' +
      '<header class="dr-track-head"><div><span class="dr-tag" data-tone="cool">路线二 · 强势回调 / 断板反包线</span>' +
      '<h4>低开 / 平开早盘转强确认（与连板高开线方向相反，严禁追高开 &gt; +1.5%）</h4></div>' +
      '<small>截至 ' + esc(pb.asof || d.asof) + ' 收盘</small></header>' +
      '<p class="dr-line">' + esc(pb.track_note || '') + '</p>' +
      '<div class="dr-cols">' + pullbackYoungCard(pb) + pullbackDhCard(pb, d.asof) + '</div></section>';
  }
  function candPast(key, day, current) {
    const old = x => !!current && typeof x.version === 'string' && x.version !== current;
    const rows = day.picks.filter(x => x.rule === key);
    if (!rows.length) return '<p class="dr-empty">这一天没有记录。</p>';
    const top = Math.max(...rows.map(x => finite(x.score) ? x.score : 0));
    return '<ol class="dr-cand">' + rows.map((x, i) => {
      const hit = x.next_limit === 1 ? '<span class="dr-tag" data-tone="hot">次日涨停</span>' : x.next_limit === 0 ? '<span class="dr-tag" data-tone="plain">次日没涨停' + (x.miss ? '：' + esc(x.miss) : '') + '</span>' : '<span class="dr-tag" data-tone="warn">待回填</span>';
      return '<li><span class="dr-rank">' + (i + 1) + '</span><div><h4>' + link(x.code, x.name) + '</h4><p>' + (x.style ? '<span class="dr-tag" data-tone="plain">' + esc(x.style) + '</span> ' : '') + (old(x) ? '<span class="dr-tag" data-tone="warn">旧规则</span> ' : '') + hit + ' ' +
        (x.status === '已买入' ? '次日开盘 ' + (finite(x.entry_price) ? x.entry_price.toFixed(2) : '—') + ' 买得到' + (finite(x.r1) ? '，再下一日收盘 <span class="' + tone(x.r1) + '">' + pct(x.r1) + '</span>' : '') : esc(x.status || '')) +
        (typeof x.recorded === 'string' && x.recorded > day.date ? ' <span class="dr-tag" data-tone="warn">' + esc(x.recorded) + ' 补记</span>' : '') + '</p></div>' + bar(x.score, top) + '</li>';
    }).join('') + '</ol>';
  }
  function candTally(key, day) {
    const rows = day.picks.filter(x => x.rule === key), judged = rows.filter(x => x.next_limit === 0 || x.next_limit === 1);
    return judged.length ? '这一天 ' + judged.length + ' 只里次日涨停 ' + judged.filter(x => x.next_limit === 1).length + ' 只' : '次日结果还没有回填';
  }
  function candidates(d, date, track) {
    if (!Array.isArray(d.candidates) || !Array.isArray(d.history)) return '<p class="dr-miss">这份复盘还没有连板候选和首板候选，下一个交易日收盘后生成。</p>';
    const days = d.history.map(h => h.date), at = days.includes(date) ? date : d.asof, i = days.indexOf(at), today = at === d.asof;
    const activeTrack = track === 'pullback' && today ? 'pullback' : 'accel';
    const day = d.history.find(h => h.date === at) || { date: at, picks: [] };
    const nav = '<div class="dr-daynav" role="group" aria-label="选择信号日"><button type="button" data-day="' + esc(days[i + 1] || '') + '"' + (days[i + 1] ? '' : ' disabled') + '>前一日</button>' +
      '<label>信号日 <select data-day-select>' + (days.length ? days : [d.asof]).map(x => '<option value="' + esc(x) + '"' + (x === at ? ' selected' : '') + '>' + esc(x) + (x === d.asof ? '（最新）' : '') + '</option>').join('') + '</select></label>' +
      '<button type="button" data-day="' + esc(i > 0 ? days[i - 1] : '') + '"' + (i > 0 ? '' : ' disabled') + '>后一日</button></div>';
    const cols = d.candidates.filter(c => CAND[c.key]).map(c => {
      const rule = d.rules.find(r => r.key === c.key), f = rule ? rule.forward : null;
      const stratTag = c.key === 'L5'
        ? '<span class="dr-tag" data-tone="plain">对照模型 L5 · 无门槛硬排前5</span>'
        : '<span class="dr-tag" data-tone="warn">对照模型 S5 · 无门槛且历史扣费亏损</span>';
      return '<article class="dr-col"><header><h3>' + CAND[c.key][0] + '</h3>' + stratTag + '<span>' + CAND[c.key][1] + '</span></header>' + candStats(c) +
        (today ? candToday(c, rule) : '<p class="dr-line">' + candTally(c.key, day) + '。</p>' + candPast(c.key, day, d.limit_version)) +
        '<p class="dr-src">' + (f && f.judged ? '留存以来已核对 ' + esc(f.judged) + ' 只，次日涨停 ' + esc(f.hits) + ' 只（' + share(f.hits / f.judged) + '）' + (f.unbuyable ? '，开盘就封住买不到 ' + esc(f.unbuyable) + ' 只' : '') + '。' : '留存从 ' + esc((f && f.since) || d.asof) + ' 开始，还没有到期的结果。') + '</p></article>';
    }).join('');
    const t0 = d.candidates[0] && d.candidates[0].test, days_n = t0 ? t0.days : null;
    const v2 = !!t0 && typeof d.limit_version === 'string' && Array.isArray(t0.range) && typeof d.candidates[0].train_to === 'string';
    const ctrlSummary = today
      ? '展开无门槛对照模型（L5 连板前 5 / S5 首板前 5 · 仅供排序对照，非实盘主策略，S5 历史扣费平均亏损）'
      : esc(at) + ' 历史信号日回看：L5 连板前 5 / S5 首板前 5 事后核对';
    const ctrlFold = '<details class="dr-ctrl-fold"' + (today ? '' : ' open') + '><summary>' + ctrlSummary + '</summary>' +
      '<p class="dr-line">以下 L5（今日涨停排序前 5）与 S5（今日未板排序前 5）是无门槛对照模型，与上方过门槛才出的 <b>L-R7 / L-R8</b> 不同：打分是排序用的分数，不是涨停的概率。' +
      (v2 ? '规则在 2017–2024 年的数据上定版，下面的历史数字是之后只验过一次的留存段（' + esc(t0.range[0]) + ' 至 ' + esc(t0.range[1]) + '，' + esc(days_n) + ' 个交易日）的结果；当前模型只用 ' + esc(d.candidates[0].train_to) + ' 以前的信号拟合。' : '模型用 2021 年底以前的数据拟合，下面的历史数字是 2022 年以后' + (finite(days_n) ? ' ' + esc(days_n) + ' 个交易日' : '') + '的结果。') + '</p>' +
      nav + '<div class="dr-cols">' + cols + '</div>' +
      '<p class="dr-src">标“补记”的是当天任务之后补写的记录；' + (v2 ? '标“旧规则”的是换规则前按旧模型选出的记录，不计入新规则统计。' : '') + '</p></details>';
    return '<section class="dr-sec dr-final"><h3>龙头短线分轨选股（高开连板 vs 低开回调，请切换查看）<small>' + (today ? '截至 ' + esc(d.asof) + ' 收盘选出' : esc(at) + ' 收盘选出，事后核对') + '</small></h3>' +
      (today ? regimeBanner(d) + '<div class="dr-auction-host" data-leaders-auction-host></div>' + trackTabs(activeTrack, d) : '') +
      '<section class="dr-track dr-track-accel"' + (activeTrack !== 'accel' ? ' hidden' : '') + ' aria-label="路线一：连板加速线">' +
      '<header class="dr-track-head"><div><span class="dr-tag" data-tone="hot">路线一 · 连板加速线</span>' +
      '<h4>主策略：L-R7 / L-R8 连板精选（过门槛才出 · 次日 09:25 高开 +2%～+6% 确认）</h4></div></header>' +
      (today ? lR7Block(d) : '') + ctrlFold + '</section>' +
      (today ? pullbackTrack(d, activeTrack !== 'pullback') : '') +
      '<p class="dr-warning" role="note">两条路线开盘条件完全相反（路线一追 +2%~+6% 高开，路线二接低开/平开探低转强），已分标签隔离，切勿混用；仅作按规则选出的研究记录，不是买入建议。</p></section>';
  }
  function pickBlock(d) {
    const z1 = d.rules.find(r => r.key === 'Z1'), z2 = d.rules.find(r => r.key === 'Z2'), m = d.backtest.limit_model;
    if (!z1 || !z2) return '';
    return '<section class="dr-sec dr-final"><h3>明天最可能涨停的一只</h3>' +
      '<p class="dr-line">在当天收盘涨停的股票里（涨跌幅限制 10%），按连板数、是否一字板、同行业涨停只数、成交额变化等打分，取最高的一只。模型用 2021 年底以前的数据拟合，下面的历史数字是 2022 年以后 ' + esc(m.all.test.days) + ' 个交易日的结果。</p>' +
      '<div class="dr-picks">' + pickCard(z1, m.all, true) + pickCard(z2, m.open, false) + '</div>' +
      '<p class="dr-line">连板候选和首板候选各前 5 只、以及此前每天选了谁、准不准，见 <a href="#s-leaders">龙头页签</a>。</p>' +
      '<p class="dr-warning" role="note">猜中涨停不等于能赚钱：分数最高的多数是一字板，次日开盘就封住，买不进去；买得进去的那些，历史上扣成本后平均是亏的。这是按规则选出的记录，不是买入建议。</p></section>';
  }
  function ledger(d) {
    const rows = d.rules.flatMap(r => r.recent.map(x => ({ ...x, rule: r }))).sort((a, b) => a.signal_date < b.signal_date ? 1 : a.signal_date > b.signal_date ? -1 : a.rule.key.localeCompare(b.rule.key)).slice(0, 60);
    const stat = d.rules.map(r => '<li><b>' + esc(r.key) + '　' + esc(r.name) + '</b>：' + fwd(r.forward) +
      (r.forward.judged ? '；次日涨停 ' + esc(r.forward.hits) + ' / ' + esc(r.forward.judged) : '') + '。</li>').join('');
    if (!rows.length) return '<ul class="dr-list">' + stat + '</ul><p class="dr-empty">还没有此前的记录。每天收盘后追加，已写入的不改，之后只回填结果。</p>';
    return '<ul class="dr-list">' + stat + '</ul><div class="dr-scroll dr-tall"><table><thead><tr><th>信号日</th><th>类型</th><th>股票</th><th class="r">打分</th><th>次日涨停</th><th>状态</th><th class="r">买入价</th><th class="r">1 日</th><th class="r">3 日</th><th class="r">5 日</th></tr></thead><tbody>' +
      rows.map(x => '<tr><td>' + esc(x.signal_date) + (typeof x.recorded === 'string' && x.recorded > x.signal_date ? ' <span class="dr-tag" data-tone="warn">' + esc(x.recorded) + ' 补记</span>' : '') + '</td><td>' + esc(x.rule.key) + '</td><td>' + link(x.code, x.name) + '</td><td class="r">' + (finite(x.score) ? share(x.score, 0) : '—') + '</td>' +
        '<td>' + (x.next_limit === 1 ? '是' : x.next_limit === 0 ? '否' : SCORED.includes(x.rule.key) ? '待回填' : '—') + '</td><td>' + esc(x.status || '待回填') + '</td>' +
        '<td class="r">' + (finite(x.entry_price) ? x.entry_price.toFixed(2) : '—') + '</td>' + ['r1', 'r3', 'r5'].map(k => '<td class="r ' + tone(x[k]) + '">' + pct(x[k]) + '</td>').join('') + '</tr>').join('') +
      '</tbody></table></div><p class="dr-src">涨跌未扣成本，按次日开盘价买入算。标“补记”的是当天任务没跑成、事后补写的，统计里也算在内。</p>';
  }
  const sec = (title, body, src) => '<section class="dr-sec"><h3>' + title + (src ? '<small>' + src + '</small>' : '') + '</h3>' + body + '</section>';
  function render(d, sort) {
    const m = d.market, at = m && typeof m.generated_at === 'string' ? '盘后数据生成于 ' + esc(m.generated_at.slice(0, 16).replace('T', ' ')) + ' UTC' : '';
    return '<p class="dr-asof">截至 ' + esc(d.asof) + ' 收盘 · 版本 ' + esc(d.version) + '</p>' +
      '<p class="dr-warning" role="note">' + esc(d.note) + '</p>' +
      sec('今日盘面', overview(m, d.regime), at) +
      (m ? sec('题材归纳', themes(m)) + sec('资金强度', flows(m)) : '') +
      sec('消息与政策', news(m)) +
      sec('买什么类型胜率高', typesTable(d.backtest, sort || 'daymean') + regimeTable(d.backtest)) +
      sec('今天各类型选出的股票', todayTable(d)) +
      sec('留存与事后核对', ledger(d)) +
      pickBlock(d);
  }
  function unavailable(reason) {
    return '<p class="dr-warning" role="status">' + (reason === 'unpublished' ? '每日复盘尚未发布。每个交易日收盘后生成第一份。' : '每日复盘暂时读取不到，请稍后重新读取。') +
      '</p><p><button type="button" data-reload>重新读取</button></p>';
  }
  function mount(root, api, only) {
    let data = null, sort = 'daymean', date = null, track = 'accel';
    const draw = () => {
      root.innerHTML = only ? candidates(data, date, track) : render(data, sort);
      if (only && data && G.AuctionGate && typeof G.AuctionGate.mountLeaders === 'function') {
        const host = root.querySelector('[data-leaders-auction-host]');
        if (host) G.AuctionGate.mountLeaders(host, data, api);
      }
    };
    async function load() {
      root.innerHTML = '<p role="status">正在读取' + (only ? '龙头分轨选股' : '每日复盘') + '…</p>';
      let res;
      try { res = await api.fetchResult('market/daily_review_latest.json'); } catch (_) { res = null; }
      data = valid(res?.data) ? res.data : null;
      if (data) draw(); else root.innerHTML = unavailable(res?.reason);
    }
    root.addEventListener('click', e => {
      if (e.target.closest('[data-reload]')) return load();
      const tb = e.target.closest('[data-track]');
      if (tb && data) { track = tb.dataset.track; draw(); return; }
      const b = e.target.closest('[data-sort]');
      if (b && data) { sort = b.dataset.sort; draw(); }
      const day = e.target.closest('[data-day]');
      if (day && data && day.dataset.day) { date = day.dataset.day; draw(); }
    });
    root.addEventListener('change', e => {
      if (e.target.matches('[data-day-select]') && data) { date = e.target.value; draw(); }
    });
    load();
    return load;
  }
  if (typeof module !== 'undefined') module.exports = { valid, render, candidates, unavailable, MIN_FORWARD };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('daily-review');
    if (host && G.LPPL) mount(host, G.LPPL);
    const picks = document.getElementById('limit-candidates');
    if (picks && G.LPPL) mount(picks, G.LPPL, true);
  });
})(typeof window !== 'undefined' ? window : globalThis);
