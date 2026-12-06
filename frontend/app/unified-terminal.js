(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLUnifiedTerminal = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  function datesFrom(history, extra) {
    return Array.from(new Set((history && history.frames || []).map(function (f) { return f.asof; })
      .concat(extra || []).filter(function (d) { return /^\d{4}-\d{2}-\d{2}$/.test(d || ''); }))).sort();
  }
  function neighbour(dates, date, step) {
    var eligible = dates.filter(function (d) { return step < 0 ? d < date : d > date; });
    return step < 0 ? eligible[eligible.length - 1] || '' : eligible[0] || '';
  }
  function href(context, changes) {
    var values = Object.assign({ code: context.code, kind: context.assetType, scale: context.scale,
      asof: context.asof, from: context.from, rule: context.rule, mode: context.asof ? 'replay' : 'diagnosis' }, changes);
    var p = new URLSearchParams();
    Object.keys(values).forEach(function (key) { if (values[key]) p.set(key, values[key]); });
    return 'chart.html?' + p.toString();
  }
  function optionLabel(core, code, name, preferredCode) {
    var userCode = core.displayCodeFor(code, preferredCode);
    return name && name !== code ? name + ' · ' + userCode : userCode;
  }
  function summary(data, bands, historical) {
    var reference = historical || [data.modelAsOf, data.marketAsOf].filter(Boolean).sort().pop() || '';
    var prefix = historical ? '当时' : reference ? '截至 ' + reference + ' · ' : '';
    if (data.modelStatus !== 'ok') return { status: '行情可先查看', window: '模型未就绪',
      detail: '可以继续缩放和画线，模型状态见右侧证据。' };
    var future = bands.filter(function (b) { return b.q20_date && b.q80_date && b.q80_date >= reference; });
    var old = bands.filter(function (b) { return b.q80_date && b.q80_date < reference; });
    var stale = !historical && data.modelAsOf && data.marketAsOf && data.modelAsOf < data.marketAsOf;
    if (future.length) return {
      status: prefix + (stale ? '区间待更新核对' : '有候选顶部区间'),
      window: future.map(function (b) { return b.q20_date + ' — ' + b.q80_date; }).join(' / '),
      detail: stale ? '行情比模型更新，旧区间保留供核对。' : '重点观察区间内的价格变化；切换尺度可对照其他时间长度。',
    };
    var counts = data.raw && data.raw.fit_counts;
    return { status: prefix + (old.length ? '区间已过' : '没有可展示区间'), window: old.length ? '旧区间见证据列表' : '—',
      detail: old.length ? '这些是历史提醒，不再标作当前有效预警。' : counts
        ? '六档共完成 ' + counts.completed + ' / ' + counts.expected + ' 个窗口。本尺度未形成区间；可切换尺度或查看筛选口径。'
        : '可切换尺度；拟合与证据状态在右侧分别说明。' };
  }
  function historyFor(adapter, reader, context) {
    if (reader.globalAsset(adapter, context)) return adapter.global.history(context.code);
    if (context.assetType === 'index' && context.market && context.market !== 'cn') return Promise.reject(Error('该国际标的暂无可用历史目录。'));
    return context.assetType === 'index' ? adapter.history(context.code) : adapter.stock.history(context.stockCode);
  }
  async function laterBars(adapter, reader, core, context) {
    if (context.assetType === 'stock' && context.market === 'cn') {
      var market = await adapter.stock.market(context.stockCode);
      return core.assembleStockData(context.code, null, market, null).bars;
    }
    var result = await reader.currentResult(adapter, context);
    if (context.assetType === 'index') return core.assembleIndexData(context.code, result).bars;
    return core.assembleStockData(context.code, result, reader.marketFromPublished(result, context.stockCode), null).bars;
  }
  function attach(options) {
    var doc = options.document, adapter = options.adapter, reader = options.reader, context = options.context;
    var el = function (id) { return doc.getElementById(id); };
    if (!el('terminal-context')) return { render: function () {} };
    var mode = new URLSearchParams(options.search).get('mode') === 'replay' || context.asof ? 'replay' : 'diagnosis';
    var dates = [], historyFailed = false, historyStarted = false, current = null, futureRun = 0, historyData = null, historyLimit = 12, replayBars = null;
    var Replay = options.replaySummary || typeof window !== 'undefined' && window.LPPLReplaySummary ||
      (typeof require === 'function' ? require('./replay-summary.js') : null);
    var stockReplay = context.assetType === 'stock' && context.market === 'cn';
    el('terminal-context').hidden = false;
    function go(changes) { options.navigate(href(context, Object.assign({ mode: mode }, changes))); }
    function renderControls() {
      el('terminal-mode-diagnosis').setAttribute('aria-pressed', String(mode === 'diagnosis'));
      el('terminal-mode-replay').setAttribute('aria-pressed', String(mode === 'replay'));
      el('terminal-replay-controls').hidden = mode !== 'replay';
      el('terminal-replay-status').hidden = mode !== 'replay';
      var date = context.asof || current && current.modelAsOf || '';
      el('terminal-asof').value = date;
      el('terminal-asof').min = dates[0] || '';
      el('terminal-asof').max = dates[dates.length - 1] || date;
      el('terminal-prev').disabled = !neighbour(dates, date, -1);
      el('terminal-next').disabled = !neighbour(dates, date, 1);
      el('terminal-show-future').disabled = !context.asof || !current;
      el('terminal-replay-status').textContent = el('terminal-show-future').checked ? '后来行情已展开；模型与证据仍固定在 ' + context.asof + '。' : historyFailed ? '历史目录当前不可用，可重试页面；不会用最新模型替代历史。' :
        dates.length ? dates.length + ' 个已封存截止日 · 前后按钮只切换已有记录。历史重放不等于当时已公开发布。' :
        stockReplay ? '这只股票还没有生成历史回放，所以这里没有结论。沪深300 和中证500 成分股每晚分批预先计算，本页只读取已有结果。' :
        '暂无已封存的历史截止日；不会自动启动回测。';
      renderHistory();
    }
    function renderHistory() {
      if (!el('terminal-history')) return;
      el('terminal-history').hidden = mode !== 'replay';
      el('terminal-backtest-link').href = 'backtest.html?code=' + encodeURIComponent(context.code);
      el('terminal-backtest-link').hidden = context.assetType !== 'index' || context.market !== 'cn';
      var frames = (historyData && historyData.frames || []).filter(function (f) { return !context.asof || f.asof <= context.asof; })
        .slice().sort(function (a, b) { return b.asof.localeCompare(a.asof); });
      el('terminal-history-note').textContent = frames.length ? '按截止日封存，点击查看当时区间。首次可见时间单独记录，不把历史计算当作提前发布。' : '该标的暂无历史记录。';
      renderReplaySummary();
      el('terminal-history-list').replaceChildren();
      frames.slice(0, historyLimit).forEach(function (frame) {
        var item = doc.createElement('a');
        item.href = href(context, { asof: frame.asof, mode: 'replay' });
        var date = doc.createElement('strong'); date.textContent = frame.asof; item.appendChild(date);
        var description = doc.createElement('span');
        var packed = reader.packedFrame(historyData, frame, context, [], context.name);
        var data = options.core.withRule({ raw: packed.raw, top: packed.top, assetType: context.assetType, modelStatus: 'ok' }, context.rule);
        var scaleEvidence = options.core.evidenceFor(data, context.scale);
        var clusters = data.top.scale_clusters && data.top.scale_clusters[context.scale];
        var windows = Array.isArray(clusters) ? clusters : (data.top.scale_windows || []).filter(function (b) { return b.scale === context.scale; });
        var allowed = windows.filter(function (b) { return options.core.bandEvidencePolicy(scaleEvidence, b).showDates; });
        description.textContent = !data.ruleAvailable ? '此口径未随目录封存，点击读取原档' : allowed.length ? allowed.map(function (b) { return b.q20_date + ' — ' + b.q80_date; }).join(' / ') : '查看拟合与证据状态';
        item.appendChild(description);
        if (frame.first_visible_at) {
          var known = doc.createElement('small');
          known.textContent = '首次可见 ' + frame.first_visible_at;
          item.appendChild(known);
        }
        el('terminal-history-list').appendChild(item);
      });
      el('terminal-history-more').hidden = frames.length <= historyLimit;
    }
    // 个股：回放有结果时先给汇总；没有结果时说明原因和去哪里生成。
    function renderReplaySummary() {
      var host = el('terminal-replay-summary');
      if (!host) return;
      host.replaceChildren(); host.hidden = true;
      if (!stockReplay || !Replay || mode !== 'replay' || historyFailed) return;
      function add(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; host.appendChild(n); return n; }
      // 指定截止日时只汇总当时已有的结果和行情，不带出之后的。
      var cutoff = context.asof || '';
      var all = (historyData && historyData.frames || []).filter(function (f) { return !cutoff || f.asof <= cutoff; });
      host.hidden = false;
      if (!all.length) {
        if (historyStarted && !historyData) { host.hidden = true; return; }
        if (historyData && (historyData.frames || []).length) {
          add('p', 'terminal-replay-headline', '所选截止日早于最早一期历史回放（' + datesFrom(historyData)[0] + '），当时还没有可汇总的结果。');
          return;
        }
        add('p', 'terminal-replay-headline', '还没有这只股票的历史回放。');
        var hint = add('p', 'terminal-replay-note', '历史回放要另外计算（约 104 周，每周一次）。沪深300 和中证500 成分股每晚分批预先计算，排到之前这里是空的。');
        var link = doc.createElement('a');
        link.href = 'stock.html?code=' + encodeURIComponent(context.stockCode);
        link.textContent = '去个股页生成 104 周回放';
        hint.append(' ', link, '，完成后回到这里看汇总。');
        return;
      }
      var summary = Replay.summarize({ frames: all }, !cutoff ? replayBars : (replayBars || []).filter(function (bar) {
        return String(bar.date || bar.time || '').slice(0, 10) <= cutoff;
      }));
      var head = add('p', 'terminal-replay-headline', Replay.headline(summary));
      if (options.badge && typeof options.badge.html === 'function') {
        var holder = doc.createElement('span'); holder.innerHTML = options.badge.html('descriptive'); head.append(' ', holder);
      } else { var tag = doc.createElement('span'); tag.className = 'terminal-replay-tag'; tag.textContent = '描述统计'; head.append(' ', tag); }
      var rows = Replay.rows(summary);
      if (rows.length) {
        var table = add('table', 'terminal-replay-table');
        var headRow = table.createTHead().insertRow();
        var heads = ['尺度', '首次出现', '持续', '当日收盘', '当时指向的区间', '之后 ' + summary.horizon + ' 个交易日收盘'];
        heads.forEach(function (t) {
          var th = doc.createElement('th'); th.scope = 'col'; th.textContent = t; headRow.appendChild(th);
        });
        var body = table.createTBody();
        rows.forEach(function (r) {
          var tr = body.insertRow();
          [r.scale, r.first, r.weeks, r.close, r.window, r.after].forEach(function (t, i) { var td = tr.insertCell(); td.textContent = t; td.dataset.label = heads[i]; });
        });
      }
      add('p', 'terminal-replay-note', (rows.length ? '涨跌按首次出现当日收盘算，价格与图表同口径。' : '') +
        '只统计出现过几次和之后的涨跌，不是准确率；样本只有这一只股票。历史回放是事后重算，不等于当时已发布。');
      function grid(heads, lines, cls) {
        var t = add('table', 'terminal-replay-table' + (cls ? ' ' + cls : ''));
        var hr = t.createTHead().insertRow();
        heads.forEach(function (text) { var th = doc.createElement('th'); th.scope = 'col'; th.textContent = text; hr.appendChild(th); });
        var tb = t.createTBody();
        lines.forEach(function (line) {
          var tr = tb.insertRow();
          line.forEach(function (text, i) { var td = tr.insertCell(); td.textContent = text; td.dataset.label = heads[i]; });
        });
        return t;
      }
      if (!replayBars || !replayBars.length) return;
      var horizons = Replay.HORIZONS, barsTo = !cutoff ? replayBars : replayBars.filter(function (bar) {
        return String(bar.date || bar.time || '').slice(0, 10) <= cutoff;
      });
      var lastBar = String(replayBars[replayBars.length - 1].date || replayBars[replayBars.length - 1].time || '').slice(0, 10);
      // 截止日之后的行情当时不知道，单独放一块并写明，不进上面的结论。
      var after = cutoff ? Replay.outcomes(replayBars, cutoff, horizons) : null;
      if (after) {
        add('h3', 'terminal-replay-subhead', cutoff + ' 之后实际的涨跌');
        grid(horizons.map(function (h) { return '之后 ' + h + ' 个交易日'; }), [after.map(function (o) {
          return o.complete ? Replay.pct(o.pct) + '（' + o.date + '）' : '还没走满（已过 ' + o.days + ' 个交易日）';
        })], 'terminal-replay-after').dataset.asof = cutoff;
        add('p', 'terminal-replay-note', '这是截止日之后才发生的行情，当时不知道；上面的结论没有用到它。按收盘价对收盘价算，行情截至 ' + lastBar + '。');
      }
      var groups = Replay.compare({ frames: all }, barsTo, { horizons: horizons });
      if (groups.some(function (g) { return g.cells.some(function (c) { return c.n > 0; }); })) {
        add('h3', 'terminal-replay-subhead', '有区间的周和没有区间的周，之后各怎么走');
        grid(['分组', '周数'].concat(horizons.map(function (h) { return '之后 ' + h + ' 日中位数'; })), groups.map(function (g) {
          return [g.label, String(g.weeks)].concat(g.cells.map(function (c) {
            return c.n ? Replay.pct(c.median) + '（' + c.n + ' 周）' : '没有走满的周';
          }));
        }), 'terminal-replay-compare');
        add('p', 'terminal-replay-note', '括号里是走满这个天数的周数。相邻两周的统计区间大部分重叠，实际独立的样本远少于周数；' +
          '只有这一只股票' + (cutoff ? '、只用到 ' + cutoff + ' 为止的行情' : '') + '，没有做检验，两组的差别不能当成规律。');
      }
    }
    function option(code, name, kind, group, displayCode) {
      var label = optionLabel(options.core, code, name, displayCode);
      var existing = Array.from(el('terminal-asset').options).find(function (o) { return o.value === code; });
      if (existing) { existing.textContent = label; return; }
      var node = doc.createElement('option'); node.value = code; node.textContent = label;
      node.dataset.kind = kind; group.appendChild(node);
      if (code.toUpperCase() === String(context.assetType === 'stock' ? context.stockCode : context.code).toUpperCase()) el('terminal-asset').value = code;
    }
    var groups = {};
    function group(label) {
      if (groups[label]) return groups[label];
      var node = doc.createElement('optgroup'); node.label = label; el('terminal-asset').appendChild(node); groups[label] = node; return node;
    }
    function marketGroup(market, kind) {
      var label = ({ cn: 'A 股', us: '美国', jp: '日本', kr: '韩国' })[market || 'cn'] || '其他市场';
      return group(label + (kind === 'index' ? '指数' : '个股'));
    }
    el('terminal-asset').replaceChildren();
    (adapter.SYMS || []).forEach(function (item) {
      option(item.sym, item.name, 'index', marketGroup(item.market, 'index'), item.display_code || item.displayCode);
    });
    (adapter.GLOBAL_SYMS || []).filter(function (item) { return item.kind === 'stock'; }).forEach(function (item) {
      option(item.sym, item.name, 'stock', marketGroup(item.market, 'stock'), item.display_code || item.displayCode);
    });
    var stocks = marketGroup('cn', 'stock'), us = marketGroup('us', 'stock');
    if (context.assetType === 'stock') option(context.stockCode, context.name || context.stockCode,
        'stock', marketGroup(context.market, 'stock'), context.displayCode || context.display_code);
    Promise.allSettled([adapter.stock.index(), adapter.stock.usIndex()]).then(function (results) {
      results.forEach(function (result, i) {
        if (result.status !== 'fulfilled') return;
        var payload = result.value, rows = Array.isArray(payload) ? payload : payload && Array.isArray(payload.stocks) ? payload.stocks : Object.keys(payload || {}).filter(function (key) {
          return /^\d{6}$/.test(key);
        }).map(function (key) { return Object.assign({ code: key }, payload[key]); });
        rows.forEach(function (item) {
          var code = i ? 'US_' + String(item.ticker || item.code || item.symbol || '').replace(/^US_/i, '').toUpperCase() : String(item.code || '');
          if (i ? /^US_[A-Z.]{1,6}$/.test(code) : /^\d{6}$/.test(code)) option(code, item.name || code, 'stock', i ? us : stocks);
        });
      });
    });
    el('terminal-asset').addEventListener('change', function () {
      var selected = el('terminal-asset').selectedOptions[0];
      // Keep the exact cutoff when switching assets; missing archives remain missing.
      var targetGlobal = adapter.global && adapter.global.isAsset(selected.value);
      go({ code: selected.value, kind: selected.dataset.kind,
        rule: targetGlobal ? reader.globalAsset(adapter, context) ? context.rule : 'cycles_1_5' : 'box' });
    });
    if (el('terminal-rule')) {
      el('terminal-rule-field').hidden = !reader.globalAsset(adapter, context);
      el('terminal-rule').value = context.rule;
      el('terminal-rule').addEventListener('change', function () { go({ rule: el('terminal-rule').value }); });
    }
    el('terminal-mode-diagnosis').addEventListener('click', function () {
      if (context.asof) return go({ mode: 'diagnosis', asof: '' });
      mode = 'diagnosis'; renderControls(); options.replaceAddress({ mode: mode });
    });
    el('terminal-mode-replay').addEventListener('click', function () {
      loadHistory();
      mode = 'replay'; renderControls(); options.replaceAddress({ mode: mode });
    });
    el('terminal-asof').addEventListener('change', function () {
      if (el('terminal-asof').value) go({ asof: el('terminal-asof').value, mode: 'replay' });
    });
    [-1, 1].forEach(function (step) {
      el(step < 0 ? 'terminal-prev' : 'terminal-next').addEventListener('click', function () {
        var date = neighbour(dates, context.asof || current && current.modelAsOf || '', step);
        if (date) go({ asof: date, mode: 'replay' });
      });
    });
    el('terminal-latest').addEventListener('click', function () { go({ asof: '', mode: 'diagnosis' }); });
    if (el('terminal-history-more')) el('terminal-history-more').addEventListener('click', function () { historyLimit += 24; renderHistory(); });
    el('terminal-show-future').addEventListener('change', async function () {
      var run = ++futureRun, checkbox = el('terminal-show-future');
      if (!checkbox.checked) { options.showFuture(null); renderControls(); return; }
      checkbox.disabled = true;
      el('terminal-replay-status').textContent = '读取后来行情，历史模型和截止日保持不变…';
      try {
        var bars = await reader.timed(function () { return laterBars(adapter, reader, options.core, context); }, '后来行情');
        if (run !== futureRun) return;
        if (!bars || !bars.some(function (b) { return (b.date || b.time) > context.asof; })) throw Error('行情未覆盖截止日之后。');
        options.showFuture(bars);
        el('terminal-replay-status').textContent = '正在查看后来走势（当前行情版本）；模型、区间与证据仍固定在 ' + context.asof + '。';
      } catch (error) {
        checkbox.checked = false;
        el('terminal-replay-status').textContent = error.message + ' 原档仍可浏览。';
      } finally { if (run === futureRun) checkbox.disabled = false; }
    });
    renderControls();
    function loadHistory() {
      if (historyStarted) return;
      historyStarted = true;
      reader.timed(function () { return historyFor(adapter, reader, context); }, '历史目录')
      .then(function (history) {
        var first = history && history.frames && history.frames[0];
        if (first && !reader.historyFrame(history, Object.assign({}, context, { asof: first.asof }))) throw Error('历史目录资产不匹配');
        historyFailed = false; historyData = history || { frames: [] }; dates = datesFrom(history, adapter.REPLAYS && adapter.REPLAYS[context.code]); renderControls();
        if (stockReplay && history && history.frames && history.frames.length && !replayBars) {
          laterBars(adapter, reader, options.core, context).then(function (bars) { replayBars = bars; renderHistory(); }).catch(function () {});
        }
      })
      .catch(function (error) {
        // 个股历史文件 404 是“还没生成”，不是读取失败。
        if (stockReplay && Number(error && error.status) === 404) { historyFailed = false; historyData = { frames: [] }; dates = []; renderControls(); return; }
        historyFailed = true; historyStarted = false; dates = datesFrom(null, adapter.REPLAYS && adapter.REPLAYS[context.code]); renderControls();
      });
    }
    if (mode === 'replay') loadHistory();
    return { syncContext:function () {
      mode=context.asof ? 'replay' : 'diagnosis';futureRun++;historyStarted=false;historyFailed=false;historyData=null;dates=[];
      el('terminal-show-future').checked=false;
      renderControls();
      if (mode==='replay') loadHistory();
    }, render: function (data, bands) {
      current = data;
      var s = summary(data, bands, context.asof);
      el('terminal-alert-status').textContent = s.status;
      el('terminal-alert-window').textContent = s.window;
      el('terminal-alert-detail').textContent = s.detail;
      renderControls();
    } };
  }
  return { datesFrom: datesFrom, neighbour: neighbour, href: href, optionLabel: optionLabel,
    summary: summary, historyFor: historyFor, laterBars: laterBars, attach: attach };
});
