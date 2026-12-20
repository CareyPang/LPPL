/* 个股三行结论与“空仓看什么 / 持有看什么”两栏：只渲染 decision-state 已算好的文字，不重新计算。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLStockConclusion = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  var MARKUP = '<dl id="stock-conclusion-lines"></dl>' +
    '<div id="stock-stance" class="stock-stance" hidden>' +
    '<section aria-labelledby="stance-flat-title"><h3 id="stance-flat-title">空仓看什么</h3><ul id="stance-flat"></ul></section>' +
    '<section aria-labelledby="stance-holding-title"><h3 id="stance-holding-title">持有看什么</h3><ul id="stance-holding"></ul></section>' +
    '<p class="stock-stance-note" id="stock-stance-note"></p></div>';
  var NOTE = '以上为模型预测与结构条件推演，附历史回测参考，不构成确定性买卖指令。';
  var INDEX_NOTE = '以上为截止日模型预测与结构条件推演，附历史回测参考，不构成确定性买卖指令。';

  // options.positionHref：行情位置板块的链接；不传就不显示“价位”一行（回放和境外个股没有这个板块）。
  function render(doc, view, options) {
    var host = doc.getElementById('stock-conclusion');
    if (!host) return false;
    if (!doc.getElementById('stock-conclusion-lines')) host.innerHTML = MARKUP;
    var lines = view && view.lines, stance = view && view.stance;
    var hasLines = Array.isArray(lines) && lines.length > 0;
    // 指数页的结论在页面原有位置，这里只有两栏。
    var show = hasLines || !!stance;
    host.hidden = !show;
    var list = doc.getElementById('stock-conclusion-lines');
    list.replaceChildren();
    var stanceHost = doc.getElementById('stock-stance');
    stanceHost.hidden = !show || !stance;
    ['flat', 'holding'].forEach(function (side) { doc.getElementById('stance-' + side).replaceChildren(); });
    if (!show) return false;
    (hasLines ? lines : []).forEach(function (line) {
      var row = doc.createElement('div');
      row.className = 'stock-conclusion-row'; row.dataset.line = line.id; row.dataset.tone = line.tone || 'gray';
      var label = doc.createElement('dt'); label.textContent = line.label;
      var text = doc.createElement('dd'); text.textContent = line.text;
      row.append(label, text); list.appendChild(row);
    });
    list.hidden = !hasLines;
    if (!stance) return hasLines;
    doc.getElementById('stock-stance-note').textContent = hasLines ? NOTE : INDEX_NOTE;
    var href = options && options.positionHref;
    // options.position：{flat, holding} 两段已写好的价位文字（price-position.js 的 stance()）；没有就只给链接。
    var position = options && options.position;
    ['flat', 'holding'].forEach(function (side) {
      var target = doc.getElementById('stance-' + side);
      (stance[side] || []).forEach(function (item) {
        if (item.link === 'price-position' && !href) return;
        var row = doc.createElement('li'); row.dataset.tone = item.tone || 'gray';
        var label = doc.createElement('b'); label.textContent = item.label;
        var written = item.link === 'price-position' && position && position[item.key || side];
        var text = doc.createElement('span'); text.textContent = written || item.text;
        row.append(label, text);
        if (item.link === 'price-position') {
          var link = doc.createElement('a'); link.href = href; link.textContent = written ? (item.key ? '完整表格' : '完整价位表') : '见行情位置';
          row.appendChild(link);
        }
        target.appendChild(row);
      });
    });
    return hasLines;
  }
  return { render: render };
});
