(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLChartResearchCard = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  function str(value) { return value == null || value === '' ? '' : String(value); }
  function wrapLines(text, limit) {
    return text.flatMap(function (line) {
      return String(line).split(/\r?\n/).flatMap(function (part) {
        var chars = Array.from(part), output = [];
        if (!chars.length) return [''];
        for (var i = 0; i < chars.length; i += limit) output.push(chars.slice(i, i + limit).join(''));
        return output;
      });
    });
  }
  // A price cutoff, model run or download cannot establish when a user saw a result.
  function visibility(data) {
    if (data.modelStatus && data.modelStatus !== 'ok') return '';
    return typeof data.firstVisibleAt === 'string' ? data.firstVisibleAt.trim() : '';
  }
  // Keep the model's daily evidence separate from the displayed quote series.
  function marketFields(data, period, intraday, core) {
    var minute = period === '30' || period === '60';
    var ready = minute && intraday && intraday.status === 'ready' && intraday.period === period;
    if (minute) return {
      source: ready ? core.displaySource(intraday.source) || '来源未标注' : '未读取',
      marketAsOf: ready && intraday.limits && intraday.limits.last || '未知',
      quoteNote: '分钟线仅用于看行情，模型和区间按日线计算',
      adjustment: period + ' 分钟 · 不复权', volumeUnit: '',
    };
    return {
      source: core.displaySource(data.dataSource) || '来源未标注',
      marketAsOf: data.marketAsOf || data.asof || '未知',
      adjustment: core.modelAdjustmentLabel(data.adjustment, data.assetType) || data.adjustment || '',
      volumeUnit: data.volumeUnit === 'vendor_native' ? '来源原值，单位未标注' :
        core.volumeUnitLabel(data.volumeUnit) || data.volumeUnit || '',
    };
  }
  function record(data, context, evidence, bands, policy, bandEvidenceCode) {
    var ready = !data.modelStatus || data.modelStatus === 'ok';
    var mode = context.asof ? '历史重放，不等同于提前发布预测' : '当前研究结果';
    if (!ready) mode = (context.asof ? '历史重放 · ' : '') +
      (data.modelStatus === 'unverified' ? '原档复权待核实，仅展示行情' :
        data.modelStatus === 'loading' ? '模型读取中' : data.modelStatus === 'error' ? '模型读取失败' : '暂无模型结果');
    // Explicit allowlist: never export notes, positions, account identifiers or return URLs.
    var intervals = ready && evidence.show ? bands.filter(function (band) { return policy(evidence.code, band).draw; })
      .map(function (band) {
        var code = bandEvidenceCode ? bandEvidenceCode(evidence.code, band) :
          evidence.code === 'descriptive' || band.evidence === 'descriptive' ? 'descriptive' : band.evidence || evidence.code;
        return { start: band.q20_date, end: band.q80_date, n: band.n == null ? null : band.n, evidence: code,
          note: code === 'descriptive' ? '历史分位' : code === 'research_candidate' ? '研究候选，非正式提醒' : '研究区间，不是概率' };
      }) : [];
    return { schema: 'lppl.anonymous-research-card.v1', symbol: str(data.symbol), name: str(data.name),
      assetType: str(data.assetType), exchange: str(data.exchange), unit: str(data.quoteUnit),
      marketAsOf: str(data.marketAsOf || data.asof), modelAsOf: ready ? str(data.modelAsOf) : '', scale: context.scale,
      source: str(data.dataSource), adjustment: str(data.adjustment), volumeUnit: str(data.volumeUnit),
      modelVersion: ready ? str(data.modelVersion) : '', predictionId: ready ? str(data.predictionId) : '', firstVisibleAt: visibility(data),
      evidence: ready ? str(evidence.code) : 'none', evidenceLabel: ready ? str(evidence.label) : '', intervals: intervals,
      mode: mode,
      note: !ready ? '' : evidence.code === 'descriptive' || intervals.some(function (item) { return item.evidence === 'descriptive'; })
        ? '历史分位' : evidence.code === 'research_candidate' ? '研究候选，非正式提醒；区间不是概率' : '区间不是概率',
      stale: data.stale === true, staleReason: str(data.staleReason), exportedAt: new Date().toISOString() };
  }
  function lines(item) {
    var missing = item.evidenceLabel || item.modelAsOf ? ['当前尺度没有可展示区间，请查看证据状态'] : [];
    var text = [
      [item.name, item.symbol, item.exchange, item.unit].filter(Boolean).join(' · '),
      [
        item.marketAsOf && '行情截止 ' + item.marketAsOf,
        item.modelAsOf && '模型截止 ' + item.modelAsOf,
        item.scale && '尺度 ' + item.scale,
      ].filter(Boolean).join(' ｜ '),
      [
        item.source && '来源 ' + item.source,
        item.adjustment && '图上行情 ' + item.adjustment,
        item.volumeUnit && '成交量 ' + item.volumeUnit,
      ].filter(Boolean).join(' ｜ '),
      item.fitBasis && 'LPPLS 日线拟合 ' + item.fitBasis,
      item.quoteNote,
      [item.evidenceLabel && '证据 ' + item.evidenceLabel, item.mode].filter(Boolean).join(' ｜ '),
      item.modelVersion && '模型 ' + item.modelVersion,
      item.predictionId && 'Prediction ID ' + item.predictionId,
      '首次可见时间 ' + (item.firstVisibleAt || '未知'),
      item.exportedAt && '导出 ' + item.exportedAt,
    ].filter(Boolean).concat(item.intervals.length ? item.intervals.map(function (interval, i) {
        return '区间 ' + (i + 1) + '：' + interval.start + ' — ' + interval.end +
          (interval.n != null ? ' ｜ n=' + interval.n : '') + ' ｜ ' + interval.note;
      }) : missing)
      .concat(item.stale ? ['缓存已过期' + (item.staleReason ? '：' + item.staleReason : '')] : [],
        item.note ? [item.note] : []);
    // 66 full-width glyphs at 17px fit the 1184px content width. Both exports
    // use these same lines; long IDs and sources remain complete, never ellipsized.
    return wrapLines(text, 66);
  }
  // Keep the chart at its native resolution. Wrap metadata instead of stretching text or padding the chart.
  function screenshot(shot, text, includeDrawings) {
    var width = shot.width, narrow = width < 600, pad = narrow ? 14 : 24;
    var lineHeight = narrow ? 23 : 29, title = narrow ? 17 : 22, size = narrow ? 13 : 16;
    var canvas = document.createElement('canvas'), ctx = canvas.getContext('2d');
    var face = 'px "Microsoft YaHei", sans-serif', max = width - 2 * pad, rows = [];
    ctx.font = size + face;
    text.forEach(function (line) {
      var rest = '';
      line.split(' ｜ ').forEach(function (field) {
        if (rest && ctx.measureText(rest + ' ｜ ' + field).width > max) {
          rows.push(rest); rest = '';
        }
        if (rest) rest += ' ｜ ';
        Array.from(field).forEach(function (ch) {
          if (rest && ctx.measureText(rest + ch).width > max) { rows.push(rest); rest = ''; }
          rest += ch;
        });
      });
      if (rest) rows.push(rest);
    });
    var top = pad + title + 9, header = top + rows.length * lineHeight + pad;
    canvas.width = width; canvas.height = header + shot.height;
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, width, canvas.height);
    ctx.fillStyle = '#172033'; ctx.font = '600 ' + title + face;
    ctx.fillText(includeDrawings ? 'LPPL · 研究截图（含个人标注）' : 'LPPL · 匿名研究截图', pad, pad + title, max);
    ctx.font = size + face;
    rows.forEach(function (line, i) { ctx.fillText(line, pad, top + (i + 1) * lineHeight); });
    ctx.drawImage(shot, 0, header);
    return canvas;
  }
  function escape(value) { return String(value).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' }[c];
  }); }
  function svg(item) {
    var text = lines(item), height = 130 + text.length * 38;
    return '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="' + height + '" viewBox="0 0 1280 ' + height + '">' +
      '<rect width="1280" height="100%" fill="#f6f8fc"/><rect x="20" y="20" width="1240" height="' + (height - 40) + '" rx="18" fill="white" stroke="#dce2ed"/>' +
      '<g font-family="Microsoft YaHei, sans-serif" fill="#172033"><text x="48" y="65" font-size="25">匿名研究卡 · 区间与证据</text>' +
      text.map(function (line, i) { return '<text x="48" y="' + (110 + i * 38) + '" font-size="17">' + escape(line) + '</text>'; }).join('') +
      '</g></svg>';
  }
  return { record: record, lines: lines, svg: svg, wrapLines: wrapLines, visibility: visibility,
    marketFields: marketFields, screenshot: screenshot };
});
