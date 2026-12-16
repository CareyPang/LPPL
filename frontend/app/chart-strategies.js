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
  function study(id,bars) {
    if (id==='squeeze') return squeeze(bars);
    if (id==='ema' || id==='breakout') return trend(bars,id);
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
