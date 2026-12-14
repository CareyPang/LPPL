const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const V = require('../app/price-digits.js');
const DATA = require('./fixtures/digits_latest.json');

const BANNED = /买入|卖出|抄底|逃顶|见顶信号|见底|止损|止盈|概率/;

test('status text states what happened and at which price', () => {
  const e = { side: 'top', status: 'warn', confirm_date: '2026-12-04', line: 12.3 };
  assert.equal(V.statusText(e), '12-04 放量跌破 12.30');
  assert.equal(V.statusText({ side: 'top', status: 'void', void_date: '2026-12-03' }), '12-03 已被突破');
  assert.equal(V.statusText({ side: 'bottom', status: 'waiting', line: 8.1, days_left: 3 }), '等待放量突破 8.10，观察期还剩 3 个交易日');
  assert.equal(V.statusText({ side: 'bottom', status: 'void', void_date: '2026-12-01' }), '12-01 跌破，不算');
  assert.equal(V.statusText({ side: 'bottom', status: 'x' }), '—');
});

test('panels list stocks by status and keep broken bottoms out of the industry line', () => {
  const top = V.panelHtml(DATA, 'top', V.defaultFilter(DATA, 'top'));
  assert.match(top, /行业集体新高报警/);
  assert.match(top, /半导体（电子）：\d+ 只里 \d+ 只创 60 日新高，占 [\d.]+%，其中 \d+ 只的最高价是对子等形态/);
  assert.match(top, /接近报警线/);
  assert.match(top, /此前的行业集体新高记录/);
  assert.match(top, /五种数字形态与普通数字的结果没有稳定差别/);
  const bottom = V.panelHtml(DATA, 'bottom', 'void');
  assert.match(bottom, /跌破，不算/);
  assert.match(bottom, /未跑赢市场/);
  assert.doesNotMatch(bottom, /行业集体新高报警/);
  assert.match(V.tableHtml(DATA, 'bottom', 'broke_out'), /href="stock\.html\?code=\d{6}"/);
  assert.match(V.industryHtml(DATA, 'bottom'), /不含已跌破的/);
  assert.equal(V.tableHtml({ tops: [] }, 'top', 'warn'), '<p class="note">这一类目前没有记录。</p>');
  assert.doesNotMatch(top + bottom, BANNED);
});

test('alert rows open the list of stocks at new highs; concept boards are a dated record only', () => {
  const row = { date: '2026-07-01', l1: '电子', l2: '半导体', n: 175, new_high: 3, share_pct: 52.5, pattern_tops: 1, level: 'alert', high_names: ['甲', '乙'] };
  assert.match(V.namesHtml(row), /<summary>创新高的 3 只<\/summary><p class="note">甲、乙 等 3 只<\/p>/);
  assert.equal(V.namesHtml({ new_high: 2 }), '');
  assert.match(V.historyHtml({ alert_history: [row] }), /<th>名单<\/th>[\s\S]*创新高的 3 只/);
  const html = V.conceptHtml({ concepts: { snapshot: '2026-12-07',
    today: [{ concept: '光模块', n: 139, new_high: 50, share_pct: 36 }],
    history: [{ date: '2026-07-01', concept: '存储芯片', n: 204, new_high: 88, share_pct: 43.1, pattern_tops: 22, high_names: ['丙'] }] } });
  assert.match(html, /2026-12-07 的成分名单/);
  assert.match(html, /光模块 139 只里 50 只（36\.0%）/);
  assert.match(html, /不是当时的名单，也没有做过回测，只作记录，不报警/);
  assert.match(html, /存储芯片<\/td><td class="r">204/);
  assert.doesNotMatch(html, /digits-alert/);
  assert.doesNotMatch(html, BANNED);
  assert.equal(V.conceptHtml({}), '');
});

test('concept boards are ranked by how many members are on the list, with the market share as reference', () => {
  const concepts = { snapshot: '2026-12-07', boards: 408, market_pct: { top: 1.1, bottom: 8.0 },
    top: [{ concept: '人工智能', count: 7, today: 2, n: 733, share_pct: 1.0, names: ['甲', '乙', '丙', '丁', '戊', '己', '庚'] }],
    bottom: [{ concept: '锂电池概念', count: 42, today: 0, n: 419, share_pct: 10.0, names: ['辛'] }] };
  const top = V.conceptRankHtml({ concepts }, 'top');
  assert.match(top, /对子顶最多的概念板块<\/strong>（408 个概念按名单上的只数排名，不含已被突破的；成分是 2026-12-07 的名单）/);
  assert.match(top, /全部股票里这个占比是 1\.1%/);
  assert.match(top, /<td>人工智能<\/td><td class="r m">7<\/td><td class="r m">2<\/td><td class="r m">733<\/td><td class="r m">1\.0%<\/td><td>甲、乙、丙、丁、戊、己 等<\/td>/);
  assert.match(top, /不是当时的名单，没有做过回测，只作记录，不报警/);
  assert.match(V.conceptRankHtml({ concepts }, 'bottom'), /对子底最多的概念板块[\s\S]*不含已跌破的[\s\S]*锂电池概念/);
  assert.match(V.panelHtml({ asof: '2026-12-07', params: { top: {}, bottom: {} }, evidence: {}, concepts }, 'top', 'watch'), /对子顶最多的概念板块/);
  assert.equal(V.conceptRankHtml({}, 'top'), '');
  assert.doesNotMatch(top, /digits-alert/);
  assert.doesNotMatch(top, BANNED);
});

test('no alert day says so instead of showing an empty box', () => {
  const html = V.alertHtml({ asof: '2026-12-07', alerts: [], evidence: {} });
  assert.match(html, /没有行业达到集体新高报警线/);
  assert.doesNotMatch(html, /digits-alert/);
});

test('market.html wires the section through LPPL.digits with a descriptive badge', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
  assert.match(html, /id="s-digits"[\s\S]{0,300}data-evidence-level="descriptive"/);
  assert.match(html, /data-digits-side="top"[\s\S]{0,200}data-digits-side="bottom"/);
  assert.match(html, /LPPL\.digits\(\)\.then\(renderDigits\)/);
  assert.match(html, /<script src="app\/price-digits\.js"><\/script>/);
  const nav = fs.readFileSync(path.join(__dirname, '..', 'app', 'od-nav.js'), 'utf8');
  assert.match(nav, /'s-digits'/);
});

test('the default view lists every status so no stock is hidden behind a status button', () => {
  for (const side of ['top', 'bottom']) {
    assert.equal(V.defaultFilter(DATA, side), 'all');
    const rows = side === 'top' ? DATA.tops : DATA.bottoms;
    const html = V.panelHtml(DATA, side, 'all');
    assert.equal((html.match(/data-digits-key=/g) || []).length, Math.min(rows.length, 1500));
    assert.equal(V.counts(DATA, side).all, rows.length);
    assert.match(html, /data-digits-find/);
    assert.match(html, /保留天数：带“(新高|新低)”或“CCI”标记的保留最近 \d+ 个交易日/);
  }
});

test('the expanded chart marks the bar of the event and returns where to scroll', () => {
  const bars = Array.from({ length: 300 }, (_, i) => {
    const d = new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10);
    return { t: d, o: 10 + i * 0.01, h: 10.2 + i * 0.01, l: 9.9 + i * 0.01, c: 10.1 + i * 0.01 };
  });
  const e = { side: 'bottom', code: '000753', name: '漳州发展', date: bars[280].t, confirm_date: bars[285].t, void_date: null };
  const c = V.chartHtml(bars, e);
  assert.equal((c.html.match(/<g class="k-/g) || []).length, 250);
  assert.equal(c.x, (280 - 50) * 8 + 4);
  assert.match(c.html, /的对子底 K 线，横线是它的最高价 13\.00/);
  assert.match(c.html, /放量突破/);
  assert.match(c.html, /前复权/);
  assert.doesNotMatch(c.html, BANNED);
  const missing = V.chartHtml(bars, Object.assign({}, e, { date: '2020-01-01' }));
  assert.equal(missing.x, null);
  assert.match(missing.html, /画不出位置/);
  assert.match(V.tableHtml(DATA, 'bottom', 'all'), /class="digits-row"[^>]*data-digits-id="\d{6}\|\d{4}-\d\d-\d\d"/);
});

test('day-high section lists same-day highs without the new-high condition and warns on industry-wide spikes', () => {
  const html = V.dayHighHtml(DATA);
  assert.match(html, /当日最高价对子（不要求新高）/);
  assert.match(html, /集体冲高回落警告（2026-12-10）/);
  assert.match(html, /其中 71 只的最高价是对子等形态或整数/);
  assert.match(html, /中芯国际 134\.88/);
  assert.match(html, /<td>整数<\/td>/);
  assert.match(html, /最高价是不是对子没有带来差别/);
  assert.match(V.panelHtml(DATA, 'top', 'all'), /digits-dayhigh/);
  assert.doesNotMatch(V.panelHtml(DATA, 'bottom', 'all'), /digits-dayhigh/);
  assert.equal(V.dayHighHtml({}), '');
  assert.match(V.dayHighHtml({ asof: '2026-12-10', day_high: { asof: '2026-12-10', stocks: 10, pattern: 0, both: 0, items: [], alerts: [], history: [] } }), /没有行业达到集体冲高回落警告线（行业内冲高回落的股票占比 ≥ 30%）/);
  assert.doesNotMatch(html, BANNED);
});

test('tech industries are merged into one warning line; other industries keep their own lines', () => {
  const html = V.dayHighHtml(DATA);
  assert.match(html, /科技股集体冲高回落警告（2026-12-10）/);
  assert.match(html, /科技（电子、计算机、通信）：953 只里 317 只冲高回落，占 33\.3%。分行业：电子化学品Ⅱ 80\.6%，半导体 73\.8%/);
  assert.match(html, /方向不一致/);
  assert.doesNotMatch(html, /半导体（电子）：/);
  assert.match(html, /此前的科技股集体冲高回落记录/);
  const day = Object.assign({}, DATA.day_high, { tech_alert: null, tech_history: [] });
  const plain = V.dayHighHtml(Object.assign({}, DATA, { day_high: day }));
  assert.match(plain, /半导体（电子）：183 只里 135 只冲高回落/);
  assert.doesNotMatch(plain, /科技股集体/);
  const mixed = V.dayHighHtml(Object.assign({}, DATA, { day_high: Object.assign({}, DATA.day_high, { alerts: DATA.day_high.alerts.concat([{ date: '2026-12-10', l1: '食品饮料', l2: '白酒Ⅱ', n: 20, spike: 8, share_pct: 40, pattern: 0 }]) }) }));
  assert.match(mixed, /其他行业集体冲高回落警告[\s\S]*白酒Ⅱ（食品饮料）：20 只里 8 只冲高回落/);
  assert.doesNotMatch(html, BANNED);
});

test('new-high and CCI are optional filters; the default list needs neither, and search runs before the row cap', () => {
  const rows = [
    { side: 'top', code: '601888', name: '中国中免', date: '2026-12-14', price: 55.88, type: 'AABB', status: 'waiting', days_left: 5, record: false, cci: true, close: 54.03, from_price_pct: -3.3 },
    { side: 'top', code: '000001', name: '甲', date: '2026-12-14', price: 10.22, type: '对子', status: 'waiting', days_left: 5, record: true, cci: true, close: 10, from_price_pct: -2 },
    { side: 'top', code: '000002', name: '乙', date: '2026-12-14', price: 9.11, type: '对子', status: 'waiting', days_left: 5, record: false, cci: false, close: 9, from_price_pct: -1 }
  ];
  const data = { asof: '2026-12-14', tops: rows, bottoms: [], params: { window: 120, top: { wait: 5, vol: 2 }, bottom: { wait: 10, vol: 1.5 }, list_days: { top: 30, bottom: 60 }, plain_days: 5, void_days: 10 }, evidence: { marks: 'CCI 高于 100 之后偏弱' } };
  const names = (m, q) => V.pick(data, 'top', 'all', m, q).map((e) => e.name);
  assert.deepEqual(names(), ['中国中免', '甲', '乙']);
  assert.deepEqual(names({ cci: true }), ['中国中免', '甲']);
  assert.deepEqual(names({ record: true }), ['甲']);
  assert.deepEqual(names({ record: true, cci: true }, '6018'), []);
  assert.deepEqual(names({}, '6018'), ['中国中免']);
  const html = V.panelHtml(data, 'top', 'all');
  assert.match(html, /data-digits-mark="record" aria-pressed="false">创 120 日新高 <small>1<\/small>/);
  assert.match(html, /data-digits-mark="cci" aria-pressed="false">CCI 高于 100 <small>2<\/small>/);
  assert.match(html, /不要求创新高，也不要求 CCI/);
  assert.match(html, /两项都没有的只保留最近 5 个交易日/);
  assert.match(V.panelHtml(data, 'top', 'all', { cci: true }), /data-digits-mark="cci" aria-pressed="true"/);
  assert.match(V.tableHtml(data, 'top', 'all', {}, ''), /<td>新高 · CCI<\/td>/);
  assert.equal(V.tableHtml(data, 'top', 'all', {}, '不存在'), '<p class="note">名单里没有这只股票。</p>');
  const many = Array.from({ length: 1600 }, (_, i) => Object.assign({}, rows[2], { code: String(100000 + i), name: '股' + i }));
  assert.match(V.tableHtml({ tops: many }, 'top', 'all', {}, '101599'), /股1599/);
  assert.match(V.panelHtml(Object.assign({}, data, { tops: [], bottoms: rows.map((e) => Object.assign({}, e, { side: 'bottom' })) }), 'bottom', 'all'), /创 120 日新低[\s\S]*CCI 低于 −100/);
});

test('spike alerts list their stocks as buttons when codes are published, and the chart header steps through the same list', () => {
  const alert = { l1: '传媒', l2: '游戏Ⅱ', n: 26, spike: 3, share_pct: 92.3, pattern: 0,
    spike_names: ['冰川网络', '中青宝'], spike_codes: ['300533', '300052'] };
  const html = V.spikeNamesHtml(alert, alert.l2);
  assert.equal((html.match(/data-digits-spike="游戏Ⅱ"/g) || []).length, 2);
  assert.match(html, /data-digits-i="1"[^>]*>中青宝</);
  assert.match(html, /等 3 只/);
  assert.deepEqual(V.spikeList(alert, '2026-12-14')[1], { code: '300052', name: '中青宝', date: '2026-12-14', side: 'top' });
  const old = V.spikeNamesHtml({ spike: 2, spike_names: ['甲', '乙'] }, 'x');
  assert.doesNotMatch(old, /<button/);
  assert.match(old, /甲、乙/);
  assert.equal(V.spikeList({ spike_names: ['甲'] }, '2026-12-14').length, 0);
  assert.equal(V.spikeNamesHtml({ spike: 0 }, 'x'), '');

  assert.deepEqual([V.step(0, 3, -1), V.step(2, 3, 1), V.step(1, 3, 1), V.step(0, 0, 1)], [2, 0, 2, -1]);
  const nav = V.navHtml(V.spikeList(alert, '2026-12-14'), 1);
  assert.match(nav, /中青宝<\/strong> <small>300052<\/small> · 2 \/ 2/);
  assert.match(nav, /data-digits-step="-1"[^>]*>‹ 上一只/);
  assert.match(nav, /data-digits-step="1"[^>]*>下一只 ›/);
  assert.match(V.navHtml([{ code: '1', name: '甲' }], 0), /data-digits-step="1"[^>]* disabled/);

  const data = { day_high: { asof: '2026-12-14', stocks: 10, pattern: 1, both: 1, alerts: [alert], history: [],
    items: [{ code: '601888', name: '中国中免', price: 55.88, type: 'AABB', up_pct: 4.6, back_pct: -3.3, spike: true, l2: '旅游零售Ⅱ' }] } };
  const day = V.dayHighHtml(data);
  assert.match(day, /class="digits-row" data-digits-day="0"/);
  assert.match(day, /data-digits-spike="游戏Ⅱ"/);
  assert.deepEqual(V.dayList(data), [{ code: '601888', name: '中国中免', date: '2026-12-14', side: 'top' }]);
  assert.doesNotMatch(day + nav, /买入|卖出|见顶|逃顶/);
});
