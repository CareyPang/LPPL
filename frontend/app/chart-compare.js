/* Descriptive close-to-close comparison. Never used as model input. */
(function (root, factory) {
  'use strict';
  const api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ChartCompare = api;
})(typeof window === 'undefined' ? globalThis : window, function (root) {
  'use strict';
  const colors = ['#125caa', '#ab5906', '#7551bd'];
  const equity = /^(?:60|68|00|30|43|83|87|92)\d{4}$/;
  function validDay(day) {
    return typeof day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(day) &&
      Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0, 10) === day;
  }
  function closes(bars, cutoff) {
    const out = new Map();
    if (cutoff && !validDay(cutoff)) return out;
    for (const bar of bars || []) {
      const day = bar?.time || bar?.date;
      if (validDay(day) && (!cutoff || day <= cutoff) && Number.isFinite(bar.close) && bar.close > 0) {
        out.set(day, bar.close);
      }
    }
    return out;
  }

  // Main bars are already sorted by the chart. Use exact date keys even for
  // weekly/monthly bars. Never substitute a neighbouring trading day.
  function compare(bars, others, cutoff, range) {
    const start = Math.max(0, Math.ceil(range?.from ?? 0));
    const end = Math.max(0, Math.floor(range?.to ?? bars.length - 1) + 1);
    const main = closes(bars.slice(start, end), cutoff);
    const all = [main, ...others];
    const days = [...main.keys()].filter(day => others.every(table => table.has(day)));
    if (days.length < 2) return { days, lines: [] };
    const lines = all.map(table => {
      const base = table.get(days[0]);
      return days.map(time => ({ time, value: 100 * (table.get(time) / base - 1) }));
    });
    return { days, lines };
  }
  function identity(type, code) {
    return type + ':' + (type === 'stock' ? code.replace(/^(sh|sz|bj)/i, '') : code.toLowerCase());
  }
  function matches(item, symbol) {
    const value = String(symbol || '').toLowerCase();
    if (item.type === 'index' || (item.market && item.market !== 'cn')) return value === item.code.toLowerCase();
    const prefix = item.code[0] === '6' ? 'sh' : /^[03]/.test(item.code) ? 'sz' : 'bj';
    return value === item.code || value === prefix + item.code;
  }
  async function load(api, reader, item) {
    // Omitting the date is intentional. The dated index load route can POST a
    // replay job. This panel reads prices only, with the cutoff applied in compare().
    let result;
    if (item.market && item.market !== 'cn') {
      const valid = api.GLOBAL_SYMS?.some(s => s.market === item.market &&
        s.sym === item.code && s.kind === item.type);
      if (!valid) throw new Error('对照行情身份不匹配。');
      const raw = await reader.timed(() => api.global.latest(item.code), '国际对照行情');
      if (raw?.symbol !== item.code || !validDay(raw.asof)) throw new Error('对照行情身份不匹配。');
      result = { symbol:raw.symbol, name:item.name, price:reader.barsFrom(raw), asof:raw.asof,
        source:raw.price_history?.source || '站点已发布国际行情',
        adjustment:item.type === 'index' ? '指数点位' : raw.price_history?.adjustment, stale:raw.stale };
    } else if (item.type === 'index') {
      const data = await reader.timed(() => api.load(item.code), '对照指数');
      // The general index adapter can substitute closes into missing OHLC fields.
      // Read the original arrays for candles, and retain close-only rows as such.
      const actual = data.raw?.price_history ? reader.barsFrom(data.raw) :
        data.bars.map(bar => ({ date:bar.date || bar.time, close:bar.close }));
      result = { symbol: data.raw?.symbol, name: data.name, price: actual, asof: data.asof,
        source: data.raw?.price_history?.source || data.raw?.source || '站点已发布指数行情',
        adjustment: '指数点位', stale: data.raw?.stale };
    } else {
      if (!equity.test(item.code)) throw new Error('请输入六位 A 股股票代码。');
      try {
        result = await reader.timed(() => api.stock.market(item.code), '对照行情');
      } catch {
        const archived = await reader.timed(() => api.stock.latest(item.code), '对照原档');
        result = reader.stockMarketFromArchive(archived, { market:'cn', assetType:'stock', stockCode:item.code });
      }
    }
    if (!matches(item, result?.symbol)) throw new Error('对照行情身份不匹配。');
    const prices = closes(result.price, result.asof || result.cutoff);
    if (!prices.size) throw new Error('没有可用的收盘价。');
    const basis = ({ qfq:'前复权', hfq:'后复权', none:'不复权' })[result.adjustment] ||
      result.adjustment || '复权口径未标注';
    const daily = result.price.filter(bar => prices.has(bar?.date || bar?.time));
    return { name:result.name || item.name, daily, prices, source:[result.source || '行情接口', basis,
      result.stale ? '缓存待更新' : ''].filter(Boolean).join(' · ') };
  }

  function attach({ adapter, api, context }) {
    const doc = root.document, $ = id => doc.getElementById(id);
    const toggle = $('studio-compare'), panel = $('chart-compare');
    if (!toggle || !panel) return;
    const cn = context.market === 'cn';
    // Same-market only. A calendar date alone cannot align US closes with Asian closes.
    const mainKey = identity(context.assetType, (cn && context.stockCode) || context.code);
    const peers = (cn ? api.SYMS : api.GLOBAL_SYMS || []).filter(s =>
      s.market === context.market && (!cn || s.kind === 'index') &&
      identity(s.kind, s.sym) !== mainKey && s.sym !== context.code);
    if ((!cn && !peers.length) || !root.LPPLLwc?.LightweightCharts) {
      toggle.hidden = true;
      return;
    }
    const lib = root.LPPLLwc.LightweightCharts;
    const entries = [];
    let chart, series = [], legend = [], points = new Map(), lastDay;
    let bars = [], frequency = 'd', cutoff = '', open = false, scheduled = 0, lastRange = null, disposed = false;
    const axis = adapter.drawingTarget().chart.timeScale();
    panel.innerHTML = '<div class="cc-head"><strong id="cc-title">区间涨跌幅</strong><span id="cc-window"></span>' +
      '<button type="button" id="cc-close" aria-label="关闭对比">收起 ×</button></div>' +
      '<div id="cc-overlay"><form id="cc-form"><select id="cc-pick" aria-label="选择对照指数或个股"></select>' +
      '<input id="cc-code" type="text" inputmode="numeric" autocomplete="off" maxlength="6" hidden placeholder="六位股票代码" aria-label="六位 A 股股票代码">' +
      '<button type="submit" id="cc-add">＋ 添加对照</button></form>' +
      '<div id="cc-feedback" role="status"></div><div id="cc-legend"></div>' +
      '<div id="cc-plot" hidden role="img" aria-label="共同交易日累计涨跌幅折线图"></div>' +
      '<div id="cc-caption"></div><details id="cc-notes" hidden><summary>数据来源与口径</summary><div id="cc-basis"></div></details></div>';
    const pick = $('cc-pick'), code = $('cc-code'), plot = $('cc-plot');
    const gridApi = root.ChartGrid;
    const fetchPeer = item => load(api, root.LPPLChartReadOnly, item);
    const read = gridApi ? gridApi.cachedRead(fetchPeer, identity) : fetchPeer;
    const grid = gridApi?.attach({ adapter, panel, peers, entries, mainKey, cn, identity, read,
      onOverlay: () => { if (!panel.hidden) render(); } });
    const showingOverlay = () => !panel.hidden && !$('cc-overlay').hidden;
    toggle.setAttribute('aria-controls', panel.id);
    toggle.setAttribute('aria-expanded', 'false');
    toggle.disabled = true;
    peers.forEach(item => pick.add(new Option(item.name + ' · ' + item.sym, item.sym)));
    if (cn) pick.add(new Option('输入 A 股代码', 'stock'));
    pick.value = peers.find(s => s.sym === (cn ? 'sh000300' : 'US_NDX'))?.sym || peers[0]?.sym || 'stock';
    code.hidden = pick.value !== 'stock';
    pick.onchange = () => {
      code.hidden = pick.value !== 'stock';
      $('cc-feedback').textContent = '';
      if (!code.hidden) code.focus();
    };
    function readout(day) {
      const index = points.get(day);
      legend.forEach((node, i) => {
        const value = index?.[i];
        node.textContent = Number.isFinite(value) ? (value > 0 ? '+' : '') + value.toFixed(2) + '%' : '—';
      });
      $('cc-window').textContent = day && lastDay ? (day === lastDay ? '截至 ' : '光标 ') + day : '';
    }
    function mount() {
      chart = lib.createChart(plot, {
        autoSize:true, handleScroll:false, handleScale:false, layout:{ attributionLogo:true, textColor:'#496177' },
        grid:{ vertLines:{visible:false}, horzLines:{color:'#e8eff5'} },
        timeScale:{ fixLeftEdge:true, fixRightEdge:true, borderVisible:false },
        rightPriceScale:{borderVisible:false}, crosshair:{mode:lib.CrosshairMode.Normal}
      });
      chart.subscribeCrosshairMove(event => readout(typeof event.time === 'string' ? event.time : lastDay));
    }
    function draw() {
      scheduled = 0;
      if (disposed || !showingOverlay()) return;
      const range = adapter.getVisibleRange();
      const key = range ? Math.ceil(range.from) + ':' + Math.floor(range.to) : 'full';
      if (lastRange === key) return;
      lastRange = key;
      const ready = entries.filter(e => e.prices);
      const base = { name:$('asset-name')?.textContent || context.name || context.code,
        source:[$('data-source')?.textContent || '主图行情', context.assetType === 'index' ? '指数点位' :
          $('studio-basis')?.textContent || '复权口径未标注'].join(' · ') };
      const records = [base, ...ready];
      const { days, lines } = compare(bars, ready.map(e => e.prices), cutoff, range);
      points.clear();
      lastDay = null;
      const firstRender = plot.hidden;
      plot.hidden = !ready.length || !lines.length;
      $('cc-notes').hidden = !ready.length;
      $('cc-basis').replaceChildren();
      for (const item of records) {
        const row = doc.createElement('p');
        row.textContent = item.name + ' · ' + item.source;
        $('cc-basis').append(row);
      }
      if (plot.hidden) {
        readout('');
        $('cc-caption').textContent = !entries.length ? (cn ? '可添加两只对照。六位代码按个股识别，指数请从列表选择。' : '可从同一市场添加最多两只对照。') :
          !ready.length ? (entries.some(item => !item.error) ? '正在读取对照行情…' : '请移除无行情的标的，选择其他对照。') :
          '可见范围内共同交易日不足两天，请缩小主图比例或移除一只对照。';
        return;
      }
      if (!chart) mount();
      while (series.length > records.length) chart.removeSeries(series.pop());
      while (series.length < records.length) {
        series.push(chart.addSeries(lib.LineSeries, {
          color:colors[series.length], lineWidth:2, lastValueVisible:false, priceLineVisible:false,
          priceFormat:{type:'percent', precision:2, minMove:0.01}
        }));
      }
      lastDay = days.at(-1);
      days.forEach((day, i) => points.set(day, lines.map(line => line[i].value)));
      lines.forEach((line, i) => series[i].setData(line));
      chart.timeScale().fitContent();
      readout(lastDay);
      $('cc-caption').textContent = days[0] + ' → ' + lastDay + ' · ' + days.length +
        ' 个共同观测日。' + (frequency === 'd' ? '' : '按主图每' + (frequency === 'w' ? '周' : '月') + '末根交易日对齐。') +
        '首日收盘为 0%，随主图缩放。' + (cutoff ? '对照用现版行情截至 ' + cutoff + '，非当时封存。' : '');
      if (firstRender && panel.contains(doc.activeElement)) panel.scrollIntoView({block:'nearest'});
    }
    function schedule() {
      if (!scheduled && showingOverlay()) scheduled = root.requestAnimationFrame(draw);
    }
    function render() {
      lastRange = null;
      const main = { name:$('asset-name')?.textContent || context.name || context.code };
      legend = [];
      $('cc-legend').replaceChildren();
      for (const item of [main, ...entries]) {
        const row = doc.createElement('span'), value = doc.createElement('b');
        row.className = 'cc-key';
        if (item === main || item.prices) {
          row.style.setProperty('--cc-color', colors[legend.length]);
          legend.push(value);
        } else {
          row.classList.add('cc-wait');
          value.textContent = item.error || '读取中…';
        }
        row.append(item.name, value);
        if (item !== main) {
          const remove = doc.createElement('button');
          remove.type = 'button';
          remove.setAttribute('aria-label', '移除' + item.name);
          remove.textContent = '×';
          remove.onclick = () => {
            entries.splice(entries.indexOf(item), 1);
            $('cc-feedback').textContent = '';
            render();
            pick.focus({ preventScroll:true });
          };
          row.append(remove);
        }
        $('cc-legend').append(row);
      }
      $('cc-form').hidden = entries.length >= 2 || (!cn && entries.length === peers.length);
      for (const option of pick.options) option.disabled = entries.some(e => e.code === option.value);
      if (pick.selectedOptions[0]?.disabled) {
        pick.value = [...pick.options].find(o => !o.disabled)?.value || '';
        code.hidden = pick.value !== 'stock';
      }
      schedule();
    }
    $('cc-form').onsubmit = async event => {
      event.preventDefault();
      if (entries.length >= 2 || !showingOverlay()) return;
      const selected = peers.find(i => i.sym === pick.value);
      if (!selected && !cn) return;
      const item = selected ? { type:selected.kind, market:selected.market, code:selected.sym, name:selected.name } :
        { type:'stock', code:code.value.trim(), name:code.value.trim() };
      const key = identity(item.type, item.code);
      if (!selected && !equity.test(item.code)) { $('cc-feedback').textContent = '请输入有效的六位 A 股股票代码。'; return; }
      if (key === mainKey || entries.some(e => e.key === key)) {
        $('cc-feedback').textContent = '此标的已在图中。';
        return;
      }
      item.key = key;
      entries.push(item);
      if (!selected) code.value = '';
      $('cc-feedback').textContent = '';
      render();
      try {
        Object.assign(item, await read(item));
      } catch (error) {
        item.error = error.message === '对照行情身份不匹配。' ? error.message : '行情不可用，移除后可重试';
      }
      if (!disposed && entries.includes(item)) render();
    };
    function visibility() {
      const disabled = !bars.length || !['d','w','m'].includes(frequency);
      toggle.disabled = disabled;
      toggle.title = disabled ? '对比和分屏支持有行情的日、周、月线' : '对比涨跌幅或切换分屏';
      panel.hidden = !open || disabled;
      toggle.setAttribute('aria-expanded', String(!panel.hidden));
      grid?.show(!panel.hidden);
      if (showingOverlay()) render();
    }
    toggle.onclick = () => {
      open = !open;
      visibility();
      if (!panel.hidden) {
        panel.scrollIntoView({block:'nearest'});
        (!showingOverlay() || $('cc-form').hidden ? $('cc-close') : pick).focus({ preventScroll:true });
      }
    };
    $('cc-close').onclick = () => { open = false; visibility(); toggle.focus(); };
    const removeBars = adapter.on('bars', event => {
      bars = event.bars;
      const playhead = event.replay && bars.at(-1)?.time;
      cutoff = context.asof || '';
      if (playhead && (!cutoff || playhead < cutoff)) cutoff = playhead;
      frequency = event.intraday ? 'minutes' : event.frequency || 'd';
      grid?.update(bars, frequency, cutoff);
      if (event.replay && !panel.hidden && bars.length) {
        // Preserve keyboard focus in the legend while the replay advances.
        lastRange = null;
        schedule();
        return;
      }
      visibility();
    });
    const removeCursor = adapter.on('crosshair', event => {
      if (!showingOverlay() || plot.hidden || !chart) return;
      const values = points.get(event?.date);
      if (values) chart.setCrosshairPosition(values[0], event.date, series[0]);
      else chart.clearCrosshairPosition();
      readout(event?.date && cutoff && event.date > cutoff ? '' : event?.date || lastDay);
    });
    axis.subscribeVisibleLogicalRangeChange(schedule);
    return { destroy() {
      disposed = true;
      grid?.destroy();
      removeBars(); removeCursor();
      axis.unsubscribeVisibleLogicalRangeChange(schedule);
      if (scheduled) root.cancelAnimationFrame(scheduled);
      chart?.remove();
      toggle.onclick = null;
      panel.replaceChildren();
      panel.hidden = true;
    } };
  }
  return { attach, compare, closes, identity, load };
});
