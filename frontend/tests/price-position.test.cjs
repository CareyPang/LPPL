const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const PP = require('../app/price-position.js');

function day(i) { return new Date(Date.UTC(2024, 0, 1) + i * 864e5).toISOString().slice(0, 10); }
function flat(n, price = 10) {
  return Array.from({ length: n }, (_, i) => ({ date: day(i), open: price, high: price * 1.01, low: price * 0.99, close: price, volume: 1 }));
}

test('levels exclude the current day from prior high and low and include it in averages', () => {
  const bars = flat(130);
  bars[129] = { ...bars[129], high: 20, low: 5, close: 12 };
  bars[125].high = 11; bars[100].low = 9;
  const L = PP.levels(bars, 129);
  assert.equal(L.h10, 11);
  assert.equal(L.h60, 11);
  assert.equal(L.l10, 9.9);
  assert.equal(L.l60, 9);
  assert.ok(Math.abs(L.ma20 - (19 * 10 + 12) / 20) < 1e-9);
  assert.ok(L.amp > 0.02);
});

test('a later bar does not change the levels computed for an earlier day', () => {
  const bars = flat(200);
  const before = PP.view(bars.slice(0, 150)).levels;
  bars[160].high = 99;
  assert.deepEqual(PP.view(bars, 149).levels, before);
});

test('trade return sells half at the target, stops on a close below the stop and exits on day 20', () => {
  const bars = flat(40);
  assert.ok(Math.abs(PP.tradeReturn(bars, 5, 9, 12).ret) < 1e-9);
  const hit = flat(40); hit[7].high = 12.5;
  assert.ok(Math.abs(PP.tradeReturn(hit, 5, 9, 12).ret - 0.1) < 1e-9);
  const stop = flat(40); stop[6].close = 8.9; stop[6].low = 8.8; stop[7].open = 8.5;
  const r = PP.tradeReturn(stop, 5, 9, 12);
  assert.equal(r.stopped, true);
  assert.ok(Math.abs(r.ret + 0.15) < 1e-9);
  assert.equal(PP.tradeReturn(bars, 30, 9, 12), null);
  const gap = flat(40); gap[7].open = 13; gap[7].high = 13.2;
  assert.ok(Math.abs(PP.tradeReturn(gap, 5, 9, 12).ret - 0.15) < 1e-9);
  assert.ok(Math.abs(PP.tradeReturn(gap, 5, 9, 12, false).ret - 0.1) < 1e-9);
});

test('pullback is not marked within ten sessions of an earlier trigger', () => {
  const bars = flat(200);
  bars[190].close = 10.05; bars[195].close = 10.05;
  assert.equal(PP.view(bars, 190).r1.on, true);
  assert.equal(PP.view(bars, 195).r1.on, false);
});

test('stock page keeps the calculator out of the assistant context', () => {
  const page = fs.readFileSync(path.join(__dirname, '../stock.html'), 'utf8');
  assert.match(page, /<details class="pp-calc" data-ai-exclude>/);
});

test('rebound needs five finished segments before it gives a level', () => {
  assert.equal(PP.reboundState(flat(300), 299).median, null);
});

test('markup lists levels and rule conditions without trade wording or probability', () => {
  const bars = flat(300);
  for (let i = 280; i < 300; i++) bars[i] = { ...bars[i], close: 10 + (i - 280) * 0.05, high: 10.2 + (i - 280) * 0.05 };
  const html = PP.html(PP.view(bars));
  assert.ok(html.includes('60 日前高'));
  assert.ok(html.includes('R1 回踩'));
  assert.ok(html.includes('不足 5 段'));
  assert.match(html, /pp-explain[\s\S]*R1 回踩<\/b>：[\s\S]*R2 突破<\/b>：[\s\S]*R3 反弹减仓<\/b>：[\s\S]*“本股历史”<\/b>：/);
  assert.doesNotMatch(html, /买入|卖出|止损|止盈|支撑|压力|概率|目标价/);
  assert.ok(PP.html(PP.view(flat(50))).includes('不足 120 个交易日'));
});

test('calculator reports loss at prior lows from cost, shares and capital', () => {
  const v = PP.view(flat(200));
  const r = PP.calc(v, 11, 1000, 100000);
  assert.ok(Math.abs(r.pnl - (10 / 11 - 1)) < 1e-9);
  assert.ok(Math.abs(r.rows[0].amount - (9.9 - 11) * 1000) < 1e-6);
  assert.ok(Math.abs(r.rows[0].share + 0.011) < 1e-9);
  assert.equal(PP.calc(v, null), null);
  assert.doesNotMatch(PP.calcHtml(r), /买入|卖出|止损|止盈/);
});

test('stock page loads the module before the view and has the panel', () => {
  const page = fs.readFileSync(path.join(__dirname, '../stock.html'), 'utf8');
  assert.ok(page.indexOf('app/price-position.js') < page.indexOf('app/stock-view.js'));
  assert.ok(page.includes('id="price-position"'));
});

test('index view lists levels only and never applies the stock rules', () => {
  const bars = Array.from({ length: 200 }, (_, i) => {
    const close = 3000 + Math.sin(i / 7) * 80 + i;
    return { date: new Date(Date.UTC(2015, 0, 1 + i)).toISOString().slice(0, 10), open: close - 3, high: close + 12, low: close - 12, close, volume: 1 };
  });
  const cut = PP.view(bars.slice(0, 150)), html = PP.html(cut, { levelsOnly: true });
  assert.match(html, /60 日前高/);
  assert.match(html, new RegExp(bars[149].date));
  assert.doesNotMatch(html, /R1|R2|R3|触发条件|买入|卖出|止损|止盈/);
  assert.equal(html, PP.html(PP.view(bars, 149), { levelsOnly: true }));
  assert.match(html, /没有通过/);
  assert.doesNotMatch(PP.html(cut, { levelsOnly: true, historical: true }), /没有通过|检验/);
});

test('stance text names the nearest levels above and below the close and the rule conditions, without trade wording', () => {
  const bars = flat(130);
  bars[129] = { ...bars[129], high: 12.5, low: 11.5, close: 12 };
  bars[125].high = 13; bars[100].low = 9;
  const s = PP.stance(PP.view(bars));
  assert.match(s.flat, /收盘 12\.00。\n上方最近的价位：10 日前高、20 日前高、60 日前高 13\.00（\+8\.3%）。\n下方最近的价位：/);
  assert.match(s.flat, /R1 回踩的条件：收盘在 9\.90 至 /);
  assert.match(s.flat, /R2 突破的条件：收盘高于 13\.00，并且前一日收盘没有高于它当时的 60 日前高，当日不满足/);
  assert.match(s.holding, /R3 反弹幅度：/);
  assert.match(s.flat + s.holding, /都没有通过/);
  assert.doesNotMatch(s.flat + s.holding, /买入|卖出|止损|止盈|加仓|减仓|概率/);
  assert.equal(PP.stance(null), null);
  const v = PP.view(bars);
  const near = PP.stance({ ...v, levels: { ...v.levels, ma20: 12.004, ma60: 11.996 } });
  assert.match(near.flat, /上方最近的价位：20 日均线 12\.00/);
  assert.match(near.flat, /下方最近的价位：60 日均线 12\.00/);
});
