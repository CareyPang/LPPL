/* Local-only strategy editor. The page passes in LPPL.fetchResult. No order
   requests, no fit calls and no access to the model verdict or later labels. */
(function (root) {
  'use strict';
  const combo = root.ChartCombo;
  const all = Object.keys(combo.names);
  const id = key => document.getElementById('combo-'+key);
  const fmt = value => Number.isFinite(value) ? (value*100).toFixed(2)+'%' : '—';
  function delta(value) {return (value>0 ? '+' : '')+(value*100).toFixed(2)+' 个百分点';}
  function text(tag,value) {
    const el=document.createElement(tag);
    el.textContent=value;
    return el;
  }
  function condition(key,caption,icon) {
    return '<label class="combo-choice"><input type="checkbox" id="combo-'+key+'">'+
      '<svg aria-hidden="true" viewBox="0 0 32 22"><path d="'+icon+'"/></svg>'+
      '<span>'+combo.names[key]+'</span><small>'+caption+'</small></label>';
  }
  function attach({form,desk,menu,from,until,getSymbol,getBars,onTrade,load,loadLong,switchSample,asof,pause,reset,focus}) {
    const box=document.createElement('section'), report=document.createElement('section');
    const menuBar=form.querySelector('.paper-options');
    const sample=text('label','行情样本');
    sample.id='combo-sample-label';
    sample.hidden=true;
    const select=document.createElement('select');
    select.id='combo-sample';
    select.add(new Option('图上日线','chart'));
    select.add(new Option('冻结长历史','long'));
    sample.append(select);
    menuBar.firstElementChild.after(sample);
    const notice=text('p','');
    notice.id='combo-sample-status';notice.setAttribute('role','status');notice.hidden=true;
    menuBar.after(notice);
    const fields=form.querySelector('.paper-fields');
    const costs=document.createElement('details');
    costs.id='combo-costs';
    const line=text('summary','资金与费用');
    fields.before(costs);
    const assumptions=fields.nextElementSibling;
    costs.append(line,fields,assumptions);
    function costText() {
      const f=Object.fromEntries(new FormData(form));
      line.textContent='资金与费用 · '+Number(f.capital).toLocaleString('zh-CN')+' · 佣金 '+f.fee+' / 滑点 '+f.slip+' bp';
    }
    fields.addEventListener('input',costText);
    fields.addEventListener('invalid',()=>{costs.open=true;},true);
    costs.open=true;
    box.id='combo-box'; report.id='combo-report';
    box.hidden=report.hidden=true;
    box.innerHTML=
      '<fieldset><legend>入场条件 <span id="combo-count"></span></legend><div class="combo-choices">'+
      condition('lppl','进入首报的 10 日区间','M1 4 L8 10 L12 8 L19 18 L23 15 L30 7 M14 20 H25')+
      condition('squeeze','挤压结束，动量为正','M1 2 Q12 10 19 10 T31 2 M1 20 Q12 12 19 12 T31 20')+
      condition('volume','与此前 20 日均量比较','M3 20 V14 M9 20 V9 M15 20 V12 M21 20 V6 M27 20 V1')+
      condition('breakout','收盘高过前 20 日最高价','M1 17 L6 14 L12 16 L18 12 L21 14 L30 3 M2 9 H20 M25 3 H30 V8')+
      '</div></fieldset>'+
      '<div class="combo-options">'+
      '<label>条件组合<select id="combo-span"><option value="1">同一天满足</option><option value="3">近 3 日内各出现</option><option value="5">近 5 日内各出现</option><option value="10">近 10 日内各出现</option></select></label>'+
      '<label>放量门槛<select id="combo-factor">'+[1.2,1.5,2,3].map(n=>'<option value="'+n+'">至少 '+n+' 倍</option>').join('')+'</select></label>'+
      '<label>完整振荡周期<select id="combo-cycles"><option value="1.5">≥ 1.5 · 基线</option><option value="2.5">≥ 2.5 · 对照</option></select></label>'+
      '<label>退出条件<select id="combo-exit"></select></label></div>'+
      '<p id="combo-help"></p><p id="combo-source" role="status"></p>';
    form.querySelector('#paper-rule').after(box);
    const retry=text('button','重新读取底部档案'),align=text('button','对齐档案日期');
    for (const el of [align,retry]) {el.type='button';el.hidden=true;form.append(el);}
    retry.id='combo-retry';align.id='combo-align';
    for (const [key,label] of Object.entries(combo.exits)) id('exit').add(new Option(label,key));
    report.innerHTML='<header><b id="combo-title"></b><button id="combo-edit" type="button">编辑组合</button></header>'+
      '<p id="combo-used"></p><p id="combo-counts"></p><p id="combo-verdict" role="status"></p>'+
      '<p id="combo-changes"></p><div class="combo-matrix" id="combo-rows"></div><p id="combo-proof"></p>';
    const review=document.createElement('details');
    review.id='combo-review';
    const reviewTitle=text('summary','');
    const tradesPanel=document.createElement('div');
    tradesPanel.id='combo-trade-list';
    review.append(reviewTitle,tradesPanel,text('p','对齐完整组合加减 LPPLS 前后的买入日。单轮按实际买入成本算，含费用和滑点。账户收益还计入闲置现金。未平仓不计算单轮回报。'));
    report.append(review);
    const fills=document.createElement('div');
    fills.id='combo-fills';fills.hidden=true;
    desk.querySelector('#paper-metrics').before(fills);
    desk.querySelector('#paper-metrics').after(report);
    const submit=form.querySelector('button[type="submit"]');
    let symbol=null,archive=null,kind='',seq=0,cache,editing=false,base=null,choice='full',show,
      clipped='',last='',longMode=false,busy=false,sampleSeq=0,original=null,example=false;
    function status(msg,warning=false) {
      notice.textContent=msg;notice.hidden=!msg;
      notice.dataset.warning=String(warning);
    }
    async function chooseSample(toLong,illustration=false) {
      if (!editing || busy || toLong===longMode) return;
      const s=symbol,ticket=++sampleSeq;
      pause();
      const before=getBars();
      const hold=longMode;
      const active=()=>ticket===sampleSeq && editing && getSymbol()===s;
      busy=true;select.disabled=true;
      status('正在读取日线，原行情会保留到核验通过。');
      refresh();
      try {
        let rows=null;
        if (toLong) {
          original={from:from.value,until:until.value};
          const file=await loadLong(s);
          if (!active()) return;
          const cap=asof && asof<before.at(-1).date ? asof : before.at(-1).date;
          rows=combo.longBars(file?.data,s,cap);
        }
        if (!active()) return;
        longMode=toLong;
        select.value=longMode?'long':'chart';
        if (!switchSample(s,rows)) throw new Error('行情已切换，未替换当前回放。');
        clipped='';
        if (toLong) {
          const min=[rows[0].date,'2017-01-01',archive?.start||''].sort().at(-1);
          from.value=min<=rows.at(-1).date?min:rows[0].date;
          until.value=rows.at(-1).date;
          if (illustration) {
            defaults(combo.settings({keys:all}));
            form.elements.capital.value=1000000;
            costText();
          }
          const vol=rows.some(b=>b.volume>0);
          status('冻结日线 v20261104 · 截至 '+until.value+'。'+(vol ? '与图上日线独立回放。' :
            '本档没有成交量。请取消放量，或切回图上日线。'),!vol);
        } else {
          from.value=original.from;until.value=original.until;
          status('已恢复图上日线和原日期。');
        }
        if (id('lppl').checked) trim();
      } catch (err) {
        if (!active()) return;
        longMode=hold;select.value=hold?'long':'chart';
        status(err.message||'长历史加载失败，请重试。',true);
      } finally {
        if (active()) {busy=false;select.disabled=false;refresh();focus();}
      }
    }
    select.onchange=()=>chooseSample(select.value==='long');

    function defaults(c=combo.settings()) {
      for (const k of all) id(k).checked=c.keys.includes(k);
      for (const k of ['span','factor','cycles','exit']) id(k).value=String(c[k]);
    }
    defaults();
    const keys=()=>all.filter(k=>id(k).checked);
    function read() {
      return combo.settings({keys:keys(),span:Number(id('span').value),factor:Number(id('factor').value),
        cycles:Number(id('cycles').value),exit:id('exit').value});
    }
    function common() {
      const rows=getBars();
      return archive && rows.length && rows.at(-1).date>=archive.start && rows[0].date<=archive.end;
    }
    function overlap() {
      return common() && from.value<=archive.end && until.value>=archive.start;
    }
    function trim() {
      if (!overlap()) return;
      const inDate=from.value,outDate=until.value;
      if (inDate<archive.start) from.value=archive.start;
      if (outDate>archive.end) until.value=archive.end;
      if (inDate!==from.value || outDate!==until.value)
        clipped='已按共同覆盖期调整为 '+from.value+' 至 '+until.value+'。';
    }
    function refresh() {
      if (!editing) return;
      const selected=keys(), use=selected.includes('lppl');
      const available=!!common();
      id('count').textContent='已选 '+selected.length+' / 4';
      id('factor').disabled=!selected.includes('volume');
      id('cycles').disabled=!available;
      id('span').disabled=!selected.some(k=>k!=='lppl');
      id('lppl').disabled=!available;
      const oos=available && (until.value>archive.end || from.value<archive.start);
      align.hidden=!oos || !overlap();
      retry.hidden=kind!=='error';
      const source=id('source');
      const status={loading:'正在读取底部原报，其他条件可先运行。',none:'当前标的没有底部档案，仍可测试三个技术条件。',
        error:'底部档案读取失败或校验不符。可重试，其他条件可用。',ready:'所选行情与底部档案没有共同交易日。'};
      source.textContent=available ?
        combo.sources[archive.source]+' · '+archive.start+' 至 '+archive.end+'。'+clipped+
        (oos ? '当前日期超出档案，比较 LPPLS 前请对齐日期。' : '历史重放，首次公开时间未知。') : status[kind]||'';
      source.dataset.warning=String(!available || !!oos);
      id('help').textContent=selected.length ?
        '勾选项需全部成立。'+(Number(id('span').value)>1&&selected.some(k=>k!=='lppl') ?
          '近几日包含今天，技术条件可先后满足。' : '')+(use?'买入决定当天必须在原报区间内。':'')+
          '成交后按退出条件清仓。' : '先选择至少一个条件。';
      submit.disabled=busy || !selected.length || (use && (!available || !!oos));
    }
    async function loadTape() {
      const ticket=++seq;
      archive=null;kind='loading';refresh();
      try {
        const result=await load(symbol);
        if (ticket!==seq || getSymbol()!==symbol) return;
        if (!result || result.reason==='unpublished') kind='none';
        else if (!result.data || result.reason) kind='error';
        else {archive=combo.tape(result.data,symbol);kind='ready';}
      } catch {if (ticket!==seq) return; kind='error';}
      if (example && editing && archive && !busy && !longMode) {
        example=false;chooseSample(true,true);
      }
      refresh();
    }
    box.onchange=e=>{
      if (e.target===id('lppl') && id('lppl').checked) trim();
      refresh();
    };
    for (const field of [from,until]) field.addEventListener('input',()=>{clipped='';refresh();});
    retry.onclick=loadTape;
    align.onclick=()=>{trim();refresh();};
    function enter() {
      const was=editing;
      editing=menu.value==='combo';
      box.hidden=!editing;
      sample.hidden=!editing || !loadLong || !combo.longSymbols.includes(getSymbol());
      if (editing!==was) {costText();costs.open=!editing;}
      if (!editing && busy) {
        sampleSeq++;busy=false;select.disabled=false;
        select.value=longMode?'long':'chart';status('');
      }
      if (!editing) example=false;
      submit.disabled=false;
      retry.hidden=align.hidden=true;
      if (!editing) return;
      if (symbol!==getSymbol()) {
        symbol=getSymbol();clipped='';defaults();
        example=!sample.hidden && root.location.hash==='#combo-example';
        loadTape();
      } else refresh();
    }
    function clear() {
      sampleSeq++;busy=longMode=example=false;
      select.disabled=false;select.value='chart';sample.hidden=true;status('');original=null;
      costs.open=true;
      seq++; symbol=archive=base=show=cache=null; kind=clipped=last=''; choice='full';
      editing=false;box.hidden=report.hidden=retry.hidden=align.hidden=true;
      id('rows').replaceChildren();fills.replaceChildren();fills.hidden=true;
      submit.disabled=false;
    }
    function create(paper,cfg,start,end,present) {
      if (busy) throw new Error('正在核对新样本，请稍候。');
      const rule=read(), s=symbol, source=archive;
      const prefix=getBars().filter(b=>b.date<=end);
      if (rule.keys.includes('lppl')) {
        const error=combo.historyCheck(source,prefix,start);
        if (error || end>source.end) throw new Error(error||'请核对底部档案的截止日。');
      }
      base=rule;choice='full';show=present;review.open=false;
      cache={};last='';
      return {update(bars) {
        const day=bars.at(-1)?.date || '';
        if (day!==last || !cache.full) {
          // A new prefix invalidates every previous comparison, including on rewind.
          cache={full:combo.run(paper,bars,start,cfg,rule,source,s)};
          last=day;
        }
        const full=cache.full;
        const alt=full.variants.find(v=>v.id===choice);
        if (!alt) choice='full';
        if (!cache[choice]) {
          // Removing LPPLS must not give the control extra trading days.
          const sameCut=full.frozen ? bars.filter(b=>b.date<=source.end) : bars;
          cache[choice]=combo.run(paper,sameCut,start,cfg,alt.rule,source,s);
          if (full.frozen) {
            cache[choice].frozen=true;
            cache[choice].warnings.push('对照净值停在共同截止日 '+source.end+'。');
          }
        }
        const view=cache[choice];
        return {book:{...view,comparison:{selected:choice,base:full.rule,full:combo.measure(full),variants:full.variants,entryReview:full.entryReview}}};
      }};
    }
    function verdict(bench,stats) {
      const includes=bench.base.keys.includes('lppl');
      const alt=bench.variants.find(v=>v.id===(includes?'without-lppl':'with-lppl'));
      if (!alt) return includes ? '仅选择了底部区间，可与首报次日起 10 日及一直持有比较。' :
        '本段没有可对齐的底部档案，未计算加入 LPPLS 的差值。';
      const [a,b]=includes?[stats,alt]:[alt,stats];
      if (!a.fills || !b.fills) return '加入前成交 '+b.fills+' 笔，加入后 '+a.fills+' 笔。至少一组没有成交，无法判断改善。';
      const diff=a.performance-b.performance, dd=a.maxDD-b.maxDD;
      const same=!alt.entryDelta.added.length && !alt.entryDelta.lost.length;
      return (same ? '加入 LPPLS 前后，买入日相同。' : '加入 LPPLS 后，')+
        '收益变化 '+delta(diff)+'，最大回撤变化 '+delta(dd)+'。'+
        '持仓时间 '+fmt(b.exposure)+' → '+fmt(a.exposure)+'。只比较这段历史。';
    }
    function okToCompare(row,full) {return row.id!=='full' && row.fills && full.fills;}
    function paint(b) {
      editing=false;report.hidden=b.strategy!=='combo';
      fills.hidden=report.hidden;
      fills.replaceChildren();
      if (report.hidden) return;
      const trades=b.trades.filter(t=>!t.error);
      const lastTwo=trades.slice(-2);
      for (const t of lastTwo) {
        const buy=t.side==='buy', el=document.createElement('button');
        el.type='button';el.dataset.side=t.side;
        el.title='在主图查看 '+t.day+' 的模拟成交';
        el.append(text('b',buy?'B 买入':'S 卖出'),text('span',t.day),
          text('strong',t.price.toLocaleString('zh-CN',{maximumFractionDigits:2,minimumFractionDigits:2})));
        el.onclick=()=>onTrade(t);
        fills.append(el);
      }
      const status=b.frozen ? '底部档案已截止，成交和净值停在 '+b.cutoff+'。' :
        b.pending ? '待下一根开盘'+(b.pending.side==='buy'?'买入':'卖出')+'，尚未成交。' :
        !trades.length ? b.trades.at(-1)?.error||b.warnings[0]||'没有成交。' :
        b.qty ? '仍持有 '+b.qty+' 单位，计入浮动盈亏。' : '';
      const explain=[status,trades.length>2?'最近两笔，共 '+trades.length+' 笔。':'',
        b.closed>0 && b.closed<5?'仅平仓 '+b.closed+' 轮，样本很少。':''].filter(Boolean).join(' ');
      if (explain) fills.append(text('p',explain));
      const d=b.diagnostics, bench=b.comparison;
      const current=bench.variants.find(v=>v.id===bench.selected);
      const pairs=bench.entryReview||[];
      review.hidden=!pairs.length;
      const common=pairs.filter(t=>t.before&&t.after).length;
      const removed=pairs.filter(t=>!t.after).length;
      reviewTitle.textContent='比较买入日 · 相同 '+common+' 次，减少 '+removed+' 次，新增 '+(pairs.length-common-removed)+' 次';
      tradesPanel.replaceChildren();
      const showLeg=trade=>{
        const leg=text('span',!trade ? '未买入' : trade.exit ? fmt(trade.performance) : '未平仓');
        if (trade?.exit) leg.append(text('small',trade.exit+' 卖'));
        return leg;
      };
      if (pairs.length) {
        const head=document.createElement('div');
        for (const label of ['买入日','不加 LPPLS','加入 LPPLS']) head.append(text('b',label));
        tradesPanel.append(head);
      }
      for (const pair of [...pairs].reverse()) {
        const row=document.createElement('div');
        row.append(text('b',pair.entry),showLeg(pair.before),showLeg(pair.after));
        tradesPanel.append(row);
      }
      id('title').textContent=(current ? current.label+' · ' : '当前组合 · ')+
        (b.cutoff ? (b.curve[0].date+' 至 '+b.cutoff) : '尚未进入回测期');
      id('used').textContent=combo.ruleText(b.rule);
      id('counts').textContent=b.rule.keys.map(k=>combo.names[k]+' '+d.hits[k]+' 日'+
        (d.missing[k]?'（缺 '+d.missing[k]+' 日）':'')).join(' · ')+
        ' · 共同满足 '+d.matches+' / '+d.days+' 日，空仓入场决定 '+d.entries+' 次。';
      const changes=id('changes');
      const change=current?.entryDelta;
      changes.hidden=!change;
      if (change) {
        const describe=(label,x)=>label+' '+x.length+' 次'+(x.length?'（'+x.slice(0,2).join('、')+
          (x.length>2?' 等':'')+'）':'');
        changes.textContent='相对完整组合的买入日，'+describe('新增',change.added)+'，'+describe('消失',change.lost)+'。';
      }
      const list=id('rows');
      list.replaceChildren();
      for (const row of [{...bench.full,id:'full',label:'完整组合'},...bench.variants]) {
        const el=document.createElement('button');
        el.type='button';el.dataset.compare=row.id;
        el.setAttribute('aria-pressed',String(row.id===bench.selected));
        const heading=text('b',row.label);
        if (okToCompare(row,bench.full)) {
          const diff=(row.performance-bench.full.performance)*100;
          heading.append(text('small','收益差 '+(diff>0?'+':'')+diff.toFixed(2)+' 个百分点'));
        }
        el.append(heading);
        const ok=row.fills>0;
        for (const [label,v] of [['收益',ok?fmt(row.performance):'—'],['最大回撤',ok?fmt(row.maxDD):'—'],
          ['成交',ok?row.fills+' 笔':row.errors?'未成交':row.unknown===d.days?'缺数据':'无成交'],['持仓时间',ok?fmt(row.exposure):'—']]) {
          const cell=text('span',v);cell.prepend(text('small',label));el.append(cell);
        }
        el.onclick=()=>{
          pause();choice=row.id;show();
          list.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
        };
        list.append(el);
      }
      list.hidden=!d.days;
      id('verdict').textContent=d.days ? (d.unknown===d.days ? '条件缺数据，无法比较。' :
        current ? (current.fills && bench.full.fills ? '所选行与完整组合相比，收益变化 '+delta(current.performance-bench.full.performance)+
          '，最大回撤变化 '+delta(current.maxDD-bench.full.maxDD)+'。' : '至少一组没有成交，不计算差值。') :
          (!d.matches ? '本组合没有共同入场日。' : '')+verdict(bench,bench.full)) : '';
      id('proof').textContent=(b.archive ?
        combo.sources[b.archive.source]+' · 历史重放，首次公开时间未知。' : '')+
        '点表格切换主图和流水。收益差为该行减完整组合，退出规则与成本相同。'+
        (bench.base.keys.includes('lppl')?'次日起 10 日对照只改变原报生效时间。':'');
    }
    id('edit').onclick=()=>{
      pause();
      const previous=base;
      reset();
      menu.value='combo';
      defaults(previous);clipped='';enter();focus();
    };
    return {enter,clear,create,paint,isLong:()=>longMode};
  }
  root.ChartComboEditor={attach};
})(window);
