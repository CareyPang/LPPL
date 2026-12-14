'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Decision = require('../app/decision-state.js');

const ASOF = '2026-11-23';
function setup() {
  const factors = { valuation: 0.76, clearing: 0.5,
    erp_pct: 0.442, pbn_pct: 0.888, dd_52w: -0.404 };
  const top = { signal_status: 'no_qualified_fit',
    indicators: { '6-12m': { signal_status: 'no_qualified_fit', evidence: 'dev' } },
    lppls_confidence: { scale_evidence: { '6-12m': 'dev', '12-24m': 'dev' }, evidence: 'dev' },
    scale_clusters: { '6-12m': [], '12-24m': [] } };
  return {
    data: { symbol: 'sh000688', assetType: 'index', market: 'cn', modelStatus: 'ok', modelAsOf: ASOF, marketAsOf: ASOF,
      raw: { symbol: 'sh000688', asof: ASOF, top, model_version: 'published-v1' }, top },
    context: { code: 'sh000688', assetType: 'index', market: 'cn', scale: '6-12m', rule: 'box', asof: '' },
    history: { symbol: 'sh000688', frames: [
      { asof: '2026-11-16', fco_neg_intensity: 0.46, bottom_factors: { ...factors, clearing: 0.01 } },
      { asof: ASOF, fco_neg_intensity: 0.625, bottom_factors: factors },
    ], bottom_summary: { n_events: 9, n_with_50w: 8, win_rate_50w: 0.75, baseline_win_rate_50w: 0.383,
      median_ret_50w: 0.205, median_post_min_50w: -0.141 } },
  };
}
function score(input, value, overrides = {}) {
  const frame = input.history.frames.at(-1);
  frame.fco_neg_intensity = value / 100;
  frame.bottom_factors = { ...frame.bottom_factors, ...overrides };
}
function active(input, start = ASOF, end = '2026-12-01', scale = '6-12m') {
  input.data.raw.top.indicators[scale] = { signal_status: 'signal', evidence: 'dev' };
  input.data.raw.top.scale_clusters[scale] = [{ q20_date: start, q80_date: end, share: 0.7, n: 7 }];
}

test('same-day published score, actual weights and prior change are shown without inventing a position', () => {
  const state = Decision.build(setup());
  assert.equal(state.bottom.score, 62.5);
  assert.equal(state.bottom.asof, ASOF);
  assert.equal(state.bottom.stale, false);
  assert.ok(Math.abs(state.bottom.delta - 16.5) < 1e-10);
  assert.equal(state.bottom.previousAsOf, '2026-11-16');
  assert.deepEqual(state.bottom.components.map(x => x.weight), [0.6, 0.4]);
  assert.equal(state.conclusion.status, 'bottom_probe');
  assert.equal(state.conclusion.tone, 'green');
  assert.equal(state.bottom.summary.n, 8);
  assert.equal(state.bottom.summary.nEvents, 9);
  assert.match(state.bottom.summary.label, /50周/);
  assert.equal(state.provenance.modelVersion, 'published-v1');
  assert.equal('targetPct' in state.conclusion, false);
});

test('an active top interval takes precedence over a high bottom score, including zero-day lead', () => {
  const input = setup(); score(input, 80); active(input);
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 80);
  assert.equal(state.bottom.status, 'candidate');
  assert.equal(state.top.status, 'active');
  assert.equal(state.top.windows[0].q20_date, ASOF);
  assert.equal(state.conclusion.status, 'top_watch');
  assert.equal(state.conclusion.tone, 'red');
  assert.ok(state.conclusion.blockers.length);
});

test('expired windows remain history and an old generic signal cannot turn them into a current warning', () => {
  const input = setup();
  delete input.data.raw.top.indicators['6-12m'];
  input.data.raw.top.signal_status = 'signal';
  input.data.raw.top.scale_clusters['6-12m'] = [{ q20_date: '2026-07-01', q80_date: '2026-07-20', share: 1 }];
  const state = Decision.build(input);
  assert.equal(state.top.status, 'expired');
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.top.expiredWindows.length, 1);
  assert.equal(state.conclusion.status, 'bottom_probe');
});

test('explicit current no-fit overrides an old signal and a stale future window', () => {
  const input = setup(); input.data.raw.top.signal_status = 'signal';
  input.data.raw.top.scale_clusters['6-12m'] = [{ q20_date: '2026-11-26', q80_date: '2026-12-02', share: 1 }];
  const state = Decision.build(input);
  assert.equal(state.top.structureStatus, 'no_qualified_fit');
  assert.equal(state.top.status, 'none');
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.conclusion.status, 'bottom_probe');
});

test('positive structure without a current interval is not described as an active cluster', () => {
  const input = setup(); input.data.raw.top.indicators['6-12m'].signal_status = 'signal';
  const state = Decision.build(input);
  assert.equal(state.top.status, 'structure');
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.conclusion.status, 'structure_watch');
  assert.match(state.top.label, /未形成顶部聚类/);
  assert.match(state.top.detail, /没有顶部聚类/);
});

test('cooling stays descriptive when the score is below 60', () => {
  const input = setup(); score(input, 0);
  input.data.raw.cooling_state = { dashboard: { verdict_light: 'red', dimensions: [{ id: 'omori', light: 'red' }] } };
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 0);
  assert.equal(state.bottom.status, 'neutral');
  assert.equal(state.cooling.status, 'blocked');
  assert.equal(state.conclusion.status, 'neutral');
  // 先讲顶部：标题是顶部状态，底分放在说明里
  assert.equal(state.conclusion.title, state.top.label);
  assert.match(state.conclusion.detail, /^顶部：.+ 底部：底分低于 60 分/);
});

test('scores 59.9 and 60 use the unrounded bottom tiers', () => {
  for (const [n, bottomStatus, conclusionStatus] of [
    [0, 'neutral', 'neutral'],
    [59.9, 'neutral', 'neutral'],
    [60, 'candidate', 'bottom_probe'],
  ]) {
    const input = setup(); score(input, n);
    const state = Decision.build(input);
    assert.equal(state.bottom.score, n);
    assert.equal(state.bottom.status, bottomStatus);
    assert.equal(state.conclusion.status, conclusionStatus);
  }
});

test('red cooling does not gate a score of 65', () => {
  const input = setup(); score(input, 65);
  input.data.raw.cooling_state = { dashboard: { verdict_light: 'red', dimensions: [{ id: 'omori', light: 'red' }] } };
  const state = Decision.build(input);
  assert.equal(state.cooling.status, 'blocked');
  assert.equal(state.conclusion.status, 'bottom_probe');
});

test('display values stay precise at the 60 point boundary', () => {
  for (const [intensity, expectedStatus, expectedConclusion] of [
    [0.599, 'neutral', 'neutral'], [0.6, 'candidate', 'bottom_probe'],
  ]) {
    const input = setup(); input.history.frames.at(-1).fco_neg_intensity = intensity;
    const state = Decision.build(input);
    assert.equal(state.bottom.score, intensity * 100);
    assert.equal(state.bottom.status, expectedStatus);
    assert.equal(state.conclusion.status, expectedConclusion);
  }
});

test('loading and failed score reads are distinguished from genuinely missing coverage', () => {
  const input = setup(); input.history = null; input.historyStatus = 'loading';
  let state = Decision.build(input);
  assert.equal(state.bottom.score, null);
  assert.equal(state.bottom.status, 'loading');
  assert.equal(state.bottom.label, '评分记录读取中');
  assert.match(state.conclusion.title, /读取中/);
  assert.doesNotMatch(state.conclusion.detail, /未覆盖/);
  input.historyStatus = 'error';
  state = Decision.build(input);
  assert.equal(state.bottom.status, 'error');
  assert.equal(state.bottom.label, '评分记录读取失败');
  assert.match(state.conclusion.next, /重试/);
  input.historyStatus = 'ready';
  assert.equal(Decision.build(input).bottom.status, 'missing');
});

test('score loading does not conceal a top interval or erase a valid score in the model record', () => {
  const input = setup(); input.history = null; input.historyStatus = 'loading'; active(input);
  const pending = Decision.build(input);
  assert.equal(pending.bottom.status, 'loading');
  assert.equal(pending.conclusion.status, 'top_watch');
  input.data.raw.bottom_score = 61.7;
  input.data.raw.bottom_factors = setup().history.frames.at(-1).bottom_factors;
  input.historyStatus = 'error';
  const retained = Decision.build(input);
  assert.equal(retained.bottom.score, 61.7);
  assert.equal(retained.bottom.status, 'candidate');
  assert.equal(retained.conclusion.status, 'top_watch');
  assert.equal(retained.provenance.historyStatus, 'error');
});

test('missing score and missing factors stay null while a genuine zero remains zero', () => {
  const input = setup(); input.history = null;
  let state = Decision.build(input);
  assert.equal(state.bottom.score, null);
  assert.equal(state.bottom.status, 'missing');
  assert.ok(state.bottom.components.every(c => c.value === null && c.weight === null));
  assert.equal(state.conclusion.status, 'incomplete');
  input.data.raw.fco_neg_intensity = 0;
  state = Decision.build(input);
  assert.equal(state.bottom.score, 0);
  assert.equal(state.bottom.components[0].value, null);
});

test('an absent valuation leaves the weights unspecified without changing score', () => {
  const input = setup(); score(input, 63, { valuation: null, erp_pct: null, pbn_pct: null });
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 63);
  assert.equal(state.bottom.schemeId, 'unspecified');
  assert.deepEqual(state.bottom.components.map(x => x.weight), [null, null]);
  assert.equal(state.bottom.components[0].value, null);
  assert.equal(state.bottom.delta, null, 'different weighting schemes cannot produce an apparent improvement');
});

test('historical replay reads the exact score, excludes later frames and hides full-history outcome statistics', () => {
  const input = setup(); input.context.asof = '2026-11-16';
  input.data.modelAsOf = input.data.raw.asof = '2026-11-16';
  // Later prices may be shown by replay, but must not alter the historical decision.
  input.data.marketAsOf = '2026-11-23';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 46);
  assert.equal(state.bottom.asof, '2026-11-16');
  assert.equal(state.bottom.stale, false);
  assert.equal(state.bottom.summary, null);
  assert.equal(state.conclusion.status, 'neutral');
  input.context.asof = input.data.modelAsOf = input.data.raw.asof = '2026-11-17';
  const missing = Decision.build(input);
  assert.equal(missing.bottom.score, null);
  assert.equal(missing.bottom.summary, null);
});

test('current view can show the latest eligible weekly score but cannot promote stale data into a current buy state', () => {
  const input = setup(); input.history.frames[1].asof = '2026-11-20';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 62.5);
  assert.equal(state.bottom.asof, '2026-11-20');
  assert.equal(state.bottom.stale, true);
  assert.equal(state.conclusion.status, 'stale_watch');
});

test('raw stale publication is respected when index assembly has omitted the stale flag and dates match', () => {
  const input = setup(); input.data.raw.stale = true;
  input.data.raw.stale_reason = 'update_failed_existing_result_retained';
  const state = Decision.build(input);
  assert.equal(state.provenance.stale, true);
  assert.equal(state.provenance.staleReason, 'update_failed_existing_result_retained');
  assert.equal(state.bottom.stale, true);
  assert.equal(state.conclusion.status, 'stale_watch');
  assert.match(state.conclusion.detail, /来源状态/);
});

test('explicit stale freshness is respected but not_established is not reclassified as stale', () => {
  for (const [owner, key] of [['raw', 'asof_freshness'], ['raw', 'freshness'], ['data', 'freshness']]) {
    const input = setup(), record = owner === 'raw' ? input.data.raw : input.data;
    record[key] = 'stale';
    assert.equal(Decision.build(input).conclusion.status, 'stale_watch');
    record[key] = 'not_established';
    assert.equal(Decision.build(input).provenance.stale, false);
    assert.equal(Decision.build(input).conclusion.status, 'bottom_probe');
  }
});

test('stale active top intervals stay visible with an update label rather than a new-alert presentation', () => {
  const input = setup(); active(input); input.data.raw.stale = true;
  const state = Decision.build(input);
  assert.equal(state.top.windows.length, 1);
  assert.equal(state.top.stale, true);
  assert.equal(state.top.tone, 'amber');
  assert.match(state.top.label, /已有.*待更新/);
  assert.equal(state.conclusion.status, 'top_watch');
  assert.equal(state.conclusion.tone, 'amber');
  assert.match(state.conclusion.title, /已有.*待更新/);
  assert.match(state.conclusion.detail, /不是新一期提醒/);
});

test('historical exact snapshots are unaffected by current freshness flags', () => {
  const input = setup(); active(input); input.context.asof = ASOF;
  input.data.stale = input.data.raw.stale = true;
  input.data.freshness = input.data.raw.asof_freshness = 'stale';
  input.data.marketAsOf = '2026-11-24';
  const state = Decision.build(input);
  assert.equal(state.provenance.stale, false);
  assert.equal(state.top.stale, false);
  assert.equal(state.bottom.stale, false);
  assert.equal(state.top.windows.length, 1);
  assert.equal(state.conclusion.tone, 'red');
  assert.doesNotMatch(state.conclusion.title, /待更新/);
  assert.equal(state.bottom.summary, null);
});

test('wrong asset or unidentified history cannot fill a score, but does not erase an independent valid raw score', () => {
  const input = setup(); input.history.symbol = 'sh000905';
  assert.equal(Decision.build(input).bottom.score, null);
  delete input.history.symbol;
  assert.equal(Decision.build(input).bottom.score, null);
  input.data.raw.bottom_score = 57;
  input.data.raw.bottom_factors = setup().history.frames[1].bottom_factors;
  assert.equal(Decision.build(input).bottom.score, 57);
  input.data.raw.symbol = 'sh000905';
  const invalid = Decision.build(input);
  assert.equal(invalid.bottom.score, null);
  assert.equal(invalid.top.status, 'unavailable');
  assert.equal(invalid.conclusion.status, 'unavailable');
});

test('same asset and date with incompatible model, fit, variant or scoring versions cannot combine records', () => {
  for (const field of ['model_version', 'fit_code_version', 'variant', 'score_version']) {
    const input = setup(); input.data.raw[field] = 'current'; input.history[field] = 'different';
    const state = Decision.build(input);
    assert.equal(state.bottom.score, null, field);
    assert.equal(state.bottom.summary, null, field);
    assert.equal(state.bottom.versionMismatch, true, field);
    assert.ok(state.bottom.versionMismatchFields.includes(field));
    assert.match(state.bottom.label, /版本不符/);
    assert.match(state.conclusion.title, /版本不符/);
  }
});

test('a frame-specific version is checked after selection and does not fall back to an older matching score', () => {
  const input = setup(); input.history.model_version = 'published-v1';
  input.history.frames[1].model_version = 'other-v2';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, null);
  assert.equal(state.bottom.summary, null);
  assert.equal(state.bottom.versionMismatch, true);
  input.history.frames[1].model_version = 'published-v1';
  input.history.model_version = 'catalog-v2';
  const matchingFrame = Decision.build(input);
  assert.equal(matchingFrame.bottom.score, 62.5, 'the selected frame can explicitly override a newer catalog version');
  assert.equal(matchingFrame.bottom.versionMismatch, false);
  assert.equal(matchingFrame.bottom.summary, null, 'catalog-wide outcomes still have a different version');
});

test('an independent raw score survives incompatible history while comparison and mixed-version statistics are suppressed', () => {
  const input = setup(); input.data.raw.bottom_score = 63;
  input.data.raw.bottom_factors = input.history.frames.at(-1).bottom_factors;
  input.history.model_version = 'different-v2';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 63);
  assert.equal(state.bottom.source, '已发布模型结果');
  assert.match(state.bottom.label, /版本不符/);
  assert.equal(state.bottom.summary, null);
  assert.equal(state.bottom.delta, null);
  assert.equal(state.conclusion.status, 'bottom_probe');
});

test('version compatibility accepts absent metadata and differing data hashes, but rejects nested variant conflicts', () => {
  const input = setup(); input.data.raw.data_version = 'current-download'; input.history.data_version = 'older-snapshot';
  input.data.raw.fit_code_version = 'fit-v1'; // History does not provide this optional field.
  assert.equal(Decision.build(input).bottom.score, 62.5);
  input.data.raw.stock_meta = { variant: 'variant-a' }; input.history.stock_meta = { variant: 'variant-b' };
  assert.equal(Decision.build(input).bottom.score, null);
});

test('same selected-frame version does not legitimize a summary or delta mixing other model versions', () => {
  const input = setup(); input.history.model_version = 'published-v1';
  input.history.frames[0].model_version = 'old-v0';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 62.5);
  assert.equal(state.bottom.delta, null);
  assert.equal(state.bottom.summary, null);
  assert.match(state.bottom.summarySuppressedReason, /版本/);
});

test('international assets without their own score do not inherit an A-share score', () => {
  const input = setup();
  input.data.symbol = input.data.raw.symbol = input.context.code = 'US_MRVL';
  input.data.assetType = input.context.assetType = 'stock';
  input.context.market = 'us'; input.data.raw.stock_meta = { evidence: 'research_candidate' };
  const state = Decision.build(input);
  assert.equal(state.symbol, 'US_MRVL');
  assert.equal(state.bottom.score, null);
  assert.equal(state.conclusion.status, 'incomplete');
});

test('failed scale evidence cannot be revived by caller bands or a positive signal', () => {
  const input = setup(); active(input);
  input.bands = input.data.raw.top.scale_clusters['6-12m'];
  input.data.raw.top.lppls_confidence.scale_evidence['6-12m'] = 'fail_i';
  const state = Decision.build(input);
  assert.equal(state.top.windows.length, 0);
  assert.notEqual(state.top.status, 'structure');
  assert.notEqual(state.conclusion.status, 'top_watch');
});

test('explicit empty cluster arrays do not fall back to an old aggregate window', () => {
  const input = setup();
  input.data.raw.top.indicators['6-12m'].signal_status = 'signal';
  input.data.raw.top.window = { start: ASOF, end: '2026-12-02', evidence: 'dev' };
  const state = Decision.build(input);
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.top.status, 'structure');
});

test('future history scores and later-generated statistics are excluded', () => {
  const input = setup();
  input.history.frames.push({ ...input.history.frames[1], asof: '2026-11-24', fco_neg_intensity: 0.99 });
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 62.5);
  assert.equal(state.bottom.summary, null);
});

test('missing 1.5-cycle publication never borrows box intervals', () => {
  const input = setup(); active(input); input.context.rule = 'cycles_1_5';
  const state = Decision.build(input);
  assert.equal(state.rule, 'cycles_1_5');
  assert.equal(state.top.status, 'unavailable');
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.conclusion.status, 'model_pending');
});

test('a valid other-scale window remains explicit when selected scale has no interval', () => {
  const input = setup(); active(input, '2026-11-24', '2026-12-04', '12-24m');
  const state = Decision.build(input);
  assert.equal(state.top.windows.length, 0);
  assert.equal(state.top.otherWindows.length, 1);
  assert.equal(state.top.status, 'other_scale');
  assert.equal(state.conclusion.status, 'top_watch');
  assert.match(state.top.detail, /12–24个月/);
});

test('historical model date mismatch is rejected instead of using current analysis', () => {
  const input = setup(); input.context.asof = '2026-11-16';
  const state = Decision.build(input);
  assert.equal(state.conclusion.status, 'unavailable');
  assert.equal(state.bottom.score, null);
  assert.equal(state.top.windows.length, 0);
});

test('building the display state does not mutate published inputs or recalculate a supplied score', () => {
  const input = setup(); input.data.raw.bottom_score = 1;
  const before = JSON.stringify(input);
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 1, 'an explicit 0–100 score of one is not normalized to 100');
  assert.equal(JSON.stringify(input), before);
});

test('a history that declares its own score version stays usable when only the LPPLS model version differs', () => {
  const input = setup(); input.history.model_version = 'published-v0';
  assert.equal(Decision.build(input).bottom.score, null);
  input.history.score_version = 'bottom_v2';
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 62.5);
  assert.equal(state.bottom.versionMismatch, false);
  input.data.raw.score_version = 'bottom_v1';
  assert.equal(Decision.build(input).bottom.score, null);
});

test('replaying a past cutoff does not cite test-segment results published later', () => {
  const live = Decision.build(setup());
  assert.equal(live.conclusion.status, 'bottom_probe');
  assert.match(live.conclusion.detail, /2022–2025/);
  const input = setup(); input.context.asof = input.data.raw.asof;
  const replay = Decision.build(input);
  assert.equal(replay.conclusion.status, 'bottom_probe');
  assert.doesNotMatch(replay.conclusion.detail, /2022|测试段/);
});

test('a stock without a published bottom score says stocks are not scored instead of showing an empty score', () => {
  const input = setup(); input.context = Object.assign({}, input.context, { assetType: 'stock', market: 'cn' });
  input.history = null; delete input.data.raw.bottom_factors; delete input.data.raw.bottom_score;
  const state = Decision.build(input);
  if (state.bottom.score == null && state.bottom.status === 'missing') {
    assert.equal(state.bottom.notScored, true);
    assert.equal(state.bottom.label, '个股无底分');
  } else assert.fail('fixture still carries a bottom score: ' + JSON.stringify([state.bottom.score, state.bottom.status]));
});

test('a zero score says why: valuation below the registered gate', () => {
  const input = setup(); score(input, 0, { valuation: 0.22, clearing: 1 });
  const state = Decision.build(input);
  assert.equal(state.bottom.score, 0);
  assert.equal(state.bottom.gate.id, 'valuation_gate');
  assert.equal(state.bottom.label, '估值未达门槛');
  assert.match(state.bottom.gate.detail, /估值项 0\.22（门槛 0\.30） · 回撤项 1\.00/);
  assert.match(state.conclusion.detail, /底部：估值还不够便宜，底分记 0。$/);
  assert.doesNotMatch(state.conclusion.detail, /估值项|门槛|回撤项/);
});

test('a zero score says why: index is not in a pullback, so it is not scored', () => {
  const input = setup();
  const frame = input.history.frames.at(-1);
  delete frame.bottom_factors;
  Object.assign(frame, { fco_neg_intensity: 0, phase: 'top', dd_52w: -0.092 });
  const state = Decision.build(input);
  assert.equal(state.bottom.gate.id, 'not_in_pullback');
  assert.equal(state.bottom.label, '未回落，不评分');
  assert.match(state.bottom.gate.detail, /距 52 周高点 -9\.2%/);
});

test('scores above the gate and non-zero scores keep the plain number', () => {
  const input = setup(); score(input, 47);
  assert.equal(Decision.build(input).bottom.gate, null);
  const zero = setup(); score(zero, 0, { valuation: 0.4, clearing: 0 });
  assert.equal(Decision.build(zero).bottom.gate, null);
});

test('a valuation published as 0.30 after rounding still reports the gate without a misleading number', () => {
  const input = setup(); score(input, 0, { valuation: 0.3, clearing: 0.5 });
  const gate = Decision.build(input).bottom.gate;
  assert.equal(gate.id, 'valuation_gate');
  assert.match(gate.detail, /^估值项略低于门槛 0\.30 · 回撤项 0\.50/);
});

test('phase=top is a top interval only when the frame carries a 6-12m window, whatever dd_52w rounds to', () => {
  const shallow = setup(), f1 = shallow.history.frames.at(-1);
  delete f1.bottom_factors;
  Object.assign(f1, { fco_neg_intensity: 0, phase: 'top', dd_52w: -0.12 });
  assert.equal(Decision.build(shallow).bottom.gate.id, 'not_in_pullback');
  const topped = setup(), f2 = topped.history.frames.at(-1);
  delete f2.bottom_factors;
  Object.assign(f2, { fco_neg_intensity: 0, phase: 'top', dd_52w: -0.05, w: { '6-12m': ['2026-12-01', '2027-02-01'] } });
  assert.equal(Decision.build(topped).bottom.gate.id, 'top_interval');
});

function stockInput(marketDates) {
  const input = setup();
  input.data.symbol = input.data.raw.symbol = input.context.code = 'sz002025';
  input.context.stockCode = '002025';
  input.data.assetType = input.context.assetType = 'stock'; input.context.market = 'cn';
  delete input.data.raw.bottom_score; input.history = null;
  const asof = input.data.modelAsOf || input.data.raw.asof;
  input.data.bars = [{ date: asof, close: 60 }].concat(marketDates.map((date) => ({ date, close: 62 })));
  input.data.marketAsOf = input.data.bars[input.data.bars.length - 1].date;
  input.data.raw.cooling_state = { phase: 'cooling_after_top', drawdown_from_peak: -0.3128, elapsed_days_since_peak: 101,
    dashboard: { verdict_light: 'red', dimensions: [{ id: 'omori', light: 'red', value_text: '大阴线 3 次 · 波动比 1.60×' }] } };
  return { input, asof };
}
function nextDays(asof, n) {
  const out = []; const d = new Date(asof + 'T00:00:00Z');
  for (let i = 0; i < n; i++) { d.setUTCDate(d.getUTCDate() + 1); out.push(d.toISOString().slice(0, 10)); }
  return out;
}

test('stock: quotes one trading day ahead of the model keep the conclusion and state both dates', () => {
  const { input, asof } = stockInput([]);
  const days = nextDays(asof, 1); input.data.bars.push({ date: days[0], close: 62 }); input.data.marketAsOf = days[0];
  const state = Decision.build(input);
  assert.equal(state.provenance.stale, false);
  assert.notEqual(state.conclusion.status, 'stale_watch');
  assert.deepEqual(state.provenance.lag, { modelAsOf: asof, marketAsOf: days[0], days: 1, tolerated: true });
  assert.deepEqual(state.lines.map((l) => l.id), ['top', 'position', 'bottom']);
  assert.match(state.lines[0].text, new RegExp('模型截至 ' + asof + '，行情截至 ' + days[0] + '，差 1 个交易日'));
  assert.match(state.lines[1].text, /离近一年最高收盘 −31\.3%，高点在 101 个交易日前；止跌检查未通过（大阴线 3 次 · 波动比 1\.60×）/);
  assert.match(state.lines[2].text, /个股不评分/);
  assert.match(state.cooling.detail, /大阴线 3 次/);
});

test('stock: three or more trading days behind is still marked as waiting for update', () => {
  const { input, asof } = stockInput([]);
  nextDays(asof, 3).forEach((date) => input.data.bars.push({ date, close: 62 }));
  input.data.marketAsOf = input.data.bars[input.data.bars.length - 1].date;
  const state = Decision.build(input);
  assert.equal(state.provenance.stale, true);
  assert.equal(state.provenance.lag.days, 3);
  assert.match(state.lines[0].text, /结果待更新/);
});

test('stock: an explicit stale flag is not relaxed by the short-lag rule; indices keep the old rule', () => {
  const { input, asof } = stockInput([]);
  const day = nextDays(asof, 1)[0]; input.data.bars.push({ date: day, close: 62 }); input.data.marketAsOf = day;
  input.data.stale = true;
  assert.equal(Decision.build(input).provenance.stale, true);
  const index = setup();
  const d = nextDays(index.data.modelAsOf || index.data.raw.asof, 1)[0];
  index.data.bars = [{ date: d, close: 1 }]; index.data.marketAsOf = d;
  const state = Decision.build(index);
  assert.equal(state.provenance.stale, true);
  assert.equal(state.lines, null);
});

test('stock: a scale that was not computed is not reported as "computed, none"', () => {
  const { input } = stockInput([]);
  input.context.scale = '1-3m';
  input.data.raw.top.indicators = Object.assign({}, input.data.raw.top.indicators, { '1-3m': { signal_status: 'not_computed' } });
  const state = Decision.build(input);
  assert.match(state.lines[0].text, /这次没有计算，不能判断/);
  assert.doesNotMatch(state.lines[0].text, /算过/);
});

test('stock: stance lists each scale as window / computed-none / not computed and carries no trade wording', () => {
  const { input } = stockInput([]);
  input.data.raw.cooling_state.dashboard.dimensions.push(
    { id: 'turnover', name: '成交地量', light: 'green', value_text: '5/20日量比 1.06×' },
    { id: 'nt_etf', name: '宽基ETF', light: 'gray', value_text: '5/20日量比 0.94× · 年内分位 56%' },
    { id: 'erp', name: '股债性价比', light: 'gray', value_text: '当日快照未同步' });
  input.data.raw.cooling_state.dashboard.dimensions[0].name = '冲击与止跌检查';
  input.data.raw.top.indicators = Object.assign({}, input.data.raw.top.indicators,
    { '1-3m': { signal_status: 'not_computed' }, '12-24m': { signal_status: 'no_qualified_fit' } });
  const state = Decision.build(input);
  const byScale = Object.fromEntries(state.top.scales.map((s) => [s.scale, s.status]));
  assert.equal(byScale['1-3m'], 'not_computed');
  assert.equal(byScale['12-24m'], 'none');
  const flat = state.stance.flat.map((i) => i.text).join(' '), holding = state.stance.holding.map((i) => i.text).join(' ');
  assert.match(flat, /没有计算的：[^。]*1–3个月/);
  assert.match(flat, /算过没有的：[^。]*12–24个月/);
  assert.match(flat, /看下跌有没有停：[^\n]*\n冲击与止跌检查：未通过（大阴线 3 次 · 波动比 1\.60×）。要通过：近 15 日大阴线少于 2 次[^\n]*\n成交地量：通过（5\/20日量比 1\.06×）\n宽基ETF：未触发（5\/20日量比 0\.94× · 年内分位 56%）\n没有数据的项：股债性价比 /);
  assert.match(holding, /离近一年最高收盘 −31\.3%，高点在 101 个交易日前/);
  assert.doesNotMatch(flat + holding, /买入|卖出|止损|止盈|加仓|减仓/);
  assert.equal(state.stance.flat[2].link, 'price-position');
});

test('index: stance lists top windows, the published bottom score and cooling checks, with no price row or trade wording', () => {
  const state = Decision.build(setup());
  assert.deepEqual(state.stance.flat.map((i) => i.label), ['顶部区间', '底分', '止跌检查']);
  assert.deepEqual(state.stance.holding.map((i) => i.label), ['顶部区间', '位置']);
  const text = state.stance.flat.concat(state.stance.holding).map((i) => i.text).join(' ');
  assert.doesNotMatch(text, /买入|卖出|止损|止盈|加仓|减仓/);
  assert.equal(state.stance.flat.concat(state.stance.holding).some((i) => i.link), false);
  assert.equal(state.lines, null);
});

test('unavailable stock models have no stance block', () => {
  const { input } = stockInput([]);
  input.data.modelStatus = 'pending';
  assert.equal(Decision.build(input).stance, null);
});

test('sealed replay frames: a scale with a confidence value was computed even without a window', () => {
  const { input } = stockInput([]);
  input.data.raw.top = { scale_windows: [], lppls_confidence: input.data.raw.top.lppls_confidence, computed_scales: ['6-12m', '12-24m'] };
  const state = Decision.build(input);
  const byScale = Object.fromEntries(state.top.scales.map((s) => [s.scale, s.status]));
  assert.equal(byScale['6-12m'], 'none');
  assert.equal(byScale['12-24m'], 'none');
  assert.equal(byScale['1-3m'], 'not_computed');
  assert.doesNotMatch(state.lines[0].text, /没有计算/);
});

test('index: a gated score shows its reason instead of 0, and unevaluated scales are not reported as clear', () => {
  const gated = setup();
  score(gated, 0, { valuation: 0.1 });
  const row = Decision.build(gated).stance.flat[1].text;
  assert.match(row, /估值未达门槛/);
  assert.doesNotMatch(row, /0 分/);

  const partial = setup();
  partial.data.top.computed_scales = ['6-12m'];
  partial.data.raw.top = partial.data.top;
  const top = Decision.build(partial).stance.flat[0].text;
  assert.match(top, /^算过的各档都没有顶部区间。.*没有计算的/);
});

test('index: a score older than the data date says so', () => {
  const input = setup();
  input.history.frames.pop();
  assert.match(Decision.build(input).stance.flat[1].text, /2026-11-16.*早于当前数据日期/);
});

test('a scale with passing windows but no cluster is a candidate, kept apart from no-fit and not-computed', () => {
  const input = setup();
  const ind = input.data.raw.top.indicators;
  ind['1-3m'] = { signal_status: 'signal', rule: 'box', n_windows: 7, n_qualified_box: 1, n_qualified_standard: 0, display_only: false };
  ind['3-6m'] = { signal_status: 'no_qualified_fit', rule: 'box', n_windows: 13, n_qualified_box: 0 };
  ind['2-4w'] = { signal_status: 'signal', rule: 'box', n_windows: 6, n_qualified_box: 2, display_only: true };
  const top = Decision.build(input).top;
  assert.equal(top.status, 'none');
  assert.equal(top.label, '本尺度暂无提醒，其他尺度有候选窗口');
  assert.match(top.detail, /1–3个月尺度 7 个窗口中 1 个通过规则，数量不足以聚成时间区间：只是候选窗口，不是日期共识，也不是提醒/);
  assert.deepEqual(top.candidates.map((s) => s.scale), ['1-3m']);
  const by = Object.fromEntries(top.scales.map((s) => [s.scale, s]));
  assert.deepEqual(by['1-3m'].candidate, { qualified: 1, windows: 7, rule: 'box' });
  assert.equal(by['1-3m'].status, 'none');
  assert.equal(by['3-6m'].status, 'none');
  assert.equal(by['3-6m'].candidate, undefined);
  assert.equal(by['2-4w'].candidate, undefined);
  assert.equal(by['2-6y'].status, 'not_computed');
  assert.deepEqual(top.windows, []);
});

test('without candidates the no-fit wording is unchanged, and a clustered scale is never a candidate', () => {
  const plain = Decision.build(setup()).top;
  assert.equal(plain.label, '本尺度未形成顶部区间');
  assert.deepEqual(plain.candidates, []);
  const input = setup();
  active(input, '2026-12-01', '2026-12-20', '12-24m');
  Object.assign(input.data.raw.top.indicators['12-24m'], { rule: 'box', n_windows: 50, n_qualified_box: 9 });
  const top = Decision.build(input).top;
  assert.equal(top.status, 'other_scale');
  assert.deepEqual(top.candidates, []);
});

test('candidate rules: selected scale keeps its candidate, no_cluster counts, a hidden published cluster does not', () => {
  const cand = { signal_status: 'signal', rule: 'box', n_windows: 7, n_qualified_box: 1, display_only: false };
  const own = setup();
  own.data.raw.top.indicators['1-3m'] = { ...cand };
  own.data.raw.top.lppls_confidence.scale_evidence['1-3m'] = 'failed';  // 数值证据的尺度走原有的 structure 文案
  own.context.scale = '1-3m';
  const mine = Decision.build(own).top;
  assert.equal(mine.status, 'none');
  assert.equal(mine.label, '本尺度有候选窗口，未形成顶部区间');
  assert.match(mine.detail, /1–3个月尺度 7 个窗口中 1 个通过规则/);
  assert.deepEqual(mine.candidates, []);

  const intl = setup();
  intl.data.raw.top.indicators['1-3m'] = { ...cand, signal_status: 'no_cluster' };
  assert.deepEqual(Decision.build(intl).top.candidates.map((s) => s.scale), ['1-3m']);

  const hidden = setup();
  hidden.data.raw.top.indicators['1-3m'] = { ...cand, n_qualified_box: 5 };
  hidden.data.raw.top.scale_clusters['1-3m'] = [{ q20_date: '2026-12-01', q80_date: '2026-12-20', share: 0.7, n: 5 }];
  hidden.data.raw.top.lppls_confidence.scale_evidence['1-3m'] = 'failed';  // 证据规则不让显示日期
  const top = Decision.build(hidden).top;
  assert.deepEqual(top.candidates, []);
  assert.equal(top.label, '本尺度未形成顶部区间');
});
