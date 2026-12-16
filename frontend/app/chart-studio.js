/* Chart-only display state. Never sent to the model or persisted with an analysis. */
(function (root) {
  'use strict';
  const math = root.ChartIndicators;
  const key = 'lppl.chart.studies.v1';
  const ma = [5, 10, 20, 60, 120, 250];
  const palette = ['#1666ba', '#a65309', '#8045ab', '#087578', '#a34467', '#55667b'];
  const overlays = ['ma', 'ema', 'boll'];
  const panels = ['volume', 'macd', 'rsi', 'kdj', 'atr', 'obv'];
  const titles = { volume:'成交量', macd:'MACD', rsi:'RSI', kdj:'KDJ', atr:'ATR', obv:'OBV' };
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
    return Math.abs(n) >= 1e4 ? (n / 1e4).toFixed(2) + '万' : String(n);
  }

  // Draft changes stay in the dialog until Apply. Favorites are a personal
  // preference, independent of both the symbol and the saved chart templates.
  function indicatorCenter(form, state, boxes) {
    const favoriteKey = 'lppl.chart.favorites.v1';
    const labels = {
      ma:'简单移动平均线', ema:'指数移动平均线', boll:'布林带',
      volume:'成交量 VOL', macd:'平滑异同移动平均线', rsi:'相对强弱指数',
      kdj:'随机指标', atr:'平均真实波幅', obv:'能量潮'
    };
    const aliases = {boll:'布林线 波动 通道', macd:'指数平滑异同均线 DIF DEA 柱',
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
    let source, values, dateIndex, lastIndex, specs = [], sub = [], revision = 0;
    let layout = [], lastLayout = null, captionFrame = 0;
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
          if (!hist) Object.assign(style, { lineWidth:1, crosshairMarkerRadius:3,
            lineStyle:id === 'bollMid' ? 2 : 0 });
          if (slot) style.priceFormat = axisFormat(layout[slot-1]);
          item = { line:chart.addSeries(hist ? lib.HistogramSeries : lib.LineSeries, style, slot),
            slot, revision:-1, visible:true };
          series.set(id, item);
        }
        if (item.revision !== revision) {
          // Leave the adapter's volume in pane 1. When moved, reuse its validated
          // points and exact colors in our own histogram on the selected axis.
          const points = id === 'relocatedVolume' ? source.volume.data() : values[id].map((value, i) => {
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
      const ordered = specs.map(([id]) => series.get(id).line);
      const slots = ordered.map(line => line.seriesOrder()).sort((a,b) => a-b);
      ordered.forEach((line,i) => {
        if (line.seriesOrder() !== slots[i]) line.setSeriesOrder(slots[i]);
      });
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
        return [['bollUpper','上轨','#5867b0'],['bollMid','中轨','#82512d'],['bollLower','下轨','#5867b0']];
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
      const fill = adapter.paperFillLabel?.(label);
      if (fill) tags.push(token(fill));
      main.replaceChildren(...tags);
      function entry([id, title, color]) {
        const value = id === 'volume' || id === 'relocatedVolume' ? bar.volume : id === 'nativeObv' ? bar.obv : values[id][i];
        const fmt = ['volume','relocatedVolume','obv','nativeObv'].includes(id) ? quantity : price;
        return token(title + ' ' + fmt(value), color);
      }
      $('studio-values').replaceChildren(...specs.map(entry));
      const readings = layout.map((id,index) => {
        const group = token('');
        group.className = 'pane-reading';
        const lines = sub.filter(item => item[3] === index + 1);
        group.append(...lines.map(entry));
        const missing = lines.every(([k]) => id === 'volume' ? bar.volume == null :
          k === 'nativeObv' ? bar.obv == null : values[k][i] == null);
        if (missing) group.append(token(['volume','obv','nativeObv'].includes(id) ? '缺少成交量' : '有效 K 线不足'));
        return group;
      });
      $('studio-sub-values').replaceChildren(...readings);
    }
    adapter.on('beforeBars', () => {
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
