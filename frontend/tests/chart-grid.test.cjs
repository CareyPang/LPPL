'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {cachedRead, prepare, dateRange} = require('../app/chart-grid.js');
const {identity, load} = require('../app/chart-compare.js');
const reader = require('../app/chart-readonly-data.js');
const {aggregate} = require('../app/chart-timeline.js');
const days = ['2026-01-05','2026-01-06','2026-01-07','2026-01-08','2026-01-09','2026-01-12'];
const daily = days.map((date, i) => ({date, open:20 + i, high:24 + i, low:18 + i, close:22 + i}));

test('replay cutoff precedes weekly or monthly aggregation, including high and close', () => {
  for (const freq of ['w','m']) {
    const bars = prepare(daily, freq, days[2], aggregate);
    assert.deepEqual(bars.points, [{time:days[2], open:20, high:26, low:18, close:24}]);
    assert.equal(bars.byDay.has(days[4]), false);
  }
  assert.equal(prepare(daily, 'd', '2025-01-01', aggregate).days.length, 0);
  assert.equal(prepare(daily, '30', '', aggregate).days.length, 0);
});
test('date mapping in both directions respects different starts and missing sessions', () => {
  const peer = [days[1],days[2],days[4],days[5]];
  assert.deepEqual(dateRange(days, peer, { from:1, to:4 }), {from:0,to:2});
  assert.deepEqual(dateRange(peer, days, {from:1,to:3}), {from:2,to:5});
  assert.equal(dateRange(days, peer, {from:3,to:3}), null);
  assert.equal(dateRange(days, peer, {from:6,to:12}), null);
  assert.equal(dateRange(days, [], {from:0,to:10}), null);
  assert.deepEqual(dateRange(days,days,{from:1.25,to:4.4}),{from:1.25,to:4.4});
});
test('a close-only index cannot become candles through adapter substitution', async () => {
  const adapter = {load:async () => ({ raw:{symbol:'sh000001',price_history:{dates:days,close:daily.map(b=>b.close)}},
    asof:days.at(-1), bars:daily })};
  const data = await load(adapter, reader, {type:'index',code:'sh000001'});
  const bars = prepare(data.daily,'d','',aggregate);
  assert.equal(bars.candles,false);
  assert.deepEqual(bars.points[0],{time:days[0],value:22});
  assert.equal(prepare([daily[0], {...daily[1],low:null}], 'w','',aggregate).candles,false);
});
test('a repeated symbol shares its pending request and retry evicts failures', async () => {
  let calls = 0;
  const read = cachedRead(async item => {
    ++calls;
    if (calls === 1) throw Error('temporary');
    return item.code;
  },identity);
  const stock = {type:'stock',code:'000001'};
  await assert.rejects(read(stock),/temporary/);
  const [a,b] = await Promise.all([read(stock),read(stock)]);
  assert.equal(a,b);
  assert.equal(await read(stock),a);
  assert.equal(calls,2);
  assert.equal(await read({type:'index',code:'sh000001'}),'sh000001');
  assert.equal(calls,3);
});
