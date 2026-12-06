const test = require('node:test');
const assert = require('node:assert/strict');
const E = require('../app/etf-shares.js');

test('merge prefers the daily series, keeps archive rows before it, and computes size', () => {
  const rows = E.merge([['2026-01-02', 10, 2, 1], ['2026-01-05', null, 2.1, null]], [['2025-12-30', 8, 1.5], ['2026-01-02', 9, 2], ['2026-01-05', 11, 2.1]]);
  assert.deepEqual(rows.map(r => r.d), ['2025-12-30', '2026-01-02', '2026-01-05']);
  assert.equal(rows[0].value, 12);
  assert.equal(rows[1].shares, 10);
  assert.equal(rows[2].shares, 11, 'a daily row without shares does not erase the archive value');
  assert.equal(E.merge([['2026-01-06', null, 2]], [])[0].value, null);
});

test('sum carries the last known shares of an ETF across its missing day', () => {
  const a = E.merge([['2026-01-02', 10, 2], ['2026-01-05', null, 3], ['2026-01-06', 12, 3]]);
  const b = E.merge([['2026-01-05', 5, 1], ['2026-01-06', 5, 1]]);
  const s = E.sum([a, b]);
  assert.deepEqual(s.map(r => [r.d, r.shares, r.value, r.n]), [['2026-01-02', 10, 20, 1], ['2026-01-05', 15, 35, 2], ['2026-01-06', 17, 41, 2]]);
});

test('sliceRange cuts by calendar months from the last known day and drops days without shares', () => {
  const rows = E.merge([['2025-01-02', 1, 1], ['2025-11-28', 2, 1], ['2026-08-27', 3, 1], ['2026-11-26', 4, 1], ['2026-11-27', null, 1]]);
  assert.deepEqual(E.sliceRange(rows, '3m').map(r => r.d), ['2026-08-27', '2026-11-26']);
  assert.deepEqual(E.sliceRange(rows, '1y').map(r => r.d), ['2025-11-28', '2026-08-27', '2026-11-26']);
  assert.equal(E.sliceRange(rows, 'all').length, 4);
});

test('tableRows uses the published flow, only compares adjacent trading days, and keeps the row before the range', () => {
  const rows = E.merge([['2026-01-02', 10, 2, null], ['2026-01-05', null, 2, null], ['2026-01-06', 12, 3, null], ['2026-01-07', 13, 3, 3]]);
  const t = E.tableRows(rows);
  assert.deepEqual(t[0], { d: '2026-01-07', shares: 13, chg: 1, value: 39, flow: 3 });
  assert.deepEqual([t[1].chg, t[1].flow], [null, null], 'no single-day change across a gap');
  assert.equal(t.length, 3);
  const cut = E.tableRows(rows, '2026-01-07');
  assert.deepEqual(cut.map(r => [r.d, r.chg, r.flow]), [['2026-01-07', 1, 3]]);
});

test('sum adds published flows and leaves the total missing when a member has none', () => {
  const a = E.merge([['2026-01-05', 10, 2, null], ['2026-01-06', 12, 2, 4], ['2026-01-07', 12, 2, 0]]);
  const b = E.merge([['2026-01-05', 5, 1, null], ['2026-01-06', 6, 1, 1], ['2026-01-07', null, 1, null]]);
  assert.deepEqual(E.sum([a, b]).map(r => r.flow), [null, 5, null]);
});

test('category change is blank when a member is carried forward or newly joins', () => {
  const a = E.merge([['2026-01-02', 10, 2], ['2026-01-05', null, 2], ['2026-01-06', 12, 2], ['2026-01-07', 13, 2], ['2026-01-08', 13, 2]]);
  const b = E.merge([['2026-01-02', 5, 1], ['2026-01-05', 5, 1], ['2026-01-06', 6, 1], ['2026-01-07', 6, 1], ['2026-01-08', 6, 1]]);
  const c = E.merge([['2026-01-08', 4, 1]]);
  const t = E.tableRows(E.sum([a, b, c]), '2026-01-05');
  assert.deepEqual(t.map(r => [r.d, r.chg]), [['2026-01-08', null], ['2026-01-07', 1], ['2026-01-06', null], ['2026-01-05', null]]);
});

test('ticks are round and indexAt clamps to the series', () => {
  assert.deepEqual(E.ticks(0, 100, 4), [0, 50, 100]);
  assert.equal(E.indexAt({ left: 40, width: 100 }, 11, 90), 5);
  assert.equal(E.indexAt({ left: 40, width: 100 }, 11, 500), 10);
  assert.equal(E.indexAt(null, 11, 90), null);
});

test('nt.html draws the shares chart from LPPL.ntEtf only and labels disclosure dates', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../nt.html'), 'utf8');
  assert.match(html, /<script src="app\/etf-shares\.js"><\/script>/);
  assert.match(html, /id="sh-chart"/);
  assert.match(html, /LPPL\.ntEtf\(\)/);
  assert.doesNotMatch(html, /fetch\(/);
  assert.match(html, /份额变化是全市场申赎合计，不能直接算作某一类持有人的买卖/);
  assert.match(html, /n\.report_date\+' 披露/);
  assert.match(html, /n\.superseded\?'，该披露已过期/);
  assert.match(html, /x\.report_superseded\?/);
});

test('historyRows expands the columnar archive and merge keeps its published flow', () => {
  const hist = { dates: ['2025-12-26', '2025-12-29', '2025-12-30'], etfs: { A: { from: 1, shares: [10, null], close: [2, 2.1], flow: [0.5, null] } } };
  assert.deepEqual(E.historyRows(hist, 'A'), [['2025-12-29', 10, 2, 0.5], ['2025-12-30', null, 2.1, null]]);
  assert.deepEqual(E.historyRows(hist, 'B'), []);
  assert.deepEqual(E.historyRows(null, 'A'), []);
  const rows = E.merge([['2025-12-31', 11, 2.2, null]], E.historyRows(hist, 'A'));
  assert.deepEqual(rows.map(r => [r.d, r.shares, r.flow]), [['2025-12-29', 10, 0.5], ['2025-12-30', null, null], ['2025-12-31', 11, null]]);
});

test('the committed archive is aligned, ends before the daily series and has no flow on conversion days', () => {
  const fs = require('node:fs'), path = require('node:path');
  const hist = JSON.parse(fs.readFileSync(path.join(__dirname, '../../web/mock/data/nt_etf/nt_etf_history.json'), 'utf8'));
  assert.equal(hist.schema, 'nt_etf_history_v1');
  assert.equal(hist.start, '2020-01-02');
  assert.ok(hist.end < '2025-12-31');
  assert.deepEqual([...hist.dates].sort(), hist.dates);
  assert.equal(new Set(hist.dates).size, hist.dates.length);
  assert.equal(Object.keys(hist.etfs).length, 29);
  for (const [code, e] of Object.entries(hist.etfs)) {
    assert.equal(e.from + e.shares.length, hist.dates.length, code);
    assert.equal(e.close.length, e.shares.length, code);
    assert.equal(e.flow.length, e.shares.length, code);
    e.shares.forEach((s, i) => {
      if (e.close[i] == null) assert.equal(s, null, code);
      if (s != null) assert.ok(s > 0, code);
      if (e.flow[i] != null) assert.ok(s != null && e.shares[i - 1] != null, code + ' ' + hist.dates[e.from + i]);
    });
  }
  for (const s of hist.splits) {
    const e = hist.etfs[s.code];
    assert.equal(e.flow[hist.dates.indexOf(s.date) - e.from], null, s.code + ' ' + s.date);
  }
});

test('nt.html loads the archive through LPPL.fetchResult and offers 1y / 3y ranges', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../nt.html'), 'utf8');
  assert.match(html, /LPPL\.fetchResult\('nt_etf\/nt_etf_history\.json'\)/);
  assert.match(html, /data-range="1y"/);
  assert.match(html, /data-range="3y"/);
  assert.doesNotMatch(html, /fetch\(/);
});

test('indexCloses merges frozen bars with current bars and withIndex leaves gaps empty', () => {
  const closes = E.indexCloses(
    { dates: ['2020-01-02', '2020-01-03'], close: [3085.2, null] },
    [{ date: '2020-01-02', close: 3085.5 }, { date: '2020-01-06', close: 3083.4 }]
  );
  assert.deepEqual(closes, { '2020-01-02': 3085.5, '2020-01-06': 3083.4 });
  const rows = E.withIndex([
    { d: '2020-01-02', shares: 10, value: 40 }, { d: '2020-01-03', shares: 11, value: 44 },
  ], closes);
  assert.deepEqual(rows.map((r) => [r.shares, r.value]), [[10, 3085.5], [11, null]]);
  assert.deepEqual(E.withIndex([{ d: '2020-01-02', shares: 10, value: 40 }], null)[0].value, null);
});

test('nt.html overlays the Shanghai index on the shares chart through lppl-data only', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../nt.html'), 'utf8');
  assert.match(html, /<option value="all">全部宽基 ETF 合计<\/option>/);
  assert.match(html, /data-line="index" aria-pressed="true">叠加上证指数/);
  assert.match(html, /LPPL\.fetchResult\('sh000001_bars\.json'\)/);
  assert.match(html, /LPPL\.load\('sh000001'\)/);
  assert.match(html, /两个纵轴刻度不同，不表示谁带动谁/);
  assert.match(html, /href="https:\/\/etf\.jtxaionline\.com\/etf\/" target="_blank" rel="noopener noreferrer"/);
  assert.match(html, /本站没有核对，也没有检验其中的信号/);
});
