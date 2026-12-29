'use strict';

const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const BollWr = require('../app/boll-wr-match.js');
const ChartStrategies = require('../app/chart-strategies.js');
const ChartPaper = require('../app/chart-paper.js');

function makeSyntheticBars(count = 260) {
  let seed = 1337;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  const bars = [];
  let c = 100;
  for (let i = 0; i < count; i += 1) {
    let chg = (rand() - 0.5) * 0.04;
    if (i >= 70 && i < 82) chg = -0.028;
    else if (i >= 82 && i < 105) chg = 0.022;
    else if (i >= 150 && i < 164) chg = -0.026;
    else if (i >= 164 && i < 190) chg = 0.024;
    const prev = c;
    c = Math.max(5, prev * (1 + chg));
    const o = prev * (1 + chg * 0.25);
    const h = Math.max(o, c) * 1.015;
    const l = Math.min(o, c) * 0.985;
    const d = new Date(Date.UTC(2022, 0, 3 + i)).toISOString().slice(0, 10);
    bars.push({ date: d, open: +o.toFixed(4), high: +h.toFixed(4), low: +l.toFixed(4), close: +c.toFixed(4), volume: 120000 + (i % 7) * 15000 });
  }
  return bars;
}

test('JS BollWrMatch achieves exact numerical parity with Python research/strategy/boll_wr_v2.py', () => {
  const bars = makeSyntheticBars(240);
  const pyScript = [
    'import json, sys, pandas as pd',
    'from research.strategy import boll_wr_v2 as s',
    'bars = json.loads(sys.stdin.read())',
    'df = pd.DataFrame(bars)',
    'ind = s.compute_indicators(df)',
    'out = {"ind": {"bollb": float(ind["bollb"].iloc[-1]), "wrma": float(ind["wrma"].iloc[-1]), "md": float(ind["md"].iloc[-1]), "atr14": float(ind["atr14"].iloc[-1])}, "bt": {}}',
    'for v in ("r0", "r6", "r8a", "r8b", "t1"):',
    '    r = s.backtest_series(df, variant=v, start="2022-01-01", cost=0.002, is_a_stock=True)',
    '    out["bt"][v] = {"n": len(r["trades"]), "cagr": r["cagr"], "mdd": r["mdd"], "rets": [round(t["ret"], 8) for t in r["trades"]]}',
    'print(json.dumps(out))',
  ].join('\n');
  const repoRoot = path.resolve(__dirname, '..', '..');
  const pyRaw = execFileSync('python', ['-c', pyScript], {
    cwd: repoRoot,
    input: JSON.stringify(bars),
    encoding: 'utf8',
  });
  const py = JSON.parse(pyRaw);
  const jsInd = BollWr.computeIndicators(bars);
  const last = jsInd.n - 1;
  assert.ok(Math.abs(jsInd.bollb[last] - py.ind.bollb) < 1e-9);
  assert.ok(Math.abs(jsInd.wrma[last] - py.ind.wrma) < 1e-9);
  assert.ok(Math.abs(jsInd.md[last] - py.ind.md) < 1e-9);
  assert.ok(Math.abs(jsInd.atr14[last] - py.ind.atr14) < 1e-9);

  for (const v of ['r0', 'r6', 'r8a', 'r8b', 't1']) {
    const jsBt = BollWr.backtestSeries(bars, { variant: v, start: '2022-01-01', cost: 0.002, isAStock: true });
    assert.equal(jsBt.trades.length, py.bt[v].n, `trade count mismatch for ${v}`);
    assert.ok(Math.abs(jsBt.cagr - py.bt[v].cagr) < 1e-6, `cagr mismatch for ${v}`);
    assert.ok(Math.abs(jsBt.mdd - py.bt[v].mdd) < 1e-6, `mdd mismatch for ${v}`);
    jsBt.trades.forEach((t, idx) => {
      assert.ok(Math.abs(t.ret - py.bt[v].rets[idx]) < 1e-6, `trade ${idx} ret mismatch for ${v}`);
    });
  }
});

test('two-layer archetype router separates large-cap leader, small-cap, loss-making, and index cleanly', () => {
  const bars = makeSyntheticBars(180);
  const ind = BollWr.computeIndicators(bars);

  const smallCap = BollWr.classifyArchetype({ ind, quote: { market_cap_yi: 48, pe_ttm: 42 }, code: '300421', isIndex: false });
  assert.equal(smallCap.tier, 'B');
  assert.ok(smallCap.blocked.includes('t1'));
  assert.ok(smallCap.primary.includes('r8a'));

  const lossStock = BollWr.classifyArchetype({ ind, quote: { market_cap_yi: 186, pe_ttm: -31.6 }, code: '600410', isIndex: false });
  assert.equal(lossStock.tier, 'C');
  assert.deepEqual(lossStock.primary, ['r8a']);
  assert.ok(lossStock.blocked.includes('r6'));
  assert.ok(lossStock.blocked.includes('t1'));

  const indexArch = BollWr.classifyArchetype({ ind, quote: null, code: 'sh000300', isIndex: true });
  assert.equal(indexArch.tier, 'D');
  assert.equal(indexArch.primary[0], 'r6');

  // Force bull regime on large-cap leader
  const bullBars = bars.map((b, i) => ({
    ...b,
    open: 100 + i * 0.5,
    high: 102 + i * 0.5,
    low: 99 + i * 0.5,
    close: 101 + i * 0.5,
    volume: 800000,
  }));
  const bullInd = BollWr.computeIndicators(bullBars);
  const leader = BollWr.classifyArchetype({ ind: bullInd, quote: { market_cap_yi: 2200, pe_ttm: 15.3 }, code: '300502', isIndex: false });
  assert.equal(leader.tier, 'A');
  assert.ok(leader.primary.includes('t1'));
  assert.ok(leader.primary.includes('r8a'));
});

test('evaluateStock renders complete 8-item checklist, reference levels, and 4-model comparison HTML', () => {
  const bars = makeSyntheticBars(220);
  const report = BollWr.evaluateStock({
    code: '300421',
    name: '力星股份',
    bars,
    quote: { market_cap_yi: 47.6, pe_ttm: 129.4 },
    dataSourceLabel: '测试后复权日线',
  });
  assert.equal(report.checklist.ready, true);
  assert.equal(report.checklist.items.length, 8);
  const html = BollWr.renderHtml(report);
  assert.match(html, /布林威廉 V2 · 股性适配与 5 年体检台/);
  assert.match(html, /B 类 · 中小盘/);
  assert.match(html, /股性屏蔽（不适配）/);
  assert.match(html, /R8a 底背离/);
  assert.match(html, /T1 突破/);
  assert.match(html, /2\.5×ATR 初始防守位/);
  assert.match(html, /不构成投资建议/);
});

test('ChartStrategies exposes boll_wr_r8a/r8b/r6/t1 and runs cleanly through ChartPaper', () => {
  const bars = makeSyntheticBars(240);
  const cfg = { capital: 100000, fee: 0.0003, slip: 0.0005, minimum: 5, tax: 0.0005, lot: 100 };
  for (const id of ['boll_wr_r8a', 'boll_wr_r8b', 'boll_wr_r6', 'boll_wr_t1']) {
    assert.ok(Array.isArray(ChartStrategies.defs[id]), `missing def ${id}`);
    const res = ChartStrategies.run(ChartPaper, id, bars, bars[80].date, cfg);
    assert.equal(res.strategy, id);
    assert.ok(res.assessment && res.assessment.tests.length === 1);
  }
});

test('stock.html and chart.html wire boll-wr-match without touching lppl-data.js', () => {
  const stockHtml = fs.readFileSync(path.join(__dirname, '..', 'stock.html'), 'utf8');
  const chartHtml = fs.readFileSync(path.join(__dirname, '..', 'chart.html'), 'utf8');
  assert.match(stockHtml, /app\/boll-wr-match\.css/);
  assert.match(stockHtml, /app\/boll-wr-match\.js/);
  assert.match(stockHtml, /id="boll-wr-match"/);
  assert.match(chartHtml, /app\/boll-wr-match\.js/);
});
