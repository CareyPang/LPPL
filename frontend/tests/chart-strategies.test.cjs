'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const strategies = require('../app/chart-strategies.js');
const paper = require('../app/chart-paper.js');

const cfg = {capital:10000, fee:0, slip:0, minimum:0, tax:0, lot:1};
// Synthetic sessions. Every bar spans close ± 2 unless explicitly changed.
const day = i => new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10);
const series = (warmup, tail = []) => Array(warmup).fill(100).concat(tail).map((close, i) =>
  ({date:day(i), open:close, high:close + 2, low:close - 2, close}));
const run = (id, bars, start = 0, imported = []) =>
  strategies.run(paper, id, bars, day(start), cfg, imported);
const sides = signals => signals.map(s => [s.day, s.side]);
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-10, actual + ' != ' + expected);

test('squeeze: 20-day residuals need 39 bars, regression endpoint uses only the last 20 residuals', () => {
  near(strategies.regressionEnd([3, 5, 7, 9]), 9);
  near(strategies.regressionEnd([3, 2, 1, 0]), 0);
  assert.deepEqual(strategies.study('squeeze', series(38)).points, []);
  const bars = series(39, [120, 100, 100]);
  const {points, signals} = strategies.study('squeeze', bars);
  assert.deepEqual(points[0], {day:day(38), value:0, compressed:true, released:false});
  // EMA-free check: close mean = 101, channel midpoint = (122 + 98) / 2.
  // The last residual is 14.5 after 19 zeroes. Sxx for indices 0..19 is 665.
  near(points[1].value, 14.5 * (1/20 + 9.5**2/665));
  assert.deepEqual(points.filter(p => p.released).map(p => p.day), [day(39)]);
  assert.ok(points[2].value > 0 && points[2].value < points[1].value);
  assert.deepEqual(sides(signals.filter(s => s.side === 'buy')), [[day(39), 'buy']]);
  assert.ok(signals.some(s => s.day === day(40) && s.side === 'sell'));
  assert.equal(strategies.study('squeeze', series(39, [80, 70])).signals.some(s => s.side === 'buy'), false);
});

test('squeeze: warm up before the requested start, queue on close, execute at next open only', () => {
  const bars = series(39, [120, 100, 100]);
  bars[40].open = 102;
  bars[41].open = 99;
  const first = run('squeeze', bars.slice(0, 40), 39);
  assert.equal(first.points.length, 1);
  assert.equal(first.pending.day, day(39));
  assert.equal(first.pending.side, 'buy');
  assert.equal(first.trades.length, 0);
  assert.equal(first.qty, 0);
  const next = run('squeeze', bars.slice(0, 41), 39);
  assert.equal(next.trades[0].price, 102);
  assert.equal(next.qty, 98);
  assert.equal(next.pending.side, 'sell');
  assert.equal(next.closed, 0);
  const end = run('squeeze', bars, 39);
  assert.deepEqual(end.trades.map(x => [x.decision, x.day, x.price, x.qty]),
    [[day(39), day(40), 102, 98], [day(40), day(41), 99, 98]]);
  assert.equal(end.realized, -294);
  assert.equal(end.total, 9706);
  assert.equal(end.closed, 1);
  assert.equal(end.pending, null);
  assert.equal(run('squeeze', bars, 40).trades.length, 0, 'no borrowed position from before start');
});

test('squeeze: include overnight gaps in true range and consume a release only once', () => {
  // At 115 the BB half-width is 6.54. A 17-point true range makes KC 6.975,
  // so ignoring the overnight gap (KC 6) would give a spurious early signal.
  const bars = series(39, [115, 120, 130]);
  const {points, signals} = strategies.study('squeeze', bars);
  assert.deepEqual(points.slice(1).map(p => [p.compressed, p.released]),
    [[true,false],[false,true],[false,false]]);
  assert.deepEqual(signals.filter(s => s.side === 'buy').map(s => s.day), [day(40)]);
});

test('a positive release with weakening momentum exits a filled position but enters from cash', () => {
  // The new release overlaps the exit rule. Use the actual position after fills.
  const bars = series(39, [117, 106, 104]);
  const [first, middle, last] = strategies.study('squeeze', bars).points.slice(-3);
  assert.ok(first.released && middle.compressed && last.released);
  assert.ok(middle.value > first.value && last.value < middle.value && last.value > 0);
  const held = run('squeeze', bars);
  assert.equal(held.trades.length, 1);
  assert.equal(held.trades[0].price, 106);
  assert.ok(held.qty > 0);
  assert.equal(held.pending?.day, day(41));
  assert.equal(held.pending?.side, 'sell');
  const exited = run('squeeze', series(39, [117, 106, 104, 103]));
  assert.equal(exited.trades[1].price, 103);
  assert.equal(exited.qty, 0);
  assert.equal(run('squeeze', bars, 41).pending?.side, 'buy');
  bars[40].open = null;
  const rejected = run('squeeze', bars);
  assert.equal(rejected.qty, 0);
  assert.match(rejected.trades[0].error, /开盘价/);
  assert.equal(rejected.pending?.side, 'buy');
});

test('EMA: only crossovers after 60 observed closes count, OHLC extremes are optional', () => {
  const bars = series(60, [110, 111, 70, 85, 80]).map(({date, open, close}) => ({date, open, close}));
  assert.match(run('ema', bars.slice(0, 60)).warnings.join(' '), /61/);
  assert.deepEqual(sides(strategies.study('ema', bars).signals), [[day(60), 'buy'], [day(62), 'sell']]);
  assert.equal(strategies.study('ema', series(59, [110, 112, 114])).signals.length, 0,
    'staying above the slow EMA must not replay a crossover during warmup');
  assert.deepEqual(run('ema', bars).trades.map(t => [t.day, t.side, t.price]),
    [[day(61), 'buy', 111], [day(63), 'sell', 85]]);
  assert.equal(run('ema', bars, 61).trades.length, 0);
});

test('breakout: exclude today, require strict breaches, use 20 prior highs but only 10 prior lows', () => {
  const bars = series(20, [102, 105, 110, 98, 95, 96]);
  bars[8].low = 50; // Inside the prior 20 at the sell, outside the prior 10.
  const {signals} = strategies.study('breakout', bars);
  assert.deepEqual(sides(signals), [[day(21), 'buy'], [day(22), 'buy'], [day(24), 'sell']]);
  const result = run('breakout', bars);
  assert.deepEqual(result.trades.map(x => [x.decision, x.day]), [[day(21), day(22)], [day(24), day(25)]]);
  assert.equal(result.closed, 1);
  bars[2].high = 110;
  assert.equal(strategies.study('breakout', bars).signals.some(s => s.side === 'buy'), false);
});

test('breakout: the 20 highs for entry and the 10 lows for exit are independently required', () => {
  const bars = series(20, [105, ...Array(11).fill(100), 95]);
  bars[5].low = null; // No missing highs for the breakout at index 20.
  bars[21].high = null; // Outside the last ten sessions by the exit.
  bars[30].high = null; // A missing high never erases a known low.
  const result = run('breakout', bars);
  assert.equal(result.trades[0]?.decision, day(20));
  assert.equal(result.trades[0]?.day, day(21));
  assert.equal(result.pending?.day, day(32));
  assert.equal(result.pending?.side, 'sell');
  assert.deepEqual(result.warnings, []);
  bars[30].low = null;
  assert.equal(run('breakout', bars).pending, null, 'incomplete low channel cannot authorize an exit');
});

test('missing extremes reset squeeze warmup and suppress unsupported breakouts', () => {
  const bars = series(79);
  bars[39].low = null;
  assert.deepEqual(strategies.study('squeeze', bars).points.map(p => p.day), [day(38),day(78)]);
  assert.match(run('squeeze', bars.slice(0, 78), 39).warnings.join(' '), /39/);
  const broken = series(20, [130]);
  broken[12].high = undefined;
  const result = run('breakout', broken);
  assert.match(result.warnings.join(' '), /20/);
  assert.equal(result.pending, null);
  assert.throws(() => strategies.study('unknown', bars), /策略不可用/);
});

test('CSV: scope imported daily decisions to the replay, suppress duplicate position intent, preserve the input', () => {
  const bars = series(7);
  const imported = ['buy','sell','buy','buy','sell','sell','buy','sell'].map((side,i) =>
    Object.freeze({day:day(i),side}));
  const result = run('csv', bars, 1, Object.freeze(imported));
  assert.deepEqual(result.trades.map(x => [x.decision, x.day, x.side, x.pct]), [
    [day(2), day(3), 'buy', 100], [day(4), day(5), 'sell', 100]
  ]);
  assert.equal(result.qty, 0);
  assert.deepEqual(result.pending, {day:day(6),side:'buy',pct:100});
  assert.equal(result.curve[0].date, day(1));
  assert.deepEqual(result.points, []);
  assert.equal(imported[2].pct, undefined);
});

test('flatOnly tracks actual fills: a missing buy open creates no sell, a missing sell leaves the position', () => {
  const bars = series(6);
  bars[1].open = null;
  bars[4].open = null;
  const signals = ['buy','sell','buy','sell','buy','sell'].map((side,i) => ({side,day:day(i)}));
  const result = run('csv', bars, 0, signals);
  assert.deepEqual(sides(result.trades), [[day(1),'buy'], [day(3),'buy'], [day(4),'sell']]);
  assert.deepEqual(result.trades.map(t => t.qty), [0,100,0]);
  assert.match(result.trades[0].error, /开盘价/);
  assert.match(result.trades[2].error, /开盘价/);
  assert.equal(result.qty, 100);
  assert.equal(result.closed, 0);
  assert.equal(result.pending.side, 'sell');
});

test('an empty or not-yet-started replay returns a warning and no trades, including a populated CSV', () => {
  for (const id of ['squeeze','ema','breakout','csv']) {
    for (const bars of [[],series(2)]) {
      const result = run(id,bars,2,[{day:day(2),side:'buy'}]);
      assert.match(result.warnings.join(' '), /策略起点|没有可用行情/);
      assert.deepEqual(result.trades, []);
      assert.equal(result.pending, null);
      assert.equal(result.total, cfg.capital);
    }
  }
});

test('every known prefix reproduces signals, points, fills and equity without reading later prices or imported decisions', () => {
  const all = series(60, [120, 101, 95, 80, 90, 104, 140, 102, 120, 80]);
  const imported = [60,62,64,67,69].map((i,n) => ({day:day(i),side:n%2?'sell':'buy'}));
  for (const id of ['squeeze','ema','breakout','csv']) {
    const full = run(id,all,0,imported);
    const signals = id === 'csv' ? imported : strategies.study(id,all).signals;
    assert.ok(full.trades.length > 0, id + ' fixture should exercise fills');
    for (let count=1; count<=all.length; count++) {
      const bars = all.slice(0,count), end = bars.at(-1).date;
      const prefix = run(id,bars,0,imported);
      if (id !== 'csv') {
        assert.deepEqual(strategies.study(id,bars).signals, signals.filter(s => s.day <= end));
      }
      assert.deepEqual(prefix.points, full.points.filter(p => p.day <= end));
      assert.deepEqual(prefix.trades, full.trades.filter(t => t.day <= end));
      assert.deepEqual(prefix.curve, full.curve.slice(0,count));
      if (count < all.length) {
        const laterFill = full.trades.find(t => t.decision === end);
        assert.equal(prefix.pending?.side, laterFill?.side, id + ' pending order on ' + end);
      }
    }
  }
});
