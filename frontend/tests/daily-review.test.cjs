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

test('l_r7 block renders holdout stats, slippage stress, risk flags, and empty-day notice safely', () => {
  const {candidates} = require('../app/daily-review.js');
  const top5 = {dev: stats, test: {...stats, days: 471, hit: 0.5762, base: 0.24, range: ['2025-01-02', '2026-12-11']}, train_to: '2025-12-30'};
  const l_r7 = {
    key: 'L3', version: 'limit_lbh_r7_v1', threshold: 0.265, max_picks: 3, open_window: [0.02, 0.06],
    open_rule: 'L-R8 执行观察：次日 09:25 开盘涨幅 +2%（含）至 +6%（不含）',
    exit_rule: 'X2 卖点纪律：买入次日收盘未封涨停当日离场',
    slippage_note: '实盘按双边 0.5%–0.8% 评估。',
    holdout: {
      range: ['2025-01-02', '2026-12-11'], days: 471,
      L_R7: {days: 421, n: 961, buyable: 0.8907, BH: 0.283},
      L_R8: {bought: 215, BHb: 0.493, net_03: 0.0088, win_03: 0.5189, loss_03: -0.0858},
      slippage_stress: {'L-R8': {'0.6%': {mean: 0.0058}, '0.8%': {mean: 0.0038}}},
    },
    empty_day: false,
    picks: [pick({code: '603122', name: '合富中国', streak: 2, oneword: false, score: 0.31, risk_flags: ['同业独苗（缺板块共振）', '距异动红线约 4.5pp']})],
    forward: {since: '2026-12-25', picked: 1, judged: 0, hits: 0},
    x2_forward: {completed: 0},
  };
  const d = data({
    limit_version: 'limit_v2',
    rules: [rule('Z1'), rule('Z2'), rule('L5'), rule('S5'), rule('E'), rule('F')],
    candidates: [{key: 'L5', top_n: 5, ...top5}, {key: 'S5', top_n: 5, ...top5}],
    l_r7,
    history: [{date: '2026-12-21', picks: []}],
  });
  const html = candidates(d, null);
  assert.match(html, /连板精选（L-R7 \/ L-R8 · 过门槛才出）/);
  assert.match(html, /49\.3%/);
  assert.match(html, /含滑点压力测试/);
  assert.match(html, /同业独苗（缺板块共振）/);
  assert.match(html, /距异动红线约 4\.5pp/);
  assert.match(html, /X2 卖点纪律/);
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|NaN|undefined/);
  const emptyHtml = candidates({...d, l_r7: {...l_r7, empty_day: true, picks: []}}, null);
  assert.match(emptyHtml, /按规则空仓观察，不硬凑名单/);
});

test('leaders tab separates acceleration track from pullback/rebound track with regime gate banner', () => {
  const {candidates} = require('../app/daily-review.js');
  const top5 = {dev: stats, test: {...stats, days: 471, hit: 0.5762, base: 0.24, range: ['2025-01-02', '2026-12-11']}, train_to: '2025-12-30'};
  const l_r7 = {
    key: 'L3', version: 'limit_lbh_r7_v1', threshold: 0.265, max_picks: 3, open_window: [0.02, 0.06],
    open_rule: 'L-R8：+2%~+6%', exit_rule: '纯 X2', slippage_note: '滑点提示',
    holdout: {
      range: ['2025-01-02', '2026-12-11'], days: 471,
      L_R7: {days: 419, n: 986, buyable: 0.9026, BH: 0.2789},
      L_R8: {bought: 216, BHb: 0.4907, net_03: 0.01003, win_03: 0.5327, loss_03: -0.0848},
      slippage_stress: {'L-R8': {'0.6%': {mean: 0.00703}, '0.8%': {mean: 0.00503}}},
      regime_x2_upgrade: {
        tune_17_22: {n: 328, mean_03: 0.0262, pl_03: 1.89},
        val_23_24: {n: 130, mean_03: 0.0115, pl_03: 1.52, pos_years: '2/2'},
        recheck_25_26: {n: 161, mean_03: 0.0181, mean_06: 0.0152, pl_03: 1.4},
      },
    },
    empty_day: false,
    picks: [pick({code: '603122', name: '合富中国', streak: 2, oneword: false, score: 0.31})],
    forward: {since: '2026-12-25', picked: 1, judged: 0, hits: 0},
    x2_forward: {completed: 0},
  };
  const pullback_watch = {
    asof: '2026-12-21',
    track_note: '路线二方向相反，严禁追高开 >+1.5%。',
    leaderlab_young: {
      asof: '2026-12-21',
      picks: [{
        code: '300502', name: '<b>新易盛</b>', close: 160.0, pct: -2.1, amount: 5.2e9,
        days_from_peak: 3, drawdown_pct: 8.4, vol_vs_peak: 0.72, ma5: 164.2, ma20: 152.0, stop_ref_atr: 151.8,
      }],
      entry_rule: '09:30-09:40 确认站回 VWAP',
      mode_eval: {strict5_desc: 'strict5 年均241只', broad_desc: 'broad 增量+37.5%'},
      note: '非买入建议。',
    },
    dh: {
      date: '2026-12-18', stale: true,
      D: [{code: '000908', name: '石药景峰', close: 4.72, pct: -7.81, cap: 42.4, streak: 1, gap_days: 3, dscore: 9, miss: ['c_small'], limit_low: 4.6, above20: true, trend: true, macd0: true, flow1: 1.5e7}],
      H: [{code: '002017', name: '东信和平', close: 21.0, pct: 0.57, cap: 127.0, streak: 2, gap_days: 1, nl20: 4, h_bt: true, limit_low: 19.5, above20: true, trend: false, macd0: true, flow1: null}],
      note: '只作观察。',
    },
  };
  const d = data({
    limit_version: 'limit_v2',
    market_regime: {asof: '2026-12-21', phase: '退潮', block_entry: true, reason: '上涨占比 22.1% < 30%', breadth: 0.221, sealed: 18, limit_down: 35},
    rules: [rule('Z1'), rule('Z2'), rule('L5'), rule('S5'), rule('E'), rule('F')],
    candidates: [{key: 'L5', top_n: 5, ...top5}, {key: 'S5', top_n: 5, ...top5}],
    l_r7,
    pullback_watch,
    history: [{date: '2026-12-21', picks: []}],
  });
  const html = candidates(d, null);
  assert.match(html, /退潮硬停手已触发（次日两条路线均禁开新仓）/);
  assert.match(html, /退潮日仅观察·次日停手/);
  assert.match(html, /路线一 · 连板加速线/);
  assert.match(html, /路线二 · 强势回调 \/ 断板反包线/);
  assert.match(html, /退潮硬停手 \+ 纯 X2 封板骑行/);
  assert.match(html, /\+1\.15%/);
  assert.match(html, /LeaderLab 强势回调早修池/);
  assert.match(html, /0\.8×ATR10 防守参考 151\.80/);
  assert.match(html, /断板反包观察池（D 低位吸筹 \/ H 辨识度）/);
  assert.match(html, /存档日 2026-12-18（非 2026-12-21）/);
  assert.match(html, /石药景峰/);
  assert.match(html, /东信和平/);
  assert.ok(!html.includes('<b>新易盛</b>'));
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|NaN|undefined/);
  // 默认聚焦路线一（连板加速）并隐藏路线二，同时把无门槛对照模型 L5/S5 折叠；切到路线二后隐藏路线一
  assert.match(html, /class="dr-track dr-track-accel" aria-label=/);
  assert.match(html, /class="dr-track dr-track-pullback" hidden/);
  assert.match(html, /class="dr-ctrl-fold"/);
  const pbHtml = candidates(d, null, 'pullback');
  assert.match(pbHtml, /class="dr-track dr-track-accel" hidden/);
  assert.match(pbHtml, /class="dr-track dr-track-pullback" aria-label=/);
  // 非退潮日显示绿/稳态门控条
  const okHtml = candidates({...d, market_regime: {asof: '2026-12-21', phase: '发酵', block_entry: false, reason: '', breadth: 0.62, sealed: 78, limit_down: 4}}, null);
  assert.match(okHtml, /市场环境门控：发酵（未触发退潮停手）/);
  assert.doesNotMatch(okHtml, /退潮硬停手已触发/);
});

test('l_r7 hard veto separates clean_picks from vetoed_picks and renders dual modes without banned words', () => {
  const {candidates} = require('../app/daily-review.js');
  const top5 = {dev: stats, test: {...stats, days: 471, hit: 0.5762, base: 0.24, range: ['2025-01-02', '2026-12-11']}, train_to: '2025-12-30'};
  const d = data({
    limit_version: 'limit_v2',
    market_regime: {asof: '2026-12-31', phase: '发酵', block_entry: false, breadth: 0.58, sealed: 60, limit_down: 5},
    rules: [rule('Z1'), rule('Z2'), rule('L5'), rule('S5'), rule('E'), rule('F')],
    candidates: [{key: 'L5', top_n: 5, ...top5}, {key: 'S5', top_n: 5, ...top5}],
    l_r7: {
      key: 'L3', version: 'limit_lbh_r7_v1', threshold: 0.265, max_picks: 3, open_window: [0.02, 0.06],
      open_rule: 'L-R8', exit_rule: 'X2 / E7', slippage_note: '滑点提示',
      holdout: {range: ['2025-01-02', '2026-12-11'], days: 471, L_R7: {}, L_R8: {}},
      dual_modes: {
        win_mode: {name: '模式 A · 唯一龙头锁溢价版（胜率优先）', entry_rule: 'rk==1 + +3%~+8%', exit_rule: 'E7', val_23_24: {win_03: 0.662, mean_03: 0.0155, pl_03: 0.68}, recheck_25_26: {win_03: 0.623, mean_06: 0.0037}, tradeoff: '历史重算口径'},
        x2_mode: {name: '模式 B · L-R8 封板骑行版（盈亏比优先）', entry_rule: 'rk<=3 + +2%~+6%', exit_rule: 'X2', val_23_24: {win_03: 0.438, mean_03: 0.0115, pl_03: 1.52}, recheck_25_26: {win_03: 0.503, mean_06: 0.0152}, tradeoff: '盈亏比优先'},
      },
      picks: [pick({code: '605255', name: '天普股份', vetoed: true, veto_reasons: ['成交额<3亿（防滑点）', '14:30后尾盘偷袭板（14:51首封）']})],
      clean_picks: [],
      vetoed_picks: [pick({code: '605255', name: '天普股份', first_seal: '14:51:35', vetoed: true, veto_reasons: ['成交额<3亿（防滑点）', '14:30后尾盘偷袭板（14:51首封）']})],
      forward: {since: '2026-12-25', picked: 1, judged: 0, hits: 0},
      x2_forward: {completed: 0},
    },
    history: [{date: '2026-12-21', picks: []}],
  });
  const html = candidates(d, null);
  assert.match(html, /模式 A · 唯一龙头锁溢价版/);
  assert.match(html, /66\.2%/);
  assert.match(html, /均被风控硬否决拦截/);
  assert.match(html, /14:30后尾盘偷袭板/);
  assert.match(html, /今日主选 0 只/);
  assert.doesNotMatch(html, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);

  // Early bomb-rate brake + clean-seal / utility / LHB resonance tags
  const resHtml = candidates({
    ...d,
    market_regime: {asof: '2026-12-31', phase: '发酵', block_entry: false, early_brake: true, early_brake_reason: '全市场炸板率 44.0% ≥ 40%'},
    l_r7: {
      ...d.l_r7,
      early_brake: true,
      bomb_rate: 0.44,
      utility_upgrade: {clean_seal_desc: '低振幅干净板 57.7%', utility_gbm_desc: '单调效用高确信 PF 2.12'},
      clean_picks: [pick({code: '002212', name: '天融信', amplitude_pct: 5.2, conviction_tags: ['★ 龙头×彩田合体共振', '效用高确信(PF 2.12)', '低振幅干净板(5.2%)']})],
      vetoed_picks: [],
    },
  }, null);
  assert.match(resHtml, /打板退潮早刹预警/);
  assert.match(resHtml, /★ 龙头×彩田合体共振/);
  assert.match(resHtml, /效用高确信\(PF 2\.12\)/);
  assert.match(resHtml, /振幅 5\.2%/);
  assert.doesNotMatch(resHtml, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);
});


