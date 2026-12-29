/* Chart-only display state. Never sent to the model or persisted with an analysis. */
(function (root) {
  'use strict';
  const math = root.ChartIndicators;
  const tvMath = () => root.ChartTvStudies || null;
  const key = 'lppl.chart.studies.v1';
  const ma = [5, 10, 20, 60, 120, 250];
  const palette = ['#1666ba', '#a65309', '#8045ab', '#087578', '#a34467', '#55667b'];
  const overlays = ['ma', 'ema', 'boll', 'kalman', 'penumbra', 'demark', 'cycles'];
  const panels = ['volume', 'macd', 'rsi', 'kdj', 'atr', 'obv'];
  const titles = {
    volume:'成交量', macd:'MACD', rsi:'RSI', kdj:'KDJ', atr:'ATR', obv:'OBV',
    kalman:'Kalman', penumbra:'流动性', demark:'TD 9-13', cycles:'周期投射'
  };
  const fields = {
    bollPeriod:'BOLL 周期', bollStd:'标准差倍数', macdFast:'MACD 快线', macdSlow:'慢线',
    macdSignal:'信号线', rsiPeriod:'RSI 周期', kdjPeriod:'KDJ 周期', atrPeriod:'ATR 周期'
  };
  const templateKey = 'lppl.chart.templates.v1';
  function clean(raw) {
    const s = raw || {};
    const periods = ma.filter(n => Array.isArray(s.ma) && s.ma.includes(n));
    const filtered = Array.isArray(s.panels) ? [...new Set(s.panels.filter(id => panels.includes(id)))] : [];
    const selected = filtered.length || (Array.isArray(s.panels) && !s.panels.length)
      ? filtered : [panels.includes(s.panel) ? s.panel : 'volume'];
    const multi = s.multi === true;
    const minute = Array.isArray(s.minute) ? [...new Set(s.minute.filter(id => panels.includes(id) && id !== 'obv'))] : [];
    return {
      visible:Array.isArray(s.visible) ? [...new Set(s.visible.filter(k => overlays.includes(k)))] : ['ma'],
      ma:periods.length ? periods : [5,10,20],
      multi, panel:selected[0], panels:selected.slice(0,multi ? 3 : 1),
      minute:Array.isArray(s.minute) ? minute.slice(0,multi ? 2 : 1) : null,
      params:math.normalize(s.params)
    };
  }
  function stored(name) {
    try { return JSON.parse(root.localStorage.getItem(name)); } catch (_) { return null; }
  }
  function templates() {
    const items = stored(templateKey), result = new Map();
    if (Array.isArray(items)) for (const item of items.slice(0,8)) {
      const name = typeof item?.name === 'string' && item.name.trim();
      if (!name || name.length > 24 || !Array.isArray(item.layout?.panels) ||
          (item.layout.panels.length && !item.layout.panels.some(id => panels.includes(id)))) continue;
      result.set(name,clean(item.layout));
    }
    return result;
  }
  function supported(source, id) {
    return !(source.closeOnly && ['atr','kdj'].includes(id)) && !(source.intraday && id === 'obv');
  }
  function activePanels(state, source) {
    const ids = source.intraday && state.minute || state.panels;
    const usable = ids.filter(id => supported(source,id)).slice(0,source.intraday ? 2 : 3);
    // A deliberate empty selection hides all optional panes. Unsupported saved
    // studies temporarily fall back to volume without destroying the original list.
    if (!usable.length && ids.length && !source.intraday) usable.push('volume');
    if (source.intraday) usable.splice(1,0,'nativeObv');
    return usable;
  }
  function price(n) {
    if (!Number.isFinite(n)) return '—';
    return n.toFixed(n !== 0 && Math.abs(n) < 10 ? 3 : 2);
  }
  function quantity(n) {
    if (!Number.isFinite(n)) return '—';
    if (Math.abs(n) >= 1e8) return (n / 1e8).toFixed(2) + '亿';
    return Math.abs(n) >= 1e4 ? (n / 1e4).toFixed(2) + '万' : String(Math.round(n));
  }
  function isCnStock(src) {
    if (!src || src.assetType === 'index') return false;
    if (src.market === 'cn' && src.assetType === 'stock') return true;
    const c = String(src.code || '').toLowerCase();
    return /^(?:sh6|sz0|sz3|bj[489])\d{5}$/.test(c) || /^(?:60|68|00|30)\d{4}$/.test(c);
  }
  function formatVol(n, cnStock) {
    const base = quantity(n);
    return base === '—' ? '—' : (cnStock ? base + '手' : base);
  }
  function turnoverForBar(src, bar, i) {
    if (!src || !bar || src.frequency !== 'd' || !isCnStock(src) || !src.quoteMeta) return null;
    const qm = src.quoteMeta;
    if (i === src.bars.length - 1 && Number.isFinite(qm.turnover_pct) && qm.turnover_pct >= 0) {
      return { text: '换手 ' + qm.turnover_pct.toFixed(2) + '%', exact: true };
    }
    if (Number.isFinite(qm.float_cap_yi) && qm.float_cap_yi > 0 && Number.isFinite(bar.volume)) {
      const refPx = Number.isFinite(qm.price) && qm.price > 0 ? qm.price : src.bars.at(-1)?.close;
      if (Number.isFinite(refPx) && refPx > 0) {
        const floatLots = (qm.float_cap_yi * 1e8 / refPx) / 100;
        if (floatLots > 0) {
          return { text: '换手(估) ' + ((bar.volume / floatLots) * 100).toFixed(2) + '%', exact: false };
        }
      }
    }
    return null;
  }

  function createVolumeMaPrimitive(chart, volumeSeries, bars, volExtras) {
    const views = [{
      zOrder() { return 'top'; },
      renderer() {
        return {
          draw(target) {
            if (!bars || !bars.length || !volExtras) return;
            target.useBitmapCoordinateSpace(scope => {
              const range = chart.timeScale().getVisibleLogicalRange();
              const start = range && Number.isFinite(range.from) ? Math.max(0, Math.floor(range.from) - 1) : 0;
              const end = range && Number.isFinite(range.to) ? Math.min(bars.length - 1, Math.ceil(range.to) + 1) : bars.length - 1;
              if (start > end) return;
              const ctx = scope.context;
              const rx = scope.horizontalPixelRatio;
              const ry = scope.verticalPixelRatio;
              const lines = [
                { arr: volExtras.volMa5, color: '#d97706' },
                { arr: volExtras.volMa10, color: '#2563eb' },
              ];
              ctx.save();
              ctx.lineWidth = Math.max(1, 1.35 * rx);
              ctx.lineJoin = 'round';
              for (const line of lines) {
                if (!Array.isArray(line.arr)) continue;
                ctx.beginPath();
                ctx.strokeStyle = line.color;
                let drawing = false;
                for (let i = start; i <= end; i++) {
                  const v = line.arr[i];
                  if (!Number.isFinite(v)) { drawing = false; continue; }
                  const xCss = chart.timeScale().timeToCoordinate(bars[i].time);
                  const yCss = volumeSeries.priceToCoordinate(v);
                  if (xCss == null || yCss == null || !Number.isFinite(xCss) || !Number.isFinite(yCss)) {
                    drawing = false;
                    continue;
                  }
                  const x = xCss * rx, y = yCss * ry;
                  if (!drawing) { ctx.moveTo(x, y); drawing = true; }
                  else ctx.lineTo(x, y);
                }
                ctx.stroke();
              }
              ctx.restore();
            });
          },
        };
      },
    }];
    return {
      paneViews() { return views; },
      updateAllViews() {},
      attached(params) { params.requestUpdate && params.requestUpdate(); },
      detached() {},
    };
  }

  function createTvAnnotationsPrimitive(chart, priceSeries, bars, tvData, visibleSet) {
    const views = [{
      zOrder() { return 'top'; },
      renderer() {
        return {
          draw(target) {
            if (!bars || !bars.length || !tvData) return;
            target.useBitmapCoordinateSpace(scope => {
              const range = chart.timeScale().getVisibleLogicalRange();
              const start = range && Number.isFinite(range.from) ? Math.max(0, Math.floor(range.from) - 2) : 0;
              const end = range && Number.isFinite(range.to) ? Math.min(bars.length - 1, Math.ceil(range.to) + 2) : bars.length - 1;
              if (start > end) return;
              const ctx = scope.context;
              const rx = scope.horizontalPixelRatio;
              const ry = scope.verticalPixelRatio;
              const W = scope.bitmapSize.width;
              const H = scope.bitmapSize.height;
              const timeToX = t => {
                const c = chart.timeScale().timeToCoordinate(t);
                return c == null || !Number.isFinite(c) ? null : c * rx;
              };
              const pxToY = p => {
                const c = priceSeries.priceToCoordinate(p);
                return c == null || !Number.isFinite(c) ? null : c * ry;
              };
              const drawTag = (x, y, text, color, above) => {
                const fontPx = Math.round(10 * ry);
                ctx.font = '700 ' + fontPx + 'px ui-sans-serif, system-ui, sans-serif';
                ctx.textAlign = 'center';
                ctx.textBaseline = 'middle';
                const tw = ctx.measureText(text).width;
                const pw = tw + 6 * rx, ph = fontPx + 4 * ry;
                const ty = above ? Math.max(ph / 2 + 2 * ry, y - 11 * ry) : Math.min(H - ph / 2 - 2 * ry, y + 11 * ry);
                const tx = Math.max(pw / 2 + 2 * rx, Math.min(W - pw / 2 - 2 * rx, x));
                ctx.fillStyle = 'rgba(255,255,255,0.9)';
                ctx.fillRect(tx - pw / 2, ty - ph / 2, pw, ph);
                ctx.strokeStyle = color;
                ctx.lineWidth = Math.max(1, 0.9 * rx);
                ctx.strokeRect(tx - pw / 2, ty - ph / 2, pw, ph);
                ctx.fillStyle = color;
                ctx.fillText(text, tx, ty);
              };

              ctx.save();
              // 1. Eliades Cycle Price Projection boxes
              if (visibleSet.has('cycles') && tvData.cycles && Array.isArray(tvData.cycles.boxes)) {
                const recentBoxes = tvData.cycles.boxes.filter(b => b.endIndex >= start && b.startIndex <= end).slice(-6);
                for (const box of recentBoxes) {
                  const x1 = timeToX(bars[Math.max(0, box.startIndex)].time);
                  const x2Raw = timeToX(bars[Math.min(bars.length - 1, box.endIndex)].time);
                  const yHi = pxToY(box.high), yLo = pxToY(box.low);
                  if (x1 == null || yHi == null || yLo == null) continue;
                  const x2 = x2Raw != null ? Math.max(x2Raw, x1 + 26 * rx) : Math.min(W - 4 * rx, x1 + 60 * rx);
                  const topY = Math.min(yHi, yLo), boxH = Math.max(4 * ry, Math.abs(yLo - yHi));
                  const isUp = box.direction === 'up';
                  ctx.fillStyle = isUp ? 'rgba(214,48,58,0.09)' : 'rgba(17,132,90,0.09)';
                  ctx.fillRect(x1, topY, x2 - x1, boxH);
                  ctx.strokeStyle = isUp ? 'rgba(214,48,58,0.65)' : 'rgba(17,132,90,0.65)';
                  ctx.lineWidth = Math.max(1, rx);
                  ctx.setLineDash([4 * rx, 3 * rx]);
                  ctx.strokeRect(x1, topY, x2 - x1, boxH);
                  ctx.setLineDash([]);
                  const fontPx = Math.round(9.5 * ry);
                  ctx.font = '600 ' + fontPx + 'px ui-sans-serif, system-ui, sans-serif';
                  ctx.textAlign = 'left';
                  ctx.textBaseline = 'bottom';
                  ctx.fillStyle = isUp ? '#b91c1c' : '#0f766e';
                  ctx.fillText(box.label, x1 + 3 * rx, Math.max(fontPx + 2 * ry, topY - 2 * ry));
                }
              }

              // 2. DeMARK 9-13 (TDST lines + 9 / P9 / 13 exhaustion tags)
              if (visibleSet.has('demark') && tvData.demark) {
                const dm = tvData.demark;
                const drawLevelSeries = (arr, color, prefix) => {
                  let lastVal = null;
                  ctx.strokeStyle = color;
                  ctx.lineWidth = Math.max(1, rx);
                  ctx.setLineDash([3 * rx, 3 * rx]);
                  ctx.beginPath();
                  let drawing = false;
                  for (let i = start; i <= end; i++) {
                    const v = arr[i];
                    if (!Number.isFinite(v)) { drawing = false; continue; }
                    const x = timeToX(bars[i].time), y = pxToY(v);
                    if (x == null || y == null) { drawing = false; continue; }
                    if (lastVal !== null && Math.abs(v - lastVal) > 1e-9) {
                      ctx.stroke();
                      ctx.beginPath();
                      drawing = false;
                    }
                    if (!drawing) { ctx.moveTo(x, y); drawing = true; }
                    else ctx.lineTo(x, y);
                    lastVal = v;
                  }
                  ctx.stroke();
                  ctx.setLineDash([]);
                  if (Number.isFinite(arr[end])) {
                    const y = pxToY(arr[end]);
                    if (y != null && y > 10 * ry && y < H - 10 * ry) {
                      ctx.font = '600 ' + Math.round(9.5 * ry) + 'px ui-sans-serif, system-ui, sans-serif';
                      ctx.textAlign = 'right';
                      ctx.textBaseline = 'bottom';
                      ctx.fillStyle = color;
                      ctx.fillText(prefix + ' ' + price(arr[end]), W - 6 * rx, y - 2 * ry);
                    }
                  }
                };
                drawLevelSeries(dm.tdstResistance, 'rgba(185,28,28,0.55)', 'TDST阻');
                drawLevelSeries(dm.tdstSupport, 'rgba(15,118,110,0.55)', 'TDST撑');
                for (const m of dm.marks) {
                  if (m.index < start || m.index > end) continue;
                  const x = timeToX(bars[m.index].time);
                  const y = pxToY(m.price);
                  if (x == null || y == null) continue;
                  drawTag(x, y, m.text, m.side === 'buy' ? '#c81e1e' : '#047857', m.side === 'sell');
                }
              }

              // 3. Penumbra: Liquidity Sweep, Spring & Double Top + Invalidation ticks
              if (visibleSet.has('penumbra') && tvData.penumbra) {
                const pn = tvData.penumbra;
                const drawPool = (arr, color) => {
                  let lastVal = null;
                  ctx.strokeStyle = color;
                  ctx.lineWidth = Math.max(1, 0.9 * rx);
                  ctx.setLineDash([2 * rx, 3 * rx]);
                  ctx.beginPath();
                  let drawing = false;
                  for (let i = start; i <= end; i++) {
                    const v = arr[i];
                    if (!Number.isFinite(v)) { drawing = false; continue; }
                    const x = timeToX(bars[i].time), y = pxToY(v);
                    if (x == null || y == null) { drawing = false; continue; }
                    if (lastVal !== null && Math.abs(v - lastVal) > 1e-9) {
                      ctx.stroke();
                      ctx.beginPath();
                      drawing = false;
                    }
                    if (!drawing) { ctx.moveTo(x, y); drawing = true; }
                    else ctx.lineTo(x, y);
                    lastVal = v;
                  }
                  ctx.stroke();
                  ctx.setLineDash([]);
                };
                drawPool(pn.support, 'rgba(14,116,144,0.48)');
                drawPool(pn.resistance, 'rgba(190,18,60,0.48)');
                for (const ev of pn.events) {
                  if (ev.index < start || ev.index > end) continue;
                  const x = timeToX(bars[ev.index].time);
                  const y = pxToY(ev.invalidation);
                  if (x == null || y == null) continue;
                  const color = ev.side === 'buy' ? '#d6303a' : '#0f766e';
                  // Short invalidation tick at sweep extreme
                  ctx.strokeStyle = color;
                  ctx.lineWidth = Math.max(1.2, 1.5 * rx);
                  ctx.beginPath();
                  ctx.moveTo(x - 10 * rx, y);
                  ctx.lineTo(x + 14 * rx, y);
                  ctx.stroke();
                  drawTag(x, y, (ev.side === 'buy' ? '▲ ' : '▼ ') + ev.label, color, ev.side === 'sell');
                }
              }
              ctx.restore();
            });
          },
        };
      },
    }];
    return {
      paneViews() { return views; },
      updateAllViews() {},
      attached(params) { params.requestUpdate && params.requestUpdate(); },
      detached() {},
    };
  }

  // Draft changes stay in the dialog until Apply. Favorites are a personal
  // preference, independent of both the symbol and the saved chart templates.
  function indicatorCenter(form, state, boxes) {
    const favoriteKey = 'lppl.chart.favorites.v1';
    const labels = {
      ma:'简单移动平均线', ema:'指数移动平均线', boll:'布林带',
      kalman:'Kalman 速度趋势通道', penumbra:'Penumbra 流动性、Spring 与双顶',
      demark:'DeMARK 9-13 (TD 序列与倒计时)', cycles:'Eliades / Hurst 周期投射',
      volume:'成交量 VOL（含 MA5 / MA10 / 换手）', macd:'平滑异同移动平均线', rsi:'相对强弱指数',
      kdj:'随机指标', atr:'平均真实波幅', obv:'能量潮'
    };
    const aliases = {boll:'布林线 波动 通道', kalman:'卡尔曼 速度 趋势 QuantAlgo',
      penumbra:'流动性 扫单 Spring 威科夫 双顶 ProEA', demark:'九转 十三转 迪马克 衰竭 Sequential TD',
      cycles:'周期 投射 偏移均线 Hurst Eliades StockMarketCycles',
      macd:'指数平滑异同均线 DIF DEA 柱',
      kdj:'随机摆动', atr:'波动 真实区间', obv:'累积成交量 量价'};
    const field = {boll:'bollPeriod',macd:'macdFast',rsi:'rsiPeriod',kdj:'kdjPeriod',atr:'atrPeriod'};
    const $ = id => document.getElementById(id);
    const opening = $('studio-settings');
    opening.title = '指标中心';
    opening.setAttribute('aria-label','指标中心');
    opening.append('指标');
    $('study-title').textContent = '指标中心';
    $('study-reset').textContent = '恢复默认参数';
    const wrap = document.createElement('div');
    wrap.id = 'indicator-center';
    wrap.innerHTML = `
      <section aria-label="指标列表">
        <input id="indicator-search" type="search" placeholder="搜索名称或缩写，如 布林带、RSI" aria-label="搜索指标" autocomplete="off">
        <div id="indicator-tabs" role="group" aria-label="筛选指标">
          <button type="button" data-filter="all">全部</button>
          <button type="button" data-filter="favorites">收藏</button>
          <button type="button" data-filter="shown">已显示</button>
          <button type="button" id="indicator-jump">参数 ↓</button>
        </div>
        <p id="indicator-hint" role="status"></p>
        <div id="indicator-list"></div>
      </section>
      <section id="indicator-params" aria-labelledby="indicator-param-heading">
        <h4 id="indicator-param-heading">参数设置</h4>
      </section>`;
    form.querySelector('header').after(wrap);
    $('indicator-params').append(form.querySelector('fieldset'),$('study-fields'),form.querySelector('p:not(#indicator-hint)'));
    const list = $('indicator-list'), search = $('indicator-search'), hint = $('indicator-hint');
    const tabs = [...$('indicator-tabs').querySelectorAll('[data-filter]')];
    let main, lower, source, favorites, filter, dragged = null;
    const group = id => overlays.includes(id) ? main : lower;
    const title = id => titles[id] || id.toUpperCase();
    function action(text, name, kind, pressed) {
      const el = document.createElement('button');
      el.type = 'button';
      el.textContent = text;
      el.dataset.action = kind;
      el.title = name;
      el.setAttribute('aria-label',name);
      if (pressed != null) el.setAttribute('aria-pressed',String(pressed));
      return el;
    }
    function row(id) {
      const items = group(id), index = items.indexOf(id), visible = index !== -1;
      const pinned = source.intraday && id === 'obv';
      const item = document.createElement('div'), name = title(id);
      item.dataset.indicator = id;
      item.className = 'indicator-row';
      const favorite = favorites.has(id);
      item.append(action(favorite ? '★':'☆',(favorite ? '取消收藏 ':'收藏 ') + name,'favorite',favorite));
      const focus = field[id] || id === 'ma';
      const info = focus ? action(name,'设置 '+name+' 参数','params') : document.createElement('span');
      info.className = 'indicator-info';
      info.textContent = name;
      const detail = document.createElement('small');
      detail.textContent = pinned ? '分钟图固定显示' : !supported(source,id) ? '缺少高低价' :
        id === 'ema' ? '指数均线 12 / 26' : labels[id];
      info.append(detail);
      item.append(info);
      if (visible && items.length > 1) {
        item.draggable = true;
        const up = action('↑','上移 '+name,'up'), down = action('↓','下移 '+name,'down');
        up.disabled = index === 0;
        down.disabled = index === items.length-1;
        item.append(up,down);
      }
      const shown = visible || pinned;
      const toggle = action(pinned ? '固定' : shown ? '隐藏' : '显示',(shown ? '隐藏 ':'显示 ')+name,'show',shown);
      toggle.disabled = !supported(source,id);
      if (pinned) toggle.setAttribute('aria-label','分钟 OBV 固定显示');
      item.append(toggle);
      return item;
    }
    function render(id, kind) {
      const q = search.value.trim().toLowerCase();
      tabs.forEach(b => b.setAttribute('aria-pressed',String(b.dataset.filter === filter)));
      list.replaceChildren();
      const limit = source.intraday ? 2 : 3;
      hint.textContent = source.intraday ? 'OBV 固定在第二栏，可再选两个副图。' : '最多三个副图。拖动已显示的行或用箭头排序。';
      for (const [label,all,shown] of [['主图',overlays,main],['副图',panels,lower]]) {
        const ordered = shown.concat(all.filter(k => !shown.includes(k)));
        if (source.intraday && all === panels) ordered.splice(1,0,...ordered.splice(ordered.indexOf('obv'),1));
        const selected = ordered.filter(k => (filter !== 'favorites' || favorites.has(k)) &&
          (filter !== 'shown' || shown.includes(k) || (source.intraday && k === 'obv')) &&
          (k+' '+labels[k]+' '+(aliases[k] || '')).toLowerCase().includes(q));
        if (!selected.length) continue;
        const heading = document.createElement('h4');
        heading.textContent = label + (all === panels ? '  '+lower.length+'/'+limit : '');
        list.append(heading,...selected.map(row));
      }
      if (!list.childElementCount) hint.textContent = q ? '没有匹配的指标，试试英文缩写。' :
        filter === 'favorites' ? '点名称旁的星标，收藏常用指标。' : '当前未显示指标。';
      if (id) {
        const target = list.querySelector('[data-indicator="'+id+'"] [data-action="'+kind+'"]:enabled') ||
          list.querySelector('[data-indicator="'+id+'"] [data-action="show"]:enabled') || search;
        target.focus({preventScroll:true});
      }
    }
    function move(id, index, kind) {
      const items = group(id), from = items.indexOf(id);
      if (from < 0 || index < 0 || index >= items.length || from === index) return;
      items.splice(index,0,...items.splice(from,1));
      render(id,kind);
    }
    function edit(id) {
      const input = id === 'ma' ? boxes[0] : form.elements[field[id]];
      input.focus({preventScroll:true});
      input.scrollIntoView({block:'center'});
    }
    $('indicator-jump').addEventListener('click',() => edit('ma'));
    tabs.forEach(tab => tab.addEventListener('click',() => { filter = tab.dataset.filter; render(); }));
    search.addEventListener('input',() => render());
    search.addEventListener('keydown',e => { if (e.key === 'Enter') e.preventDefault(); });
    list.addEventListener('click',event => {
      const button = event.target.closest('[data-action]');
      if (!button || button.disabled) return;
      const kind = button.dataset.action, id = button.closest('[data-indicator]').dataset.indicator;
      const items = group(id), index = items.indexOf(id);
      if (kind === 'params') return edit(id);
      if (kind === 'up' || kind === 'down') return move(id,index+(kind === 'up' ? -1 : 1),kind);
      if (kind === 'favorite') {
        if (favorites.has(id)) favorites.delete(id);
        else favorites.add(id);
      } else if (index >= 0) items.splice(index,1);
      else {
        if (items === lower && lower.length >= (source.intraday ? 2 : 3)) {
          hint.textContent = '副图已满，请先隐藏一个。';
          return;
        }
        items.push(id);
      }
      render(id,kind);
    });
    list.addEventListener('dragstart',e => {
      dragged = e.target.closest('[data-indicator]')?.dataset.indicator;
      if (!dragged || !group(dragged).includes(dragged)) return e.preventDefault();
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain',dragged);
    });
    function dragTarget(e) {
      const candidate = e.target.closest('[data-indicator]');
      return dragged && candidate && group(dragged).includes(candidate.dataset.indicator) ? candidate : null;
    }
    function clearDrag() {
      list.querySelector('[data-drop]')?.removeAttribute('data-drop');
    }
    list.addEventListener('dragover',e => {
      const target = dragTarget(e);
      clearDrag();
      if (!target) return;
      e.preventDefault();
      target.dataset.drop = '';
    });
    list.addEventListener('drop',e => {
      const target = dragTarget(e);
      e.preventDefault();
      clearDrag();
      if (target) move(dragged,group(dragged).indexOf(target.dataset.indicator),'show');
      dragged = null;
    });
    list.addEventListener('dragend',() => { dragged = null; clearDrag(); });
    return {
      start(current) {
        source = current || {};
        main = state.visible.slice();
        lower = activePanels(state,source).filter(id => id !== 'nativeObv');
        const saved = stored(favoriteKey);
        favorites = new Set(Array.isArray(saved) ? saved.filter(k => typeof k === 'string' && Object.hasOwn(labels,k)) : []);
        filter = 'all';
        search.value = '';
        render();
      },
      apply() {
        state.visible = main;
        if (lower.join(',') !== activePanels(state,source).filter(id => id !== 'nativeObv').join(',')) {
          if (lower.length > 1) state.multi = true;
          if (source.intraday) state.minute = lower;
          else { state.panels = lower; state.panel = lower[0]; state.minute = null; }
        }
        try { root.localStorage.setItem(favoriteKey, JSON.stringify([...favorites])); return true; }
        catch (_) { return false; }
      }
    };
  }
  function attach(adapter, publish) {
    const $ = id => document.getElementById(id);
    const chart = adapter.drawingTarget().chart;
    const lib = root.LPPLLwc.LightweightCharts;
    // Reserve one axis width across price, volume and oscillator formats.
    chart.applyOptions({ rightPriceScale:{ minimumWidth:76 }, timeScale:{lockVisibleTimeRangeOnResize:true} });
    const state = clean(stored(key));
    const nativeObv = chart.panes()[2].getSeries()[0];
    const series = new Map();
    const controls = [...$('studio-overlays').querySelectorAll('[data-study]')];
    const picks = [...$('studio-panels').querySelectorAll('[data-panel]')];
    // The controls are moved, never cloned. Keep one set of selections,
    // listeners and keyboard focus targets even when the phone rotates.
    (function arrangeStudyControls() {
      const overlays=$('studio-overlays'), panels=$('studio-panels'), settings=$('studio-settings');
      const bar=overlays.parentElement, card=$('chart-card');
      const strip=document.createElement('div'), opener=document.createElement('div');
      strip.id='study-strip'; strip.className='studio-bar';
      opener.className='studio-controls study-opener';
      let compact=false;
      function placeStudies(width) {
        if (compact===(width<600)) return;
        compact=width<600;
        const active=document.activeElement;
        const restore=[overlays,panels,opener].some(el=>el.contains(active));
        if (compact) {
          opener.append(settings);
          bar.append(opener);
          strip.append(overlays,panels);
          $('chart-grid').after(strip);
        } else {
          overlays.append(settings);
          bar.append(overlays,panels);
          strip.remove();opener.remove();
        }
        if (restore) active.focus({preventScroll:true});
      }
      placeStudies(card.clientWidth);
      if (root.ResizeObserver) new root.ResizeObserver(entries=>placeStudies(entries[0].contentRect.width)).observe(card);
    })();
    let source, values, volExtras = null, tvData = null, dateIndex, lastIndex, specs = [], sub = [], revision = 0;
    let layout = [], lastLayout = null, captionFrame = 0;
    let volMaPrimitive = null, volMaOwner = null, tvPrimitive = null, tvOwner = null;
    function detachPrimitives() {
      if (volMaPrimitive && volMaOwner) {
        try { volMaOwner.detachPrimitive(volMaPrimitive); } catch (_) { /* noop */ }
      }
      if (tvPrimitive && tvOwner) {
        try { tvOwner.detachPrimitive(tvPrimitive); } catch (_) { /* noop */ }
      }
      volMaPrimitive = volMaOwner = tvPrimitive = tvOwner = null;
    }
    function syncPrimitives() {
      detachPrimitives();
      if (!source || !source.bars.length) return;
      const volSlot = layout.indexOf('volume');
      if (volSlot >= 0 && volExtras) {
        const owner = volSlot === 0 ? source.volume : series.get('relocatedVolume')?.line;
        if (owner && typeof owner.attachPrimitive === 'function') {
          volMaPrimitive = createVolumeMaPrimitive(chart, owner, source.bars, volExtras);
          volMaOwner = owner;
          owner.attachPrimitive(volMaPrimitive);
        }
      }
      const needTv = tvData && !source.closeOnly && ['demark', 'penumbra', 'cycles'].some(id => state.visible.includes(id));
      const priceSeries = adapter.drawingTarget()?.series;
      if (needTv && priceSeries && typeof priceSeries.attachPrimitive === 'function') {
        tvPrimitive = createTvAnnotationsPrimitive(chart, priceSeries, source.bars, tvData, new Set(state.visible));
        tvOwner = priceSeries;
        priceSeries.attachPrimitive(tvPrimitive);
      }
    }
    function clearPaneLegends() {
      chart.panes().forEach(pane => {
        const node = pane.getHTMLElement();
        if (!node) return;
        const old = node.querySelector('.pane-live-legend');
        if (old) old.remove();
      });
    }
    function updatePaneLegends(groups) {
      const panes = chart.panes();
      panes.forEach((pane, idx) => {
        const node = pane.getHTMLElement();
        if (!node) return;
        let box = node.querySelector('.pane-live-legend');
        if (idx === 0 || !groups[idx - 1]) {
          if (box) box.remove();
          return;
        }
        if (!box) {
          if (!node.style.position) node.style.position = 'relative';
          box = document.createElement('div');
          box.className = 'pane-live-legend';
          node.appendChild(box);
        }
        box.replaceChildren(...groups[idx - 1].map(el => el.cloneNode(true)));
      });
    }
    function computeTvData(bars) {
      const mod = tvMath();
      if (!mod || !Array.isArray(bars) || !bars.length) return null;
      return {
        kalman: mod.kalmanVelocityChannel(bars),
        penumbra: mod.penumbraLiquidity(bars),
        demark: mod.demarkSequential(bars),
        cycles: mod.eliadesCycles(bars),
      };
    }
    function tvSeriesArray(id) {
      if (!tvData) return null;
      if (id === 'kfMid') return tvData.kalman.mid;
      if (id === 'kfUpper') return tvData.kalman.upper;
      if (id === 'kfLower') return tvData.kalman.lower;
      if (id === 'cycShort') return tvData.cycles.offsetShort;
      if (id === 'cycLong') return tvData.cycles.offsetLong;
      return null;
    }
    function namePanes() {
      captionFrame = 0;
      chart.panes().forEach((pane, index) => {
        const node = pane.getHTMLElement();
        if (!node) return;
        const id = layout[index - 1];
        if (!id || layout.length < 2) delete node.dataset.studyName;
        else node.dataset.studyName = titles[id] || 'OBV';
      });
    }
    const message = text => { $('studio-feedback').textContent = text; };
    function save(text) {
      try { root.localStorage.setItem(key, JSON.stringify(state)); message(text || ''); }
      catch (_) { message('当前浏览器无法保存设置，本页仍可使用。'); }
    }

    // Only manage our own studies. Retire moved series before adding them at their
    // new indices so the optional third pane disappears when it becomes empty.
    function renderSeries() {
      const panes = new Map(sub.map(([id,,,slot]) => [id,slot]));
      for (const [id,item] of series) {
        if (!item.slot || panes.get(id) === item.slot) continue;
        chart.removeSeries(item.line);
        series.delete(id);
      }
      const active = new Set();
      for (const [id, , color, slot = 0] of specs.concat(sub)) {
        if (id === 'volume' || id === 'nativeObv') continue;
        active.add(id);
        const hist = id === 'macdHist' || id === 'relocatedVolume';
        let item = series.get(id);
        if (!item) {
          const style = { color, priceLineVisible:false, lastValueVisible:false };
          if (!hist) Object.assign(style, { lineWidth:id === 'kfMid' ? 2 : 1, crosshairMarkerRadius:3,
            lineStyle:['bollMid','bollUpper','bollLower','kfUpper','kfLower','cycLong'].includes(id) ? 2 : 0 });
          if (slot) style.priceFormat = axisFormat(layout[slot-1]);
          item = { line:chart.addSeries(hist ? lib.HistogramSeries : lib.LineSeries, style, slot),
            slot, revision:-1, visible:true };
          series.set(id, item);
        }
        if (item.revision !== revision) {
          // Leave the adapter's volume in pane 1. When moved, reuse its validated
          // points and exact colors in our own histogram on the selected axis.
          const arr = tvSeriesArray(id) || values[id];
          const points = id === 'relocatedVolume' ? source.volume.data() : arr.map((value, i) => {
            const time = source.bars[i].time;
            if (!Number.isFinite(value)) return {time};
            return hist ? {time, value, color:value >= 0 ? '#cd4853' : '#14866b'} : {time, value};
          });
          item.line.setData(points);
          item.revision = revision;
        }
        if (!item.visible) item.line.applyOptions({ visible:true });
        item.visible = true;
      }
      for (const [id, item] of series) {
        if (active.has(id) || !item.visible) continue;
        item.line.applyOptions({ visible:false });
        item.visible = false;
      }
      // Match the overlay legend's order without moving the candle series.
      const ordered = specs.map(([id]) => series.get(id)?.line).filter(Boolean);
      const slots = ordered.map(line => line.seriesOrder()).sort((a,b) => a-b);
      ordered.forEach((line,i) => {
        if (line.seriesOrder() !== slots[i]) line.setSeriesOrder(slots[i]);
      });
      syncPrimitives();
      const signature = layout.join(',');
      if (signature === lastLayout) return;
      lastLayout = signature;
      // LWC uses the first series on each axis to format labels, even when hidden.
      source.volume.applyOptions({visible:layout[0] === 'volume', priceFormat:axisFormat(layout[0])});
      nativeObv.applyOptions({priceFormat:axisFormat(layout[1] || 'nativeObv')});
      const weights = layout.length === 3 ? [52,16,16,16] : layout.length === 2 ? [62,19,19] :
        !layout.length ? [100,0.1,0.1] : layout[0] === 'nativeObv' ? [78,0.1,22] : [78,22,0.1];
      chart.panes().forEach((pane,i) => {
        if (weights[i]) pane.setStretchFactor(weights[i]);
      });
      $('chart-host').dataset.subpanes = layout.length;
      if (!captionFrame) captionFrame = requestAnimationFrame(namePanes);
    }
    function axisFormat(id) {
      if (['volume','obv','nativeObv'].includes(id)) return { type:'volume', precision:2, minMove:1 };
      return id === 'macd' || id === 'atr' ? {type:'price',precision:3,minMove:0.001} :
        {type:'price',precision:2,minMove:0.01};
    }

    function sync() {
      if (!source) return;
      const p = state.params;
      layout = activePanels(state,source);
      specs = state.visible.flatMap(id => {
        if (id === 'ma') return state.ma.map(n => ['ma'+n,'MA'+n,palette[ma.indexOf(n)]]);
        if (id === 'ema') return [['ema12','EMA12','#007274'],['ema26','EMA26','#ad4262']];
        if (id === 'boll') return [['bollUpper','上轨','#7c3aed'],['bollMid','中轨','#b45309'],['bollLower','下轨','#7c3aed']];
        if (id === 'kalman' && tvData) return [['kfMid','KF中轨','#0f766e'],['kfUpper','KF上轨','#059669'],['kfLower','KF下轨','#dc2626']];
        if (id === 'cycles' && tvData) return [['cycShort','偏移MA10','#d97706'],['cycLong','偏移MA20','#2563eb']];
        return [];
      });
      const studies = {
        volume:[[layout[0] === 'volume' ? 'volume' : 'relocatedVolume','成交量','#345976']],
        macd:[['macdHist','MACD','#345976'],['macdDif','DIF',palette[0]],['macdDea','DEA',palette[1]]],
        rsi:[['rsi','RSI '+p.rsiPeriod,palette[2]]],
        kdj:[['k','K',palette[0]],['d','D',palette[1]],['j','J',palette[2]]],
        atr:[['atr','ATR '+p.atrPeriod,palette[0]]],
        obv:[['obv','OBV',palette[2]]],
        nativeObv:[['nativeObv','OBV','#7c3aed']]
      };
      sub = layout.flatMap((id,i) => studies[id].map(field => [...field,i+1]));
      multi.setAttribute('aria-pressed',String(state.multi));
      multi.textContent = state.multi ? '多副图 '+layout.length+'/3' : '多副图';
      controls.forEach(b => b.setAttribute('aria-pressed', String(state.visible.includes(b.dataset.study))));
      picks.forEach(b => {
        const id = b.dataset.panel;
        b.setAttribute('aria-pressed', String(layout.includes(id) || source.intraday && id === 'obv'));
        b.disabled = !supported(source,id);
        b.title = b.disabled ? (id === 'obv' ? '分钟线已单列 OBV' : '仅有收盘价，缺少最高价和最低价') : titles[id];
      });
      renderSeries();
      lastIndex = null;
      read(source.bars.length - 1);
      const names = state.visible.map(id => id.toUpperCase()).concat(layout.map(id => titles[id] || 'OBV'));
      publish(names.join('、'));
    }
    function token(text, color) {
      const el = document.createElement('span');
      el.textContent = text;
      if (color) el.style.color = color;
      return el;
    }
    function read(i, future) {
      if (lastIndex === i && !future) return;
      lastIndex = i;
      const bar = source.bars[i];
      const main = $('studio-ohlc');
      if (!bar) {
        main.textContent = future ? future + ' · 未来交易日，暂无行情' : '暂无可读行情';
        for (const row of [$('studio-values'), $('studio-sub-values')]) {
          row.setAttribute('data-blank', '');
          row.setAttribute('aria-hidden','true');
        }
        return;
      }
      for (const row of [$('studio-values'), $('studio-sub-values')]) {
        row.removeAttribute('data-blank');
        row.removeAttribute('aria-hidden');
      }
      const label = bar.label ? bar.label.slice(0,16) : bar.time;
      const pastCutoff = $('chart-page').dataset.showFuture === 'true' &&
        label.slice(0,10) > new URLSearchParams(location.search).get('asof');
      const tags = [token((pastCutoff ? '后来走势 · ' : '') + label)];
      for (const [k, name] of [['open','开'],['high','高'],['low','低'],['close','收']]) {
        if (Number.isFinite(bar[k])) tags.push(token(name + ' ' + price(bar[k])));
      }
      const prevBar = i > 0 ? source.bars[i - 1] : null;
      if (prevBar && Number.isFinite(prevBar.close) && prevBar.close > 0 && Number.isFinite(bar.close)) {
        const chgPct = (bar.close / prevBar.close - 1) * 100;
        const chgColor = chgPct > 0 ? '#ba303d' : chgPct < 0 ? '#087459' : '';
        tags.push(token('涨跌 ' + (chgPct > 0 ? '+' : '') + chgPct.toFixed(2) + '%', chgColor));
        if (Number.isFinite(bar.high) && Number.isFinite(bar.low)) {
          const ampPct = ((bar.high - bar.low) / prevBar.close) * 100;
          tags.push(token('振幅 ' + ampPct.toFixed(2) + '%'));
        }
      }
      const fill = adapter.paperFillLabel?.(label);
      if (fill) tags.push(token(fill));
      main.replaceChildren(...tags);
      const cnStock = isCnStock(source);
      function entry([id, title, color]) {
        if (id === 'volume' || id === 'relocatedVolume') {
          return token(title + ' ' + formatVol(bar.volume, cnStock), color);
        }
        const tvArr = tvSeriesArray(id);
        const value = id === 'nativeObv' ? bar.obv : (tvArr ? tvArr[i] : values[id][i]);
        const fmt = ['obv','nativeObv'].includes(id) ? quantity : price;
        return token(title + ' ' + fmt(value), color);
      }
      const overlayTokens = specs.map(entry);
      if (state.visible.includes('kalman') && tvData && Number.isFinite(tvData.kalman.velocity[i])) {
        const vel = tvData.kalman.velocity[i];
        overlayTokens.push(token('速度v ' + (vel > 0 ? '+' : '') + vel.toFixed(3), vel >= 0 ? '#ba303d' : '#087459'));
      }
      if (state.visible.includes('demark') && tvData) {
        const dm = tvData.demark;
        const parts = [];
        if (dm.buySetup[i] > 0) parts.push('TD买' + dm.buySetup[i] + (dm.buyPerfected[i] ? '★' : ''));
        if (dm.sellSetup[i] > 0) parts.push('TD卖' + dm.sellSetup[i] + (dm.sellPerfected[i] ? '★' : ''));
        if (dm.buyCountdown[i] > 0) parts.push('买倒计' + dm.buyCountdown[i]);
        if (dm.sellCountdown[i] > 0) parts.push('卖倒计' + dm.sellCountdown[i]);
        if (parts.length) overlayTokens.push(token(parts.join(' · '), dm.buySetup[i] || dm.buyCountdown[i] ? '#c81e1e' : '#047857'));
      }
      if (state.visible.includes('penumbra') && tvData) {
        const pn = tvData.penumbra;
        const sup = pn.support[i], res = pn.resistance[i];
        if (Number.isFinite(sup) || Number.isFinite(res)) {
          overlayTokens.push(token('流动性 撑' + price(sup) + ' / 阻' + price(res), '#0e7490'));
        }
      }
      if (state.visible.includes('cycles') && tvData) {
        const cy = tvData.cycles;
        if (Number.isFinite(cy.projHigh[i])) overlayTokens.push(token('上投射 ' + price(cy.projHigh[i]), '#b91c1c'));
        if (Number.isFinite(cy.projLow[i])) overlayTokens.push(token('下投射 ' + price(cy.projLow[i]), '#0f766e'));
      }
      $('studio-values').replaceChildren(...overlayTokens);
      const paneTokenLists = [];
      const readings = layout.map((id,index) => {
        const group = token('');
        group.className = 'pane-reading';
        const lines = sub.filter(item => item[3] === index + 1);
        const items = lines.map(entry);
        if (id === 'volume' && volExtras && bar.volume != null) {
          if (Number.isFinite(volExtras.volMa5[i])) items.push(token('MA5 ' + formatVol(volExtras.volMa5[i], cnStock), '#d97706'));
          if (Number.isFinite(volExtras.volMa10[i])) items.push(token('MA10 ' + formatVol(volExtras.volMa10[i], cnStock), '#2563eb'));
          if (Number.isFinite(volExtras.volRatio[i])) items.push(token('量比 ' + volExtras.volRatio[i].toFixed(2), volExtras.volRatio[i] >= 1.5 ? '#ba303d' : '#475569'));
          const to = turnoverForBar(source, bar, i);
          if (to) items.push(token(to.text, '#0e7490'));
        }
        group.append(...items);
        const missing = lines.every(([k]) => id === 'volume' ? bar.volume == null :
          k === 'nativeObv' ? bar.obv == null : values[k][i] == null);
        if (missing) {
          const missTok = token(['volume','obv','nativeObv'].includes(id) ? '缺少成交量' : '有效 K 线不足');
          group.append(missTok);
          items.push(missTok);
        }
        paneTokenLists.push(items);
        return group;
      });
      $('studio-sub-values').replaceChildren(...readings);
      updatePaneLegends(paneTokenLists);
    }
    adapter.on('beforeBars', () => {
      detachPrimitives();
      clearPaneLegends();
      // Release old timestamps before mixing daily strings and intraday UTC timestamps.
      for (const item of series.values()) if (item.revision >= 0) {
        item.line.setData([]);
        item.revision = -1;
      }
      lastLayout = null;
    });
    adapter.on('bars', next => {
      source = next;
      revision++;
      const bars = next.bars;
      dateIndex = new Map(bars.map((row, i) => [row.label || row.time, i]));
      values = math.calculate(bars, state.params);
      volExtras = typeof math.calculateVolumeExtras === 'function' ? math.calculateVolumeExtras(bars) : null;
      tvData = computeTvData(bars);
      const close = bars.at(-1)?.close, prior = bars.at(-2)?.close;
      const diff = prior && (close / prior - 1) * 100;
      $('studio-price').textContent = price(close);
      $('studio-change').textContent = Number.isFinite(diff) ? (diff > 0 ? '+' : '') + diff.toFixed(2) + '%' : '';
      $('studio-change').dataset.side = diff > 0 ? 'up' : diff < 0 ? 'down' : '';
      sync();

    });
    adapter.on('paperFills', () => {
      if (!source || lastIndex == null || lastIndex<0) return;
      const i = lastIndex;
      lastIndex = null;
      read(i);
    });
    adapter.on('crosshair', item => {
      if (!source) return;
      if (item?.future) read(-1, item.date);
      else read(dateIndex.get(item?.date) ?? (source.bars.length - 1));
    });
    controls.forEach(button => button.addEventListener('click', () => {
      const id = button.dataset.study;
      state.visible = state.visible.includes(id) ? state.visible.filter(k => k !== id) : state.visible.concat(id);
      sync();
      save();
    }));
    picks.forEach(button => button.addEventListener('click', () => {
      if (!source) return;
      const id = button.dataset.panel;
      let chosen = layout.filter(k => k !== 'nativeObv');
      if (!state.multi) chosen = [id];
      else if (chosen.includes(id)) {
        if (chosen.length === 1) return message('请至少保留一个可选副图。');
        chosen = chosen.filter(k => k !== id);
      } else {
        if (layout.length >= 3) return message('最多同时显示三个副图，请先取消一个。');
        chosen.push(id);
      }
      if (source.intraday) state.minute = chosen;
      else {
        state.panels = chosen;
        state.panel = chosen[0];
        state.minute = null;
      }
      sync();
      save();
    }));
    $('studio-panels').addEventListener('keydown', event => {
      if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
      const group = picks.filter(b => !b.disabled);
      const index = group.indexOf(event.target);
      if (index < 0) return;
      event.preventDefault();
      const next = group[(index + group.length + (event.key === 'ArrowRight' ? 1 : -1)) % group.length];
      next.focus({preventScroll:true});
      next.click();
    });
    $('studio-ranges').addEventListener('click', event => {
      const range = event.target.dataset.range;
      if (!range || !source?.bars.length) return;
      const n = source.bars.length;
      if (range === 'reset' && source.defaultRange) adapter.setVisibleRange(source.defaultRange);
      else if (range === 'all' || range === 'reset') chart.timeScale().fitContent();
      else adapter.setVisibleRange({ from:Math.max(0,n-Number(range)), to:n - 1 + Math.min(source.futureCount,4) });
    });

    const dock = $('studio-presets') || document.createElement('div');
    if (!dock.isConnected) {
      dock.id = 'studio-presets';
      $('studio-panels').closest('.studio-bar').before(dock);
    }
    dock.classList.add('studio-controls');
    dock.innerHTML = `
      <button type="button" id="studio-multi" aria-pressed="false" title="选择最多三个副图">多副图</button>
      <button type="button" id="studio-templates" aria-haspopup="dialog">指标模板</button>
      <dialog id="studio-template-dialog" aria-labelledby="template-heading">
        <header><h3 id="template-heading">指标模板</h3>
          <button type="button" id="template-close" aria-label="关闭指标模板">×</button></header>
        <div id="template-presets"></div>
        <h4>我的模板</h4>
        <div id="template-saved"></div>
        <form id="template-save">
          <label for="studio-template-name">保存当前组合和指标参数到本机</label>
          <div><input id="studio-template-name" placeholder="模板名称" maxlength="24" required>
            <button type="submit">保存</button></div>
        </form>
        <p id="template-feedback" role="status"></p>
      </dialog>`;
    const multi = $('studio-multi'), modal = $('studio-template-dialog');
    const input = $('studio-template-name'), feedback = $('template-feedback');
    multi.addEventListener('click', () => {
      state.multi = !state.multi;
      if (!state.multi) {
        state.panels = state.panels.slice(0,1);
        if (state.minute) state.minute = state.minute.slice(0,1);
      }
      sync();
      save(state.multi ? '点选副图可添加或移除，分钟图保留独立 OBV。' : '已切回单选。');
    });
    function storeTemplates(items) {
      try {
        root.localStorage.setItem(templateKey, JSON.stringify([...items].map(([name,layout]) => ({name,layout}))));
        return true;
      } catch (_) {
        feedback.textContent = '浏览器无法保存修改，请检查本机存储。';
        return false;
      }
    }
    function templateRow(name, layout, removable) {
      const row = document.createElement('div'), load = document.createElement('button');
      row.className = 'template-row';
      load.type = 'button';
      load.append(token(name),token(layout.visible.map(k=>k.toUpperCase()).concat(
        activePanels(layout,source || {}).map(k => titles[k] || 'OBV')).join(' · ')));
      load.addEventListener('click', () => {
        const recalculate = Object.keys(fields).some(k => layout.params[k] !== state.params[k]);
        Object.assign(state, clean(layout));
        if (recalculate && source) {
          revision++;
          values = math.calculate(source.bars,state.params);
        }
        sync();
        modal.close();
        save('已应用「'+name+'」。');
      });
      row.append(load);
      if (removable) {
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.textContent = '删除';
        remove.setAttribute('aria-label','删除模板 '+name);
        remove.addEventListener('click', () => {
          if (remove.textContent === '删除') {
            remove.textContent = '确认删除';
            remove.setAttribute('aria-label','确认删除模板 '+name);
            return;
          }
          const saved = templates();
          saved.delete(name);
          if (storeTemplates(saved)) {
            renderTemplates();
            feedback.textContent = '已删除「'+name+'」。';
            input.focus();
          }
        });
        row.append(remove);
      }
      return row;
    }
    function renderTemplates() {
      const saved = templates();
      $('template-presets').replaceChildren(
        templateRow('基础看盘',clean()),
        templateRow('量价对照',clean({visible:['ema'],multi:true,panels:['volume','macd','rsi']})),
        templateRow('波动观察',clean({visible:['boll'],multi:true,panels:['rsi','atr']})));
      $('template-saved').replaceChildren(...[...saved].map(([n,l]) => templateRow(n,l,true)));
      if (!saved.size) $('template-saved').textContent = '可保存 8 个自定义模板。';
    }
    $('studio-templates').addEventListener('click', () => {
      renderTemplates();
      input.value = '';
      feedback.textContent = '';
      modal.showModal();
    });
    $('template-close').addEventListener('click', () => modal.close());
    $('template-save').addEventListener('submit', event => {
      event.preventDefault();
      const name = input.value.trim(), saved = templates();
      if (!name || name.length > 24) { feedback.textContent = '请输入 1–24 字名称。'; return; }
      if (saved.has(name)) { feedback.textContent = '名称已使用，请换一个。'; return; }
      if (saved.size >= 8) { feedback.textContent = '已达 8 个模板，请先删除一个。'; return; }
      saved.set(name,clean(state));
      if (!storeTemplates(saved)) return;
      input.value = '';
      renderTemplates();
      feedback.textContent = '已保存「'+name+'」。';
    });

    const form = $('study-form'), dialog = $('study-dialog');
    const maBoxes = ma.map(n => {
      const el = document.createElement('label'), input = document.createElement('input');
      input.type = 'checkbox';
      input.value = n;
      el.append(input, String(n));
      $('study-ma').append(el);
      return input;
    });
    for (const [id, title] of Object.entries(fields)) {
      const label = document.createElement('label'), input = document.createElement('input');
      input.type = 'number';
      input.required = true;
      input.name = id;
      input.min = id === 'bollStd' ? '0.1' : '2';
      input.max = id === 'bollStd' ? '10' : '500';
      input.step = id === 'bollStd' ? '0.1' : '1';
      label.append(title, input);
      $('study-fields').append(label);
    }
    function fill(periods, params) {
      maBoxes.forEach(b => { b.checked = periods.includes(Number(b.value)); });
      for (const id of Object.keys(fields)) form.elements[id].value = params[id];
      $('study-error').textContent = '';
    }
    const center = indicatorCenter(form,state,maBoxes);
    $('studio-settings').addEventListener('click', () => {
      fill(state.ma, state.params);
      center.start(source);
      dialog.showModal();
      dialog.scrollTop = 0;
      $('indicator-list').scrollTop = 0;
    });
    $('study-close').addEventListener('click', () => dialog.close());
    $('study-reset').addEventListener('click', () => fill([5,10,20], math.defaults));
    form.addEventListener('submit', event => {
      event.preventDefault();
      const periods = maBoxes.filter(b => b.checked).map(b => Number(b.value));
      const params = Object.fromEntries(new FormData(form));
      if (!periods.length || Number(params.macdFast) >= Number(params.macdSlow)) {
        $('study-error').textContent = !periods.length ? '请至少选一条均线，主图可关闭 MA。' : 'MACD 快线周期应小于慢线周期。';
        $('study-error').scrollIntoView({block:'center'});
        return;
      }
      const savedFavorites = center.apply();
      const next = math.normalize(params);
      const recalculate = Object.keys(fields).some(k => next[k] !== state.params[k]);
      state.ma = periods;
      state.params = next;
      if (source && recalculate) {
        revision++;
        values = math.calculate(source.bars, state.params);
      }
      sync();
      dialog.close();
      save(savedFavorites ? '指标设置已保存到本机。' : '指标已应用，收藏未能保存。');
    });
  }
  root.ChartStudio = { attach };
})(window);
