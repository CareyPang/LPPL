const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const IO = require('../app/index-options.js');

const page = fs.readFileSync(path.join(__dirname, '../index.html'), 'utf8');
const options = { underlyings: [{
  code: '510300', name: '300ETF', index: 'sh000300', spot: 4.156, asof: '2026-12-01',
  expiries: [
    { month: '2026-12', expire_day: '2026-12-23', days: 22, put_call_oi: 0.911, atm_iv: 0.1829, range_pct: 0.0449,
      call_walls: [{ strike: 4.2, oi: 73767 }], put_walls: [{ strike: 3.9, oi: 97387 }],
      strikes: [[3.9, 20000, 97387], [4.1, 67536, 75034], [4.2, 73767, 30000]] },
    { month: '2027-01', expire_day: '2027-01-27', days: 57, put_call_oi: null, atm_iv: null, range_pct: null,
      call_walls: [], put_walls: [], strikes: [] },
  ],
}] };

test('finds the underlying by index symbol and none for an index without options', () => {
  assert.equal(IO.find(options, 'sh000300').code, '510300');
  assert.equal(IO.find(options, 'sh000001'), null);
  assert.equal(IO.find(null, 'sh000300'), null);
  assert.equal(IO.find(options, 'sh000300', '2026-11-30'), null);
  assert.equal(IO.find(options, 'sh000300', '2026-12-01').code, '510300');
});

test('renders walls with distance from spot, implied volatility and range without trade wording', () => {
  const html = IO.html(IO.find(options, 'sh000300'), 0);
  assert.ok(html.includes('4.200（+1.1%，7.4 万张）'));
  assert.ok(html.includes('3.900（-6.2%，9.7 万张）'));
  assert.ok(html.includes('18.3%'));
  assert.ok(html.includes('±4.5%'));
  assert.ok(html.includes('0.91'));
  assert.ok(html.includes('2026-12-23 到期，还有 22 天'));
  assert.match(html, /opt-near[^>]*>.*?4\.100/);
  assert.doesNotMatch(html, /买入|卖出|止损|止盈|支撑|压力|概率/);
  assert.ok(!html.includes('以内，持仓比按全部合约算'));
  assert.ok(IO.html(IO.find(options, 'sh000300'), 0, 0.15).includes('只取现价上下 15% 以内，持仓比按全部合约算'));
});

test('missing readings show a dash and an empty underlying renders nothing', () => {
  const html = IO.html(IO.find(options, 'sh000300'), 1);
  assert.ok(html.includes('2027-01-27 到期'));
  assert.equal((html.match(/—/g) || []).length, 5);
  assert.ok(!html.includes('opt-bars'));
  assert.equal(IO.html(null, 0), '');
});

test('index page mounts the panel hidden, with a descriptive badge, and reads data through lppl-data', () => {
  assert.match(page, /<details class="blk hist-blk" id="opt-blk" hidden>/);
  assert.match(page, /id="opt-blk"[\s\S]{0,200}data-evidence-badge="descriptive"/);
  assert.ok(page.includes('app/index-options.js'));
  assert.ok(page.includes('LPPL.ntEtf()'));
  assert.ok(page.includes("optAsof = isLatestClosed(R) ? '' : R.asof"));
});
