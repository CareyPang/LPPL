'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { compare, closes, identity, load } = require('../app/chart-compare.js');
const reader = require('../app/chart-readonly-data.js');
const day = i => '2026-01-' + String(i).padStart(2, '0');
const bars = [20, 10, 12, 8, 16].map((close, i) => ({ time: day(i + 5), close }));

test('comparison intersects all dates, rebases independently and clips both future and offscreen bars', () => {
  const other = closes(bars.filter(b => b.time !== day(7)));
  const third = closes([6, 7, 8, 9].map(i => ({ date:day(i), close:i === 6 ? 4 : 5 })));
  const result = compare(bars, [other, third], day(8), { from:0, to:4 });
  assert.deepEqual(result.days, [day(6), day(8)]);
  assert.deepEqual(result.lines.map(l => l[0].value), [0,0,0]);
  assert.ok(Math.abs(result.lines[0][1].value + 20) < 1e-10);
  assert.equal(result.lines[2][1].value, 25);
  assert.deepEqual(compare(bars, [other], '', { from:1.5, to:4 }).days, [day(8),day(9)]);
  assert.deepEqual(compare(bars, [third], '', { from:0, to:-1 }).days, []);
});
test('weekly bars require identical real dates, including shortened weeks', () => {
  const weekly = [bars[0], bars[4]];
  assert.equal(compare(weekly, [closes(bars.slice(0,4))]).lines.length, 0);
  assert.deepEqual(compare(weekly, [closes(bars)]).days, [day(5),day(9)]);
  assert.equal(compare(weekly, [closes(bars)], '2026-02-29').lines.length, 0);
});
test('no inferred or nonpositive closes and no synthetic overlap', () => {
  const other = closes([{date:'2026-02-30',close:12},{date:day(6),close:0},
    {date:day(7),close:null},{date:day(8),close:Infinity},{date:day(10),close:8}]);
  assert.equal(other.size, 1);
  assert.deepEqual(compare(bars, [other]), { days:[], lines:[] });
});
test('stock 000001 and the SSE index stay distinct and an index cannot be served as that stock', async () => {
  assert.notEqual(identity('stock', '000001'), identity('index', 'sh000001'));
  assert.equal(identity('stock', 'sz000001'), identity('stock', '000001'));
  await assert.rejects(load({stock:{market: async () => ({symbol:'sh000001',price:bars})}}, reader,
    {type:'stock',code:'000001'}), /身份不匹配/);
});
test('comparison asks only for undated read-only index data and honours the publication cutoff', async () => {
  const api = { load: async (...args) => {
    assert.deepEqual(args, ['sh000001']);
    return {raw:{symbol:'sh000001'}, bars, asof:day(7)};
  } };
  const data = await load(api, reader, {type:'index',code:'sh000001'});
  assert.deepEqual([...data.prices.keys()], [day(5), day(6), day(7)]);
});
test('stock network failure falls back to the identified published archive and discloses status', async () => {
  const archive = {symbol:'sh600519', asof:day(6), price_history:{dates:[day(5),day(6),day(7)], close:[1,2,3],adjustment:'hfq'}};
  const data = await load({ stock:{ market:async () => {throw Error();}, latest:async () => archive } },
    reader, {type:'stock',code:'600519'});
  assert.match(data.source, /后复权.*缓存待更新/);
  assert.deepEqual([...data.prices.values()], [1,2]);
});
test('international peers require registered market, kind, matching result and dated closing prices', async () => {
  const item = {type:'index', market:'us', code:'US_NDX', name:'纳斯达克100'};
  const raw = {symbol:'US_NDX', asof:day(6), price_history:{dates:[day(5), day(6), day(7)], close:[12,18,99]}};
  const api = { GLOBAL_SYMS:[{sym:'US_NDX', kind:'index', market:'us'}],
    global:{latest:async code => { assert.equal(code,item.code); return raw; }} };
  assert.deepEqual([...(await load(api,reader,item)).prices.values()], [12,18]);
  for (const change of [{market:'kr'}, {type:'stock'}, {code:'US_IXIC'}])
    await assert.rejects(load(api,reader,{...item,...change}), /身份不匹配/);
  raw.symbol = 'US_IXIC';
  await assert.rejects(load(api,reader,item), /身份不匹配/);
});
