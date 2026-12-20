const {test} = require('node:test');
const assert = require('node:assert/strict');
const {valid, render, unavailable, forward, MIN_FORWARD} = require('../app/style-picks.js');

function rule(over = {}) {
  return {
    key: 'C', name: '断板博弈', signal: '连续涨停至少 2 天后，今天没有涨停也没有跌停', entry: '次日开盘价', exit: '再下一日收盘',
    main: 1, source: '流传讲法',
    backtest: {range: ['2014-11-03', '2026-11-27'], verdict: '有超额但扣成本后不赚钱', passed: false, trades: 18680,
      win_rate_net: 0.4346, excess_mean: 0.006, net_mean: 0.0009},
    forward: {since: '2026-12-18', picked: 5, unbuyable: 1, completed: 3, win_rate_net: 0.6667, mean_net: 0.01},
    picks: [{code: '600376', name: '<b>首开</b>', industry: '房地产开发', close: 3.7, pct: 5.4, prev_streak: 2, sealed: false}],
    recent: [{signal_date: '2026-12-17', code: '000001', name: '甲', status: '已买入', entry_price: 10, r1: -0.02, r3: null, r5: null}],
    ...over,
  };
}
const data = (rules = [rule()]) => ({schema: 'style_picks_v1', version: 'short_term_styles_v2', asof: '2026-12-18', note: '不是买入建议。', rules});

test('schema and shape are checked before rendering', () => {
  assert.equal(valid(data()), true);
  assert.equal(valid({...data(), schema: 'x'}), false);
  assert.equal(valid(data([{key: 'A'}])), false);
  assert.equal(valid(null), false);
});
test('failed rules are labelled and forward win rate waits for enough trades', () => {
  const html = render(data());
  assert.match(html, /检验未通过/);
  assert.doesNotMatch(html, /检验通过/);
  assert.match(html, /截至 2026-12-18 收盘/);
  assert.match(html, /不足 20 笔，暂不显示胜率/);
  assert.doesNotMatch(html, /66\.7%/);
  assert.doesNotMatch(html, /<b>首开|NaN|undefined|值得买入|建议买入/);
  assert.match(html, /stock\.html\?code=600376/);
  assert.match(html, /−2\.00%/);
  const enough = forward({since: '2026-12-18', picked: 30, unbuyable: 2, completed: MIN_FORWARD, win_rate_net: 0.45, mean_net: -0.004}, 1);
  assert.match(enough, /45\.0%/);
  assert.match(enough, /−0\.40%/);
});
test('empty picks, unpublished and unavailable are separate states', () => {
  assert.match(render(data([rule({picks: []})])), /当天没有符合条件的股票/);
  const two = data([rule({key: 'A', name: '打板接力'}), rule()]);
  assert.match(render(two, 'C'), /<article class="sp-detail" data-rule="C"/);
  assert.match(render(two, 'zz'), /<article class="sp-detail" data-rule="A"/);
  assert.equal((render(two).match(/data-pick=/g) || []).length, 2);
  assert.match(unavailable('unpublished'), /尚未发布/);
  assert.match(unavailable('unavailable'), /读取不到/);
});
