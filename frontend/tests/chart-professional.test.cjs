'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Core = require('../app/chart-page-core.js');
const Reader = require('../app/chart-readonly-data.js');
const Share = require('../app/chart-research-card.js');
const Chart = require('../app/lppl-chart.js');
const fs = require('node:fs');
const path = require('node:path');
const Workspace = require('../app/research-workspace-core.js');
const indices = [{ sym: 'sh000001', code: '000001', name: '上证指数' }];
const context = Core.parseContext('?code=sh000001&asof=2026-06-26', indices);
const raw = { symbol: 'sh000001', asof: '2026-06-26', name: '上证指数',
  price_history: { dates: ['2026-06-25', '2026-06-26', '2026-06-29'], close: [10, 11, 12] }, top: {} };

test('unverified stock archives cannot become chart signals on a rule change or export', () => {
  const Decision = require('../app/decision-state.js');
  const asof = '2026-12-15', symbol = 'KR_SKHYNIX';
  const band = { scale:'6-12m', q20_date:'2026-12-17', q80_date:'2026-12-21', n:12 };
  const top = { scale_windows:[band], signal_status:'active' };
  const input = { symbol, assetType:'stock', market:'kr', modelStatus:'ok', modelAsOf:asof, marketAsOf:asof,
    modelAdjustment:'供应商原始价格口径，未另行复权', bars:[{date:asof, close:100}], top,
    raw:{symbol,asof,top,research:{cycles_1_5:top}}, predictionId:'old-fit', modelVersion:'old' };
  for (const rule of ['box','cycles_1_5']) {
    const ctx = { code:symbol,assetType:'stock',market:'kr',scale:'6-12m',rule };
    const held = Core.withRule(Core.checkStockFit(input), rule);
    assert.equal(held.modelStatus, 'unverified');
    assert.equal(held.ruleAvailable, false);
    assert.deepEqual(held.top, {});
    assert.equal(held.bars, input.bars);
    assert.match(Core.fitBasisLabel(held), /复权未核实/);
    const view = Decision.build({ data:held, context:ctx,
      history:{symbol, frames:[{asof, fco_neg_intensity:0.99, bottom_factors:{valuation:1,clearing:1}}]} });
    assert.equal(view.conclusion.status, 'unverified');
    assert.deepEqual(view.lines.map(line => line.id), ['basis']);
    assert.deepEqual(view.top.windows, []);
    assert.equal(view.bottom.score, null);
    const saved = Share.record(held, ctx, {code:'dev',show:true}, [band], Core.bandEvidencePolicy);
    assert.deepEqual(saved.intervals, []);
    assert.match(saved.mode, /复权待核实/);
    assert.doesNotMatch(Share.svg(saved), /old-fit|2026-12-21|当前研究结果/);
  }
  assert.equal(input.top.scale_windows.length, 1);
  for (const value of ['none','raw','',null]) assert.equal(Core.checkStockFit({...input,modelAdjustment:value}).modelStatus, 'unverified');
  for (const value of ['hfq','qfq','provider_adjclose_ratio_OHLC','multiplicative back-adjusted (splits + cash dividends)'])
    assert.equal(Core.checkStockFit({...input,modelAdjustment:value}).modelStatus, 'ok');
  assert.equal(Core.checkStockFit({...input,assetType:'index'}).modelStatus, 'ok');
});

test('the LPPLS input is never inferred from the quote, including archived and missing models', () => {
  const stock = { assetType:'stock', market:'cn', modelStatus:'ok', adjustment:'none' };
  const basis = (modelAdjustment, patch) => Core.fitBasisLabel({ ...stock, modelAdjustment, ...patch });
  assert.equal(basis('hfq'), '后复权');
  assert.equal(basis('qfq'), '前复权');
  assert.equal(basis(''), '复权口径未知');
  assert.equal(basis(null, { adjustment:'hfq' }), '复权口径未知');
  assert.equal(basis('hfq', { modelStatus:'missing' }), '暂无结果');
  assert.equal(basis('hfq', { modelStatus:'loading' }), '读取中');
  assert.equal(basis('hfq', { modelStatus:'error' }), '读取失败');
  assert.equal(basis('none', { assetType:'index' }), '指数点位');
  assert.match(basis('none'), /未复权.*核查/);
  assert.match(basis('供应商原始价格口径，未另行复权'), /复权未核实.*核查/);
  assert.match(basis('multiplicative back-adjusted (splits + cash dividends)'), /拆股及现金分红/);
  assert.match(basis('provider_adjclose_ratio_OHLC'), /收盘价比例复权/);
  assert.equal(Reader.stockAdjustment({ data_version:'untrusted_hfq_00000000' }), '');
  assert.equal(Reader.stockAdjustment({ data_version:'vintage_20261215_tencent_sina_hfq_23826c9b', price_history:{adjustment:'none'} }), 'none');
});

test('invalid dates are rejected, and explicit stock kind disambiguates 000001', () => {
  for (const date of ['2026-02-29', 'yesterday', '2026-13-01']) {
    const value = Core.parseContext('?code=sh000001&asof=' + date, indices);
    assert.equal(value.valid, false); assert.match(value.invalidReason, /未改看最新/);
  }
  assert.equal(Core.parseContext('?code=000001&kind=stock', indices).assetType, 'stock');
  assert.equal(Core.safeFrom('research-workspace', 'index', 'sh000001'), 'research-workspace.html');
  const from = 'research-workspace.html?asof=2026-06-26&focus=interval%3A1';
  assert.equal(Core.safeFrom(from, 'index', 'sh000001'), from);
});
test('history reads an exact archived result, trims later bars and never starts a job', async () => {
  const calls = [];
  const adapter = { replay: { result: async (code, asof) => { calls.push([code, asof]); return { status: 'ready', result: raw }; },
    request: () => { throw new Error('POST forbidden'); } }, load: () => { throw new Error('latest forbidden'); } };
  const result = await Reader.historical(adapter, context);
  assert.deepEqual(result.bars.map(x => x.date), ['2026-06-25', '2026-06-26']);
  assert.deepEqual(calls, [['sh000001', '2026-06-26']]);
  assert.equal(result.bars[0].open, null);
  assert.equal(Chart.priceMode(result.bars), 'close');
  assert.deepEqual(Chart.toCandles(result.bars), []);
});
test('intraday candles retain OHLC, volume and Worker OBV on Shanghai timestamps', () => {
  const bars = Chart.toIntradayCandles([
    { t: '2026-11-18 10:00:00', o: 100, h: 102, l: 99, c: 101, v: 20, obv: 30 },
    { t: '2026-11-18 09:30:00', o: 99, h: 101, l: 98, c: 100, v: 10, obv: 10 },
    { t: '2026-11-18 10:30:00', o: 101, h: 100, l: 99, c: 100, v: 5, obv: 25 },
    { t: 'invalid', o: 100, h: 102, l: 99, c: 101, v: 20, obv: 30 },
  ]);
  assert.equal(bars.length, 2);
  assert.deepEqual(bars.map(bar => bar.label), ['2026-11-18 09:30:00', '2026-11-18 10:00:00']);
  assert.equal(new Date(bars[0].time * 1000).toISOString(), '2026-11-18T01:30:00.000Z');
  assert.equal(bars[0].obv, 10);
});
test('wrong cutoff or symbol cannot pass as an archived match', () => {
  assert.throws(() => Reader.exactResult({ ...raw, asof: '2026-06-25' }, context), /精确封存/);
  assert.throws(() => Reader.exactResult({ ...raw, symbol: 'sh000300' }, context), /身份不匹配/);
});
test('missing historical date never loads latest or posts, even when nearby frames exist', async () => {
  const adapter = { replay: { result: async () => ({ status: 'missing' }), request: () => assert.fail('POST') },
    history: async () => ({ symbol: 'sh000001', frames: [{ asof: '2026-06-25' }] }),
    load: () => assert.fail('latest model must not substitute') };
  await assert.rejects(Reader.historical(adapter, context), /只读访问未发起计算/);
});
test('exact history fallback uses only the stored frame and flags revised market history', async () => {
  const frame = { asof: '2026-06-26', w: { '6-12m': ['2026-07-01', '2026-07-10'] }, clusters: {} };
  const adapter = { replay: { result: async () => ({ status: 'missing' }) },
    history: async () => ({ symbol: 'sh000001', frames: [frame], evidence: 'test' }),
    load: async (...args) => { assert.deepEqual(args, ['sh000001']); return { name: '上证指数', bars: [{ date: '2026-06-26', close: 10 }, { date: '2026-06-29', close: 12 }], top: { forbidden: true } }; } };
  const result = await Reader.historical(adapter, context);
  assert.equal(result.historyFallback, true); assert.equal(result.top.forbidden, undefined);
  assert.equal(result.bars.length, 1); assert.equal(result.raw.first_visible_at, null);
});
test('packed stock history retains stock evidence required to show archived windows', async () => {
  const stockContext = Core.parseContext('?code=600519&kind=stock&asof=2026-06-26', indices);
  const history = { symbol: 'sh600519', stock_meta: { evidence: 'research_candidate' },
    frames: [{ asof: '2026-06-26', w: { '6-12m': ['2026-07-01', '2026-07-10'] },
      scale_evidence: { '6-12m': 'research_candidate' }, evidence: 'research_candidate' }] };
  const adapter = { stock: {
    history: async () => history,
    market: async () => ({ name: '贵州茅台', price: [{ date: '2026-06-26', close: 10 }] }),
  } };
  const result = await Reader.historical(adapter, stockContext);
  const data = Core.assembleStockData('600519', result.raw, result.market);
  assert.equal(Core.evidenceFor(data, '6-12m'), 'research_candidate');
});
test('historical events require a known publication date and retain future scheduled events known then', () => {
  const payload = { lift: [
    { code: '600519', free_date: '2026-07-15', published_at: '2026-06-25' },
    { code: '600519', free_date: '2026-06-15' },
    { code: '600519', free_date: '2026-07-15', published_at: '2026-06-27' }
  ] };
  const result = Reader.eventsFor(payload, '600519', '2026-06-26');
  assert.equal(result.rows.length, 1); assert.equal(result.excluded, 2);
  assert.equal(result.rows[0].date, '2026-07-15');
});
test('unknown, rule and failure evidence is fail-closed; descriptive needs positive n', () => {
  for (const code of ['none', 'rule', 'fail_future', 'dev_only', 'madeup', undefined]) {
    assert.equal(Core.bandEvidencePolicy(code, { n: 100 }).draw, false);
  }
  for (const n of [null, 0, -1, NaN]) assert.equal(Core.bandEvidencePolicy('descriptive', { n }).draw, false);
  assert.equal(Core.bandEvidencePolicy('descriptive', { n: 3 }).draw, true);
});
test('metadata reports unknown units and model adjustment instead of inferring from note', () => {
  const data = Core.assembleStockData('600519', { symbol: 'sh600519', price_history: { note: 'daily' } },
    { price: [{ date: '2026-06-26', close: 10 }] });
  assert.equal(data.modelAdjustment, ''); assert.equal(data.volumeUnit, '');
  assert.equal(data.quoteUnit, 'CNY · 元'); assert.equal(data.tradingStatus, '');
});
test('a mismatched model cannot relabel market bars and a mismatched quote is rejected', () => {
  const market = { symbol: 'sh600519', price: [{ date: '2026-06-26', close: 10 }] };
  const data = Core.assembleStockData('600519', { symbol: 'sh600520', top: { forbidden: true } }, market);
  assert.equal(data.symbol, 'sh600519'); assert.equal(data.modelStatus, 'error');
  assert.deepEqual(data.top, {});
  assert.throws(() => Core.assembleStockData('600520', null, market), /行情资产身份/);
});
test('anonymous card allowlist excludes private data, escapes SVG and hides forbidden intervals', () => {
  const data = { symbol: 'sh600519', name: '<script>bad</script>', assetType: 'stock', source: 'source',
    note: 'PRIVATE_NOTE', positions: 'PRIVATE_POSITION', account: 'PRIVATE_ACCOUNT' };
  const bands = [{ q20_date: '2026-07-01', q80_date: '2026-07-10', n: 3 }];
  const item = Share.record(data, { scale: '6-12m', from: 'PRIVATE_URL' }, { code: 'none', show: false }, bands, Core.bandEvidencePolicy);
  assert.equal(item.intervals.length, 0);
  assert.doesNotMatch(JSON.stringify(item), /PRIVATE_/);
  assert.doesNotMatch(Share.svg(item), /<script>/);
  assert.match(Share.svg(item), /&lt;script&gt;/);
  const descriptive = Share.record(data, { scale: '6-12m', asof: '2026-06-26' },
    { code: 'descriptive', show: true }, bands, Core.bandEvidencePolicy);
  assert.equal(descriptive.intervals[0].n, 3); assert.match(descriptive.note, /历史分位/);
  assert.match(descriptive.mode, /不等同于提前发布/);
});
test('share never substitutes a model run, a price cutoff or an export time for first visibility', () => {
  const source = { modelStatus:'ok', modelAsOf:'2026-11-12', marketAsOf:'2026-11-13', generatedAt:'2026-11-13T01:00:00Z' };
  const make = data => Share.record(data, { scale:'6-12m' }, { code:'dev', show:true, label:'研究' },
    [{ q20_date:'2026-11-16', q80_date:'2026-11-24', n:5 }], Core.bandEvidencePolicy);
  for (const firstVisibleAt of [null, '', '  ', undefined]) {
    const record = make({ ...source, firstVisibleAt });
    assert.equal(record.firstVisibleAt, '');
    assert.ok(Share.lines(record).includes('首次可见时间 未知'));
    assert.match(Share.svg(record), /首次可见时间 未知/);
  }
  const known = { ...source, firstVisibleAt:'2026-11-14T02:00:00Z', predictionId:'forecast-001', modelVersion:'v202611' };
  assert.match(Share.svg(make(known)), /首次可见时间 2026-11-14T02:00:00Z/);
  for (const [modelStatus, label] of [['loading','模型读取中'],['missing','暂无模型结果'],['error','模型读取失败']]) {
    const record = make({ ...known, modelStatus });
    assert.equal(record.mode, label);
    assert.deepEqual(record.intervals, []);
    assert.equal(record.evidence, 'none');
    assert.equal(record.marketAsOf, '2026-11-13');
    assert.doesNotMatch(Share.svg(record), /当前研究结果|已发布研究结果|2026-11-14|forecast-001|v202611|模型截止|2026-11-16/);
  }
});
test('anonymous export keeps minute source and time distinct from the daily model and never guesses volume units', () => {
  const data = { marketAsOf:'2026-11-17', dataSource:'tencent_fqkline', adjustment:'none', volumeUnit:'vendor_native', assetType:'stock' };
  const minute = { period:'30', status:'ready', limits:{ last:'2026-11-18 15:00:00' }, source:'sina' };
  const fields = period => Share.marketFields(data, period, minute, Core);
  assert.deepEqual(fields('d'), { source:'腾讯行情', marketAsOf:'2026-11-17', adjustment:'未复权', volumeUnit:'来源原值，单位未标注' });
  assert.equal(fields('30').source, '新浪行情');
  assert.equal(fields('30').marketAsOf, minute.limits.last);
  assert.equal(fields('30').volumeUnit, '');
  assert.match(fields('30').quoteNote, /模型和区间按日线/);
  assert.equal(fields('60').marketAsOf, '未知');
  assert.equal(fields('60').source, '未读取');
  assert.equal(fields('d').source, '腾讯行情');
});
test('long source and ID fields are complete and wrap inside SVG and PNG content width', () => {
  const source = '来源甲'.repeat(150), id = 'prediction-'.repeat(80), version = '模型版本'.repeat(100);
  const item = Share.record({ dataSource: source, predictionId: id, modelVersion: version },
    { scale: '6-12m' }, { code: 'none', show: false }, [], Core.bandEvidencePolicy);
  const lines = Share.lines(item);
  assert.equal(item.source, source); assert.equal(item.predictionId, id); assert.equal(item.modelVersion, version);
  assert.ok(lines.every(line => Array.from(line).length <= 66));
  assert.ok(lines.join('').includes(source)); assert.ok(lines.join('').includes(id));
  assert.ok(lines.join('').includes(version));
  const svg = Share.svg(item);
  assert.ok(svg.includes('height="' + (130 + lines.length * 38) + '"'));
  assert.equal((svg.match(/<text /g) || []).length, lines.length + 1);
});
test('raw close-only history cannot become synthetic OHLC via a legacy adapter', () => {
  const result = { raw, asof: raw.asof, bars: [{ date: '2026-06-26', open: 11, high: 11, low: 11, close: 11 }] };
  const data = Core.assembleIndexData('sh000001', result);
  assert.equal(data.bars[0].open, null); assert.equal(Chart.priceMode(data.bars), 'close');
  assert.equal(Chart.toCloses(data.bars).length, 2);
});
test('stock charts keep valid candles when isolated OHLC rows are inconsistent', () => {
  const bars = [
    { date: '2026-06-25', open: 10, high: 12, low: 9, close: 11, volume: 100 },
    { date: '2026-06-26', open: 11, high: 12, low: 12, close: 11, volume: 110 },
    { date: '2026-06-29', open: 11, high: 13, low: 10, close: 12, volume: 120 },
  ];
  assert.equal(Chart.toCandles(bars).length, 2);
  assert.equal(Chart.priceMode(bars), 'close');
  assert.equal(Chart.priceMode(bars, true), 'candles');
});
test('independent module timeout rejects without cancelling other completed work', async () => {
  const market = Reader.timed(async () => 'market-ready', '行情', 100);
  const model = Reader.timed(() => new Promise(() => {}), '模型', 10);
  assert.equal(await market, 'market-ready');
  await assert.rejects(model, /模型读取超时/);
});
test('real stock candidate agrees with workspace evidence and remains a research candidate', () => {
  const published = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'stock_600519.json'), 'utf8'));
  const data = { assetType: 'stock', raw: published, top: published.top, modelStatus: 'ok' };
  assert.equal(Core.evidenceFor(data, '6-12m'), 'research_candidate');
  const summary = Workspace.summarize(Workspace.asset('stock', '600519'), published);
  assert.equal(summary.coverage.find(row => row.scale === '6-12m').evidence, Core.evidenceFor(data, '6-12m'));
  assert.equal(Core.bandEvidencePolicy(Core.evidenceFor(data, '6-12m'), { n: 3 }).draw, true);
});
function evidenceData(scoped, stock, own, status) {
  const raw = { stock_meta: { evidence: stock }, top: { evidence: 'test',
    lppls_confidence: { evidence: 'dev', scale_evidence: { '6-12m': scoped } },
    indicators: { '6-12m': { evidence: own, signal_status: status || 'signal' } } } };
  return { assetType: 'stock', raw, top: raw.top, modelStatus: 'ok' };
}
test('stock failure/unknown, failed scale, restrictive indicator and not_computed cannot be revived', () => {
  for (const gate of ['none', 'fail_i', 'dev_only', 'unknown']) {
    assert.equal(Core.NUMERIC_EVIDENCE.has(Core.evidenceFor(evidenceData('dev', gate), '6-12m')), false);
    assert.equal(Core.NUMERIC_EVIDENCE.has(Core.evidenceFor(evidenceData(gate, 'research_candidate'), '6-12m', 'test')), false);
    assert.equal(Core.NUMERIC_EVIDENCE.has(Core.evidenceFor(evidenceData('dev', 'research_candidate', gate), '6-12m')), false);
  }
  const missingStock = evidenceData('dev', null); delete missingStock.raw.stock_meta;
  assert.equal(Core.evidenceFor(missingStock, '6-12m'), 'none');
  assert.equal(Core.evidenceFor(evidenceData('dev', 'research_candidate', 'dev', 'not_computed'), '6-12m'), 'none');
  const missingScale = evidenceData('dev', 'research_candidate'); delete missingScale.top.lppls_confidence;
  assert.equal(Core.evidenceFor(missingScale, '6-12m', 'test'), 'none');
  assert.equal(Core.evidenceFor(evidenceData('dev', 'test', 'test'), '6-12m'), 'dev');
  assert.equal(Core.evidenceFor(evidenceData('test', 'dev', 'dev'), '6-12m'), 'test');
});
test('band failure restricts allowed scale across list/object chart payloads and anonymous exports', () => {
  const band = { scale: '6-12m', q20_date: '2026-07-01', q80_date: '2026-07-10', evidence: 'fail_i', n: 4 };
  assert.equal(Core.bandEvidencePolicy('dev', band).draw, false);
  const filtered = Core.filterDescriptiveBands({ scale_windows: [band], scale_clusters: { '6-12m': [band] }, clusters: [band] }, { '6-12m': 'dev' });
  assert.deepEqual(filtered, { scale_windows: [], scale_clusters: { '6-12m': [] }, clusters: [] });
  const card = Share.record({}, { scale: '6-12m' }, { code: 'dev', show: true }, [band], Core.bandEvidencePolicy, Core.bandEvidenceCode);
  assert.deepEqual(card.intervals, []);
});
test('descriptive at scale, stock or band keeps n gate and is never upgraded by candidate', () => {
  for (const [scale, stock, own] of [
    ['descriptive', 'research_candidate', 'dev'], ['dev', 'descriptive', 'research_candidate'],
    ['dev', 'research_candidate', 'descriptive'], ['research_candidate', 'dev', 'descriptive']
  ]) {
    const evidence = Core.evidenceFor(evidenceData(scale, stock), '6-12m', own);
    assert.equal(evidence, 'descriptive');
    for (const n of [undefined, null, 0, -1, 1.5]) assert.equal(Core.bandEvidencePolicy(evidence, { n }).draw, false);
    assert.equal(Core.bandEvidencePolicy(evidence, { n: 4 }).draw, true);
  }
  const band = { q20_date: '2026-07-01', q80_date: '2026-07-10', evidence: 'descriptive', n: 4 };
  const card = Share.record({}, { scale: '6-12m' }, { code: 'research_candidate', show: true }, [band], Core.bandEvidencePolicy, Core.bandEvidenceCode);
  assert.equal(card.intervals[0].evidence, 'descriptive');
  assert.match(card.intervals[0].note, /历史分位/);
  assert.match(card.note, /历史分位/);
  assert.equal(Core.bandEvidenceCode('research_candidate', { evidence: 'test' }), 'research_candidate');
});
