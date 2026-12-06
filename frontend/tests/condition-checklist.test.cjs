const test = require('node:test');
const assert = require('node:assert');
const C = require('../app/condition-checklist.js');

const scale = (s, status, windows) => ({ scale: s, label: s === '6-12m' ? '6–12个月' : '12–24个月', status, windows: windows || [] });
const decision = (over) => Object.assign({
  stance: { flat: [], holding: [] },
  top: { scales: [scale('6-12m', 'none'), scale('12-24m', 'none')] },
  bottom: { score: 0, asof: '2026-12-04', status: 'none', gate: { label: '估值未达门槛' },
    summary: { n: 19, winRate50w: 0.842, baselineWinRate50w: 0.524 } },
  cooling: { status: 'blocked' },
}, over);
const history = { scale_evidence: { '6-12m': 'dev' }, episode_summary: {
  '6-12m': { n_episodes: 31, buffer_days: 15, hit_rate_buffered: 0.0645, null_hit_rate_buffered: 0.0254 } } };
const signal = { current: { date: '2026-12-04', erp_pct: 0.41, pbn_pct: 0.88, signal: false },
  summary: { n_with_250d: 10, share_up_250: 0.8 }, baseline: { share_up_250: 0.5154 } };
const FORBIDDEN = /买入|卖出|加仓|减仓|止损|止盈|建仓|清仓|抄底|逃顶|准确率|胜率/;
const text = (view) => JSON.stringify(view);

test('counts met conditions per side and keeps frequency with its control', () => {
  const view = C.build({ decision: decision(), history, bottomSignal: signal, asof: '2026-12-04' });
  assert.deepEqual([view.flat.total, view.flat.met, view.flat.unknown], [3, 0, 0]);
  assert.deepEqual([view.holding.total, view.holding.met], [2, 1]);
  const score = view.flat.items[0];
  assert.equal(score.now, '估值未达门槛（2026-12-04）');
  assert.match(score.freq, /19 次.*84%.*对照 52%/);
  assert.match(view.flat.items[1].freq, /10 次.*80%.*对照 52%/);
  assert.match(view.holding.items[0].freq, /31 段.*6\.5%.*随机对照 2\.5%/);
  assert.equal(view.holding.items[0].evidence, 'dev');
  assert.equal(C.headline('空仓', view.flat), '空仓看 3 条，现在满足 0 条。');
  assert.doesNotMatch(text(view), FORBIDDEN);
});

test('a window on either main scale meets the top condition', () => {
  const view = C.build({ decision: decision({ top: { scales: [scale('6-12m', 'none'),
    scale('12-24m', 'window', [{ q20_date: '2027-03-01', q80_date: '2027-04-10' }])] } }), history, bottomSignal: signal });
  assert.equal(view.holding.items[0].state, 'met');
  assert.match(view.holding.items[0].now, /12–24个月 2027-03-01 至 2027-04-10/);
});

test('an uncomputed scale is unknown, not unmet', () => {
  const view = C.build({ decision: decision({ top: { scales: [scale('6-12m', 'none'), scale('12-24m', 'not_computed')] } }), history });
  assert.equal(view.holding.items[0].state, 'unknown');
  assert.equal(view.holding.unknown, 1);
});

test('replay shows no after-the-fact summaries and no latest-only signal', () => {
  const view = C.build({ decision: decision({ bottom: { score: 72, asof: '2015-06-12', status: 'candidate',
    summary: { n: 19, winRate50w: 0.842 } }, cooling: {} }), history, bottomSignal: signal, historical: true });
  view.flat.items.concat(view.holding.items).forEach((item) => assert.doesNotMatch(item.freq, /\d+ (次|段)/));
  assert.equal(view.flat.items[1].state, 'unknown');
  assert.doesNotMatch(text(view), /2026-12-04|0\.88|88%/);
  assert.equal(view.flat.items[0].state, 'met');
  assert.equal(C.headline('空仓', view.flat), '空仓看 3 条，现在满足 1 条，2 条没有数据。');
});

test('no stance means no checklist', () => {
  assert.equal(C.build({ decision: { stance: null } }), null);
});

test('a market reading from another day is listed but not counted', () => {
  const view = C.build({ decision: decision(), history, bottomSignal: signal, asof: '2026-11-30' });
  const item = view.flat.items[1];
  assert.equal(item.state, 'unknown');
  assert.match(item.now, /2026-12-04，和本页数据日期 2026-11-30 不是同一天，不计数/);
});

test('replay view is flagged so the after-the-fact evidence badge is not drawn', () => {
  assert.equal(C.build({ decision: decision(), history, historical: true }).historical, true);
  assert.equal(C.build({ decision: decision(), history }).historical, false);
});
