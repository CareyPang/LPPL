(function (root) {
  'use strict';

  var LPPL = root.LPPL;
  var Core = root.LPPLChartPageCore;
  var Clusters = root.CPTopClusters;
  var RuleLabels = root.RuleLabels;
  var Reader = root.LPPLChartReadOnly;
  var Share = root.LPPLChartResearchCard;
  var page = document.getElementById('chart-page');
  if (!LPPL || !Core || !page) return;

  var el = function (id) { return document.getElementById(id); };
  var readOnly = Reader.readAdapter(LPPL, new URLSearchParams(root.location.search).get('code'));
  var context = Core.parseContext(root.location.search, readOnly.SYMS || [], LPPL.GLOBAL_SYMS || []);
  var chart = null;
  var drawing = null;
  var current = null;
  var sequence = 0;
  var activeMarket = null;
  var activeModel = null;
  var activeEvents = [];
  var modelStatus = 'loading';
  var modelError = null;
  var modelRequest = 0;
  var eventRequest = 0;
  var intradayRequest = 0;
  var activeIntradayMetadata = null;
  // Only for this open document. Never share minute data across assets or replays.
  var minuteCache = new Map(), periodViews = new Map();
  var selectedPeriod = 'd';
  var paper = null, timeline = null, replayView = null, displayBars = [], savedDrawing = false;
  var labelForPeriod = { d:'日线', w:'周线', m:'月线', '30':'30 分钟', '60':'60 分钟' };
  function isMinute(freq) { return freq === '30' || freq === '60'; }
  function playing() { return timeline && timeline.active(); }
  var terminal = null;
  var longHorizon = null;
  var analysisJob = null;
  var aftershock = null;
  var decisionController = null;
  var decisionPanel = null;
  var futureBars = null;
  var scales = Core.SCALES;
  var scaleLabels = {
    '2-4w': '2–4 周', '1-3m': '1–3 个月', '3-6m': '3–6 个月',
    '6-12m': '6–12 个月', '12-24m': '12–24 个月', '2-6y': '2–6 年',
  };

  function evidenceCode(data, scale) {
    return Core.evidenceFor(data, scale);
  }

  function evidenceFor(data, scale) {
    if (data.modelStatus && data.modelStatus !== 'ok') return { code: 'none', label: '模型未就绪', show: false };
    var result = LPPL.ev(evidenceCode(data, scale), data.evidence_levels || {});
    if (result.code === 'research_candidate') result.label = '研究候选（非正式提醒）';
    return Object.assign({}, result, { show: !!result && Core.NUMERIC_EVIDENCE.has(result.code) });
  }

  function chartPayload(data) {
    if (data.assetType === 'stock' && data.modelStatus !== 'ok') {
      return Object.assign({}, data, { top: {} });
    }
    var top = Object.assign({}, data.top || {});
    var visible = new Set();
    var evidenceCodes = {};
    scales.forEach(function (scale) {
      var evidence = evidenceFor(data, scale);
      evidenceCodes[scale] = evidence && evidence.code;
      if (evidence && evidence.show) visible.add(scale);
    });
    if (Array.isArray(top.scale_windows)) {
      top.scale_windows = top.scale_windows.filter(function (item) {
        return visible.has(item.scale);
      });
    }
    ['scale_clusters', 'clusters'].forEach(function (key) {
      var clusters = top[key];
      if (Array.isArray(clusters)) {
        top[key] = clusters.filter(function (item) { return visible.has(item.scale); });
      } else if (clusters && typeof clusters === 'object') {
        top[key] = Object.assign({}, clusters);
        Object.keys(top[key]).forEach(function (scale) {
          if (scales.indexOf(scale) >= 0 && !visible.has(scale)) delete top[key][scale];
        });
      }
    });
    top = Core.filterDescriptiveBands(top, evidenceCodes);
    return Object.assign({}, data, { top: top });
  }

  function intervalRows(data, scale) {
    var top = data.top || {};
    var clusters = Clusters.forScale(top, scale);
    if (clusters !== null) return clusters;
    var window = (top.scale_windows || []).find(function (item) { return item.scale === scale; });
    return window && window.q20_date && window.q80_date
      ? [Object.assign({ rank: 'main', source: 'scale_window' }, window)] : [];
  }

  function dailyPriceMode(data) {
    return LPPLChart.priceMode(
      data.bars || [], data.assetType === 'stock' && data.market !== 'cn',
    );
  }

  function dailyPriceNote(data) {
    if (dailyPriceMode(data) === 'close') {
      return 'OHLC 未完整提供：当前显示真实收盘线，不补造 K 线。成交量保留来源原值。';
    }
    var closeCount = LPPLChart.toCloses(data.bars || []).length;
    var candleCount = LPPLChart.toCandles(data.bars || []).length;
    if (data.assetType === 'stock' && data.market !== 'cn' && candleCount < closeCount) {
      return '日线 K 线与成交量；' + (closeCount - candleCount) + ' 个 OHLC 不完整交易日未绘制 K 线。';
    }
    return '日线 K 线与成交量；模型时间区间使用蓝色，截止日使用灰色。';
  }

  function dateRange(band) {
    return String(band.q20_date || '—') + '–' + String(band.q80_date || '—');
  }

  function renderEvidence(data, selectedScale) {
    if (terminal) terminal.render(data, intervalRows(data, selectedScale).filter(function (band) {
      return Core.bandEvidencePolicy(evidenceCode(data, selectedScale), band).showDates;
    }));
    if (decisionController) decisionController.render(data);
    var state = el('evidence-state');
    var ruleSource = el('evidence-rule-source');
    var list = el('interval-list');
    var note = el('evidence-note');
    list.replaceChildren();
    note.replaceChildren();
    ruleSource.hidden = true;
    ruleSource.textContent = '';
    if (data.modelStatus === 'unverified') {
      state.textContent = data.modelMessage;
      note.textContent = '请核对原档的日线复权来源。切换图表周期不会改变拟合依据。';
      return;
    }
    if (data.modelStatus && data.modelStatus !== 'ok') {
      state.textContent = data.modelStatus === 'loading' ? '行情可先浏览，模型结果独立读取中…' : data.modelStatus === 'error'
        ? '模型结果读取失败：' + (data.modelMessage || '未知错误')
        : '当前没有可用的已发布模型结果。';
      var retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'retry-button evidence-retry-button';
      retry.textContent = '重试读取';
      retry.addEventListener('click', function () { void loadModel(sequence); });
      note.appendChild(retry);
      var action = document.createElement('a');
      action.href = context.assetType === 'stock' ? 'stock.html?code=' + encodeURIComponent(context.stockCode) : context.from;
      action.textContent = '回标的页发起计算';
      note.appendChild(action);
      return;
    }
    ruleSource.hidden = false;
    ruleSource.textContent = (Reader.globalAsset(readOnly, context) && data.ruleLabel ? data.ruleLabel + '。' + data.ruleSource : RuleLabels.RULES.box.source) +
      (Core.researchNote(data) ? ' ' + Core.researchNote(data) : '');
    var evidence = evidenceFor(data, selectedScale);
    var bands = intervalRows(data, selectedScale);
    state.textContent = '证据：' + (evidence && evidence.label || '证据状态不可用');
    if (!evidence || !evidence.show) {
      // Keep main's four explicit reason labels, but missing fields alone do not
      // prove that an archived scale was never computed.
      var hiddenIndicator = data.top && data.top.indicators && data.top.indicators[selectedScale];
      var hiddenReason = bands.length ? 'not_formal' : hiddenIndicator && RuleLabels.emptyReason(data.top, selectedScale, false, false);
      state.textContent = RuleLabels.reasonText(hiddenReason) || state.textContent;
      note.textContent = '当前证据不允许显示区间数值。';
      return;
    }
    if (!bands.length) {
      var indicator = data.top && data.top.indicators && data.top.indicators[selectedScale];
      var signal = indicator && (indicator.empty_reason || indicator.signal_status) || data.top && data.top.signal_status;
      var emptyReason = signal === 'no_qualified_fit' ? 'no_fit' :
        signal === 'not_computed' ? 'not_computed' : indicator && RuleLabels.emptyReason(data.top, selectedScale, false, true);
      state.textContent = RuleLabels.reasonText(emptyReason) || '当前尺度没有可核对区间';
      note.textContent = '没有区间不等于没有风险；可切换尺度，或在标的页检查拟合及过滤明细。';
      var diagnostics = data.raw && data.raw.research && data.raw.research.filter_diagnostics;
      if (diagnostics) {
        var details = document.createElement('details'), heading = document.createElement('summary');
        heading.textContent = '已经算完，为什么没有区间？'; details.appendChild(heading);
        var explain = document.createElement('p'), steps = diagnostics.sequential_pass || {};
        explain.textContent = '全尺度完成 ' + diagnostics.completed + ' 个窗口。按顺序筛选后剩余：方向 ' +
          steps.B_negative + ' → 形状参数 ' + steps.m_0_1_to_0_9 + ' → 振荡参数 ' + steps.omega_6_to_13 +
          ' → 临界点在之后0–90个交易日 ' + steps.ahead_0_to_90 + '；完整周期1.5口径最终 ' +
          diagnostics.cycles_1_5_qualified + ' 个。另有 ' + diagnostics.tc_inside_sample +
          ' 个最优拟合的临界点落在历史样本内。这里是拟合筛选数量，不是涨跌概率。';
        details.appendChild(explain); note.appendChild(details);
      }
      return;
    }
    bands.forEach(function (band, index) {
      var policy = Core.bandEvidencePolicy(evidence.code, band);
      var bandEvidence = Core.bandEvidenceCode(evidence.code, band);
      var id = policy.draw
        ? Core.intervalId(selectedScale, band) : 'unrecorded:' + selectedScale + ':' + index;
      var row = document.createElement('button');
      row.type = 'button';
      row.className = 'interval-row';
      row.dataset.bandId = id;
      row.dataset.scale = selectedScale;
      row.setAttribute('aria-pressed', String(context.focus === id));
      var title = document.createElement('strong');
      title.textContent = band.source === 'scale_window'
        ? '已发布区间' : Clusters.label(band) || (index ? '次级簇' : '主簇');
      if (band.q80_date < (context.asof || data.marketAsOf || data.modelAsOf || '')) title.textContent += ' · 历史区间已过';
      row.disabled = !policy.draw;
      row.appendChild(title);
      if (policy.showDates) {
        var dates = document.createElement('span');
        dates.textContent = dateRange(band);
        row.appendChild(dates);
      }
      var share = policy.showShare ? Clusters.shareText(band) : '';
      var extra = document.createElement('small');
      if (!policy.draw) {
        extra.textContent = policy.message;
      } else if (bandEvidence === 'descriptive') {
        extra.textContent = (share ? share + '；' : '') + 'n=' + band.n + '；历史分位';
      } else if (bandEvidence === 'research_candidate') {
        extra.textContent = (share ? share + '；' : '') + '研究候选区间，非正式提醒；占比不是概率';
      } else if (band.source === 'scale_window') {
        extra.textContent = '发布的时间窗，不代表概率';
      } else {
        extra.textContent = share ? share + '；不是概率' : '不是概率';
      }
      row.appendChild(extra);
      row.addEventListener('click', function () {
        if (selectedPeriod !== 'd') void selectPeriod('d');
        selectScale(selectedScale, true);
        context.focus = id;
        chart.focusBand(Object.assign({}, band, { scale: selectedScale, id: id }));
        updateAddress(selectedScale, id);
        renderEvidence(current, selectedScale);
      });
      list.appendChild(row);
    });
    note.textContent = Clusters.NOTE || '区间占比不是概率。';
  }

  function updateAddress(scale, focus) {
    var params = new URLSearchParams(root.location.search);
    params.set('scale', scale);
    if (focus) params.set('focus', focus);
    else params.delete('focus');
    root.history.replaceState(null, '', root.location.pathname + '?' + params.toString());
  }

  function selectScale(scale, preserveFocus) {
    context.scale = scale;
    scales.forEach(function (value) {
      var button = document.querySelector('[data-scale="' + value + '"]');
      button.setAttribute('aria-pressed', String(value === scale));
    });
    el('scale-current').textContent = scaleLabels[scale] || scale;
    if (!preserveFocus) toggleScales(false);
    if (chart && selectedPeriod === 'd') chart.setScale(scale);
    if (!preserveFocus) {
      context.focus = '';
      updateAddress(scale, '');
    }
    if (current) renderEvidence(current, scale);
  }

  function toggleScales(open) {
    el('scale-selector').hidden = !open;
    el('scale-toggle').setAttribute('aria-expanded', String(open));
  }

  function publishDisplay(indicators) {
    var detail = {
      code: context.stockCode || context.code, name: current && current.name || el('asset-name').textContent,
      asof: playing() ? page.dataset.playhead : context.asof || current && (current.modelAsOf || current.asof) || '',
      period: labelForPeriod[selectedPeriod], replay: !!playing(),
      indicators: indicators
    };
    root.LPPLChartContext = detail;
    document.dispatchEvent(new CustomEvent('lppl:chart-context', {detail:detail}));
  }

  function drawPrice() {
    if (!current || isMinute(selectedPeriod) || playing()) return;
    // A price-only replay never extends beyond the selected model archive.
    displayBars = root.ChartTimeline.aggregate(current.bars, selectedPeriod);
    timeline.setBars(displayBars, selectedPeriod);
    var daily = selectedPeriod === 'd';
    if (daily) {
      chart.setData(chartPayload(futureBars ? Object.assign({}, current, {bars:futureBars}) : current));
    } else {
      // A published daily interval and a calendar week do not share a time axis.
      chart.setData({bars:futureBars ? root.ChartTimeline.aggregate(futureBars, selectedPeriod) : displayBars,
        frequency:selectedPeriod, assetType:current.assetType, market:current.market, code:current.code,
        quoteMeta:current.quoteMeta || null});
    }
    el('price-mode-note').textContent = daily ? dailyPriceNote(current) :
      labelForPeriod[selectedPeriod] + '按交易日聚合，日期为该段最后一个交易日。末根可能未收完。切回日线查看模型区间和事件。';
    renderCalendarNotice(current);
  }

  // Only look up a dated result on explicit request. No latest-result fallback.
  async function paperArchive(day) {
    var requestContext = Object.assign({}, context, {asof:day});
    var result = await Reader.historical(LPPL, requestContext);
    if (result.asof !== day || !result.raw || result.raw.asof !== day) throw new Error('日期不符');
    var data = context.assetType === 'index' ? Core.assembleIndexData(context.code, result) :
      Core.assembleStockData(context.code, result.raw,
        Object.assign({}, result.market, {price:result.bars, asof:day, cutoff:day}), null);
    data = checkArchiveBasis(data);
    if (data.modelStatus === 'unverified') throw new Error(data.modelMessage);
    var rows = [];
    var evidenceNames = {dev:'开发样本', cal:'校准样本', test:'检验样本', cal_fragile:'校准不稳定',
      research_candidate:'研究候选', descriptive:'描述统计'};
    scales.forEach(function (scale) {
      var ev = evidenceFor(data, scale);
      if (!ev.show) return;
      intervalRows(data,scale).forEach(function (band) {
        if (band.q20_date && band.q80_date && Core.bandEvidencePolicy(ev.code,band).showDates) {
          rows.push((scaleLabels[scale] || scale) + ' · ' + dateRange(band) + ' · ' + (evidenceNames[ev.code] || ev.label));
        }
      });
    });
    return {day:day, rows:rows, id:result.raw.prediction_id || '', first:result.raw.first_visible_at || ''};
  }

  function replayFrame(count) {
    if (paper && count === null) paper.render(null, displayBars, selectedPeriod);
    if (count === null) {
      delete page.dataset.playhead;
      delete page.dataset.replaying;
      periodState(selectedPeriod, false);
      drawPrice();
      if (replayView) chart.setVisibleRange(replayView);
      replayView = null;
      if (drawing) {
        drawing.setDrawingsVisible(savedDrawing);
        drawing.setEditable(!!document.fullscreenElement || fullscreenCard.classList.contains('chart-expanded'));
      }
      if (current) renderMarketMetadata(current);
      return;
    }
    var start = !page.dataset.replaying;
    var view = chart.getVisibleRange();
    if (start) {
      replayView = view;
      page.dataset.replaying = 'true';
      ++intradayRequest;
      periodState(selectedPeriod, false);
      el('intraday-notice').hidden = true;
      if (drawing) {
        savedDrawing = drawing.drawingsVisible();
        drawing.setEditable(false);
      }
      if (root.LPPLAssistant && root.LPPLAssistant.isOpen()) root.LPPLAssistant.close();
      toggleScales(false);
    }
    var prefix = displayBars.slice(0, count);
    page.dataset.playhead = prefix[count-1].date;
    // Deliberately supply price only. No asof primitive, decisions, future markers or events.
    chart.setData({bars:prefix, frequency:selectedPeriod, replay:true,
      assetType:current && current.assetType, market:current && current.market,
      code:current && current.code, quoteMeta:current && current.quoteMeta || null});
    if (paper) paper.render(count, displayBars, selectedPeriod);
    if (drawing) drawing.setDrawingsVisible(false);
    var span = view && view.to > view.from ? view.to - view.from : 80;
    if (start) span = Math.min(span, 120);
    if (count > 1) chart.setVisibleRange({from:Math.max(0, count - 1 - span), to:count - 1});
    setText('studio-basis', labelForPeriod[selectedPeriod] + ' · 回放至 ' + page.dataset.playhead +
      (context.assetType==='stock' ? ' · '+(Core.modelAdjustmentLabel(current.adjustment,'stock') || '复权口径未标注') : ''));
    if (start && !document.fullscreenElement && !fullscreenCard.classList.contains('chart-expanded')) {
      fullscreenCard.scrollIntoView({block:'start', behavior:'instant'});
    }
  }

  function minuteData(period) {
    var key = context.stockCode + ':' + period;
    var cached = minuteCache.get(key);
    if (cached && Date.now() < cached.expires) return cached.promise;
    var entry = { expires:Infinity };
    entry.promise = Reader.timed(function () { return LPPL.stock.kline(context.stockCode, period); }, '分钟行情')
      .then(function (data) {
        if (!data || data.schema !== 'kline_obv.v1' ||
            (data.code && String(data.code).replace(/^(sh|sz|bj)/i, '') !== context.stockCode) ||
            (data.period && String(data.period) !== period) || !LPPLChart.toIntradayCandles(data.bars).length) {
          throw new Error('分钟行情与所选标的或周期不符，或没有可用的 K 线');
        }
        entry.expires = Date.now() + 60000;
        return data;
      }).catch(function (error) {
        minuteCache.delete(key);
        throw error;
      });
    minuteCache.set(key, entry);
    return entry.promise;
  }

  function periodState(period, loading) {
    el('period-selector').setAttribute('aria-busy', String(!!loading));
    fullscreenCard.querySelectorAll('button[data-period]').forEach(function (button) {
      button.disabled = !!page.dataset.replaying;
      button.setAttribute('aria-pressed', String(button.dataset.period === selectedPeriod));
      button.classList.toggle('period-pending', !!loading && button.dataset.period === period);
    });
  }

  async function selectPeriod(period) {
    if (!chart || !Object.hasOwn(labelForPeriod, period) || (isMinute(period) &&
        (context.assetType !== 'stock' || context.market !== 'cn' || context.asof))) return;
    if (playing()) return;
    var run = ++intradayRequest;
    var notice = el('intraday-notice'), data;
    if (period === selectedPeriod) {
      periodState(period, false);
      notice.hidden = !isMinute(period);
      notice.textContent = !isMinute(period) ? '' : '分钟线不显示 LPPLS 区间。';
      return;
    }
    if (isMinute(period)) {
      periodState(period, true);
      notice.hidden = false;
      notice.textContent = '正在读取 ' + period + ' 分钟行情，仍显示' + labelForPeriod[selectedPeriod] + '。';
      try {
        data = await minuteData(period);
      } catch (error) {
        if (run !== intradayRequest) return;
        periodState(period, false);
        notice.textContent = period + ' 分钟行情读取失败，已保留原图。再点该周期重试。' + (error.message || '');
        return;
      }
      if (run !== intradayRequest) return;
    }
    var previous = chart.getVisibleRange();
    if (previous) periodViews.set(selectedPeriod, previous);
    selectedPeriod = period;
    periodState(period, false);
    page.dataset.period = period;
    el('scale-picker').hidden = period !== 'd';
    el('obv-caption').hidden = !isMinute(period);
    notice.hidden = !isMinute(period);
    if (!isMinute(period)) {
      activeIntradayMetadata = null;
      if (current) {
        drawPrice();
      } else {
        chart.setData({ bars: [] });
        void load();
      }
    } else {
      timeline.setBars([], period);
      activeIntradayMetadata = {period:period, status:'ready', source:data.source, limits:data.limits || {}};
      el('calendar-notice').hidden = true;
      el('price-mode-note').textContent = period + ' 分钟 K 线、成交量与 OBV。';
      chart.setIntraday(data);
      var limits = data.limits || {};
      el('obv-caption').textContent = 'OBV 背离为' + (data.note || '历史形态描述') +
        '；分钟线仅含最近约 ' + (limits.n_bars || data.bars.length) +
        ' 根（' + (limits.first || '—') + '–' + (limits.last || '—') + '）';
      notice.textContent = '分钟线不显示 LPPLS 区间。';
    }
    renderMarketMetadata(current || {});
    if (periodViews.has(period)) chart.setVisibleRange(periodViews.get(period));
  }

  function setText(id, value) {
    el(id).textContent = String(value == null ? '' : value);
  }

  function setOptionalText(id, value) {
    var node = el(id), text = value == null ? '' : String(value);
    node.textContent = text;
    node.hidden = !text;
  }

  function setMetaField(id, value) {
    var node = el(id), text = value == null ? '' : String(value);
    node.textContent = text;
    node.hidden = !text;
    var label = node.previousElementSibling;
    if (label && label.tagName === 'DT') label.hidden = !text;
  }

  function renderMarketMetadata(data) {
    var metadata = Core.marketMetadata(data, selectedPeriod, activeIntradayMetadata);
    setMetaField('market-date', metadata.marketDate);
    setMetaField('data-source', metadata.dataSource);
    if (playing()) return;
    var basis = Core.modelAdjustmentLabel(data.adjustment, data.assetType);
    var stock = context.assetType === 'stock';
    var adjustedChart = stock && !isMinute(selectedPeriod) && Core.adjustedStockBasis(data.adjustment);
    var priceLabel = ['hfq', 'qfq'].includes(data.adjustment) ? basis + '价' : '复权价';
    setText('studio-symbol', (data.name || data.symbol || '') + (adjustedChart ? ' · ' + priceLabel : ''));
    if (basis === '供应商原价（复权未核实）') basis = '供应商原价';
    var unit = isMinute(selectedPeriod) ? selectedPeriod + ' 分钟 · 不复权' :
      context.assetType === 'stock' ? basis || '复权口径未标注' : '';
    var info = ['w','m'].includes(selectedPeriod) ? '末根按已有日线合成' : '';
    setText('studio-basis', [futureBars ? '后来走势' : '', info, unit && '图上行情 ' + unit].filter(Boolean).join(' · '));
    if (unit) {
      var divider = document.createElement('span');
      divider.className = 'basis-divider';
      divider.textContent = ' ｜ ';
      var inputs = document.createElement('span');
      inputs.className = 'basis-fit';
      inputs.textContent = data.modelStatus === 'unverified' ? 'LPPLS 暂停 · 复权待核实' :
        'LPPLS 日线拟合 ' + Core.fitBasisLabel(data);
      el('studio-basis').append(divider, inputs);
    }
  }

  function drawHeader(data) {
    setText('asset-name', data.name);
    setText('studio-symbol', data.name);
    var workspace = el('studio-workspace');
    var supported = context.market === 'cn' && (context.assetType === 'index'
      ? /^(sh000001|sh000016|sh000300|sh000905|sh000688|sz399001|sz399006)$/.test(context.code)
      : /^(60|68|00|30|43|83|87|92)\d{4}$/.test(context.stockCode));
    workspace.hidden = !supported;
    if (supported) workspace.href = 'research-workspace.html?kind=' + context.assetType +
      '&code=' + encodeURIComponent(context.stockCode || context.code) + (context.asof ? '&asof=' + context.asof : '');
    setText('asset-code', data.displayCode || data.symbol);
    setOptionalText('asset-exchange', data.exchange);
    setOptionalText('asset-type', Core.assetTypeLine(data));
    var trading = data.tradingStatus ? '交易状态：' + data.tradingStatus : '交易状态：未知（源未提供）';
    setOptionalText('trading-status', trading);
    setText('identity-strip-name', data.name);
    setText('identity-strip-code', data.displayCode || data.symbol);
    setOptionalText('identity-strip-meta', [data.exchange, data.quoteUnit, trading].filter(Boolean).join(' · '));
    updateIdentityStrip();
    setOptionalText('model-date', data.modelStatus === 'unverified' ? '待核实原档 ' + (data.modelAsOf || '') :
      data.modelStatus === 'loading' ? '模型日期 读取中' :
      data.modelStatus !== 'ok' ? '模型日期 未读到' : data.modelAsOf ? '模型日期 ' + data.modelAsOf : '');
    var asofTag = el('asof-tag');
    asofTag.hidden = !context.asof;
    asofTag.textContent = context.asof
      ? '历史截止日 ' + context.asof + ' · 封存回放' : '';
    renderMarketMetadata(data);
    setMetaField('model-version', Core.modelVersionLabel(data.modelVersion));
    setMetaField('prediction-id', data.predictionId);
    setMetaField('volume-unit', Core.volumeUnitLabel(data.volumeUnit));
    setMetaField('model-adjustment', Core.fitBasisLabel(data));
    setMetaField('first-visible', Share.visibility(data) || '未知');
    setMetaField('stale-state', data.stale ? '已过期' + (data.staleReason ? '：' + data.staleReason : '') :
      data.freshness === 'not_established' ? '' : '按已发布截止日查看；不代表实时行情');
    el('index-replay').hidden = data.assetType !== 'index' || context.market !== 'cn';
    el('index-replay').href = 'index.html?code=' + encodeURIComponent(data.symbol) +
      (context.asof ? '&asof=' + encodeURIComponent(context.asof) : '');
    el('index-replay').textContent = '完整诊断';
    var stockLink = el('stock-workbench-link');
    if (stockLink) {
      var showStockLink = data.assetType === 'stock' && context.market === 'cn' && !!context.stockCode;
      stockLink.hidden = !showStockLink;
      if (showStockLink) stockLink.href = 'stock.html?code=' + encodeURIComponent(context.stockCode);
    }
  }

  function renderAsofNotice(data) {
    var notice = el('asof-notice');
    var visible = !!context.asof;
    notice.hidden = !visible;
    notice.textContent = visible
      ? (data.historyFallback ? '价格来自已发布历史行情。' : '只读查看此日期的封存结果。') +
        '历史重放不等同于当时发布。'
      : '';
  }

  function renderCalendarNotice(data) {
    if (selectedPeriod !== 'd') {
      el('calendar-notice').hidden = true;
      return;
    }
    var bands = LPPLChart.bandsForAllScales(chartPayload(data));
    var last = data.bars[data.bars.length - 1];
    var lastDate = last && (last.date || last.time);
    var missing = LPPLChart.needsCalendarCoverage(bands, lastDate, data.future_calendar);
    el('calendar-notice').hidden = !missing;
  }

  function findEvent(data, focus) {
    var events = data && data.eventRows || [];
    return events.find(function (event) { return event.id === focus; }) || null;
  }

  function moduleState(id, text) { el(id).textContent = text; }

  function checkArchiveBasis(data) {
    if (data.assetType === 'stock' && !data.modelAdjustment && data.market === 'cn' && Reader.stockAdjustment)
      data = Object.assign({}, data, { modelAdjustment: Reader.stockAdjustment(data.raw) });
    return Core.checkStockFit(data);
  }

  function present(data, preserveView) {
    data = Core.withRule(checkArchiveBasis(data), context.rule);
    if (data.modelStatus === 'unverified') moduleState('model-status', '复权依据待核实，已保留行情');
    var view = preserveView && chart.getVisibleRange ? chart.getVisibleRange() : null;
    current = data;
    if (longHorizon) longHorizon.render(data);
    if (aftershock) aftershock.render(data);
    if (root.LPPLGlobalEvents && Reader.globalAsset(readOnly,context)) {
      var eventView=root.LPPLGlobalEvents.model(data,context);
      root.LPPLGlobalEvents.render(document,eventView,function(event){chart.focusDate(event.date,event.id);context.focus=event.id;updateAddress(context.scale,event.id);});
      data.eventRows=eventView.markers;data.events=eventView.markers;activeEvents=eventView.markers;
    }
    var lastBar = data.bars[data.bars.length - 1] || {};
    page.dataset.code = data.symbol;
    page.dataset.barCount = String(data.bars.length);
    page.dataset.lastBarDate = String(lastBar.date || lastBar.time || '');
    page.dataset.lastClose = String(lastBar.close == null ? '' : lastBar.close);
    page.dataset.modelAsOf = String(data.modelAsOf || '');
    page.dataset.marketAsOf = String(data.marketAsOf || '');
    page.dataset.modelStatus = String(data.modelStatus || '');
    page.dataset.researchRule = data.researchRule;
    var displayMode = dailyPriceMode(data);
    page.dataset.priceMode = displayMode;
    el('price-mode-note').textContent = isMinute(selectedPeriod)
      ? '分钟 K 线与成交量；OBV 背离为历史形态描述。'
      : dailyPriceNote(data);
    drawHeader(data);
    if (drawing && !playing()) drawing.setContext({ symbol: data.symbol || context.code, asof: context.asof || '' });
    drawPrice();
    renderEvidence(data, context.scale);
    renderCalendarNotice(data);
    renderAsofNotice(data);
    if (!playing()) {
      if (view && chart.setVisibleRange) chart.setVisibleRange(view);
      else if (selectedPeriod === 'd') applyInitialFocus(data);
    }
    el('loading').hidden = true;
    el('share-card').disabled = false;
    el('share-screenshot').disabled = false;
    page.dataset.loaded = 'true';
  }

  function presentStock() {
    if (!activeMarket) return;
    var data = Core.assembleStockData(context.code, activeModel, activeMarket, null, modelError);
    if (data.modelStatus !== 'error') data.modelStatus = modelStatus;
    else moduleState('model-status', '模型读取失败；行情仍可用');
    data.eventRows = activeEvents;
    data.events = activeEvents;
    present(data, !!current);
  }

  async function loadMarket(request) {
    moduleState('market-status', '行情读取中');
    try {
      var market = await Reader.timed(function () { return LPPL.stock.market(context.stockCode); }, '行情');
      if (request !== sequence) return;
      Core.assembleStockData(context.code, null, market, null);
      activeMarket = market;
      moduleState('market-status', market.stale ? '行情：过期缓存可浏览' : '行情已就绪');
      el('error-panel').hidden = true;
      presentStock();
    } catch (error) {
      if (request !== sequence) return;
      // Existing adapter archive remains usable when the quote API is down.
      try {
        var saved = activeModel || await Reader.timed(function () { return LPPL.stock.latest(context.stockCode); }, '已发布行情原档');
        if (request !== sequence) return;
        activeMarket = Reader.stockMarketFromArchive(saved, context);
        moduleState('market-status', '行情更新失败；显示原档 ' + activeMarket.asof);
        presentStock();
        var archivedBasis = Core.modelAdjustmentLabel(activeMarket.adjustment, 'stock');
        var archiveLabel = ['后复权','前复权'].includes(archivedBasis) ? archivedBasis + '原档' : '行情原档';
        el('error-message').textContent = '暂时无法更新行情，显示 ' + activeMarket.asof + ' ' + archiveLabel + '。';
        el('error-message').title = error.message === 'Failed to fetch' ? '暂时无法连接行情服务' : String(error.message || '');
        el('error-panel').hidden = false; el('retry-button').hidden = false;
        return;
      } catch (_) { /* Preserve the original quote failure if no archive exists. */ }
      if (request !== sequence) return;
      moduleState('market-status', '行情读取失败');
      showError(error);
    }
  }

  async function loadModel(request) {
    if (context.market !== 'cn') return load();
    if (context.asof || context.assetType === 'index') return load();
    var run = ++modelRequest;
    modelStatus = 'loading'; modelError = null;
    moduleState('model-status', '模型独立读取中');
    if (current) renderEvidence(Object.assign({}, current, { modelStatus: 'loading' }), context.scale);
    try {
      var model = await Reader.timed(function () { return LPPL.stock.latest(context.stockCode); }, '模型');
      if (request !== sequence || run !== modelRequest) return;
      activeModel = model;
      modelStatus = model ? 'ok' : 'missing';
      moduleState('model-status', model ? '模型已读取' : '尚未发布模型 · 可点右上角「个股诊断 / 发起计算」');
    } catch (error) {
      if (request !== sequence || run !== modelRequest) return;
      modelStatus = 'error'; modelError = error;
      moduleState('model-status', '模型读取失败；行情仍可用');
    }
    presentStock();
  }

  function renderEvents(result) {
    var list = el('event-list'); list.replaceChildren();
    result.rows.slice(0, 20).forEach(function (event) {
      var button = document.createElement('button');
      button.type = 'button'; button.className = 'event-row';
      button.textContent = [event.date, event.label, event.source && '来源 ' + event.source,
        event.knownAt && '发布时间 ' + event.knownAt].filter(Boolean).join(' · ');
      button.addEventListener('click', function () {
        if (chart) chart.focusDate(event.date, event.id);
        context.focus = event.id; updateAddress(context.scale, event.id);
      });
      list.appendChild(button);
    });
    el('events-note').textContent = result.excluded ? '历史视图排除了 ' + result.excluded + ' 条未证明在截止日已知的事件。' :
      result.rows.length ? '事件来源与时间分别保留；未知发布时间不作为当时已知的证据。' : '没有读到可展示事件，不等于该标的没有事件。';
  }

  async function loadEvents(request) {
    var run = ++eventRequest;
    var eventsCard = el('events-card'), eventsStatus = el('events-status');
    if (context.assetType !== 'stock' || context.market !== 'cn') {
      eventsCard.hidden = true;
      eventsStatus.hidden = true;
      return;
    }
    eventsCard.hidden = false;
    eventsStatus.hidden = false;
    if (Reader.globalAsset(LPPL,context)) {
      moduleState('events-status','资讯随对应截止日结果读取');
      el('events-retry').disabled=false;return;
    }
    moduleState('events-status', '事件独立读取中');
    try {
      var payload = await Reader.timed(function () { return LPPL.events(); }, '事件');
      if (request !== sequence || run !== eventRequest) return;
      var result = Reader.eventsFor(payload, context.stockCode, context.asof);
      activeEvents = result.rows;
      moduleState('events-status', payload ? '事件已读取' : '事件快照未读到');
      renderEvents(result);
      if (current) {
        current.eventRows = activeEvents; current.events = activeEvents;
        present(current, true);
        var focused = findEvent(current, context.focus);
        if (focused && !playing() && selectedPeriod === 'd') chart.focusDate(focused.date, focused.id);
      }
    } catch (error) {
      if (request !== sequence || run !== eventRequest) return;
      moduleState('events-status', '事件读取失败；行情仍可用');
      el('events-note').textContent = error.message;
    }
  }

  function applyInitialFocus(data) {
    if (!context.focus) return;
    for (var i = 0; i < scales.length; i += 1) {
      var scale = scales[i];
      var rows = intervalRows(chartPayload(data), scale);
      for (var j = 0; j < rows.length; j += 1) {
        var id = Core.intervalId(scale, rows[j]);
        if (id === context.focus) {
          selectScale(scale, true);
          chart.focusBand(Object.assign({}, rows[j], { scale: scale, id: id }));
          renderEvidence(data, scale);
          return;
        }
      }
    }
    var event = findEvent(data, context.focus);
    if (event && event.date) chart.focusDate(event.date, event.id);
  }

  function sameOriginReturn() {
    if (!document.referrer) return false;
    try {
      var referrer = new URL(document.referrer);
      var relative = referrer.pathname.split('/').pop() + referrer.search;
      return referrer.origin === root.location.origin && relative === context.from;
    } catch (_) { return false; }
  }

  el('studio-jump').addEventListener('click', function (event) {
    event.preventDefault();
    el('chart-card').scrollIntoView({block:'start', behavior:'instant'});
    el('chart-card').focus({preventScroll:true});
  });
  el('return-link').href = context.from;
  el('return-link').addEventListener('click', function (event) {
    if (sameOriginReturn()) {
      event.preventDefault();
      root.history.back();
    }
  });

  scales.forEach(function (scale) {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'scale-button';
    button.dataset.scale = scale;
    button.setAttribute('aria-pressed', String(scale === context.scale));
    button.textContent = scaleLabels[scale];
    button.addEventListener('click', function () { selectScale(scale, false); });
    el('scale-selector').appendChild(button);
  });
  el('scale-current').textContent = scaleLabels[context.scale] || context.scale;
  el('scale-toggle').addEventListener('click', function () { toggleScales(el('scale-selector').hidden); });
  document.addEventListener('click', function (event) {
    if (!el('scale-selector').hidden && !el('scale-picker').contains(event.target)) toggleScales(false);
  });
  el('period-selector').hidden = context.assetType !== 'stock' || context.market !== 'cn' || !!context.asof;
  // Keep the original minute switch for mainland stocks. Indices and archives get daily+.
  if (el('period-selector').hidden) {
    el('period-selector').querySelector('[data-period="d"]').remove();
  } else {
    el('frequency-day').remove();
    el('period-selector').before(el('studio-frequency'));
  }
  page.dataset.period = selectedPeriod;
  page.querySelectorAll('button[data-period]').forEach(function (button) {
    button.addEventListener('click', function () { void selectPeriod(button.dataset.period); });
  });

  el('retry-button').addEventListener('click', function () { void load(); });
  el('events-retry').addEventListener('click', function () {
    if (readOnly!==LPPL) { void load(); return; }
    if (Reader.globalAsset(LPPL,context)) { LPPL.global.clearCache(context.code,context.asof);void load(); }
    else void loadEvents(sequence);
  });

  var drawer = el('evidence-panel');
  var identityStrip = el('identity-strip');
  var identityFrame = 0;
  var lastObservedWidth = 0;
  var lastObservedHeight = 0;
  function updateIdentityStrip() {
    if (!identityStrip) return;
    var anchor = page.querySelector('.asset-line');
    var nav = document.querySelector('.odn');
    var navBottom = nav ? Math.max(0, Math.min(160, nav.getBoundingClientRect().bottom)) : 0;
    var bounds = page.getBoundingClientRect();
    // The floating strip must never cover price readouts, drawing tools or study controls.
    var graph = el('chart-card').getBoundingClientRect();
    var overlaps = graph.bottom > navBottom && graph.top < root.innerHeight;
    var nextHidden = !current || !anchor || overlaps || anchor.getBoundingClientRect().bottom > navBottom;
    if (identityStrip.hidden !== nextHidden) identityStrip.hidden = nextHidden;
    if (nextHidden) return;
    var topVal = (navBottom + 8) + 'px';
    var leftVal = Math.max(12, bounds.left + 20) + 'px';
    var widthVal = Math.max(280, Math.min(780, bounds.width - 40)) + 'px';
    if (identityStrip.style.top !== topVal) identityStrip.style.top = topVal;
    if (identityStrip.style.left !== leftVal) identityStrip.style.left = leftVal;
    if (identityStrip.style.width !== widthVal) identityStrip.style.width = widthVal;
  }
  function scheduleIdentityStrip() {
    if (identityFrame) return;
    identityFrame = root.requestAnimationFrame(function () { identityFrame = 0; updateIdentityStrip(); });
  }
  root.addEventListener('scroll', scheduleIdentityStrip, { passive: true });
  root.addEventListener('resize', scheduleIdentityStrip, { passive: true });
  if (root.ResizeObserver) {
    new root.ResizeObserver(function (entries) {
      var rect = entries && entries[0] && entries[0].contentRect;
      var w = rect ? Math.round(rect.width) : 0;
      var h = rect ? Math.round(rect.height) : 0;
      if (w === lastObservedWidth && h === lastObservedHeight) return;
      lastObservedWidth = w;
      lastObservedHeight = h;
      scheduleIdentityStrip();
    }).observe(page);
  }
  el('micro-toggle').addEventListener('click', function () {
    var open = el('micro-panel').hidden;
    el('micro-panel').hidden = !open;
    el('micro-toggle').setAttribute('aria-expanded', String(open));
    if (open) void loadMicroAnalysis();
  });
  var evidenceToggle = el('evidence-toggle');
  var mobile = root.matchMedia('(max-width:600px)');
  function evidenceOpen(open) {
    drawer.hidden = !open;
    evidenceToggle.setAttribute('aria-expanded', String(open));
    evidenceToggle.textContent = open ? '收起证据' : '查看区间与证据';
    drawer.setAttribute('role', open && mobile.matches ? 'dialog' : 'complementary');
    if (open && mobile.matches) drawer.setAttribute('aria-modal', 'true');
    else drawer.removeAttribute('aria-modal');
    document.body.classList.toggle('chart-modal-lock', open && mobile.matches);
    if (open && mobile.matches) el('evidence-close').focus();
    if (!open) evidenceToggle.focus({ preventScroll: true });
  }
  drawer.hidden = mobile.matches;
  evidenceToggle.setAttribute('aria-expanded', String(!drawer.hidden));
  evidenceToggle.textContent = drawer.hidden ? '查看区间与证据' : '收起证据';
  evidenceToggle.addEventListener('click', function () { evidenceOpen(drawer.hidden); });
  el('evidence-close').addEventListener('click', function () { evidenceOpen(false); });
  drawer.addEventListener('keydown', function (event) {
    if (!mobile.matches || drawer.hidden || event.key !== 'Tab') return;
    var targets = Array.from(drawer.querySelectorAll('button:not(:disabled),a[href]')).filter(function (node) { return !node.hidden; });
    var first = targets[0], last = targets[targets.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  mobile.addEventListener('change', function () { evidenceOpen(!mobile.matches); });

  var fullscreenCard = el('chart-card');
  function fullscreenState(active) {
    el('fullscreen-exit').hidden = !active;
    if (drawing) drawing.setEditable(active && !playing());
    el('chart-fullscreen').setAttribute('aria-pressed', String(active));
    el('chart-fullscreen').textContent = active ? '退出全屏' : '全屏图表';
    if (active) el('fullscreen-exit').focus();
    else el('chart-fullscreen').focus({ preventScroll: true });
  }
  async function exitFullscreen() {
    if (document.fullscreenElement) await document.exitFullscreen();
    fullscreenCard.classList.remove('chart-expanded'); fullscreenState(false);
  }
  el('chart-fullscreen').addEventListener('click', async function () {
    if (document.fullscreenElement || fullscreenCard.classList.contains('chart-expanded')) return exitFullscreen();
    try {
      if (!fullscreenCard.requestFullscreen) throw new Error('fullscreen unavailable');
      await fullscreenCard.requestFullscreen();
    } catch (_) { fullscreenCard.classList.add('chart-expanded'); }
    fullscreenState(true);
  });
  el('fullscreen-exit').addEventListener('click', function () { void exitFullscreen(); });
  document.addEventListener('fullscreenchange', function () { fullscreenState(!!document.fullscreenElement); });
  document.addEventListener('keydown', function (event) {
    var targetTag = event.target && event.target.tagName;
    if (event.key === 'Escape' && !el('scale-selector').hidden) {
      toggleScales(false); el('scale-toggle').focus(); return;
    }
    if (document.querySelector('dialog[open]') || event.key !== 'Escape' || event.isComposing || event.keyCode === 229 ||
        targetTag === 'INPUT' || targetTag === 'TEXTAREA') return;
    if (fullscreenCard.classList.contains('chart-expanded')) { void exitFullscreen(); return; }
    if (!drawer.hidden && mobile.matches) evidenceOpen(false);
  });

  function researchCard() {
    var record = Share.record(current, context, evidenceFor(current, context.scale), intervalRows(current, context.scale), Core.bandEvidencePolicy, Core.bandEvidenceCode);
    Object.assign(record, Share.marketFields(current, selectedPeriod, activeIntradayMetadata, Core));
    record.fitBasis = Core.fitBasisLabel(current);
    record.rule = current.researchRule; record.ruleLabel = current.ruleLabel;
    if (record.note && current.ruleLabel) record.note += ' · ' + current.ruleLabel;
    return record;
  }
  function download(blob, suffix) {
    var url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = 'LPPL-' + current.symbol + '-' + (current.modelAsOf || current.marketAsOf || 'undated') + suffix;
    document.body.appendChild(link); link.click(); link.remove();
    root.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }
  el('share-card').addEventListener('click', function () {
    if (!current || playing()) return;
    download(new Blob([Share.svg(researchCard())], { type: 'image/svg+xml;charset=utf-8' }), '-research.svg');
    el('action-feedback').textContent = '匿名研究卡已下载，含来源、截止日、模型版本和证据；不含自选、笔记或持仓。';
  });
  el('share-screenshot').addEventListener('click', async function () {
    if (!current || !chart || playing()) return;
    var includeDrawings = el('include-drawings').checked;
    var restoreDrawings = drawing && drawing.drawingsVisible();
    try {
      if (drawing) drawing.setVisibleForScreenshot(includeDrawings);
      if (drawing) await new Promise(function (resolve) {
        requestAnimationFrame(function () { requestAnimationFrame(resolve); });
      });
      var shot = chart.takeScreenshot(includeDrawings);
      if (includeDrawings && drawing) drawing.composeScreenshot(shot);
      var lines = Share.lines(researchCard());
      if (root.LPPLChartContext) lines.push([!isMinute(selectedPeriod) ? root.LPPLChartContext.period : '',
        root.LPPLChartContext.indicators, '行情工具，不作信号'].filter(Boolean).join(' · '));
      if (futureBars) lines.push('后来走势：当前行情版本至 ' + futureBars[futureBars.length - 1].date + '；模型仍固定于 ' + context.asof);
      var canvas = Share.screenshot(shot, lines, includeDrawings);
      var blob = await new Promise(function (resolve) { canvas.toBlob(resolve, 'image/png'); });
      if (!blob) throw new Error('图片编码失败');
      download(blob, '-chart.png');
      el('action-feedback').textContent = includeDrawings
        ? '当前图表与证据截图已下载，包含你选择的个人标注。'
        : '当前图表与证据截图已下载；不含私人研究资料。';
    } catch (error) { el('action-feedback').textContent = '截图未完成：' + error.message + '。可使用匿名研究卡。'; }
    finally {
      if (drawing) {
        drawing.setVisibleForScreenshot(restoreDrawings);
        await new Promise(function (resolve) {
          requestAnimationFrame(function () { requestAnimationFrame(resolve); });
        });
      }
    }
  });

  function latestResultsHref() {
    var params = new URLSearchParams(root.location.search);
    params.delete('asof');
    var query = params.toString();
    return root.location.pathname + (query ? '?' + query : '') + root.location.hash;
  }

  function showError(error) {
    el('loading').hidden = true;
    if (!current && decisionController) decisionController.render({
      symbol: context.code, raw: null, top: {}, modelStatus: 'error',
      modelAsOf: context.asof || '', marketAsOf: '', modelMessage: error && error.message
    });
    if (!current && el('terminal-alert-status')) {
      setText('asset-name', context.name || context.stockCode || context.code || '未选择标的');
      setText('terminal-alert-status', error && error.pending ? '当前没有可用记录' : '本次未读到结果');
      setText('terminal-alert-window', '—');
      setText('terminal-alert-detail', '可重试、切换已有记录，或返回原列表。');
    }
    el('error-message').textContent = error && error.pending ? error.message : '读取失败：' + (error && error.message || '未知错误');
    el('error-panel').hidden = false;
    el('retry-button').hidden = false;
    var latestLink = el('latest-results-link');
    latestLink.hidden = !context.asof;
    latestLink.href = latestResultsHref();
  }

  async function load() {
    var request = ++sequence;
    if (drawing) drawing.setContext({ symbol: current && current.symbol || context.code, asof: context.asof || '' });
    el('error-panel').hidden = true;
    el('loading').hidden = !!current;
    if (!context.valid) { showError(new Error(context.invalidReason || '缺少有效的指数或 A 股代码。')); return; }
    if (!context.asof && context.assetType === 'stock' && context.market === 'cn') {
      void loadMarket(request); void loadModel(request); void loadEvents(request);
      return;
    }
    moduleState('market-status', context.asof ? '读取封存行情' : '行情读取中');
    moduleState('model-status', context.asof ? '只读核对历史截止日' : '模型读取中');
    void loadEvents(request);
    try {
      var result = context.asof ? await Reader.historical(LPPL, context) : await Reader.currentResult(LPPL, context);
      if (request !== sequence) return;
      var data;
      if (context.assetType === 'stock' && !context.asof) {
        data = Core.assembleStockData(context.code, result, Reader.marketFromPublished(result, context.stockCode), null);
      } else if (context.assetType === 'stock') {
        var market = Object.assign({}, result.market, { price: result.bars, asof: context.asof, cutoff: context.asof });
        data = Core.assembleStockData(context.code, result.raw, market, null);
      } else data = Core.assembleIndexData(context.code, result);
      data.historyFallback = !!result.historyFallback;
      data.historyNote = result.historyNote || '';
      data.eventRows = activeEvents; data.events = activeEvents;
      data.marketAsOf = data.bars.length ? data.bars[data.bars.length - 1].date : '';
      moduleState('market-status', '行情已就绪');
      moduleState('model-status', context.asof ? '精确截止日封存已读取' : '模型已读取');
      present(data, !!current);
    } catch (error) {
      if (request !== sequence) return;
      moduleState('model-status', context.asof ? '该日封存未就绪；未触发计算' : '数据读取失败');
      showError(error);
    }
  }

  // 个股第一屏三行结论（顶部 / 位置 / 底部）；有这三行时不再重复显示下面的摘要格。
  var microRun = 0, microLoadedFor = '';
  function microAvailable() { return context.assetType === 'stock' && context.market === 'cn' && !context.asof && !!root.LPPLMicroAnalysis; }
  async function loadMicroAnalysis() {
    var Micro = root.LPPLMicroAnalysis, key = context.stockCode + '|' + (current && current.asof || '');
    if (!Micro || microLoadedFor === key) return;
    var run = ++microRun, status = el('micro-status'), body = el('micro-rows');
    function draw(dailyStats, minuteStats) {
      var sparks = Micro.sparks(dailyStats, minuteStats);
      body.replaceChildren();
      Micro.rows(dailyStats, minuteStats).forEach(function (item) {
        var row = document.createElement('tr');
        var name = document.createElement('th'); name.scope = 'row'; name.textContent = item.name;
        var value = document.createElement('td'); value.textContent = item.value;
        var basis = document.createElement('small'); basis.textContent = item.basis; value.appendChild(basis);
        var chartCell = document.createElement('td'); chartCell.className = 'micro-spark-cell'; chartCell.innerHTML = sparks[item.key] || '';
        row.append(name, value, chartCell); body.appendChild(row);
      });
    }
    var dailyStats = Micro.daily(current && current.bars || []);
    draw(dailyStats, null);
    status.textContent = '30 分钟线读取中…';
    try {
      var data = await minuteData('30');
      if (run !== microRun) return;
      if (!data || data.schema !== 'kline_obv.v1') throw new Error('分钟线格式无效');
      draw(dailyStats, Micro.intraday(data.bars));
      status.textContent = '小图是最近 60 个交易日。';
      microLoadedFor = key;
    } catch (error) {
      if (run !== microRun) return;
      status.textContent = '30 分钟线读取失败，只显示日线两项：' + error.message;
    }
  }
  function renderStockConclusion(view, summary) {
    // 行情位置板块只有 A 股个股页有，且只按最新行情算；回放和境外个股不给这一行。
    var shown = root.LPPLStockConclusion.render(document, view, {
      positionHref: context.market === 'cn' && !context.asof
        ? 'stock.html?code=' + encodeURIComponent(context.stockCode) + '#price-position' : ''
    });
    if (summary) summary.hidden = shown;
  }

  function presentAnalysisResult(raw, requested, job) {
    if (requested.symbol !== context.code || !Reader.sameSymbol(raw.symbol, context)) throw new Error('回测结果与当前标的不匹配。');
    var nextContext = Object.assign({}, context, { asof:raw.asof });
    var result = Reader.exactResult(raw, nextContext);
    var data = context.assetType === 'stock'
      ? Core.assembleStockData(context.code, raw, Reader.marketFromPublished(raw, context.stockCode), null)
      : Core.assembleIndexData(context.code, result);
    // Invalidate earlier in-flight page reads before presenting the requested snapshot.
    sequence++;
    context.asof = requested.asof || '';
    futureBars = null; page.dataset.showFuture = 'false';
    el('terminal-show-future').checked = false;
    var params = new URLSearchParams(root.location.search);
    if (context.asof) params.set('asof',context.asof); else params.delete('asof');
    params.set('mode',context.asof ? 'replay' : 'diagnosis');
    root.history.replaceState(null,'',root.location.pathname+'?'+params.toString()+root.location.hash);
    if (terminal && terminal.syncContext) terminal.syncContext();
    data.eventRows=[];data.events=[];activeEvents=[];
    data.marketAsOf=data.bars.length ? data.bars[data.bars.length-1].date : '';
    el('error-panel').hidden=true;
    moduleState('market-status','所选截止日行情已就绪');
    moduleState('model-status',job.status==='complete' ? '本次回测结果已读取' : '当前结果已读取，其他分析继续');
    present(data,!!current);
  }

  try {
    chart = LPPLChart.mount(el('chart-host'), { height: 520 });
    if (root.ChartStudio) root.ChartStudio.attach(chart, publishDisplay);
    timeline = root.ChartTimeline.attach({onChange:replayFrame});
    if (root.ChartPaper) paper = root.ChartPaper.attach({timeline:timeline, context:context, archive:paperArchive,
      loadLong:function (symbol) {
        if (!root.ChartCombo.longSymbols.includes(symbol)) return Promise.resolve({reason:'unpublished'});
        return LPPL.fetchResult(symbol+'_bars.json');
      },
      switchSample:function (symbol,rows) {
        if (!playing() || !current || symbol!==current.symbol || selectedPeriod!=='d') return false;
        var next = root.ChartTimeline.aggregate(rows || current.bars, 'd');
        if (next.length<2) return false;
        displayBars=next;
        timeline.setBars(next,'d');
        timeline.openEnd();
        return true;
      },
      loadBottom:function (symbol) {
        if (!/^(?:(?:sh|sz|bj)\d{6}|(?:US|KR|JP)_[A-Z0-9.]{1,12})$/.test(symbol))
          return Promise.resolve({reason:'unpublished'});
        return LPPL.fetchResult('combo-v1/'+symbol+'.json');
      },
      zoom:function (range) { chart.setVisibleRange(range); },
      marks:function (fills) { chart.setPaperFills(fills); },
      metadata:function () { return {stale:!!(current && current.stale),
        basis:current && Core.modelAdjustmentLabel(current.adjustment,context.assetType),
        adjusted:!!current && current.adjustment!=='none'}; },
      getSymbol:function () { return current && current.symbol || context.code; }});
    if (root.ChartTvGuide && el('tv-guide-card')) {
      root.ChartTvGuide.attach({
        rootEl: el('tv-guide-card'),
        adapter: chart,
        context: context,
        getPaper: function () { return paper; },
        switchDaily: function () { return selectedPeriod !== 'd' ? selectPeriod('d') : Promise.resolve(); },
      });
    }
    if (root.ChartCompare) root.ChartCompare.attach({adapter:chart, api:LPPL, context:context});
    if (root.ChartLab) root.ChartLab.attach(chart);
    chart.setScale(context.scale);
    if (root.ChartScale && chart.setLogScale && el('chart-log-toggle')) {
      var logToggle = el('chart-log-toggle');
      var applyLog = function (on) { chart.setLogScale(on); logToggle.setAttribute('aria-pressed', String(on)); };
      applyLog(root.ChartScale.isLog());
      logToggle.addEventListener('click', function () {
        applyLog(root.ChartScale.setLog(logToggle.getAttribute('aria-pressed') !== 'true'));
      });
    }
    drawing = root.ChartDrawing.attach(chart, { symbol: context.code, asof: context.asof });
    drawing.setEditable(!!document.fullscreenElement || fullscreenCard.classList.contains('chart-expanded'));
    if (root.LPPLLongHorizon) longHorizon = root.LPPLLongHorizon.attach({ document: document, context: context, badge: root.CPEvidenceBadge });
    if (longHorizon && LPPL.longWindowEvidence) LPPL.longWindowEvidence().then(r => longHorizon.setEvidence(r && r.data)).catch(() => {});
    if (root.LPPLAftershock) aftershock = root.LPPLAftershock.attach({ document:document, badge:root.CPEvidenceBadge });
    if (root.LPPLGlobalAnalysis) analysisJob = root.LPPLGlobalAnalysis.attach({ document:document, adapter:LPPL, context:context, onResult:presentAnalysisResult });
    if (root.LPPLUnifiedTerminal && context.valid) terminal = root.LPPLUnifiedTerminal.attach({
      document: document, adapter: LPPL, reader: Reader, core: Core, context: context, search: root.location.search,
      badge: root.CPEvidenceBadge, replaySummary: root.LPPLReplaySummary,
      navigate: function (url) { root.location.assign(url); },
      replaceAddress: function (values) {
        var params = new URLSearchParams(root.location.search);
        Object.keys(values).forEach(function (key) { params.set(key, values[key]); });
        root.history.replaceState(null, '', root.location.pathname + '?' + params);
      },
      showFuture: function (bars) {
        if (!current) return;
        futureBars = bars;
        page.dataset.showFuture = String(!!bars);
        renderMarketMetadata(current);
        drawPrice();
      },
    });
    if (root.LPPLDecisionState && root.LPPLDecisionPanel && root.LPPLDecisionController && context.valid) {
      decisionPanel = root.LPPLDecisionPanel.mount(el('decision-panel-host'), {
        document: document, badge: root.CPEvidenceBadge, showSummary: false,
        onRetry: function () { if (decisionController) decisionController.retry(); }
      });
      decisionController = root.LPPLDecisionController.attach({
        adapter: LPPL, reader: Reader, context: context, state: root.LPPLDecisionState,
        onChange: function (view) {
          decisionPanel.render(view);
          page.dataset.decisionStatus = view.conclusion.status;
          page.dataset.decisionAsOf = view.asof || '';
          page.dataset.bottomScore = view.bottom.score == null ? '' : String(view.bottom.score);
          page.dataset.bottomAsOf = view.bottom.asof || '';
          page.dataset.decisionHistoryStatus = view.provenance.historyStatus || '';
          el('terminal-alert-status').textContent = view.conclusion.title;
          el('terminal-alert-window').textContent = view.top.windows.length
            ? view.top.windows.map(function (band) { return band.q20_date + ' — ' + band.q80_date; }).join(' / ')
            : view.top.label;
          el('terminal-alert-detail').textContent = view.conclusion.detail + ' ' + view.conclusion.next;
          var summary = el('terminal-alert-status').closest('.terminal-summary');
          if (summary) summary.dataset.tone = view.conclusion.tone;
          renderStockConclusion(view, summary);
          el('micro-analysis').hidden = !microAvailable();
          if (microAvailable() && !el('micro-panel').hidden) void loadMicroAnalysis();
        }
      });
    }
    chart.on('scale', function (scale) {
      if (scale !== context.scale) context.scale = scale;
    });
    void load();
  } catch (error) {
    el('loading').hidden = true;
    el('error-message').textContent = '图表初始化失败：' + (error && error.message || '未知错误');
    el('error-panel').hidden = false;
    el('retry-button').hidden = false;
  }
  root.addEventListener('pagehide', function (event) {
    if (!event.persisted && drawing) { drawing.detach(); drawing = null; }
    if (!event.persisted && analysisJob) analysisJob.dispose();
    if (!event.persisted && decisionController) decisionController.close();
  });
})(window);
