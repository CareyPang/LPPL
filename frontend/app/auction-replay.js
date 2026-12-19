/* Read-only, post-capture auction summaries. Local imports never leave this view. */
(function (G) {
  'use strict';
  const path = 'market/auction_latest.json';
  const metrics = {
    Auction_Spoof_Drop: '跨点回落', Auction_Commit_Slope: '竞价推升',
    Auction_Burn_Ratio: '成交占比', OBI_0925: '五档失衡',
  };
  const keys = Object.keys(metrics);
  const esc = text => String(text).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);
  const pct = n => Number.isFinite(n) ? (100 * n).toFixed(2) + '%' : '缺数';
  const dayInChina = ms => new Date(ms + 8 * 3600000).toISOString().slice(0, 10);

  // Compare six fractional digits. Date.parse alone rounds away sub-millisecond overruns.
  function clock(stamp, day) {
    if (typeof stamp !== 'string' || !stamp.startsWith(day + 'T')) return '';
    const m = /^(\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?\+08:00$/.exec(stamp.slice(11));
    if (!m || !Number.isFinite(Date.parse(stamp)) || dayInChina(Date.parse(stamp)) !== day) return '';
    return m[1] + '.' + (m[2] || '').padEnd(6, '0');
  }

  function stock(raw, date) {
    if (!raw || typeof raw.code !== 'string' || !/^\d{6}$/.test(raw.code)) {
      throw new Error('股票代码格式不符');
    }
    const sent = clock(raw.book_time, date), received = clock(raw.book_received, date);
    const reason = !sent ? '缺有效来源时间' : !received ? '缺有效接收时间' :
      sent > received ? '时序异常' :
      sent < '09:25:00.000000' || received > '09:25:05.000000' ? '超出定格窗口' : '';
    const r = {code: raw.code, name: typeof raw.name === 'string' ? raw.name.slice(0, 40) : '',
      sent, received, reason, count: 0};
    for (const key of keys) {
      const v = raw[key];
      const blocked = reason && key !== 'Auction_Spoof_Drop';
      const invalid = (key === 'OBI_0925' && Math.abs(v) > 1) || (key === 'Auction_Burn_Ratio' && v < 0);
      const flagged = Array.isArray(raw.missing) && raw.missing.includes(key);
      r[key] = !blocked && !flagged && !invalid && Number.isFinite(v) ? v : null;
      if (r[key] !== null) r.count++;
    }
    return r;
  }

  function parse(data, local = false, now = Date.now()) {
    if (!data || data.schema !== 'ortho.auction.v1' || !Array.isArray(data.stocks) ||
        !['sina', 'qq'].includes(data.source) || !['morning', 'close'].includes(data.phase)) {
      throw new Error('请使用 ortho.auction.v1 竞价摘要');
    }
    if (data.synthetic && !local) throw new Error('站点返回了测试数据，已拒绝显示');
    const day = data.trade_date;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || typeof day !== 'string' ||
        clock(data.asof, day) !== '09:25:05.000000') throw new Error('交易日或 09:25:05 截点无效');
    const generated = Date.parse(data.generated_at);
    if (!clock(data.generated_at, String(data.generated_at).slice(0,10)) ||
        generated < Date.parse(data.asof) || generated > now) throw new Error('生成时间无效或晚于本机时间');
    if (data.stocks.length !== data.universe_count || data.stocks.length > 320) {
      throw new Error('标的总数与明细不一致，或超过公开池上限');
    }
    const stocks = data.stocks.map(x => stock(x, day));
    if (new Set(stocks.map(x => x.code)).size !== stocks.length) throw new Error('摘要有重复代码');
    const covered = stocks.filter(r => r.count > 0).length;
    const complete = stocks.filter(r => r.count === keys.length).length;
    const counts = Object.fromEntries(keys.map(key => [key, stocks.filter(r => r[key] !== null).length]));
    return {day, generated, source: data.source === 'qq' ? '腾讯' : '新浪',
      phase: data.phase === 'close' ? '收盘归档' : '早间归档', local, synthetic: !!data.synthetic,
      stocks, counts, covered, complete,
      mismatch: covered !== data.coverage_count || complete !== data.complete_count ||
        keys.some(key => counts[key] !== data.factor_counts?.[key])};
  }

  function select(stocks, query, filter, sort) {
    const term = query.trim().toUpperCase();
    const rows = stocks.filter(r => (r.code.includes(term) || r.name.toUpperCase().includes(term)) &&
      (filter === 'full' ? r.count === keys.length : filter === 'partial' ? r.count < keys.length :
        filter === 'unstamped' ? !!r.reason : true));
    return rows.sort((a, b) => {
      if (keys.includes(sort) && a[sort] !== b[sort]) {
        if (a[sort] === null) return 1;
        if (b[sort] === null) return -1;
        return b[sort] - a[sort];
      }
      return a.code.localeCompare(b.code);
    });
  }

  function summary(s, now = Date.now()) {
    const n = s.stocks.length;
    const flags = [
      s.synthetic && '合成测试文件，仅供检查界面。',
      s.day < dayInChina(now) && '历史归档，保留原交易日。',
      s.mismatch && '汇总与明细不符，以下按逐行校验结果展示。',
      !s.covered && '本次没有可用指标。'
    ].filter(Boolean);
    const pairs = [[s.covered, '至少一项有效'], [s.complete, '四项齐全']];
    return (flags.length ? '<p class="warnl">' + flags.join(' ') + '</p>' : '') +
      '<div class="aq-strip">' + pairs.map(([v, label]) =>
        '<div><small>' + label + '</small><strong>' + v + ' / ' + n + '</strong>' +
        '<span>' + (n ? pct(v / n) : '无标的') + '</span></div>').join('') +
      keys.map(k => '<div><small>' + metrics[k] + '有效</small><strong>' + s.counts[k] +
        '</strong><span>只</span></div>').join('') + '</div>' +
      '<p class="note">定格 ' + s.day + ' 09:25:05 · 生成 ' +
      new Date(s.generated + 8 * 3600000).toISOString().slice(0, 19).replace('T', ' ') +
      ' · ' + s.source + ' Level-1 · ' + s.phase + '</p>';
  }

  function render(rows) {
    if (!rows.length) return '<p class="note">没有符合筛选条件的标的。</p>';
    return '<div class="table-scroll" tabindex="0" role="region" aria-label="竞价指标明细">' +
      '<table><thead><tr><th scope="col">名称 / 代码</th>' +
      keys.map(k => '<th scope="col">' + metrics[k] + '</th>').join('') +
      '<th scope="col">来源 / 接收时间</th></tr></thead><tbody>' +
      rows.map(r => '<tr><th scope="row">' + (esc(r.name) || '未提供名称') +
        '<small>' + r.code + '</small></th>' +
        keys.map(k => '<td data-label="' + metrics[k] + '"' + (r[k] === null ? ' class="aq-gap"' : '') + '>' +
          pct(r[k]) + '</td>').join('') +
        '<td class="aq-time">' + (r.reason ? '<b>' + r.reason + '</b>' : '') +
        '<span>源 ' + (r.sent || '缺失') + '</span><span>收 ' + (r.received || '缺失') + '</span></td></tr>').join('') +
      '</tbody></table></div>';
  }

  function mount(root, api) {
    const byId = suffix => document.getElementById('auction-' + suffix);
    const source = byId('source'), status = byId('status'), file = byId('file');
    const tools = root.querySelector('.aq-tools'), list = byId('list');
    const search = byId('search'), filter = byId('filter'), order = byId('sort');
    let current, published, attempt = 0, loaded = 0, pending = false;
    function drawList() {
      if (!current) return;
      const rows = select(current.stocks, search.value, filter.value, order.value);
      byId('count').textContent = rows.length + ' / ' + current.stocks.length + ' 只';
      list.innerHTML = render(rows);
    }
    function show(data) {
      if (current?.local !== data.local || data.local || current?.day !== data.day) {
        search.value = ''; filter.value = 'all'; order.value = 'code';
      }
      current = data;
      source.textContent = (data.local ? '本地文件' : '站点摘要') + ' · 北京时间';
      byId('site').textContent = data.local ? '返回站点摘要' : '刷新站点摘要';
      status.textContent = data.day + '　' + (data.synthetic ? '测试样本' : data.phase);
      byId('summary').innerHTML = summary(data);
      tools.hidden = !data.stocks.length;
      drawList();
    }
    function problem(text) {
      status.textContent = text + (current ? '。保留 ' + current.day + ' 的已读记录。' : '。');
    }
    async function refresh() {
      const id = ++attempt;
      loaded = Date.now(); pending = true;
      status.textContent = '读取站点竞价摘要…';
      try {
        const result = await api.fetchResult(path);
        if (id !== attempt) return;
        if (!result?.data) {
          problem(result?.reason === 'unpublished' || result?.reason === 'empty' ?
            '尚无已发布的竞价记录，可导入本机生成的 latest.json' : '暂时无法读取站点摘要，请稍后重试');
          return;
        }
        const parsed = parse(result.data);
        if (published && (parsed.day < published.day || (parsed.day === published.day &&
          (parsed.generated < published.generated || (published.phase === '收盘归档' && parsed.phase !== published.phase))))) {
          problem('站点返回较早的版本');
          return;
        }
        published = parsed;
        show(parsed);
      } catch (e) {
        if (id === attempt) problem('站点摘要未通过校验，请核对文件格式和本机时钟');
      } finally {
        if (id === attempt) pending = false;
      }
    }
    async function importFile() {
      const chosen = file.files[0];
      if (!chosen) return;
      file.value = '';
      const id = ++attempt;
      pending = true;
      try {
        if (chosen.size > 2 * 1024 * 1024) throw new Error('文件超过 2 MB');
        const text = await chosen.text();
        if (id !== attempt) return;
        show(parse(JSON.parse(text.replace(/^\uFEFF/, '')), true));
      } catch (e) {
        if (id === attempt) problem('导入失败，请选择不超过 2 MB 的 ortho.auction.v1 竞价摘要');
      } finally {
        if (id === attempt) pending = false;
      }
    }
    byId('import').addEventListener('click', () => file.click());
    file.addEventListener('change', importFile);
    byId('site').addEventListener('click', () => {
      if (current?.local) {
        ++attempt;
        current = null;
        tools.hidden = true;
        list.replaceChildren();
        byId('summary').replaceChildren();
        source.textContent = '站点摘要 · 北京时间';
        byId('site').textContent = '刷新站点摘要';
        search.value = '';
        if (published) show(published);
      }
      refresh();
    });
    search.addEventListener('input', drawList);
    order.addEventListener('change', drawList);
    filter.addEventListener('change', drawList);
    function onVisible() {
      if (!document.hidden && root.getClientRects().length && !current?.local &&
          !pending && Date.now() - loaded >= 60000) refresh();
    }
    G.addEventListener('hashchange', onVisible);
    document.addEventListener('visibilitychange', onVisible);
    if (G.IntersectionObserver) new IntersectionObserver(onVisible).observe(root);
    onVisible();
  }

  if (typeof module !== 'undefined') module.exports = {parse, select, summary, render, clock};
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', () => {
    const root = document.getElementById('auction-replay');
    if (root) mount(root, G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
