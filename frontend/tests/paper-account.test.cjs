'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const PA = require('../app/paper-account.js');
const seedPath = path.resolve(__dirname, '../../data/market/paper_account_seed.json');
const seed = JSON.parse(fs.readFileSync(seedPath, 'utf8'));

const BANNED_RE = /建议买入|值得买入|必涨|高胜率|保本|稳赚|NaN|undefined/;

test('paper account seed has realistic dynamic slippage summary, dual accounts, and LHB cross-veto watch queue', () => {
  assert.equal(seed.schema, 'paper_account.v1');
  assert.equal(seed.asof, '2026-12-31');
  assert.equal(seed.summary.init_capital, 1000000);
  assert.ok(seed.summary.equity > 1280000);
  assert.equal(seed.summary.n_trades, 32);
  assert.equal(seed.summary.n_open_positions, 2);
  assert.ok(seed.summary.avg_buy_slip_bps > 20, 'Dynamic buy slippage should average >20bp');
  assert.ok(seed.summary.avg_sell_slip_bps > 20, 'Dynamic sell slippage should average >20bp');
  assert.ok(seed.summary.max_dd_pct > -10 && seed.summary.max_dd_pct < 0);
  assert.equal(seed.open_positions.length, 2);
  assert.equal(seed.staged_orders.length, 0);
  assert.equal(seed.regime_budget.state, 'climax_cap');
  assert.ok(seed.accounts && seed.accounts.caitian_v2 && seed.accounts.wujiang_v1);
  assert.equal(seed.accounts.wujiang_v1.summary.n_trades, 11);
  assert.ok(Array.isArray(seed.caitian_real_comparison) && seed.caitian_real_comparison.length >= 12);

  const watchCodes = seed.watch_queue.map((w) => w.code);
  assert.ok(watchCodes.includes('600198'), 'Grade-A M&A hard catalyst 600198 should be in watch_queue');
  assert.ok(!watchCodes.includes('002439'), 'Already-held 002439 must not duplicate in watch_queue');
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
  assert.match(posHtml, /账户 A · 双核彩田波段 V2/);
  assert.match(posHtml, /账户 B · 乌江望月超短快刀/);
  assert.match(posHtml, /双账户同屏对比/);
  assert.match(posHtml, /50%底仓·MA10骑乘/);
  assert.match(posHtml, /电科网安/);
  assert.match(posHtml, /启明星辰/);
  assert.match(posHtml, /盘后榜预警·次日09:30清仓/);
  assert.match(posHtml, /【盘后龙虎榜清仓预警】/);
  assert.match(posHtml, /14528万/);
  assert.match(posHtml, /非手工跟单彩田实盘/);
  assert.match(posHtml, /【建仓理由】/);
  assert.match(posHtml, /【半仓锁利】/);
  assert.match(posHtml, /彩田路·主号/);
  assert.match(posHtml, /中军换庄穿透/);
  assert.match(posHtml, /日内做 T（T\+0）增强模块/);
  assert.match(posHtml, /检验未通过 · 维持关闭/);
  assert.match(posHtml, /T1c · 高位脉冲倒T/);
  assert.match(posHtml, /T2 · 强趋势踩支撑右侧止跌正T/);
  assert.match(posHtml, /竞价轨迹与温度/);
  assert.match(posHtml, /09:20–09:25 竞价四帧轨迹/);
  assert.match(posHtml, /Cloudflare DO 亚分钟边缘撮合/);
  assert.match(posHtml, /真实月频夏普（扣2%无风险）/);
  assert.match(posHtml, /1\.32 \/ 6\.17/);
  assert.match(posHtml, /5年全周期夏普 1\.03/);
  assert.match(posHtml, /券商逐笔交割单 \(68\)/);
  assert.match(posHtml, /DSR=66\.8%/);
  assert.match(posHtml, /前3单占/);
  assert.doesNotMatch(posHtml, /2\.21/);

  // Even when given a legacy V3 JSON whose summary.sharpe was 2.21, computeRealisticRiskMetrics recomputes true monthly Sharpe (~1.32) from nav_series
  const legacyV3 = JSON.parse(JSON.stringify(seed));
  delete legacyV3.summary.sharpe_method;
  delete legacyV3.accounts.caitian_v2.summary.sharpe_method;
  legacyV3.summary.sharpe = 2.21;
  legacyV3.accounts.caitian_v2.summary.sharpe = 2.21;
  const legacyHtml = PA.html(legacyV3, { tab: 'positions' });
  assert.doesNotMatch(legacyHtml, /2\.21/);
  assert.match(legacyHtml, /1\.32 \/ 6\.17/);
  assert.match(posHtml, /本机试算折算：50\.00万本金/);
  assert.match(posHtml, /大唐电信/);
  assert.match(posHtml, /双核彩田波段策略 V2 · 正交消融演进/);
  assert.match(posHtml, /历史重算/);
  assert.match(posHtml, /不构成买卖依据或投资建议/);
  assert.match(posHtml, /<svg class="pa-svg"/);
  assert.doesNotMatch(posHtml, BANNED_RE);

  const tradesHtml = PA.html(seed, { tab: 'trades', tradeFilter: 'lhb' });
  assert.ok(!seed.closed_trades.some((t) => t.code === '002474'), 'Retail-trap red-light 002474 must not be in closed_trades');
  assert.match(tradesHtml, /海洋王/);
  assert.match(tradesHtml, /启明星辰/);
  assert.match(tradesHtml, /国光电器/);
  assert.doesNotMatch(tradesHtml, /stock\.html\?code=002474/);
  assert.doesNotMatch(tradesHtml, /u=0\.|动态EB/);
  assert.match(tradesHtml, /无未来函数因果时间线核验/);
  assert.match(tradesHtml, /【买入理由】/);
  assert.match(tradesHtml, /【卖出理由】/);
  assert.match(tradesHtml, /止盈·断板站稳5日线半仓锁利/);
  assert.match(tradesHtml, /14:50:00/);
  assert.match(tradesHtml, /09:30:05/);
  assert.doesNotMatch(tradesHtml, BANNED_RE);

  const deliveryHtml = PA.html(seed, { tab: 'delivery', deliveryFilter: 'all' });
  assert.match(deliveryHtml, /DL26-068/);
  assert.match(deliveryHtml, /DL26-001/);
  assert.match(deliveryHtml, /导出券商交割单 CSV \(68笔\)/);
  assert.match(deliveryHtml, /止损·盘中跌破均价线反核离场/);
  assert.match(deliveryHtml, /【买入交割】/);
  assert.match(deliveryHtml, /【半仓锁利交割】/);
  assert.doesNotMatch(deliveryHtml, BANNED_RE);
  const csvOut = PA.buildDeliveryCsv(seed, 1.0);
  assert.match(csvOut, /交割单号,关联交易单,成交时间\(精确到秒\)/);
  assert.match(csvOut, /DL26-068,PA26-032,2026-12-31 14:50:05/);

  // Wujiang Wangyue V2 (20cm statutory volatility-parity) account view renders cleanly with 300 20cm & Main Board trades, 5D audit, and zero banned words
  const wjTradesHtml = PA.html(seed, { account: 'wujiang_v1', tab: 'trades', tradeFilter: 'all' });
  assert.match(wjTradesHtml, /乌江望月超短主线快刀模拟账户/);
  assert.match(wjTradesHtml, /中国巨石/);
  assert.match(wjTradesHtml, /川金诺/);
  assert.match(wjTradesHtml, /创业板300 20cm \(5\)/);
  assert.match(wjTradesHtml, /EPV=13\.33/);
  assert.match(wjTradesHtml, /DSR=38\.9%/);
  assert.doesNotMatch(wjTradesHtml, BANNED_RE);
  assert.doesNotMatch(wjTradesHtml, /u=0\.|动态EB/);

  // Wujiang trial calculator enforces 10%/20% statutory volatility parity (Main 28%/8% vs ChiNext 20cm 14%/4%)
  const wjMainPlan = PA.calcTrialPosition({ capital: 1000000, tier: 'S', track: 'WJ_Main_Dragon', price: 15.0, atrPct: 6.0, openPct: 3.0, dayAmtYi: 15.0, regimeMult: 1.0, regimeMaxExp: 0.56, ddPct: 0 });
  const wj20Plan = PA.calcTrialPosition({ capital: 1000000, tier: 'S', track: 'WJ_20cm_Dragon', price: 15.0, atrPct: 9.0, openPct: 3.0, dayAmtYi: 15.0, regimeMult: 1.0, regimeMaxExp: 0.56, ddPct: 0 });
  assert.ok(wjMainPlan.weightPct >= 26.5 && wjMainPlan.weightPct <= 28.1);
  assert.ok(wj20Plan.weightPct >= 13.0 && wj20Plan.weightPct <= 14.2);

  // Dual-account side-by-side comparison, 50/50 orthogonal portfolio synergy & 2026 Caitian Real-LHB matrix view
  const cmpHtml = PA.html(seed, { account: 'compare' });
  assert.match(cmpHtml, /data-pa-dual-svg="1"/);
  assert.match(cmpHtml, /50\/50 双核正交均衡组合/);
  assert.match(cmpHtml, /\+22\.21%/);
  assert.match(cmpHtml, /1\.67/);
  assert.match(cmpHtml, /彩田路 V1 vs V2 vs 2026 真实龙虎榜实盘全量逐战对比矩阵/);
  assert.match(cmpHtml, /电科网安/);
  assert.match(cmpHtml, /启明星辰/);
  assert.match(cmpHtml, /国光电器/);
  assert.match(cmpHtml, /榕基软件/);
  assert.match(cmpHtml, /太极股份/);
  assert.doesNotMatch(cmpHtml, BANNED_RE);

  const skippedHtml = PA.html(seed, { tab: 'skipped' });
  assert.match(skippedHtml, /09:25/);
  assert.doesNotMatch(skippedHtml, BANNED_RE);

  const eventsHtml = PA.html(seed, { tab: 'events' });
  assert.match(eventsHtml, /TAIL_EXIT_145[05]/);
  assert.doesNotMatch(eventsHtml, BANNED_RE);
});
