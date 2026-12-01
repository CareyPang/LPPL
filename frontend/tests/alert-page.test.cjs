const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const A = require('../app/alert-page.js');
const page = fs.readFileSync(path.join(__dirname, '../alert.html'), 'utf8');

test('bottom rows show the published gate reason instead of a zero score', () => {
  const rows = A.bottomRows([
    { sym: 'a', name: '甲', action: { score: 0, scoreGate: { short: '估值未达门槛', detail: 'x' }, scoreAsOf: '2026-11-30' } },
    { sym: 'b', name: '乙', action: { score: 3, scoreAsOf: '2026-11-30' } },
    { sym: 'c', name: '丙', action: null, historyStatus: 'error' },
    { sym: 'd', name: '丁', error: 'x' },
  ]);
  assert.deepEqual(rows.map((r) => r.text), ['估值未达门槛', '3 分', '底分未读取到']);
});

test('events keep only announced items strictly after the data date and within 14 days', () => {
  const ev = { asof: '2026-11-30', by_date: {
    '2026-11-30': { lift_n: 9 }, '2026-12-02': { lift_n: 2, lift_cap: 30000, dividend_n: 1 },
    '2026-12-14': { dividend_n: 4 }, '2026-12-15': { lift_n: 5 } },
    lift: [{ code: '1', name: '近', free_date: '2026-12-02', lift_market_cap_10k: 20000 },
      { code: '2', name: '远', free_date: '2026-12-20', lift_market_cap_10k: 90000 }] };
  const m = A.eventModel(ev);
  assert.deepEqual(m.days.map((d) => d.date), ['2026-12-02', '2026-12-14']);
  assert.deepEqual(m.top.map((x) => x.name), ['近']);
  assert.match(A.eventHtml(ev), /2 只 · 市值 3\.0 亿/);
  assert.match(A.eventHtml(null), /暂未读取到/);
});

test('option rows use the nearest expiry and never print zeros for missing data', () => {
  const nt = { options: { underlyings: [{ index: 'sh000300', name: '300ETF', asof: '2026-12-01',
    expiries: [{ expire_day: '2026-12-23', atm_iv: 0.183, range_pct: 0.045, put_call_oi: 0.9 }, { expire_day: '2027-01-27', atm_iv: 0.2 }] }] } };
  const html = A.optionHtml(nt);
  assert.match(html, /18\.3%/);
  assert.match(html, /±4\.5%/);
  assert.doesNotMatch(html, /2027-01-27/);
  assert.match(A.optionHtml({ options: null }), /暂未发布/);
});

test('alert page carries badges and no trading wording', () => {
  assert.equal((page.match(/data-evidence-badge=/g) || []).length, 6);
  assert.match(page, /data-section="alert"/);
  assert.doesNotMatch(page.replace(/买卖提示/g, ''), /支撑|压力|买入|卖出|止损|止盈|概率<|目标价/);
  assert.doesNotMatch(page, /fetch\(/);
});
