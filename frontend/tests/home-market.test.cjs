'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { cells, html } = require('../app/home-market.js');

const breadth = {
  latest: { date: '2026-11-30', red: 0.8889, lu: 232, ld: 0, P20: 0.3794, P60: 0.21 },
  state: { labels: { up_heavy: '放量普涨' }, latest: { date: '2026-11-30', state: 'up_heavy' } },
};
const bottom = { asof: '2026-11-27', current: { date: '2026-11-27', erp: 0.047, erp_pct: 0.442, pbn_ratio: 0.118, pbn_pct: 0.888 } };

test('readings come straight from the published files', () => {
  const c = cells(breadth, bottom);
  assert.equal(c.state, '放量普涨');
  assert.deepEqual(c.items.map((x) => x.v), ['88.9%', '37.9%', '89%', '44%']);
  assert.equal(c.items[0].sub, '涨停 232 · 跌停 0');
  assert.equal(c.breadthDate, '2026-11-30');
  assert.equal(c.valuationDate, '2026-11-27');
});

test('a state label from another day is not attached to today\'s readings', () => {
  const stale = { ...breadth, state: { ...breadth.state, latest: { date: '2026-11-27', state: 'up_heavy' } } };
  assert.equal(cells(stale, bottom).state, '');
});

test('missing files leave blanks instead of invented values', () => {
  assert.deepEqual(cells(null, bottom).items.slice(0, 2).map((x) => x.v), ['—', '—']);
  assert.match(html(null, null), /暂未读取到/);
  assert.doesNotMatch(html(breadth, bottom), /买入|卖出|信号|见底|抄底/);
});
