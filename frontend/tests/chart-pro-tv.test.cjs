'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const LPPLChart = require('../app/lppl-chart.js');
const Indicators = require('../app/chart-indicators.js');
const TvStudies = require('../app/chart-tv-studies.js');
const Strategies = require('../app/chart-strategies.js');
const Paper = require('../app/chart-paper.js');
const TvGuide = require('../app/chart-tv-guide.js');

const day = (i) => new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10);
const mkBar = (i, o, h, l, c, v = 10000) => ({ date: day(i), time: day(i), open: o, high: h, low: l, close: c, volume: v });

test('LPPLChart.visibleExtremes locates exact high and low in visible window and ignores whitespace', () => {
  const candles = [
    mkBar(0, 100, 110, 95, 105),
    mkBar(1, 105, 130, 102, 125),
    mkBar(2, 125, 128, 90, 92),
    mkBar(3, 92, 108, 88, 104),
    mkBar(4, 104, 115, 100, 112),
  ];
  const full = LPPLChart.visibleExtremes(candles, { from: 0, to: 10 });
  assert.equal(full.high.price, 130);
  assert.equal(full.high.index, 1);
  assert.equal(full.low.price, 88);
  assert.equal(full.low.index, 3);

  const sub = LPPLChart.visibleExtremes(candles, { from: 2, to: 4 });
  assert.equal(sub.high.price, 128);
  assert.equal(sub.low.price, 88);
});

test('ChartIndicators.calculateVolumeExtras computes causal MA5, MA10, and volRatio without altering calculate() keys', () => {
  const bars = Array.from({ length: 15 }, (_, i) => mkBar(i, 10, 11, 9, 10, (i + 1) * 1000));
  const extras = Indicators.calculateVolumeExtras(bars);
  assert.equal(extras.volMa5[3], null);
  assert.equal(extras.volMa5[4], 3000);
  assert.equal(extras.volMa10[8], null);
  assert.equal(extras.volMa10[9], 5500);
  // volRatio at index 5 = vol[5] / volMa5[4] = 6000 / 3000 = 2.0 (excludes current bar from baseline)
  assert.equal(extras.volRatio[4], null);
  assert.equal(extras.volRatio[5], 2);
});

test('Kalman Velocity Trend Channel is strictly causal and tracks regime reversals', () => {
  const prices = [];
  for (let i = 0; i < 30; i++) prices.push(100 - i * 0.8);
  for (let i = 0; i < 40; i++) prices.push(76 + i * 1.4);
  for (let i = 0; i < 30; i++) prices.push(132 - i * 1.2);
  const bars = prices.map((c, i) => mkBar(i, c - 0.3, c + 1.5, c - 1.5, c, 20000));
  const full = TvStudies.kalmanVelocityChannel(bars);
  const prefix = TvStudies.kalmanVelocityChannel(bars.slice(0, 60));
  assert.deepEqual(full.mid.slice(0, 60), prefix.mid);
  assert.deepEqual(full.velocity.slice(0, 60), prefix.velocity);
  assert.ok(full.velocity[55] > 0, 'uptrend velocity should be positive');
  assert.ok(full.velocity[95] < 0, 'downtrend velocity should be negative');
  assert.ok(full.upper[55] > full.mid[55] && full.lower[55] < full.mid[55]);
});

test('Penumbra Liquidity detects causal Spring and Double Top Sweep with invalidation levels', () => {
  const bars = [];
  for (let i = 0; i < 60; i++) bars.push(mkBar(i, 100, 102, 98, 100));
  // Swing low at index 10 (confirmed causally at index 15)
  bars[10] = mkBar(10, 97, 99, 90, 96);
  // Spring at index 20: wick pierces 90 down to 87, closes back above 90 at 94
  bars[20] = mkBar(20, 91, 95, 87, 94);
  // Two similar swing highs at index 30 and index 42 (double top within 1.5%)
  bars[30] = mkBar(30, 108, 115, 106, 109);
  bars[42] = mkBar(42, 109, 115.5, 107, 110);
  // Sweep above 115.5 at index 52, closing back below 115.5
  bars[52] = mkBar(52, 114, 118, 111, 112);

  const full = TvStudies.penumbraLiquidity(bars);
  const prefix = TvStudies.penumbraLiquidity(bars.slice(0, 25));
  assert.deepEqual(full.support.slice(0, 25), prefix.support);
  const spring = full.events.find((e) => e.kind === 'spring');
  assert.ok(spring, 'should detect Spring liquidity sweep');
  assert.equal(spring.index, 20);
  assert.equal(spring.invalidation, 87);

  const dtSweep = full.events.find((e) => e.kind === 'double_top_sweep');
  assert.ok(dtSweep, 'should detect Double Top Sweep');
  assert.equal(dtSweep.index, 52);
  assert.equal(dtSweep.invalidation, 118);
});

test('DeMARK 9-13 detects Buy Setup 9, Perfected 9, TDST, and Countdown 13 causally', () => {
  const bars = [];
  let px = 200;
  for (let i = 0; i < 45; i++) {
    px -= 2;
    bars.push(mkBar(i, px + 1, px + 2, px - 1.5, px));
  }
  const dm = TvStudies.demarkSequential(bars);
  const first9 = dm.buySetup.indexOf(9);
  assert.ok(first9 >= 12, 'first buy setup 9 requires >= 4 + 9 - 1 bars');
  assert.equal(dm.buyPerfected[first9], true);
  assert.ok(Number.isFinite(dm.tdstResistance[first9]));
  assert.ok(dm.buyCountdown.includes(13), 'sustained downtrend should complete TD Buy 13');
  const first13 = dm.buyCountdown.indexOf(13);
  assert.ok(first13 - first9 >= 12, 'DeMark 12-bar separation rule must hold');
  // Strict causality check
  const prefix = TvStudies.demarkSequential(bars.slice(0, first9 + 1));
  assert.deepEqual(dm.buySetup.slice(0, first9 + 1), prefix.buySetup);
});

test('Eliades Cycle Projections produces causal offset MAs and target boxes', () => {
  const bars = [];
  for (let i = 0; i < 70; i++) {
    const c = 100 + 12 * Math.sin(i / 5.5);
    bars.push(mkBar(i, c - 0.5, c + 1.5, c - 1.5, c));
  }
  const full = TvStudies.eliadesCycles(bars);
  const prefix = TvStudies.eliadesCycles(bars.slice(0, 40));
  assert.deepEqual(full.offsetShort.slice(0, 40), prefix.offsetShort);
  assert.deepEqual(full.projHigh.slice(0, 40), prefix.projHigh);
  assert.ok(full.boxes.some((b) => b.direction === 'up'), 'should project upward cycle box');
  assert.ok(full.boxes.some((b) => b.direction === 'down'), 'should project downward cycle box');
});

test('All 4 new TradingView strategies run cleanly through ChartPaper T+1 simulation', () => {
  const bars = [];
  for (let i = 0; i < 140; i++) {
    const wave = 100 + 18 * Math.sin(i / 8) + (i > 70 ? (i - 70) * 0.25 : -i * 0.12);
    bars.push(mkBar(i, wave - 0.6, wave + 2.2, wave - 2.2, wave, 15000));
  }
  const cfg = { capital: 100000, fee: 3, slip: 5, minimum: 5, tax: 5, lot: 100 };
  for (const id of ['kalman_vtc', 'penumbra_sweep', 'demark_9_13', 'eliades_cycles']) {
    const res = Strategies.run(Paper, id, bars, bars[0].date, cfg);
    assert.ok(Number.isFinite(res.total), id + ' total equity must be finite');
    assert.equal(res.strategy, id);
    assert.ok(res.assessment && res.assessment.tests.length === 1);
  }
});

test('chart.html wires TV studies, right-side TV guide card, and chart-drawing defaults magnet snap to ON', () => {
  const chartHtml = fs.readFileSync(path.join(__dirname, '..', 'chart.html'), 'utf8');
  assert.match(chartHtml, /app\/chart-tv-studies\.js/);
  assert.match(chartHtml, /app\/chart-tv-guide\.js/);
  assert.match(chartHtml, /id="tv-guide-card"/);
  for (const study of ['kalman', 'penumbra', 'demark', 'cycles']) {
    assert.match(chartHtml, new RegExp(`data-study="${study}"`));
  }
  const drawingJs = fs.readFileSync(path.join(__dirname, '..', 'app', 'chart-drawing.js'), 'utf8');
  assert.match(drawingJs, /var magnet = prefs\.magnet !== false;/);
  const paperJs = fs.readFileSync(path.join(__dirname, '..', 'app', 'chart-paper.js'), 'utf8');
  assert.match(paperJs, /return \{render,runStrategy\};/);
});

test('ChartTvGuide.summarizeLive produces causal live readouts and backtest summaries for all 4 TV studies', () => {
  const bars = [];
  for (let i = 0; i < 140; i++) {
    const wave = 100 + 18 * Math.sin(i / 8) + (i > 70 ? (i - 70) * 0.25 : -i * 0.12);
    bars.push(mkBar(i, wave - 0.6, wave + 2.2, wave - 2.2, wave, 15000));
  }
  const summary = TvGuide.summarizeLive(bars, {
    tvStudies: TvStudies,
    strategies: Strategies,
    paper: Paper,
    context: { assetType: 'stock', market: 'cn', code: 'sz300502' },
    daily: true,
    closeOnly: false,
  });
  assert.equal(TvGuide.GUIDES.length, 4);
  for (const key of ['kalman', 'penumbra', 'demark', 'cycles']) {
    const item = summary.items[key];
    assert.ok(item, 'missing summary item for ' + key);
    assert.ok(item.snapshot && item.snapshot.reading.length > 0);
    assert.ok(item.backtest, 'daily OHLC bars should include quick backtest for ' + key);
    assert.ok(item.buyRule && item.sellRule && item.legend.length >= 3);
  }
  // Intraday / non-daily mode still provides indicator reading without running daily backtest
  const intraday = TvGuide.summarizeLive(bars, {
    tvStudies: TvStudies,
    strategies: Strategies,
    paper: Paper,
    daily: false,
  });
  assert.equal(intraday.items.kalman.backtest, null);
  assert.ok(intraday.items.kalman.snapshot.reading.includes('中轨'));
});
