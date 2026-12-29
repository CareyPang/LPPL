/* Browser-only long/cash simulation. One decision per close, next observed
   opening print for execution. No order endpoint, no quote/fit requests. */
(function (root) {
  'use strict';
  const valid = n => Number.isFinite(n) && n > 0;
  function settings(input) {
    const limits = {capital:[1,1e12], fee:[0,500], slip:[0,500], tax:[0,500], minimum:[0,1e5], lot:[1,10000]};
    const values = {};
    for (const [k,[lo,hi]] of Object.entries(limits)) {
      const v = Number(input[k]);
      if (input[k] == null || String(input[k]).trim() === '' || !Number.isFinite(v) ||
          v < lo || v > hi || (k === 'lot' && !Number.isInteger(v))) throw new Error('检查初始资金、费用和交易单位。');
      values[k] = v;
    }
    if (input.guard===true) values.guard=true;
    return values;
  }
  function fill(state, order, bar, cfg, previous) {
    const buy = order.side === 'buy';
    if (!buy && order.side !== 'sell' || ![25,50,100].includes(order.pct)) throw new Error('委托无效');
    const base = {decision:order.day, day:bar.date, side:order.side, pct:order.pct, note:order.note || '', qty:0};
    if (!valid(bar.open)) return {...base, error:'缺开盘价，已取消'};
    // Optional conservative equity execution. This is a daily proxy, not
    // a claim that a specific exchange price limit or queue was observed.
    if (cfg.guard) {
      if (!valid(bar.volume)) return {...base,error:bar.volume===0?'无成交，已取消':'缺少成交量，已取消'};
      if (!valid(bar.high) || !valid(bar.low) || bar.high<bar.open || bar.low>bar.open)
        return {...base,error:'无法核对日内价格，已取消'};
      if (bar.high===bar.low && (buy ? bar.open>previous : bar.open<previous))
        return {...base,error:buy?'全天同价上涨，保守取消买入':'全天同价下跌，保守取消卖出'};
    }
    const price = bar.open * (1 + (buy ? cfg.slip : -cfg.slip) / 10000);
    const budget = state.cash * order.pct / 100;
    const units = buy ? Math.min(budget / (1 + cfg.fee / 10000), budget - cfg.minimum) / price :
      state.qty * order.pct / 100;
    const qty = Math.floor(units / cfg.lot + 1e-10) * cfg.lot;
    if (qty < cfg.lot) return {...base, error:buy ? '资金不足一手' : '可卖数量不足一手'};
    const gross = qty * price;
    const fee = Math.max(cfg.minimum, gross * cfg.fee / 10000) + (buy ? 0 : gross * cfg.tax / 10000);
    if (buy && gross + fee > budget + 1e-7 || !buy && state.cash + gross < fee)
      return {...base,error:'资金不足以支付费用'};
    const basis = state.qty ? state.cost / state.qty * qty : 0;
    const pnl = buy ? null : gross - fee - basis;
    state.cash = Math.max(0, state.cash + (buy ? -gross : gross) - fee);
    state.cost += buy ? gross + fee : -basis;
    state.qty += buy ? qty : -qty;
    if (!state.qty) state.cost = 0;
    state.fees += fee;
    const slip = Math.abs(price - bar.open) * qty;
    state.slippage += slip;
    if (!buy) {
      state.realized += pnl;
      state.cycle += pnl;
      if (!state.qty) {
        state.closed++;
        if (state.cycle > 1e-8) state.wins++;
        state.cycle = 0;
      }
    }
    return {...base, qty, price, fee, slip, pnl, cash:state.cash, position:state.qty};
  }
  // One round goes from zero inventory back to zero. Ignore the intraday
  // extremes *after* a final sale at the open, even in a full-history run.
  function campaigns(bars,trades) {
    const fills = new Map(trades.filter(t=>!t.error && t.qty>0).map(t=>[t.day,t]));
    const out = [];
    let r = null;
    function mark(high,low,day) {
      if (!valid(high) || !valid(low) || low>high) { r.completeRange=false; return; }
      const up = high/r.price-1, down = low/r.price-1;
      if (r.mfe==null || up>r.mfe) {r.mfe=up;r.peakDay=day;r.toPeak=r.days+1;}
      if (r.mae==null || down<r.mae) r.mae=down;
    }
    for (const b of bars) {
      const t = fills.get(b.date);
      if (t?.side==='buy') {
        if (!r) {
          r={decision:t.decision,entry:t.day,price:t.price,quantity:0,basis:0,realized:0,
            exit:null,performance:null,days:0,mfe:null,mae:null,peakDay:null,toPeak:null,
            giveback:null,completeRange:true,buys:0,sells:0};
          out.push(r);
        }
        r.buys++;
        r.quantity+=t.qty;
        r.basis+=t.qty*t.price+t.fee;
      } else if (r && t?.side==='sell') {
        r.realized+=t.pnl;
        r.sells++;
        if (!t.position) {
          mark(b.open,b.open,b.date);
          r.exit=b.date;
          r.performance=r.realized/r.basis;
          r=null;
        }
      }
      if (!r) continue;
      if (b.high<Math.max(b.open,b.close) || b.low>Math.min(b.open,b.close)) r.completeRange=false;
      mark(b.high,b.low,b.date);
      r.days++;
    }
    for (const cycle of out) {
      // A single entry anchor is not representative after adding to a position.
      if (!cycle.completeRange || cycle.buys!==1) {
        cycle.mfe=cycle.mae=cycle.toPeak=cycle.peakDay=null;
      } else if (cycle.exit && cycle.mfe!=null) {
        cycle.giveback=cycle.mfe-cycle.performance;
      }
    }
    return out;
  }
  // bars is always a known prefix. An unfilled final decision stays pending.
  function simulate(bars, decisions, options, {flatOnly=false,decide=null} = {}) {
    const cfg = settings(options);
    function account() {
      return {cash:cfg.capital,qty:0,cost:0,realized:0,cycle:0,closed:0,wins:0,fees:0,slippage:0};
    }
    const book = account(), passive = account(), curve = [], trades = [];
    let peak = cfg.capital, maxDD = 0, passivePeak = peak, passiveDD = 0, pending = null, passiveError = '';
    let holdingDays = 0;
    const map = new Map(decisions.map(d => [d.day,d]));
    if (map.size !== decisions.length) throw new Error('每个收盘日只允许一笔委托。');
    for (let i=0;i<bars.length;i++) {
      const bar = bars[i];
      if (!valid(bar.close) || !bar.date || i && bars[i-1].date >= bar.date) throw new Error('行情日期或收盘价无效。');
      if (i === 1) {
        const result = fill(passive,{day:bars[0].date,side:'buy',pct:100},bar,cfg,bars[i-1].close);
        passiveError = result.error || '';
      }
      if (pending) trades.push(fill(book,pending,bar,cfg,bars[i-1].close));
      // A rule sees the inventory after this open and only this close's observation.
      holdingDays = book.qty ? holdingDays+1 : 0;
      pending = (decide ? decide(i,holdingDays) : map.get(bar.date)) || null;
      if (pending && pending.day !== bar.date) throw new Error('信号日与当前交易日不符。');
      // A new release can coincide with a loss of momentum. Check the actual inventory.
      if (flatOnly && book.qty && pending?.exitIfHeld)
        pending = {...pending,side:'sell',note:'持仓中动量转弱'};
      if (flatOnly && pending && (pending.side === 'buy' ? book.qty > 0 : book.qty === 0)) pending = null;
      const total = book.cash + book.qty * bar.close;
      const hold = i && !passiveError ? passive.cash + passive.qty * bar.close : null;
      peak = Math.max(peak,total);
      maxDD = Math.max(maxDD,1-total/peak);
      if (hold !== null) {
        passivePeak = Math.max(passivePeak,hold);
        passiveDD = Math.max(passiveDD,1-hold/passivePeak);
      }
      curve.push({date:bar.date,total,hold,drawdown:1-total/peak});
    }
    const end = curve.at(-1);
    const rounds = campaigns(bars,trades);
    const exposure = bars.length ? rounds.reduce((n,r)=>n+r.days,0)/bars.length : null;
    return {...book,curve,trades,pending,maxDD,passiveDD,passiveError,rounds,exposure,holdingDays,
      total:end?.total ?? cfg.capital, performance:end ? end.total/cfg.capital-1 : 0,
      hold:end?.hold != null ? end.hold/cfg.capital-1 : null};
  }
  function session(cfg) {
    const options = settings(cfg);
    let from = null, day = null, orders = [], prefix = [], book;
    function update(data) {
      const last = data.at(-1)?.date;
      if (!last) throw new Error('没有可用行情。');
      if (!from || last < from) from = last;
      const rewind = !!day && day > last;
      if (rewind) orders = orders.filter(order => order.day < last);
      day = last;
      prefix = data.filter(bar => bar.date >= from);
      book = simulate(prefix,orders,options);
      return {book,rewind};
    }
    function order(side,pct,note) {
      if (!book || book.pending || side === 'sell' && !book.qty || !['buy','sell'].includes(side) ||
          ![25,50,100].includes(pct)) throw new Error('请核对持仓或先撤单。');
      orders.push({day,side,pct,note});
      return update(prefix).book;
    }
    function cancel() {
      if (book?.pending) orders.pop();
      return update(prefix).book;
    }
    return {update,order,cancel};
  }
  const money = v => v == null ? '—' : v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const percent = v => v == null ? '—' : (100*v).toFixed(2)+'%';
  function sparkline(node,curve) {
    node.replaceChildren();
    if (curve.length < 2) return;
    const svg = name => document.createElementNS('http://www.w3.org/2000/svg',name);
    const chart = svg('svg');
    chart.setAttribute('viewBox','0 0 660 90');
    chart.setAttribute('preserveAspectRatio','none');
    chart.setAttribute('aria-hidden','true');
    const values = curve.flatMap(p => [p.total,p.hold]).filter(Number.isFinite);
    const lo = Math.min(...values), span = Math.max(...values)-lo;
    for (const key of ['base','hold','total']) {
      if (key === 'hold' && curve.at(-1).hold === null) continue;
      const points = curve.map((r,i) => {
        const v = key === 'base' || !i ? curve[0].total : r[key];
        return (4+652*i/(curve.length-1)).toFixed(2)+','+(span ? 84-78*(v-lo)/span : 45).toFixed(2);
      }).join(' ');
      const line = svg('polyline');
      line.setAttribute('points',points);
      line.setAttribute('fill','none');
      line.setAttribute('stroke',({total:'#075ca8',hold:'#976009',base:'#b9c7da'})[key]);
      line.setAttribute('stroke-width',key === 'base' ? '1' : '2');
      if (key === 'hold') line.setAttribute('stroke-dasharray','5 4');
      line.setAttribute('vector-effect','non-scaling-stroke');
      chart.append(line);
    }
    const caption = document.createElement('div');
    caption.textContent = curve[0].date + ' → ' + curve.at(-1).date;
    node.append(caption,chart);
  }
  function attach({timeline,context,archive,marks,zoom,getSymbol,metadata,loadBottom,loadLong,switchSample}) {
    const $ = id => document.getElementById('paper-'+id);
    const panel = document.getElementById('chart-paper');
    const locator = document.createElement('div');
    locator.id = 'paper-locator';
    locator.hidden = true;
    locator.innerHTML = '<span role="status"></span><button type="button" id="paper-earlier" aria-label="上一笔">←</button>'+
      '<button type="button" id="paper-later" aria-label="下一笔">→</button><button type="button" id="paper-back">回统计</button>';
    document.getElementById('chart-grid').before(locator);
    const legend=document.createElement('div');
    legend.id='paper-legend';
    legend.dataset.aiExclude='';
    legend.hidden=true;
    locator.before(legend);
    const toggle = document.createElement('button');
    toggle.id = 'paper-toggle';
    toggle.type = 'button';
    toggle.textContent = '模拟交易';
    toggle.setAttribute('aria-controls','chart-paper');
    toggle.setAttribute('aria-expanded','false');
    document.querySelector('#studio-timeline .timeline-row').append(toggle);
    const index = context.assetType === 'index';
    const unit = index ? '模拟单位' : ({cn:'元',us:'美元',kr:'韩元',jp:'日元'})[context.market] || '计价单位';
    const cnCode = /^\d{6}$/.test(context.code) ? (/^6/.test(context.code)?'sh':'sz')+context.code : context.code;
    const domestic = !index && context.market==='cn' && root.ChartDecision.cnStock(cnCode);
    const defaults = domestic ? [100000,3,5,5,5,/^sh68/.test(cnCode)?200:100] :
      [100000,3,5,0,0,!index && context.market==='cn' ? 100 : 1];
    const fields = [['capital','起始资金',1,1e12],['fee','单边佣金 bp',0,500],['slip','单边滑点 bp',0,500],
      ['tax','卖出附加 bp',0,500],['minimum','最低佣金',0,1e5],['lot','每手单位',1,1e4]];
    panel.innerHTML = '<header><h3>模拟交易</h3><span id="paper-day"></span><button id="paper-fold" type="button">收起</button></header>' +
      '<div id="paper-method" hidden></div>'+
      '<p class="paper-desc">'+(index ? '指数按点位模拟，不能直接成交。' : '采用图上价格序列，复权价可能与成交价不同。')+
      '仅在本页练习。退出回放会清空本轮记录。</p>'+
      '<form id="paper-form"><div class="paper-row paper-options">'+
      '<label>模式<select id="paper-strategy"></select></label>'+
      '<label id="paper-window" hidden>回测起日<input id="paper-from" type="date" required disabled></label>'+
      '<label id="paper-cutoff" hidden>截止日<input id="paper-until" type="date" required disabled></label></div>'+
      '<p id="paper-rule"></p><label id="paper-upload" hidden><span id="paper-example"></span>'+
      '<input id="paper-csv" type="file" accept=".csv,text/csv"></label>'+
      '<label id="paper-check" hidden><input id="paper-match" type="checkbox"><span></span></label>'+
      '<div class="paper-fields">'+fields.map(([id,label,min,max],i) =>
        '<label>'+label+'<input type="number" required min="'+min+'" max="'+max+'" name="'+id+'" step="'+(id==='lot'?'1':'any')+'" value="'+defaults[i]+'"></label>').join('')+
      '</div>'+(domestic ? '<label id="paper-guard"><input type="checkbox" checked>保守成交 · 缺量、无量或全天同价逆向受阻时取消该笔委托</label>':'')+
      '<p>费用均为可调假设，1 bp = 0.01%。仅做多，无杠杆。不模拟分红、真实涨跌停排队或历史费率变更。</p>'+
      '<p id="paper-error" role="alert"></p><button class="paper-accent" type="submit">从这一天开始</button></form>'+
      '<div id="paper-desk" hidden><div class="paper-row"><strong id="paper-mode"></strong><button type="button" id="paper-show">看图上 B/S ↑</button></div><div id="paper-current"></div><div class="paper-metrics" id="paper-metrics"></div>'+
      '<div class="paper-row"><select aria-label="可用资金或持仓比例" id="paper-pct"><option value="25">25%</option><option selected value="50">50%</option><option value="100">100%</option></select>'+
      '<button id="paper-buy" type="button">模拟买入</button><button id="paper-sell" type="button">模拟卖出</button>'+
      '<button id="paper-cancel" type="button" hidden>撤单</button><button id="paper-step" type="button" class="paper-accent">下一根 →</button></div>'+
      '<p id="paper-status" role="status"></p><div class="paper-row"><button type="button" id="paper-evidence">查当日顶部区间</button>'+
      '<button type="button" id="paper-reset">重开</button><button type="button" id="paper-export">导出流水</button></div>'+
      '<p id="paper-archive" role="status"></p><p id="paper-basis"></p>'+
      '<details id="paper-race"><summary>同区间比较全部内置策略</summary><div id="paper-ranking"></div></details>'+
      '<details open><summary>净值走势　<span class="paper-own">━ 模拟</span>　<span class="paper-hold">┄ 持有</span></summary><div id="paper-chart"></div></details>'+
      '<div id="paper-hist" hidden></div><details open><summary>逐笔流水</summary><ol id="paper-log"></ol></details>'+
      '<details><summary>如何计算</summary><p>收盘决定下一根日线的开盘委托。买入按可用资金比例，卖出按持仓比例，向下取整手。缺开盘价取消。部分卖出按平均成本，全部卖完计一轮。收益按收盘净值含浮盈亏，最大回撤按收盘峰谷计算。一直持有从同一起点的下一根开盘按相同成本尽量买满。未平仓不预扣未来卖出成本。</p>'+
      '<p>手动回退会撤销新位置当日及以后的决定。自动策略会重新计算到当前日期，起日前仅预热，空仓起步。只查指定日期现存原档，不能据此证明当时已发布。当前价格序列可能经过事后修订。</p></details></div>';
    let data = [], pos = 0, round, state, cfg, request = 0, note = '', confirming = false;
    const today = () => data[pos-1].date;
    const strategies = root.ChartStrategies;
    const menu = $('strategy'), start = $('from'), quick = document.getElementById('strategy-open');
    for (const [id,[title]] of Object.entries(strategies.defs)) menu.add(new Option(['combo','squeeze','ema','breakout','boll_wr_r8a','boll_wr_r8b','boll_wr_r6','boll_wr_t1','kalman_vtc','penumbra_sweep','demark_9_13','eliades_cycles'].includes(id) ? title+'（研究候选）' : title,id));
    const prompt = new Option('请选择模拟策略','');
    prompt.disabled=true;
    menu.add(prompt,0);
    const method=$('method');
    const badge=root.CPEvidenceBadge;
    const label='模拟 · 未经检验';
    if (badge?.html) method.innerHTML=badge.html('none',{label,detail:'探索性回测只展示所选历史样本。未完成交易有效性的事前登记和独立检验。2026-12-16 用各脚本默认参数在 11 个指数和 4875 只 A 股上现算：Squeeze 在 11 个指数上都没有跑赢一直持有；三套规则在个股上跑赢一直持有的都不到三成。该实测同样没有事前登记。'});
    else method.textContent=label;
    method.append(' B/S 是模拟成交，未纳入正式预警。');
    const composer = root.ChartComboEditor.attach({
      form:$('form'),desk:$('desk'),menu,from:start,until:$('until'),getSymbol,
      getBars:()=>data,onTrade:showTrade,load:loadBottom,loadLong,switchSample,asof:context.asof,pause:()=>timeline.pause(),
      reset:()=>{reset();choose();},focus:()=>panel.scrollIntoView({block:'start'})
    });
    const guidance=root.ChartDecision.attach({desk:$('desk'),context,getSymbol,metadata,
      seek:day=>{timeline.pause();timeline.seekDate(day);focusPanel();}});
    function choose() {
      const manual = menu.value === 'manual';
      const empty = menu.value === '';
      method.hidden=manual;
      $('window').hidden = start.disabled = manual;
      $('cutoff').hidden = $('until').disabled = manual;
      const numericFile = menu.value === 'numericFile';
      $('upload').hidden = !numericFile && menu.value !== 'csv';
      $('check').hidden = !numericFile;
      $('match').checked = false;
      $('rule').textContent = empty ? '先选择策略。运行后可以比较相同时间和费用下的模拟交易与一直持有。' :
        strategies.defs[menu.value][1] + (manual ? '' : ' 空仓起步，收盘决定，下一根日线开盘尽量买满或全部卖出。');
      $('form').querySelector('button[type="submit"]').textContent = manual ? '从这一天开始' : '运行回测';
      $('error').textContent = '';
      if (!pos) return;
      $('check').querySelector('span').textContent = '我有权在这里回测这份信号，已核对标的为 '+getSymbol()+'，按收盘日期标记。';
      $('example').textContent = numericFile ? '自有或获授权信号 · UTF-8 CSV · 本机读取，最多 1 MB' : 'UTF-8 CSV · 表头 date,side,symbol · 示例 '+today()+',B,'+getSymbol()+' · 本机读取，最多 1 MB';
      start.min = data[0].date;
      start.max = data.at(-1).date;
      $('until').min = start.min;
      $('until').max = start.max;
      if (!$('until').value) $('until').value = today();
      if (!start.value || start.value > start.max || start.value < start.min)
        start.value = data[Math.max(0,pos-750)].date;
      composer.enter();
      if (empty) $('form').querySelector('button[type="submit"]').disabled=true;
    }
    $('csv').onchange = () => { request++; $('match').checked=false; $('error').textContent=''; };
    menu.onchange = () => { request++; choose(); };
    function openStrategy(which) {
      timeline.pause();
      timeline.openEnd();
      if (!pos) return;
      fold(true);
      if (round && which==='combo' && builtins.includes(state?.strategy)) reset();
      if (!round) { menu.value = which; choose(); }
      else if (which==='combo' && state.strategy!=='combo')
        message('本轮记录已保留。可先导出流水，再点重开或换策略，选择策略组合。');
      focusPanel();
    }
    quick.onclick = () => openStrategy('');
    document.getElementById('combo-open').onclick = () => openStrategy('combo');
    function fold(value) {
      panel.hidden = !value;
      toggle.setAttribute('aria-expanded',String(value));
      toggle.textContent = value ? '收起模拟' : (round ? '返回模拟' : '模拟交易');
    }
    function focusPanel() {
      panel.scrollIntoView({block:menu.value==='combo'?'start':'nearest',behavior:'instant'});
    }
    function message(text) { $('status').textContent = text; }
    function clearEvidence() {
      request++;
      note = '';
      $('archive').textContent = '';
      $('evidence').disabled = false;
    }
    function reset() {
      clearEvidence();
      guidance.reset();
      round = state = null;
      marks([]);
      legend.hidden=true;
      legend.textContent='';
      locator.hidden = true;
      locator.querySelector('span').textContent = '';
      $('race').open = false; $('ranking').replaceChildren();
      $('hist').replaceChildren();
      $('hist').hidden = true;
      $('form').hidden = false;
      $('desk').hidden = true;
      $('log').replaceChildren();
      $('metrics').replaceChildren();
      $('chart').replaceChildren(); $('current').textContent = ''; message('');
      $('reset').textContent = '重开';
      confirming = false;
    }
    function render(count, bars, frequency) {
      toggle.hidden = frequency !== 'd';
      if (!count || frequency !== 'd') {
        reset(); composer.clear(); fold(false);
        pos = 0; data = []; start.value = ''; menu.value = 'manual'; $('csv').value = '';
        return;
      }
      data = bars;
      pos = count;
      $('until').value = today();
      $('day').textContent = today() + (composer.isLong() ? ' · 冻结长历史' : ' 收盘');
      clearEvidence();
      confirming = false;
      $('reset').textContent = '重开';
      if (!round) { choose(); return; }
      const {book,rewind} = round.update(data.slice(0,pos));
      state = book;
      paint(rewind ? '已回退，撤销该日及之后的决定。' : '');
    }
    function automaticRound(id,from,signals) {
      return {update(prefix) {
        return {book:strategies.run(api,id,prefix,from,cfg,signals),rewind:false};
      }};
    }
    const builtins = ['squeeze','ema','breakout','boll_wr_r8a','boll_wr_r8b','boll_wr_r6','boll_wr_t1','kalman_vtc','penumbra_sweep','demark_9_13','eliades_cycles'];
    function compare() {
      const list = $('ranking');
      list.replaceChildren();
      if (!$('race').open || !state || !builtins.includes(state.strategy)) return;
      const {start:from,strategy:current} = state;
      const prefix = data.slice(0,pos);
      for (const id of builtins) {
        const rule = automaticRound(id,from);
        const book = id === current ? state : rule.update(prefix).book;
        const button = document.createElement('button'), name = document.createElement('b');
        button.type = 'button';
        button.setAttribute('aria-pressed',String(current===id));
        name.textContent = strategies.defs[id][0];
        const text = book.trades.some(t=>!t.error) ?
          '收益 '+percent(book.performance)+' · 回撤 '+percent(book.maxDD)+' · 平仓 '+book.closed+' 轮'+
          (book.hold==null?'':' · 较持有 '+((book.performance-book.hold)*100).toFixed(2)+' 个百分点') :
          book.warnings[0] || '没有成交，暂不比较收益。';
        button.append(name,document.createTextNode(text));
        button.onclick = () => {
          timeline.pause();
          menu.value = id;
          round = rule;
          render(pos,data,'d');
          focusPanel();
        };
        list.append(button);
      }
    }
    $('race').ontoggle = compare;
    function histogram(points) {
      const node = $('hist');
      node.replaceChildren();
      node.hidden = !points?.length;
      if (node.hidden) return;
      const recent = points.slice(-90), last = recent.at(-1);
      const scale = Math.max(1e-9,...recent.map(p=>Math.abs(p.value)));
      node.textContent = '动量 · '+recent[0].day+' 至 '+last.day+'　'+money(last.value)+
        (last.released ? '　刚释放' : last.compressed ? '　挤压中' : '　通道外')+'　● 挤压';
      const bars = document.createElement('div');
      for (const point of recent) {
        const el = document.createElement('i');
        const height = Math.abs(point.value)*46/scale;
        el.style.height = height+'%';
        el.style.top = (point.value<0?50:50-height)+'%';
        el.title = point.day+' · '+money(point.value);
        if (point.value<0) el.classList.add('negative');
        if (point.compressed) el.classList.add('compressed');
        bars.append(el);
      }
      node.append(bars);
    }
    function paint(info = '') {
      locator.hidden = true;
      const b = state, end = pos === data.length;
      const metrics = [
        ['净值 · '+unit,money(b.total)],['本轮收益',percent(b.performance)],['最大回撤',percent(b.maxDD)],
        ['一直持有',percent(b.hold)],['持有回撤',percent(b.hold == null ? null : b.passiveDD)],
        ['超额',b.hold == null ? '—' : ((b.performance-b.hold)*100).toFixed(2)+' 个百分点'],
        ['可用资金',money(b.cash)],['持有单位',String(b.qty)],['已实现盈亏',money(b.realized)],
        ['已平仓 / 盈利',b.closed+' / '+b.wins],['胜率',percent(b.closed ? b.wins/b.closed : null)],['费用及滑点',money(b.fees+b.slippage)]
      ];
      if (b.strategy && !b.trades.some(t=>!t.error))
        for (const i of [1,2,5]) metrics[i][1]='—';
      if (b.strategy && b.closed<5)
        metrics[10]=['持仓时间',!b.curve.length || b.diagnostics?.unknown===b.curve.length?'—':percent(b.exposure)];
      const bar = data[pos-1];
      const market=metadata?.();
      const basis=index ? '' : ' · '+(market?.basis || '复权口径未标注')+(market?.adjusted?'分析序列，不能作成交报价':'');
      $('current').textContent = (document.getElementById('studio-symbol').textContent || context.code) + basis +
        '　开 '+money(bar.open)+'　高 '+money(bar.high)+'　低 '+money(bar.low)+'　收 '+money(bar.close);
      const automatic = !!b.strategy;
      composer.paint(b);
      guidance.paint(b,today(),cfg,!end,composer.isLong());
      method.hidden=!automatic;
      $('mode').textContent = strategies.defs[b.strategy || 'manual'][0];
      $('reset').textContent = automatic ? '换策略' : '重开';
      for (const key of ['pct','buy','sell']) $(key).hidden = automatic;
      const filled = b.trades.filter(t=>!t.error && t.qty>0);
      legend.hidden=!filled.length;
      legend.textContent=filled.length ? 'B 买入 · S 卖出　'+(automatic?'模拟成交 · 未经检验':'手动模拟成交')+
        (b.frozen?' · 截止 '+b.cutoff:'') : '';
      marks(filled);
      $('show').disabled = !filled.length;
      $('race').hidden = !builtins.includes(b.strategy);
      compare();
      histogram(b.points);
      sparkline($('chart'),b.curve);
      $('metrics').replaceChildren(...metrics.map(([label,value]) => {
        const cell = document.createElement('div'), v = document.createElement('strong');
        v.textContent = value;
        cell.append(label,v);
        return cell;
      }));
      $('step').disabled = end;
      $('sell').disabled = end || !b.qty || !!b.pending;
      $('buy').disabled = end || !b.cash || !!b.pending;
      $('cancel').hidden = automatic || !b.pending;
      $('pct').disabled = end || !!b.pending;
      const pending = b.frozen ? '已停在共同截止日，未执行此后的委托。' : b.pending ? '模拟账户待下一根开盘' + (b.pending.side==='buy'?'买入可用资金的':'卖出持仓的') + b.pending.pct+'%。' : '';
      if (automatic) {
        const errors = b.trades.filter(t=>t.error);
        message([...(b.warnings||[]),pending,errors.length ? errors.length+' 笔未成交，最近原因是'+errors.at(-1).error+'。' : '',filled.length ? filled.length+' 笔成交 · B 买入，S 卖出。' : '',
          ['csv','numericFile'].includes(b.strategy)?'外部信号的生成时点未经核验。':''].join(' '));
      } else message(info + (pending || (end ? '已到末根，按收盘价计入持仓。' : '收盘决定，下一根开盘执行。回退将撤销该日及后续决定。')));
      $('basis').textContent = (b.curve[0]?.date || b.start)+' 起 · '+money(cfg.capital)+' · 佣金 '+cfg.fee+' bp（最低 '+cfg.minimum+'） · 滑点 '+cfg.slip+' bp · 卖出附加 '+cfg.tax+' bp · 每手 '+cfg.lot+
        (cfg.guard ? ' · 保守成交' : '')+
        (b.passiveError ? ' · 持有对照未成交，'+b.passiveError : '');
      $('log').replaceChildren(...b.trades.slice().reverse().map(t => {
        const row = document.createElement('li');
        row.textContent = t.decision+' → '+t.day+' · '+(t.side==='buy'?'买':'卖')+' '+(t.error ||
          t.qty+' × '+money(t.price)+' · 费用 '+money(t.fee)+(t.pnl == null ? '' : ' · 已实现 '+money(t.pnl)))+
          (automatic && t.note ? ' · '+t.note : '');
        if (!t.error) {
          const jump = document.createElement('button');
          jump.type = 'button';
          jump.textContent = '定位';
          jump.setAttribute('aria-label','定位到 '+t.day+' 的成交');
          jump.onclick = () => showTrade(t);
          row.prepend(jump);
        }
        return row;
      }));
      if (!b.trades.length) $('log').textContent = '暂无成交';
    }
    toggle.onclick = () => {
      timeline.pause();
      fold(panel.hidden);
      if (!panel.hidden) focusPanel();
    };
    $('fold').onclick = () => { fold(false); toggle.focus(); };
    function showTrade(fill) {
      timeline.pause();
      const host = document.getElementById('chart-host');
      const end = data.findIndex(b=>b.date===fill.day);
      if (end<0 || end>=pos) return;
      const span = Math.min(pos,host.clientWidth<550 ? 36 : 76);
      const to = Math.min(pos-1,Math.max(span-1,end+Math.round(span/3)));
      zoom({from:to-span+1,to});
      const fills = state.trades.filter(t=>!t.error);
      const n = fills.indexOf(fill);
      $('earlier').disabled = n<=0;
      $('later').disabled = n===fills.length-1;
      $('earlier').onclick = () => showTrade(fills[n-1]);
      $('later').onclick = () => showTrade(fills[n+1]);
      locator.querySelector('span').textContent = (n+1)+'/'+fills.length+' · '+fill.day+
        (fill.side==='buy'?' B 买入 ':' S 卖出 ')+fill.qty+' × '+money(fill.price);
      locator.hidden = false;
      host.scrollIntoView({block:'center'});
    }
    $('back').onclick = () => { fold(true); focusPanel(); };
    $('show').onclick = () => showTrade(state.trades.findLast(t=>!t.error));
    $('form').onsubmit = async e => {
      e.preventDefault();
      timeline.pause();
      if (!menu.value) { $('error').textContent='请先选择模拟策略。';return; }
      const id = menu.value, from = start.value, ticket = ++request;
      const signals = [], until = $('until').value;
      $('error').textContent = '';
      try {
        cfg = settings({...Object.fromEntries(new FormData(e.currentTarget)),guard:!!$('guard')?.querySelector('input').checked});
        if (id !== 'manual' && (until<from || !data.some(b=>b.date>=from && b.date<=until)))
          throw new Error('所选起止日期内没有可用的交易日。');
        if (id === 'csv' || id === 'numericFile') {
          if (id === 'numericFile' && !$('match').checked) throw new Error('请先核对标的和信号使用权限。');
          const csv = $('csv').files[0];
          if (!csv || csv.size > root.ChartSignalImport.maxBytes) throw new Error('请选择大小不超过 1 MB 的 CSV。');
          const buffer = await csv.arrayBuffer();
          if (ticket !== request) return;
          let text;
          try { text = new TextDecoder('utf-8',{fatal:true}).decode(buffer); }
          catch { throw new Error('请将文件另存为 UTF-8 CSV。'); }
          const parse = id === 'numericFile' ? root.ChartSignalImport.parseChart : root.ChartSignalImport.parse;
          const input = parse(text,getSymbol(),data.map(b=>b.date));
          signals.push(...input.signals);
          if (!signals.some(s=>s.day>=from && s.day<=until)) throw new Error('所选区间没有信号，请检查日期。');
        }
        const selected = id==='combo' ? composer.create(api,cfg,from,until,()=>render(pos,data,'d')) : null;
        if (id !== 'manual' && until !== today()) timeline.seekDate(until);
        round = selected || (id === 'manual' ? session(cfg) : automaticRound(id,from,signals));
        render(pos,data,'d');
      } catch (err) {
        if (!pos || ticket !== request && !round && id!=='combo') return;
        round = null;
        $('error').textContent = err.message;
        return;
      }
      $('form').hidden = true;
      $('desk').hidden = false;
      $(id === 'manual' ? 'buy' : 'export').focus({preventScroll:true});
      focusPanel();
    };
    for (const side of ['buy','sell']) $(side).onclick = () => {
      timeline.pause();
      state = round.order(side,Number($('pct').value),note);
      paint();
    };
    $('step').onclick = () => timeline.step(1);
    $('cancel').onclick = () => { timeline.pause(); state = round.cancel(); paint('已撤单。'); };
    $('reset').onclick = () => {
      timeline.pause();
      if (confirming) {reset(); choose(); focusPanel();}
      else { confirming = true; $('reset').textContent = '确认清空本轮'; }
    };
    $('evidence').onclick = async () => {
      timeline.pause();
      const day = today(), ticket = ++request;
      $('evidence').disabled = true;
      $('archive').textContent = '读取 '+day+' 封存…';
      try {
        const saved = await archive(day);
        if (ticket !== request) return;
        if (saved.day !== day) throw new Error();
        note = [day+' 原档\n'+ (saved.rows.join('\n') || '原档没有可展示的顶部区间'),
          saved.id || '',saved.first ? '首次可见记录 '+saved.first : '首次可见时间未知'].filter(Boolean).join(' · ');
        $('archive').textContent = note + '。仅作历史复核。';
      } catch {
        if (ticket === request) {
          note = day+' 未读到准确匹配的原档';
          $('archive').textContent = note+'。可重试，仍可练习交易。';
        }
      } finally {
        if (ticket === request) $('evidence').disabled = false;
      }
    };
    $('export').onclick = () => {
      timeline.pause();
      const file = {version:2, symbol:getSymbol(), kind:context.assetType, unit, day:today(),
        scope:'local_simulation',evidence:state.strategy?'not_preregistered':'manual',
        sample:{source:composer.isLong()?'frozen:v20261104':'chart',first:data[0].date,asof:today()},
        assumptions:cfg, ledger:state};
      const url = URL.createObjectURL(new Blob([JSON.stringify(file,null,2)],{type:'application/json'}));
      const link = document.createElement('a');
      link.download = 'paper-'+context.code+'-'+today()+'.json';
      link.href = url;
      link.click();
      root.setTimeout(() => URL.revokeObjectURL(url),30000);
    };
    function runStrategy(id) {
      if (!strategies.defs[id]) return false;
      timeline.pause();
      timeline.openEnd();
      if (!pos) return false;
      if (round) reset();
      fold(true);
      menu.value = id;
      choose();
      const formEl = $('form');
      if (formEl) {
        const submitBtn = formEl.querySelector('button[type="submit"]');
        if (submitBtn) submitBtn.disabled = false;
        if (typeof formEl.requestSubmit === 'function') formEl.requestSubmit();
        else formEl.dispatchEvent(new Event('submit', { cancelable: true }));
      }
      return true;
    }
    return {render,runStrategy};
  }
  const api = {simulate,session,settings,attach,campaigns};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ChartPaper = api;
})(typeof window !== 'undefined' ? window : globalThis);
