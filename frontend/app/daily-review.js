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
  const SCORED = ['Z1', 'Z2', 'L5', 'S5', 'R'];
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
    const mine = d.rules.filter(r => r.key === 'E' || r.key === 'F' || r.key === 'R').map(r => '<tr><td>' + esc(r.key) + '　' + esc(r.name) + '</td><td class="dr-wrap">' +
      (r.picks.length ? r.picks.map(p => link(p.code, p.name)).join('、') + (r.picked_total > r.picks.length ? ' 等 ' + esc(r.picked_total) + ' 只' : '') : '当天没有') + '</td>' +
      '<td><span class="dr-tag" data-tone="warn">' + (r.key === 'R' ? '通用定义，开发段不赚钱' : '探索，未登记') + '</span> ' + (r.key === 'F' && !d.regime.weak ? '今天不满足“' + esc(d.regime.rule) + '”' : fwd(r.forward)) + '</td></tr>').join('');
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
  function candToday(c, rule) {
    if (!rule || !rule.picks.length) return '<p class="dr-empty">当天没有符合条件的股票。</p>';
    const top = Math.max(...rule.picks.map(p => finite(p.score) ? p.score : 0));
    return '<ol class="dr-cand">' + rule.picks.map((p, i) => '<li><span class="dr-rank">' + (i + 1) + '</span><div><h4>' + link(p.code, p.name) + '</h4>' +
      '<p>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '（<span class="' + tone(p.pct) + '">' + (finite(p.pct) ? pct(p.pct / 100) : '—') + '</span>），' + candState(c.key, p) + '，同行业涨停 ' + esc(p.industry_sealed) + ' 只，成交 ' + yi(p.amount) + (p.style ? ' <span class="dr-tag" data-tone="plain">' + esc(p.style) + '</span>' : '') + '</p>' +
      (p.reason ? '<p>涨停原因（同花顺）：' + esc(p.reason) + '</p>' : '') + card(p) + '</div>' + bar(p.score, top) + '</li>').join('') + '</ol>';
  }
  const safeUrl = u => typeof u === 'string' && /^https:\/\//.test(u) ? u : '';
  const row = (k, v) => v ? '<div><dt>' + k + '</dt><dd>' + v + '</dd></div>' : '';
  function card(p) {
    const c = p.card;
    if (!c) return '';
    const miss = c.missing || {}, t = c.theme, m = c.money || {}, s = c.shape || {}, md = c.model || {}, pe = c.peers, dt = m.dragon_tiger;
    const theme = t ? [(t.tags || []).map(x => esc(x.tag) + '（当天涨停 ' + esc(x.sealed) + ' 只，最高 ' + esc(x.max_streak) + ' 板，它是' + esc(x.role) + '）').join('；'),
      t.first_seal ? '首次封板 ' + esc(t.first_seal) + (t.last_seal && t.last_seal !== t.first_seal ? '，最后封板 ' + esc(t.last_seal) : '') : ''].filter(Boolean).join('。') || '涨停池的题材统计里没有它' : esc(miss.market || '缺');
    const news = c.news == null ? esc(miss.news || '缺') : c.news.length ? '<ul class="dr-news">' + c.news.map(n => '<li>' + esc(n.time) + ' ' + (safeUrl(n.url) ? '<a href="' + esc(n.url) + '" target="_blank" rel="noopener noreferrer">' + esc(n.title) + '</a>' : esc(n.title)) + '</li>').join('') + '</ul>' + ((c.news_kinds || []).length ? '<small>类别：' + c.news_kinds.map(esc).join('、') + '</small>' : '') : '近 3 天财联社电报没有点名它';
    const money = ['成交 ' + yi(m.amount) + (finite(m.amount_rank) ? '（全市场第 ' + esc(m.amount_rank) + '）' : ''), finite(m.volume_ratio) ? '是 20 日均额的 ' + m.volume_ratio.toFixed(1) + ' 倍' : '',
      finite(m.seal_fund) ? '封单 ' + yi(m.seal_fund) : '', finite(m.break_times) ? '开板 ' + esc(m.break_times) + ' 次' : '', finite(m.turnover) ? '换手 ' + m.turnover.toFixed(1) + '%' : '',
      dt ? '龙虎榜净买 ' + yi(dt.net) + '（' + esc(dt.reason) + '）' : (miss.dragon_tiger || miss.market ? '龙虎榜缺' : '龙虎榜净买卖前列里没有它')].filter(Boolean).join('，');
    const shape = [finite(s.limits_10d) ? '近 10 日涨停 ' + esc(s.limits_10d) + ' 次' : '', finite(s.limits_60d) ? '近 60 日 ' + esc(s.limits_60d) + ' 次' : '', finite(s.ret_20d) ? '近 20 日 ' + pct(s.ret_20d, 0) : '',
      finite(s.from_ma60) ? '比 60 日均线' + (s.from_ma60 >= 0 ? '高 ' : '低 ') + share(Math.abs(s.from_ma60), 0) : '', finite(s.from_high20) ? (s.from_high20 >= 0 ? '收在 20 日最高' : '离 20 日高点 ' + pct(s.from_high20, 0)) : '', s.new_high_120d ? '创 120 日新高' : ''].filter(Boolean).join('，');
    const model = '分数 ' + share(md.score, 0) + '，在当天 ' + esc(md.pool_n) + ' 只同类股票里排第 ' + esc(md.rank) + ((md.drivers || []).length ? '。排到前面主要因为：' + md.drivers.map(x => esc(x.label)).join('、') : '') + '<small>（只说明排序依据，不是涨停原因）</small>';
    const seg = x => x && finite(x.hit) ? share(x.hit) + '（' + esc(x.picks) + ' 只）' : '缺';
    const peers = pe ? '“' + esc(pe.style) + '”类候选次日涨停：留存段 ' + seg(pe.test) + '，开发段 ' + seg(pe.dev) + (pe.miss ? '。这份名单没涨停时：' + Object.entries(pe.miss).sort((a, b) => b[1] - a[1]).map(([k, v]) => esc(k) + ' ' + share(v, 0)).join('、') : '') : '';
    const risks = ((c.risks || []).map(esc).join('；') || '没有命中已列出的风险项') + '<small>（' + esc(miss.notice || '') + '）</small>';
    return '<details class="dr-card"><summary>理由卡</summary><dl>' + row('题材地位', theme) + row('消息', news) + row('资金', money) + row('形态位置', shape) + row('模型为什么选它', model) + row('同类历史', peers) + row('风险', risks) +
      row('次日涨停价', finite(c.next_limit_price) ? c.next_limit_price.toFixed(2) : '') + '</dl></details>';
  }
  function plan(pl) {
    if (!pl || !Array.isArray(pl.buy) || !Array.isArray(pl.sell)) return '';
    const KIND = { skip: '不买', buy: '买点', watch: '观察', hold: '继续持有', sell: '卖点' };
    const list = rows => '<ul>' + rows.map(x => '<li><span class="dr-tag" data-tone="' + (x.kind === 'buy' || x.kind === 'sell' ? 'warn' : 'plain') + '">' + esc(KIND[x.kind] || x.kind) + '</span> ' + esc(x.text) + '</li>').join('') + '</ul>';
    return '<details class="dr-card dr-plan" open><summary>买卖条件（' + esc(pl.version) + '，没有回测）</summary><p class="dr-line">' + esc(pl.note) + ' ' + esc(pl.t1) + '</p>' +
      '<div class="dr-cols"><div><h4>买入：' + esc(pl.buy_day) + '</h4>' + list(pl.buy) + '</div><div><h4>卖出：' + esc(pl.sell_day) + '</h4>' + list(pl.sell) + '</div></div></details>';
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
  function candidates(d, date) {
    if (!Array.isArray(d.candidates) || !Array.isArray(d.history)) return '<p class="dr-miss">这份复盘还没有连板候选和首板候选，下一个交易日收盘后生成。</p>';
    const days = d.history.map(h => h.date), at = days.includes(date) ? date : d.asof, i = days.indexOf(at), today = at === d.asof;
    const day = d.history.find(h => h.date === at) || { date: at, picks: [] };
    const nav = '<div class="dr-daynav" role="group" aria-label="选择信号日"><button type="button" data-day="' + esc(days[i + 1] || '') + '"' + (days[i + 1] ? '' : ' disabled') + '>前一日</button>' +
      '<label>信号日 <select data-day-select>' + (days.length ? days : [d.asof]).map(x => '<option value="' + esc(x) + '"' + (x === at ? ' selected' : '') + '>' + esc(x) + (x === d.asof ? '（最新）' : '') + '</option>').join('') + '</select></label>' +
      '<button type="button" data-day="' + esc(i > 0 ? days[i - 1] : '') + '"' + (i > 0 ? '' : ' disabled') + '>后一日</button></div>';
    const cols = d.candidates.filter(c => CAND[c.key]).map(c => {
      const rule = d.rules.find(r => r.key === c.key), f = rule ? rule.forward : null;
      return '<article class="dr-col"><header><h3>' + CAND[c.key][0] + '</h3><span>' + CAND[c.key][1] + '</span></header>' + candStats(c) +
        (today ? candToday(c, rule) : '<p class="dr-line">' + candTally(c.key, day) + '。</p>' + candPast(c.key, day, d.limit_version)) +
        '<p class="dr-src">' + (f && f.judged ? '留存以来已核对 ' + esc(f.judged) + ' 只，次日涨停 ' + esc(f.hits) + ' 只（' + share(f.hits / f.judged) + '）' + (f.unbuyable ? '，开盘就封住买不到 ' + esc(f.unbuyable) + ' 只' : '') + '。' : '留存从 ' + esc((f && f.since) || d.asof) + ' 开始，还没有到期的结果。') + '</p></article>';
    }).join('');
    const t0 = d.candidates[0] && d.candidates[0].test, days_n = t0 ? t0.days : null;
    const v2 = !!t0 && typeof d.limit_version === 'string' && Array.isArray(t0.range) && typeof d.candidates[0].train_to === 'string';
    return '<section class="dr-sec dr-final"><h3>明天的涨停候选<small>' + (today ? '截至 ' + esc(d.asof) + ' 收盘选出' : esc(at) + ' 收盘选出，事后核对') + '</small></h3>' +
      '<p class="dr-line">每天收盘后按模型打分各取前 5 只，只算涨跌幅限制 10% 的股票。打分是排序用的分数，不是涨停的概率。' + (v2 ? '规则在 2017–2024 年的数据上定版，下面的历史数字是之后只验过一次的留存段（' + esc(t0.range[0]) + ' 至 ' + esc(t0.range[1]) + '，' + esc(days_n) + ' 个交易日）的结果；当前模型只用 ' + esc(d.candidates[0].train_to) + ' 以前的信号拟合。每只股票后面的标签是按当天走势分的类型，不参与打分。' : '模型用 2021 年底以前的数据拟合，下面的历史数字是 2022 年以后' + (finite(days_n) ? ' ' + esc(days_n) + ' 个交易日' : '') + '的结果。') + '</p>' +
      nav + '<div class="dr-cols">' + cols + '</div>' + (today ? plan(d.plan) : '') +
      '<p class="dr-src">标“补记”的是当天任务之后才补写的记录（包括这两份名单上线时补算的此前 10 个交易日），选股只用到信号日收盘前的数据，统计里也算在内。' + (v2 ? '标“旧规则”的是换规则以前按旧模型选出的记录，不计入新规则的留存统计。' : '') + '</p>' +
      '<p class="dr-warning" role="note">猜中涨停不等于能赚钱：连板候选里分数高的多数次日开盘就封住，买不进去；首板候选大多买得到，但历史上按次日开盘买入扣成本后平均是亏的。这是按规则选出的记录，不是买入建议。</p></section>';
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
    let data = null, sort = 'daymean', date = null;
    const draw = () => { root.innerHTML = only ? candidates(data, date) : render(data, sort); };
    async function load() {
      root.innerHTML = '<p role="status">正在读取' + (only ? '涨停候选' : '每日复盘') + '…</p>';
      let res;
      try { res = await api.fetchResult('market/daily_review_latest.json'); } catch (_) { res = null; }
      data = valid(res?.data) ? res.data : null;
      if (data) draw(); else root.innerHTML = unavailable(res?.reason);
    }
    root.addEventListener('click', e => {
      if (e.target.closest('[data-reload]')) return load();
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
  if (typeof module !== 'undefined') module.exports = { valid, render, candidates, card, plan, unavailable, MIN_FORWARD };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('daily-review');
    if (host && G.LPPL) mount(host, G.LPPL);
    const picks = document.getElementById('limit-candidates');
    if (picks && G.LPPL) mount(picks, G.LPPL, true);
  });
})(typeof window !== 'undefined' ? window : globalThis);
