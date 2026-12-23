'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const C = require('../app/position-monitor-core.js');
const q = (o) => Object.assign({ price: 16.7, high: 17.4, low: 16.63, open: 17.1, prev_close: 17.29, time: '20261223133000' }, o);
const day = (i) => new Date(Date.UTC(2026, 8, 1) + i * 86400000).toISOString().slice(0, 10);
const bars = (n, f) => Array.from({ length: n }, (_, i) => { const c = f ? f(i) : 10 + i * 0.1; return { date: day(i), open: c, high: c + 0.5, low: c - 0.5, close: c, volume: 100 }; });

test('代码归属交易所，无法识别的代码被拒绝', () => {
  assert.equal(C.symbolOf('300421'), 'sz300421'); assert.equal(C.symbolOf('SH600519'), 'sh600519');
  assert.equal(C.symbolOf('920001'), 'bj920001'); assert.equal(C.symbolOf('830001'), 'bj830001');
  assert.equal(C.symbolOf('12345'), null); assert.equal(C.symbolOf('abc'), null);
});

test('配置规范化：去重、丢弃无效价位、区间自动排序、收盘条件只留单价', () => {
  const c = C.normalize({ items: [
    { code: '300421', name: ' 力星 ', levels: [{ kind: 'down', lo: 16.5, hi: 16.2 }, { kind: 'close_below', lo: 15.6, hi: 15 }, { kind: 'x', lo: 1 }, { kind: 'up', lo: 0 }, { kind: 'down', lo: '' }] },
    { code: 'sz300421' }, { code: 'bad' }] });
  assert.equal(c.items.length, 1); assert.equal(c.items[0].name, '力星');
  assert.deepEqual(c.items[0].levels.map((l) => [l.kind, l.lo, l.hi]), [['down', 16.2, 16.5], ['close_below', 15.6, null]]);
  assert.equal(new Set(c.items[0].levels.map((l) => l.id)).size, 2);
  assert.ok(C.parseImport('{').error); assert.ok(C.parseImport('{"items":[{"code":"1"}]}').error);
  assert.equal(C.parseImport(JSON.stringify(c)).config.items[0].symbol, 'sz300421');
});

test('回落到价：未到、接近、区间内、今天碰过、跌穿', () => {
  const l = { kind: 'down', lo: 16.2, hi: 16.5 };
  assert.equal(C.evaluate(l, q({ price: 17.2, low: 17.0 })).state, 'far');
  assert.equal(C.evaluate(l, q({ price: 16.7 })).state, 'near');
  assert.equal(C.evaluate(l, q({ price: 16.4, low: 16.3 })).state, 'zone');
  const touched = C.evaluate(l, q({ price: 16.8, low: 16.45 })); assert.equal(touched.state, 'hit'); assert.match(touched.text, /碰到过/);
  const through = C.evaluate(l, q({ price: 16.0, low: 15.9 })); assert.equal(through.state, 'hit'); assert.equal(through.below, true);
});

test('上涨到价：碰过后回落也算已触发', () => {
  const l = { kind: 'up', lo: 17.89, hi: null };
  assert.equal(C.evaluate(l, q({ price: 17.0, high: 17.4 })).state, 'far');
  assert.equal(C.evaluate(l, q({ price: 17.7, high: 17.8 })).state, 'near');
  assert.equal(C.evaluate(l, q({ price: 17.5, high: 17.9 })).state, 'hit');
  assert.equal(C.evaluate(l, q({ price: 18.0, high: 18.0 })).state, 'hit');
});

test('收盘条件：盘中越线只算等收盘确认，收盘后才算触发；盘中最低破线但收回不算', () => {
  const l = { kind: 'close_below', lo: 16.0, hi: null };
  assert.equal(C.evaluate(l, q({ price: 15.9, low: 15.8 })).state, 'wait_close');
  assert.equal(C.evaluate(l, q({ price: 15.9, low: 15.8, time: '20261223150003' })).state, 'hit');
  assert.equal(C.evaluate(l, q({ price: 16.5, low: 15.8, time: '20261223150003' })).state, 'far');
  const up = { kind: 'close_above', lo: 16.6, hi: null };
  assert.equal(C.evaluate(up, q({ price: 16.7 })).state, 'wait_close');
  assert.equal(C.evaluate(up, q({ price: 16.5 })).state, 'near');
});

test('没有行情时状态为未知，不当成 0', () => {
  for (const v of [null, undefined, {}, { price: null }, { price: NaN }]) {
    const ev = C.evaluate({ kind: 'down', lo: 1, hi: null }, v); assert.equal(ev.state, 'unknown'); assert.equal(ev.dist, null);
  }
});

test('日线统计：今天的盘中价并进均线，振幅只用已收盘的 10 天，根数不足时为空', () => {
  const st = C.stats(bars(60), q({ price: 20, high: 21, low: 15, time: '20261201100000' }));
  assert.equal(st.live, true); assert.equal(st.n, 61); assert.equal(st.asof, '2026-12-01');
  assert.ok(Math.abs(st.ma5 - (15.6 + 15.7 + 15.8 + 15.9 + 20) / 5) < 1e-9);
  assert.ok(Math.abs(st.amp10 - 1) < 1e-9); assert.equal(st.hi20, 21); assert.equal(st.lo60, 9.6);
  const same = C.stats(bars(60), q({ time: day(59).replace(/-/g, '') + '150000' }));
  assert.equal(same.live, false); assert.equal(same.n, 60);
  const few = C.stats(bars(8), null); assert.equal(few.ma10, null); assert.equal(few.amp10, null); assert.equal(few.ma5 > 0, true);
});

test('日线来源：取截止日更新的一个，去掉当天那根，过期时标出', () => {
  const m = bars(30), k = bars(40).map((b) => ({ t: b.date, o: b.open, h: b.high, l: b.low, c: b.close, v: b.volume }));
  const a = C.pickDaily(m, k, day(39)); assert.equal(a.asof, day(38)); assert.equal(a.source, '前复权'); assert.equal(a.stale, false);
  const b = C.pickDaily(m, null, day(31)); assert.equal(b.asof, day(29)); assert.equal(b.source, '不复权'); assert.equal(b.stale, false);
  assert.equal(C.pickDaily(m, null, day(60)).stale, true);
  assert.deepEqual(C.pickDaily(null, null, day(1)).bars, []);
});

test('30 分钟线：均价、同一时段量比；此前不足 5 天时量比为空', () => {
  const mk = (d, n, v) => Array.from({ length: n }, (_, i) => ({ t: d + ' 1' + i + ':00:00', o: 10, h: 11, l: 9, c: 10, v }));
  let all = []; for (let i = 0; i < 5; i++) all = all.concat(mk(day(i), 8, 100));
  const r = C.intraday(all.concat(mk(day(5), 3, 200)), day(5));
  assert.equal(r.volume, 600); assert.equal(r.ratio, 2); assert.equal(r.vwap, 10);
  assert.equal(C.intraday(all.slice(8).concat(mk(day(5), 3, 200)), day(5)).ratio, null);
  assert.equal(C.intraday(all, day(9)), null);
});

test('价位梯从高到低，含计划上下沿、参考位和现价', () => {
  const item = C.normalize({ items: [{ code: '300421', levels: [{ kind: 'down', lo: 16.2, hi: 16.5, label: '第一档' }] }] }).items[0];
  const rows = C.ladder(item, C.stats(bars(60, () => 16), q()), q(), { vwap: 16.9 });
  for (let i = 1; i < rows.length; i++) assert.ok(rows[i - 1].price >= rows[i].price);
  assert.equal(rows.filter((r) => r.type === 'plan').length, 2); assert.equal(rows.filter((r) => r.type === 'now').length, 1);
  assert.ok(rows.some((r) => r.label === '今日均价（估）')); assert.equal(rows.find((r) => r.type === 'now').dist, 0);
  assert.deepEqual(C.ladder(item, null, null, null).map((r) => r.type), ['plan', 'plan']);
});

test('汇总与触发日志：同一行情日同一状态只记一次，状态变化另记', () => {
  const items = C.normalize({ items: [{ code: '300421', name: '力星', levels: [{ kind: 'down', lo: 16.2, hi: 16.5 }, { kind: 'close_below', lo: 15.6 }, { kind: 'up', lo: 19.42 }] }, { code: '300502', levels: [{ kind: 'up', lo: 1 }] }] }).items;
  const quotes = { sz300421: q({ price: 16.4, low: 16.3 }) };
  const s = C.summarize(items, quotes);
  assert.deepEqual([s.hit, s.wait_close, s.near, s.far, s.unknown], [1, 0, 0, 2, 1]); assert.equal(s.rows[0].ev.state, 'zone'); assert.equal(s.rows.at(-1).ev.state, 'unknown');
  const a = C.appendLog([], items, quotes, 't1'); assert.equal(a.fresh.length, 1);
  assert.equal(C.appendLog(a.log, items, quotes, 't2').fresh.length, 0);
  const b = C.appendLog(a.log, items, { sz300421: q({ price: 15.5, low: 15.4 }) }, 't3');
  assert.deepEqual(b.fresh.map((r) => r.state).sort(), ['hit', 'wait_close']);
  assert.equal(C.appendLog([], items, { sz300421: q({ time: '' }) }, 't').fresh.length, 0);
});

test('交易时段按上海时间', () => {
  const at = (s) => C.session(new Date(s + '+08:00'));
  assert.equal(at('2026-12-23T09:00:00'), 'pre'); assert.equal(at('2026-12-23T09:15:00'), 'open'); assert.equal(at('2026-12-23T11:30:00'), 'noon');
  assert.equal(at('2026-12-23T13:00:00'), 'open'); assert.equal(at('2026-12-23T15:00:00'), 'closed'); assert.equal(at('2026-12-26T10:00:00'), 'closed');
});
