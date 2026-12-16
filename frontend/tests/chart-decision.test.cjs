'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const paper = require('../app/chart-paper.js');
const strategies = require('../app/chart-strategies.js');
const combo = require('../app/chart-combo.js');
const reader = require('../app/chart-readonly-data.js');
const core = require('../app/chart-page-core.js');
const {decide,rotation} = require('../app/chart-decision.js');
const config = {capital:10000,fee:3,minimum:5,slip:5,tax:5,lot:100};
const date=i=>new Date(Date.UTC(2020,1,i+1)).toISOString().slice(0,10);
const daily=n=>Array.from({length:n},(_,i)=>({date:date(i),open:10,low:9,high:11,close:10,volume:100}));
const intent=(i,side,pct=100)=>({day:date(i),side,pct});
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-9,a+' vs '+b);
test('a buy is visible even if the active account is invested, a sell even if flat',()=>{
  const bars=daily(24);
  bars[20].high=bars[20].close=12;
  bars[21].high=bars[21].close=13;
  bars[22].low=bars[22].close=7;
  function book(n,start=0){return strategies.run(paper,'breakout',bars.slice(0,n),date(start),config);}
  assert.equal(decide(book(20),false,date(19)).key,'unknown');
  const a=book(22);
  assert.ok(a.qty && !a.pending);
  assert.equal(decide(a,false,date(21)).key,'buy');
  assert.equal(decide(a,true,date(21)).key,'hold');
  const flat=book(23,22);
  assert.equal(flat.qty,0);
  assert.equal(flat.pending,null);
  assert.equal(decide(flat,true,date(22)).key,'sell');
  assert.equal(decide(flat,false,date(22)).key,'wait');
  assert.equal(decide(flat,true,date(23)).key,'unknown');
  assert.equal(decide(flat,true,date(22),{stale:true}).key,'unknown');
  assert.equal(decide({...a,frozen:true},false,date(21)).key,'unknown');
  bars[22].low=1;
  assert.deepEqual(book(22),a);
});
test('a holding period is user specific, never silently inherited from a simulation',()=>{
  const b=daily(24);b[20].volume=180;
  const result=combo.run(paper,b,date(0),config,{keys:['volume'],exit:'hold5'});
  assert.equal(result.holdingDays,3);
  assert.equal(decide(result,true,date(23)).key,'unknown');
  assert.equal(decide(result,true,date(23),{days:4}).key,'hold');
  assert.equal(decide(result,true,date(23),{days:5}).key,'sell');
  assert.equal(decide(result,false,date(23),{days:5}).key,'wait');
});
test('a missing indicator is unknown, a contradictory release never gets an unqualified buy',()=>{
  const b=daily(22);b[0].volume=null;
  const result=combo.run(paper,b.slice(0,21),date(0),config,{keys:['volume']});
  assert.equal(decide(result,false,date(20)).key,'unknown');
  const both={assessment:{day:date(0),tests:[{key:'squeeze',met:true}],exit:{label:'fade',met:true}}};
  assert.equal(decide(both,false,date(0)).key,'mixed');
  assert.equal(decide(both,true,date(0)).key,'sell');
  const csv=strategies.run(paper,'csv',b,date(0),config,[intent(20,'buy')]);
  assert.equal(decide(csv,false,date(21)).key,'wait');
  assert.match(decide(csv,false,date(21)).reason,/时点未知/);
});
test('partial exits are a single closed round, exit day extremes do not exist when already flat',()=>{
  const b=daily(5);
  b[2].high=15;b[2].low=7;b[2].open=12;
  b[3].open=8;b[3].high=70;b[3].low=1;
  const orders=[intent(0,'buy'),intent(1,'sell',50),intent(2,'sell')];
  const account=paper.simulate(b,orders,{...config,lot:1});
  assert.equal(account.closed,1);
  assert.equal(account.rounds.length,1);
  const r=account.rounds[0];assert.equal(r.sells,2);assert.equal(r.days,2);assert.equal(r.toPeak,2);
  near(r.mfe,15/r.price-1);near(r.mae,7/r.price-1);near(r.giveback,r.mfe-r.performance);
  near(r.performance,(account.total-config.capital)/r.basis);
  near(account.exposure,2/5);
  const active=paper.simulate(b.slice(0,3),orders,config).rounds[0];
  assert.equal(active.performance,null);assert.equal(active.giveback,null);
  b[2].high=null;assert.equal(paper.simulate(b,orders,config).rounds[0].mfe,null);
});
test('unfilled days remain explicit, and guard and baseline do not mix',()=>{
  for (const patch of [{volume:0},{volume:null},{open:11,close:11,high:11,low:11}]) {
    const b=daily(3);Object.assign(b[1],patch);
    const g=paper.simulate(b,[intent(0,'buy')],{...config,guard:true});
    assert.equal(g.trades[0].qty,0);
    assert.ok(g.passiveError);
    assert.equal(g.rounds.length,0);
    assert.ok(paper.simulate(b,[intent(0,'buy')],config).qty>0);
  }
  const b=daily(3);Object.assign(b[2],{open:8,close:8,high:8,low:8});
  const g=paper.simulate(b,[intent(0,'buy'),intent(1,'sell')],{...config,guard:true});
  assert.equal(g.closed,0);assert.ok(g.qty>0);assert.equal(g.rounds[0].exit,null);
});
test('changes are paired by entry date, new conditions are measured against the previous close',()=>{
  const b=daily(24);
  b[20].high=b[20].close=13;
  b[21].high=b[21].close=14;b[21].volume=160;
  const result=combo.run(paper,b,date(0),config,{keys:['volume','breakout']});
  assert.deepEqual(result.triggers[0].newlyMet,['volume']);
  assert.deepEqual(result.rounds[0].changedWithout,{volume:true,breakout:false});
  assert.equal(result.rounds[0].entry,date(22));
});
test('round trip requires sellable inventory, integer price ticks and appropriate lot sizes',()=>{
  const input={qty:100,available:200,sell:10,buy:9.83};
  const calc=(changes={},fees=config,code='sh600519')=>rotation({...input,...changes},fees,code);
  for (const change of [{available:0},{available:99},{qty:50},{qty:0},{sell:8.731},{buy:NaN},{qty:200.5}])
    assert.ok(calc(change).error);
  assert.ok(calc({},config,'sh000001').error);
  assert.ok(calc({},config,'sh688001').error);
  assert.ok(!calc({qty:200},config,'sh688001').error);
  assert.ok(calc({qty:100001,available:100001},config,'sh688001').error);
  const r=calc();
  assert.ok(calc({buy:r.limit}).saving>=0 && calc({buy:r.limit+.01}).saving<0);
  assert.ok(r.saving>0);assert.equal(calc({buy:null}).saving,null);
  assert.equal(calc({}, {...config,fee:0,slip:0,tax:0,minimum:0}).limit,10);
  assert.ok(calc({}, {...config,minimum:1000}).error);
});
test('archive HFQ is inferred only from the known producer and never overrides an explicit price basis',()=>{
  const raw={data_version:'vintage_20261214_tencent_sina_hfq_23826c9b'};
  assert.equal(reader.stockAdjustment(raw),'hfq');
  assert.equal(reader.stockAdjustment({...raw,price_history:{adjustment:'none'}}),'none');
  assert.equal(reader.stockAdjustment({data_version:'a_hfq_suffix'}),'');
  assert.equal(core.modelAdjustmentLabel('hfq','stock'),'后复权');
  assert.equal(core.modelAdjustmentLabel('qfq','stock'),'前复权');
});
