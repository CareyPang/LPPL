const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const V = require('../app/smallcap-liquidity.js');
const DATA = require('./fixtures/smallcap_latest.json');

test('value formats signs, units and missing readings', () => {
  assert.equal(V.value(-5.35, { key: 'r20', unit: '%', digits: 1 }), '−5.4%');
  assert.equal(V.value(2.63, { key: 'r20', unit: '%', digits: 1 }), '+2.6%');
  assert.equal(V.value(34.51, { key: 'iv', unit: '%', digits: 1 }), '34.5%');
  assert.equal(V.value(1470, { key: 'ld', unit: '只', digits: 0 }), '1,470 只');
  assert.equal(V.value(null, { key: 'iv', unit: '%', digits: 1 }), '—');
  assert.equal(V.range([4, 1470], { key: 'ld', unit: '只', digits: 0 }), '4 只 至 1,470 只');
  assert.equal(V.range(null, { key: 'ld', unit: '只', digits: 0 }), '—');
});

test('html shows every published reading next to the three reference periods', () => {
  const html = V.html(DATA);
  for (const m of DATA.metrics) assert.ok(html.includes(m.label), m.label);
  for (const p of DATA.periods) assert.ok(html.includes(p.label), p.label);
  assert.match(html, /没有做过历史检验/);
  assert.match(html, /最近 20 个交易日逐日读数/);
  assert.ok(html.includes(DATA.asof));
  assert.doesNotMatch(html, /买入|卖出|见顶|见底|抄底|逃顶|概率|建议/);
});

test('html reports missing data and same-day source errors', () => {
  assert.match(V.html(null), /数据未加载/);
  assert.match(V.html({ schema: 'other', metrics: [] }), /数据未加载/);
  const html = V.html({ ...DATA, errors: ['2026-12-10 中金所日行情：取不到'] });
  assert.match(html, /当日有读数没有取到：2026-12-10 中金所日行情：取不到/);
});

test('market page reads the table only through lppl-data.js', () => {
  const page = fs.readFileSync(path.join(__dirname, '../market.html'), 'utf8');
  const data = fs.readFileSync(path.join(__dirname, '../app/lppl-data.js'), 'utf8');
  assert.match(page, /id="s-smallcap"[\s\S]*?data-evidence-level="descriptive"/);
  assert.match(page, /LPPL\.smallcap\(\)\.then\(renderSmallcap\)/);
  assert.doesNotMatch(page, /smallcap_latest\.json/);
  assert.match(data, /opt\('market\/smallcap_latest\.json'\)/);
});

const MARGIN = {
  asof: '2026-12-22', since: '2012-09-27', n: 3385, source: '东方财富数据中心·两融账户信息（转自中证数据）',
  note: '只作背景读数，没有回测：低位不等于止跌。', ratio: 251.3, balance_yi: 22231, rank_pct: 26, median: 267.2,
  low: { date: '2013-06-24', ratio: 208.8 }, below: [{ level: 240, pct: 16.2 }, { level: 230, pct: 4.3 }],
  recent: [{ date: '2026-12-22', ratio: 251.3, balance_yi: 22231 }, { date: '2026-12-21', ratio: 253, balance_yi: null }],
};

test('margin ratio is shown with its own date and source, as background only', () => {
  const html = V.html({ ...DATA, margin: MARGIN });
  assert.match(html, /两融平均担保比例/);
  assert.match(html, /<strong>251\.3%<\/strong>/);
  assert.match(html, /高于或等于 26% 的交易日；中位数 267\.2%，最低 208\.8%（2013-06-24）/);
  assert.match(html, /低于 240% 的交易日占 16\.2%，低于 230% 的交易日占 4\.3%/);
  assert.match(html, /截至 2026-12-22。没有回测。/);
  assert.match(html, /22,231 亿元/);
  assert.match(html, /<td class="r">253\.0%<\/td><td class="r">—<\/td>/);
  assert.doesNotMatch(html, /救市|汇金|买入|卖出|见底|抄底|建议/);
});

test('margin ratio is omitted from old files and marked missing when the fetch failed', () => {
  assert.doesNotMatch(V.html(DATA), /担保比例/);
  assert.match(V.html({ ...DATA, margin: null }), /担保比例数据未取到/);
  assert.match(V.margin({ asof: '2026-12-22', ratio: null }), /未取到/);
  assert.doesNotMatch(V.margin({ ...MARGIN, ratio: 0 === 1 ? 0 : 251.3, rank_pct: null }), /高于或等于/);
});
