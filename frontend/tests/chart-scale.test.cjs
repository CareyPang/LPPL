const test = require('node:test');
const assert = require('node:assert/strict');
const ChartScale = require('../app/chart-scale.js');

test('log scale puts equal percentage moves at equal distances; linear does not', () => {
  const log = ChartScale.scaler(10, 1000, 0, 200, true);
  assert.equal(log.log, true);
  assert.ok(Math.abs(log.y(1000) - 0) < 1e-9);
  assert.ok(Math.abs(log.y(100) - 100) < 1e-9);
  assert.ok(Math.abs(log.y(10) - 200) < 1e-9);
  const ticks = log.ticks(2);
  assert.ok(Math.abs(ticks[1] - 100) < 1e-9);
  const linear = ChartScale.scaler(10, 1000, 0, 200, false);
  assert.equal(linear.log, false);
  assert.ok(Math.abs(linear.y(505) - 100) < 1e-9);
  assert.deepEqual(linear.ticks(2), [10, 505, 1000]);
});

test('log scale falls back to linear when the range reaches zero or is empty', () => {
  assert.equal(ChartScale.scaler(0, 5, 0, 100, true).log, false);
  assert.equal(ChartScale.scaler(-1, 5, 0, 100, true).log, false);
  const flat = ChartScale.scaler(5, 5, 0, 100, true);
  assert.equal(flat.log, false);
  assert.ok(Number.isFinite(flat.y(5)));
});

test('indexAtOrBefore finds the last date not after the target', () => {
  const dates = ['2026-01-05', '2026-01-06', '2026-01-09'];
  assert.equal(ChartScale.indexAtOrBefore(dates, '2026-01-04'), -1);
  assert.equal(ChartScale.indexAtOrBefore(dates, '2026-01-06'), 1);
  assert.equal(ChartScale.indexAtOrBefore(dates, '2026-01-08'), 1);
  assert.equal(ChartScale.indexAtOrBefore(dates, '2027-01-01'), 2);
  assert.equal(ChartScale.indexAtOrBefore([], '2026-01-06'), -1);
});

test('log preference is stored and survives a storage that throws', () => {
  const m = new Map();
  const storage = { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v) };
  assert.equal(ChartScale.isLog(storage), false);
  assert.equal(ChartScale.setLog(true, storage), true);
  assert.equal(ChartScale.isLog(storage), true);
  ChartScale.setLog(false, storage);
  assert.equal(ChartScale.isLog(storage), false);
  const broken = { getItem() { throw new Error('x'); }, setItem() { throw new Error('x'); } };
  assert.equal(ChartScale.isLog(broken), false);
  assert.equal(ChartScale.setLog(true, broken), true);
});

test('cursor date reaches every chart once per change and names its source', () => {
  const seen = [];
  const off = ChartScale.onCursor((date, source) => seen.push([date, source]));
  ChartScale.setCursor('2026-01-06', 'market');
  ChartScale.setCursor('2026-01-06', 'history');
  ChartScale.setCursor('2026-01-09', 'history');
  assert.deepEqual(seen, [['2026-01-06', 'market'], ['2026-01-09', 'history']]);
  assert.equal(ChartScale.cursor(), '2026-01-09');
  off();
  ChartScale.setCursor('2026-01-05', 'market');
  assert.equal(seen.length, 2);
});
