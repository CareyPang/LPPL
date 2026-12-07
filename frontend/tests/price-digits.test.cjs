const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const V = require('../app/price-digits.js');
const DATA = require('./fixtures/digits_latest.json');

const BANNED = /买入|卖出|抄底|逃顶|见顶信号|见底|止损|止盈|概率/;

test('status text states what happened and at which price', () => {
  const e = { side: 'top', status: 'warn', confirm_date: '2026-12-04', line: 12.3 };
  assert.equal(V.statusText(e), '12-04 放量跌破 12.30');
  assert.equal(V.statusText({ side: 'top', status: 'void', void_date: '2026-12-03' }), '12-03 已被突破');
  assert.equal(V.statusText({ side: 'bottom', status: 'waiting', line: 8.1, days_left: 3 }), '等待放量突破 8.10，还剩 3 日');
  assert.equal(V.statusText({ side: 'bottom', status: 'void', void_date: '2026-12-01' }), '12-01 跌破，不算');
  assert.equal(V.statusText({ side: 'bottom', status: 'x' }), '—');
});

test('panels list stocks by status and keep broken bottoms out of the industry line', () => {
  const top = V.panelHtml(DATA, 'top', V.defaultFilter(DATA, 'top'));
  assert.match(top, /行业集体新高报警/);
  assert.match(top, /半导体（电子）：\d+ 只里 \d+ 只创 60 日新高，占 [\d.]+%，其中 \d+ 只的最高价是对子等形态/);
  assert.match(top, /接近报警线/);
  assert.match(top, /此前的行业集体新高记录/);
  assert.match(top, /五种数字形态与普通数字的结果没有稳定差别/);
  const bottom = V.panelHtml(DATA, 'bottom', 'void');
  assert.match(bottom, /跌破，不算/);
  assert.match(bottom, /未跑赢市场/);
  assert.doesNotMatch(bottom, /行业集体新高报警/);
  assert.match(V.tableHtml(DATA, 'bottom', 'broke_out'), /href="stock\.html\?code=\d{6}"/);
  assert.match(V.industryHtml(DATA, 'bottom'), /不含已跌破的/);
  assert.equal(V.tableHtml({ tops: [] }, 'top', 'warn'), '<p class="note">这一类目前没有记录。</p>');
  assert.doesNotMatch(top + bottom, BANNED);
});

test('no alert day says so instead of showing an empty box', () => {
  const html = V.alertHtml({ asof: '2026-12-07', alerts: [], evidence: {} });
  assert.match(html, /没有行业达到集体新高报警线/);
  assert.doesNotMatch(html, /digits-alert/);
});

test('market.html wires the section through LPPL.digits with a descriptive badge', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
  assert.match(html, /id="s-digits"[\s\S]{0,300}data-evidence-level="descriptive"/);
  assert.match(html, /data-digits-side="top"[\s\S]{0,200}data-digits-side="bottom"/);
  assert.match(html, /LPPL\.digits\(\)\.then\(renderDigits\)/);
  assert.match(html, /<script src="app\/price-digits\.js"><\/script>/);
  const nav = fs.readFileSync(path.join(__dirname, '..', 'app', 'od-nav.js'), 'utf8');
  assert.match(nav, /'s-digits'/);
});
