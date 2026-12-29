/* 临界点 · 布林威廉 V2 股性适配与五维体检引擎（与 research/strategy/boll_wr_v2.py 同源口径）
   两层架构：
   1) 客观股性画像路由（市值/成交额 × PE × 波动率 × MA60状态），拒绝用单股少量历史盲选冠军；
   2) 个股近 5 年严格 T+1 次日开盘 + 扣费 + 期末强制平仓四模型（R8a/R8b/R6/T1）体检对照。
   纯逻辑可在 Node 单元测试与浏览器端运行；不修改 lppl-data.js。 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.BollWrMatch = factory();
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  const PRESETS = {
    r8a: {
      id: 'r8a',
      label: 'R8a 破下轨底背离防守',
      shortLabel: 'R8a 底背离',
      exitMode: 'mr_ride',
      stopAtr: 2.5,
      trailAtr: 2.2,
      maxHold: 25,
      useBeMid: true,
      wrThreshold: 0.72,
      poWindow: 8,
      requireDivergence: true,
    },
    r8b: {
      id: 'r8b',
      label: 'R8b 底背离高胜率版',
      shortLabel: 'R8b 高胜率',
      exitMode: 'mr_ride',
      stopAtr: 3.0,
      trailAtr: 2.5,
      maxHold: 35,
      useBeMid: false,
      wrThreshold: 0.72,
      poWindow: 8,
      requireDivergence: true,
    },
    r6: {
      id: 'r6',
      label: 'R6 破下轨标准反抽',
      shortLabel: 'R6 反抽',
      exitMode: 'mr_ride',
      stopAtr: 2.5,
      trailAtr: 2.2,
      maxHold: 25,
      useBeMid: true,
      wrThreshold: 0.75,
      poWindow: 6,
      requireDivergence: false,
    },
    t1: {
      id: 't1',
      label: 'T1 大市值龙头突破',
      shortLabel: 'T1 突破',
      exitMode: 'trend_3atr',
      stopAtr: 2.0,
      trailAtr: 3.0,
      maxHold: 0,
      useBeMid: false,
      wrThreshold: 0.30,
      poWindow: 0,
      requireDivergence: false,
    },
    r0: {
      id: 'r0',
      label: 'R0 原版基线对照',
      shortLabel: 'R0 原版',
      exitMode: 'orig_s',
      stopAtr: 0,
      trailAtr: 0,
      maxHold: 0,
      useBeMid: false,
      wrThreshold: 0,
      poWindow: 0,
      requireDivergence: false,
    },
  };

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[ch]);
  }

  function num(value) {
    if (value == null || value === '') return NaN;
    const n = Number(value);
    return Number.isFinite(n) ? n : NaN;
  }

  function normalizeBars(rawBars, priceHistory) {
    const byDate = new Map();
    if (priceHistory && Array.isArray(priceHistory.dates) && Array.isArray(priceHistory.close)) {
      const ds = priceHistory.dates;
      const os = Array.isArray(priceHistory.open) ? priceHistory.open : priceHistory.close;
      const hs = Array.isArray(priceHistory.high) ? priceHistory.high : priceHistory.close;
      const ls = Array.isArray(priceHistory.low) ? priceHistory.low : priceHistory.close;
      const cs = priceHistory.close;
      const vs = Array.isArray(priceHistory.volume) ? priceHistory.volume : null;
      for (let i = 0; i < ds.length; i += 1) {
        const date = String(ds[i] || '').slice(0, 10);
        const c = num(cs[i]);
        const o = num(os[i]);
        const h = num(hs[i]);
        const l = num(ls[i]);
        if (!date || !(c > 0)) continue;
        byDate.set(date, {
          date,
          open: o > 0 ? o : c,
          high: h > 0 ? Math.max(h, c, o > 0 ? o : c) : c,
          low: l > 0 ? Math.min(l, c, o > 0 ? o : c) : c,
          close: c,
          volume: vs ? Math.max(0, num(vs[i]) || 0) : 0,
        });
      }
    }
    if (Array.isArray(rawBars)) {
      for (const item of rawBars) {
        if (!item || typeof item !== 'object') continue;
        const date = String(item.date || item.t || '').slice(0, 10);
        const c = num(item.close ?? item.c);
        const o = num(item.open ?? item.o);
        const h = num(item.high ?? item.h);
        const l = num(item.low ?? item.l);
        const v = num(item.volume ?? item.v);
        if (!date || !(c > 0)) continue;
        byDate.set(date, {
          date,
          open: o > 0 ? o : c,
          high: h > 0 ? Math.max(h, c, o > 0 ? o : c) : c,
          low: l > 0 ? Math.min(l, c, o > 0 ? o : c) : c,
          close: c,
          volume: Number.isFinite(v) && v >= 0 ? v : 0,
        });
      }
    }
    return Array.from(byDate.values()).sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  }

  function rollingMean(arr, win) {
    const out = new Float64Array(arr.length).fill(NaN);
    let sum = 0;
    let valid = 0;
    for (let i = 0; i < arr.length; i += 1) {
      if (Number.isFinite(arr[i])) { sum += arr[i]; valid += 1; }
      if (i >= win && Number.isFinite(arr[i - win])) { sum -= arr[i - win]; valid -= 1; }
      if (i >= win - 1 && valid === win) out[i] = sum / win;
    }
    return out;
  }

  function rollingStdSample(arr, win) {
    const out = new Float64Array(arr.length).fill(NaN);
    for (let i = win - 1; i < arr.length; i += 1) {
      let sum = 0;
      let ok = true;
      for (let j = i - win + 1; j <= i; j += 1) {
        if (!Number.isFinite(arr[j])) { ok = false; break; }
        sum += arr[j];
      }
      if (!ok) continue;
      const m = sum / win;
      let sq = 0;
      for (let j = i - win + 1; j <= i; j += 1) {
        const d = arr[j] - m;
        sq += d * d;
      }
      out[i] = Math.sqrt(sq / (win - 1));
    }
    return out;
  }

  function rollingMax(arr, win, minPeriods) {
    const mp = minPeriods == null ? win : minPeriods;
    const out = new Float64Array(arr.length).fill(NaN);
    for (let i = 0; i < arr.length; i += 1) {
      const start = Math.max(0, i - win + 1);
      let mx = -Infinity;
      let cnt = 0;
      for (let j = start; j <= i; j += 1) {
        if (Number.isFinite(arr[j])) {
          if (arr[j] > mx) mx = arr[j];
          cnt += 1;
        }
      }
      if (cnt >= mp) out[i] = mx;
    }
    return out;
  }

  function rollingMin(arr, win, minPeriods) {
    const mp = minPeriods == null ? win : minPeriods;
    const out = new Float64Array(arr.length).fill(NaN);
    for (let i = 0; i < arr.length; i += 1) {
      const start = Math.max(0, i - win + 1);
      let mn = Infinity;
      let cnt = 0;
      for (let j = start; j <= i; j += 1) {
        if (Number.isFinite(arr[j])) {
          if (arr[j] < mn) mn = arr[j];
          cnt += 1;
        }
      }
      if (cnt >= mp) out[i] = mn;
    }
    return out;
  }

  function ewmAdjustFalse(arr, span) {
    const alpha = 2 / (span + 1);
    const out = new Float64Array(arr.length).fill(NaN);
    let prev = NaN;
    for (let i = 0; i < arr.length; i += 1) {
      const v = arr[i];
      if (!Number.isFinite(v)) {
        out[i] = prev;
        continue;
      }
      prev = Number.isFinite(prev) ? alpha * v + (1 - alpha) * prev : v;
      out[i] = prev;
    }
    return out;
  }

  function shiftArr(arr, k) {
    const out = new Float64Array(arr.length).fill(NaN);
    for (let i = k; i < arr.length; i += 1) out[i] = arr[i - k];
    return out;
  }

  function computeIndicators(bars) {
    const n = bars.length;
    const dates = bars.map((b) => b.date);
    const open = Float64Array.from(bars, (b) => b.open);
    const high = Float64Array.from(bars, (b) => b.high);
    const low = Float64Array.from(bars, (b) => b.low);
    const close = Float64Array.from(bars, (b) => b.close);
    const volume = Float64Array.from(bars, (b) => b.volume || 0);

    const mid = rollingMean(close, 20);
    const std20 = rollingStdSample(close, 20);
    const upper = new Float64Array(n).fill(NaN);
    const lower = new Float64Array(n).fill(NaN);
    const bollb = new Float64Array(n).fill(NaN);
    const width = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i += 1) {
      if (Number.isFinite(mid[i]) && Number.isFinite(std20[i])) {
        upper[i] = mid[i] + 2 * std20[i];
        lower[i] = mid[i] - 2 * std20[i];
        const span = upper[i] - lower[i];
        if (span > 0) bollb[i] = (close[i] - lower[i]) / span;
        if (mid[i] > 0) width[i] = 0.6 * span / mid[i];
      }
    }

    const hhv14 = rollingMax(high, 14, 14);
    const llv14 = rollingMin(low, 14, 14);
    const wr = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i += 1) {
      const span = hhv14[i] - llv14[i];
      if (Number.isFinite(span) && span > 0) wr[i] = (hhv14[i] - close[i]) / span;
    }
    const wrma = rollingMean(wr, 5);

    const ema12 = ewmAdjustFalse(close, 12);
    const ema26 = ewmAdjustFalse(close, 26);
    const dif = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i += 1) dif[i] = ema12[i] - ema26[i];
    const dea = ewmAdjustFalse(dif, 9);
    const md = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i += 1) md[i] = 2 * (dif[i] - dea[i]);

    const prevClose = shiftArr(close, 1);
    const tr = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i += 1) {
      const hl = high[i] - low[i];
      if (Number.isFinite(prevClose[i])) {
        tr[i] = Math.max(hl, Math.abs(high[i] - prevClose[i]), Math.abs(low[i] - prevClose[i]));
      } else {
        tr[i] = hl;
      }
    }
    const atr14 = rollingMean(tr, 14);
    const ma10 = rollingMean(close, 10);
    const ma60 = rollingMean(close, 60);
    const volMa20 = rollingMean(volume, 20);

    const origB = new Uint8Array(n);
    const origS = new Uint8Array(n);
    const po = new Uint8Array(n);
    for (let i = 0; i < n; i += 1) {
      if (Number.isFinite(lower[i]) && close[i] < lower[i]) po[i] = 1;
      if (i >= 1) {
        if (
          Number.isFinite(bollb[i - 1]) && Number.isFinite(width[i - 1])
          && Number.isFinite(bollb[i]) && Number.isFinite(width[i])
          && Number.isFinite(md[i]) && Number.isFinite(md[i - 1])
          && bollb[i - 1] <= width[i - 1] && bollb[i] > width[i] && md[i] >= md[i - 1]
        ) origB[i] = 1;
        if (Number.isFinite(bollb[i - 1]) && Number.isFinite(bollb[i]) && bollb[i - 1] > 1 && bollb[i] < 1) {
          origS[i] = 1;
        }
      }
    }

    const lowPrev = rollingMin(shiftArr(close, 5), 25, 15);
    const difPrev = rollingMin(shiftArr(dif, 5), 25, 15);
    const wrmaPrevHi = rollingMax(shiftArr(wrma, 5), 25, 15);
    const minC5 = rollingMin(close, 5, 3);
    const nearLow = new Uint8Array(n);
    const divBull = new Uint8Array(n);
    for (let i = 0; i < n; i += 1) {
      const nl = Number.isFinite(minC5[i]) && Number.isFinite(lowPrev[i]) && minC5[i] <= lowPrev[i] * 1.01;
      if (nl) nearLow[i] = 1;
      const macdDiv = Number.isFinite(dif[i]) && Number.isFinite(difPrev[i]) && dif[i] > difPrev[i];
      const wrDiv = Number.isFinite(wrma[i]) && Number.isFinite(wrmaPrevHi[i]) && wrma[i] < wrmaPrevHi[i] - 0.06;
      if (nl && (macdDiv || wrDiv)) divBull[i] = 1;
    }

    return {
      n, dates, open, high, low, close, volume, prevClose,
      mid, upper, lower, bollb, width, wr, wrma, dif, dea, md,
      atr14, ma10, ma60, volMa20, origB, origS, po, nearLow, divBull,
      lowPrev, difPrev, wrmaPrevHi, minC5,
    };
  }

  function generateEntrySignals(ind, variant) {
    const cfg = PRESETS[variant];
    if (!cfg) throw new Error(`Unknown strategy preset: ${variant}`);
    const n = ind.n;
    const out = new Uint8Array(n);
    if (variant === 'r0') {
      out.set(ind.origB);
      return out;
    }
    if (variant === 't1') {
      for (let i = 10; i < n; i += 1) {
        const brk = Number.isFinite(ind.bollb[i]) && Number.isFinite(ind.bollb[i - 1])
          && ind.bollb[i] > 0.90 && ind.bollb[i - 1] <= 0.90;
        const trend = Number.isFinite(ind.ma60[i]) && Number.isFinite(ind.ma60[i - 10])
          && ind.close[i] > ind.ma60[i] && ind.ma60[i] >= ind.ma60[i - 10]
          && Number.isFinite(ind.dif[i]) && ind.dif[i] > 0
          && Number.isFinite(ind.md[i]) && ind.md[i] > 0;
        const wrOk = Number.isFinite(ind.wrma[i]) && ind.wrma[i] < cfg.wrThreshold;
        const volOk = !(Number.isFinite(ind.volMa20[i]) && ind.volMa20[i] > 0)
          || ind.volume[i] > ind.volMa20[i] * 1.10;
        if (brk && trend && wrOk && volOk) out[i] = 1;
      }
      return out;
    }
    for (let i = 1; i < n; i += 1) {
      let recPo = false;
      const pStart = Math.max(0, i - cfg.poWindow + 1);
      for (let j = pStart; j <= i; j += 1) {
        if (ind.po[j]) { recPo = true; break; }
      }
      if (!recPo) continue;
      if (cfg.requireDivergence && !ind.divBull[i]) continue;
      const turn = Number.isFinite(ind.wrma[i - 1]) && Number.isFinite(ind.wrma[i])
        && ind.wrma[i - 1] > cfg.wrThreshold && ind.wrma[i] < ind.wrma[i - 1]
        && Number.isFinite(ind.md[i]) && Number.isFinite(ind.md[i - 1]) && ind.md[i] > ind.md[i - 1]
        && Number.isFinite(ind.lower[i]) && ind.close[i] > ind.lower[i]
        && Number.isFinite(ind.bollb[i]) && ind.bollb[i] < 0.45
        && ind.close[i] > ind.open[i];
      if (turn) out[i] = 1;
    }
    return out;
  }

  function backtestSeries(bars, opts) {
    const o = opts || {};
    const variant = o.variant || 'r8a';
    const cfg = PRESETS[variant];
    if (!cfg) throw new Error(`Unknown strategy preset: ${variant}`);
    const cost = o.cost != null ? o.cost : (o.isAStock === false ? 0.001 : 0.002);
    const isAStock = o.isAStock !== false;
    const ind = o.ind || computeIndicators(bars);
    const sigFull = generateEntrySignals(ind, variant);

    let startIdx = 0;
    let endIdx = ind.n - 1;
    if (o.start) {
      while (startIdx < ind.n && ind.dates[startIdx] < o.start) startIdx += 1;
    }
    if (o.end) {
      while (endIdx >= startIdx && ind.dates[endIdx] > o.end) endIdx -= 1;
    }
    const len = endIdx - startIdx + 1;
    if (len < 2) {
      return {
        variant, trades: [], closedTrades: [], cagr: 0, bhCagr: 0, totalReturn: 0, bhReturn: 0,
        mdd: 0, bhMdd: 0, exposure: 0, openState: { inPosition: false, pendingEntry: false, pendingExit: false },
      };
    }

    let inPos = false;
    let entryPx = 0;
    let entryIdx = -1;
    let stopPx = 0;
    let peakPx = 0;
    let hitMid = false;
    let hitUpper = false;
    let pendExit = false;
    let exitReason = '';
    const trades = [];
    const eq = new Float64Array(len);
    eq[0] = 1;
    let heldDays = 0;

    for (let k = 1; k < len; k += 1) {
      const i = startIdx + k;
      if (inPos && pendExit) {
        let canSell = true;
        if (isAStock && Number.isFinite(ind.prevClose[i]) && ind.prevClose[i] > 0) {
          if (ind.open[i] <= ind.prevClose[i] * 0.905 && ind.high[i] <= ind.prevClose[i] * 0.905) {
            canSell = false;
          }
        }
        if (canSell) {
          const ret = (ind.open[i] / entryPx) * (1 - cost) - 1;
          trades.push({
            entryDate: ind.dates[entryIdx],
            exitDate: ind.dates[i],
            entryPx,
            exitPx: ind.open[i],
            hold: i - entryIdx,
            ret,
            reason: exitReason,
          });
          eq[k] = eq[k - 1] * (ind.open[i] / ind.close[i - 1]) * (1 - cost / 2);
          inPos = false;
          pendExit = false;
          exitReason = '';
          continue;
        }
      } else if (!inPos && sigFull[i - 1]) {
        let canBuy = true;
        if (isAStock && Number.isFinite(ind.prevClose[i]) && ind.prevClose[i] > 0) {
          if (ind.open[i] >= ind.prevClose[i] * 1.095) canBuy = false;
        }
        if (canBuy) {
          inPos = true;
          entryPx = ind.open[i];
          entryIdx = i;
          const ar = Number.isFinite(ind.atr14[i - 1]) && ind.atr14[i - 1] > 0
            ? ind.atr14[i - 1] : entryPx * 0.03;
          stopPx = cfg.stopAtr > 0 ? entryPx - cfg.stopAtr * ar : 0;
          peakPx = ind.high[i];
          hitMid = false;
          hitUpper = false;
          pendExit = false;
          exitReason = '';
          eq[k] = eq[k - 1] * (1 - cost / 2) * (ind.close[i] / ind.open[i]);
          heldDays += 1;
          continue;
        }
      }

      if (inPos) {
        heldDays += 1;
        eq[k] = eq[k - 1] * (ind.close[i] / ind.close[i - 1]);
        if (ind.high[i] > peakPx) peakPx = ind.high[i];
        const c = ind.close[i];
        const ar = Number.isFinite(ind.atr14[i]) && ind.atr14[i] > 0 ? ind.atr14[i] : c * 0.03;
        const hold = i - entryIdx;
        if (Number.isFinite(ind.bollb[i]) && ind.bollb[i] >= 0.55) hitMid = true;
        if (Number.isFinite(ind.bollb[i]) && ind.bollb[i] >= 0.95) hitUpper = true;

        if (cfg.exitMode === 'orig_s') {
          if (ind.origS[i]) { pendExit = true; exitReason = 'orig_s'; }
        } else if (cfg.exitMode === 'trend_3atr') {
          const trail = Math.max(stopPx, peakPx - cfg.trailAtr * ar);
          if (c < trail) { pendExit = true; exitReason = 'trail_stop'; }
        } else if (cfg.exitMode === 'mr_ride') {
          if (cfg.useBeMid && hitMid) stopPx = Math.max(stopPx, entryPx * 0.995);
          if (c < stopPx) {
            pendExit = true;
            exitReason = (cfg.useBeMid && hitMid) ? 'be_stop' : 'atr_stop';
          } else if (hitUpper) {
            if (c < peakPx - cfg.trailAtr * ar || (
              Number.isFinite(ind.ma10[i]) && c < ind.ma10[i] && ind.md[i] < ind.md[i - 1]
            )) {
              pendExit = true;
              exitReason = 'upper_ride_exit';
            }
          } else if (cfg.maxHold > 0 && hold >= cfg.maxHold && c < entryPx * 1.03) {
            pendExit = true;
            exitReason = 'time_stop';
          }
        }
      } else {
        eq[k] = eq[k - 1];
      }
    }

    const lastIdx = endIdx;
    const openState = {
      inPosition: inPos,
      pendingEntry: !inPos && Boolean(sigFull[lastIdx]),
      pendingExit: inPos && pendExit,
      exitReason: inPos && pendExit ? exitReason : '',
      entryDate: inPos ? ind.dates[entryIdx] : null,
      entryPx: inPos ? entryPx : null,
      stopPx: inPos ? stopPx : null,
      hitMid: inPos ? hitMid : false,
      hitUpper: inPos ? hitUpper : false,
      holdDays: inPos ? (lastIdx - entryIdx) : 0,
      unrealizedRet: inPos ? (ind.close[lastIdx] / entryPx - 1) : null,
      lastClosed: trades.length ? trades[trades.length - 1] : null,
    };

    const allTrades = trades.slice();
    if (inPos) {
      allTrades.push({
        entryDate: ind.dates[entryIdx],
        exitDate: ind.dates[lastIdx],
        entryPx,
        exitPx: ind.close[lastIdx],
        hold: lastIdx - entryIdx,
        ret: (ind.close[lastIdx] / entryPx) * (1 - cost) - 1,
        reason: 'eop_mark_to_market',
      });
    }

    let peakEq = 1;
    let mdd = 0;
    let peakBh = ind.close[startIdx];
    let bhMdd = 0;
    for (let k = 0; k < len; k += 1) {
      if (eq[k] > peakEq) peakEq = eq[k];
      const dd = eq[k] / peakEq - 1;
      if (dd < mdd) mdd = dd;
      const bh = ind.close[startIdx + k];
      if (bh > peakBh) peakBh = bh;
      const bdd = bh / peakBh - 1;
      if (bdd < bhMdd) bhMdd = bdd;
    }
    const years = Math.max(1 / 12, len / 242);
    const totalReturn = eq[len - 1] - 1;
    const bhReturn = ind.close[lastIdx] / ind.close[startIdx] - 1;
    return {
      variant,
      trades: allTrades,
      closedTrades: trades,
      totalReturn,
      bhReturn,
      cagr: Math.pow(Math.max(1e-6, eq[len - 1]), 1 / years) - 1,
      bhCagr: Math.pow(Math.max(1e-6, 1 + bhReturn), 1 / years) - 1,
      mdd,
      bhMdd,
      exposure: heldDays / Math.max(1, len - 1),
      startDate: ind.dates[startIdx],
      endDate: ind.dates[lastIdx],
      nBars: len,
      openState,
    };
  }

  function summarizeTrades(trades) {
    if (!Array.isArray(trades) || !trades.length) {
      return {
        nTrades: 0, winRate: null, plr: null, profitFactor: null,
        expectancy: null, medianRet: null, tailLossP05: null, avgHold: null,
        nMonths: 0, monthlyWinRate: null,
      };
    }
    const rets = trades.map((t) => t.ret).filter(Number.isFinite);
    const wins = rets.filter((r) => r > 0);
    const losses = rets.filter((r) => r <= 0);
    const avgW = wins.length ? wins.reduce((a, b) => a + b, 0) / wins.length : 0;
    const avgL = losses.length ? losses.reduce((a, b) => a + b, 0) / losses.length : 0;
    const sumW = wins.reduce((a, b) => a + b, 0);
    const sumL = Math.abs(losses.reduce((a, b) => a + b, 0));
    const sorted = rets.slice().sort((a, b) => a - b);
    const p05Idx = Math.max(0, Math.min(sorted.length - 1, Math.floor(0.05 * (sorted.length - 1))));
    const mid = Math.floor(sorted.length / 2);
    const medianRet = sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
    const byMonth = new Map();
    for (const t of trades) {
      const ym = String(t.entryDate || '').slice(0, 7);
      if (!ym) continue;
      if (!byMonth.has(ym)) byMonth.set(ym, []);
      byMonth.get(ym).push(t.ret);
    }
    let posMonths = 0;
    for (const arr of byMonth.values()) {
      const mMean = arr.reduce((a, b) => a + b, 0) / arr.length;
      if (mMean > 0) posMonths += 1;
    }
    return {
      nTrades: rets.length,
      winRate: wins.length / rets.length,
      plr: wins.length && losses.length && avgL < 0 ? Math.abs(avgW / avgL) : null,
      profitFactor: wins.length && losses.length && sumL > 0 ? sumW / sumL : null,
      expectancy: rets.reduce((a, b) => a + b, 0) / rets.length,
      medianRet,
      tailLossP05: sorted[p05Idx],
      avgHold: trades.reduce((a, t) => a + (t.hold || 0), 0) / trades.length,
      nMonths: byMonth.size,
      monthlyWinRate: byMonth.size ? posMonths / byMonth.size : null,
    };
  }

  function classifyArchetype({ ind, quote, code, isIndex }) {
    const i = ind.n - 1;
    const c = i >= 0 ? ind.close[i] : NaN;
    const ma60 = i >= 0 ? ind.ma60[i] : NaN;
    const ma60Prev = i >= 10 ? ind.ma60[i - 10] : NaN;
    const atr14 = i >= 0 ? ind.atr14[i] : NaN;
    const atrPct = Number.isFinite(atr14) && c > 0 ? atr14 / c : NaN;

    // 250日趋势效率比 ER = |C_t - C_{t-250}| / sum(|ΔC|)
    let er250 = NaN;
    const erWin = Math.min(250, ind.n - 1);
    if (erWin >= 60) {
      let path = 0;
      for (let j = i - erWin + 1; j <= i; j += 1) {
        path += Math.abs(ind.close[j] - ind.close[j - 1]);
      }
      if (path > 0) er250 = Math.abs(ind.close[i] - ind.close[i - erWin]) / path;
    }

    // 近似 20 日均成交额（若无 quote 总市值时做流动性代理；腾讯 A 股 volume 单位为手=100股）
    const marketCapYi = num(quote?.market_cap_yi ?? quote?.total_mv_yi ?? quote?.marketCapYi);
    const peTtm = num(quote?.pe_ttm ?? quote?.pe ?? quote?.peTtm);
    let avgAmtYi = num(quote?.amount_20d_yi);
    if (!Number.isFinite(avgAmtYi) && i >= 20 && ind.volMa20[i] > 0 && c > 0) {
      avgAmtYi = (ind.volMa20[i] * 100 * c) / 1e8;
    }

    const bullRegime = Number.isFinite(ma60) && Number.isFinite(ma60Prev) && c > ma60 && ma60 >= ma60Prev;
    const regimeLabel = !Number.isFinite(ma60)
      ? '历史偏短'
      : (bullRegime ? '多头趋势态（C > MA60 且上行）' : '空头 / 震荡修复态（C ≤ MA60）');

    const codeStr = String(code || '').toLowerCase();
    const indexLike = Boolean(isIndex) || /^(sh000|sz399|sh51|sz15)/.test(codeStr);
    if (indexLike) {
      return {
        tier: 'D',
        title: 'D 类 · 宽基指数 / ETF',
        primary: ['r6', 'r8a'],
        allowed: ['r6', 'r8a', 'r8b'],
        blocked: ['t1'],
        regime: bullRegime ? 'bull' : 'repair',
        regimeLabel,
        marketCapYi,
        peTtm,
        avgAmtYi,
        atrPct,
        er250,
        rationale: '宽基指数在 2022–2026 样本外测试中，R6 破下轨反抽 + 中轨保本 7/7 全部跑赢买持，R8a 精选底背离回撤更低。',
      };
    }

    const lossMaking = Number.isFinite(peTtm) && peTtm < 0;
    const highVol = Number.isFinite(atrPct) && atrPct >= 0.055;
    if (lossMaking || highVol) {
      return {
        tier: 'C',
        title: 'C 类 · 亏损或极端高波动股性',
        primary: ['r8a'],
        allowed: ['r8a', 'r8b'],
        blocked: ['r6', 't1'],
        regime: bullRegime ? 'bull' : 'repair',
        regimeLabel,
        marketCapYi,
        peTtm,
        avgAmtYi,
        atrPct,
        er250,
        rationale: lossMaking
          ? '亏损股（PE < 0）在业绩窗口易出现连续杀跌，须屏蔽 R6 纯反抽与 T1 追突破，仅保留最严 R8a 破下轨 + 底背离防守。'
          : '日均真实波幅超过 5.5%，波动极大，屏蔽非背离反抽与追高突破，仅保留 R8a 底背离 + 中轨保本结构。',
      };
    }

    const largeCap = Number.isFinite(marketCapYi)
      ? marketCapYi >= 300
      : (Number.isFinite(avgAmtYi) && avgAmtYi >= 10);
    if (largeCap) {
      return {
        tier: 'A',
        title: 'A 类 · 大市值高流动趋势龙头',
        primary: bullRegime ? ['t1', 'r8a'] : ['r8a'],
        allowed: bullRegime ? ['t1', 'r8a', 'r8b', 'r6'] : ['r8a', 'r8b', 'r6'],
        blocked: bullRegime ? [] : ['t1'],
        regime: bullRegime ? 'bull' : 'repair',
        regimeLabel,
        marketCapYi,
        peTtm,
        avgAmtYi,
        atrPct,
        er250,
        rationale: bullRegime
          ? '大市值高流动龙头且处于 MA60 上方多头期，可启用 T1 顺势突破 + R8a 深度回踩底背离双引擎。'
          : '大市值龙头当前处于 MA60 下方修复期，自动暂停 T1 突破通道，聚焦 R8a 破下轨底背离超跌波段。',
      };
    }

    return {
      tier: 'B',
      title: 'B 类 · 中小盘 / 震荡成长股性',
      primary: ['r8a', 'r8b'],
      allowed: ['r8a', 'r8b', 'r6'],
      blocked: ['t1'],
      regime: bullRegime ? 'bull' : 'repair',
      regimeLabel,
      marketCapYi,
      peTtm,
      avgAmtYi,
      atrPct,
      er250,
      rationale: '全 A 股 5,000+ 只样本外已证伪中小盘追上轨突破（T1 PF 仅 0.70）；此类股性锁定 R8a 破下轨底背离（或 R8b 高胜率版）并屏蔽 T1。',
    };
  }

  function buildLiveChecklist(ind, btR8a, btR6, btT1, archetype) {
    const i = ind.n - 1;
    if (i < 30) {
      return { ready: false, metCount: 0, total: 8, items: [], statusBadge: '历史日线不足 30 根', levels: null };
    }
    let recPo8 = false;
    for (let j = Math.max(0, i - 7); j <= i; j += 1) {
      if (ind.po[j]) { recPo8 = true; break; }
    }
    const c = ind.close[i];
    const o = ind.open[i];
    const lower = ind.lower[i];
    const mid = ind.mid[i];
    const upper = ind.upper[i];
    const bollb = ind.bollb[i];
    const wrma = ind.wrma[i];
    const prevWrma = ind.wrma[i - 1];
    const md = ind.md[i];
    const prevMd = ind.md[i - 1];
    const atr14 = ind.atr14[i];
    const ma10 = ind.ma10[i];
    const ma60 = ind.ma60[i];
    const distToLowerPct = Number.isFinite(lower) && c > 0 ? (lower / c - 1) : NaN;

    const macdDiv = Number.isFinite(ind.dif[i]) && Number.isFinite(ind.difPrev[i]) && ind.dif[i] > ind.difPrev[i];
    const wrDiv = Number.isFinite(wrma) && Number.isFinite(ind.wrmaPrevHi[i]) && wrma < ind.wrmaPrevHi[i] - 0.06;

    const items = [
      {
        key: 'po8',
        label: '近 8 日曾破布林下轨（C < LOWER）',
        met: recPo8,
        detail: recPo8
          ? '近 8 日内已有破下轨洗盘记录'
          : (Number.isFinite(lower) ? `未触及；当前距下轨 ${lower.toFixed(2)} 约 ${(distToLowerPct * 100).toFixed(1)}%` : '—'),
      },
      {
        key: 'low_zone',
        label: '处于 30 日低位区',
        met: Boolean(ind.nearLow[i]),
        detail: Number.isFinite(ind.minC5[i]) && Number.isFinite(ind.lowPrev[i])
          ? `近5日低 ${ind.minC5[i].toFixed(2)} vs 前25日低 ${ind.lowPrev[i].toFixed(2)}`
          : '—',
      },
      {
        key: 'div',
        label: '底背离成立（MACD DIF 抬高或 WRMA 低于前高）',
        met: Boolean(ind.divBull[i]),
        detail: ind.divBull[i]
          ? `${macdDiv ? 'DIF底背离' : ''}${macdDiv && wrDiv ? ' + ' : ''}${wrDiv ? 'WR底背离' : ''}`
          : '尚未形成价格与动量背离',
      },
      {
        key: 'wr_oversold',
        label: '前一日威廉进入超卖区（REF(WRMA,1) > 0.72）',
        met: Number.isFinite(prevWrma) && prevWrma > 0.72,
        detail: Number.isFinite(prevWrma) ? `昨 WRMA = ${prevWrma.toFixed(2)}` : '—',
      },
      {
        key: 'wr_turn',
        label: '当日威廉拐头回暖（WRMA 下降）',
        met: Number.isFinite(wrma) && Number.isFinite(prevWrma) && wrma < prevWrma,
        detail: Number.isFinite(wrma) && Number.isFinite(prevWrma)
          ? `${prevWrma.toFixed(2)} → ${wrma.toFixed(2)}`
          : '—',
      },
      {
        key: 'md_turn',
        label: 'MACD 柱体改善（MD > REF(MD,1)）',
        met: Number.isFinite(md) && Number.isFinite(prevMd) && md > prevMd,
        detail: Number.isFinite(md) && Number.isFinite(prevMd)
          ? `${prevMd.toFixed(2)} → ${md.toFixed(2)}`
          : '—',
      },
      {
        key: 'above_lower_low_band',
        label: '站回下轨上方且处低位带（C > LOWER 且 BOLLB < 0.45）',
        met: Number.isFinite(lower) && c > lower && Number.isFinite(bollb) && bollb < 0.45,
        detail: Number.isFinite(bollb) ? `BOLLB = ${bollb.toFixed(2)}` : '—',
      },
      {
        key: 'bull_bar',
        label: '当日收阳确认（C > O）',
        met: c > o,
        detail: `开 ${o.toFixed(2)} / 收 ${c.toFixed(2)}`,
      },
    ];
    const metCount = items.filter((it) => it.met).length;
    const missingItems = items.filter((it) => !it.met);

    const st = btR8a.openState;
    const t1Pending = archetype.allowed.includes('t1') && btT1.openState.pendingEntry;
    let statusTone = 'neutral';
    let statusBadge = `空仓 · 中间观察区（${metCount}/8）`;
    let statusNote = '';
    if (st.inPosition && st.pendingExit) {
      statusTone = 'warn';
      statusBadge = `模拟持仓中 · 今日收盘触发 S 出场（${exitReasonLabel(st.exitReason)}）`;
      statusNote = `入场日 ${st.entryDate}（${st.entryPx.toFixed(2)}），按公式纪律次日开盘结束本轮模拟。`;
    } else if (st.inPosition) {
      statusTone = 'active';
      statusBadge = `模拟持仓中（第 ${st.holdDays} 日 · ${st.hitUpper ? '已过上轨骑行' : st.hitMid ? '已过中轨移保本' : '初始防守期'}）`;
      statusNote = `模拟入场 ${st.entryDate} @ ${st.entryPx.toFixed(2)}，当前防守参考位 ${st.stopPx.toFixed(2)}（浮盈亏 ${((st.unrealizedRet || 0) * 100).toFixed(1)}%）。`;
    } else if (st.pendingEntry) {
      statusTone = 'hit';
      statusBadge = '正式触发 B背（R8a · 8/8 全满足）';
      statusNote = '全部 8 项条件已亮灯，处于 R8a 破下轨底背离触发日。';
    } else if (t1Pending) {
      statusTone = 'hit';
      statusBadge = '正式触发 T1 大市值龙头突破';
      statusNote = '当前股性允许 T1 且站上 MA60 放量突破 BOLLB 0.90。';
    } else if (metCount >= 7) {
      statusTone = 'near';
      statusBadge = `空仓 · 准 B背（${metCount}/8，仅缺 ${missingItems[0].label.split('（')[0]}）`;
      statusNote = missingItems[0].detail;
    } else if (st.lastClosed && st.lastClosed.exitDate === ind.dates[i]) {
      statusTone = 'warn';
      statusBadge = `空仓 · 今日刚完成 S 出场（${exitReasonLabel(st.lastClosed.reason)}）`;
      statusNote = `本轮模拟收益 ${(st.lastClosed.ret * 100).toFixed(1)}%，当前处于退出后观察期。`;
    } else if (Number.isFinite(bollb) && bollb >= 0.45 && bollb <= 0.85) {
      statusTone = 'neutral';
      statusBadge = `空仓 · 中轨真空区（BOLLB ${bollb.toFixed(2)}，满足 ${metCount}/8）`;
      statusNote = Number.isFinite(lower) ? `距下轨 ${lower.toFixed(2)} 较远，静待深回踩或趋势重整。` : '';
    } else {
      statusNote = missingItems.slice(0, 2).map((m) => m.label.split('（')[0]).join('、');
      if (statusNote) statusNote = `当前主要缺口：${statusNote}。`;
    }

    const span = Number.isFinite(upper) && Number.isFinite(lower) ? (upper - lower) : NaN;
    const levels = {
      asof: ind.dates[i],
      close: c,
      lower,
      mid,
      upper,
      ma10,
      ma60,
      atr14,
      bollb,
      wrma,
      md,
      initStop25: Number.isFinite(atr14) ? Math.max(0, c - 2.5 * atr14) : NaN,
      midBeLevel: Number.isFinite(span) ? lower + 0.55 * span : NaN,
      upperRideLevel: Number.isFinite(span) ? lower + 0.95 * span : NaN,
      distToLowerPct,
    };

    return {
      ready: true,
      metCount,
      total: items.length,
      items,
      statusTone,
      statusBadge,
      statusNote,
      levels,
    };
  }

  function exitReasonLabel(reason) {
    const map = {
      be_stop: '中轨保本离场',
      atr_stop: 'ATR 硬防守离场',
      upper_ride_exit: '冲上轨后骑行离场',
      time_stop: '超时未涨离场',
      trail_stop: '3ATR 追踪离场',
      orig_s: '原版跌回上轨',
      eop_mark_to_market: '期末市值结转',
    };
    return map[reason] || reason || '—';
  }

  function evaluateStock(params) {
    const p = params || {};
    const bars = normalizeBars(p.bars, p.priceHistory);
    const code = String(p.code || '').trim();
    const isIndex = Boolean(p.isIndex) || /^(sh000|sz399|sh51|sz15)/i.test(code);
    const cost = isIndex ? 0.001 : 0.002;
    const ind = computeIndicators(bars);
    const archetype = classifyArchetype({ ind, quote: p.quote, code, isIndex });

    // 近 5 年起始日（默认 2022-01-01 或最多 1250 根日线，保证与 OOS 口径一致）
    const startDate = p.startDate || (ind.n > 0 ? (ind.dates[Math.max(0, ind.n - 1250)] > '2022-01-01' ? ind.dates[Math.max(0, ind.n - 1250)] : '2022-01-01') : '2022-01-01');
    const order = ['r8a', 'r8b', 'r6', 't1'];
    const models = {};
    for (const id of order) {
      const bt = backtestSeries(bars, { variant: id, ind, start: startDate, cost, isAStock: !isIndex });
      const summary = summarizeTrades(bt.trades);
      const isBlocked = archetype.blocked.includes(id);
      const isPrimary = archetype.primary.includes(id);
      let fitTag = '参考对照';
      let fitTone = 'neutral';
      if (isBlocked) {
        fitTag = '股性屏蔽（不适配）';
        fitTone = 'bad';
      } else if (summary.nTrades < 8) {
        fitTag = isPrimary ? `主框架 · 样本偏少(n=${summary.nTrades})` : `样本偏少(n=${summary.nTrades})`;
        fitTone = isPrimary ? 'near' : 'neutral';
      } else if (summary.profitFactor != null && summary.profitFactor >= 1.25 && bt.totalReturn > -0.05) {
        fitTag = isPrimary ? '结构匹配 · 历史复算有效' : '历史复算有效';
        fitTone = 'good';
      } else if (summary.profitFactor != null && summary.profitFactor < 0.90) {
        fitTag = '历史复算偏弱';
        fitTone = 'bad';
      } else if (isPrimary) {
        fitTag = '主框架 · 历史中性';
        fitTone = 'near';
      }
      models[id] = {
        preset: PRESETS[id],
        backtest: bt,
        summary,
        isPrimary,
        isBlocked,
        fitTag,
        fitTone,
      };
    }

    const checklist = buildLiveChecklist(ind, models.r8a.backtest, models.r6.backtest, models.t1.backtest, archetype);
    return {
      code,
      name: p.name || code,
      isIndex,
      nBars: ind.n,
      dataStart: ind.n ? ind.dates[0] : null,
      dataEnd: ind.n ? ind.dates[ind.n - 1] : null,
      backtestStart: models.r8a.backtest.startDate || startDate,
      dataSourceLabel: p.dataSourceLabel || '当前日线序列',
      archetype,
      checklist,
      models,
      order,
    };
  }

  function fmtNum(v, d = 2) {
    return Number.isFinite(v) ? v.toFixed(d) : '—';
  }
  function fmtPct(v, d = 1, signed = false) {
    if (!Number.isFinite(v)) return '—';
    const sign = signed && v > 0 ? '+' : '';
    return `${sign}${(v * 100).toFixed(d)}%`;
  }

  function renderHtml(report) {
    if (!report || !report.checklist?.ready) {
      return '<div class="bwm-empty"><p>日线历史不足（需至少 60 根日线）或尚未加载完成，暂无法运行布林威廉 V2 股性适配体检。</p></div>';
    }
    const { archetype, checklist, models, order } = report;
    const lv = checklist.levels;
    const primaryNames = archetype.primary.map((id) => PRESETS[id].shortLabel).join(' + ');
    const blockedNames = archetype.blocked.length
      ? archetype.blocked.map((id) => PRESETS[id].shortLabel).join('、')
      : '无';

    const metaBits = [
      Number.isFinite(archetype.marketCapYi) ? `总市值 ${archetype.marketCapYi.toFixed(0)}亿` : null,
      Number.isFinite(archetype.avgAmtYi) ? `20日均额 ${archetype.avgAmtYi.toFixed(1)}亿` : null,
      Number.isFinite(archetype.peTtm) ? `PE(TTM) ${archetype.peTtm.toFixed(1)}x` : null,
      Number.isFinite(archetype.atrPct) ? `日波幅 ${(archetype.atrPct * 100).toFixed(1)}%` : null,
      Number.isFinite(archetype.er250) ? `250日趋势效率 ${(archetype.er250 * 100).toFixed(0)}%` : null,
    ].filter(Boolean).join(' · ');

    const checklistHtml = checklist.items.map((it) => `
      <li class="bwm-check-item ${it.met ? 'is-met' : 'is-miss'}">
        <span class="bwm-check-icon" aria-hidden="true">${it.met ? '✓' : '✕'}</span>
        <div>
          <strong>${esc(it.label)}</strong>
          <small>${esc(it.detail)}</small>
        </div>
      </li>`).join('');

    const bhRet = models.r8a.backtest.bhReturn;
    const bhMdd = models.r8a.backtest.bhMdd;
    const modelRows = order.map((id) => {
      const m = models[id];
      const s = m.summary;
      const bt = m.backtest;
      return `<tr class="${m.isPrimary ? 'bwm-row-primary' : ''} ${m.isBlocked ? 'bwm-row-blocked' : ''}">
        <td><strong>${esc(m.preset.shortLabel)}</strong><small class="bwm-sub">${esc(m.preset.label)}</small></td>
        <td><span class="bwm-fit bwm-fit-${m.fitTone}">${esc(m.fitTag)}</span></td>
        <td class="r">${s.nTrades}</td>
        <td class="r">${fmtPct(s.winRate, 1)}</td>
        <td class="r">${fmtNum(s.plr, 2)}</td>
        <td class="r">${fmtNum(s.profitFactor, 2)}</td>
        <td class="r">${fmtPct(s.expectancy, 2, true)}</td>
        <td class="r">${fmtPct(bt.totalReturn, 1, true)}</td>
        <td class="r">${fmtPct(bt.mdd, 1)}</td>
      </tr>`;
    }).join('');

    const primaryId = archetype.primary[0] || 'r8a';
    const recentTrades = (models[primaryId]?.backtest?.trades || []).slice(-5).reverse();
    const tradesHtml = recentTrades.length
      ? `<details class="bwm-trades"><summary>展开主模型（${esc(PRESETS[primaryId].shortLabel)}）最近 ${recentTrades.length} 笔历史模拟明细</summary>
          <div class="table-scroll"><table class="bwm-table bwm-trades-table"><thead><tr>
            <th>入场日</th><th>出场日</th><th class="r">入场价</th><th class="r">出场价</th><th class="r">持有(日)</th><th class="r">单笔收益</th><th>离场原因</th>
          </tr></thead><tbody>${recentTrades.map((t) => `<tr>
            <td>${esc(t.entryDate)}</td><td>${esc(t.exitDate)}</td>
            <td class="r">${fmtNum(t.entryPx, 2)}</td><td class="r">${fmtNum(t.exitPx, 2)}</td>
            <td class="r">${t.hold}</td>
            <td class="r ${t.ret >= 0 ? 'up' : 'dn'}">${fmtPct(t.ret, 1, true)}</td>
            <td>${esc(exitReasonLabel(t.reason))}</td>
          </tr>`).join('')}</tbody></table></div></details>`
      : '';

    return `
      <div class="bwm-head">
        <div>
          <h2 id="boll-wr-title">布林威廉 V2 · 股性适配与 5 年体检台</h2>
          <p class="bwm-meta">截至 ${esc(lv.asof)} · ${esc(report.dataSourceLabel)}（${report.nBars} 根日线，体检起点 ${esc(report.backtestStart)}）</p>
        </div>
        <span class="bwm-status bwm-tone-${checklist.statusTone}">${esc(checklist.statusBadge)}</span>
      </div>

      <div class="bwm-archetype">
        <div class="bwm-arch-top">
          <span class="bwm-tier">股性路由：${esc(archetype.title)}</span>
          <span class="bwm-regime">${esc(archetype.regimeLabel)}</span>
        </div>
        <p class="bwm-arch-line">
          <strong>结构主适配：</strong><span class="bwm-pill-ok">${esc(primaryNames)}</span>
          <strong style="margin-left:10px">结构屏蔽：</strong><span class="bwm-pill-ban">${esc(blockedNames)}</span>
        </p>
        ${metaBits ? `<p class="bwm-arch-meta">${esc(metaBits)}</p>` : ''}
        <p class="bwm-arch-note">${esc(archetype.rationale)}</p>
      </div>

      <div class="bwm-levels" aria-label="关键公式参考价位">
        <div><small>最新收盘</small><strong>${fmtNum(lv.close, 2)}</strong><small>BOLLB ${fmtNum(lv.bollb, 2)} / WRMA ${fmtNum(lv.wrma, 2)}</small></div>
        <div><small>布林下 / 中 / 上轨</small><strong>${fmtNum(lv.lower, 2)} / ${fmtNum(lv.mid, 2)} / ${fmtNum(lv.upper, 2)}</strong><small>MA10 ${fmtNum(lv.ma10, 2)} · MA60 ${fmtNum(lv.ma60, 2)}</small></div>
        <div><small>2.5×ATR 初始防守位</small><strong>${fmtNum(lv.initStop25, 2)}</strong><small>ATR14 = ${fmtNum(lv.atr14, 2)}</small></div>
        <div><small>中轨保本 / 上轨骑行位</small><strong>${fmtNum(lv.midBeLevel, 2)} / ${fmtNum(lv.upperRideLevel, 2)}</strong><small>BOLLB 0.55 / 0.95 参考线</small></div>
      </div>

      <div class="bwm-section">
        <div class="bwm-subhead">
          <h3>R8a（B背）当日 8 项条件逐项亮灯（已满足 ${checklist.metCount} / ${checklist.total}）</h3>
          ${checklist.statusNote ? `<span class="bwm-subnote">${esc(checklist.statusNote)}</span>` : ''}
        </div>
        <ul class="bwm-checklist">${checklistHtml}</ul>
      </div>

      <div class="bwm-section">
        <div class="bwm-subhead">
          <h3>该股四模型严格 T+1 历史复算对比（${esc(report.backtestStart)} – ${esc(lv.asof)}）</h3>
          <span class="bwm-subnote">同期一直持有：累计 ${fmtPct(bhRet, 1, true)} · 最大回撤 ${fmtPct(bhMdd, 1)}</span>
        </div>
        <div class="table-scroll">
          <table class="bwm-table">
            <thead>
              <tr>
                <th>模型档位</th><th>两层适配核对</th><th class="r">次数</th><th class="r">正收益占比</th>
                <th class="r">盈亏比</th><th class="r">PF</th><th class="r">单笔期望</th>
                <th class="r">区间累计</th><th class="r">最大回撤</th>
              </tr>
            </thead>
            <tbody>${modelRows}</tbody>
          </table>
        </div>
        ${tradesHtml}
      </div>

      <p class="bwm-foot">口径：严格收盘确认、次日开盘模拟成交（A股扣 0.20% 往返成本、过滤一字涨跌停、期末未平仓按最后收盘结转）。先按客观股性定框架，再以单股历史体检排雷；单模型样本数 &lt; 8 时标注样本偏少。本面板仅作历史重算研究对照，不构成投资建议。</p>
    `;
  }

  return {
    PRESETS,
    normalizeBars,
    computeIndicators,
    generateEntrySignals,
    backtestSeries,
    summarizeTrades,
    classifyArchetype,
    buildLiveChecklist,
    evaluateStock,
    renderHtml,
    exitReasonLabel,
  };
});
