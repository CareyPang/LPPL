const {test} = require('node:test');
const assert = require('node:assert/strict');
const {valid, render, unavailable} = require('../app/event-forecast.js');

const stock = (over = {}) => ({code: '002642', name: '<i>荣联科技</i>', order: 1, status: 'pick', score: 0.14232, score_rank: 6, style: '断板', n_news: 3, solo: true, kinds: ['订单合同'],
  news: [{id: '77', time: '2026-12-23 13:41', title: '华为算力<b>异动</b>'}], out_reason: '', ref_pct: null, ref_touched: null,
  am_limited: null, am_touched: null, limited: null, touched: null, pct: null, open_pct: null, miss: '', ...over});
const group = (over = {}) => ({date: '2026-12-24', session: 'close', label: '收盘后', target: '下一交易日', tested: true, window: ['2026-12-23 13:00', '2026-12-23 20:05'],
  frozen_at: '2026-12-23T20:05:00+08:00', score_date: '2026-12-23', score_n: 2988, done: false, picks: [stock()], watch: [], out: [], ...over});
const data = (over = {}) => ({schema: 2, generated_at: '2026-12-23T20:05:00+08:00', note: '不是买入建议。', source: '财联社电报',
  backtest: {range: '2024-02 至 2025-06', note: '午间时点没有回测。', rows: [{label: '只用行情打分', pre: 16.4, close: 16.4}]},
  sessions: [{key: 'pre', label: '盘前', target: '当天'}, {key: 'noon', label: '午间', target: '当天下午'}, {key: 'close', label: '收盘后', target: '下一交易日'}],
  current: {pre: null, noon: null, close: group()}, history: [], tally: {pre: {days: 0}, noon: {days: 0}, close: {days: 0}}, problems: [], ...over});

test('shape is checked before rendering', () => {
  assert.equal(valid(data()), true);
  assert.equal(valid({...data(), schema: 1}), false);
  assert.equal(valid({...data(), current: {pre: null, noon: null, close: {date: '2026-12-24'}}}), false);
  assert.equal(valid({...data(), backtest: null}), false);
  assert.equal(valid(null), false);
});

test('frozen list shows the news, the reason and a pending result, escaped', () => {
  const html = render(data());
  assert.match(html, /收盘后名单 → 预测 2026-12-24/);
  assert.match(html, /消息窗口 2026-12-23 13:00 至 2026-12-23 20:05；2026-12-23 20:05 冻结/);
  assert.match(html, /已冻结，待回填/);
  assert.match(html, /收盘待回填/);
  assert.match(html, /首板池第 6 名（共 2988 只）/);
  assert.match(html, /共 3 条，只列最近 1 条/);
  assert.match(html, /https:\/\/www\.cls\.cn\/detail\/77/);
  assert.ok(!html.includes('<i>荣联科技</i>') && !html.includes('<b>异动</b>'));
  assert.ok(!html.includes('0.00%'));
  assert.equal((html.match(/还没有记录/g) || []).length, 2);
});

test('noon list is marked as not backtested and shows the price at freeze', () => {
  const noon = group({date: '2026-12-23', session: 'noon', label: '午间', target: '当天下午', tested: false, picks: [stock({ref_pct: 3.21})]});
  const html = render(data({current: {pre: null, noon, close: null}}));
  assert.match(html, /午间名单 → 预测 2026-12-23 下午/);
  assert.match(html, /data-tone="warn">没有回测/);
  assert.match(html, /冻结时涨跌/);
  assert.match(html, /\+3\.21%/);
});

test('filled results, misses, excluded stocks, tally and history', () => {
  const pre = group({date: '2026-12-23', session: 'pre', label: '盘前', target: '当天', done: true,
    picks: [stock({am_limited: true, am_touched: true, limited: true, touched: true, pct: 10.02}),
      stock({code: '1', name: '乙', order: 2, am_limited: false, am_touched: true, limited: false, touched: true, pct: -3.2, miss: '触板未封住'}),
      stock({code: '2', name: '丙', order: 3})],
    out: [stock({code: '3', name: '丁', status: 'out', order: null, score: null, out_reason: '午间已经涨停'})]});
  const tally = {pre: {days: 1, picks: {n: 2, hit: 1, touched: 1}, named: {n: 4, hit: 1, touched: 1}, am: {n: 2, hit: 1}, kinds: [{kind: '订单合同', n: 4, hit: 1, touched: 1}]}, noon: {days: 0}, close: {days: 0}};
  const html = render(data({current: {pre, noon: null, close: null}, tally, history: [group({date: '2026-12-22', done: true, picks: [stock({limited: false, pct: 1.5})]})], problems: ['没取到行情']}));
  assert.match(html, /已回填：1 \/ 3 只涨停/);
  assert.match(html, /午间收盘封板/);
  assert.match(html, /触板未封.*−3\.20%.*触板未封住/);
  assert.match(html, /被点名但不能选的 1 只/);
  assert.match(html, /午间已经涨停/);
  assert.match(html, /1 \/ 2（50\.0%）/);
  assert.match(html, /1 \/ 4（25\.0%）/);
  assert.match(html, /2026-12-22 收盘后名单：0 \/ 1 只涨停/);
  assert.match(html, /没取到行情/);
  assert.match(html, /没有回测/);
});

test('unavailable states do not look like an empty list', () => {
  assert.match(unavailable('unpublished'), /尚未发布/);
  assert.match(unavailable('network'), /读取不到/);
});

test('renders polarity badges, blocked negative count, and channel-2 sector catalyst pioneers', () => {
  const pre = group({
    date: '2026-12-25', session: 'pre', label: '盘前', target: '当天', neg_blocked: 2,
    picks: [
      stock({code: '600215', name: '派斯林', polarity: 'hard_positive', grade: 'A'}),
      stock({code: '001296', name: '长江材料', order: 2, polarity: 'recap', grade: 'C', kinds: ['盘面异动']}),
    ],
    sector_events: [{
      theme_id: 'nuclear', theme_name: '核电与可控核聚变', grade: 'S', ceiling_score: 88,
      axes: {authority: 30, scale: 30, novelty: 20, resonance: 8},
      concepts: ['核能核电', '核污染防治'], n_news: 2, max_level: 'A', pool_total: 42,
      auction_rule: '次日 09:25 竞价高开 +2%~+6% 确认，非买入建议。',
      news: [{id: '901', time: '2026-12-24 20:15', level: 'A', title: '国常会正式核准<b>十台核电机组</b>'}],
      picks: [{
        code: '000881', name: '中广核技', order: 1, score: 0.123, rank_score: 0.168, score_rank: 18,
        style: '近10日涨停过', matched_concepts: ['核能核电', '核污染防治'], direct_mention: false,
        memory_zt: 3, memory_max_streak: 2, memory_early: 2, limited: null, touched: null, pct: null,
      }],
    }],
  });
  const html = render(data({
    current: {pre, noon: null, close: null},
    sector_tally: {pre: {days: 1, themes: 1, picks: {n: 6, hit: 2, touched: 1}}, noon: {days: 0, themes: 0}, close: {days: 0, themes: 0}},
  }));
  assert.match(html, /已拦利空 2 只/);
  assert.match(html, /硬催化 A/);
  assert.match(html, /盘面复述·已降权/);
  assert.match(html, /通道 2 · 行业\/政策大题材 → 首板先锋映射池/);
  assert.match(html, /核电与可控核聚变/);
  assert.match(html, /S 级 · 天花板 88 分/);
  assert.match(html, /stock\.html\?code=000881/);
  assert.match(html, /PIT历史涨停 3 次 · 最高 2 板 · 早盘封板 2 次/);
  assert.match(html, /通道 2 行业\/政策首板映射前瞻统计/);
  assert.ok(!html.includes('<b>十台核电机组</b>'));
  assert.doesNotMatch(html, /建议买入|值得买入|必涨/);
});

test('renders 09:25 auction focus banner across pick, watch, and channel-2 plus auction_pass tally', () => {
  const pre = group({
    date: '2026-12-29', session: 'pre', label: '盘前', target: '当天', done: false,
    picks: [
      stock({code: '600215', name: '派斯林', order: 1, auction_pct: 0.4, auction_gate: '平开观望'}),
    ],
    watch: [
      stock({code: '600293', name: '三峡新材', status: 'watch', order: 9, auction_pct: 3.6, auction_gate: '竞价通过'}),
    ],
    sector_events: [{
      theme_id: 'nuclear', theme_name: '核电', grade: 'S', ceiling_score: 85,
      axes: {authority: 30, scale: 30, novelty: 15, resonance: 10},
      concepts: ['核能核电'], n_news: 1, max_level: 'A', pool_total: 20,
      auction_rule: '09:25 竞价确认',
      news: [{id: '902', time: '2026-12-29 08:00', level: 'A', title: '核电新项目获批'}],
      picks: [{
        code: '000881', name: '中广核技', order: 1, score: 0.12, rank_score: 0.15, score_rank: 10,
        style: '近10日涨停过', matched_concepts: ['核能核电'], direct_mention: false,
        memory_zt: 2, memory_max_streak: 1, memory_early: 1,
        auction_pct: 4.2, auction_gate: '竞价通过', limited: null, touched: null, pct: null,
      }],
    }],
  });
  const tally = {
    pre: {days: 2, picks: {n: 10, hit: 1, touched: 1}, named: {n: 30, hit: 3, touched: 2}, auction_pass: {n: 4, hit: 2, touched: 1}, am: {n: 10, hit: 1}, kinds: []},
    noon: {days: 0}, close: {days: 0},
  };
  const html = render(data({current: {pre, noon: null, close: null}, tally}));
  assert.match(html, /09:25 竞价门控通过（\+1\.5%~\+7\.5%，含观察池与题材先锋）/);
  assert.match(html, /三峡新材/);
  assert.match(html, /中广核技/);
  assert.match(html, /竞价通过 \+3\.60%/);
  assert.match(html, /平开观望 \+0\.40%/);
  assert.match(html, /09:25竞价通过涨停/);
  assert.match(html, /2 \/ 4（50\.0%）/);
  assert.doesNotMatch(html, /建议买入|值得买入|必涨/);
});

test('groups stocks into catalyst tiers with clear reason lines and separates blocked negatives', () => {
  const close = group({
    date: '2026-12-30', session: 'close', label: '收盘后', target: '下一交易日', neg_blocked: 1,
    picks: [
      stock({code: '600990', name: '四创电子', order: 1, tier: 2, polarity: 'hard_positive', grade: 'A', kinds: ['并购重组'], solo: true}),
      stock({code: '600881', name: '亚泰集团', order: 2, tier: 1, polarity: 'neutral', grade: 'C', kinds: ['回购增持'], solo: true}),
      stock({code: '000970', name: '中科三环', order: 3, tier: 0, polarity: 'recap', grade: 'C', kinds: ['盘面异动'], solo: false}),
    ],
    out: [
      stock({code: '603169', name: '兰石重装', status: 'neg', order: null, score: null, out_reason: '利空消息，不选：无与可控核聚变商业化有关业务'}),
    ],
  });
  const html = render(data({current: {pre: null, noon: null, close}}));
  assert.match(html, /事件驱动个股：按催化分级排序与政策题材映射/);
  assert.match(html, /核心硬催化优先区 · 1 只/);
  assert.match(html, /常规催化与中性公告 · 1 只/);
  assert.match(html, /盘面异动复述（已降权） · 1 只/);
  assert.match(html, /催化归类：.*核心硬催化（并购重组）/);
  assert.match(html, /利空避雷拦截（1 只）/);
  assert.match(html, /无与可控核聚变商业化有关业务/);
  assert.doesNotMatch(html, /建议买入|值得买入|必涨/);
});

test('sorts freshest current target date to the top and folds older-date stale current sessions', () => {
  const stalePre = group({
    date: '2026-12-25', session: 'pre', label: '盘前', target: '当天',
    frozen_at: '2026-12-25T09:15:00+08:00', score_date: '2026-12-24', done: true,
    picks: [stock({code: '600111', name: '旧盘前股', limited: false, pct: 1.2})],
  });
  const freshClose = group({
    date: '2027-01-04', session: 'close', label: '收盘后', target: '下一交易日',
    frozen_at: '2026-12-31T22:02:00+08:00', score_date: '2026-12-31', done: false,
    picks: [stock({code: '600198', name: '新收盘重组股'})],
  });
  const html = render(data({current: {pre: stalePre, noon: null, close: freshClose}}));
  const idxFresh = html.indexOf('新收盘重组股');
  const idxStale = html.indexOf('旧盘前股');
  assert.ok(idxFresh > 0 && idxStale > idxFresh, 'Fresh 2027-01-04 close forecast must render above stale 2026-12-25 pre snapshot');
  assert.match(html, /ef-stale-current/);
  assert.match(html, /较早时点快照（已折叠）：2026-12-25 盘前名单/);
});



