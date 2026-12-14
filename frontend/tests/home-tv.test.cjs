const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const H = require('../app/home-tv.js');

const root = path.join(__dirname, '..');
const frame = (asof, close, extra = {}) => ({ asof, close, ...extra });

test('weeklySeries keeps dated closes in order and never invents a drawdown', () => {
  const s = H.weeklySeries({ frames: [
    frame('2026-11-26', 3476.88, { dd_52w: -0.168, first_alert_flag: false }),
    frame('2026-06-04', 3900, { first_alert_flag: true, dd_52w: null }),
    frame('bad-date', 1), frame('2026-07-01', null), frame('2026-07-02', 0),
  ] });
  assert.deepEqual(s.map((p) => p.d), ['2026-06-04', '2026-11-26']);
  assert.equal(s[0].a, true);
  assert.equal(s[0].dd, null);
  assert.equal(s[1].dd, -0.168);
  assert.deepEqual(H.weeklySeries(null), []);
});

test('ranges slice the published weeks and label the change honestly', () => {
  const day = (i) => new Date(Date.UTC(2010, 0, 1) + i * 7 * 86400000).toISOString().slice(0, 10);
  const s = Array.from({ length: 300 }, (_, i) => ({ d: day(i), c: 100 + i, a: false }));
  assert.equal(H.sliceRange(s, '52').length, 53);
  assert.equal(H.sliceRange(s, '260').length, 261);
  assert.equal(H.sliceRange(s, 'all').length, 300);
  const gappy = s.filter((_, i) => i % 2 === 0 || i === 299);
  assert.equal(H.sliceRange(gappy, '52')[0].d, day(248));
  const five = [{ d: '2021-11-24', c: 1 }, { d: '2021-12-01', c: 2 }, { d: '2021-12-08', c: 3 }, { d: '2026-11-26', c: 4 }];
  assert.equal(H.sliceRange(five, '260')[0].d, '2021-12-01');
  assert.equal(H.normRange('7'), 'all');
  assert.equal(H.rangeLabel(s, '52'), '近 1 年');
  assert.equal(H.rangeLabel(s, 'all'), '2010 年以来');
  assert.equal(H.change([{ c: 100 }, { c: 110 }]).toFixed(4), '0.1000');
  assert.equal(H.change([{ c: 100 }]), null);
});

test('today answer reads only the published has_top flags', () => {
  assert.equal(H.answer(null), null);
  const none = H.answer({ asof: '2026-11-26', indices: [{ sym: 'sh000001', name: '上证指数', has_top: false }, { sym: 'sh000300', name: '沪深300', has_top: false }] });
  assert.equal(none.text, '周度汇总 · 截至 11 月 26 日收盘：2 个主要指数都未出现顶部区间');
  assert.equal(none.tone, 'off');
  const some = H.answer({ asof: '2026-11-26', indices: [{ sym: 'sh000001', name: '上证指数', has_top: true }, { sym: 'sh000300', name: '沪深300', has_top: 'yes' }] });
  assert.equal(some.text, '周度汇总 · 截至 11 月 26 日收盘：上证指数 出现顶部区间');
  assert.equal(some.count, 1);
  assert.equal(H.answer({ indices: [{ sym: 'sh000001', has_top: false }] }).text, '周度汇总 · 最新：1 个主要指数都未出现顶部区间');
  assert.equal(H.longDate('2026-11-26'), '11 月 26 日 周四');
});

test('recent first alerts are one per index, newest first, with whole weeks elapsed', () => {
  const items = [
    { sym: 'sh000001', name: '上证指数', series: [{ d: '2026-06-04', c: 1, a: true }, { d: '2026-11-26', c: 1, a: false }] },
    { sym: 'sh000688', name: '科创50', series: [{ d: '2026-07-10', c: 1, a: true }] },
    { sym: 'sh000016', name: '上证50', series: [{ d: '2026-07-10', c: 1, a: false }] },
  ];
  const list = H.recentAlerts(items, '2026-11-26', 5);
  assert.deepEqual(list.map((x) => [x.sym, x.date, x.weeks]), [['sh000688', '2026-07-10', 19], ['sh000001', '2026-06-04', 25]]);
  assert.equal(H.weeksBetween('2026-11-26', '2026-06-04'), null);
  const dd = H.drawdowns([{ sym: 'a', name: 'A', series: [{ d: '2026-11-26', dd: -0.1 }] }, { sym: 'b', name: 'B', series: [{ d: '2026-11-26', dd: -0.4 }] }, { sym: 'c', name: 'C', series: [] }]);
  assert.deepEqual(dd.map((x) => x.sym), ['b', 'a']);
});

test('chart svg marks every published first alert and keeps a price tag inside the axis', () => {
  const s = Array.from({ length: 120 }, (_, i) => ({ d: new Date(Date.UTC(2020, 0, 6) + i * 7 * 864e5).toISOString().slice(0, 10), c: 3000 + i * 5, a: i % 40 === 5 }));
  const out = H.renderChart(s, 640, 300);
  assert.equal((out.html.match(/class="al"/g) || []).length, 3);
  assert.match(out.html, /class="tag"/);
  assert.ok(out.model.pw < 640 && out.model.pts.every(([x]) => x >= 0 && x <= out.model.pw));
  assert.ok(H.xLabels(s, out.model.pw).length >= 2);
  assert.deepEqual(H.renderChart([s[0]], 640, 300), { html: '', model: null });
  assert.deepEqual(H.niceTicks(1500, 6400, 5), [2000, 3000, 4000, 5000, 6000]);
});

test('index links keep identity and badges fall back without guessing a market', () => {
  const href = new URL(H.chartHref('sh000300'), 'https://local.example/');
  assert.equal(href.pathname, '/chart.html');
  assert.equal(href.searchParams.get('kind'), 'index');
  assert.equal(href.searchParams.get('from'), 'home.html');
  assert.equal(href.searchParams.get('code'), 'sh000300');
  const hist = new URL(H.historyHref('sh000688'), 'https://local.example/');
  assert.equal(hist.pathname, '/index.html');
  assert.equal(hist.searchParams.get('code'), 'sh000688');
  assert.deepEqual(H.badgeFor('sh000001'), { text: '', color: '#c2172d', mark: 'img:sse' });
  assert.equal(H.badgeFor('US_IXIC', '纳斯达克综合').mark, 'img:nasdaq');
  assert.equal(H.badgeFor('US_NDX', '纳斯达克100').text, '100');
  assert.match(H.badgeInner(H.badgeFor('sh000001')), /^<img src="assets\/exch\/sse\.png"/);
  assert.equal(H.badgeFor('sh000300').text, '300');
  assert.equal(H.badgeFor('US_SPX', '标普500').text, '500');
  assert.equal(H.badgeFor('US_DJI', '道琼斯').text, '30');
  assert.equal(H.badgeFor('XX_ABC', '道琼斯').text, '道');
  assert.match(H.badgeFor('US_SPX', '标普500').color, /^#[0-9a-f]{6}$/);
  assert.equal(H.badgeInner({ text: '<b>', color: '#000' }), '&lt;b&gt;');
});

test('home page keeps the shared hooks and stays within the data contract', () => {
  const html = fs.readFileSync(path.join(root, 'home.html'), 'utf8');
  const js = fs.readFileSync(path.join(root, 'app', 'home-tv.js'), 'utf8');
  for (const hook of ['id="rows"', 'id="spark-range"', 'id="pfn"', 'id="hs-i"', 'id="market-tabs"', 'class="pseg', 'id="wl"', 'class="hero-copy"']) {
    assert.ok(html.includes(hook), hook);
  }
  assert.match(html, /<body class="vs-home home-tv">/);
  assert.match(html, /<script src="app\/home-tv\.js"><\/script>\s*<script src="app\/ai-assistant\.js" data-page="home">/);
  assert.doesNotMatch(html, /hero-art|visual-suite|id="cases"/);
  assert.doesNotMatch(html + js, /bubbleScore|bubbleMultiScaleScore|bubbleProgress|tcOffset/);
  assert.doesNotMatch(js, /lab\/mock\/data|\.json['"]/);
  assert.doesNotMatch(html + js, new RegExp('REDAC' + 'TED'));
});

test('current top-interval table reads both scales from the published rows', () => {
  const row = (name, states) => ({ sym: 'sh000001', name, asof: '2026-11-27', scaleStates: states });
  const none = { scale: '6-12m', status: 'none', windows: [], nWindows: 25, nQualified: 0 };
  const quiet = H.nowModel([row('上证指数', [none, { ...none, scale: '12-24m', nWindows: 50 }])]);
  assert.match(quiet.summary, /^截至 2026-11-27 收盘：1 个指数两档都没有顶部聚类/);
  assert.deepEqual(quiet.items[0].cells.map((c) => [c.main, c.sub]), [['无聚类', '0 / 25 合格'], ['无聚类', '0 / 50 合格']]);
  const hot = H.nowModel([row('科创50', [{ scale: '6-12m', status: 'active', windows: [{ start: '2026-12-18', end: '2026-12-29' }], nWindows: 25, nQualified: 6 }, { scale: '12-24m', status: 'unavailable', windows: [] }])]);
  assert.match(hot.summary, /科创50 有顶部聚类/);
  assert.equal(hot.items[0].cells[0].main, '2026-12-18 至 2026-12-29');
  assert.match(hot.items[0].cells[0].sub, /^约 3 周后进入区间 · 6 \/ 25 合格$/);
  assert.equal(hot.items[0].cells[1].main, '结果未就绪');
  assert.match(H.renderNow(hot), /<td class="hot"><b>2026-12-18 至 2026-12-29<\/b>/);
  assert.equal(H.nowModel([{ sym: 'x', error: 'e' }]), null);
  const two = { scale: '6-12m', status: 'active', windows: [{ start: '2027-02-01', end: '2027-02-20' }, { start: '2026-12-18', end: '2026-12-29' }], nWindows: 25, nQualified: 9 };
  const mixed = H.nowModel([row('上证指数', [two]), { ...row('科创50', [none]), asof: '2026-11-20' }]);
  assert.equal(mixed.items[0].cells[0].main, '2026-12-18 至 2026-12-29；2027-02-01 至 2027-02-20');
  assert.match(mixed.items[0].cells[0].sub, /^约 3 周后进入区间/);
  assert.match(mixed.summary, /^各指数截止日不同，见各行：/);
  assert.match(H.renderNow(mixed), /科创50<\/a><small>截至 2026-11-20<\/small>/);
  assert.doesNotMatch(H.renderNow(quiet), /<small>截至/);
});

test('new cluster alert compares published state with the frame about two weeks earlier', () => {
  const st = (scale, windows) => ({ scale, status: 'x', windows, nWindows: 25, nQualified: 5 });
  const rows = [{ sym: 'sh000688', name: '科创50', asof: '2026-11-27', scaleStates: [
    st('6-12m', [{ start: '2027-01-20', end: '2027-02-05' }, { start: '2026-12-18', end: '2026-12-29' }]),
    st('12-24m', [{ start: '2027-03-01', end: '2027-03-20' }])] },
  { sym: 'sh000001', name: '上证指数', asof: '2026-11-27', scaleStates: [st('6-12m', []), st('12-24m', [])] }];
  const frames = [
    { asof: '2026-11-09', clusters: { '6-12m': [], '12-24m': [{ q20_date: '2027-03-01' }] }, w: {} },
    { asof: '2026-11-16', clusters: { '6-12m': [], '12-24m': [{ q20_date: '2027-03-01' }] }, w: {} },
    { asof: '2026-11-23', clusters: { '6-12m': [{ q20_date: '2026-12-18' }], '12-24m': [] }, w: {} }];
  const fresh = H.newClusters(rows, [{ sym: 'sh000688', history: { frames } }, { sym: 'sh000001', history: { frames: [] } }]);
  assert.equal(fresh.length, 1);
  assert.deepEqual([fresh[0].sym, fresh[0].scale, fresh[0].since], ['sh000688', '6-12m', '2026-11-16']);
  assert.equal(fresh[0].text, '2026-12-18 至 2026-12-29；2027-01-20 至 2027-02-05');
  const html = H.renderNew(fresh);
  assert.match(html, /href="index\.html\?code=sh000688"/);
  assert.match(html, /科创50 新出现顶部聚类/);
  assert.doesNotMatch(html, /概率|买入|卖出/);
  assert.match(H.renderNow(H.nowModel(rows), fresh), /<td class="hot new"><em>新出现<\/em>/);
  assert.doesNotMatch(H.renderNow(H.nowModel(rows)), /新出现/);
  assert.deepEqual(H.newClusters(rows, []), []);
  assert.equal(H.renderNew([]), '');
});

test('with no top interval the table lists close, day change, published drawdown and bottom-score state', () => {
  const rows = [
    { sym: 'sh000001', name: '上证指数', last: { date: '2026-12-04', close: 3618.69 }, prev: { close: 3664.12 },
      action: { score: 0, scoreGate: { label: '估值未达门槛' }, scoreAsOf: '2026-12-04' } },
    { sym: 'sh000300', name: '沪深300', last: { date: '2026-12-03', close: 4000 }, prev: null, action: null },
    { sym: 'bad', error: 'x' },
  ];
  const items = [{ sym: 'sh000001', name: '上证指数', series: [{ d: '2026-12-04', dd: -0.134 }] }];
  const list = H.calmRows(rows, items);
  assert.equal(list.length, 2);
  assert.ok(Math.abs(list[0].day - (3618.69 / 3664.12 - 1)) < 1e-12);
  assert.equal(list[0].dd, -0.134);
  assert.equal(list[0].bottom, '估值未达门槛');
  assert.equal(list[1].day, null);
  assert.equal(list[1].dd, null);
  assert.equal(list[1].bottom, '读取中');
  const html = H.renderCalm(list);
  assert.match(html, /3,618\.69/);
  assert.match(html, /-1\.24%/);
  assert.match(html, /-13\.4%/);
  assert.match(html, /<small>2026-12-03<\/small>/);
  assert.doesNotMatch(html, /买入|卖出|加仓|减仓|抄底|逃顶/);
  assert.match(H.calmNote(list), /收盘为 2026-12-04；52 周回撤截至 2026-12-04；底分截至 2026-12-04/);
});

test('unready scales are reported as pending, never as "no cluster"', () => {
  const none = (scale) => ({ scale, status: 'none', windows: [], nWindows: 25, nQualified: 0 });
  const wait = (scale) => ({ scale, status: 'unavailable', windows: [] });
  const row = (name, states) => ({ sym: name, name, asof: '2026-12-02', scaleStates: states });
  const both = H.nowModel([row('上证指数', [wait('6-12m'), wait('12-24m')])]);
  assert.doesNotMatch(both.summary, /两档都没有顶部聚类/);
  assert.match(both.summary, /检查了 1 个指数，上证指数 的结果还没读全，尚未查完/);
  assert.match(H.topAnswer(both).text, /^截至 12 月 2 日收盘：1 个主要指数中 0 个未出现顶部区间，1 个待更新，尚未查完$/);
  const part = H.nowModel([row('上证指数', [none('6-12m'), none('12-24m')]), row('科创50', [none('6-12m')]), { sym: 'sz399006', name: '创业板指', error: 'e' }]);
  assert.match(part.summary, /检查了 3 个指数，1 个指数两档都没有顶部聚类；科创50、创业板指 的结果还没读全/);
  assert.deepEqual(part.items[2].cells.map((c) => c.main), ['结果未就绪', '结果未就绪']);
  const quiet = H.nowModel([row('上证指数', [none('6-12m'), none('12-24m')])]);
  assert.equal(H.topAnswer(quiet).text, '截至 12 月 2 日收盘：1 个主要指数都未出现顶部区间');
  assert.equal(H.topAnswer(null), null);
});

test('candidate windows outside the two main scales get their own sentence and never count as a cluster', () => {
  const none = (scale) => ({ scale, status: 'none', windows: [], nWindows: 25, nQualified: 0 });
  const row = (name, candidates) => ({ sym: name, name, asof: '2026-12-10', scaleStates: [none('6-12m'), none('12-24m')], candidates });
  const now = H.nowModel([row('沪深300', [{ scale: '1-3m', label: '1–3个月', qualified: 1, windows: 7 }]), row('上证指数', [])]);
  assert.deepEqual(now.hot, []);
  assert.equal(now.quiet.length, 2);
  assert.match(now.summary, /2 个指数两档都没有顶部聚类/);
  assert.match(now.summary, /主尺度之外，沪深300（1–3个月尺度 7 个窗口中 1 个）有窗口通过规则但没有聚成区间：只是候选窗口，不是日期共识，也不是提醒。$/);
  assert.equal(H.topAnswer(now).text, '截至 12 月 10 日收盘：2 个主要指数都未出现顶部区间');
  assert.doesNotMatch(H.nowModel([row('上证指数', [])]).summary, /候选窗口/);
});
