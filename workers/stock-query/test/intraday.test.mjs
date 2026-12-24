import assert from 'node:assert/strict';
import { test } from 'node:test';
import worker, { dispatchesForSlot } from '../src/index.js';
import {
  INTRADAY_CRON, decide, evaluateBuy, evaluateSell, merge, parseMinute, watchlist,
} from '../src/intraday.js';

const PREV = 10, LIMIT = 11;

/** prices: { '0930': 10.2, ... }；没写的分钟沿用上一分钟。每分钟成交 100 手，vols 可单独指定。 */
function day(prices, { open = null, vols = {}, until = '1500' } = {}) {
  const times = [];
  for (let m = 9 * 60 + 30; m <= 15 * 60; m += 1) {
    if (m > 11 * 60 + 30 && m < 13 * 60 + 1) continue;
    times.push(`${String(Math.floor(m / 60)).padStart(2, '0')}${String(m % 60).padStart(2, '0')}`);
  }
  let price = prices['0930'], vol = 0, amount = 0;
  const rows = [];
  for (const t of times) {
    if (t > until) break;
    if (prices[t] !== undefined) price = prices[t];
    const v = vols[t] ?? 100;
    vol += v; amount += v * 100 * price;
    rows.push(`${t} ${price.toFixed(2)} ${vol} ${amount.toFixed(2)}`);
  }
  const qt = Array(52).fill('');
  qt[1] = '测试'; qt[4] = String(PREV); qt[5] = String(open ?? prices['0930']); qt[47] = String(LIMIT);
  return { data: { sz000001: { data: { date: '20261224', data: rows }, qt: { sz000001: qt } } } };
}
const parsed = (...args) => parseMinute(day(...args), 'sz000001');
const ids = (events) => events.map((e) => `${e.id}@${e.time}`);

test('parseMinute reads prices, per-minute volume and running average price; bad payloads give null', () => {
  const m = parsed({ '0930': 10, '0931': 10.5 }, { until: '0932' });
  assert.equal(m.date, '2026-12-24'); assert.equal(m.prev, 10); assert.equal(m.limitUp, 11);
  assert.deepEqual(m.bars.map((b) => b.t), ['0930', '0931', '0932']);
  assert.equal(m.bars[1].vol, 100); assert.ok(Math.abs(m.bars[1].vwap - 10.25) < 1e-9);
  assert.equal(parseMinute({ data: {} }, 'sz000001'), null);
  assert.equal(parseMinute({ data: { sz000001: { data: { date: '20261224', data: [] }, qt: { sz000001: ['', '', '', '', '0'] } } } }, 'sz000001'), null);
});

test('buy day: one-word open is skipped, sealing for three minutes or still sealed at 14:50 are buy points', () => {
  const oneword = evaluateBuy(parsed({ '0930': 11 }));
  assert.equal(ids(oneword)[0], 'skip_oneword@09:30');
  assert.equal(decide('buy', oneword).state, 'skip');
  const sealed = evaluateBuy(parsed({ '0930': 10.2, '1000': 11, '1001': 10.9, '1010': 11 }));
  assert.deepEqual(ids(sealed), ['watch_strong@10:01', 'buy_sealed@10:12', 'buy_late@14:50']);
  assert.deepEqual(decide('buy', sealed), { state: 'buy', by: 'buy_sealed', time: '10:12', price: 11 });
  const broken = evaluateBuy(parsed({ '0930': 10.2, '1000': 11, '1002': 10.8 }));
  assert.ok(!ids(broken).some((x) => x.startsWith('buy_')));
});

test('buy day: weak opens are skipped and a strong stock above its average price is only watched', () => {
  const gap = evaluateBuy(parsed({ '0930': 9.6, '0940': 9.5 }));
  assert.ok(ids(gap).includes('skip_gap_down@09:45'));
  const recovered = evaluateBuy(parsed({ '0930': 9.6, '0940': 9.9 }));
  assert.ok(!ids(recovered).includes('skip_gap_down@09:45'));
  const dump = evaluateBuy(parsed({ '0930': 10.1, '0950': 9.9 }, { vols: { '0950': 500 } }));
  assert.deepEqual(ids(dump), ['skip_break_prev@09:50']);
  const quiet = evaluateBuy(parsed({ '0930': 10.1, '0950': 9.9 }));
  assert.deepEqual(ids(quiet), []);
  const strong = evaluateBuy(parsed({ '0930': 10.1, '1000': 10.6 }));
  assert.deepEqual(ids(strong), ['watch_strong@10:00']);
  assert.equal(decide('buy', strong).state, 'watch');
  assert.equal(decide('buy', []).state, 'wait');
});

test('sell day: hold while sealed early, otherwise the first sell condition is the exit', () => {
  const held = evaluateSell(parsed({ '0930': 10.5, '0935': 11 }));
  assert.deepEqual(ids(held), ['hold_sealed@09:35']);
  assert.equal(decide('sell', held).state, 'hold');
  const opened = evaluateSell(parsed({ '0930': 11, '1000': 10.9 }));
  assert.deepEqual(ids(opened).slice(0, 2), ['hold_sealed@09:30', 'sell_open_board@10:03']);
  assert.equal(decide('sell', opened).by, 'sell_open_board');
  const reseal = evaluateSell(parsed({ '0930': 11, '1000': 10.95, '1002': 11 }));
  assert.deepEqual(ids(reseal), ['hold_sealed@09:30']);
  const gap = evaluateSell(parsed({ '0930': 9.6, '0933': 9.5 }));
  assert.equal(ids(gap)[0], 'sell_gap_down@09:35');
  const fade = evaluateSell(parsed({ '0930': 10.2, '1000': 10.6, '1030': 10.3 }));
  assert.deepEqual(ids(fade), ['sell_fade@10:30', 'sell_late@14:50']);
  const early = evaluateSell(parsed({ '0930': 10.8, '0932': 10.4, '0936': 10.9 }));
  assert.deepEqual(ids(early), ['sell_late@14:50']); // 9:40 以前不判断冲高回落
  assert.equal(decide('sell', []).state, 'wait');
});

test('nothing is judged with bars that have not happened yet', () => {
  const full = { '0930': 10.2, '1400': 11 };
  assert.deepEqual(ids(evaluateBuy(parsed(full, { until: '1359' }))), []);
  assert.deepEqual(ids(evaluateBuy(parsed(full, { until: '1402' }))), ['buy_sealed@14:02']);
});

const REVIEW = { history: [
  { date: '2026-12-23', picks: [{ rule: 'L5', code: '000001', name: '甲' }, { rule: 'Z1', code: '000009', name: '不取' }, { rule: 'S5', code: '83000', name: '代码不对不取' }] },
  { date: '2026-12-22', picks: [{ rule: 'S5', code: '600001', name: '乙' }] },
  { date: '2026-12-21', picks: [{ rule: 'L5', code: '000003', name: '更早' }] },
] };
const FORECAST = { current: { close: { date: '2026-12-24', score_date: '2026-12-23', picks: [{ code: '000002', name: '丙' }, { code: '000001', name: '甲' }] } } };

test('watchlist: last signal day is the buy list, the one before is the sell list; stale lists are dropped', () => {
  const list = watchlist(REVIEW, FORECAST, '2026-12-24');
  assert.deepEqual(list.map((x) => `${x.role}:${x.list}:${x.code}:${x.signal_date}`), [
    'buy:L5:000001:2026-12-23', 'sell:S5:600001:2026-12-22', 'buy:EV:000002:2026-12-23',
  ]);
  assert.deepEqual(watchlist(REVIEW, FORECAST, '2026-12-23').map((x) => x.code), ['600001', '000003']); // 当天收盘后发布的名单不算
  assert.deepEqual(watchlist(REVIEW, null, '2027-02-01'), []);
  assert.deepEqual(watchlist(null, null, '2026-12-24'), []);
});

test('merge keeps recorded triggers unchanged and states missing or stale quotes', () => {
  const now = Date.parse('2026-12-24T10:15:00+08:00');
  const list = [{ code: '000001', name: '甲', list: 'L5', role: 'buy', signal_date: '2026-12-23' }, { code: '000002', name: '丙', list: 'EV', role: 'buy', signal_date: '2026-12-23' }];
  const first = merge(null, list, { '000001': parsed({ '0930': 10.2, '1000': 11 }, { until: '1015' }), '000002': null }, now);
  const a = first.stocks['buy:000001'];
  assert.deepEqual(a.decision, { state: 'buy', by: 'buy_sealed', time: '10:02', price: 11 });
  assert.equal(a.last.sealed, true); assert.equal(a.last.pct, 10); assert.equal(a.list_label, '连板候选');
  assert.equal(first.stocks['buy:000002'].problem, '分时没有取到');
  assert.equal(first.stocks['buy:000002'].decision, undefined);
  const seen = a.events[0].seen_at;
  const later = merge(first, list, { '000001': parsed({ '0930': 10.2, '0931': 11 }, { until: '1030' }), '000002': null }, now + 900_000);
  const b = later.stocks['buy:000001'].events.find((e) => e.id === 'buy_sealed');
  assert.equal(b.time, '10:02'); assert.equal(b.seen_at, seen); // 上游改了分时也不改已记录的触发
  const stale = { ...parsed({ '0930': 10.2 }), date: '2026-12-23' };
  assert.match(merge(null, list, { '000001': stale }, now).stocks['buy:000001'].problem, /不是今天/);
  assert.equal(merge(first, list, {}, now + 86_400_000).stocks['buy:000001'].events.length, 0); // 换日重新开始
});

test('the minute cron only ticks the intraday object and never dispatches; forecast slots dispatch on time', async () => {
  const calls = [];
  const stub = { fetch: async (request) => { calls.push(new URL(request.url).pathname); return Response.json({}); } };
  const binding = { idFromName: (name) => name, get: () => stub };
  const waits = [];
  const previous = globalThis.fetch;
  globalThis.fetch = async () => { throw new Error('不应该有外部请求'); };
  try {
    await worker.scheduled({ cron: INTRADAY_CRON, scheduledTime: Date.parse('2026-12-24T15:45:00+08:00') },
      { GH_TOKEN: 'x', STOCK_JOBS: binding, QUERY_BUDGET: binding }, { waitUntil: (p) => waits.push(p) });
    await Promise.all(waits);
  } finally { globalThis.fetch = previous; }
  assert.deepEqual(calls, ['/intraday/tick']);
  const at = (time) => dispatchesForSlot(Date.parse(`2026-12-24T${time}:00+08:00`));
  for (const time of ['08:45', '11:45', '20:15']) assert.deepEqual(at(time), ['event_forecast']);
  assert.deepEqual(at('15:15'), ['event_forecast', 'intraday_archive']);
  assert.deepEqual(at('15:45'), ['market_daily', 'index_daily']);
});

test('/intraday validates the date and passes through the stored record', async () => {
  const stub = { fetch: async (request) => Response.json({ got: (await request.json()).date }) };
  const binding = { idFromName: (name) => name, get: () => stub };
  const env = { STOCK_JOBS: binding, QUERY_BUDGET: binding };
  const get = (path, method = 'GET') => worker.fetch(new Request(`https://worker.test${path}`, { method, headers: { Origin: 'https://careypang.github.io' } }), env);
  assert.deepEqual(await (await get('/intraday?date=2026-12-24')).json(), { got: '2026-12-24' });
  assert.equal((await get('/intraday?date=1224')).status, 400);
  assert.equal((await get('/intraday', 'POST')).status, 405);
  assert.equal((await worker.fetch(new Request('https://worker.test/intraday'), {})).status, 503);
});

test('恰好等于阈值的低开 3% 和涨 5% 不因浮点误差漏判', () => {
  const m = { prev: 9, open: 8.73, limitUp: 9.9, bars: [
    { t: '0930', price: 8.73, vol: 10, vwap: 8.73 }, { t: '0935', price: 8.7, vol: 10, vwap: 8.72 },
    { t: '0941', price: 9.45, vol: 10, vwap: 8.8 }, { t: '0945', price: 8.7, vol: 10, vwap: 8.8 },
  ] };
  assert.ok(evaluateBuy(m).some((e) => e.id === 'skip_gap_down'));
  const sell = evaluateSell(m).map((e) => e.id);
  assert.ok(sell.includes('sell_gap_down') && sell.includes('sell_fade'));
});
