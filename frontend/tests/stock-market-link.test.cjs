'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const assert = require('node:assert/strict');

globalThis.AuctionGate = require('../app/auction-gate.js');
const SML = require('../app/stock-market-link.js');

test('evaluates and renders full cross-market linkage for vetted, vetoed, LHB, event, and Boll-WR stocks safely', () => {
  const dailyReview = {
    asof: '2026-12-31',
    market_regime: { asof: '2026-12-31', phase: '高潮', block_entry: false, breadth: 0.858, sealed: 78, limit_down: 17 },
    l_r7: {
      clean_picks: [{ code: '003029', name: '吉大正元', streak: 3, score: 0.45, reason: '商用密码' }],
      vetoed_picks: [{ code: '000573', name: '<b>粤宏远A</b>', streak: 2, veto_reasons: ['同业独苗（缺板块共振）', '龙虎榜游资出货（彩田路净卖1719万）'] }],
    },
    pullback_watch: {
      leaderlab_young: { picks: [{ code: '002432', name: '九安医疗', days_from_peak: 4, drawdown_pct: 9.2, stop_ref_atr: 57.8 }] },
      dh: { date: '2026-12-31', D: [], H: [] },
    },
    rules: [],
  };
  const lhbSeats = {
    asof: '2026-12-31',
    strategy: {
      picks: [],
      hold_green: [{ code: '003029', name: '吉大正元', net: 99000000, tag: '绿灯锁仓·结构干净', reason: '两机构锁仓净买', action_hint: '顺势确认' }],
      caution_orange: [{ code: '000573', name: '粤宏远A', net: -17190000, tag: '橙灯谨慎·游资兑现', reason: '彩田路卖出' }],
      escape_red: [],
    },
    youzi: [
      { alias: '彩田路', chips: [{ side: 'out', code: '000573', name: '粤宏远A', amount: 17190000 }] },
    ],
  };
  const eventForecast = {
    current: {
      close: {
        date: '2027-01-04',
        label: '收盘后',
        picks: [{ code: '003029', name: '吉大正元', catalyst_grade: 'A级', catalyst_reason: '行业政策催化', news: [{ title: '密码新规印发' }] }],
        watch: [],
        out: [{ code: '000573', name: '粤宏远A', reason: '利空拦截：澄清公告' }],
        sector_events: [],
      },
    },
  };
  const bollWrScan = {
    schema: 'boll_wr_scan.v1',
    asof: '2026-12-31',
    b_selected: [{ code: '002432', name: '九安医疗', bollb: 0.17, wrma: 0.91, init_stop_25: 55.4 }],
    b_near: [],
    t1_leaders: [],
  };

  // 1. Vetoed stock (000573) shows L-R7 veto reasons, LHB Caitian sell, and Event bearish block
  const mVeto = SML.evaluateStockLink({
    code: '000573',
    name: '<b>粤宏远A</b>',
    dailyReview,
    lhbSeats,
    eventForecast,
    bollWrScan,
  });
  const htmlVeto = SML.renderHtml(mVeto);
  assert.match(htmlVeto, /大盘门控 · 高潮/);
  assert.match(htmlVeto, /L-R7 风控硬否决拦截/);
  assert.match(htmlVeto, /彩田路净卖1719万/);
  assert.match(htmlVeto, /彩田路 卖 1719万/);
  assert.match(htmlVeto, /事件驱动·利空拦截/);
  assert.ok(!htmlVeto.includes('<b>粤宏远A</b>'));
  assert.doesNotMatch(htmlVeto, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);

  // 2. Clean #1 stock (003029) with next-day 09:25 live quote
  const mClean = SML.evaluateStockLink({
    code: 'sz003029',
    name: '吉大正元',
    quote: { open: 32.60, prev_close: 31.42, price: 33.10, pct: 5.35, time: '20270104092600' },
    dailyReview,
    lhbSeats,
    eventForecast,
    bollWrScan,
  });
  const htmlClean = SML.renderHtml(mClean);
  assert.match(htmlClean, /连板精选 L-R7 #1/);
  assert.match(htmlClean, /绿灯锁仓·结构干净/);
  assert.match(htmlClean, /事件驱动·收盘后精选 \[A级\]/);
  assert.match(htmlClean, /09:25 竞价核对/);
  assert.match(htmlClean, /竞价通过（L-R8 \+2%~\+6%）/);
  assert.doesNotMatch(htmlClean, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);

  // 3. Pullback + Boll-WR stock (002432) shows both ATR defense references
  const htmlPb = SML.renderHtml(SML.evaluateStockLink({
    code: '002432',
    name: '九安医疗',
    dailyReview,
    lhbSeats,
    eventForecast,
    bollWrScan,
  }));
  assert.match(htmlPb, /0\.8×ATR10 防守参考 57\.80/);
  assert.match(htmlPb, /2\.5ATR 防守参考 55\.40/);
});

test('mountForStock hides card during historical replay and wires cleanly in stock.html without touching lppl-data.js', async () => {
  SML.resetBundleCache();
  const host = { hidden: false, innerHTML: 'old' };
  const res = await SML.mountForStock(host, { code: '600519', isReplay: true }, { fetchResult: async () => ({ data: {} }) });
  assert.equal(res, null);
  assert.equal(host.hidden, true);
  assert.equal(host.innerHTML, '');

  const stockHtml = fs.readFileSync(path.join(__dirname, '..', 'stock.html'), 'utf8');
  assert.match(stockHtml, /<script src="app\/stock-market-link\.js"><\/script>/);
  assert.match(stockHtml, /id="stock-market-link"/);
  assert.match(stockHtml, /refreshStockMarketLink/);
  // Ensure #stock-market-link is placed AFTER #stock-tasks-slot so first-screen E2E order holds
  assert.ok(stockHtml.indexOf('id="stock-tasks-slot"') < stockHtml.indexOf('id="stock-market-link"'));
});
