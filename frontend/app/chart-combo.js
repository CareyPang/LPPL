/* Daily strategy composition. Pure functions. Only as-of first reports are
   accepted. No fit, retrospective labels, price targets or trade endpoints. */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./chart-strategies.js'));
  else root.ChartCombo = factory(root.ChartStrategies);
})(typeof window === 'undefined' ? globalThis : window, function (studies) {
  'use strict';
  const names = {lppl:'LPPLS 底部区间',squeeze:'Squeeze 释放',volume:'成交量放大',breakout:'突破 20 日新高'};
  const all = Object.keys(names);
  const exits = {low10:'收盘跌破前 10 日低点',fade:'Squeeze 动量减弱或非正',
    hold5:'持有 5 日',hold10:'持有 10 日',hold20:'持有 20 日'};
  const defaults = {keys:['volume','breakout'], span:1, factor:1.5, cycles:1.5, exit:'low10', band:'original'};
  const sources = {'cn8-replay':'A 股 141 窗历史档案','mt-qfq-replay':'茅台前复权冻结样本','global-replay':'国际资产日线历史重放'};
  const version = 'combo.daily.v1';
  function check(value,message) {if (!value) throw new Error(message);}
  function settings(input) {
    const cfg = {...defaults,...input};
    check(Array.isArray(cfg.keys) && cfg.keys.length && cfg.keys.every(k=>all.includes(k)) &&
      new Set(cfg.keys).size===cfg.keys.length,'请至少勾选一个入场条件。');
    check([1,3,5,10].includes(cfg.span) && [1.2,1.5,2,3].includes(cfg.factor) &&
      [1.5,2.5].includes(cfg.cycles) && ['original','next'].includes(cfg.band) &&
      Object.hasOwn(exits,cfg.exit),'组合参数不在允许范围内。');
    return {keys:all.filter(k=>cfg.keys.includes(k)), span:cfg.span, factor:cfg.factor,
      cycles:cfg.cycles, exit:cfg.exit, band:cfg.band};
  }
  function date(d) {
    return typeof d==='string' && /^\d{4}-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d)) &&
      new Date(d).toISOString().slice(0,10)===d;
  }
  const longSymbols=['sh000001','sh000016','sh000300','sh000688','sh000905','sz399001','sz399006'];
  // The longer sample is an independent, immutable OHLCV file. It must never
  // extend the current feed by splicing a different vintage into it.
  function longBars(payload,symbol,cap) {
    const failure='长历史行情缺失或校验失败。保留原行情，可重试。';
    check(longSymbols.includes(symbol) && payload?.symbol===symbol && payload.schema==='index_bars.v1' &&
      payload.source==='frozen:v20261104' && date(cap),failure);
    const n=payload.dates?.length, values=['open','high','low','close','volume'];
    check(Array.isArray(payload.dates) && n>1 && n<=40000 && payload.dates[0]===payload.start &&
      payload.dates[n-1]===payload.end && values.every(k=>Array.isArray(payload[k]) && payload[k].length===n),failure);
    const rows=[];
    for (const [i,day] of payload.dates.entries()) {
      if (day>cap) break;
      check(date(day) && (!i || day>payload.dates[i-1]),failure);
      // Some early files have inverted OHLC. Warm up on 2016, score from 2017.
      if (day<'2016-01-01') continue;
      const row={date:day};
      for (const field of values) row[field]=payload[field][i];
      const {open,high,low,close,volume}=row;
      check([open,high,low,close].every(positive) && high>=Math.max(open,close) && low<=Math.min(open,close)
        && (volume===null || Number.isFinite(volume) && volume>=0),failure);
      rows.push(row);
    }
    check(rows.length>=2,'截止日前没有足够的长历史行情。');
    return rows;
  }
  function tape(payload,symbol) {
    const fail='LPPLS 档案的日期、来源或版本不符，未用于回测。';
    check(payload && payload.symbol===symbol,'底部档案与当前标的不符。');
    check(payload.schema==='lppls-first-window.v1' && payload.rule==='hard-141-d05-r08-w10-c10' &&
      payload.status==='historical_replay' && payload.first_visible_at===null &&
      Object.hasOwn(sources,payload.source) && /^[a-f0-9]{64}$/.test(payload.source_sha256),fail);
    const {sessions,coverage,issues}=payload;
    check(Array.isArray(sessions) && sessions.length>0 && sessions.length<=40000 &&
      Array.isArray(coverage) && coverage.length===2 && coverage[0]===sessions[0] && coverage[1]===sessions.at(-1) &&
      Array.isArray(issues) && issues.length<=2*sessions.length,fail);
    const index=new Map();
    for (const [i,day] of sessions.entries()) {
      check(date(day) && (!i || day>sessions[i-1]),fail);
      index.set(day,i);
    }
    const last = new Map(), rows=[];
    for (const row of issues) {
      check(Array.isArray(row) && row.length===5,fail);
      const [day,cycles,a,b,qualified]=row, i=index.get(day);
      check(i!==undefined && (cycles===1.5 || cycles===2.5) && Number.isInteger(a) && a>=1 && a<=111 &&
        b===a+9 && Number.isInteger(qualified) && qualified>=3 && qualified<=141 &&
        i-(last.get(cycles)??-10)>=10,fail);
      last.set(cycles,i);
      rows.push({day,cycles,a,b,qualified,i});
    }
    return {index,rows,calendar:sessions.slice(),symbol,start:coverage[0],end:coverage[1],sha:payload.source_sha256,
      source:payload.source,rule:payload.rule};
  }
  // Use actual observed sessions. Never append calendar days or a model's future placeholders.
  function bands(archive,cycles,through,kind) {
    const dates=new Map(), end=archive.index.get(through);
    check(end!=null,'当前日期不在底部档案交易日中。');
    for (const r of archive.rows) {
      if (r.cycles!==cycles || r.i>=end) continue;
      const a=kind==='next'?1:r.a;
      for (let j=r.i+a;j<=Math.min(end,r.i+a+9);j++) {
        // Earliest report owns an overlap. A revision cannot replace its clock.
        if (!dates.has(j)) dates.set(j,{day:r.day,a,b:a+9,age:j-r.i,qualified:r.qualified});
      }
    }
    return dates;
  }
  function ruleText(c) {
    const list=c.keys.map(k=>k==='volume'?'量 ≥ '+c.factor+' 倍':
      k==='lppl'?'LPPLS '+c.cycles+' 周期'+(c.band==='next'?'首报次日起 10 日':'原报区间'):names[k]);
    return list.join(' + ')+(c.keys.some(k=>k!=='lppl')&&c.span>1?'（技术条件各在近 '+c.span+' 日出现）':'')+
      ' → '+exits[c.exit];
  }
  function historyCheck(archive,bars,from) {
    if (!archive) return '当前标的缺少可核对的底部档案。';
    if (from<archive.start || bars.at(-1)?.date>archive.end) return '所选日期超出 LPPLS 档案，请对齐共同区间。';
    let prev;
    for (const bar of bars) {
      if (bar.date<from) continue;
      const i=archive.index.get(bar.date);
      if (i==null || (prev!=null ? i!==prev+1 : i>0 && archive.calendar[i-1]>=from))
        return '图表与底部档案交易日不一致，请检查缺失日期。';
      prev=i;
    }
    return '';
  }
  // Price inputs are always a prefix supplied by the timeline. Prior bars can
  // warm up the indicators, but never create trades before the chosen start.
  function prepare(bars,from,config,archive) {
    const active=bars.filter(b=>b.date>=from);
    const needSqueeze=config.keys.includes('squeeze') || config.exit==='fade';
    const study=needSqueeze ? studies.study('squeeze',bars) : {points:[],signals:[]};
    const osc=new Map(study.points.map(p=>[p.day,p]));
    const fades=new Set(study.signals.filter(s=>s.side==='sell'||s.exitIfHeld).map(s=>s.day));
    const size=bars.length-active.length;
    const offset=Math.max(0,size-config.span+1);
    const recent={squeeze:[],volume:[],breakout:[]};
    const features=[];
    for (let i=offset;i<bars.length;i++) {
      const bar=bars[i], d=bar.date, point=osc.get(d);
      const previous=bars.slice(Math.max(0,i-20),i);
      const ready=previous.length===20;
      const volume=ready && positive(bar.volume) && previous.every(b=>positive(b.volume))
        ? bar.volume*20/previous.reduce((sum,b)=>sum+b.volume,0) : null;
      const high=ready && previous.every(b=>positive(b.high)&&b.high>=b.close)
        ? Math.max(...previous.map(b=>b.high)) : null;
      const lows=previous.slice(-10);
      const low=lows.length===10 && lows.every(b=>positive(b.low)&&b.low<=b.close)
        ? Math.min(...lows.map(b=>b.low)) : null;
      const tests={squeeze:point ? (point.released && point.value>0 ? '正向释放' : false) : null,
        volume:volume==null ? null : volume>=config.factor ? volume.toFixed(2)+' 倍' : false,
        breakout:high==null ? null : bar.close>high ? '超过 '+high.toFixed(2) : false};
      const flags={};
      for (const key of Object.keys(recent)) {
        const q=recent[key];
        q.push({date:d,hit:tests[key]});
        if (q.length>config.span) q.shift();
        const hit=q.findLast(v=>v.hit);
        // Three values distinguish a negative test, unavailable inputs and a match.
        flags[key]=hit ? hit.date+' '+hit.hit : q.some(v=>v.hit===null) || q.length<config.span ? null : false;
      }
      if (i>=size) features.push({day:d,flags,high,volume,floor:low,low:low===null ? null : bar.close<low,fade:point ? fades.has(d) : null});
    }
    const masks={};
    if (archive && active.length && !historyCheck(archive,active,from)) {
      for (const mode of ['original','next']) {
        const lookup=bands(archive,config.cycles,active.at(-1).date,mode);
        masks[mode]=active.map(bar=>lookup.get(archive.index.get(bar.date)) || false);
      }
    }
    return {bars:active,features,masks,points:study.points.filter(p=>p.day>=from)};
  }
  function positive(v) {return Number.isFinite(v) && v>0;}
  function measure(book) {
    return {performance:book.performance,maxDD:book.maxDD,closed:book.closed,wins:book.wins,
      fills:book.trades.filter(t=>!t.error).length,errors:book.trades.filter(t=>t.error).length,
      held:book.qty>0,exposure:book.exposure,opportunities:book.diagnostics.matches,
      unknown:book.diagnostics.unknown,entries:book.diagnostics.entries};
  }
  function calculate(paper,prepared,cfg,options) {
    const {bars,features,masks}=prepared;
    const mask=masks[cfg.band], use=cfg.keys.includes('lppl');
    check(!use || !!mask || !bars.length,'缺少共同覆盖期，不能计算 LPPLS 条件。');
    const hits={}, missing={};
    for (const k of cfg.keys) {hits[k]=0;missing[k]=0;}
    let heldDays=0, entries=0, unknown=0, matches=0, missingExit=0;
    const triggers=[];
    let assessment=null;
    function status(k,i) {return k==='lppl' ? mask[i] : features[i].flags[k];}
    function decide(i,age) {
      const f=features[i], day=f.day;
      const record=use && mask[i];
      let pass=true, incomplete=false;
      for (const k of cfg.keys) {
        const flag=k==='lppl' ? record : f.flags[k];
        if (flag) hits[k]++;
        else {
          pass=false;
          if (flag==null) {incomplete=true; missing[k]++;}
        }
      }
      if (incomplete) unknown++;
      if (pass) matches++;
      const duration=cfg.exit.startsWith('hold') ? Number(cfg.exit.slice(4)) : null;
      const sell=cfg.exit==='low10' ? f.low : cfg.exit==='fade' ? f.fade : age>=duration;
      if (i===bars.length-1) {
        const tests=cfg.keys.map(key=>{
          const value=status(key,i);
          const label=key==='volume' ? '成交量 ≥ '+cfg.factor+' 倍' : names[key];
          const detail=value ? key==='lppl' ? value.day+' 首报 · 第 '+value.age+' 日（+'+value.a+' 至 +'+value.b+'）' : value :
            key==='volume' && f.volume!=null ? '当日 '+f.volume.toFixed(2)+' 倍' :
            key==='breakout' && f.high!=null ? '需收盘高于 '+f.high.toFixed(2) : '';
          return {key,label,met:value==null?null:!!value,detail};
        });
        assessment={day,tests,exit:{label:exits[cfg.exit]+(cfg.exit==='low10' && f.floor!=null ? ' '+f.floor.toFixed(2) : ''),
          met:duration && !age ? null : sell,duration},span:cfg.span};
      }
      if (age) {
        heldDays++;
        if (sell==null) missingExit++;
        return sell ? {day,side:'sell',pct:100,note:exits[cfg.exit]} : null;
      }
      if (!pass) return null;
      entries++;
      const facts=cfg.keys.map(k=> k==='lppl' ?
        'LPPLS '+record.day+' 首报，第 '+record.age+' 日在 +'+record.a+'…+'+record.b+' 内' :
        names[k]+' · '+f.flags[k]);
      const newlyMet=i ? cfg.keys.filter(k=>status(k,i-1)===false) : null;
      const unobserved=i ? cfg.keys.filter(k=>status(k,i-1)==null) : cfg.keys;
      triggers.push({day,report:record||null,facts,newlyMet,unobserved});
      return {day,side:'buy',pct:100,note:facts.join(' / ')};
    }
    const ledger=paper.simulate(bars,[],options,{flatOnly:true,decide});
    return {...ledger,assessment,exposure:bars.length ? heldDays/bars.length : null,
      diagnostics:{days:bars.length,hits,missing,unknown,matches,entries,missingExit},triggers};
  }
  function attribution(before,after) {
    // Pair actual buys, not rows on the same calendar day when already invested.
    // A return is non-additive and belongs to one completed round only.
    function rounds(state) {
      return new Map(state.rounds.map(r=>[r.entry,{...r}]));
    }
    const a=rounds(before),b=rounds(after);
    const days=[...new Set([...a.keys(),...b.keys()])].sort();
    return days.map(entry=>({entry,before:a.get(entry)||null,after:b.get(entry)||null}));
  }
  function entryDelta(original,other) {
    const entries=ledger=>new Set(ledger.trades.filter(t=>t.side==='buy' && !t.error).map(t=>t.day));
    const a=entries(original),b=entries(other);
    return {lost:[...a].filter(day=>!b.has(day)),added:[...b].filter(day=>!a.has(day))};
  }
  function comparisons(c,canUse) {
    const rows=[];
    if (c.keys.length>1) {
      for (const k of c.keys) rows.push({id:'without-'+k,label:'去掉'+names[k],rule:{...c,keys:c.keys.filter(t=>t!==k)}});
    }
    if (!c.keys.includes('lppl') && canUse)
      rows.push({id:'with-lppl',label:'加入 LPPLS',rule:{...c,keys:['lppl',...c.keys]}});
    if (c.keys.includes('lppl')) rows.push({id:'shift',label:c.band==='next'?'原报预测区间':'首报次日起 10 日',
      rule:{...c,band:c.band==='next'?'original':'next'}});
    return rows;
  }
  function run(paper,bars,from,options,input,archive,symbol) {
    const rule=settings(input), use=rule.keys.includes('lppl');
    check(!archive || (symbol && archive.symbol===symbol),'底部档案与当前标的不符。');
    check(!use || archive,'当前标的缺少底部档案。');
    // If playback moves past the verified coverage, keep the last comparable
    // valuation. Do not silently turn uncovered days into zero signals.
    const frozen=!!(use && bars.length && bars.at(-1).date>archive.end);
    const prefix=frozen ? bars.filter(b=>b.date<=archive.end) : bars;
    const gap=historyCheck(archive,prefix,from);
    if (use && gap) throw new Error(gap);
    const prepared=prepare(prefix,from,rule,archive);
    const book=calculate(paper,prepared,rule,options);
    const cutoff=book.curve.at(-1)?.date || null;
    const warnings=[];
    const {days,unknown,missingExit}=book.diagnostics;
    if (frozen) warnings.push('档案已截止，成交和净值停在 '+archive.end+'。');
    if (!days) warnings.push('回放还没到组合起日。');
    else if (unknown===days) warnings.push('没有一天备齐全部所需数据，不能评价组合表现。');
    else if (unknown) warnings.push(unknown+' 日条件数据不足或预热中。');
    if (missingExit) warnings.push(missingExit+' 个持仓日缺退出指标，未发出卖单。');
    if (days && unknown<days && !book.diagnostics.entries) warnings.push('没有同时满足全部条件的入场日。');
    let entryReview=null;
    const variants=days ? comparisons(rule,!!prepared.masks.original).map(row=>{
      const alt=calculate(paper,prepared,row.rule,options);
      if (row.id==='without-lppl') entryReview=attribution(alt,book);
      if (row.id==='with-lppl') entryReview=attribution(book,alt);
      return {...row,...measure(alt),entryDelta:entryDelta(book,alt)};
    }) : [];
    // Removing a condition can shift earlier fills and leave the account
    // invested on this date. Compare actual entries, not a logical shortcut.
    const omitted=variants.filter(row=>row.id.startsWith('without-')).map(row=>({
      key:row.id.slice(8),lost:new Set(row.entryDelta.lost)
    }));
    for (const round of book.rounds) {
      round.changedWithout=Object.fromEntries(omitted.map(v=>[v.key,v.lost.has(round.entry)]));
    }
    return {...book,strategy:'combo',start:from,cutoff,frozen,warnings,rule,ruleVersion:version,
      points:prepared.points,variants,entryReview,coverageGap:gap,
      archive:prepared.masks.original ? {symbol,source:archive.source,source_sha256:archive.sha,
        rule:archive.rule,status:'historical_replay',first_visible_at:null} : null};
  }
  return {names,exits,sources,settings,ruleText,version,longSymbols,longBars,tape,bands,historyCheck,prepare,calculate,measure,run};
});
