const {test} = require('node:test');
const assert = require('node:assert/strict');
const {valid, render, unavailable, MIN_FORWARD} = require('../app/daily-review.js');

const stats = {days: 1197, hit: 0.6917, touch: 0.83, base: 0.2381, buyable: 0.4002, hit_buyable: 0.4175, net_mean: -0.01056, net_median: -0.02, net_win: 0.453};
const pick = (over = {}) => ({code: '000573', name: '<i>粤宏远</i>', close: 5.58, pct: 10.06, streak: 3, oneword: true, industry_sealed: 2, amount: 51003019, volume_ratio: 0.37, last_limit_days: 0, score: 0.7543, reason: '人形机器人', ...over});
const rule = (key, over = {}) => ({key, name: key, signal: 's', picks: [], picked_total: 0, recent: [],
  forward: {since: null, picked: 0, judged: 0, hits: 0, unbuyable: 0, completed: 0, mean_net: null}, ...over});
function data(over = {}) {
  return {
    schema: 'daily_review_v1', version: 'short_term_types_v1', asof: '2026-12-21', note: '不是买入建议。',
    market: {
      generated_at: '2026-12-21T11:03:51+00:00', up: 4431, down: 880, amount: 1.36e12, amount_prev: 1.35e12, sealed: 86, broken: 31, limit_down: 10,
      break_rate: 0.265, max_streak: 4, prev_sealed_n: 50, prev_sealed_mean_pct: 3.01, margin: null,
      themes: [{tag: '数据安全', sealed: 12, max_streak: 3, amount: 7.3e9, seal_fund: 1.3e9, names: ['太极股份'],
        highest: {code: '002368', name: '太极股份', streak: 3, amount: 3.5e8}, largest: {code: '300229', name: '拓尔思', streak: 1, amount: 1.19e9}}],
      flow: {provider: 'sina', concept: {in: [{name: '军工', net: 1.2e10, pct: 2.2}], out: []}, industry: {in: [], out: [{name: '银行', net: -3e9, pct: -0.5}]}},
      news: [{source: '财联社', time: '2026-12-21 19:00', title: '<b>快讯</b>', url: 'javascript:alert(1)'}],
    },
    regime: {m20: 0.0805, weak: false, rule: '全市场等权 20 日涨幅低于 −10%'},
    rules: [rule('Z1', {picks: [pick()], picked_total: 1}), rule('Z2'), rule('E'), rule('F', {picks: [pick({code: '300949', name: '奥雅股份', score: null})], picked_total: 1})],
    registered: [{key: 'A', name: '打板接力', names: ['国光电器'], net_mean: -0.01771, passed: false}],
    backtest: {
      range: ['2014-11-03', '2026-12-14'], sessions: 2940, cost: 0.003, hold: 3, segments: ['2014–2018', '2019–2021', '2022 年以后'],
      types: [{type: '首板（非一字）', n: 113459, days: 2900, win: 0.435, mean: -0.006, daymean: -0.0075, daywin: 0.4, t: -5, excess: -0.004, wl: 1.1, p5: -0.14, seg: [-0.01, -0.005, null]},
        {type: '20 日跌超 30% 后放量长阳', n: 20232, days: 900, win: 0.664, mean: 0.01, daymean: 0.0018, daywin: 0.5, t: 1, excess: 0.002, wl: 1.2, p5: -0.1, seg: [0.001, 0.002, 0.003]}],
      combos: {tested: 588, stable: []},
      regime: {rule: '全市场等权 20 日涨幅低于 −10%', rows: [{type: '全部股票（基准）', all: {daymean: -0.0006, daywin: 0.48, days: 2900}, weak: null}]},
      limit_model: {all: {dev: stats, test: stats, test_years: {}}, open: {dev: stats, test: {...stats, hit: 0.3952}, test_years: {}}},
    },
    ...over,
  };
}

test('schema and shape are checked before rendering', () => {
  assert.equal(valid(data()), true);
  assert.equal(valid({...data(), schema: 'x'}), false);
  assert.equal(valid({...data(), rules: [{key: 'Z1'}]}), false);
  assert.equal(valid(null), false);
});
test('top pick shows hit rate together with buyability and loss, never as advice', () => {
  const html = render(data());
  assert.match(html, /明天最可能涨停的一只/);
  assert.match(html, /69\.2%/);
  assert.match(html, /40\.0%/);
  assert.match(html, /−1\.06%/);
  assert.match(html, /猜中涨停不等于能赚钱/);
  assert.match(html, /不是买入建议/);
  assert.match(html, /当天没有符合条件的涨停股/);
  assert.doesNotMatch(html, /<i>粤宏远|<b>快讯|javascript:|NaN|undefined|建议买入|值得买入|必涨/);
  assert.match(html, /stock\.html\?code=000573/);
  assert.ok(html.indexOf('明天最可能涨停的一只') > html.indexOf('留存与事后核对'));
});
test('missing inputs are stated, not shown as zero', () => {
  const html = render(data());
  assert.match(html, /融资余额<\/span><b>缺<\/b>/);
  assert.match(html, /今天不满足/);
  assert.match(html, /检验未通过/);
  const bare = render(data({market: null, registered: null}));
  assert.match(bare, /当天的盘后数据没有取到/);
  assert.match(bare, /当天四种登记风格的选股没有取到/);
  assert.doesNotMatch(bare, /题材归纳/);
});
test('types can be sorted and forward returns wait for enough trades', () => {
  const byWin = render(data(), 'win');
  assert.ok(byWin.indexOf('放量长阳</td>') < byWin.indexOf('首板（非一字）</td>'));
  assert.match(byWin, /data-sort="win" aria-pressed="true"/);
  const few = rule('E', {forward: {since: '2026-12-21', picked: 9, judged: 0, hits: 0, unbuyable: 0, completed: 5, mean_net: 0.02}});
  const d = data(); d.rules[2] = few;
  assert.match(render(d), new RegExp('不足 ' + MIN_FORWARD + ' 笔'));
  assert.doesNotMatch(render(d), /\+2\.00%/);
  const z = rule('Z1', {picks: [pick()], recent: [{signal_date: '2026-12-18', recorded: '2026-12-21', code: '000001', name: '甲', score: 0.7, next_limit: 1, status: '开盘涨停买不到', entry_price: null, r1: null, r3: null, r5: null}],
    forward: {since: '2026-12-18', picked: 2, judged: 1, hits: 1, unbuyable: 1, completed: 0, mean_net: null}});
  const e = data(); e.rules[0] = z;
  assert.match(render(e), /1 次里次日涨停 1 次，开盘就封住买不到 1 次/);
  assert.match(render(e), /2026-12-21 补记/);
});
test('unpublished and unavailable are separate states', () => {
  assert.match(unavailable('unpublished'), /尚未发布/);
  assert.match(unavailable('network'), /暂时读取不到/);
});

test('candidate lists show both groups, backtest numbers and day-by-day history', () => {
  const {candidates} = require('../app/daily-review.js');
  const top5 = {dev: stats, test: {...stats, picks: 5985, day_any: 0.48, hit: 0.1332, base: 0.0135, buyable: 0.995, net_mean: -0.0044}, test_years: {}};
  const d = data({
    rules: [rule('Z1'), rule('Z2'), rule('L5', {picks: [pick()], picked_total: 1}),
      rule('S5', {picks: [pick({code: '600001', name: '乙', streak: 0, prev_streak: 2, touched: true, oneword: false, score: 0.21})], picked_total: 1}), rule('E'), rule('F')],
    candidates: [{key: 'L5', top_n: 5, ...top5}, {key: 'S5', top_n: 5, ...top5}],
    history: [{date: '2026-12-21', picks: []}, {date: '2026-12-18', picks: [
      {rule: 'L5', code: '000001', name: '甲', score: 0.7, next_limit: 1, status: '开盘涨停买不到', entry_price: null, r1: null, recorded: '2026-12-18'},
      {rule: 'S5', code: '600002', name: '丙', score: 0.2, next_limit: 0, status: '已买入', entry_price: 9.8, r1: -0.0123, recorded: '2026-12-18'}]}],
  });
  const now = candidates(d, null);
  assert.match(now, /连板候选/); assert.match(now, /首板候选/);
  assert.match(now, /盘中触板没封住，昨天 2 连板后断板/);
  assert.match(now, /13\.3%/); assert.match(now, /不是买入建议/); assert.match(now, /不是涨停的概率/);
  assert.doesNotMatch(now, /<i>粤宏远<\/i>/);
  const past = candidates(d, '2026-12-18');
  assert.match(past, /次日涨停<\/span> 开盘涨停买不到/);
  assert.match(past, /次日开盘 9\.80 买得到，再下一日收盘 <span class="dr-green">−1\.23%/);
  assert.match(past, /这一天 1 只里次日涨停 1 只/);
  assert.match(candidates(data(), null), /还没有连板候选和首板候选/);
});

test('v2 candidates show the holdout range, style labels, miss reasons and mark old-rule records', () => {
  const {candidates} = require('../app/daily-review.js');
  const top5 = {dev: stats, test: {...stats, days: 471, hit: 0.5762, base: 0.24, range: ['2025-01-02', '2026-12-11']}, train_to: '2025-12-30'};
  const d = data({
    limit_version: 'limit_v2',
    rules: [rule('Z1'), rule('Z2'), rule('L5', {picks: [pick({style: '换手2板'})], picked_total: 1}), rule('S5'), rule('E'), rule('F')],
    candidates: [{key: 'L5', top_n: 5, ...top5}, {key: 'S5', top_n: 5, ...top5}],
    history: [{date: '2026-12-21', picks: []}, {date: '2026-12-18', picks: [
      {rule: 'L5', version: 'limit_v2', code: '000001', name: '甲', score: 0.7, next_limit: 0, miss: '触板未封住', style: '<b>一字连板', status: '已买入', entry_price: 9.8, r1: 0.01, recorded: '2026-12-18'},
      {rule: 'S5', version: 'short_term_types_v1', code: '600002', name: '丙', score: 0.2, next_limit: 0, status: '已买入', entry_price: 9.8, r1: -0.0123, recorded: '2026-12-18'}]}],
  });
  const now = candidates(d, null);
  assert.match(now, /2017–2024 年的数据上定版/); assert.match(now, /2025-01-02 至 2026-12-11，471 个交易日/);
  assert.match(now, /只用 2025-12-30 以前的信号拟合/); assert.match(now, /换手2板<\/span>/); assert.match(now, /57\.6%/);
  assert.doesNotMatch(now, /2021 年底以前/);
  const past = candidates(d, '2026-12-18');
  assert.match(past, /次日没涨停：触板未封住/); assert.match(past, /&lt;b&gt;一字连板/);
  assert.equal((past.match(/旧规则<\/span>/g) || []).length, 1);
});

test('reason card lists facts, says what is missing, and the plan is marked as not backtested', () => {
  const {card, plan} = require('../app/daily-review.js');
  const c = {
    theme: {tags: [{tag: '<b>机器人', sealed: 3, max_streak: 5, role: '跟随'}], first_seal: '09:31:00', last_seal: '14:00:00'},
    news: [{time: '2026-12-23 10:00', title: '标题<x>', url: 'javascript:alert(1)'}, {time: '2026-12-23 11:00', title: '第二条', url: 'https://www.cls.cn/detail/1'}], news_kinds: ['并购重组'],
    money: {amount: 2.8e8, amount_rank: 1020, volume_ratio: 3.95, seal_fund: null, break_times: 2, turnover: 13.09, dragon_tiger: null},
    shape: {limits_10d: 2, limits_60d: 2, ret_20d: 0.33, from_ma60: 0.12, from_high20: 0, new_high_120d: false},
    model: {score: 0.317, rank: 5, pool_n: 30, drivers: [{key: 'streak', label: '连板和涨停史', effect: 0.1}]},
    peers: {style: '换手2板', dev: {picks: 1420, hit: 0.3829}, test: {picks: 258, hit: 0.4414}, miss: {'触板未封住': 0.378, '平开走弱': 0.3185}},
    risks: ['当天全市场炸板率 42%，封板不稳'], next_limit_price: 11.03, missing: {notice: '减持、监管函等公告没有检查'},
  };
  const html = card({card: c});
  assert.match(html, /&lt;b&gt;机器人（当天涨停 3 只，最高 5 板，它是跟随）/);
  assert.doesNotMatch(html, /javascript:/); assert.match(html, /href="https:\/\/www\.cls\.cn\/detail\/1"/);
  assert.match(html, /全市场第 1020/); assert.doesNotMatch(html, /封单/); assert.match(html, /龙虎榜净买卖前列里没有它/);
  assert.match(html, /留存段 44\.1%（258 只），开发段 38\.3%（1420 只）/); assert.match(html, /触板未封住 38%、平开走弱 32%/);
  assert.match(html, /排第 5/); assert.match(html, /不是涨停原因/); assert.match(html, /11\.03/); assert.match(html, /公告没有检查/);
  const bare = card({card: {...c, theme: null, news: null, missing: {market: '当天盘后数据没有取到', news: '财联社电报没有取到'}}});
  assert.match(bare, /当天盘后数据没有取到/); assert.match(bare, /财联社电报没有取到/); assert.match(bare, /龙虎榜缺/);
  assert.equal(card({}), '');
  const p = plan({version: 'plan_v1', note: '没有回测。', t1: '当天买入的股票下一个交易日才能卖出。', buy_day: 'A', sell_day: 'B',
    buy: [{id: 'x', kind: 'skip', text: '不买<'}], sell: [{id: 'y', kind: 'sell', text: '卖'}]});
  assert.match(p, /plan_v1，没有回测/); assert.match(p, /下一个交易日才能卖出/); assert.match(p, /不买&lt;/);
  assert.equal(plan(null), '');
});
