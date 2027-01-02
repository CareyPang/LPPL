'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const PA = require('../app/paper-account.js');
const seedPath = path.resolve(__dirname, '../../data/market/paper_account_seed.json');
const seed = JSON.parse(fs.readFileSync(seedPath, 'utf8'));

const BANNED_RE = /建议买入|值得买入|必涨|高胜率|保本|稳赚|NaN|undefined/;

test('paper account seed has realistic dynamic slippage summary and LHB cross-veto watch queue', () => {
  assert.equal(seed.schema, 'paper_account.v1');
  assert.equal(seed.asof, '2026-12-31');
  assert.equal(seed.summary.init_capital, 1000000);
  assert.ok(seed.summary.equity > 1180000);
  assert.equal(seed.summary.n_trades, 26);
  assert.ok(seed.summary.avg_buy_slip_bps > 20, 'Dynamic buy slippage should average >20bp');
  assert.ok(seed.summary.avg_sell_slip_bps > 20, 'Dynamic sell slippage should average >20bp');
  assert.ok(seed.summary.max_dd_pct > -10 && seed.summary.max_dd_pct < 0);
  assert.equal(seed.open_positions.length, 0);
  assert.equal(seed.staged_orders.length, 0);
  assert.equal(seed.regime_budget.state, 'climax_cap');

  const watchCodes = seed.watch_queue.map((w) => w.code);
  assert.ok(watchCodes.includes('600198'), 'Grade-A M&A hard catalyst 600198 should be in watch_queue');
  assert.ok(!watchCodes.includes('002439'), 'LHB hot-money dump stock 002439 must be cross-vetoed');
  assert.ok(!watchCodes.includes('002474'), 'LHB retail-dump red-light stock 002474 must be cross-vetoed');
});

test('sweepOrderBook, dynamic slippage, liquidity participation cap, and live ticket evaluation work accurately', () => {
  const asks = [[10.40, 20], [10.42, 30], [10.45, 50], [10.80, 100]];
  const sw = PA.sweepOrderBook('buy', asks, 8000, 10.50);
  assert.equal(sw.sweptShares, 8000);
  assert.equal(sw.levelsUsed, 3);
  assert.ok(Math.abs(sw.vwap - 10.42625) < 1e-4);

  // Large 5M capital on thin 0.8B daily turnover stock triggers 10% opening window participation cap
  const cappedPlan = PA.calcTrialPosition({
    capital: 5000000,
    tier: 'S',
    track: 'L-R9_Clean',
    price: 12.0,
    atrPct: 5.0,
    openPct: 4.5,
    dayAmtYi: 0.8,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: 0,
  });
  assert.equal(cappedPlan.partialCapped, true);
  assert.ok(cappedPlan.slipBps >= 25);

  // Live L1 one-word limit-up with zero asks cancels order instead of faking fill
  const onewordTkt = PA.evaluateLiveOrderTicket(
    { code: '002268', name: '电科网安', track: 'L-R9_Clean', open_min_pct: 2.0, open_max_pct: 6.5 },
    { price: 19.80, open: 19.80, prev_close: 18.00, book: { asks: [], bids: [[19.80, 50000]], limit_up: 19.80 } },
    200000,
  );
  assert.equal(onewordTkt.action, 'CANCELED_ONEWORD');

  // Executable live L1 ticket sweeps 5-level asks and computes Stoikov micro-price & WOBI_5
  const execTkt = PA.evaluateLiveOrderTicket(
    { code: '002268', name: '电科网安', track: 'L-R9_Clean', open_min_pct: 2.0, open_max_pct: 6.5 },
    {
      price: 18.60, open: 18.54, prev_close: 18.00,
      book: { asks: [[18.60, 200], [18.62, 500]], bids: [[18.59, 900]], outer_lots: 6000, inner_lots: 3000, amount_yuan: 4.5e7, volume_lots: 24200, limit_up: 19.80 },
    },
    200000,
  );
  assert.equal(execTkt.action, 'EXECUTABLE_LIMIT');
  assert.ok(execTkt.fillPx >= 18.60);
  assert.ok(execTkt.wobi5 > 0.25);
  assert.ok(execTkt.microPx > 18.595);

  // Toxic ask-wall dump (WOBI_5 <= -0.60 and activeBuyPct < 32% on underwater open) triggers hard veto
  const toxicTkt = PA.evaluateLiveOrderTicket(
    { code: '000066', name: '中国长城', track: 'LHB-R3_B3', tier: 'A', open_min_pct: -5.5, open_max_pct: 3.5 },
    {
      price: 14.65, open: 14.70, prev_close: 15.00,
      book: { asks: [[14.65, 1800], [14.66, 2200]], bids: [[14.64, 80]], outer_lots: 1200, inner_lots: 6800, amount_yuan: 3.0e7, volume_lots: 20400, limit_up: 16.50 },
    },
    200000,
  );
  assert.equal(toxicTkt.action, 'VETOED_TOXIC_BOOK');

  // Healthy underwater A-tier LHB splits 60% first tranche; relayFreeze also throttles 50%
  const splitTkt = PA.evaluateLiveOrderTicket(
    { code: '000066', name: '中国长城', track: 'LHB-R3_B3', tier: 'A', open_min_pct: -5.5, open_max_pct: 3.5 },
    {
      price: 14.72, open: 14.70, prev_close: 15.00,
      book: { asks: [[14.72, 600]], bids: [[14.71, 700]], outer_lots: 5500, inner_lots: 4500, amount_yuan: 3.5e7, volume_lots: 23800, limit_up: 16.50 },
    },
    200000,
    { relayFreeze: true, auctionFrames: [{ hm: '09:21', pct: 8.8, bid_depth_yuan: 4.0e7 }] },
  );
  assert.equal(splitTkt.action, 'EXECUTABLE_LIMIT');
  assert.equal(splitTkt.isSplit60, true);
  assert.equal(splitTkt.throttledHalf, true);
  assert.equal(splitTkt.trajTag, 'FAKE_LIMIT_CANCEL_WARN');

  // Seal monitor flags thin decaying seal (<25% peak retention and <1.2% seal/turnover)
  const sealAlert = PA.evaluateSealMonitor(
    { seal_monitor: { peak_seal_yuan: 6.0e7 } },
    { book: { asks: [], bids: [[12.10, 5000]], amount_yuan: 8.5e8 } },
  );
  assert.equal(sealAlert.sealed, true);
  assert.equal(sealAlert.alert, true);

  // Consecutive two >70% seal drops with seal/turnover <1.5% triggers shadow preemptive lock signal
  const shadowSeal = PA.evaluateSealMonitor(
    { seal_monitor: { peak_seal_yuan: 3.0e8 } },
    { book: { asks: [], bids: [[12.10, 7000]], amount_yuan: 9.0e8 } },
    [250000, 50000, 7000],
  );
  assert.equal(shadowSeal.sealed, true);
  assert.equal(shadowSeal.twoDrop70, true);
  assert.equal(shadowSeal.preemptiveShadow, true);
  assert.match(shadowSeal.label, /阴影抢跑锁利信号/);
});

test('calcTrialPosition applies 4-layer sizing: ATR inverse risk cap, regime cap, and drawdown breaker', () => {
  const stdPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 4.5,
    openPct: 3.0,
    dayAmtYi: 12.0,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: 0,
  });
  assert.equal(stdPlan.allowed, true);
  assert.equal(stdPlan.qty % 100, 0);
  assert.ok(stdPlan.weightPct <= 25.2 && stdPlan.weightPct >= 23.0);

  const highVolPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 10.0,
    openPct: 3.0,
    dayAmtYi: 12.0,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: 0,
  });
  assert.ok(highVolPlan.weightPct < 16.0 && highVolPlan.weightPct < stdPlan.weightPct);

  const ddHalfPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 4.5,
    openPct: 3.0,
    dayAmtYi: 12.0,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: -8.5,
  });
  assert.ok(Math.abs(ddHalfPlan.weightPct - stdPlan.weightPct * 0.5) < 1.0);

  const halted = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 4.5,
    regimeMult: 0.0,
    regimeMaxExp: 0.0,
    ddPct: 0,
  });
  assert.equal(halted.allowed, false);
  assert.equal(halted.qty, 0);
});

test('renders pipeline, positions, trades, skipped, and events views cleanly without banned words', () => {
  const posHtml = PA.html(seed, {
    tab: 'positions',
    trialCapital: 500000,
    liveQuotes: {
      sh600198: {
        price: 10.42, open: 10.25, prev_close: 10.00,
        book: { asks: [[10.42, 300], [10.43, 500]], bids: [[10.41, 400]], amount_yuan: 3.2e7, limit_up: 11.00 },
      },
    },
  });
  assert.match(posHtml, /双核量化规则模拟账户/);
  assert.match(posHtml, /竞价轨迹与温度/);
  assert.match(posHtml, /09:20–09:25 竞价四帧轨迹/);
  assert.match(posHtml, /Cloudflare DO 亚分钟边缘撮合/);
  assert.match(posHtml, /真实月频夏普（扣2%无风险）/);
  assert.match(posHtml, /1\.34 \/ 4\.46/);
  assert.match(posHtml, /5年全周期夏普 1\.03/);
  assert.match(posHtml, /券商逐笔交割单 \(54\)/);
  assert.match(posHtml, /DSR=67\.0%/);
  assert.match(posHtml, /前3单占/);
  assert.doesNotMatch(posHtml, /2\.21/);

  // Even when given a legacy V3 JSON whose summary.sharpe was 2.21, computeRealisticRiskMetrics recomputes true monthly Sharpe (~1.34) from nav_series
  const legacyV3 = JSON.parse(JSON.stringify(seed));
  delete legacyV3.summary.sharpe_method;
  legacyV3.summary.sharpe = 2.21;
  const legacyHtml = PA.html(legacyV3, { tab: 'positions' });
  assert.doesNotMatch(legacyHtml, /2\.21/);
  assert.match(legacyHtml, /1\.34 \/ 4\.46/);
  assert.match(posHtml, /本机试算折算：50\.00万本金/);
  assert.match(posHtml, /大唐电信/);
  assert.match(posHtml, /盘口微观结构策略四代演进/);
  assert.match(posHtml, /历史重算/);
  assert.match(posHtml, /不构成买卖依据或投资建议/);
  assert.match(posHtml, /<svg class="pa-svg"/);
  assert.doesNotMatch(posHtml, BANNED_RE);

  const tradesHtml = PA.html(seed, { tab: 'trades', tradeFilter: 'lhb' });
  assert.ok(!seed.closed_trades.some((t) => t.code === '002439'), 'Hardcoded 12-28 002439 must not be in closed_trades');
  assert.match(tradesHtml, /海洋王/);
  assert.doesNotMatch(tradesHtml, /stock\.html\?code=002439/);
  assert.match(tradesHtml, /无未来函数因果时间线核验/);
  assert.match(tradesHtml, /【买入理由】/);
  assert.match(tradesHtml, /【卖出理由】/);
  assert.match(tradesHtml, /止盈·连板断板尾盘锁利/);
  assert.match(tradesHtml, /14:50:00/);
  assert.match(tradesHtml, /09:30:05/);
  assert.doesNotMatch(tradesHtml, BANNED_RE);

  const deliveryHtml = PA.html(seed, { tab: 'delivery', deliveryFilter: 'all' });
  assert.match(deliveryHtml, /DL26-054/);
  assert.match(deliveryHtml, /DL26-001/);
  assert.match(deliveryHtml, /导出券商交割单 CSV \(54笔\)/);
  assert.match(deliveryHtml, /止损·盘中破VWAP反核/);
  assert.match(deliveryHtml, /【买入理由】/);
  assert.match(deliveryHtml, /【卖出理由·/);
  assert.doesNotMatch(deliveryHtml, BANNED_RE);
  const csvOut = PA.buildDeliveryCsv(seed, 1.0);
  assert.match(csvOut, /交割单号,关联交易单,成交时间\(精确到秒\)/);
  assert.match(csvOut, /DL26-054,PA26-026,2026-12-23 09:45:05/);

  const skippedHtml = PA.html(seed, { tab: 'skipped' });
  assert.match(skippedHtml, /09:25/);
  assert.doesNotMatch(skippedHtml, BANNED_RE);

  const eventsHtml = PA.html(seed, { tab: 'events' });
  assert.match(eventsHtml, /TAIL_EXIT_145[05]/);
  assert.doesNotMatch(eventsHtml, BANNED_RE);
});
