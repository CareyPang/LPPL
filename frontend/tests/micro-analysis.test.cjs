const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Micro = require('../app/micro-analysis.js');

function day(i) { const d = new Date(Date.UTC(2026, 0, 1 + i)); return d.toISOString().slice(0, 10); }
function minuteBars(days, step) {
  const out = []; let c = 100;
  for (let d = 0; d < days; d++) for (let k = 0; k < 8; k++) {
    c *= 1 + step(d, k);
    out.push({ t: day(d) + ' ' + String(10 + k).padStart(2, '0') + ':00:00', c, v: 1000 });
  }
  return out;
}

test('phi matches the standard normal distribution', () => {
  assert.ok(Math.abs(Micro.phi(0) - 0.5) < 1e-6);
  assert.ok(Math.abs(Micro.phi(1.96) - 0.975) < 1e-4);
  assert.ok(Math.abs(Micro.phi(-1) - 0.158655) < 1e-4);
});

test('daily OBV adds volume on up closes and subtracts on down closes', () => {
  const bars = [10, 11, 11, 10, 12].map((close, i) => ({ date: day(i), close, volume: 100 * (i + 1) }));
  const d = Micro.daily(bars);
  assert.deepEqual(d.series.map((r) => r.obv), [0, 200, 200, -200, 300]);
  assert.equal(d.volumeRatio, null);
  assert.equal(Micro.rows(d, null)[0].value, '日线不足 60 根');
});

test('intraday imbalance only uses earlier days for the scale; one-way days read near +1 and VPIN near 1', () => {
  const up = Micro.intraday(minuteBars(40, (d, k) => (d < 20 ? (k % 2 ? 0.002 : -0.002) : 0.01)));
  assert.equal(up.series[19].imbalance, null);
  assert.ok(up.series[20].imbalance > 0.95);
  assert.ok(up.vpin > 0.9);
  const changedLater = Micro.intraday(minuteBars(40, (d, k) => (d < 20 ? (k % 2 ? 0.002 : -0.002) : d === 39 ? -0.05 : 0.01)));
  assert.equal(changedLater.series[25].imbalance, up.series[25].imbalance);
});

test('direction entropy is low for one-way runs and close to 3 bits for mixed sequences', () => {
  assert.equal(Micro.entropy('U'.repeat(160)), 0);
  let s = '', x = 7;
  for (let i = 0; i < 4000; i++) { x = (x * 1103515245 + 12345) % 2147483648; s += x & 65536 ? 'U' : 'D'; }
  assert.ok(Micro.entropy(s) > 2.95);
  assert.equal(Micro.entropy('UDU'), null);
});

test('wording stays descriptive and the panel is collapsed with a descriptive badge', () => {
  const m = Micro.intraday(minuteBars(40, (d, k) => (k % 3 ? 0.003 : -0.004)));
  const d = Micro.daily(Array.from({ length: 80 }, (_, i) => ({ date: day(i), close: 10 + i % 5, volume: 1000 + i })));
  const text = Micro.rows(d, m).map((r) => r.name + r.value + r.basis).join(' ');
  assert.doesNotMatch(text, /吸筹|出货|买入|卖出|止损|止盈|概率|信号/);
  assert.equal(Micro.rows(d, m).length, 5);
  const page = fs.readFileSync(path.join(__dirname, '..', 'chart.html'), 'utf8');
  assert.match(page, /id="micro-analysis"[^>]*hidden/);
  assert.match(page, /id="micro-panel"[^>]*hidden>[\s\S]{0,200}data-evidence-badge="descriptive"/);
  assert.ok(page.indexOf('app/micro-analysis.js') < page.indexOf('app/chart-page.js'));
});

test('微观分析面板不进入研究助手的页面上下文', () => {
  const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'chart.html'), 'utf8');
  assert.match(html, /id="micro-panel"[^>]*data-ai-exclude/);
});
