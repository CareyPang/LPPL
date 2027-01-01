'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const assert = require('node:assert/strict');
const AG = require('../app/auction-gate.js');

test('prefixing, board limits, and Tencent timestamp parsing', () => {
  assert.equal(AG.toPrefixedCode('002045'), 'sz002045');
  assert.equal(AG.toPrefixedCode('605255'), 'sh605255');
  assert.equal(AG.toPrefixedCode('688808'), 'sh688808');
  assert.equal(AG.toPrefixedCode('830799'), 'bj830799');
  assert.equal(AG.toPrefixedCode('sz003029'), 'sz003029');
  assert.equal(AG.boardLimitPct('002045', '国光电器'), 10);
  assert.equal(AG.boardLimitPct('300502', '新易盛'), 20);
  assert.equal(AG.boardLimitPct('688808', '联讯仪器'), 20);
  assert.equal(AG.boardLimitPct('830799', '艾融软件'), 30);
  assert.equal(AG.boardLimitPct('000001', '*ST样例'), 5);
  assert.deepEqual(AG.parseQuoteDateTime('20261231092503'), {
    date: '2026-12-31',
    hhmm: '09:25',
    minuteOfDay: 565,
  });
});

test('strictly guards signal date and pre-09:25 auction window', () => {
  const item = { code: '003029', name: '吉大正元', rule: 'accel', groupKey: 'l_r7', groupLabel: '路线一·L-R7 #1', rank: 1 };
  const sameDay = AG.evaluate(item, { open: 27.52, prev_close: 25.96, price: 28.56, pct: 10.02, time: '20261230150000' }, { signalAsof: '2026-12-30' });
  assert.equal(sameDay.status, 'waiting');
  assert.match(sameDay.label, /待次日 09:25/);

  const preAuction = AG.evaluate(item, { open: 29.80, prev_close: 28.56, price: 29.80, pct: 4.34, time: '20261231092210' }, { signalAsof: '2026-12-30' });
  assert.equal(preAuction.status, 'pre');
  assert.match(preAuction.label, /预竞价未锁定/);
});

test('evaluates acceleration modes (L-R8 vs #1 win mode), pullback nuclear reject, LHB gate, and G1 block', () => {
  const r7 = { code: '003029', name: '吉大正元', rule: 'accel', groupKey: 'l_r7', groupLabel: '路线一·L-R7 #1', rank: 1 };
  // +4.5% passes both L-R8 (+2%~+6%) and #1 win mode (+3%~+8%)
  const qMid = { open: 29.85, prev_close: 28.56, price: 30.10, pct: 5.39, time: '20261231092600' };
  assert.equal(AG.evaluate(r7, qMid, { signalAsof: '2026-12-30', accelMode: 'x2' }).status, 'pass');
  assert.equal(AG.evaluate(r7, qMid, { signalAsof: '2026-12-30', accelMode: 'win' }).status, 'pass');

  // +6.8% overheats in L-R8 (+2%~+6%) but passes in #1 win mode (+3%~+8%)
  const qHigh = { open: 30.50, prev_close: 28.56, price: 31.00, pct: 8.54, time: '20261231092600' };
  assert.equal(AG.evaluate(r7, qHigh, { signalAsof: '2026-12-30', accelMode: 'x2' }).status, 'overheat');
  assert.equal(AG.evaluate(r7, qHigh, { signalAsof: '2026-12-30', accelMode: 'win' }).status, 'pass');

  // +9.94% is oneword limit-up (unbuyable)
  const qOneWord = { open: 31.40, prev_close: 28.56, price: 31.42, pct: 10.01, time: '20261231092600' };
  assert.equal(AG.evaluate(r7, qOneWord, { signalAsof: '2026-12-30', accelMode: 'win' }).status, 'oneword');

  // G1 retreat hard-blocks otherwise passing candidates
  const blocked = AG.evaluate(r7, qMid, { signalAsof: '2026-12-30', regimeBlocked: true, accelMode: 'x2' });
  assert.equal(blocked.status, 'blocked');
  assert.equal(blocked.rawPass, true);
  assert.match(blocked.label, /退潮停手/);

  // Pullback young: -6.79% nuclear gap-down rejected (like 2026-12-31 002045); -2.5% strict5 is watch (awaits 09:40 5m confirmation, never blind 09:25 buy); +2.5% overheat
  const pb = { code: '002045', name: '国光电器', rule: 'pullback_young', groupKey: 'young', groupLabel: '路线二·回调早修 #1', rank: 1 };
  assert.equal(AG.evaluate(pb, { open: 10.70, prev_close: 11.48, price: 10.36, pct: -9.76, time: '20261231093900' }, { signalAsof: '2026-12-30' }).status, 'reject');
  const pbDip = AG.evaluate(pb, { open: 11.20, prev_close: 11.48, price: 11.55, pct: 0.61, time: '20261231093900' }, { signalAsof: '2026-12-30' });
  assert.equal(pbDip.status, 'watch');
  assert.match(pbDip.label, /待09:40确认/);
  assert.equal(AG.evaluate(pb, { open: 11.55, prev_close: 11.48, price: 11.60, pct: 1.05, time: '20261231093900' }, { signalAsof: '2026-12-30' }).status, 'watch');
  assert.equal(AG.evaluate(pb, { open: 11.80, prev_close: 11.48, price: 11.90, pct: 3.66, time: '20261231093900' }, { signalAsof: '2026-12-30' }).status, 'overheat');

  // LHB pick/green without caitianMode: +2%~+7% passes; negative gap strictly rejected
  const lhb = { code: '002439', name: '启明星辰', rule: 'lhb_pick', groupKey: 'lhb_pick', groupLabel: '纯买精选 #1', rank: 1 };
  assert.equal(AG.evaluate(lhb, { open: 22.15, prev_close: 21.30, price: 22.50, pct: 5.63, time: '20261231092600' }, { signalAsof: '2026-12-30' }).status, 'pass');
  const lhbWeak = AG.evaluate(lhb, { open: 21.06, prev_close: 21.30, price: 21.60, pct: 1.41, time: '20261231092600' }, { signalAsof: '2026-12-30' });
  assert.equal(lhbWeak.status, 'reject');
  assert.match(lhbWeak.label, /低开禁吸/);

  // Caitian mode-decoupled gates: M1/M3 non-limit [-6%, +3.5%] passes -1.9% open; M2 limit-up [-2%, +6.5%] passes -0.9% open
  const ctM13 = { code: '002439', name: '启明星辰', rule: 'lhb_pick', groupKey: 'lhb_pick', groupLabel: '★ 彩田合体', caitianMode: 'caitian_m13', rank: 1 };
  const ctM13Eval = AG.evaluate(ctM13, { open: 17.26, prev_close: 17.60, price: 18.20, pct: 3.41, time: '20261229092600' }, { signalAsof: '2026-12-28' });
  assert.equal(ctM13Eval.status, 'pass');
  assert.match(ctM13Eval.label, /彩田低平开/);
  assert.equal(AG.evaluate(ctM13, { open: 18.45, prev_close: 17.60, price: 18.10, pct: 2.84, time: '20261229092600' }, { signalAsof: '2026-12-28' }).status, 'overheat');

  const ctM2 = { code: '002212', name: '天融信', rule: 'lhb_pick', groupKey: 'lhb_pick', groupLabel: '★ 彩田单核', caitianMode: 'caitian_m2', rank: 1 };
  assert.equal(AG.evaluate(ctM2, { open: 9.24, prev_close: 9.32, price: 10.25, pct: 9.98, time: '20261229092600' }, { signalAsof: '2026-12-28' }).status, 'pass');
  assert.equal(AG.evaluate(ctM2, { open: 8.95, prev_close: 9.32, price: 8.80, pct: -5.58, time: '20261229092600' }, { signalAsof: '2026-12-28' }).status, 'reject');
});

test('renders leaders and LHB live panels safely with escaping and zero banned words', () => {
  const leaders = AG.collectLeaders({
    asof: '2026-12-30',
    l_r7: { picks: [{ code: '605255', name: '<b>天普</b>', score: 0.31, streak: 2, risk_flags: ['成交额<3亿'] }] },
    rules: [{ key: 'Z2', picks: [{ code: '003029', name: '吉大正元', score: 0.43, streak: 2 }] }],
    pullback_watch: {
      leaderlab_young: { picks: [{ code: '002045', name: '国光电器', stop_ref_atr: 10.42 }] },
      dh: { D: [{ code: '000908', name: '石药景峰' }], H: [] },
    },
  });
  assert.equal(leaders.length, 4);

  const html = AG.renderPanel({
    scope: 'leaders',
    signalAsof: '2026-12-30',
    regime: { phase: '退潮', block_entry: true, reason: '上涨占比 25.2% < 30%' },
    items: leaders,
    quotes: {
      sh605255: { open: 31.00, prev_close: 29.81, price: 30.50, pct: 2.31, time: '20261231092600' },
      sz003029: { open: 31.40, prev_close: 28.56, price: 31.42, pct: 10.01, time: '20261231092600' },
      sz002045: { open: 10.70, prev_close: 11.48, price: 10.36, pct: -9.76, time: '20261231093900' },
    },
    sourceLabel: '腾讯实时直连',
  });
  assert.match(html, /龙头双轨 09:25 实时竞价筛选/);
  assert.match(html, /G1 退潮硬停手已触发/);
  assert.match(html, /退潮停手（禁开）/);
  assert.match(html, /一字买不到/);
  assert.match(html, /核按钮低开/);
  assert.match(html, /成交额&lt;3亿/);
  assert.ok(!html.includes('<b>天普</b>'));
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);

  // LHB when picks & hold_green are empty falls back to risk monitoring
  const lhbRiskItems = AG.collectLhb({
    picks: [],
    hold_green: [],
    caution_orange: [{ code: '002474', name: '榕基软件', net: 1.6e8, caitian_exit: false }],
    escape_red: [{ code: '002451', name: '摩恩电气', net: -4e7 }],
  });
  assert.equal(lhbRiskItems.length, 2);
  const lhbHtml = AG.renderPanel({
    scope: 'lhb',
    signalAsof: '2026-12-30',
    items: lhbRiskItems,
    quotes: {
      sz002474: { open: 7.10, prev_close: 7.60, price: 6.95, pct: -8.55, time: '20261231092600' },
    },
    sourceLabel: '腾讯实时直连',
  });
  assert.match(lhbHtml, /龙虎榜 09:25 实时竞价筛选/);
  assert.match(lhbHtml, /今日龙虎榜纯买精选与绿灯锁仓均为 <b>0 只<\/b>/);
  assert.match(lhbHtml, /核按钮低开（警示）/);
  assert.doesNotMatch(lhbHtml, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);
});

test('mountLeaders falls back to archived auction_gate_latest.json when live quote fails', async () => {
  AG.resetCache();
  const listeners = {};
  const host = {
    isConnected: true,
    innerHTML: '',
    addEventListener(type, fn) { listeners[type] = fn; },
  };
  const api = {
    async quote() { throw new Error('worker_timeout'); },
    async fetchResult(rel) {
      if (rel === 'market/auction_gate_latest.json') {
        return {
          data: {
            schema: 'auction_gate.v1',
            trade_date: '2026-12-31',
            recorded_at: '2026-12-31T09:26:10+08:00',
            leaders: [
              { code: '003029', open: 29.80, prev_close: 28.56, price: 29.80, open_pct: 4.34, quote_time: '20261231092600' },
            ],
            lhb: [],
          },
        };
      }
      return { data: null };
    },
  };
  const st = AG.mountLeaders(host, {
    asof: '2026-12-30',
    market_regime: { phase: '发酵', block_entry: false },
    l_r7: { picks: [{ code: '003029', name: '吉大正元', score: 0.43, streak: 2 }] },
  }, api);
  // Wait for async refresh + fallback
  await new Promise(r => setTimeout(r, 20));
  if (st && st.timer) clearInterval(st.timer);
  assert.equal(st.sourceLabel, '后端 09:26 存档兜底');
  assert.match(host.innerHTML, /竞价通过（L-R8 \+2%~\+6%）/);
  assert.match(host.innerHTML, /\+4\.34%/);
});

test('market.html wires auction-gate.js in leaders and LHB tabs without modifying lppl-data.js', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
  const drJs = fs.readFileSync(path.join(__dirname, '..', 'app', 'daily-review.js'), 'utf8');
  const lhbJs = fs.readFileSync(path.join(__dirname, '..', 'app', 'lhb-strategy.js'), 'utf8');
  assert.match(html, /<script src="app\/auction-gate\.js"><\/script>/);
  assert.match(html, /AuctionGate\.mountLhb/);
  assert.match(drJs, /data-leaders-auction-host/);
  assert.match(drJs, /AuctionGate\.mountLeaders/);
  assert.match(lhbJs, /data-lhb-auction-host/);
});

test('enriches pullback_young at 09:40 via intraday_5m_latest.json and renders S5 ignition observation safely', () => {
  const m5Doc = {
    schema: 'intraday_5m_gate.v1',
    trade_date: '2026-12-31',
    items: [
      {
        code: '002045',
        name: '国光电器',
        track: 'pullback_young',
        status_0940: 'reject_0940',
        label_0940: '09:40 分时转弱淘汰',
        detail_0940: '09:40 受制于 VWAP 下方；第二根低点未抬高',
      },
      {
        code: '300502',
        name: '新易盛',
        track: 'pullback_young',
        status_0940: 'watch_0940',
        label_0940: '09:40 站回VWAP观察（strict5）',
        detail_0940: '满足低开下探+低点抬高+双站回昨收与VWAP；2021–2024缩量期未过全周期检验，仅作前瞻观察',
      },
      {
        code: '000881',
        name: '中广核技',
        track: 'first_board_s',
        status_0940: 'watch_0940',
        label_0940: '09:40 放量点火观察（10m量24%）',
        am10_ret_pct: 3.45,
      },
    ],
  };
  // Stale intraday doc (trade_date <= signalAsof) must be ignored
  assert.equal(AG.intraday5mToMap(m5Doc, '2026-12-31'), null);

  const parsed = AG.intraday5mToMap(m5Doc, '2026-12-30');
  assert.ok(parsed);
  assert.equal(parsed.sIgnitionWatches.length, 1);

  const pbFail = { code: '002045', name: '国光电器', rule: 'pullback_young', groupKey: 'young', groupLabel: '路线二·回调早修 #1', rank: 1 };
  const pbOk = { code: '300502', name: '新易盛', rule: 'pullback_young', groupKey: 'young', groupLabel: '路线二·回调早修 #2', rank: 2 };
  const quotes = {
    sz002045: { open: 11.20, prev_close: 11.48, price: 11.05, pct: -3.75, time: '20261231094200' },
    sz300502: { open: 156.00, prev_close: 160.00, price: 161.20, pct: 0.75, time: '20261231094200' },
  };
  const evFail = AG.evaluate(pbFail, quotes.sz002045, { signalAsof: '2026-12-30', intraday5mMap: parsed.byTrackCode });
  assert.equal(evFail.status, 'reject');
  assert.equal(evFail.label, '09:40 分时转弱淘汰');

  const evOk = AG.evaluate(pbOk, quotes.sz300502, { signalAsof: '2026-12-30', intraday5mMap: parsed.byTrackCode });
  assert.equal(evOk.status, 'watch');
  assert.match(evOk.label, /09:40 站回VWAP观察/);

  const html = AG.renderPanel({
    scope: 'leaders',
    signalAsof: '2026-12-30',
    regime: { phase: '修复', block_entry: false },
    items: [pbFail, pbOk],
    quotes,
    intraday5mMap: parsed.byTrackCode,
    sIgnitionWatches: parsed.sIgnitionWatches,
    sourceLabel: '腾讯实时直连',
  });
  assert.match(html, /09:40 分时转弱淘汰/);
  assert.match(html, /09:40 站回VWAP观察（strict5）/);
  assert.match(html, /09:40 首板池（S5）站稳 VWAP 点火观察/);
  assert.match(html, /中广核技/);
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);
});
