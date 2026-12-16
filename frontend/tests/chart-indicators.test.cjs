const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const I = require('../app/chart-indicators.js');
const tools = require('../app/chart-tools.js');

const keys = ['ma5', 'ma10', 'ma20', 'ma60', 'ma120', 'ma250', 'ema12', 'ema26',
  'bollUpper', 'bollMid', 'bollLower', 'macdDif', 'macdDea', 'macdHist', 'rsi',
  'k', 'd', 'j', 'atr', 'obv'];

function bar(close, i) {
  return { time: 600 * i, open: close, high: close + 1, low: close - 1, close, volume: i * 5 };
}
function sample(n) {
  return Array.from({ length: n }, (_, i) => bar(100 + 7 * Math.sin(i / 4) + i / 5, i));
}
function near(a, b) {
  assert.ok(Number.isFinite(a) && Math.abs(a - b) < 1e-10, a + ' vs ' + b);
}

test('chart tool browser and CommonJS APIs agree, including empty data', () => {
  const window = {};
  for (const name of ['chart-tools', 'chart-indicators']) {
    const source = fs.readFileSync(require.resolve('../app/' + name + '.js'), 'utf8');
    vm.runInNewContext(source, { window });
  }
  assert.deepEqual(JSON.parse(JSON.stringify(window.ChartIndicators.calculate(sample(77)))), I.calculate(sample(77)));
  const empty = I.calculate(null);
  assert.deepEqual(Object.keys(empty), keys);
  for (const key of keys) assert.deepEqual(empty[key], []);
});

test('existing chart formulas agree after warm-up, with no invented early readings', () => {
  const rows = sample(300), close = rows.map(b => b.close);
  const out = I.calculate(rows);
  const macd = tools.macd(close), kdj = tools.kdj(rows);
  function same(key, values, first) {
    assert.deepEqual(out[key].slice(0, first), new Array(first).fill(null), key);
    assert.deepEqual(out[key].slice(first), values.slice(first), key);
  }
  for (const n of [5, 10, 20, 60, 120, 250]) same('ma' + n, tools.sma(close, n), n - 1);
  for (const n of [12, 26]) same('ema' + n, tools.ema(close, n), n - 1);
  same('macdDif', macd.dif, 25);
  same('macdDea', macd.dea, 33);
  same('macdHist', macd.hist, 33);
  same('rsi', tools.rsi(close), 14);
  for (const key of ['k', 'd', 'j']) same(key, kdj[key], 8);
  assert.deepEqual(out.ma20, out.bollMid);
});

test('BOLL uses population variance and ATR includes overnight gaps then Wilder smoothing', () => {
  const out = I.calculate([10, 12, 17, 10].map(bar), { bollPeriod: 2, bollStd: 1.5, atrPeriod: 3 });
  assert.deepEqual(out.bollMid, [null, 11, 14.5, 13.5]);
  assert.deepEqual(out.bollUpper, [null, 12.5, 18.25, 18.75]);
  assert.deepEqual(out.bollLower, [null, 9.5, 10.75, 8.25]);
  assert.deepEqual(out.atr.slice(0, 2), [null, null]);
  near(out.atr[2], (2 + 3 + 6) / 3);
  near(out.atr[3], (2 * (11 / 3) + 8) / 3);
  const flat = I.calculate(Array(30).fill({ high: 8, low: 8, close: 8 }));
  for (const key of ['bollLower', 'bollUpper', 'bollMid']) near(flat[key][29], 8);
  for (const key of ['rsi', 'k', 'd', 'j']) near(flat[key][29], 50);
  near(flat.atr[29], 0);
});

test('custom periods affect their own series only, invalid controls fall back to defaults', () => {
  const rows = sample(64);
  const params = { macdFast: '3', macdSlow: '5', macdSignal: 2, rsiPeriod: 6, kdjPeriod: 4 };
  const out = I.calculate(rows, params), base = I.calculate(rows);
  const close = rows.map(b => b.close);
  const slow = tools.ema(close, 5), dif = tools.ema(close, 3).map((a, i) => a - slow[i]);
  const dea = tools.ema(dif, 2);
  assert.equal(out.macdDif[3], null);
  near(out.macdDif[4], dif[4]);
  assert.equal(out.macdHist[4], null);
  near(out.macdHist[5], 2 * (dif[5] - dea[5]));
  assert.deepEqual(out.rsi, tools.rsi(close, 6));
  near(out.k[3], tools.kdj(rows, 4).k[3]);
  for (const key of ['ma5', 'ema12', 'ema26', 'bollMid', 'obv', 'atr']) assert.deepEqual(out[key], base[key]);
  assert.deepEqual(I.normalize({ macdFast: 28, macdSlow: 20, rsiPeriod: 1, atrPeriod: Infinity,
    kdjPeriod: 501, bollStd: -1, bollPeriod: 4.2, macdSignal: true, extra: 3 }), I.defaults);
});

test('close-only rows retain price tools, missing volume does not stand for zero', () => {
  const rows = [10, 11, 11, 10, 9, 8, 9, 10].map(bar);
  rows[4].volume = 0;
  rows[5].volume = null;
  rows[7].volume = -1;
  assert.deepEqual(I.calculate(rows).obv, [0, 5, 5, -10, -10, null, 0, null]);
  const complete = sample(70);
  const quotes = complete.map((b, i) => ({
    date: new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10), close: b.close,
  }));
  const out = I.calculate(quotes), full = I.calculate(complete);
  for (const key of ['atr', 'obv', 'k', 'd', 'j']) assert.ok(out[key].every(v => v === null));
  for (const key of ['ma20', 'rsi', 'ema12', 'macdHist', 'bollUpper']) assert.deepEqual(out[key], full[key]);
  complete[30].high = complete[30].close - 1;
  const gap = I.calculate(complete);
  assert.equal(gap.atr[30], null);
  assert.equal(gap.k[31], null);
  assert.deepEqual(gap.rsi, full.rsi);
  assert.deepEqual(gap.obv, full.obv);
});

test('all series are aligned, causal, gap-safe and leave input unchanged', () => {
  const rows = sample(360);
  rows[255] = null;
  rows[270].close = NaN;
  rows.forEach(Object.freeze);
  Object.freeze(rows);
  const all = I.calculate(rows), prefix = I.calculate(rows.slice(0, 252));
  const restarted = I.calculate(rows.slice(271));
  for (const key of keys) {
    assert.equal(all[key].length, rows.length);
    assert.ok(all[key].every(value => value === null || Number.isFinite(value)));
    assert.deepEqual(all[key].slice(0, 252), prefix[key], key);
    assert.equal(all[key][255], null, key);
    assert.equal(all[key][270], null, key);
    assert.deepEqual(all[key].slice(271), restarted[key], key);
  }
});
