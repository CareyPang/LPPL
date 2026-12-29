/* TradingView-inspired causal technical studies for chart overlays and research backtests.
   Includes:
   1. Kalman Velocity Trend Channel (2D position-velocity Kalman filter + ATR bands)
   2. Penumbra: Liquidity Sweep, Spring & Double Top (causal swing pools + invalidation)
   3. DeMARK 9-13 (TD Sequential Setup 1-9, Perfected 9, TDST levels & Countdown 1-13)
   4. StockMarketCycles / Eliades Cycle Projections (Hurst offset MA & symmetrical target bands)
   Strictly causal (no lookahead). Pure research/visualization math; no trading advice. */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.ChartTvStudies = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  function barTime(b) {
    return b && (b.date || b.time || b.label || '');
  }

  function validClose(b) {
    return Boolean(b && Number.isFinite(b.close) && b.close > 0);
  }

  function validOhlc(b) {
    return Boolean(
      validClose(b)
      && Number.isFinite(b.open) && b.open > 0
      && Number.isFinite(b.high) && Number.isFinite(b.low) && b.low > 0
      && b.high >= Math.max(b.open, b.close, b.low)
      && b.low <= Math.min(b.open, b.close)
    );
  }

  function calcAtr(bars, period) {
    const n = bars.length;
    const out = new Array(n).fill(null);
    let atr = 0;
    let streak = 0;
    for (let i = 0; i < n; i++) {
      const b = bars[i];
      if (!validOhlc(b)) {
        atr = 0;
        streak = 0;
        continue;
      }
      const prevClose = streak > 0 && validClose(bars[i - 1]) ? bars[i - 1].close : b.close;
      const tr = Math.max(b.high, prevClose) - Math.min(b.low, prevClose);
      if (streak < period) {
        atr += tr / period;
        streak++;
        if (streak === period && Number.isFinite(atr)) out[i] = atr;
      } else {
        atr = atr + (tr - atr) / period;
        if (Number.isFinite(atr)) out[i] = atr;
      }
    }
    return out;
  }

  function calcSma(values, period) {
    const n = values.length;
    const out = new Array(n).fill(null);
    let sum = 0;
    let count = 0;
    for (let i = 0; i < n; i++) {
      const v = values[i];
      if (!Number.isFinite(v)) {
        sum = 0;
        count = 0;
        continue;
      }
      sum += v;
      count++;
      if (count > period) {
        sum -= values[i - period];
        count = period;
      }
      if (count === period) out[i] = sum / period;
    }
    return out;
  }

  /* 1. Kalman Velocity Trend Channel [QuantAlgo-inspired 2D position-velocity filter] */
  function kalmanVelocityChannel(bars, opts) {
    const rows = Array.isArray(bars) ? bars : [];
    const n = rows.length;
    const gain = Number.isFinite(opts?.gain) && opts.gain > 0.001 && opts.gain <= 0.9 ? opts.gain : 0.08;
    const atrLen = Number.isInteger(opts?.atrLen) && opts.atrLen >= 2 ? opts.atrLen : 14;
    const mult = Number.isFinite(opts?.mult) && opts.mult > 0 ? opts.mult : 2.0;

    const mid = new Array(n).fill(null);
    const upper = new Array(n).fill(null);
    const lower = new Array(n).fill(null);
    const velocity = new Array(n).fill(null);
    const trend = new Array(n).fill(0);
    const atr = calcAtr(rows, atrLen);

    let x = null;
    let v = 0;
    for (let i = 0; i < n; i++) {
      const b = rows[i];
      if (!validClose(b)) {
        x = null;
        v = 0;
        continue;
      }
      if (x === null) {
        x = b.close;
        v = 0;
      } else {
        const err = b.close - (x + v);
        x = x + v + gain * err;
        v = v + (gain * gain) * err;
      }
      mid[i] = x;
      velocity[i] = v;
      trend[i] = v > 0 ? 1 : v < 0 ? -1 : 0;
      const band = Number.isFinite(atr[i]) ? atr[i] * mult : null;
      if (band !== null) {
        upper[i] = x + band;
        lower[i] = x - band;
      }
    }
    return { mid, upper, lower, velocity, trend };
  }

  /* 2. Penumbra: Liquidity Sweep, Spring & Double Top [ProEA-inspired causal structure] */
  function penumbraLiquidity(bars, opts) {
    const rows = Array.isArray(bars) ? bars : [];
    const n = rows.length;
    const pivotLen = Number.isInteger(opts?.pivotLen) && opts.pivotLen >= 2 ? opts.pivotLen : 5;
    const doubleTol = Number.isFinite(opts?.doubleTol) ? opts.doubleTol : 0.015;
    const minDoubleGap = Number.isInteger(opts?.minDoubleGap) ? opts.minDoubleGap : 5;

    const support = new Array(n).fill(null);
    const resistance = new Array(n).fill(null);
    const invalidation = new Array(n).fill(null);
    const events = [];

    const swingHighs = [];
    const swingLows = [];
    let activeSupport = null;
    let activeResistance = null;
    let lastInv = null;

    for (let i = 0; i < n; i++) {
      const b = rows[i];
      // Strictly causal pivot confirmation: at bar i, confirm bar p = i - pivotLen using [p-L .. p+L]
      const p = i - pivotLen;
      if (p >= pivotLen && validOhlc(rows[p])) {
        let okWindow = true;
        let isHigh = true;
        let isLow = true;
        const ph = rows[p].high;
        const pl = rows[p].low;
        for (let j = p - pivotLen; j <= i; j++) {
          if (!validOhlc(rows[j])) { okWindow = false; break; }
          if (j !== p) {
            if (rows[j].high >= ph) isHigh = false;
            if (rows[j].low <= pl) isLow = false;
          }
        }
        if (okWindow) {
          if (isHigh) {
            swingHighs.push({ index: p, price: ph, swept: false });
            if (swingHighs.length > 8) swingHighs.shift();
            activeResistance = swingHighs[swingHighs.length - 1];
          }
          if (isLow) {
            swingLows.push({ index: p, price: pl, swept: false });
            if (swingLows.length > 8) swingLows.shift();
            activeSupport = swingLows[swingLows.length - 1];
          }
        }
      }

      if (activeSupport) support[i] = activeSupport.price;
      if (activeResistance) resistance[i] = activeResistance.price;

      if (!validOhlc(b)) continue;
      const range = Math.max(1e-9, b.high - b.low);

      // Spring (bullish liquidity sweep below confirmed swing low, closing back above it)
      if (activeSupport && !activeSupport.swept && i > activeSupport.index + pivotLen) {
        const lvl = activeSupport.price;
        const lowerWick = Math.min(b.open, b.close) - b.low;
        if (b.low < lvl && b.close > lvl && (b.close >= b.open || lowerWick / range >= 0.35)) {
          activeSupport.swept = true;
          lastInv = b.low;
          events.push({
            index: i,
            time: barTime(b),
            kind: 'spring',
            side: 'buy',
            level: lvl,
            invalidation: b.low,
            label: 'Spring',
          });
        } else if (b.close < lvl * 0.985) {
          // Confirmed breakdown invalidates the old support pool
          activeSupport.swept = true;
        }
      }

      // Bearish Liquidity Sweep / Double Top Rejection above confirmed swing high
      if (activeResistance && !activeResistance.swept && i > activeResistance.index + pivotLen) {
        const lvl = activeResistance.price;
        const upperWick = b.high - Math.max(b.open, b.close);
        if (b.high > lvl && b.close < lvl && (b.close <= b.open || upperWick / range >= 0.35)) {
          const prevHigh = swingHighs.length >= 2 ? swingHighs[swingHighs.length - 2] : null;
          const isDoubleTop = Boolean(
            prevHigh
            && activeResistance.index - prevHigh.index >= minDoubleGap
            && Math.abs(lvl - prevHigh.price) / prevHigh.price <= doubleTol
          );
          activeResistance.swept = true;
          lastInv = b.high;
          events.push({
            index: i,
            time: barTime(b),
            kind: isDoubleTop ? 'double_top_sweep' : 'sweep',
            side: 'sell',
            level: lvl,
            invalidation: b.high,
            label: isDoubleTop ? '双顶Sweep' : 'Sweep',
          });
        } else if (b.close > lvl * 1.015) {
          activeResistance.swept = true;
        }
      }

      if (lastInv !== null) invalidation[i] = lastInv;
    }

    return { support, resistance, invalidation, events };
  }

  /* 3. DeMARK 9-13 (TD Sequential: Setup 1-9, Perfected 9, TDST, Countdown 1-13) */
  function demarkSequential(bars) {
    const rows = Array.isArray(bars) ? bars : [];
    const n = rows.length;
    const buySetup = new Array(n).fill(0);
    const sellSetup = new Array(n).fill(0);
    const buyPerfected = new Array(n).fill(false);
    const sellPerfected = new Array(n).fill(false);
    const buyCountdown = new Array(n).fill(0);
    const sellCountdown = new Array(n).fill(0);
    const tdstSupport = new Array(n).fill(null);
    const tdstResistance = new Array(n).fill(null);
    const marks = [];

    let bSet = 0;
    let sSet = 0;
    let curTdstRes = null;
    let curTdstSup = null;

    let bCdActive = false;
    let bCdCount = 0;
    let bCdStartIdx = -1;
    let bCdBar8Close = null;

    let sCdActive = false;
    let sCdCount = 0;
    let sCdStartIdx = -1;
    let sCdBar8Close = null;

    for (let i = 0; i < n; i++) {
      const b = rows[i];
      if (!validOhlc(b)) {
        bSet = 0; sSet = 0;
        bCdActive = false; sCdActive = false;
        bCdCount = 0; sCdCount = 0;
        continue;
      }

      if (i >= 4 && validOhlc(rows[i - 4])) {
        if (b.close < rows[i - 4].close) {
          bSet = bSet >= 9 ? 1 : bSet + 1;
          sSet = 0;
        } else if (b.close > rows[i - 4].close) {
          sSet = sSet >= 9 ? 1 : sSet + 1;
          bSet = 0;
        } else {
          bSet = 0;
          sSet = 0;
        }
      } else {
        bSet = 0;
        sSet = 0;
      }

      buySetup[i] = bSet;
      sellSetup[i] = sSet;

      if (bSet === 9) {
        let maxH = -Infinity;
        for (let k = i - 8; k <= i; k++) maxH = Math.max(maxH, rows[k].high);
        curTdstRes = maxH;
        const low89 = Math.min(rows[i].low, rows[i - 1].low);
        const low67 = Math.min(rows[i - 2].low, rows[i - 3].low);
        const perf = low89 <= low67;
        buyPerfected[i] = perf;
        marks.push({
          index: i,
          time: barTime(b),
          side: 'buy',
          kind: perf ? 'buy_p9' : 'buy_9',
          text: perf ? '底9★' : '底9',
          price: b.low,
        });
        // Activate Buy Countdown if not already running; always cancel opposing Sell Countdown
        if (!bCdActive) {
          bCdActive = true;
          bCdCount = 0;
          bCdStartIdx = i;
          bCdBar8Close = null;
        }
        sCdActive = false;
        sCdCount = 0;
      }

      if (sSet === 9) {
        let minL = Infinity;
        for (let k = i - 8; k <= i; k++) minL = Math.min(minL, rows[k].low);
        curTdstSup = minL;
        const high89 = Math.max(rows[i].high, rows[i - 1].high);
        const high67 = Math.max(rows[i - 2].high, rows[i - 3].high);
        const perf = high89 >= high67;
        sellPerfected[i] = perf;
        marks.push({
          index: i,
          time: barTime(b),
          side: 'sell',
          kind: perf ? 'sell_p9' : 'sell_9',
          text: perf ? '顶9★' : '顶9',
          price: b.high,
        });
        // Activate Sell Countdown if not already running; always cancel opposing Buy Countdown
        if (!sCdActive) {
          sCdActive = true;
          sCdCount = 0;
          sCdStartIdx = i;
          sCdBar8Close = null;
        }
        bCdActive = false;
        bCdCount = 0;
      }

      // TDST cancellation check
      if (bCdActive && curTdstRes !== null && b.close > curTdstRes) {
        bCdActive = false;
        bCdCount = 0;
      }
      if (sCdActive && curTdstSup !== null && b.close < curTdstSup) {
        sCdActive = false;
        sCdCount = 0;
      }

      // Non-consecutive Countdown 1..13 (DeMark 12-bar separation & bar-8 qualifier)
      if (bCdActive && i >= 2 && validOhlc(rows[i - 2])) {
        if (b.close <= rows[i - 2].low) {
          if (bCdCount < 12) {
            bCdCount++;
            if (bCdCount === 8) bCdBar8Close = b.close;
            buyCountdown[i] = bCdCount;
          } else if (
            bCdCount === 12
            && (i - bCdStartIdx) >= 12
            && (bCdBar8Close === null || b.low <= bCdBar8Close)
          ) {
            bCdCount = 13;
            buyCountdown[i] = 13;
            marks.push({
              index: i,
              time: barTime(b),
              side: 'buy',
              kind: 'buy_13',
              text: '底13',
              price: b.low,
            });
            bCdActive = false;
          }
        }
      }

      if (sCdActive && i >= 2 && validOhlc(rows[i - 2])) {
        if (b.close >= rows[i - 2].high) {
          if (sCdCount < 12) {
            sCdCount++;
            if (sCdCount === 8) sCdBar8Close = b.close;
            sellCountdown[i] = sCdCount;
          } else if (
            sCdCount === 12
            && (i - sCdStartIdx) >= 12
            && (sCdBar8Close === null || b.high >= sCdBar8Close)
          ) {
            sCdCount = 13;
            sellCountdown[i] = 13;
            marks.push({
              index: i,
              time: barTime(b),
              side: 'sell',
              kind: 'sell_13',
              text: '顶13',
              price: b.high,
            });
            sCdActive = false;
          }
        }
      }

      tdstSupport[i] = curTdstSup;
      tdstResistance[i] = curTdstRes;
    }

    return {
      buySetup,
      sellSetup,
      buyPerfected,
      sellPerfected,
      buyCountdown,
      sellCountdown,
      tdstSupport,
      tdstResistance,
      marks,
    };
  }

  /* 4. StockMarketCycles / Eliades Cycle Price Projections (causal Hurst offset MAs + target bands) */
  function eliadesCycles(bars, opts) {
    const rows = Array.isArray(bars) ? bars : [];
    const n = rows.length;
    const shortLen = Number.isInteger(opts?.shortLen) && opts.shortLen >= 4 ? opts.shortLen : 10;
    const longLen = Number.isInteger(opts?.longLen) && opts.longLen > shortLen ? opts.longLen : 20;
    const atrLen = Number.isInteger(opts?.atrLen) && opts.atrLen >= 2 ? opts.atrLen : 14;

    const closes = rows.map(b => (validClose(b) ? b.close : NaN));
    const offsetShort = calcSma(closes, shortLen);
    const offsetLong = calcSma(closes, longLen);
    const atr = calcAtr(rows, atrLen);

    const projHigh = new Array(n).fill(null);
    const projLow = new Array(n).fill(null);
    const boxes = [];

    let activeUp = null;
    let activeDown = null;

    for (let i = Math.max(shortLen, 2); i < n; i++) {
      const b = rows[i];
      const prev = rows[i - 1];
      const m = offsetShort[i];
      const mPrev = offsetShort[i - 1];
      if (!validOhlc(b) || !validOhlc(prev) || !Number.isFinite(m) || !Number.isFinite(mPrev)) continue;
      const ar = Number.isFinite(atr[i]) ? atr[i] : (b.high - b.low);

      // Upward half-cycle crossover: 2 consecutive closes above offsetShort after being below
      const crossedUp = b.close > m && prev.close > mPrev && i >= 2
        && Number.isFinite(offsetShort[i - 2]) && validClose(rows[i - 2])
        && rows[i - 2].close <= offsetShort[i - 2];
      if (crossedUp) {
        let cycleLow = Infinity;
        for (let k = Math.max(0, i - longLen); k <= i; k++) {
          if (validOhlc(rows[k])) cycleLow = Math.min(cycleLow, rows[k].low);
        }
        if (Number.isFinite(cycleLow) && cycleLow < m) {
          const midTarget = 2 * m - cycleLow;
          const half = Math.max(ar * 0.5, midTarget * 0.008);
          activeUp = {
            startIndex: i,
            endIndex: Math.min(n - 1, i + shortLen),
            direction: 'up',
            mid: midTarget,
            low: midTarget - half,
            high: midTarget + half,
            label: '周期上投射 ' + midTarget.toFixed(midTarget < 10 ? 3 : 2),
          };
          boxes.push(activeUp);
        }
      }

      // Downward half-cycle crossover: 2 consecutive closes below offsetShort after being above
      const crossedDown = b.close < m && prev.close < mPrev && i >= 2
        && Number.isFinite(offsetShort[i - 2]) && validClose(rows[i - 2])
        && rows[i - 2].close >= offsetShort[i - 2];
      if (crossedDown) {
        let cycleHigh = -Infinity;
        for (let k = Math.max(0, i - longLen); k <= i; k++) {
          if (validOhlc(rows[k])) cycleHigh = Math.max(cycleHigh, rows[k].high);
        }
        if (Number.isFinite(cycleHigh) && cycleHigh > m) {
          const midTarget = Math.max(0.01, 2 * m - cycleHigh);
          const half = Math.max(ar * 0.5, midTarget * 0.008);
          activeDown = {
            startIndex: i,
            endIndex: Math.min(n - 1, i + shortLen),
            direction: 'down',
            mid: midTarget,
            low: Math.max(0.01, midTarget - half),
            high: midTarget + half,
            label: '周期下投射 ' + midTarget.toFixed(midTarget < 10 ? 3 : 2),
          };
          boxes.push(activeDown);
        }
      }

      if (activeUp && i <= activeUp.startIndex + longLen) {
        projHigh[i] = activeUp.mid;
        if (b.high >= activeUp.low) activeUp.endIndex = Math.max(activeUp.endIndex, i);
      } else {
        activeUp = null;
      }
      if (activeDown && i <= activeDown.startIndex + longLen) {
        projLow[i] = activeDown.mid;
        if (b.low <= activeDown.high) activeDown.endIndex = Math.max(activeDown.endIndex, i);
      } else {
        activeDown = null;
      }
    }

    return { offsetShort, offsetLong, projHigh, projLow, boxes };
  }

  return {
    kalmanVelocityChannel,
    penumbraLiquidity,
    demarkSequential,
    eliadesCycles,
  };
});
