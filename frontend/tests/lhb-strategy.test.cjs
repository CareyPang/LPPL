'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { render } = require('../app/lhb-strategy.js');

test('returns empty string when strategy payload is missing or wrong schema', () => {
  assert.equal(render(null), '');
  assert.equal(render({ schema: 'other' }), '');
});

test('renders all four LHB strategy buckets, escapes untrusted text, and avoids promo wording', () => {
  const html = render({
    schema: 'lhb_strategy.v1',
    counts: { picks: 1, hold_green: 1, caution_orange: 1, escape_red: 1 },
    picks: [{ code: '600001', name: '<b>彩田龙</b>', net: 52000000, tag: '纯买锁仓·双线共振', reason: '彩田路(纯买4000万)、机构(纯买5000万)', action_hint: '前瞻观察：剔除一字板' }],
    hold_green: [{ code: '600001', name: '彩田龙', net: 52000000, tag: '绿灯锁仓·结构干净', reason: '零散户/零砸盘/零做T', action_hint: '持股结构占优' }],
    caution_orange: [{ code: '600002', name: '安贞高危', net: 15000000, tag: '橙灯高危·防核按钮', reason: '北京安贞门(净+3000万)', action_hint: '空仓不接盘' }],
    escape_red: [{ code: '600003', name: '拉萨接盘', net: -40000000, tag: '红灯必跑·散户接盘', reason: '买五出现 2 家散户大本营', action_hint: '持股优先撤退' }],
    backtest: {
      window: '2024-01 至 2026-12-14',
      cost_note: '扣 0.3% 双边成本',
      hold_rows: [{ tier: '红灯逃命', rule: '散户大本营>=2', n: 5029, t1_gap_pct: -3.17, t1_crash_pct: 38.9, verdict: '撤退' }],
      buy_rows: [{ key: 'patience_pure', label: '路线B', n: 52, x2_net_pct: 1.82, wr_pct: 50.0, pf: 1.55, oos26_pct: 5.66, note: '前瞻观察' }],
    },
    note: '仅作前瞻观察与风控参考，不构成买卖建议。',
  });
  assert.match(html, /龙虎榜席位选股与持仓避雷/);
  assert.match(html, /纯买精选 1/);
  assert.match(html, /红灯避雷 1/);
  assert.match(html, /stock\.html\?code=600001/);
  assert.match(html, /纯买锁仓·双线共振/);
  assert.match(html, /北京安贞门/);
  assert.match(html, /拉萨接盘/);
  assert.match(html, /−3\.17%/);
  assert.ok(!html.includes('<b>彩田龙</b>'));
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|高胜率/);
});
