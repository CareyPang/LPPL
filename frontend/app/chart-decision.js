/* Two views of a single close. No prices, positions or opinions go over the
   network. This module consumes the backtest's own point-in-time predicates. */
(function(root){
  'use strict';
  const money=n=>n.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const rate=n=>Number.isFinite(n)?(n*100).toFixed(2)+'%':'—';
  const gap=n=>Number.isFinite(n)?(n*100).toFixed(2)+' 个百分点':'—';
  const valid=n=>Number.isFinite(n)&&n>0;

  function decide(book,held,asof,{stale=false,days=null}={}) {
    const a=book.assessment;
    const unavailable=reason=>({key:'unknown',title:'暂不判断',reason});
    if (book.frozen) return unavailable('底部档案只到 '+(book.cutoff||'上一交易日')+'，本日没有可比结果。');
    if (!a || a.day!==asof || !a.tests.length) return unavailable('没有与所选收盘日匹配的判断，请检查回测起日和所选日期。');
    if (stale) return unavailable('行情已标记过期。可以核对历史交易，更新行情后再判断。');
    const unknown=a.tests.filter(t=>t.met===null), waiting=a.tests.filter(t=>t.met===false);
    const matched=a.tests.every(t=>t.met===true);
    const external=a.external?'文件只提供信号，生成时点未知。':'';
    const {label,duration}=a.exit;
    const timed=Number.isInteger(duration)&&duration>0;
    const sale=timed?(Number.isInteger(days)&&days>0?days>=duration:null):a.exit.met;
    const threshold=timed?'从买入日算起，持有满 '+duration+' 个交易日':label;
    if (held) {
      if (sale==null) return unavailable(timed?'请填已持有的交易日数。买入当天算第 1 日。':
        '退出条件缺数据，不能据此判断继续持有。需核对「'+threshold+'」。');
      if (sale) return {key:'sell',title:'模拟卖出条件已触发',
        reason:external+threshold+'。按规则在下一交易日开盘模拟卖出。'+(matched?'已有仓位时，先按退出规则处理。':'')};
      return {key:'hold',title:a.external?'文件未提示卖出':'模拟规则继续持有',
        reason:external+(timed?'已持有 '+days+' 日，还差 '+(duration-days)+' 个交易日达到退出条件。':
        '还没有触发「'+threshold+'」。触发后按下一交易日开盘模拟卖出。')+(matched?'已持有时不重复买入。':'')};
    }
    if (unknown.length) return unavailable('还缺 '+unknown.map(t=>t.label).join('、')+' 的有效数据。');
    if (waiting.length) return {key:'wait',title:a.external?'文件未提示买入':'模拟买入条件未齐',
      reason:external+'还差 '+waiting.map(t=>t.label).join('、')+'。'+(sale===true?'当前已触发退出条件。':'')};
    if (sale===true && !timed) return {key:'mixed',title:'买卖条件同时出现',
      reason:'按原规则，空仓会模拟买入，持有会卖出。动量或价格同时转弱，先核对冲突。'};
    return {key:'buy',title:'模拟买入条件已触发',reason:external+'下一交易日开盘模拟买入，尚未成交。退出条件为「'+threshold+'」。'};
  }

  function cnStock(symbol) {
    return /^(?:sh(?:60[0135]|68[89])|sz(?:00[0123]|30[01]))\d{3}$/.test(symbol);
  }
  // Conservative, equal-sized sell and buyback on ordinary cash holdings.
  // Integer ticks for orders. Commission, extra sell fee and slippage in cents.
  function rotation(input,cfg,symbol) {
    if (!cnStock(symbol)) return {error:'仅支持已识别的沪深 A 股。'};
    const {available,qty,sell,buy}=input;
    if (!Number.isSafeInteger(available)||available<1) return {error:'没有可卖旧仓，先不做 T。'};
    if (!Number.isSafeInteger(qty)||qty<1||qty>available) return {error:'试算数量不能超过可卖旧仓。'};
    const star=/^sh68/.test(symbol);
    if (star ? qty<200||qty>100000 : qty%100||qty>1000000)
      return {error:star?'科创板按限价申报试算，每次 200 至 100,000 股。':'本工具按 100 股的整数倍试算，最多 100 万股。'};
    const price=p=>valid(p)&&p<=1e6&&Math.abs(p*100-Math.round(p*100))<1e-6;
    if (!price(sell) || (buy!=null&&!price(buy))) return {error:'请填入精确到分的未复权正价格。'};
    if (!['fee','minimum','slip','tax'].every(k=>Number.isFinite(cfg[k])&&cfg[k]>=0&&cfg[k]<=(k==='minimum'?1e5:500)))
      return {error:'请核对费用假设。'};
    const cost=(tick,isSale)=>{
      const value=tick*qty;
      const gross=Math.round(value*(1+(isSale?-1:1)*cfg.slip/10000));
      const fees=Math.round(Math.max(cfg.minimum*100,gross*cfg.fee/10000))+(isSale?Math.round(gross*cfg.tax/10000):0);
      return isSale ? gross-fees : gross+fees;
    };
    const top=Math.round(sell*100), received=cost(top,true);
    let lo=0,hi=top+1;
    while (hi-lo>1) {
      const mid=Math.floor((hi+lo)/2);
      if (cost(mid,false)<=received) lo=mid; else hi=mid;
    }
    if (!lo) return {error:'卖出净额不足以回补相同股数，先不做 T。'};
    const saving=buy==null?null:(received-cost(Math.round(buy*100),false))/100;
    return {limit:lo/100,saving,perShare:saving==null?null:saving/qty,net:received/100};
  }

  function attach({desk,context,getSymbol,metadata,seek}) {
    const card=document.createElement('section');
    card.id='paper-guidance';card.hidden=true;
    card.dataset.aiExclude='';
    card.setAttribute('aria-label','按持仓看回测结果');
    card.innerHTML='<div class="plan-top"><span id="plan-asof"></span>'+
      '<div role="group" aria-label="选择假设持仓"><button type="button" id="plan-flat" aria-pressed="true">空仓</button>'+
      '<button type="button" id="plan-held" aria-pressed="false">已持有</button></div></div>'+
      '<div id="plan-summary" role="status"><strong></strong><p></p></div>'+
      '<label id="plan-age" hidden>已持有交易日数<input id="plan-days" type="number" inputmode="numeric" min="1" max="100000" step="1" autocomplete="off" placeholder="买入当天算 1 日"></label>'+
      '<ul id="plan-conditions"></ul><p id="plan-evidence"></p>'+
      '<details id="plan-rotate" hidden><summary>做 T 试算 · 卖出旧仓再买回</summary>'+
      '<p>用实际可卖旧仓和未复权报价。只在本页计算，不改变模拟流水。</p>'+
      '<div class="plan-fields"></div><p id="plan-cost"></p>'+
      '<output id="plan-limit"></output><p>假定两笔都能按输入报价加减滑点成交。日线无法验证盘中先后，卖出后也可能一直涨，无法按计划买回。</p></details>';
    desk.querySelector('#paper-current').after(card);
    const get=id=>card.querySelector('#plan-'+id);
    const journal=document.createElement('details');
    journal.id='paper-rounds';journal.hidden=true;
    journal.innerHTML='<summary></summary><p></p><div></div><p class="plan-key"></p>';
    desk.querySelector('#paper-log').parentNode.before(journal);
    let snapshot=null,held=false,rendered=null;
    const fields={};
    for (const [key,title,isPrice] of [['available','可卖旧仓 · 股'],['qty','试算数量 · 股'],['sell','假设卖价 · 元',true],['buy','回补报价 · 元（可选）',true]]) {
      const input=document.createElement('input'),label=document.createElement('label');
      input.type='number';input.autocomplete='off';input.min=input.step=isPrice?'0.01':'1';
      input.inputMode=isPrice?'decimal':'numeric';
      input.id='plan-'+key;
      label.append(title,input);fields[key]=input;input.oninput=updateRotation;
      card.querySelector('.plan-fields').append(label);
    }
    function clearPrivate() {
      for (const field of [...Object.values(fields),get('days')]) field.value='';
      get('rotate').open=false;
      get('limit').textContent='';
    }
    function reset() {
      held=false;snapshot=rendered=null;
      clearPrivate();card.hidden=journal.hidden=true;journal.open=false;
      journal.querySelector('div').replaceChildren();
      get('conditions').replaceChildren();get('asof').textContent='';
      card.querySelector('strong').textContent='';card.querySelector('#plan-summary p').textContent='';
      get('evidence').textContent='';get('cost').textContent='';
    }
    function updateRotation() {
      if (!snapshot || get('rotate').hidden) return;
      const values=Object.fromEntries(Object.entries(fields).map(([k,f])=>[k,f.value===''?null:Number(f.value)]));
      const out=get('limit');
      if (!values.available && values.available!==0) {out.textContent='先填可卖旧仓、数量和卖价。';return;}
      const r=rotation(values,snapshot.cfg,snapshot.symbol);
      out.textContent=r.error || '回补不亏的最高报价为 '+money(r.limit)+' 元。'+(r.saving==null?' 填回补报价查看净差额。':
        '同量买回后'+(r.saving>0?'净省 ':r.saving<0?'净亏 ':'收支相抵 ')+money(Math.abs(r.saving))+' 元，每股净差 '+r.perShare.toFixed(4)+' 元。');
    }
    function setView(value) {
      if (!snapshot) return;
      held=value;
      const {b,day,stale,symbol,cfg,source}=snapshot;
      get('flat').setAttribute('aria-pressed',String(!held));
      get('held').setAttribute('aria-pressed',String(held));
      const showAge=!!(held&&b.assessment?.exit.duration&&!stale&&!b.frozen);
      get('age').hidden=!showAge;
      const input=get('days');
      const days=showAge&&input.value && input.validity.valid ? Number(input.value) : null;
      const action=decide(b,held,day,{stale,days});
      card.dataset.action=action.key;
      get('asof').textContent=symbol+' · '+day+' 收盘 · '+source;
      card.querySelector('strong').textContent=action.title;
      card.querySelector('#plan-summary p').textContent=action.reason;
      get('conditions').replaceChildren();
      const a=b.assessment;
      if (a && a.day===day && !b.frozen && !stale) {
        const tests=held?[{...a.exit,met:showAge?(days?days>=a.exit.duration:null):a.exit.met}]:a.tests;
        for (const test of tests) {
          const li=document.createElement('li');
          li.dataset.met=String(test.met);
          const status=test.met===null?(showAge?'待填天数':'缺数据'):test.met?'已触发':'未触发';
          li.textContent=status+' · '+test.label+(test.detail?' · '+test.detail:'');
          get('conditions').append(li);
        }
      }
      const facts=['按假设仓位解读，模拟账户'+(b.qty?'持有 '+b.qty+' 单位':'空仓')];
      if (a?.span>1 && !held) facts.push('技术条件各看最近 '+a.span+' 日');
      if (context.assetType==='index') facts.push('指数按点位模拟，不能直接买卖');
      if (a?.tests.some(t=>t.key==='lppl')) facts.push('区间为历史重算，首次公开时间未知');
      if (b.closed<5 && b.strategy!=='combo') facts.push('仅平仓 '+b.closed+' 轮，样本很少');
      get('evidence').textContent=facts.join('。')+'。';
      get('rotate').hidden=!held||!cnStock(symbol)||context.assetType!=='stock';
      if (!get('rotate').hidden) {
        get('cost').textContent='沿用本次假设，单边佣金 '+cfg.fee+' bp（最低 '+cfg.minimum+' 元），滑点 '+cfg.slip+' bp，卖出附加 '+cfg.tax+' bp。'+
          (cfg.tax===0?'卖出附加为零，请核对费率。':'')+'其他费用未单列。';
        updateRotation();
      }
    }
    for (const [key,value] of [['held',true],['flat',false]]) get(key).onclick=()=>setView(value);
    get('days').oninput=()=>setView(true);
    function drawJournal() {
      if (!snapshot||!journal.open||rendered===snapshot.b) return;
      const b=snapshot.b, triggers=new Map((b.triggers||[]).map(t=>[t.day,t]));
      const list=journal.querySelector('div');
      rendered=b;
      const nodes=[];
      const name=k=>root.ChartCombo.names[k];
      for (const r of b.rounds.slice().reverse()) {
        const row=document.createElement('article'), heading=document.createElement('button');
        const info=document.createElement('p');
        heading.type='button';
        heading.textContent=r.entry+' → '+(r.exit||'未平仓')+'　'+(r.exit?rate(r.performance):'持有中');
        heading.onclick=()=>seek(r.decision);
        heading.title='回到 '+r.decision+' 的决策收盘日';
        row.append(heading,info);
        info.textContent='持有 '+r.days+' 日 · 最大浮盈 '+rate(r.mfe)+(r.peakDay?'（'+r.peakDay+'，第 '+r.toPeak+' 日）':'')+
          ' · 最大浮亏 '+rate(r.mae)+' · 峰值与净收益差 '+gap(r.giveback);
        const t=triggers.get(r.decision);
        if (t) {
          const p=document.createElement('p');
          const facts=[t.day+' 收盘决定'];
          if (t.report) facts.push('采用 '+t.report.day+' 首报，第 '+t.report.age+' 日落入 +'+t.report.a+' 至 +'+t.report.b+' 日');
          if (t.newlyMet?.length) facts.push('当日新满足 '+t.newlyMet.map(name).join('、'));
          if (t.unobserved.length) facts.push('未能对比前日 '+t.unobserved.map(name).join('、'));
          if (!t.unobserved.length&&!t.newlyMet?.length) facts.push('各条件前日也已满足');
          for (const [key,changed] of Object.entries(r.changedWithout||{}))
            facts.push('去掉'+name(key)+(changed?'，当日不再买入':'，买入日不变'));
          p.textContent=facts.join('。')+'。'; row.append(p);
        }
        nodes.push(row);
      }
      list.replaceChildren(...nodes);
    }
    journal.ontoggle=drawJournal;
    function paint(b,day,cfg,history,long) {
      if (!b.strategy) {reset();return;}
      const symbol=getSymbol(), meta=metadata?.()||{};
      if (snapshot && (symbol!==snapshot.symbol || day!==snapshot.day)) clearPrivate();
      const stale=!history&&!long&&!context.asof&&!!meta.stale;
      const source=long?'冻结样本':stale?'过期行情':history||context.asof?'历史回放':'日线回测';
      snapshot={b,day,cfg,symbol,source,stale};
      card.hidden=false;
      setView(held);
      journal.hidden=!b.rounds.length;
      journal.querySelector('summary').textContent='逐轮复盘 · '+b.closed+' 轮已平仓'+(b.qty?'，1 轮持有中':'');
      journal.querySelector('p').textContent='持仓时间占比 '+rate(b.exposure)+'。点击日期回到当时做决定的收盘日。';
      journal.querySelector('.plan-key').textContent='从空仓到清仓计一轮。浮盈浮亏按买入成交价与持有期间最高、最低价计算，清仓日只看开盘。峰值与净收益差包含费用。多次加仓或缺高低价时省略极值。去掉条件会改变整条持仓路径。';
      if (!journal.open) {rendered=null;journal.querySelector('div').replaceChildren();}
      drawJournal();
    }
    return {paint,reset};
  }
  const api={decide,rotation,cnStock,attach};
  if (typeof module==='object' && module.exports) module.exports=api;
  else root.ChartDecision=api;
})(typeof window!=='undefined'?window:globalThis);
