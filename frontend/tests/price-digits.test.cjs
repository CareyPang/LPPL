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

test('alert rows open the list of stocks at new highs; concept boards are a dated record only', () => {
  const row = { date: '2026-07-01', l1: '电子', l2: '半导体', n: 175, new_high: 3, share_pct: 52.5, pattern_tops: 1, level: 'alert', high_names: ['甲', '乙'] };
  assert.match(V.namesHtml(row), /<summary>创新高的 3 只<\/summary><p class="note">甲、乙 等 3 只<\/p>/);
  assert.equal(V.namesHtml({ new_high: 2 }), '');
  assert.match(V.historyHtml({ alert_history: [row] }), /<th>名单<\/th>[\s\S]*创新高的 3 只/);
  const html = V.conceptHtml({ concepts: { snapshot: '2026-12-07',
    today: [{ concept: '光模块', n: 139, new_high: 0, share_pct: 0 }],
    history: [{ date: '2026-07-01', concept: '存储芯片', n: 204, new_high: 88, share_pct: 43.1, pattern_tops: 22, high_names: ['丙'] }] } });
  assert.match(html, /2026-12-07 的成分名单/);
  assert.match(html, /光模块 139 只里 0 只（0\.0%）/);
  assert.match(html, /不是当时的名单，也没有做过回测，只作记录，不报警/);
  assert.match(html, /存储芯片<\/td><td class="r">204/);
  assert.doesNotMatch(html, /digits-alert/);
  assert.doesNotMatch(html, BANNED);
  assert.equal(V.conceptHtml({}), '');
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
