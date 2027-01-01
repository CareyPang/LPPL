'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const PA = require('../app/paper-account.js');
const seedPath = path.resolve(__dirname, '../../data/market/paper_account_seed.json');
const seed = JSON.parse(fs.readFileSync(seedPath, 'utf8'));

const BANNED_RE = /建议买入|值得买入|必涨|高胜率|保本|稳赚|NaN|undefined/;

test('paper account seed has valid 2026 holdout replay summary and LHB cross-veto watch queue', () => {
  assert.equal(seed.schema, 'paper_account.v1');
  assert.equal(seed.asof, '2026-12-31');
  assert.equal(seed.summary.init_capital, 1000000);
  assert.ok(seed.summary.equity > 1200000);
  assert.equal(seed.summary.n_trades, 27);
  assert.ok(seed.summary.max_dd_pct > -10 && seed.summary.max_dd_pct < 0);
  assert.equal(seed.open_positions.length, 0);
  assert.equal(seed.staged_orders.length, 0);
  assert.equal(seed.regime_budget.state, 'climax_cap');

  const watchCodes = seed.watch_queue.map((w) => w.code);
  assert.ok(watchCodes.includes('600198'), 'Grade-A M&A hard catalyst 600198 should be in watch_queue');
  assert.ok(!watchCodes.includes('002439'), 'LHB hot-money dump stock 002439 must be cross-vetoed');
  assert.ok(!watchCodes.includes('002474'), 'LHB retail-dump red-light stock 002474 must be cross-vetoed');
});

test('calcTrialPosition applies 4-layer sizing: ATR inverse risk cap, regime cap, and drawdown breaker', () => {
  const stdPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 4.5,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: 0,
  });
  assert.equal(stdPlan.allowed, true);
  assert.equal(stdPlan.qty % 100, 0);
  assert.ok(stdPlan.weightPct <= 25.1 && stdPlan.weightPct >= 23.5);

  // High ATR (10%) shrinks position weight below 25% S-tier cap
  const highVolPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 10.0,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: 0,
  });
  assert.ok(highVolPlan.weightPct < 16.0 && highVolPlan.weightPct < stdPlan.weightPct);

  // Drawdown <= -8% halves position size
  const ddHalfPlan = PA.calcTrialPosition({
    capital: 1000000,
    tier: 'S',
    price: 15.0,
    atrPct: 4.5,
    regimeMult: 1.0,
    regimeMaxExp: 0.80,
    ddPct: -8.5,
  });
  assert.ok(Math.abs(ddHalfPlan.weightPct - stdPlan.weightPct * 0.5) < 1.0);

  // Halted regime blocks entry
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

test('renders positions, trades, skipped views and scales session-only capital cleanly without banned words', () => {
  const posHtml = PA.html(seed, { tab: 'positions', trialCapital: 500000 });
  assert.match(posHtml, /双核量化规则模拟账户/);
  assert.match(posHtml, /本机试算折算：50\.00万本金/);
  assert.match(posHtml, /当前实盘持仓：0 只/);
  assert.match(posHtml, /大唐电信/);
  assert.match(posHtml, /不构成买卖依据或投资建议/);
  assert.match(posHtml, /<svg class="pa-svg"/);
  assert.doesNotMatch(posHtml, BANNED_RE);

  const tradesHtml = PA.html(seed, { tab: 'trades', tradeFilter: 'lhb' });
  assert.match(tradesHtml, /启明星辰/);
  assert.match(tradesHtml, /26留存回放/);
  assert.doesNotMatch(tradesHtml, BANNED_RE);

  const skippedHtml = PA.html(seed, { tab: 'skipped' });
  assert.match(skippedHtml, /09:25/);
  assert.doesNotMatch(skippedHtml, BANNED_RE);
});
