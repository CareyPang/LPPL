'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const WB = require('../app/stock-workbench.js');
const PP = require('../app/price-position.js');
const HS = require('../app/holding-situation.js');

const FORBIDDEN_RE = /高胜率|附历史回测参考|止损位|止盈位|防守止损|止损|止盈|建议买入|建议卖出|建议减仓|分批减仓|逢低低吸|低吸|加仓|建仓|补仓|清仓|仓位控制|目标价|实战应对|立即满仓买入|立刻买入|马上满仓|必涨|稳赚|保证收益|保证盈利|稳赚不赔|无脑买入|全仓抄底|100%\s*赚钱/;

function day(i) {
  return new Date(Date.UTC(2024, 0, 1) + i * 864e5).toISOString().slice(0, 10);
}

function makePricePosition(overrides = {}) {
  const levels = Object.assign({
    date: '2026-12-18',
    close: 12.0,
    h10: 12.8,
    h20: 13.5,
    h60: 15.0,
    ma20: 11.6,
    ma60: 11.2,
    ma120: 10.8,
    l10: 11.1,
    l20: 10.6,
    l60: 9.8,
    amp: 0.028,
  }, overrides.levels || {});
  return Object.assign({
    levels,
    r1: { on: false, low: levels.l10, band: levels.l10 * (1 + 1.5 * levels.amp), high: levels.h10 },
    r2: { on: false, high: levels.h60, floor: levels.h60 * (1 - 1.5 * levels.amp) },
    r3: { median: 0.35, segments: 6, inRebound: false, start: null, level: null, fired: false },
    history: { R1: [], R2: [], R3: [] },
    bars: 300,
    first: '2024-01-01',
  }, overrides, { levels });
}

function makeHoldingSituation(overrides = {}) {
  return Object.assign({
    date: '2026-12-18',
    close: 12.0,
    first: '2024-01-01',
    high: 15.0,
    low: 9.0,
    p: 0.5,
    position: 'middle',
    zg: 12.6,
    zd: 11.0,
    centre: 'inside',
    direction: 1,
    stroke: { dir: 1, low: 10.5, high: 12.4, start: '2026-11-01', end: '2026-12-10', confirmed: '2026-12-15' },
    pending: null,
    buy3: null,
    sell3: null,
    buy3Zg: false,
    h4: false,
    adjusted: true,
    own: { n: 25, median: 0.012, q25: -0.04, q75: 0.07, down_share: 0.44 },
    since: { days: 5, high: 12.3, highDate: '2026-12-17', low: 11.7, lowDate: '2026-12-12' },
    cell: 'middle|inside|up',
    regimes: [],
    stats: { n: 616604, median: -0.0094, q25: -0.071, q75: 0.0594, down_share: 0.5385, dd15_share: 0.2054, rel_median: 0.0003 },
    base: { n: 10483624, median: -0.0044, q25: -0.0714, q75: 0.0689, down_share: 0.517, dd15_share: 0.2377 },
  }, overrides);
}

test('classifies slow-bleed vs panic-crash vs not-deep vs missing cleanly', () => {
  const slowBleed = WB.classifyFallType({
    in_structure: true,
    state: { dd: -0.44, td_since_peak: 240, ret20: -0.03, rv20: 0.26, rv20_pct5y: 0.38 },
    regime: { p_hi_filtered: 0.14 },
  });
  assert.equal(slowBleed.code, 'slow_bleed');
  assert.equal(slowBleed.label, '阴跌型');

  const panicCrash = WB.classifyFallType({
    in_structure: true,
    state: { dd: -0.38, td_since_peak: 32, ret20: -0.22, rv20: 0.72, rv20_pct5y: 0.94 },
    regime: { p_hi_filtered: 0.91 },
  });
  assert.equal(panicCrash.code, 'panic_crash');
  assert.equal(panicCrash.label, '恐慌急跌型');

  const notDeep = WB.classifyFallType({
    in_structure: false,
    state: { dd: -0.08, td_since_peak: 60, ret20: 0.04, rv20: 0.22, rv20_pct5y: 0.45 },
  });
  assert.equal(notDeep.code, 'not_deep');
  assert.equal(notDeep.label, '非深跌');

  const missing = WB.classifyFallType(null, null, null);
  assert.equal(missing.code, 'unknown');
  assert.equal(missing.label, '数据不足');
});

test('high-conviction resonance light stays neutral_wait on mixed or single-factor signals', () => {
  // Single LPPLS cluster without high-position/above-centre/market confirmation -> diagnosis elevated, light stays neutral_wait
  const singleFactorTop = WB.evaluate({
    record: {
      symbol: 'sh600519',
      name: '贵州茅台',
      asof: '2026-12-18',
      top: {
        signal_status: 'signal',
        lppls_confidence: { evidence: 'dev_only', '6-12m': 0.55 },
        scale_clusters: {
          '6-12m': [{ rank: 'main', share: 0.65, n: 6, n_scale: 9, q20_date: '2027-01-05', q80_date: '2027-01-25' }],
        },
      },
    },
    pricePosition: makePricePosition(),
    holdingSituation: makeHoldingSituation({ position: 'middle', centre: 'inside' }),
  });
  assert.equal(singleFactorTop.resonance.code, 'neutral_wait');
  assert.match(singleFactorTop.resonance.headline, /观望 \/ 持有跟踪：当前未触发多因子条件共振/);
  assert.ok(singleFactorTop.scores.topRiskScore > 25);
  assert.ok(singleFactorTop.scores.breakdown.top.length >= 2);
  const renderedHtml = WB.renderHtml(singleFactorTop);
  assert.match(renderedHtml, /多因子条件共振灯（启发式规则，未校准）/);
  assert.match(renderedHtml, /启发式多因子结构观测分（未校准，非回测胜率映射）/);
  assert.doesNotMatch(renderedHtml, /高胜率/);
});

test('fires top_alert, bottom_watch, swing_breakout, and defense_break only when multiple factors agree', () => {
  // 1. top_alert: LPPLS 6-12m cluster + upper range + above centre + market top
  const topRes = WB.evaluate({
    record: {
      symbol: 'sh600519',
      name: '贵州茅台',
      asof: '2026-12-18',
      top: {
        signal_status: 'signal',
        lppls_confidence: { evidence: 'dev_only', '6-12m': 0.78, '12-24m': 0.42 },
        scale_clusters: {
          '6-12m': [{ rank: 'main', share: 0.82, n: 10, n_scale: 12, q20_date: '2027-01-05', q80_date: '2027-01-20' }],
          '12-24m': [{ rank: 'main', share: 0.60, n: 6, n_scale: 10, q20_date: '2027-01-12', q80_date: '2027-02-10' }],
        },
      },
    },
    pricePosition: makePricePosition({ levels: { close: 15.2, h10: 15.6, ma20: 14.0, ma60: 12.8, l10: 13.8 } }),
    holdingSituation: makeHoldingSituation({ close: 15.2, p: 0.92, position: 'upper', centre: 'above', zg: 13.5, zd: 11.8 }),
    marketContext: { indexName: '沪深300', hasTop: true, bottomScore: 0 },
  });
  assert.equal(topRes.resonance.code, 'top_alert');
  assert.equal(topRes.resonance.tone, 'red');
  assert.ok(topRes.scores.topRiskScore >= 70);
  assert.ok(topRes.scores.bottomOppScore <= 25);
  assert.equal(topRes.cards.top.evidence.label, '仅开发段');

  // 2. bottom_watch: slow-bleed deep dip + cooled vol + stop-falling checks + lower position + market bottom resonance
  const botRes = WB.evaluate({
    record: { symbol: 'sz000858', name: '五粮液', asof: '2026-12-18', top: { signal_status: 'no_qualified_fit', lppls_confidence: { evidence: 'dev_only', '6-12m': 0 } } },
    dip: {
      in_structure: true,
      state: { asof: '2026-12-18', close: 10.4, dd: -0.46, td_since_peak: 230, bounce_from_low: 0.08, ret20: 0.04, rv20: 0.25, rv20_pct5y: 0.35, well_dist_below: 0.03 },
      regime: { p_hi_filtered: 0.12 },
      similar: { full: { n: 850, q: { r120: [-0.25, -0.08, 0.09, 0.26, 0.55], mdd120: [-0.35, -0.22, -0.14, -0.07, -0.02] }, p_up120_ge30: 0.31 } },
      first_hit: { fh60: { hist: { U: 0.44, L: 0.29, n: 820 }, rw: { U: 0.31, L: 0.32 } } },
      oos: { label: '样本外未通过，仅描述' },
    },
    pricePosition: makePricePosition({ levels: { close: 10.4, ma20: 10.1, ma60: 11.4, l10: 9.8, h10: 10.8, amp: 0.025 } }),
    holdingSituation: makeHoldingSituation({ close: 10.4, high: 16.0, low: 9.6, p: 0.12, position: 'lower', centre: 'inside', zg: 11.8, zd: 9.9, direction: 1 }),
    marketContext: { indexName: '沪深300', bottomScore: 72, hasTop: false },
  });
  assert.equal(botRes.resonance.code, 'bottom_watch');
  assert.equal(botRes.resonance.tone, 'green');
  assert.equal(botRes.fallType.code, 'slow_bleed');
  assert.ok(botRes.scores.bottomOppScore >= 70);
  assert.equal(botRes.cards.bottom.similarStats.n, 850);

  // 2b. panic-crash with raging volatility MUST NOT fire bottom_watch
  const panicNoBuy = WB.evaluate({
    record: { symbol: 'sz000858', name: '五粮液', asof: '2026-12-18', top: { signal_status: 'no_qualified_fit', lppls_confidence: { evidence: 'dev_only', '6-12m': 0 } } },
    dip: {
      in_structure: true,
      state: { asof: '2026-12-18', close: 9.6, dd: -0.40, td_since_peak: 30, bounce_from_low: 0.01, ret20: -0.24, rv20: 0.78, rv20_pct5y: 0.95 },
      regime: { p_hi_filtered: 0.92 },
    },
    pricePosition: makePricePosition({ levels: { close: 9.6, ma20: 11.2, ma60: 12.6, l10: 9.6, l20: 9.6, amp: 0.068 } }),
    holdingSituation: makeHoldingSituation({ close: 9.6, p: 0.05, position: 'lower', centre: 'below', zg: 12.0, zd: 10.8, direction: -1, h4: true }),
    marketContext: { indexName: '沪深300', bottomScore: 70, hasTop: false },
  });
  assert.notEqual(panicNoBuy.resonance.code, 'bottom_watch');
  assert.equal(panicNoBuy.resonance.code, 'defense_break');
  assert.equal(panicNoBuy.fallType.code, 'panic_crash');

  // 3. swing_breakout: clean trend breakout without top bubble risk
  const brkRes = WB.evaluate({
    record: { symbol: 'sz300750', name: '宁德时代', asof: '2026-12-18', top: { signal_status: 'no_qualified_fit', lppls_confidence: { evidence: 'dev_only', '6-12m': 0 } } },
    pricePosition: makePricePosition({
      levels: { close: 15.4, h10: 15.2, h20: 15.2, h60: 15.0, ma20: 14.2, ma60: 13.1, ma120: 12.4, l10: 13.8 },
      r2: { on: true, high: 15.0, floor: 14.3 },
    }),
    holdingSituation: makeHoldingSituation({ close: 15.4, p: 0.65, position: 'middle', centre: 'above', zg: 14.4, zd: 13.0, direction: 1, buy3: '2026-12-12', buy3Zg: true }),
    marketContext: { indexName: '沪深300', bottomScore: 30, hasTop: false },
  });
  assert.equal(brkRes.resonance.code, 'swing_breakout');
  assert.equal(brkRes.resonance.tone, 'blue');
  assert.ok(brkRes.scores.swingStrengthScore >= 72);
});

test('all three stances (flat / profit / loss) and local costPrice produce tailored playbooks without forbidden wording', () => {
  const baseInputs = {
    record: {
      symbol: 'sh600519',
      name: '贵州茅台',
      asof: '2026-12-18',
      top: {
        signal_status: 'signal',
        lppls_confidence: { evidence: 'dev_only', '6-12m': 0.72 },
        scale_clusters: {
          '6-12m': [{ rank: 'main', share: 0.78, n: 8, n_scale: 10, q20_date: '2027-01-05', q80_date: '2027-01-20' }],
        },
      },
    },
    pricePosition: makePricePosition({ levels: { close: 12.0, h10: 12.8, ma20: 11.6, ma60: 11.2, l10: 11.1 } }),
    holdingSituation: makeHoldingSituation({ close: 12.0, position: 'upper', p: 0.85, centre: 'above', zg: 11.4, zd: 10.2 }),
  };

  const flat = WB.evaluate({ ...baseInputs, stance: 'flat' });
  const profit = WB.evaluate({ ...baseInputs, stance: 'profit', costPrice: 10.0 });
  const loss = WB.evaluate({ ...baseInputs, stance: 'loss', costPrice: 15.0 });

  assert.equal(flat.cards.action.stance, 'flat');
  assert.match(flat.cards.action.headline, /空仓观察/);
  assert.equal(flat.cards.action.costAnalysis, null);

  assert.equal(profit.cards.action.stance, 'profit');
  assert.match(profit.cards.action.headline, /盈利持有观察/);
  assert.ok(Math.abs(profit.cards.action.costAnalysis.pnlPct - 0.2) < 1e-9);
  assert.ok(Math.abs(profit.cards.action.costAnalysis.pnlAtDefensePct - 0.14) < 1e-9);
  assert.match(profit.cards.action.costSummary, /\+20\.0%/);

  assert.equal(loss.cards.action.stance, 'loss');
  assert.match(loss.cards.action.headline, /亏损持有观察/);
  assert.ok(Math.abs(loss.cards.action.costAnalysis.pnlPct + 0.2) < 1e-9);
  assert.ok(Math.abs(loss.cards.action.costAnalysis.toBreakevenPct - 0.25) < 1e-9);
  assert.match(loss.cards.action.costSummary, /−20\.0%.*回到输入成本线对应涨幅 \+25\.0%/);

  // Verify rendered HTML excludes ALL private cost inputs & PnL summaries from AI context and has zero forbidden commands
  const stripAiExcluded = (markup) => markup
    .replace(/<([a-z0-9]+)[^>]*\bdata-ai-exclude\b[^>]*>[\s\S]*?<\/\1>/gi, '');
  for (const [model, secretCost] of [[flat, null], [profit, '10.00'], [loss, '15.00']]) {
    const html = WB.renderHtml(model);
    assert.match(html, /class="swb-cost" data-ai-exclude/);
    assert.match(html, /未经回测检验，页面不提供仓位与操作建议，不构成投资或买卖建议/);
    assert.match(html, /启发式多因子结构观测分（未校准，非回测胜率映射）/);
    assert.doesNotMatch(html, /高胜率/);
    assert.doesNotMatch(html, FORBIDDEN_RE);
    const aiVisible = stripAiExcluded(html);
    if (secretCost) {
      assert.match(html, /class="swb-cost-summary" data-ai-exclude/);
      assert.doesNotMatch(aiVisible, /本地成本算术对照|浮盈|浮亏|回到输入成本线/);
      assert.ok(!aiVisible.includes(secretCost), `private cost ${secretCost} leaked outside data-ai-exclude`);
    }
  }
});

test('all 5 resonance scenarios across all 3 stances contain zero advisory or backtest-reference wording, and fail* evidence prints plain-text failure note beside numbers', () => {
  const scenarios = [
    {},
    {
      record: {
        symbol: 'sh600519',
        asof: '2026-12-18',
        top: {
          signal_status: 'signal',
          lppls_confidence: { evidence: 'fail_i_iii', '6-12m': 0.8, '12-24m': 0.4 },
          scale_clusters: { '6-12m': [{ rank: 'main', share: 0.8, q20_date: '2027-01-05', q80_date: '2027-01-20' }] },
        },
      },
      pricePosition: makePricePosition({ levels: { close: 15.2, h10: 15.6, ma20: 14.0, ma60: 12.8, l10: 13.8 } }),
      holdingSituation: makeHoldingSituation({ close: 15.2, p: 0.9, position: 'upper', centre: 'above', zg: 13.5, zd: 11.8 }),
    },
    {
      dip: {
        in_structure: true,
        state: { asof: '2026-12-18', close: 10.4, dd: -0.46, td_since_peak: 230, bounce_from_low: 0.08, ret20: 0.04, rv20: 0.25, rv20_pct5y: 0.35 },
        regime: { p_hi_filtered: 0.12 },
      },
      pricePosition: makePricePosition({ levels: { close: 10.4, ma20: 10.1, ma60: 11.4, l10: 9.8, h10: 10.8, amp: 0.025 } }),
      holdingSituation: makeHoldingSituation({ close: 10.4, high: 16, low: 9.6, p: 0.12, position: 'lower', centre: 'inside', zg: 11.8, zd: 9.9, direction: 1 }),
      marketContext: { bottomScore: 72, hasTop: false },
    },
    {
      dip: {
        in_structure: true,
        state: { asof: '2026-12-18', close: 9.6, dd: -0.4, td_since_peak: 30, ret20: -0.24, rv20: 0.78, rv20_pct5y: 0.95 },
        regime: { p_hi_filtered: 0.92 },
      },
      pricePosition: makePricePosition({ levels: { close: 9.6, ma20: 11.2, ma60: 12.6, l10: 9.6, amp: 0.068 } }),
      holdingSituation: makeHoldingSituation({ close: 9.6, p: 0.05, position: 'lower', centre: 'below', zg: 12, zd: 10.8, direction: -1, h4: true }),
    },
    {
      pricePosition: makePricePosition({ levels: { close: 15.4, h60: 15, ma20: 14.2, ma60: 13.1, l10: 13.8 }, r2: { on: true, high: 15, floor: 14.3 } }),
      holdingSituation: makeHoldingSituation({ close: 15.4, p: 0.65, position: 'middle', centre: 'above', zg: 14.4, zd: 13.0, direction: 1, buy3: '2026-12-12' }),
    },
  ];
  for (const sc of scenarios) {
    for (const stance of ['flat', 'profit', 'loss']) {
      const html = WB.renderHtml(WB.evaluate({ ...sc, stance, costPrice: stance === 'profit' ? 8 : stance === 'loss' ? 18 : null }));
      assert.doesNotMatch(html, FORBIDDEN_RE, `${stance} leaked forbidden wording`);
    }
  }
  const failHtml = WB.renderHtml(WB.evaluate(scenarios[1]));
  assert.match(failHtml, /2027-01-05 – 2027-01-20（占比 80%）（检验未通过）/);
  assert.match(failHtml, /80\.0%（检验未通过） \/ 40\.0%（检验未通过）/);
});

test('replay mode strictly suppresses post-hoc stats, future market context, and future history frames', () => {
  const inputs = {
    record: {
      symbol: 'sh600519',
      name: '贵州茅台',
      asof: '2025-06-12',
      top: {
        signal_status: 'signal',
        lppls_confidence: { evidence: 'dev_only', '6-12m': 0.55 },
        scale_clusters: {
          '6-12m': [{ rank: 'main', share: 0.7, q20_date: '2025-07-01', q80_date: '2025-07-20' }],
        },
      },
      // Latest-only dip attached to record MUST NOT leak when replay=true
      dip: {
        in_structure: true,
        state: { asof: '2026-12-18', dd: -0.45, td_since_peak: 200 },
        similar: { full: { n: 999, q: { r120: [0, 0, 0.15, 0, 0], mdd120: [0, 0, -0.1, 0, 0] } } },
        oos: { label: '样本外未通过，仅描述' },
      },
    },
    // Even if dip or future marketContext is explicitly passed, replay suppresses post-hoc stats & future marketContext
    dip: {
      in_structure: true,
      state: { asof: '2025-06-12', dd: -0.36, td_since_peak: 180, rv20: 0.25, rv20_pct5y: 0.4 },
      regime: { p_hi_filtered: 0.15 },
      similar: { full: { n: 999, q: { r120: [0, 0, 0.15, 0, 0], mdd120: [0, 0, -0.1, 0, 0] } } },
      first_hit: { fh60: { hist: { U: 0.48, L: 0.22, n: 900 } } },
      oos: { label: '样本外未通过，仅描述' },
    },
    history: {
      frames: [
        { asof: '2025-06-12', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
        // Future frames after replay cutoff MUST be ignored for lock check
        { asof: '2025-06-19', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
        { asof: '2025-06-26', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
      ],
    },
    pricePosition: makePricePosition({ levels: { date: '2025-06-12', close: 12.0 } }),
    holdingSituation: makeHoldingSituation({ date: '2025-06-12', close: 12.0 }),
    marketContext: { asof: '2026-12-18', indexName: '沪深300', bottomScore: 80, hasTop: true },
    replay: true,
  };

  const model = WB.evaluate(inputs);
  assert.equal(model.meta.replay, true);
  assert.equal(model.meta.marketContext, null); // future 2026-12-18 context rejected!
  assert.equal(model.cards.bottom.similarStats, null);
  assert.equal(model.cards.bottom.replaySuppressed, true);
  assert.equal(model.cards.swing.cellStats, null);
  assert.equal(model.cards.swing.replaySuppressed, true);
  // Only 1 frame <= 2025-06-12 so consecutive 3-frame lock must NOT fire using future frames
  assert.equal(model.scores.breakdown.top.some((f) => f.id === 'convergence'), false);

  const html = WB.renderHtml(model);
  assert.match(html, /历史回放模式（截至 2025-06-12）/);
  assert.doesNotMatch(html, /616,604|999|样本外未通过|历史同类深跌对照|历史同结构 24 格统计/);

  // Hardening checks:
  // (a) Explicit future dip.state.asof > replay asof MUST be rejected completely
  const futureDipReplay = WB.evaluate({
    record: {
      symbol: 'sh600519',
      asof: '2025-06-12',
      price_history: {
        dates: ['2025-06-10', '2025-06-12', '2026-12-18'],
        close: [100.0, 105.5, 299.9],
      },
      top: {
        signal_status: 'signal',
        lppls_confidence: { evidence: 'dev_only', '6-12m': 0.55 },
        scale_clusters: { '6-12m': [{ rank: 'main', share: 0.7, q20_date: '2025-07-01', q80_date: '2025-07-20' }] },
      },
    },
    dip: {
      in_structure: true,
      state: { asof: '2026-12-18', close: 299.9, dd: -0.45, td_since_peak: 30, ret20: -0.22, rv20: 0.8 },
    },
    // (b) Descending/unsorted history frames: 3 frames <= asof with the latest 3 having clusters MUST still lock,
    // while unsorted older empty frame must not distort the last-3 check.
    history: {
      frames: [
        { asof: '2025-06-12', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
        { asof: '2025-05-01', clusters: { '6-12m': [] } },
        { asof: '2025-06-05', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
        { asof: '2025-05-29', clusters: { '6-12m': [{ q20_date: '2025-07-01', q80_date: '2025-07-20' }] } },
        { asof: '2025-06-19', clusters: { '6-12m': [] } },
      ],
    },
    replay: true,
  });
  // Future dip (2026-12-18 > 2025-06-12) rejected -> fallType unknown, close uses 2025-06-12 (105.5), NOT 299.9!
  assert.equal(futureDipReplay.fallType.code, 'unknown');
  assert.equal(futureDipReplay.meta.close, 105.5);
  // Sorted <= asof last 3 frames (05-29, 06-05, 06-12) all have clusters -> convergence lock fires cleanly
  assert.equal(futureDipReplay.scores.breakdown.top.some((f) => f.id === 'convergence'), true);
});

test('handles missing and partial data gracefully without fabricating scores', () => {
  const empty = WB.evaluate({});
  assert.equal(empty.scores.topRiskScore, null);
  assert.equal(empty.scores.bottomOppScore, null);
  assert.equal(empty.scores.swingStrengthScore, null);
  assert.equal(empty.resonance.code, 'neutral_wait');
  assert.equal(empty.fallType.code, 'unknown');
  const html = WB.renderHtml(empty);
  assert.match(html, /未计算/);
  assert.doesNotMatch(html, /NaN|undefined/);

  // Real repo fixtures integration: stock_600519_latest.json + overview_latest.json + live PP/HS
  const stockFixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/stock_600519_latest.json'), 'utf8'));
  const marketFixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/stock_600519_market.json'), 'utf8'));
  const overview = JSON.parse(fs.readFileSync(path.join(__dirname, '../../web/mock/data/overview_latest.json'), 'utf8'));
  const bars = Array.isArray(marketFixture.price) ? marketFixture.price : [];
  const pp = PP.view(bars);
  const hs = HS.view(bars, null, stockFixture.price_history);
  const realModel = WB.evaluate({
    record: stockFixture,
    pricePosition: pp,
    holdingSituation: hs,
    marketContext: overview,
    replay: false,
    stance: 'flat',
  });
  assert.equal(realModel.meta.symbol, 'sh600519');
  assert.equal(typeof realModel.scores.topRiskScore, 'number');
  assert.equal(typeof realModel.scores.bottomOppScore, 'number');
  assert.equal(typeof realModel.scores.swingStrengthScore, 'number');
  const realHtml = WB.renderHtml(realModel);
  assert.match(realHtml, /贵州茅台/);
  assert.doesNotMatch(realHtml, /NaN|undefined/);
  assert.doesNotMatch(realHtml, FORBIDDEN_RE);
});

test('mount() switches stances interactively and clears local costPrice when symbol changes', () => {
  const listeners = {};
  const container = {
    innerHTML: '',
    addEventListener(type, fn) { listeners[type] = fn; },
    removeEventListener(type) { delete listeners[type]; },
  };
  let current = {
    record: { symbol: 'sh600519', name: '贵州茅台', asof: '2026-12-18' },
    pricePosition: makePricePosition({ levels: { close: 12.0 } }),
    holdingSituation: makeHoldingSituation({ close: 12.0 }),
  };
  const mounted = WB.mount(container, () => current);
  mounted.render();
  assert.match(container.innerHTML, /data-stance="flat"/);

  mounted.setCostPrice(10.0);
  mounted.setStance('profit');
  assert.equal(mounted.getState().stance, 'profit');
  assert.equal(mounted.getState().costPrice, 10.0);
  assert.match(container.innerHTML, /data-stance="profit"/);
  assert.match(container.innerHTML, /\+20\.0%/);

  // Simulate tab click to loss
  listeners.click({
    target: {
      closest(sel) {
        return sel === '[data-swb-stance]' ? { getAttribute: () => 'loss' } : null;
      },
    },
  });
  assert.equal(mounted.getState().stance, 'loss');
  assert.match(container.innerHTML, /data-stance="loss"/);

  // Switch symbol -> costPrice must reset automatically
  current = {
    record: { symbol: 'sz000858', name: '五粮液', asof: '2026-12-18' },
    pricePosition: makePricePosition({ levels: { close: 20.0 } }),
    holdingSituation: makeHoldingSituation({ close: 20.0 }),
  };
  mounted.render();
  assert.equal(mounted.getState().symbol, 'sz000858');
  assert.equal(mounted.getState().costPrice, null);

  mounted.destroy();
  assert.equal(container.innerHTML, '');
});

test('stock.html wires stock-workbench cleanly with replay guard, responsive CSS, and preserved IDs', () => {
  const stockHtml = fs.readFileSync(path.join(__dirname, '..', 'stock.html'), 'utf8');

  // Script loaded before stock-view.js
  assert.ok(stockHtml.includes('<script src="app/stock-workbench.js"></script>'));
  assert.ok(stockHtml.indexOf('app/stock-workbench.js') < stockHtml.indexOf('app/stock-view.js'));

  // Dedicated #stock-workbench container exists once and all existing IDs remain intact
  for (const id of ['stock-workbench', 'stock-first', 'stock-first-chart', 'stock-proof', 'stock-conclusion', 'market-panel', 'price-position']) {
    assert.equal(stockHtml.split('id="' + id + '"').length, 2, id);
  }
  assert.ok(stockHtml.indexOf('id="stock-workbench"') > stockHtml.indexOf('id="stock-first"'));
  assert.ok(stockHtml.indexOf('id="stock-workbench"') < stockHtml.indexOf('id="market-panel"'));

  // Responsive CSS for desktop + 390px mobile
  assert.match(stockHtml, /\.swb-cards\{display:grid;grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/);
  assert.match(stockHtml, /@media \(max-width:\s*760px\)\{\.swb-scores,\.swb-levels,\.swb-cards\{grid-template-columns:minmax\(0,1fr\)\}\}/);

  // Replay anti-lookahead & symbol-switch cleanup wired in inline script
  assert.match(stockHtml, /LPPLStockWorkbench\.mount/);
  assert.match(stockHtml, /dip:\s*isReplay\s*\?\s*null\s*:\s*\(d\?\.dip\s*\|\|\s*null\)/);
  assert.match(stockHtml, /marketContext:\s*isReplay\s*\?\s*null\s*:\s*overviewCache/);
  assert.match(stockHtml, /replay:\s*isReplay/);
  assert.match(stockHtml, /if \(stockWorkbench\) \{ stockWorkbench\.destroy\(\); stockWorkbench = null; \}/);
});
