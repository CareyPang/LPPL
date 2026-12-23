const test = require('node:test');
const assert = require('node:assert/strict');
const HS = require('../app/holding-situation.js');
const fixture = require('./fixtures/chan_parity.json');

function day(i) { return new Date(Date.UTC(2023, 0, 1) + i * 864e5).toISOString().slice(0, 10); }
function barsOf(high, low) { return high.map((h, i) => ({ date: day(i), open: (h + low[i]) / 2, high: h, low: low[i], close: (h + low[i]) / 2, volume: 1 })); }
/* 转折点之间各走 step 根，每根高低点各偏 0.1 */
function zigzag(points, step = 6) {
  const mids = [];
  for (let i = 0; i + 1 < points.length; i++) for (let k = 0; k < step; k++) mids.push(points[i] + (points[i + 1] - points[i]) * k / step);
  mids.push(points[points.length - 1]);
  return barsOf(mids.map((m) => m + 0.1), mids.map((m) => m - 0.1));
}
function pad(bars, n) { return barsOf(Array(n).fill(bars[0].high), Array(n).fill(bars[0].low)).concat(bars).map((b, i) => ({ ...b, date: day(i) })); }

test('chan() matches the Python implementation on the shared fixture', () => {
  const s = HS.chan(barsOf(fixture.high, fixture.low));
  const clean = (a) => a.map((x) => (Number.isNaN(x) ? null : x));
  assert.deepEqual(clean(s.zg), fixture.zg);
  assert.deepEqual(clean(s.zd), fixture.zd);
  assert.deepEqual(s.direction, fixture.direction);
  assert.deepEqual(s.buy3, fixture.buy3);
  assert.deepEqual(s.sell3, fixture.sell3);
  assert.deepEqual(s.strokes.map((x) => [x.dir, x.low, x.high, x.start, x.end, x.confirmed]), fixture.strokes);
  assert.deepEqual([s.pending.kind, s.pending.price, s.pending.day], fixture.pending);
  assert.ok(fixture.strokes.length > 20 && fixture.buy3.length + fixture.sell3.length > 0);
});

test('a later bar does not change the situation computed for an earlier day', () => {
  const bars = barsOf(fixture.high, fixture.low);
  const before = HS.view(bars.slice(0, 600));
  assert.deepEqual(HS.view(bars, 599), before);
});

test('view places the close in the range and against the latest centre, and paths carry the centre prices', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16]), 260);
  const v = HS.view(bars);
  assert.equal(v.zg, 18.1);
  assert.equal(v.zd, 12.9);
  assert.equal(v.centre, 'inside');
  assert.equal(v.position, 'middle');
  const paths = HS.paths(v);
  assert.deepEqual(paths.filter((p) => /^收盘.*(18\.10|12\.90)/.test(p.cond)).map((p) => p.rule), [null, 'H4']);
  assert.ok(paths.every((p, i) => i === 0 || paths[i - 1].price >= p.price));
});

test('third-buy day is reported while it is recent and the close above the centre points back to ZG', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 30, 22, 34, 28]), 260);
  const s = HS.chan(bars);
  const v = HS.view(bars, s.buy3[0] + 3);
  assert.equal(v.buy3, bars[s.buy3[0]].date);
  assert.equal(v.centre, 'above');
  assert.match(HS.paths(v).find((p) => p.rule === 'H1').cond, /收盘跌回 18\.10 以下/);
});

test('no situation without 250 bars or a confirmed stroke', () => {
  assert.equal(HS.view(zigzag([10, 20, 12, 18, 13, 19])), null);
  assert.equal(HS.view(barsOf(Array(300).fill(10.1), Array(300).fill(9.9))), null);
  assert.match(HS.html(null), /不判定当前情况/);
});

test('stance and html give objective ZG/ZD structure levels, explicit failed-rule wording, and historical stats without advisory wording', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16]), 260);
  const v = HS.view(bars);
  const text = HS.stance(v);
  assert.match(text, /近 120 日区间 .* 至 .*，收盘 .* 在区间的中部/);
  assert.match(text, /收盘高于 18\.10（\+[\d.]+%）：向上离开中枢（中枢上沿 ZG 客观结构位）/);
  assert.match(text, /收盘跌破 12\.90（−[\d.]+%）：向下离开中枢（中枢下沿 ZD 客观结构位）（H4 跌破中枢下沿条件，检验未通过）/);
  assert.match(text, /同样情况（[\d,]+ 个股票日）之后 20 个交易日/);
  assert.match(text, /页面不提供仓位与操作建议/);
  assert.doesNotMatch(text, /防守止损|破位防守|低吸观察|减仓|止损|止盈|加仓|附历史回测参考|高胜率|立即满仓买入|必涨|稳赚/);

  const page = HS.html(v, false);
  assert.match(page, /（H4 检验未通过）/);
  assert.match(page, /（检验未通过）<\/td>/);
  assert.doesNotMatch(page, /防守止损|破位防守|低吸观察|减仓|止损|止盈|加仓|附历史回测参考|高胜率/);
});

test('replay shows the structure of that day without later statistics or verdicts', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16]), 260);
  const page = HS.html(HS.view(bars), true);
  assert.match(page, /回放时不显示/);
  assert.doesNotMatch(page, /hs-stats|hs-rules|未通过/);
});

test('H1 is tagged only while the centre is still the one the third buy left', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 30, 22, 34, 28]), 260);
  const v = HS.view(bars, HS.chan(bars).buy3[0] + 3);
  assert.equal(v.buy3Zg, true);
  assert.equal(HS.paths(Object.assign({}, v, { buy3Zg: false })).some((p) => p.rule === 'H1'), false);
  assert.equal(HS.paths(Object.assign({}, v, { centre: 'below', sell3: v.date })).some((p) => p.rule === 'H2'), false);
});

test('adjust() removes an ex-dividend gap and keeps the last day at its traded price', () => {
  const raw = pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16]), 260);
  const cut = raw.length - 30;
  const split = raw.map((b, i) => (i < cut ? { ...b, open: b.open * 2, high: b.high * 2, low: b.low * 2, close: b.close * 2 } : b));
  const ph = { dates: raw.map((b) => b.date), close: raw.map((b) => b.close * 7) };
  const adj = HS.adjust(split, ph, null);
  assert.equal(adj.adjusted, true);
  adj.bars.forEach((b, i) => { assert.ok(Math.abs(b.high - raw[i].high) < 1e-9); assert.ok(Math.abs(b.close - raw[i].close) < 1e-9); });
  const a = HS.view(split, null, ph), b = HS.view(raw);
  assert.equal(a.adjusted, true);
  assert.equal(a.cell, b.cell);
  assert.ok(Math.abs(a.zg - b.zg) < 1e-9 && Math.abs(a.close - split[split.length - 1].close) < 1e-9);
  assert.notEqual(HS.view(split).zg, b.zg);
  assert.equal(HS.adjust(split, { dates: [], close: [] }, null).adjusted, false);
});

test('own history uses only days at least 20 bars before the day shown', () => {
  const bars = pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16, 12, 18, 13, 19, 12.5, 19.5, 13, 16], 8), 260);
  const v = HS.view(bars, bars.length - 40);
  const longer = HS.view(bars.concat(bars.slice(-30).map((b, i) => ({ ...b, date: '2099-01-' + String(i + 1).padStart(2, '0'), close: b.close * 3 }))), bars.length - 40);
  assert.deepEqual(v.own, longer.own);
  assert.ok(v.since && v.since.days > 0 && v.since.high >= v.since.low);
});

test('adjust() keeps equal highs equal when the factor is constant and prices are rounded', () => {
  const r2 = (x) => Math.round(x * 100) / 100;
  const raw = pad(zigzag([3, 4, 3.2, 3.9, 3.3, 4, 3.2, 3.9, 3.3, 3.6]), 260).map((b) => ({ ...b, open: r2(b.open), high: r2(b.high), low: r2(b.low), close: r2(b.close) }));
  const r3 = (x) => Math.round(x * 7.3 * 1000) / 1000;
  const ph = { dates: raw.map((b) => b.date), close: raw.map((b) => r3(b.close)) };
  const a = HS.adjust(raw, ph, null);
  assert.equal(a.adjusted, true);
  a.bars.forEach((b, i) => assert.equal(b.high, raw[i].high));
  const full = { ...ph, open: raw.map((b) => r3(b.open)), high: raw.map((b) => r3(b.high)), low: raw.map((b) => r3(b.low)) };
  const c = HS.adjust(raw, full, null);
  c.bars.forEach((b, i) => assert.ok(Math.abs(b.high - raw[i].high) < 0.005));
  assert.equal(HS.view(raw, null, ph).zg, HS.view(raw).zg);
});

test('stats rows have one cell per header column', () => {
  const html = HS.html(HS.view(pad(zigzag([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13, 16]), 260)));
  const m = html.match(/<table class="table hs-stats">.*?<\/table>/s);
  if (!m) return;
  const heads = (m[0].match(/<th>/g) || []).length;
  m[0].split('<tr>').slice(2).forEach((row) => {
    const span = row.match(/colspan="(\d+)"/);
    assert.equal((row.match(/<td/g) || []).length + (span ? Number(span[1]) - 1 : 0), heads);
  });
});
