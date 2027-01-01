'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { render } = require('../app/lhb-strategy.js');

test('returns empty string when strategy payload is missing or wrong schema', () => {
  assert.equal(render(null), '');
  assert.equal(render({ schema: 'other' }), '');
});

test('renders all four LHB strategy buckets, Caitianlu combo & exit highlights, escapes untrusted text, and avoids promo wording', () => {
  const html = render({
    schema: 'lhb_strategy.v1',
    counts: { picks: 2, caitian_combo: 1, eb_positive: 1, hold_green: 1, caution_orange: 2, caitian_exit: 1, escape_red: 1 },
    picks: [
      {
        code: '002439',
        name: '启明星辰',
        close: 17.60,
        net: 95000000,
        caitian_combo: true,
        caitian_pick: true,
        caitian_mode: 'caitian_m13',
        caitian_seats: ['彩田路·杭州文一(净+7302万)', '彩田路·中金湖南(净+3526万)'],
        tag: '★ 彩田系双马甲先行合体',
        reason: '彩田路系 2 席位同日联手净买',
        action_hint: '彩田系高低切前瞻观察，非买入建议',
      },
      {
        code: '600001',
        name: '<b>彩田龙</b>',
        net: 52000000,
        caitian_combo: false,
        eb_positive: true,
        tag: '纯买锁仓·双线共振',
        reason: '彩田路·主号(纯买4000万)、机构(纯买5000万)',
        action_hint: '前瞻观察：剔除一字板',
      },
    ],
    hold_green: [{ code: '600001', name: '彩田龙', net: 52000000, tag: '绿灯锁仓·结构干净', reason: '零散户/零砸盘/零做T', action_hint: '持股结构占优' }],
    caution_orange: [
      { code: '603890', name: '春秋电子', net: -180000000, caitian_exit: true, tag: '橙灯预警·彩田双席清仓', reason: '彩田路系 2 家核心席位同日同步清仓', action_hint: '警惕板块退潮' },
      { code: '600002', name: '安贞高危', net: 15000000, tag: '橙灯高危·防核按钮', reason: '北京安贞门(净+3000万)', action_hint: '空仓不接盘' },
    ],
    escape_red: [{ code: '600003', name: '拉萨接盘', net: -40000000, tag: '红灯必跑·散户接盘', reason: '买五出现 2 家散户大本营', action_hint: '持股优先撤退' }],
    backtest: {
      window: '2024-01 至 2026-12-14',
      cost_note: '扣 0.3% 双边成本',
      hold_rows: [{ tier: '红灯逃命', rule: '散户大本营>=2', n: 5029, t1_gap_pct: -3.17, t1_crash_pct: 38.9, verdict: '撤退' }],
      buy_rows: [{ key: 'caitian_combo', label: '★ 彩田系双马甲合体', n: 14, x2_net_pct: 3.62, wr_pct: 50.0, pf: 2.15, oos26_pct: 3.62, note: '前瞻观察' }],
    },
    note: '仅作前瞻观察与风控参考，不构成买卖建议。',
  });
  assert.match(html, /龙虎榜席位选股与持仓避雷/);
  assert.match(html, /★ 彩田系合体 1/);
  assert.match(html, /EB正期望 1/);
  assert.match(html, /M1\/M3非板吸筹/);
  assert.match(html, /EB动态正期望/);
  assert.match(html, /彩田清仓预警 1/);
  assert.match(html, /is-caitian-combo/);
  assert.match(html, /is-caitian-exit/);
  assert.match(html, /彩田路·杭州文一\(净\+7302万\)/);
  assert.match(html, /彩田路·中金湖南\(净\+3526万\)/);
  assert.match(html, /★ 彩田系双马甲先行合体/);
  assert.match(html, /橙灯预警·彩田双席清仓/);
  assert.match(html, /纯买精选 2/);
  assert.match(html, /红灯避雷 1/);
  assert.match(html, /stock\.html\?code=600001/);
  assert.match(html, /北京安贞门/);
  assert.match(html, /拉萨接盘/);
  assert.match(html, /−3\.17%/);
  assert.ok(!html.includes('<b>彩田龙</b>'));
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|高胜率/);
  assert.match(html, /data-lhb-filter/);
});

test('avoids duplicate stock code when name is missing and folds long orange/red lists past 6 items', () => {
  const many = Array.from({ length: 8 }, (_, idx) => ({
    code: String(600100 + idx),
    name: idx === 0 ? '' : `测试股${idx}`,
    net: -20000000,
    tag: '红灯避雷',
    reason: '拉萨聚集',
  }));
  const html = render({
    schema: 'lhb_strategy.v1',
    counts: { picks: 0, hold_green: 0, caution_orange: 0, escape_red: 8 },
    picks: [],
    hold_green: [],
    caution_orange: [],
    escape_red: many,
  });
  assert.doesNotMatch(html, /600100 <small>600100/);
  assert.match(html, /<details class="lhb-strat-more"><summary>展开其余 2 只…<\/summary>/);
});
