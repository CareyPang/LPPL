'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const Conclusion = require('../app/stock-conclusion.js');

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.hidden = false; this.textContent = ''; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren() { this.children = []; }
}
function page() {
  const nodes = { 'stock-conclusion': new Node('section') };
  const doc = {
    getElementById(id) { return nodes[id] || null; },
    createElement(tag) { return new Node(tag); },
  };
  Object.defineProperty(nodes['stock-conclusion'], 'innerHTML', {
    set(html) { for (const match of html.matchAll(/id="([^"]+)"/g)) nodes[match[1]] = new Node('div'); },
  });
  return { doc, nodes };
}
const view = {
  lines: [{ id: 'top', label: '顶部', tone: 'gray', text: '6–12个月档算过，没有顶部区间。' }],
  stance: {
    flat: [{ label: '顶部区间', text: '各档目前都没有顶部区间。' }, { label: '价位', text: '前低、均线', link: 'price-position' }],
    holding: [{ label: '位置', text: '离前高 −0.4%。' }],
  },
};

test('renders the published lines and both stance columns', () => {
  const { doc, nodes } = page();
  assert.equal(Conclusion.render(doc, view, { positionHref: '#price-position' }), true);
  assert.equal(nodes['stock-conclusion'].hidden, false);
  assert.equal(nodes['stock-conclusion-lines'].children[0].children[1].textContent, view.lines[0].text);
  assert.equal(nodes['stance-flat'].children.length, 2);
  assert.equal(nodes['stance-flat'].children[1].children[2].href, '#price-position');
  assert.equal(nodes['stance-holding'].children.length, 1);
  assert.equal(nodes['stock-stance-note'].textContent, '以上为已发布的模型状态与客观结构位置，未经回测检验，不构成投资或买卖建议。');
  assert.doesNotMatch(nodes['stock-stance-note'].textContent, /附历史回测参考|实战条件推演|高胜率|没有通过样本外检验|立即满仓买入|必涨|稳赚/);
});

test('drops the price-level row when the page has no price-position section', () => {
  const { doc, nodes } = page();
  Conclusion.render(doc, view, { positionHref: '' });
  assert.equal(nodes['stance-flat'].children.length, 1);
});

test('hides the whole block when no conclusion was published', () => {
  const { doc, nodes } = page();
  Conclusion.render(doc, view, {});
  assert.equal(Conclusion.render(doc, { lines: null, stance: null }, {}), false);
  assert.equal(nodes['stock-conclusion'].hidden, true);
  assert.equal(nodes['stance-flat'].children.length, 0);
});

test('index pages show the two columns without conclusion lines and without the price wording', () => {
  const { doc, nodes } = page();
  assert.equal(Conclusion.render(doc, { lines: null, stance: { flat: [view.stance.flat[0]], holding: view.stance.holding } }, {}), false);
  assert.equal(nodes['stock-conclusion'].hidden, false);
  assert.equal(nodes['stock-conclusion-lines'].hidden, true);
  assert.equal(nodes['stance-flat'].children.length, 1);
  assert.doesNotMatch(nodes['stock-stance-note'].textContent, /价位|附历史回测参考/);
});

test('writes the price levels into the row when the page supplies them, and keeps the link to the full table', () => {
  const { doc, nodes } = page();
  Conclusion.render(doc, view, { positionHref: '#price-position', position: { flat: '上方最近的价位：20 日均线 269.90（+0.0%）。', holding: 'x' } });
  const row = nodes['stance-flat'].children[1];
  assert.equal(row.children[1].textContent, '上方最近的价位：20 日均线 269.90（+0.0%）。');
  assert.equal(row.children[2].textContent, '完整价位表');
});
