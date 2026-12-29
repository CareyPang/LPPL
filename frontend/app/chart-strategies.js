/* Locally defined, long/flat research rules. Indicator inspiration & execution
   differences documented in docs/chart-strategies-2026-12-15.md. No Pine evaluation. */
(function (root) {
  'use strict';
  const defs = {
    manual:['手动练习','从当前收盘开始，自选比例，下一根开盘成交。'],
    combo:['策略组合 · 自选条件','勾选条件，逐项对比它们对收益和回撤的影响。'],
    squeeze:['Squeeze Momentum · 动量释放','布林带进入肯特纳通道后，第一次完全向外释放且动量为正时买入。持有时动量减弱或非正就卖出。20 日，BB 2 倍，KC 1.5 倍。'],
    ema:['EMA 20 / 60 · 趋势交叉','20 日 EMA 上穿 60 日 EMA 时买入，下穿时卖出。只在交叉当天发信号。'],
    breakout:['通道 20 / 10 · 突破','收盘突破此前 20 日最高价时买入，跌破此前 10 日最低价时卖出。通道不含当天。'],
    boll_wr_r8a:['布林威廉 V2 · R8a 破下轨底背离防守','近8日破下轨+底背离+WRMA>0.72拐头+收阳入场；2.5ATR止损+过中轨保本+冲上轨骑行+25日超时。'],
    boll_wr_r8b:['布林威廉 V2 · R8b 底背离高胜率版','同 R8a 入场，关闭中轨保本洗盘、3.0ATR止损+冲上轨骑行+35日超时。'],
    boll_wr_r6:['布林威廉 V2 · R6 指数反抽防守','近6日破下轨+WRMA>0.75拐头+收阳入场；2.5ATR止损+过中轨保本+冲上轨骑行，适合宽基/ETF。'],
    boll_wr_t1:['布林威廉 V2 · T1 龙头突破（限大市值）','BOLLB上穿0.90+C>MA60上行+WRMA<0.30+放量入场，3ATR追踪；仅限大市值流动龙头，小盘慎用。'],
    numericFile:['导入 CSV · 数字信号','自有或获授权的日线信号须有 time 和 LPPL_BS 列，日期 YYYY-MM-DD，1 买、−1 卖、0 跳过。成交记录不能用作信号。'],
    csv:['导入 CSV · 收盘信号','仅接受自有或获授权的日线收盘决定。不能导入 Pine 源码或把已成交的时间当成信号日。']
  };
  function regressionEnd(values) {
    const n=values.length, mid=(n-1)/2;
    let sum=0, cross=0;
    for (let j=0;j<n;j++) { sum+=values[j]; cross+=(j-mid)*values[j]; }
    return sum/n + mid*cross/(n*(n*n-1)/12);
  }
  const mean = a => a.reduce((u,v)=>u+v,0)/a.length;
  function complete(b) {
    return Number.isFinite(b.high) && Number.isFinite(b.low) &&
      b.low>0 && b.high>=b.close && b.low<=b.close;
  }
  function squeeze(bars) {
    const history=[],tr=[],residuals=[],points=[],signals=[];
    let armed=false, previous=null;
    for (const [i,bar] of bars.entries()) {
      if (!complete(bar)) {
        history.length=tr.length=residuals.length=0;
        armed=false; previous=null;
        continue;
      }
      const last=bars[i-1]?.close ?? bar.close;
      history.push(bar);
      tr.push(Math.max(bar.high,last)-Math.min(bar.low,last));
      if (history.length>20) {history.shift();tr.shift();}
      if (history.length<20) continue;
      const mid=mean(history.map(b=>b.close));
      const halfRange=(Math.max(...history.map(b=>b.high))+Math.min(...history.map(b=>b.low)))/2;
      residuals.push(bar.close-(mid+halfRange)/2);
      if (residuals.length>20) residuals.shift();
      const bb=2*Math.sqrt(mean(history.map(b=>(b.close-mid)**2)));
      const kc=1.5*mean(tr);
      const compressed=bb<kc, released=armed && bb>kc;
      if (compressed) armed=true;
      else if (released) armed=false;
      if (residuals.length<20) continue;
      const value=regressionEnd(residuals);
      points.push({day:bar.date,value,compressed,released});
      const fading=value<=0 || (previous!=null && value<previous);
      if (released && value>0) signals.push({day:bar.date,side:'buy',exitIfHeld:fading,note:'挤压释放，动量为正'});
      else if (fading)
        signals.push({day:bar.date,side:'sell',note:'动量转弱'});
      previous=value;
    }
    return {signals,points};
  }
  const hasHigh = b => Number.isFinite(b.high) && b.high>=b.close;
  const hasLow = b => Number.isFinite(b.low) && b.low>0 && b.low<=b.close;
  function trend(bars,id) {
    const signals=[];
    let fast=0, slow=0;
    for (const [i,bar] of bars.entries()) {
      const before=fast-slow;
      fast=i ? fast+2/21*(bar.close-fast) : bar.close;
      slow=i ? slow+2/61*(bar.close-slow) : bar.close;
      let buy=false, sell=false;
      if (id==='ema' && i>=60) {
        buy=before<=0 && fast>slow;
        sell=before>=0 && fast<slow;
      } else if (id==='breakout' && i>=20) {
        const prior=bars.slice(i-20,i);
        buy=prior.every(hasHigh) && bar.close>Math.max(...prior.map(b=>b.high));
        sell=prior.slice(-10).every(hasLow) && bar.close<Math.min(...prior.slice(-10).map(b=>b.low));
      }
      if (buy || sell) signals.push({day:bar.date,side:buy?'buy':'sell',note:defs[id][0]});
    }
    return {signals,points:[]};
  }
  const BOLL_WR_IDS = { boll_wr_r8a:'r8a', boll_wr_r8b:'r8b', boll_wr_r6:'r6', boll_wr_t1:'t1' };
  function getBollWrEngine() {
    if (root.BollWrMatch) return root.BollWrMatch;
    if (typeof require === 'function') {
      try { return require('./boll-wr-match.js'); } catch { return null; }
    }
    return null;
  }
  function bollWrStudy(id, bars) {
    const engine = getBollWrEngine();
    const variant = BOLL_WR_IDS[id];
    if (!engine || !variant) throw new Error('策略不可用。');
    const clean = engine.normalizeBars(bars);
    const ind = engine.computeIndicators(clean);
    const sigArr = engine.generateEntrySignals(ind, variant);
    const cfg = engine.PRESETS[variant];
    const signals = [];
    let inPos = false, entryPx = 0, entryIdx = -1, stopPx = 0, peakPx = 0, hitMid = false, hitUpper = false;
    for (let i = 1; i < ind.n; i += 1) {
      if (!inPos && sigArr[i]) {
        signals.push({ day: ind.dates[i], side: 'buy', note: defs[id][0] });
        if (i + 1 < ind.n) {
          inPos = true;
          entryPx = ind.open[i + 1];
          entryIdx = i + 1;
          const ar = Number.isFinite(ind.atr14[i]) && ind.atr14[i] > 0 ? ind.atr14[i] : entryPx * 0.03;
          stopPx = cfg.stopAtr > 0 ? entryPx - cfg.stopAtr * ar : 0;
          peakPx = ind.high[i + 1];
          hitMid = false; hitUpper = false;
        }
        continue;
      }
      if (inPos && i >= entryIdx) {
        if (ind.high[i] > peakPx) peakPx = ind.high[i];
        const c = ind.close[i];
        const ar = Number.isFinite(ind.atr14[i]) && ind.atr14[i] > 0 ? ind.atr14[i] : c * 0.03;
        const hold = i - entryIdx;
        if (Number.isFinite(ind.bollb[i]) && ind.bollb[i] >= 0.55) hitMid = true;
        if (Number.isFinite(ind.bollb[i]) && ind.bollb[i] >= 0.95) hitUpper = true;
        let exitNote = '';
        if (cfg.exitMode === 'trend_3atr') {
          if (c < Math.max(stopPx, peakPx - cfg.trailAtr * ar)) exitNote = '3ATR 追踪离场';
        } else if (cfg.exitMode === 'mr_ride') {
          if (cfg.useBeMid && hitMid) stopPx = Math.max(stopPx, entryPx * 0.995);
          if (c < stopPx) exitNote = (cfg.useBeMid && hitMid) ? '中轨保本离场' : 'ATR 防守离场';
          else if (hitUpper && (c < peakPx - cfg.trailAtr * ar || (Number.isFinite(ind.ma10[i]) && c < ind.ma10[i] && ind.md[i] < ind.md[i - 1]))) {
            exitNote = '冲上轨后骑行离场';
          } else if (cfg.maxHold > 0 && hold >= cfg.maxHold && c < entryPx * 1.03) {
            exitNote = '超时离场';
          }
        }
        if (exitNote) {
          signals.push({ day: ind.dates[i], side: 'sell', note: exitNote });
          inPos = false;
        }
      }
    }
    return { signals, points: [] };
  }
  function study(id,bars) {
    if (id==='squeeze') return squeeze(bars);
    if (id==='ema' || id==='breakout') return trend(bars,id);
    if (BOLL_WR_IDS[id]) return bollWrStudy(id,bars);
    throw new Error('策略不可用。');
  }
  // Read the last decision before inventory filtering, so both hypothetical
  // positions use exactly the same event as the backtest.
  function assess(id,bars,signals,points) {
    const day=bars.at(-1).date;
    const signal=signals.at(-1)?.day===day ? signals.at(-1) : null;
    let label, exit, detail='', entryReady=true, exitReady=true, external=false;
    if (id==='ema') {
      label='20 日 EMA 上穿 60 日 EMA';
      exit='20 日 EMA 下穿 60 日 EMA';
      entryReady=exitReady=bars.length>=61;
    } else if (id==='squeeze') {
      label='首次释放且动量为正';
      exit='动量减弱或非正';
      const point=points.at(-1);
      entryReady=exitReady=point?.day===day;
      if (entryReady) detail=(point.compressed?'挤压中':point.released?'释放':'未新释放')+' · 动量 '+point.value.toFixed(2);
    } else if (id==='breakout') {
      const prior=bars.slice(-21,-1);
      entryReady=prior.length===20 && prior.every(hasHigh);
      exitReady=prior.length===20 && prior.slice(-10).every(hasLow);
      label='收盘高于前 20 日高点'+(entryReady?' '+Math.max(...prior.map(b=>b.high)).toFixed(2):'');
      exit='收盘跌破前 10 日低点'+(exitReady?' '+Math.min(...prior.slice(-10).map(b=>b.low)).toFixed(2):'');
    } else if (BOLL_WR_IDS[id]) {
      label = defs[id][0];
      exit = id === 'boll_wr_t1' ? '跌破 2ATR 初始止损或 3ATR 移动追踪' : 'ATR防守 / 过中轨保本 / 冲上轨骑行 / 超时离场';
      entryReady = exitReady = bars.length >= 60;
    } else {
      label='文件标记买入';exit='文件标记卖出';external=true;
    }
    return {day,external,tests:[{key:id,label,detail,met:entryReady ? signal?.side==='buy' : null}],
      exit:{label:exit,met:exitReady ? signal?.side==='sell'||!!signal?.exitIfHeld : null}};
  }
  function run(paper,id,bars,start,options,imported) {
    const active=bars.filter(b=>b.date>=start);
    const calc=(id==='csv' || id==='numericFile') ? {signals:imported||[],points:[]} : study(id,bars);
    const signals=calc.signals.filter(s=>s.day>=start && s.day<=bars.at(-1)?.date)
      .map(s=>({...s,pct:100}));
    // Reconcile intents with actual fills. An unexecuted buy cannot create a sell.
    const ledger=paper.simulate(active,signals,options,{flatOnly:true});
    const warnings=[];
    if (id==='squeeze' && !calc.points.some(p=>p.day>=start)) warnings.push('动量预热需要连续 39 根有高低价的日线。');
    if (id==='ema' && bars.length<61) warnings.push('均线交叉需要至少 61 根收盘价。');
    if (id==='breakout' && !bars.some((_,i)=>i>=20 && bars.slice(i-20,i).every(hasHigh)))
      warnings.push('突破需要此前 20 根连续高价。');
    if (!active.length) warnings.push('还没走到策略起点。');
    if (active.length && !ledger.trades.length && !ledger.pending && !warnings.length) warnings.push('区间内没有可执行的入场信号。');
    const assessment=active.length ? assess(id,bars,signals,calc.points) : null;
    return {...ledger,assessment,points:calc.points.filter(p=>p.day>=start),warnings,strategy:id,start};
  }
  const api={defs,study,regressionEnd,run};
  if (typeof module==='object' && module.exports) module.exports=api;
  else root.ChartStrategies=api;
})(typeof window!=='undefined'?window:globalThis);
