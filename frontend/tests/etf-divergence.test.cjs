const test = require('node:test');
const assert = require('node:assert/strict');
const V = require('../app/etf-divergence.js');

const DIV = { tail: 0.025, rows: [
  ['2025-01-02', 0.01, -0.02, 1.5, null],
  ['2026-06-01', null, 0.01, null, null],
  ['2026-12-03', 0.0216, 0.0409, -1.0817, 0.1705],
  ['2026-12-04', 0.003867, -0.014095, 0.5074, 0.6436],
] };

test('rows keeps only days with a published divergence value', () => {
  const rows = V.rows(DIV);
  assert.deepEqual(rows.map(r => r.d), ['2025-01-02', '2026-12-03', '2026-12-04']);
  assert.equal(rows[0].pct, null);
  assert.deepEqual(V.rows(null), []);
  assert.deepEqual(V.sliceRange(rows, '1y').map(r => r.d), ['2026-12-03', '2026-12-04']);
  assert.equal(V.sliceRange(rows, 'all').length, 3);
});

test('read states the numbers without any direction wording', () => {
  const rows = V.rows(DIV);
  assert.equal(V.read(rows[2], '2020 年'), '2026-12-04：背离度 +0.51（高于 2020 年以来 64% 的交易日）；近 5 日资金流比例 +0.39%，沪深300 近 5 日 −1.41%。');
  assert.match(V.read(rows[0], ''), /历史不足 120 个交易日/);
  assert.equal(V.read(undefined), '暂无背离度数据。');
  assert.doesNotMatch(V.read(rows[2], '') + V.VERDICT, /买入|卖出|抄底|逃顶|见底|见顶/);
  assert.match(V.VERDICT, /两个方向都未通过/);
});

test('nt.html shows the divergence card from LPPL.ntEtf with a descriptive badge', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../nt.html'), 'utf8');
  assert.match(html, /<script src="app\/etf-divergence\.js"><\/script>/);
  assert.match(html, /<section class="card wide" id="divergence" hidden>/);
  assert.match(html, /window\.__dvInit\(d\)/);
  assert.match(html, /不是买卖信号/);
  assert.doesNotMatch(html, /fetch\(/);
});
