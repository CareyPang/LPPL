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
  function load() {
    let saved;
    try { saved = JSON.parse(root.localStorage.getItem(key)); } catch (_) {}
    const s = saved || {};
    const periods = ma.filter(n => Array.isArray(s.ma) && s.ma.includes(n));
    return {
      visible:Array.isArray(s.visible) ? overlays.filter(k => s.visible.includes(k)) : ['ma'],
      ma:periods.length ? periods : [5,10,20],
      panel:panels.includes(s.panel) ? s.panel : 'volume',
      params:math.normalize(s.params)
    };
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
  function attach(adapter, publish) {
    const $ = id => document.getElementById(id);
    const chart = adapter.drawingTarget().chart;
    const lib = root.LPPLLwc.LightweightCharts;
    // Reserve one axis width across price, volume and oscillator formats.
    chart.applyOptions({ rightPriceScale:{ minimumWidth:76 }, timeScale:{lockVisibleTimeRangeOnResize:true} });
    const state = load();
    const series = new Map();
    const controls = [...$('studio-overlays').querySelectorAll('[data-study]')];
    const picks = [...$('studio-panels').querySelectorAll('[data-panel]')];
    let source, values, dateIndex, panel, lastIndex, specs = [], sub = [], revision = 0;
    const message = text => { $('studio-feedback').textContent = text; };
    function save(text) {
      try { root.localStorage.setItem(key, JSON.stringify(state)); message(text || ''); }
      catch (_) { message('当前浏览器无法保存设置，本页仍可使用。'); }
    }

    // Each series is created only when first requested. Toggling it does not rebuild
    // the candles, annotations, interval primitives or the visible time range.
    function renderSeries() {
      const active = new Set();
      for (const [id, , color] of specs.concat(sub)) {
        if (id === 'volume' || id === 'nativeObv') continue;
        active.add(id);
        const hist = id === 'macdHist';
        let item = series.get(id);
        if (!item) {
          const style = { color, priceLineVisible:false, lastValueVisible:false };
          if (!hist) Object.assign(style, { lineWidth:1, crosshairMarkerRadius:3,
            lineStyle:id === 'bollMid' ? 2 : 0 });
          if (id === 'obv') style.priceFormat = { type:'volume' };
          item = { line:chart.addSeries(hist ? lib.HistogramSeries : lib.LineSeries, style,
            sub.some(f => f[0] === id) ? 1 : 0), revision:-1 };
          series.set(id, item);
        }
        if (item.revision !== revision) {
          const points = values[id].map((value, i) => {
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
      source.volume.applyOptions({visible:panel === 'volume'});
    }

    function sync() {
      if (!source) return;
      const p = state.params;
      const supported = id => !(source.closeOnly && ['atr','kdj'].includes(id)) &&
        !(source.intraday && id === 'obv');
      panel = supported(state.panel) ? state.panel : 'volume';
      specs = [];
      if (state.visible.includes('ma')) state.ma.forEach(n => specs.push(['ma'+n,'MA'+n,palette[ma.indexOf(n)]]));
      if (state.visible.includes('ema')) specs.push(['ema12','EMA12','#007274'],['ema26','EMA26','#ad4262']);
      if (state.visible.includes('boll')) specs.push(['bollUpper','上轨','#5867b0'],['bollMid','中轨','#82512d'],['bollLower','下轨','#5867b0']);
      sub = {
        volume:[['volume','成交量','#345976']],
        macd:[['macdHist','MACD','#345976'],['macdDif','DIF',palette[0]],['macdDea','DEA',palette[1]]],
        rsi:[['rsi','RSI '+p.rsiPeriod,palette[2]]],
        kdj:[['k','K',palette[0]],['d','D',palette[1]],['j','J',palette[2]]],
        atr:[['atr','ATR '+p.atrPeriod,palette[0]]],
        obv:[['obv','OBV',palette[2]]]
      }[panel];
      if (source.intraday) sub.push(['nativeObv','OBV','#7c3aed']);
      controls.forEach(b => b.setAttribute('aria-pressed', String(state.visible.includes(b.dataset.study))));
      picks.forEach(b => {
        const id = b.dataset.panel;
        b.setAttribute('aria-pressed', String(panel === id));
        b.disabled = !supported(id);
        b.title = b.disabled ? (id === 'obv' ? '分钟线已单列 OBV' : '仅有收盘价，缺少最高价和最低价') : titles[id];
      });
      renderSeries();
      lastIndex = null;
      read(source.bars.length - 1);
      const names = state.visible.map(id => id.toUpperCase()).concat(titles[panel]);
      if (source.intraday) names.push('OBV');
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
      main.replaceChildren(...tags);
      function entry([id, title, color]) {
        const value = id === 'volume' ? bar.volume : id === 'nativeObv' ? bar.obv : values[id][i];
        const fmt = ['volume','obv','nativeObv'].includes(id) ? quantity : price;
        return token(title + ' ' + fmt(value), color);
      }
      $('studio-values').replaceChildren(...specs.map(entry));
      const extra = [];
      if (sub.every(([id]) => id === 'volume' ? bar.volume == null : id !== 'nativeObv' && values[id][i] == null)) {
        extra.push(token(panel === 'volume' || panel === 'obv' ? '缺少成交量' : '有效 K 线不足'));
      }
      $('studio-sub-values').replaceChildren(...sub.map(entry), ...extra);
    }
    adapter.on('beforeBars', () => {
      // Release old timestamps before mixing daily strings and intraday UTC timestamps.
      for (const item of series.values()) item.line.setData([]);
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
      if (panel === button.dataset.panel && panel === state.panel) return;
      state.panel = button.dataset.panel;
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
    $('studio-settings').addEventListener('click', () => {
      fill(state.ma, state.params);
      dialog.showModal();
    });
    $('study-close').addEventListener('click', () => dialog.close());
    $('study-reset').addEventListener('click', () => fill([5,10,20], math.defaults));
    form.addEventListener('submit', event => {
      event.preventDefault();
      const periods = maBoxes.filter(b => b.checked).map(b => Number(b.value));
      const params = Object.fromEntries(new FormData(form));
      if (!periods.length || Number(params.macdFast) >= Number(params.macdSlow)) {
        $('study-error').textContent = !periods.length ? '请至少选一条均线，主图可关闭 MA。' : 'MACD 快线周期应小于慢线周期。';
        return;
      }
      state.ma = periods;
      state.params = math.normalize(params);
      if (source) {
        revision++;
        values = math.calculate(source.bars, state.params);
        sync();
      }
      dialog.close();
      save('指标设置已保存到本机。');
    });
  }
  root.ChartStudio = { attach };
})(window);
