/* 专业图表的行情工具。只依赖传入的 K 线，不读取数据源、不产生信号。
   输入按时间升序，每个输出与原数组逐根对齐。空缺只重置依赖该字段的序列。 */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./chart-tools.js'));
  else root.ChartIndicators = factory(root.CPChartTools);
})(typeof window !== 'undefined' ? window : globalThis, function (tools) {
  'use strict';
  const defaults = Object.freeze({
    bollPeriod: 20, bollStd: 2, macdFast: 12, macdSlow: 26, macdSignal: 9,
    rsiPeriod: 14, kdjPeriod: 9, atrPeriod: 14,
  });
  const maPeriods = [5, 10, 20, 60, 120, 250];
  const keys = maPeriods.map(n => 'ma' + n).concat([
    'ema12', 'ema26', 'bollUpper', 'bollMid', 'bollLower',
    'macdDif', 'macdDea', 'macdHist', 'rsi', 'k', 'd', 'j', 'atr', 'obv',
  ]);

  function normalize(params) {
    const result = { ...defaults };
    for (const key of Object.keys(defaults)) {
      const raw = params && params[key];
      const n = typeof raw === 'string' ? Number(raw) : raw;
      if (key === 'bollStd' ? Number.isFinite(n) && n >= 0.1 && n <= 10 :
          Number.isInteger(n) && n >= 2 && n <= 500) result[key] = n;
    }
    if (result.macdFast >= result.macdSlow) {
      result.macdFast = defaults.macdFast;
      result.macdSlow = defaults.macdSlow;
    }
    return result;
  }

  const validClose = bar => bar && Number.isFinite(bar.close) && bar.close > 0;
  const validRange = bar => validClose(bar) && Number.isFinite(bar.high) && Number.isFinite(bar.low) &&
    bar.low > 0 && bar.low <= bar.close && bar.close <= bar.high;
  const validVolume = bar => validClose(bar) && Number.isFinite(bar.volume) && bar.volume >= 0;

  function runs(bars, valid, visit) {
    let start = 0;
    for (let i = 0; i <= bars.length; i++) {
      if (i < bars.length && valid(bars[i])) continue;
      if (i > start) visit(bars.slice(start, i), start);
      start = i + 1;
    }
  }

  function calculate(bars, params) {
    if (!Array.isArray(bars)) bars = [];
    const p = normalize(params);
    const out = {};
    for (const key of keys) out[key] = new Array(bars.length).fill(null);
    function put(key, offset, data, first = 0) {
      for (let i = first; i < data.length; i++) {
        if (Number.isFinite(data[i])) out[key][offset + i] = data[i];
      }
    }
    runs(bars, validClose, (rows, start) => {
      const close = rows.map(row => row.close);
      const averages = {};
      for (const n of maPeriods) {
        if (n > close.length) continue;
        averages[n] = tools.sma(close, n);
        put('ma' + n, start, averages[n], n - 1);
      }
      // 和指数页相同，用首根收盘启动 EMA，预热期间先不画线。
      const fast = tools.ema(close, 12), slow = tools.ema(close, 26);
      put('ema12', start, fast, 11);
      put('ema26', start, slow, 25);
      const a = p.macdFast === 12 ? fast : tools.ema(close, p.macdFast);
      const b = p.macdSlow === 26 ? slow : tools.ema(close, p.macdSlow);
      const dif = a.map((value, i) => value - b[i]);
      const dea = tools.ema(dif, p.macdSignal);
      const first = p.macdSlow + p.macdSignal - 2;
      put('macdDif', start, dif, p.macdSlow - 1);
      put('macdDea', start, dea, first);
      put('macdHist', start, dif.map((value, i) => 2 * (value - dea[i])), first);
      put('rsi', start, tools.rsi(close, p.rsiPeriod));

      // BOLL 使用总体标准差。以均线为中心求偏差，避免大价格小波动时的相消误差。
      const n = p.bollPeriod;
      const mid = averages[n] || tools.sma(close, n);
      for (let i = n - 1; i < close.length; i++) {
        let sum = 0;
        for (let j = i - n + 1; j <= i; j++) sum += (close[j] - mid[i]) ** 2;
        const width = p.bollStd * Math.sqrt(sum / n);
        if (!Number.isFinite(mid[i] + width)) continue;
        out.bollMid[start + i] = mid[i];
        out.bollUpper[start + i] = mid[i] + width;
        out.bollLower[start + i] = mid[i] - width;
      }
    });
    runs(bars, validRange, (rows, start) => {
      const kdj = tools.kdj(rows, p.kdjPeriod);
      for (const key of ['k', 'd', 'j']) put(key, start, kdj[key], p.kdjPeriod - 1);
      // ATR 首根用高低差，首个完整周期用 TR 均值，其后按 Wilder 平滑。
      const n = p.atrPeriod;
      let atr = 0;
      rows.forEach((row, i) => {
        const prev = i ? rows[i - 1].close : row.close;
        const tr = Math.max(row.high, prev) - Math.min(row.low, prev);
        atr = i < n ? atr + tr / n : atr + (tr - atr) / n;
        if (i >= n - 1 && Number.isFinite(atr)) out.atr[start + i] = atr;
      });
    });
    // 和日线微观分析一致，OBV 每个有效段从零累计，平收不变。缺量不等同于零成交。
    runs(bars, validVolume, (rows, start) => {
      let obv = 0;
      rows.forEach((row, i) => {
        if (i) obv += Math.sign(row.close - rows[i - 1].close) * row.volume;
        if (Number.isFinite(obv)) out.obv[start + i] = obv;
      });
    });
    return out;
  }

  function calculateVolumeExtras(bars) {
    if (!Array.isArray(bars)) bars = [];
    const n = bars.length;
    const volMa5 = new Array(n).fill(null);
    const volMa10 = new Array(n).fill(null);
    const volRatio = new Array(n).fill(null);
    runs(bars, validVolume, (rows, start) => {
      const vols = rows.map(row => row.volume);
      const m5 = tools.sma(vols, 5);
      const m10 = tools.sma(vols, 10);
      for (let i = 0; i < rows.length; i++) {
        if (i >= 4 && Number.isFinite(m5[i])) volMa5[start + i] = m5[i];
        if (i >= 9 && Number.isFinite(m10[i])) volMa10[start + i] = m10[i];
        // 量比 = 当日成交量 / 前5日均量（不含当日，避免未来或自含稀释）
        if (i >= 5 && Number.isFinite(m5[i - 1]) && m5[i - 1] > 0) {
          volRatio[start + i] = vols[i] / m5[i - 1];
        }
      }
    });
    return { volMa5, volMa10, volRatio };
  }

  return { defaults, normalize, calculate, calculateVolumeExtras };
});
