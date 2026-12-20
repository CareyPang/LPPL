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
    const head = '<b>留存记录</b>（自 ' + esc(f.since) + '）：选出 ' + esc(f.picked) + ' 只，买不到 ' + esc(f.unbuyable) +
      ' 只，持有 ' + esc(main) + ' 日已出结果 ' + esc(f.completed) + ' 笔';
    if (f.completed < MIN_FORWARD) return '<p class="sp-line">' + head + '。不足 ' + MIN_FORWARD + ' 笔，暂不显示胜率。</p>';
    return '<p class="sp-line">' + head + '，扣成本后胜率 ' + share(f.win_rate_net) + '，平均 <span class="' +
      tone(f.mean_net) + '">' + pct(f.mean_net) + '</span>。</p>';
  }
  const link = (code, name) => '<a href="stock.html?code=' + encodeURIComponent(code) + '">' + esc(name || code) +
    '</a> <small>' + esc(code) + '</small>';
  function picks(rule) {
    if (!rule.picks.length) return '<p class="sp-empty">当天没有符合条件的股票。</p>';
    const rows = rule.picks.map(p => '<tr><td>' + link(p.code, p.name) + '</td><td>' + esc(p.industry || '—') +
      '</td><td class="r">' + (finite(p.close) ? p.close.toFixed(2) : '—') + '</td><td class="r ' + tone(p.pct) + '">' +
      (finite(p.pct) ? pct(p.pct / 100) : '—') + '</td><td class="r">' +
      (rule.key === 'A' ? (p.sealed ? '封住' : '炸板') + ' · 昨 ' + esc(p.prev_streak) + ' 板'
        : rule.key === 'C' ? '此前 ' + esc(p.prev_streak) + ' 连板' : rule.key === 'D' ? '重新涨停' : '回到 10 日线') +
      '</td></tr>').join('');
    return '<div class="sp-scroll"><table><thead><tr><th>股票</th><th>行业</th><th class="r">收盘</th><th class="r">当日涨跌</th><th class="r">状态</th></tr></thead><tbody>' +
      rows + '</tbody></table></div>';
  }
  function recent(rule) {
    if (!rule.recent.length) return '';
    const rows = rule.recent.slice().reverse().map(r => '<tr><td>' + esc(r.signal_date) + '</td><td>' + link(r.code, r.name) +
      '</td><td>' + esc(r.status || '待回填') + '</td><td class="r">' + (finite(r.entry_price) ? r.entry_price.toFixed(2) : '—') +
      '</td>' + ['r1', 'r3', 'r5'].map(k => '<td class="r ' + tone(r[k]) + '">' + (finite(r[k]) ? pct(r[k]) : '—') + '</td>').join('') +
      '</tr>').join('');
    return '<details><summary>此前选出的记录（最近 ' + rule.recent.length + ' 条，未扣成本）</summary><div class="sp-scroll"><table><thead><tr>' +
      '<th>信号日</th><th>股票</th><th>状态</th><th class="r">买入价</th><th class="r">1 日</th><th class="r">3 日</th><th class="r">5 日</th>' +
      '</tr></thead><tbody>' + rows + '</tbody></table></div></details>';
  }
  function card(rule) {
    return '<article class="sp-card" data-rule="' + esc(rule.key) + '"><header><h4>' + esc(rule.key) + '　' + esc(rule.name) + '</h4>' +
      verdict(rule.backtest) + '<span class="sp-count">当天 ' + rule.picks.length + ' 只</span></header>' +
      '<p class="sp-def">' + esc(rule.signal) + '。买入：' + esc(rule.entry) + '；卖出：' + esc(rule.exit) + '。</p>' +
      '<p class="sp-src">说法来源：' + esc(rule.source) + '（不是本人原话）</p>' +
      backtest(rule.backtest) + forward(rule.forward, rule.main) + picks(rule) + recent(rule) + '</article>';
  }
  function render(data) {
    return '<h3>四种短线买点：按规则选出的记录</h3>' +
      '<p class="sp-asof">截至 ' + esc(data.asof) + ' 收盘 · 规则版本 ' + esc(data.version) + '</p>' +
      '<p class="sp-warning" role="note">' + esc(data.note) + '</p>' +
      '<div class="sp-grid">' + data.rules.map(card).join('') + '</div>';
  }
  function unavailable(reason) {
    return '<h3>四种短线买点：按规则选出的记录</h3><p class="sp-warning" role="status">' +
      (reason === 'unpublished' ? '选股记录尚未发布。每个交易日收盘后生成第一份。' : '选股记录暂时读取不到，请稍后重新读取。') +
      '</p><p><button type="button" data-reload>重新读取</button></p>';
  }
  function mount(root, api) {
    async function load() {
      root.innerHTML = '<p role="status">正在读取按规则选出的记录…</p>';
      let res;
      try { res = await api.fetchResult('market/style_picks_latest.json'); } catch (_) { res = null; }
      root.innerHTML = valid(res?.data) ? render(res.data) : unavailable(res?.reason);
    }
    root.addEventListener('click', e => { if (e.target.closest('[data-reload]')) load(); });
    load();
    return load;
  }
  if (typeof module !== 'undefined') module.exports = { valid, render, unavailable, forward, MIN_FORWARD };
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const host = document.getElementById('style-picks');
    if (host && G.LPPL) mount(host, G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
