const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const BS = require('../app/breadth-state.js');

const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/breadth_latest.json'), 'utf8'));
const market = fs.readFileSync(path.join(__dirname, '../market.html'), 'utf8');

test('renders the published state, its meaning and recent days without trade wording', () => {
  const html = BS.render(fixture.state, { mark: 'oversold' });
  const latest = fixture.state.latest;
  assert.match(html, new RegExp(fixture.state.labels[latest.state]));
  assert.ok(html.includes(BS.MEANING[latest.state]));
  assert.ok(html.includes(latest.date));
  assert.equal((html.match(/<tr><td>\d{4}-\d{2}-\d{2}<\/td><td><span class="bs-tag/g) || []).length, 20);
  assert.match(html, /data-bs-mark="oversold" aria-pressed="true"/);
  assert.match(html, /不是买卖信号/);
  assert.doesNotMatch(html.replace(/不是买卖信号/g, ''), /抄底|逃顶|买入|卖出信号|建议/);
});

test('consecutive flagged days collapse into one episode', () => {
  const rows = ['a', 'b', 'c', 'd'].map((date, i) => ({
    date, sh: 100 + i, state: i === 3 ? 'panic' : 'mixed', flags: i < 2 ? ['oversold'] : [],
  }));
  assert.deepEqual(BS.episodes(rows, 'oversold').map((e) => [e.start, e.end, e.days]), [['a', 'b', 2]]);
  assert.deepEqual(BS.episodes(rows, 'panic').map((e) => [e.start, e.days]), [['d', 1]]);
});

test('panic episodes keep the two published kinds apart', () => {
  const kinds = ['panic_first', 'panic_low', 'panic_low', 'mixed'];
  const rows = kinds.map((state, i) => ({ date: 'd' + i, sh: 100 - i, state, flags: [] }));
  assert.deepEqual(BS.episodes(rows, 'panic').map((e) => [e.state, e.start, e.days]),
    [['panic_first', 'd0', 1], ['panic_low', 'd1', 2]]);
  const html = BS.render(fixture.state, { mark: 'panic' });
  assert.match(html, /<th>类型<\/th>/);
  assert.match(html, /<td>上证未创 60 日新低<\/td>/);
  assert.match(html, /data-bs-mark="panic" aria-pressed="true">普跌且大量跌停 <span class="m">1 天/);
  assert.match(html, /三种合并出现 24 天，计 18 个事件/);
});

test('missing state renders nothing and the page only reads the backend field', () => {
  assert.equal(BS.render(null), '');
  assert.equal(BS.render({ latest: {} }), '');
  assert.match(market, /CPBreadthState\.render\(breadthStateData/);
  assert.match(market, /<script src="app\/breadth-state\.js"><\/script>/);
});

test('panic states use descriptive names and every state says whether its aftermath was tested', () => {
  const state = JSON.parse(JSON.stringify(fixture.state));
  state.labels.panic_first = '恐慌出清 · 指数未破位';
  state.latest.state = 'panic_first';
  state.latest.flags = { bottom_div: 1 };
  const html = BS.render(state);
  assert.doesNotMatch(html, /恐慌出清|未破位|尚未检验/);
  assert.match(html, /普跌且大量跌停 · 上证未创 60 日新低/);
  assert.match(html, /出现 21 天，计 17 个事件，之后 60 个交易日涨跌中位数 −4\.8%，上涨的占 47%；登记时定为只报告、不单独判定，四项标准都不满足。只描述当日，不是买卖信号。/);
  assert.match(html, /之后的涨跌没有检验过。/);
  assert.match(html, /<th>之后涨跌的检验（2014–2021）<\/th>/);
  assert.doesNotMatch(html, /抄底|买入/);
});
