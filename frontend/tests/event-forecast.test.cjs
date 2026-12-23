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
