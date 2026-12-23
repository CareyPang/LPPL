const {test} = require('node:test');
const assert = require('node:assert/strict');
const {valid, render, unavailable} = require('../app/event-review.js');

const stock = (over = {}) => ({code: '600467', name: '<i>好当家</i>', pct: 10.1, limited: true, touched: true, seal_time: '10:21:59', next_date: null, next_pct: null, next_limited: null, ...over});
const event = (over = {}) => ({id: '1', time: '2026-12-23 10:22', kind: 'move', title: '水产概念<b>活跃</b>', catalyst: '秘鲁延长紧急状态', stocks: [stock(), stock({code: '002069', name: '獐子岛', pct: 1.94, limited: false, touched: false, seal_time: null})], ...over});
const data = (over = {}) => ({schema: 1, asof: '2026-12-23', session: 'noon', session_label: '午间', generated_at: '2026-12-23T11:36:00+08:00', note: '不是买入建议。', source: '财联社',
  events: [event()], pending: [], history: [], tally: {days: 0, stocks: 0, limited: 0, next_done: 0, next_limited: 0}, ...over});

test('shape is checked before rendering', () => {
  assert.equal(valid(data()), true);
  assert.equal(valid({...data(), schema: 2}), false);
  assert.equal(valid({...data(), events: [{}]}), false);
  assert.equal(valid(null), false);
});

test('noon record lists the news, named stocks and seal time, escaped', () => {
  const html = render(data());
  assert.match(html, /午间记录 · 11:36 采集/);
  assert.match(html, /点名 2 只，涨停 1 只/);
  assert.match(html, /涨停 10:21 封板/);
  assert.match(html, /\+10\.10%/);
  assert.ok(!html.includes('<i>好当家</i>') && !html.includes('<b>活跃</b>'));
  assert.ok(!html.includes('明天待验证'));
  assert.match(html, /留存从今天开始/);
});

test('close record shows pending news, missing quotes and next-day results', () => {
  const past = event({stocks: [stock({next_limited: true, next_pct: 10}), stock({code: '1', limited: false, touched: true, seal_time: null, next_limited: false, next_pct: -3.2}), stock({code: '2', pct: null, limited: null, touched: null})]});
  const html = render(data({session: 'close', session_label: '收盘', events: [],
    pending: [event({kind: 'pending', stocks: [stock({pct: null, limited: null, touched: null, seal_time: null})]})],
    history: [{date: '2026-12-22', session: 'close', events: [past]}], tally: {days: 3, stocks: 40, limited: 12, next_done: 30, next_limited: 5}}));
  assert.match(html, /没有点名股票的消息/);
  assert.match(html, /收盘后的消息（明天待验证）/);
  assert.match(html, /无成交或未取到/);
  assert.match(html, /次日涨停/);
  assert.match(html, /次日 −3\.20%/);
  assert.match(html, /触板未封/);
  assert.match(html, /次日待回填/);
  assert.match(html, /收盘时点名股票 40 只，其中涨停 12 只；已回填次日的 30 只里，次日涨停 5 只/);
});

test('unpublished and failed reads are told apart', () => {
  assert.match(unavailable('unpublished'), /尚未发布/);
  assert.match(unavailable('error'), /暂时读取不到/);
});
