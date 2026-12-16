/* Same-market small multiples. The original chart owns studies, drawings and
   replay. Companion panes only display real price records. */
(function (root, factory) {
  'use strict';
  const api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ChartGrid = api;
})(typeof window === 'undefined' ? globalThis : window, function (root) {
  'use strict';

  // Share both pending and successful reads with the return-comparison view.
  // No persistent cache, job submission, or cross-page state.
  function cachedRead(load, identity) {
    const pool = new Map();
    return item => {
      const key = identity(item.type, item.code);
      const existing = pool.get(key);
      if (existing && existing.until > Date.now()) return existing.promise;
      const entry = { until: Date.now() + 300000 };
      entry.promise = Promise.resolve().then(() => load(item)).catch(error => {
        if (pool.get(key) === entry) pool.delete(key);
        throw error;
      });
      pool.set(key, entry);
      if (pool.size > 10) pool.delete(pool.keys().next().value);
      return entry.promise;
    };
  }

  // Clip before aggregation. A monthly candle at a mid-month replay cursor
  // may include only the daily observations already visible at that instant.
  function prepare(daily, frequency, cutoff, aggregate) {
    const rows = aggregate(daily.filter(row => !cutoff || row.date <= cutoff), frequency);
    const candles = rows.length > 0 && rows.every(r => r.open != null && r.high != null && r.low != null);
    const points = rows.map(r => candles
      ? { time:r.date, open:r.open, high:r.high, low:r.low, close:r.close }
      : { time:r.date, value:r.close });
    return { candles, points, days:rows.map(r => r.date), byDay:new Map(rows.map(r => [r.date, r])) };
  }

  function lower(days, target) {
    let a = 0, b = days.length;
    while (a < b) {
      const i = (a + b) >>> 1;
      if (days[i] < target) a = i + 1;
      else b = i;
    }
    return a;
  }
  // Never copy logical indices across assets: IPO dates, missing sessions and
  // trading halts shift those indices. Do not map a non-overlapping viewport.
  function dateRange(from, to, range) {
    if (!range || !from.length || !to.length) return null;
    const start = Math.max(0, Math.ceil(range.from));
    const end = Math.min(from.length - 1, Math.floor(range.to));
    if (end < start) return null;
    const first = lower(to, from[start]);
    const atEnd = lower(to, from[end]);
    const last = to[atEnd] === from[end] ? atEnd : atEnd - 1;
    if (last < first) return null;
    const extraLeft = range.from - start, extraRight = range.to - end;
    const left = first + extraLeft, right = last + extraRight;
    return { from:left, to:Math.max(left + 1, right) };
  }
  function attach({ adapter, panel, peers, entries, mainKey, cn, identity, read, onOverlay }) {
    const doc = root.document, $ = id => doc.getElementById(id);
    const host = $('chart-grid'), primary = $('chart-host'), overlay = $('cc-overlay');
    if (!host || !primary || !root.ChartTimeline) return;
    const lib = root.LPPLLwc.LightweightCharts;
    const marker = doc.createComment('comparison controls');
    panel.before(marker);
    const controls = doc.createElement('div');
    controls.id = 'cg-layout';
    controls.setAttribute('role', 'group');
    controls.setAttribute('aria-label', '图表布局');
    controls.innerHTML = '<button type="button" data-layout="0" aria-pressed="true">同轴对比</button>' +
      [1,2,4].map(n => '<button type="button" data-layout="' + n + '" aria-pressed="false">' +
        '<span aria-hidden="true">' + '<i></i>'.repeat(n) + '</span>' + n + ' 图</button>').join('');
    const buttons = [...controls.querySelectorAll('button')];
    if (!cn && peers.length < 3) {
      buttons[3].disabled = true;
      buttons[3].title = '同市场可用标的不足四个';
    }
    $('cc-title').before(controls);
    const hint = doc.createElement('p');
    hint.id = 'cg-hint';
    hint.hidden = true;
    panel.append(hint);
    const main = doc.createElement('div');
    main.className = 'cg-main';
    main.innerHTML = '<div class="cg-label"><strong></strong><span>主图</span></div><div class="cg-reading"></div>';
    primary.before(main);
    main.append(primary);
    const mainReadout = main.querySelector('.cg-reading');
    let mode = 0, visible = false, active = 0, frequency = 'd', cutoff = '';
    let mainDays = [], mainByDay = new Map(), frame = 0, syncing = false, driver = null, cursorDay = '';
    const slots = [], panes = [];
    // Only level charts share the preference. Percent-return overlays
    // and oscillator panes may contain zero or negative values.
    let logPrice=!!root.ChartScale?.isLog();
    const modes=lib.PriceScaleMode || {Normal:0,Logarithmic:1};
    const priceMode=()=>logPrice?modes.Logarithmic:modes.Normal;
    const removeLog=adapter.on('logPrice', on=>{
      logPrice=on;
      for (const pane of panes) pane.chart?.priceScale('right').applyOptions({mode:priceMode()});
    });
    const mainAxis = adapter.drawingTarget().chart.timeScale();
    const itemOf = s => ({ code:s.sym, name:s.name, market:s.market, type:s.kind });
    const keyOf = s => s && identity(s.type, s.code);
    const available = item => keyOf(item) !== mainKey && !slots.slice(0, active).some(other => keyOf(other) === keyOf(item));
    const price = number => number.toLocaleString('zh-CN', { maximumFractionDigits:3 });
    function latestDay() {
      return cutoff && cutoff < mainDays.at(-1) ? cutoff : mainDays.at(-1);
    }
    function reading(node, map, day) {
      const point = map.get(day);
      node.textContent = !day ? '' : !point ? day + ' · 当日无行情' : day + ' · 收 ' + price(point.close) +
        (point.open == null ? '' : ' · 开 ' + price(point.open) + ' 高 ' + price(point.high) + ' 低 ' + price(point.low));
    }
    function cursor(origin, day) {
      if (!active || syncing) return;
      syncing = true;
      try {
        if (day && cutoff && day > cutoff) day = '';
        cursorDay = day || '';
        if (origin) {
          const target = adapter.drawingTarget(), match = mainByDay.get(day);
          if (match) target.chart.setCrosshairPosition(match.close, day, target.series);
          else target.chart.clearCrosshairPosition();
        }
        reading(mainReadout, mainByDay, day || latestDay());
        for (const pane of panes) {
          if (!pane.data || !pane.chart || pane.plot.hidden) continue;
          const match = pane.data.byDay.get(day);
          reading(pane.readout, pane.data.byDay, day || latestDay());
          if (origin === pane) continue;
          if (match) pane.chart.setCrosshairPosition(match.close, day, pane.series);
          else pane.chart.clearCrosshairPosition();
        }
      } finally { syncing = false; }
    }

    function syncRanges() {
      frame = 0;
      if (!active) return;
      const view = adapter.getVisibleRange();
      if (!view) return;
      for (const pane of panes) {
        if (!pane.chart || !pane.data || pane === driver) continue;
        const range = dateRange(mainDays, pane.data.days, view);
        pane.cover.hidden = !!range;
        if (!range) {
          pane.cover.textContent = '当前可见日期内没有行情，请调整主图范围。';
          continue;
        }
        const axis = pane.chart.timeScale(), prior = axis.getVisibleLogicalRange();
        if (prior && Math.abs(prior.from - range.from) < .02 && Math.abs(prior.to - range.to) < .02) continue;
        axis.setVisibleLogicalRange(range);
      }
    }
    function schedule() {
      if (active && !frame) frame = root.requestAnimationFrame(syncRanges);
    }
    function mount(pane) {
      const chart = lib.createChart(pane.plot, {
        autoSize:true, layout:{ attributionLogo:true, textColor:'#496177', fontSize:11 },
        grid:{ vertLines:{color:'#f2f6f9'}, horzLines:{color:'#e6eef5'} },
        crosshair:{mode:lib.CrosshairMode.Normal},
        timeScale:{borderColor:'#dde7ef'}, rightPriceScale:{borderColor:'#dde7ef',mode:priceMode()},
        handleScroll:{vertTouchDrag:false}
      });
      chart.subscribeCrosshairMove(event => cursor(pane, typeof event.time === 'string' ? event.time : ''));
      const axis = chart.timeScale();
      // Only an explicit gesture drives the master axis. setData, auto-sizing
      // and programmatic sibling updates must never drive another feedback loop.
      axis.subscribeVisibleLogicalRangeChange(range => {
        if (!active || !pane.data || driver !== pane) return;
        const mapped = dateRange(pane.data.days, mainDays, range);
        if (mapped) adapter.setVisibleRange(mapped);
      });
      return chart;
    }
    function message(pane, text, allowRetry) {
      pane.data = null;
      pane.plot.hidden = true;
      pane.cover.hidden = false;
      pane.cover.textContent = text;
      pane.readout.textContent = '';
      pane.source.textContent = '';
      if (allowRetry) {
        const retry = doc.createElement('button');
        retry.type = 'button';
        retry.textContent = '重新读取';
        retry.onclick = () => change(pane, slots[pane.index]);
        pane.cover.append(retry);
      }
    }
    function paint(pane) {
      if (!pane.result) return;
      const data = prepare(pane.result.daily, frequency, cutoff, root.ChartTimeline.aggregate);
      if (!data.days.length) {
        message(pane, '此截止日前没有可用行情。');
        return;
      }
      pane.plot.hidden = false;
      pane.cover.hidden = true;
      pane.data = data;
      if (!pane.chart) pane.chart = mount(pane);
      if (!pane.series || pane.candles !== data.candles) {
        if (pane.series) pane.chart.removeSeries(pane.series);
        pane.candles = data.candles;
        pane.series = data.candles ? pane.chart.addSeries(lib.CandlestickSeries, {
          upColor:'#c43448', downColor:'#078569', wickUpColor:'#c43448', wickDownColor:'#078569', borderVisible:false
        }) : pane.chart.addSeries(lib.LineSeries, {color:'#075ca8', lineWidth:2});
      }
      pane.series.setData(data.points);
      pane.source.textContent = (data.candles ? 'K 线' : '仅收盘线 · 开高低不完整') + ' · ' + pane.result.source;
      reading(pane.readout, data.byDay, latestDay());
      schedule();
      if (cursorDay) cursor(null, cursorDay);
    }

    async function change(pane, item) {
      if (!item) return;
      const duplicate = keyOf(item) === mainKey || slots.slice(0, active).some((s, i) => i !== pane.index && keyOf(s) === keyOf(item));
      if (duplicate) { pane.feedback.textContent = '该标的已在分屏中。'; return; }
      const serial = ++pane.serial;
      pane.feedback.textContent = '';
      slots[pane.index] = item;
      pane.result = null;
      pane.code.hidden = !(cn && item.type === 'stock');
      pane.title.hidden = pane.code.hidden;
      pane.submit.hidden = pane.code.hidden;
      pane.picker.value = pane.code.hidden ? item.code : 'stock';
      pane.code.value = pane.code.hidden ? '' : item.code;
      pane.title.textContent = item.name;
      message(pane, '正在读取行情…');
      try {
        const result = await read(item);
        if (pane.serial !== serial) return;
        pane.title.textContent = result.name + ' · ' + item.code;
        pane.result = result;
        paint(pane);
      } catch {
        if (pane.serial === serial) message(pane, '此标的暂无可核对的行情。', true);
      }
    }

    function createPane(index) {
      const cell = doc.createElement('section');
      cell.className = 'cg-peer';
      cell.dataset.aiExclude = '';
      cell.setAttribute('aria-label', '分屏 ' + (index + 2));
      cell.innerHTML = '<form class="cg-select"><select aria-label="第 ' + (index + 2) + ' 图标的"></select>' +
        '<input type="text" aria-label="第 ' + (index + 2) + ' 图股票代码" placeholder="六位代码" inputmode="numeric" maxlength="6" hidden>' +
        '<button type="submit" hidden>切换</button></form><div class="cg-feedback" role="status"></div>' +
        '<strong class="cg-symbol"></strong><div class="cg-reading"></div>' +
        '<div class="cg-canvas"><div class="cg-plot"></div><div class="cg-cover" role="status"></div></div>' +
        '<div class="cg-source"></div>';
      host.append(cell);
      const find = selector => cell.querySelector(selector);
      const pane = { cell, index, serial:0, picker:find('select'), code:find('input'), submit:find('button'),
        plot:find('.cg-plot'), cover:find('.cg-cover'), title:find('strong'), feedback:find('.cg-feedback'),
        readout:find('.cg-reading'), source:find('.cg-source') };
      for (const s of peers) pane.picker.add(new Option(s.name + ' · ' + s.sym, s.sym));
      if (cn) pane.picker.add(new Option('A 股代码', 'stock'));
      pane.picker.onchange = () => {
        if (pane.picker.value === 'stock') {
          pane.code.hidden = pane.submit.hidden = false;
          // The previous chart remains visible until a valid new code is submitted.
          pane.title.hidden = false;
          pane.code.focus();
          return;
        }
        const item = itemOf(peers.find(s => s.sym === pane.picker.value));
        if (!available(item) && keyOf(item) !== keyOf(slots[index])) {
          pane.feedback.textContent = '该标的已在分屏中。';
          pane.picker.value = cn && slots[index]?.type === 'stock' ? 'stock' : slots[index]?.code || '';
          return;
        }
        change(pane, item);
      };
      find('form').onsubmit = event => {
        event.preventDefault();
        const ticker = pane.code.value.trim();
        if (!cn || pane.picker.value !== 'stock') return;
        if (!/^(?:60|68|00|30|43|83|87|92)\d{4}$/.test(ticker)) {
          pane.feedback.textContent = '请输入六位 A 股股票代码。'; return;
        }
        change(pane, { type:'stock', code:ticker, name:ticker, market:'cn' });
      };
      function start() {
        driver = pane;
        clearTimeout(pane.timer);
      }
      function stop() {
        clearTimeout(pane.timer);
        pane.timer = setTimeout(() => {
          if (driver === pane) { driver = null; schedule(); }
        }, 240);
      }
      pane.plot.addEventListener('wheel', () => { start(); stop(); }, { capture:true, passive:true });
      pane.plot.addEventListener('pointerdown', event => {
        start();
        if (pane.plot.setPointerCapture && event.pointerType === 'mouse') pane.plot.setPointerCapture(event.pointerId);
      }, true);
      for (const name of ['pointerup','pointercancel','lostpointercapture']) pane.plot.addEventListener(name, stop, true);
      return pane;
    }

    function layout() {
      const count = visible && mode >= 2 ? mode - 1 : 0;
      if (count === active) return;
      const previous = active;
      const view = adapter.getVisibleRange();
      active = count;
      driver = null;
      cursorDay = '';
      if (active) {
        host.dataset.layout = String(active + 1);
        host.before(panel);
      } else {
        delete host.dataset.layout;
        marker.after(panel);
      }
      while (panes.length > count) {
        const pane = panes.pop();
        pane.serial++;
        clearTimeout(pane.timer);
        pane.chart?.remove();
        pane.cell.remove();
      }
      for (let i = previous; i < active; ++i) {
        const pane = createPane(i);
        panes.push(pane);
        const candidates = [slots[i], ...entries, ...peers.map(itemOf)].filter(Boolean);
        slots[i] = null;
        const item = candidates.find(available);
        if (item) change(pane, item);
        else message(pane, '输入股票代码添加标的。');
      }
      if (active) {
        main.querySelector('strong').textContent = $('asset-name')?.textContent || mainKey;
        reading(mainReadout, mainByDay, latestDay());
      }
      const sourceDays = mainDays;
      if (view && ['d','w','m'].includes(frequency)) root.requestAnimationFrame(() => {
        if (sourceDays === mainDays && active === count) adapter.setVisibleRange(view);
      });
      schedule();
    }
    function describe() {
      hint.textContent = mode === 1 ? '单图显示主标的。' :
        '同市场 · 拖动或缩放任一图联动日期。无对应交易日时不补价。' +
        (cutoff ? '对照用现版行情截至 ' + cutoff + '，非当时封存。' : '');
    }
    controls.onclick = event => {
      const button = event.target.closest('[data-layout]');
      if (!button || button.disabled) return;
      mode = Number(button.dataset.layout);
      for (const node of buttons) node.setAttribute('aria-pressed', String(node === button));
      overlay.hidden = !!mode;
      $('cc-window').hidden = !!mode;
      $('cc-title').hidden = !!mode;
      hint.hidden = !mode;
      describe();
      layout();
      if (!mode) onOverlay();
      panel.scrollIntoView({block:'nearest'});
      button.focus({preventScroll:true});
    };
    const removeCursor = adapter.on('crosshair', event => cursor(null, event?.date));
    mainAxis.subscribeVisibleLogicalRangeChange(schedule);
    return {
      show(value) { visible = value; layout(); },
      update(bars, nextFrequency, limit) {
        frequency = nextFrequency;
        cutoff = limit;
        mainDays = bars.map(b => b.time);
        mainByDay = new Map(bars.map(b => [b.time, b]));
        cursorDay = '';
        driver = null;
        if (active && mainDays.length && ['d','w','m'].includes(frequency)) {
          main.querySelector('strong').textContent = $('asset-name')?.textContent || mainKey;
          describe();
          reading(mainReadout, mainByDay, latestDay());
          for (const pane of panes) paint(pane);
        }
      },
      destroy() {
        visible = false;
        layout();
        removeCursor();
        removeLog();
        mainAxis.unsubscribeVisibleLogicalRangeChange(schedule);
        if (frame) root.cancelAnimationFrame(frame);
        main.before(primary);
        main.remove();
        marker.remove();
      }
    };
  }
  return { attach, cachedRead, prepare, dateRange };
});
