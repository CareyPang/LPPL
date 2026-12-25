/* 四种短线买点：按已发布的规则记录展示。选股、回测结论和留存结果都来自生产者，页面不重算。 */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
  const finite = Number.isFinite;
  const pct = (v, digits = 2) => finite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(digits) + '%' : '—';
  const share = v => finite(v) ? (v * 100).toFixed(1) + '%' : '—';
  const tone = v => !finite(v) || v === 0 ? '' : v > 0 ? 'sp-red' : 'sp-green';
  const MIN_FORWARD = 20;

  function valid(data) {
    return data?.schema === 'style_picks_v1' && typeof data.asof === 'string' && Array.isArray(data.rules) &&
      data.rules.every(r => r && r.key && r.name && r.backtest && r.forward && Array.isArray(r.picks) && Array.isArray(r.recent));
  }
  function verdict(b) {
    return b.passed === true ? '<span class="sp-tag" data-tone="ok">检验通过</span>'
      : '<span class="sp-tag" data-tone="warn">检验未通过</span>';
  }
  function backtest(b) {
    const range = Array.isArray(b.range) ? esc(b.range[0].slice(0, 7)) + ' 至 ' + esc(b.range[1].slice(0, 7)) : '';
    return '<p class="sp-line"><b>历史回测</b>（' + range + '，' + esc(Number(b.trades).toLocaleString('en-US')) + ' 笔）：' +
      '相对当天全市场中位数 <span class="' + tone(b.excess_mean) + '">' + pct(b.excess_mean) + '</span>，' +
      '扣 0.3% 成本后当日均值 <span class="' + tone(b.net_mean) + '">' + pct(b.net_mean) + '</span>，' +
      '单笔扣成本后胜率 ' + share(b.win_rate_net) + '。结论：' + esc(b.verdict) + '。</p>';
  }
  function forward(f, main) {
    if (!f.picked) return '<p class="sp-line"><b>留存记录</b>：还没有选出过股票。</p>';
    const head = '<b>留存记录</b>（自 ' + esc(f.since) + '）：选出 ' + esc(f.picked) + ' 只' + (f.late ? '（其中 ' + esc(f.late) + ' 只是任务漏跑后补记的）' : '') + '，买不到 ' + esc(f.unbuyable) +
      ' 只，持有 ' + esc(main) + ' 日已出结果 ' + esc(f.completed) + ' 笔';
    if (f.completed < MIN_FORWARD) return '<p class="sp-line">' + head + '。不足 ' + MIN_FORWARD + ' 笔，暂不显示胜率。</p>';
    return '<p class="sp-line">' + head + '，扣成本后胜率 ' + share(f.win_rate_net) + '，平均 <span class="' +
      tone(f.mean_net) + '">' + pct(f.mean_net) + '</span>。</p>';
  }
  const link = (code, name) => '<a href="stock.html?code=' + encodeURIComponent(code) + '">' + esc(name || code) +
    '</a> <small>' + esc(code) + '</small>';
  function yi(v) {
    if (!finite(v)) return '—';
    const a = Math.abs(v), sign = v < 0 ? '−' : '';
    return sign + (a >= 1e8 ? (a / 1e8).toFixed(2) + ' 亿' : (a / 1e4).toFixed(0) + ' 万');
  }
  const hm = t => typeof t === 'string' && t ? esc(t.slice(0, 5)) : '—';
  function status(rule, p) {
    return rule.key === 'A' ? (p.sealed ? '封住' : '炸板') + ' · 昨 ' + esc(p.prev_streak) + ' 板'
      : rule.key === 'C' ? '此前 ' + esc(p.prev_streak) + ' 连板' : rule.key === 'D' ? '重新涨停' : '回到 10 日线';
  }
  const INDUSTRY_FULL = {
    '农产品加': '农产品加工', '家电零部': '家电零部件', '房地产开': '房地产开发',
    '摩托车及': '摩托车及其他', '汽车零部': '汽车零部件', '炼化及贸': '炼化及贸易',
    '自动化设': '自动化设备', '计算机设': '计算机设备', '调味发酵': '调味发酵品'
  };
  const fullIndustry = v => (v && INDUSTRY_FULL[v]) || v;
  function sameIndustry(c) {
    return finite(c.industry_sealed) && c.industry ? '同行业（' + esc(fullIndustry(c.industry)) + '）当天涨停 ' + esc(c.industry_sealed) + ' 只。' : '';
  }
  function reasonBlock(c) {
    if (!c || !c.pool) return '<p class="sp-miss">当天不在涨停或炸板名单里，数据源没有给涨停原因。</p>';
    if (!c.reason || !c.reason.length) {
      return '<p class="sp-miss">当天' + esc(c.pool) + '，数据源只给收盘封住的股票标原因。' + sameIndustry(c) + '</p>';
    }
    const rows = (c.themes || []).map(t => '<li><b>' + esc(t.tag) + '</b>：' +
      (t.n > 1 ? '当天 ' + esc(t.n) + ' 只涨停带这个标签' + (t.peers && t.peers.length ? '（另有 ' + t.peers.map(esc).join('、') + '）' : '')
        : '当天只有它一只') + '</li>').join('');
    return '<ul class="sp-list">' + rows + '</ul>' + (sameIndustry(c) ? '<p class="sp-line">' + sameIndustry(c) + '</p>' : '');
  }
  function fundBlock(c, day) {
    if (!c) return '<p class="sp-miss">没有当天的封板和龙虎榜数据。</p>';
    const items = [];
    if (c.pool) {
      items.push(['几天几板', finite(c.days) && finite(c.boards) ? esc(c.days) + ' 天 ' + esc(c.boards) + ' 板' : '—']);
      items.push(['首次封板', hm(c.first_seal)]);
      if (c.pool === '涨停') items.push(['最后封板', hm(c.last_seal)]);
      items.push(['开板次数', finite(c.break_times) ? esc(c.break_times) + ' 次' : '—']);
      if (c.pool === '涨停') {
        items.push(['封单金额', yi(c.seal_fund)]);
        items.push(['封单 ÷ 成交额', finite(c.seal_ratio) ? share(c.seal_ratio) +
          (day && finite(day.seal_ratio_median) ? '（当天涨停股中位数 ' + share(day.seal_ratio_median) + '）' : '') : '—']);
      }
      items.push(['成交额', yi(c.amount)]);
      items.push(['换手率', finite(c.turnover) ? c.turnover.toFixed(1) + '%' : '—']);
    }
    if (finite(c.hot_ths) || finite(c.hot_eastmoney)) {
      items.push(['人气榜名次（' + (typeof c.hot_at === 'string' && c.hot_at ? '北京时间 ' + esc(c.hot_at) + ' 采集' : '采集时间未知') + '，不是收盘时点）', [finite(c.hot_ths) ? '同花顺第 ' + esc(c.hot_ths) : '', finite(c.hot_eastmoney) ? '东方财富第 ' + esc(c.hot_eastmoney) : ''].filter(Boolean).join('，')]);
    }
    let lhb = '<p class="sp-miss">' + (day && day.lhb ? '当天没有上龙虎榜。' : '当天的龙虎榜数据没有取到。') + '</p>';
    if (c.lhb) {
      const named = (c.lhb.named || []).map(n => esc(n.alias) + (n.side === 'in' ? ' 买 ' : ' 卖 ') + yi(n.amount)).join('；');
      lhb = '<p class="sp-line">' + (c.lhb.list === 'multi' ? '龙虎榜（多日累计榜，金额是几天合计）' : '龙虎榜（当日榜）') + '：上榜席位买入 ' + yi(c.lhb.buy) + '，卖出 ' + yi(c.lhb.sell) + '，净额 <span class="' + tone(c.lhb.net) + '">' + yi(c.lhb.net) +
        '</span>；其中机构净额 <span class="' + tone(c.lhb.inst_net) + '">' + yi(c.lhb.inst_net) + '</span>。' +
        (named ? '<br>有别名的席位：' + named + '。' : '没有带别名的游资席位。') + '</p>';
    }
    return (items.length ? '<dl class="sp-kv">' + items.map(([k, v]) => '<div><dt>' + k + '</dt><dd>' + v + '</dd></div>').join('') + '</dl>' : '') + lhb;
  }
  function picks(rule, day) {
    if (!rule.picks.length) return '<p class="sp-empty">当天没有符合条件的股票。</p>';
    return '<div class="sp-cards">' + rule.picks.map(p => '<article class="sp-card"><header><strong>' + link(p.code, p.name) + '</strong>' +
      '<span>' + esc(p.industry || '—') + '</span><span>收盘 ' + (finite(p.close) ? p.close.toFixed(2) : '—') + '</span>' +
      '<span class="' + tone(p.pct) + '">' + (finite(p.pct) ? pct(p.pct / 100) : '—') + '</span><span>' + status(rule, p) + '</span></header>' +
      '<div class="sp-two"><section><h6>涨停原因和同题材</h6>' + reasonBlock(p.context) + '</section>' +
      '<section><h6>封板和资金</h6>' + fundBlock(p.context, day) + '</section></div></article>').join('') + '</div>';
  }
  function dayThemes(data) {
    const day = data.day;
    if (!day) return '<p class="sp-miss">当天的涨停原因和封板数据没有取到，下面只有规则选出的名单。</p>';
    const rows = (day.themes || []).map(t => '<tr><td>' + esc(t.tag) + '</td><td class="r">' + esc(t.n) + '</td><td class="sp-wrap">' + (t.names || []).map(esc).join('、') + '</td></tr>').join('');
    return '<section class="sp-day"><h4>当天涨停按原因归类</h4><p class="sp-line">涨停 ' + esc(day.sealed) + ' 只，炸板 ' + esc(day.broken) + ' 只' +
      (finite(day.break_rate) ? '，炸板率 ' + share(day.break_rate) : '') + '。一只股票可以带多个标签，所以各行相加会超过涨停总数。</p>' +
      (rows ? '<div class="sp-scroll"><table><thead><tr><th>原因标签</th><th class="r">涨停只数</th><th>股票</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
        : '<p class="sp-empty">当天没有两只以上涨停共用的原因标签。</p>') +
      (data.context_note ? '<p class="sp-src">' + esc(data.context_note) + '</p>' : '') + '</section>';
  }
  function recent(rule) {
    if (!rule.recent.length) return '';
    const rows = rule.recent.slice().reverse().map(r => '<tr><td>' + esc(r.signal_date) + '</td><td>' + link(r.code, r.name) +
      '</td><td>' + esc(r.status || '待回填') + '</td><td class="r">' + (finite(r.entry_price) ? r.entry_price.toFixed(2) : '—') +
      '</td>' + ['r1', 'r3', 'r5'].map(k => '<td class="r ' + tone(r[k]) + '">' + (finite(r[k]) ? pct(r[k]) : '—') + '</td>').join('') +
      '</tr>').join('');
    return '<div class="sp-scroll"><table><thead><tr>' +
      '<th>信号日</th><th>股票</th><th>状态</th><th class="r">买入价</th><th class="r">1 日</th><th class="r">3 日</th><th class="r">5 日</th>' +
      '</tr></thead><tbody>' + rows + '</tbody></table></div>';
  }
  function fwdCell(f) {
    if (!f.picked) return '还没有记录';
    if (f.completed < MIN_FORWARD) return '已出结果 ' + esc(f.completed) + ' 笔，不足 ' + MIN_FORWARD + ' 笔';
    return share(f.win_rate_net) + '（' + esc(f.completed) + ' 笔，平均 <span class="' + tone(f.mean_net) + '">' + pct(f.mean_net) + '</span>）';
  }
  function compare(rules, active) {
    const rows = rules.map(r => '<tr data-rule="' + esc(r.key) + '"' + (r.key === active ? ' aria-current="true"' : '') + '>' +
      '<td><button type="button" data-pick="' + esc(r.key) + '" aria-pressed="' + (r.key === active) + '">' + esc(r.key) + '　' + esc(r.name) + '</button></td>' +
      '<td>' + esc(r.entry) + ' → ' + esc(r.exit) + '</td>' +
      '<td class="r ' + tone(r.backtest.excess_mean) + '">' + pct(r.backtest.excess_mean) + '</td>' +
      '<td class="r ' + tone(r.backtest.net_mean) + '">' + pct(r.backtest.net_mean) + '</td>' +
      '<td class="r">' + share(r.backtest.win_rate_net) + '</td>' +
      '<td>' + verdict(r.backtest) + ' ' + esc(r.backtest.verdict) + '</td>' +
      '<td>' + fwdCell(r.forward) + '</td>' +
      '<td class="r">' + r.picks.length + '</td></tr>').join('');
    return '<div class="sp-scroll"><table class="sp-compare"><thead><tr><th>风格</th><th>买入 → 卖出</th>' +
      '<th class="r">回测：相对全市场</th><th class="r">回测：扣成本后</th><th class="r">回测胜率</th><th>检验结论</th>' +
      '<th>留存以来胜率</th><th class="r">当天选出</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }
  function detail(rule, day) {
    return '<article class="sp-detail" data-rule="' + esc(rule.key) + '"><header><h4>' + esc(rule.key) + '　' + esc(rule.name) + '</h4>' +
      verdict(rule.backtest) + '</header>' +
      '<p class="sp-def">' + esc(rule.signal) + '。买入：' + esc(rule.entry) + '；卖出：' + esc(rule.exit) + '。</p>' +
      '<p class="sp-src">说法来源：' + esc(rule.source) + '（不是本人原话）</p>' +
      backtest(rule.backtest) + forward(rule.forward, rule.main) +
      '<section class="sp-block"><h5>当天选出（' + rule.picks.length + ' 只）</h5>' + picks(rule, day) + '</section>' +
      '<section class="sp-block"><h5>此前选出的记录（最近 ' + rule.recent.length + ' 条，未扣成本）</h5>' +
      (recent(rule) || '<p class="sp-empty">还没有此前的记录。</p>') + '</section></article>';
  }
  function render(data, active) {
    const rule = data.rules.find(r => r.key === active) || data.rules[0];
    return '<p class="sp-asof">截至 ' + esc(data.asof) + ' 收盘 · 规则版本 ' + esc(data.version) + '</p>' +
      '<p class="sp-warning" role="note">' + esc(data.note) + '</p>' +
      compare(data.rules, rule ? rule.key : '') + dayThemes(data) + (rule ? detail(rule, data.day) : '');
  }
  function unavailable(reason) {
    return '<p class="sp-warning" role="status">' +
      (reason === 'unpublished' ? '选股记录尚未发布。每个交易日收盘后生成第一份。' : '选股记录暂时读取不到，请稍后重新读取。') +
      '</p><p><button type="button" data-reload>重新读取</button></p>';
  }
  function mount(root, api) {
    let data = null, active = '';
    const draw = () => { root.innerHTML = render(data, active); };
    async function load() {
      root.innerHTML = '<p role="status">正在读取按规则选出的记录…</p>';
      let res;
      try { res = await api.fetchResult('market/style_picks_latest.json'); } catch (_) { res = null; }
      data = valid(res?.data) ? res.data : null;
      if (data) draw(); else root.innerHTML = unavailable(res?.reason);
    }
    root.addEventListener('click', e => {
      if (e.target.closest('[data-reload]')) return load();
      const pick = e.target.closest('[data-pick]');
      if (pick && data) { active = pick.dataset.pick; draw(); }
    });
    load();
    return load;
  }
  if (typeof module !== 'undefined') module.exports = { valid, render, unavailable, forward, MIN_FORWARD };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('style-picks');
    if (host && G.LPPL) mount(host, G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
