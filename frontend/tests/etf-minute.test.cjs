const test = require('node:test');
const assert = require('node:assert/strict');
const M = require('../app/etf-minute.js');

const minutes = ['0930', '0931', '0932'];
const doc = { minutes, days: {} };
['2026-11-26', '2026-11-27', '2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03'].forEach((d, i) => { doc.days[d] = [10, 2, 1 + i]; });
doc.days['2026-12-04'] = [10, 5, 3];

test('view compares a day with the mean of the same minute on earlier days only', () => {
  const v = M.view(doc, '2026-12-04', 20);
  assert.equal(v.n, 6);
  assert.deepEqual(v.base, [10, 2, 3.5]);
  assert.equal(v.total, 18);
  assert.deepEqual(v.high, [1]);
  assert.deepEqual(v.top, { k: 1, ratio: 2.5 });
  assert.equal(M.view(doc, '2026-12-04', 5).base[2], 4);
  assert.equal(M.view(doc, '2026-12-08', 20), null);
});

test('view gives no baseline until five earlier days are archived', () => {
  const v = M.view(doc, '2026-12-01', 20);
  assert.equal(v.n, 3);
  assert.equal(v.base, null);
  assert.deepEqual(v.high, []);
  assert.match(M.read(v), /存档只有此前 3 个交易日，满 5 日后才给同一分钟的对照/);
});

test('read states amounts and multiples without naming buyers or directions', () => {
  const v = M.view(doc, '2026-12-04', 20);
  assert.equal(M.read(v), '2026-12-04：全天成交 18.0 亿元，为此前 6 日平均（15.5 亿元）的 1.16 倍；有 1 分钟达到同一分钟均值的 2 倍以上，最高在 09:31（2.5 倍）。');
  assert.equal(M.read(v, 1), '2026-12-04 09:31：成交 5.00 亿元，此前 6 日同一分钟平均 2.00 亿元，为 2.5 倍。');
  assert.equal(M.read(null), '暂无分钟成交数据。');
  assert.doesNotMatch(M.read(v) + M.read(v, 1), /国家队|买入|卖出|护盘|进场|抄底/);
  assert.equal(M.indexAt({ left: 10, width: 30 }, 3, 25), 1);
});

test('nt.html shows the minute card from LPPL.ntEtf with a descriptive badge', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../nt.html'), 'utf8');
  assert.match(html, /<script src="app\/etf-minute\.js"><\/script>/);
  assert.match(html, /<section class="card wide" id="minute" hidden>/);
  assert.match(html, /window\.__mnInit\(d\)/);
  assert.match(html, /看不出是谁在成交/);
  assert.doesNotMatch(html, /fetch\(/);
});
