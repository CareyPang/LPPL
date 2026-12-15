'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const combo=require('../app/chart-combo.js');
const paper=require('../app/chart-paper.js');
const timeline=require('../app/chart-timeline.js');
const base=path.resolve(__dirname,'..');
const site=path.join(base,'lab/mock/data/combo-v1');
const fees={fee:0,slip:0,minimum:0,tax:0,capital:1000,lot:1};
const daily=n=>Array.from({length:n},(_,i)=>({date:new Date(Date.UTC(2020,0,1+i)).toISOString().slice(0,10),
  open:10,close:10,high:11,low:9,volume:100}));
function metadata(rows,issues=[]) {
  return {symbol:'sh000001',schema:'lppls-first-window.v1',rule:'hard-141-d05-r08-w10-c10',
    source:'cn8-replay',source_sha256:'2'.repeat(64),first_visible_at:null,status:'historical_replay',
    sessions:rows.map(r=>r.date),coverage:[rows[0].date,rows.at(-1).date],issues};
}
const tape=(rows,list)=>combo.tape(metadata(rows,list),'sh000001');
const simulate=(b,rule,a,start=0,options=fees)=>combo.run(paper,b,b[start].date,options,rule,a,'sh000001');

test('combo rejects unlabelled periods, empty conditions and unregistered parameters',()=>{
  for(const cfg of [{keys:[]},{keys:['lppl','lppl']},{keys:['chance']},{span:0},{span:5.1},{factor:0},
    {cycles:0.796},{exit:'never'},{band:'latest'},{exit:'toString'}]) assert.throws(()=>combo.settings(cfg));
  assert.deepEqual(combo.settings({keys:['volume','lppl']}).keys,['lppl','volume']);
});
test('replay tape rejects swapped symbols, post hoc outcomes as a source, calendar errors and revisions',()=>{
  const b=daily(44),valid=metadata(b,[[b[1].date,1.5,2,11,5]]);
  for(const extra of [{schema:'old'},{symbol:'wrong'},{first_visible_at:b[20].date},{status:'forecast'},
    {source:'actual-bottom'},{source_sha256:''},{sessions:[b[2].date,...valid.sessions.slice(1)]},
    {issues:[[b[0].date,1.5,0,9,4]]},{issues:[[b[1].date,1.5,1,10,4],[b[10].date,1.5,1,10,4]]},
    {issues:[[b[0].date,1.5,1,10,2]]},{issues:[[b[1].date,2.5,1,9,4]]}]) {
    assert.throws(()=>combo.tape({...valid,...extra},'sh000001'));
  }
  assert.throws(()=>simulate(b,{keys:['lppl']},null),/档案/);
  assert.throws(()=>simulate(b,{keys:['lppl']},{...tape(b,[]),symbol:'US_NDX'}),/标的/);
});
test('an original report acts only on its 10 observed sessions, never on issuance or by hindsight',()=>{
  const b=daily(60).filter((_,i)=>i%7<5);
  const a=tape(b,[[b[1].date,1.5,12,21,4],[b[1].date,2.5,1,10,6],[b[11].date,1.5,1,10,7]]);
  const original=combo.bands(a,1.5,b[30].date,'original');
  assert.equal(original.size,11);
  assert.equal(original.get(13).day,b[1].date);
  assert.equal(original.get(12).day,b[11].date);
  assert.equal(original.get(22).age,21);
  assert.equal(original.has(23),false);
  assert.equal(combo.bands(a,2.5,b[2].date,'original').size,1);
  assert.equal(combo.bands(a,1.5,b[1].date,'next').size,0);
  assert.equal(combo.bands(a,1.5,b[11].date,'next').size,10);
  assert.equal(combo.bands(a,1.5,b[11].date,'original').size,0);
});
test('volume denominator excludes today, threshold is inclusive, breakout is strict',()=>{
  const b=daily(23);
  Object.assign(b[20],{close:11,volume:150});
  Object.assign(b[21],{high:15,close:12,volume:150});
  const out=simulate(b,{keys:['volume','breakout']},null,20);
  assert.deepEqual(out.diagnostics.hits,{volume:1,breakout:1});
  assert.equal(out.trades.length,0);
  const near=simulate(b,{keys:['volume','breakout'],span:3},null,20);
  assert.equal(near.trades[0].day,b[22].date);
  assert.equal(near.trades[0].decision,b[21].date);
  assert.ok(near.trades[0].note.includes(b[20].date));
  assert.ok(near.trades[0].note.includes(b[21].date));
  assert.equal(near.variants.some(v=>v.id==='with-lppl'),false);
});
test('no manufactured zeros or forward filled volume, no breakout without a full prehistory',()=>{
  for(const value of [undefined,0,null,-1,NaN]) {
    const b=daily(22);b[3].volume=value;b[20].volume=2000;
    const out=simulate(b,{keys:['volume']},null);
    assert.equal(out.diagnostics.unknown,22);
    assert.equal(out.trades.length,0);
    assert.match(out.warnings[0],/没有一天/);
  }
  const short=daily(20);
  short[19].close=short[19].high=17;
  assert.equal(simulate(short,{keys:['breakout']}).diagnostics.unknown,20);
});
test('AND applies to decision dates. Trading fees and mark-to-market use actual next opens',()=>{
  const b=daily(35);
  Object.assign(b[20],{volume:160,close:13,high:14});
  Object.assign(b[21],{open:12,high:14,close:13});
  Object.assign(b[22],{low:7,close:8});
  Object.assign(b[23],{open:7,low:6,close:7});
  const a=tape(b,[[b[18].date,1.5,2,11,12]]);
  const cfg={keys:['lppl','volume','breakout']};
  const options={...fees,fee:10,slip:10,lot:10};
  const out=simulate(b,cfg,a,20,options);
  assert.equal(out.diagnostics.entries,1);
  assert.equal(out.triggers[0].report.day,b[18].date);
  assert.deepEqual(out.trades.map(t=>[t.decision,t.day,t.side,t.qty]),[
    [b[20].date,b[21].date,'buy',80],[b[22].date,b[23].date,'sell',80]]);
  const cost=80*12*1.001*1.001, proceeds=80*7*.999*.999;
  assert.ok(Math.abs(out.total-(1000-cost+proceeds))<1e-8);
  assert.ok(Math.abs(out.maxDD-(1-out.total/(1000-cost+80*13)))<1e-10);
  assert.equal(out.exposure,2/15);
  assert.deepEqual(out.variants[0].entryDelta,{added:[],lost:[]});
  assert.equal(out.variants[0].performance,out.performance);
  assert.equal(out.entryReview.length,1);
  assert.deepEqual(out.entryReview[0].before,out.entryReview[0].after);
  assert.ok(Math.abs(out.entryReview[0].before.performance-(proceeds/cost-1))<1e-10);
  const end=simulate(b.slice(0,21),cfg,a,20,options);
  assert.equal(end.trades.length,0);
  assert.equal(end.pending.side,'buy');
});
test('holding periods begin on a successful open. No fill means no invented sell',()=>{
  const b=daily(38);b[20].volume=200;
  const rule={keys:['volume'],exit:'hold5'};
  b[21].open=undefined;
  const missed=simulate(b,rule,null,20);
  assert.equal(missed.trades.length,1);
  assert.match(missed.trades[0].error,/开盘价/);
  assert.equal(missed.exposure,0);
  b[21].open=10;
  const held=simulate(b,rule,null,20);
  assert.equal(held.trades[1].decision,b[25].date);
  assert.equal(held.trades[1].day,b[26].date);
  assert.equal(held.exposure,5/18);
  const declined=simulate(b,rule,null,20,{...fees,lot:200});
  assert.match(declined.trades[0].error,/不足/);
  assert.equal(declined.closed,0);
});
test('technical recency cannot extend LPPLS, and comparison dates change only on a fresh run',()=>{
  const b=daily(50);b[30].volume=210;
  const a=tape(b,[[b[19].date,1.5,1,10,12]]);
  const cfg={keys:['lppl','volume'],span:10};
  const out=simulate(b,cfg,a,21);
  assert.equal(out.diagnostics.matches,0);
  const alt=out.variants.find(r=>r.id==='without-lppl');
  assert.deepEqual(alt.entryDelta.added,[b[31].date]);
  assert.equal(out.entryReview[0].entry,b[31].date);
  assert.equal(out.entryReview[0].after,null);
  assert.equal(out.entryReview[0].before.performance,null);
  assert.equal(alt.performance,simulate(b,{...cfg,keys:['volume']},a,21).performance);
  assert.equal(simulate(b,{...cfg,keys:['volume']},a,21).variants.find(r=>r.id==='with-lppl').fills,0);
});
test('a future report, future price or later target cannot alter the earlier ledger',()=>{
  const b=daily(82);
  const early=[b[15].date,1.5,5,14,4],later=[b[48].date,1.5,1,10,3];
  const a=tape(b,[early,later]);
  const rule={keys:['lppl'],exit:'hold5'};
  const saved=simulate(b.slice(0,43),rule,a,16);
  b[51].close=900;
  assert.deepEqual(saved,simulate(b.slice(0,43),rule,tape(b,[early]),16));
  assert.deepEqual(saved.trades,simulate(b,rule,a,16).trades.filter(t=>t.day<=b[42].date));
  assert.equal(saved.trades.filter(t=>t.side==='buy').length,2);
});
test('dates beyond coverage freeze all bound comparisons, gaps invalidate even apparently quiet days',()=>{
  const b=daily(60), archive=tape(b.slice(0,48),[[b[20].date,1.5,4,13,4]]);
  const cfg={keys:['lppl','volume']};b[25].volume=300;b[54].volume=2400;
  const out=simulate(b,cfg,archive,20),known=simulate(b.slice(0,48),cfg,archive,20);
  assert.ok(out.frozen);
  assert.equal(out.cutoff,b[47].date);
  assert.deepEqual(out.curve,known.curve);assert.deepEqual(out.variants,known.variants);
  assert.equal(simulate(b,{keys:['volume']},archive,20).variants.length,0);
  assert.throws(()=>simulate(b.filter((_,i)=>i!==21),cfg,archive,20),/交易日/);
});
test('Squeeze is the shared positive release. A weakening bar can close an existing position',()=>{
  const b=daily(53);
  Object.assign(b[40],{high:25,close:24});
  const out=simulate(b,{keys:['squeeze'],exit:'fade'},null,38);
  assert.equal(out.trades[0].decision,b[40].date);
  assert.equal(out.trades[1].side,'sell');
  assert.equal(out.trades[1].decision,b[41].date);
  assert.equal(out.diagnostics.missing.squeeze,0);
});
test('every shipped date file belongs to the named instrument and contains only exact original intervals',()=>{
  const files=fs.readdirSync(site).filter(n=>n.endsWith('.json'));
  assert.equal(files.length,18);
  for(const file of files) {
    const name=path.basename(file,'.json');
    const data=JSON.parse(fs.readFileSync(path.join(site,file),'utf8'));
    assert.deepEqual(Object.keys(data).sort(),['coverage','first_visible_at','issues','rule','schema','sessions','source','source_sha256','status','symbol']);
    const a=combo.tape(data,name);
    assert.equal(a.rows.length,data.issues.length);
    for(const row of a.rows) assert.equal(row.b-row.a,9);
    assert.ok(a.start<a.end);
  }
});
test('first session after the start cannot be missing; calendar holidays are allowed',()=>{
  const b=daily(50).filter((_,i)=>i!==14),a=tape(b,[]);
  assert.equal(combo.historyCheck(a,b.slice(14),'2020-01-15'),'');
  assert.match(combo.historyCheck(a,b.slice(15),'2020-01-15'),/交易日/);
});
test('SOX is a static index only. Wrong asset, date, and stock aliases are rejected',async()=>{
  const Reader=require('../app/chart-readonly-data.js'),Core=require('../app/chart-page-core.js');
  const file={symbol:'US_SOX',asset_type:'index',market:'us',currency:'USD',asof:'2026-12-09',
    schema_version:'global_terminal_v1',price_history:{dates:['2026-12-09'],close:[76]}};
  const calls=[];
  const adapter={SYMS:[],global:{isAsset:()=>false},fetchResult:async key=>{calls.push(key);return {data:file};}};
  const reader=Reader.readAdapter(adapter,'US_SOX');
  assert.equal(adapter.SYMS.length,0);
  assert.equal(reader.global.startAnalysis,undefined);
  const ctx=Core.parseContext('?code=US_SOX&kind=index',reader.SYMS);
  assert.ok(ctx.valid);
  assert.equal(Core.parseContext('?code=US_SOX&kind=stock',reader.SYMS).valid,false);
  assert.equal((await Reader.currentResult(adapter,ctx)).bars[0].close,76);
  assert.equal((await Reader.historical(adapter,{...ctx,asof:file.asof})).asof,file.asof);
  await assert.rejects(()=>Reader.historical(adapter,{...ctx,asof:'2026-12-08'}));
  const missing={...adapter,fetchResult:async()=>({data:{...file,symbol:'US_SPX'}})};
  await assert.rejects(()=>Reader.currentResult(missing,ctx));
  assert.deepEqual(calls,['global/US_SOX_latest.json','global/US_SOX_2026-12-09.json','global/US_SOX_2026-12-08.json']);
  assert.equal(Reader.readAdapter(adapter,'US_OTHER'),adapter);
});
test('frozen charts stay separate, are capped by asof, and reproduce the two-fill example',()=>{
  for(const symbol of combo.longSymbols){
    const file=path.join(base,'../web/mock/data',symbol+'_bars.json');
    const prices=JSON.parse(fs.readFileSync(file,'utf8'));
    assert.throws(()=>combo.longBars(prices,'unknown','2026-11-01'));
    const bars=combo.longBars(prices,symbol,'2026-12-09');
    assert.equal(bars[0].date>='2016-01-01',true);
    assert.equal(bars.at(-1).date,'2026-10-23');
    assert.ok(combo.longBars(prices,symbol,'2024-10-01').at(-1).date<='2024-10-01');
    const source=combo.tape(JSON.parse(fs.readFileSync(path.join(site,symbol+'.json'),'utf8')),symbol);
    const result=combo.run(paper,timeline.aggregate(bars,'d'),source.start>'2017-01-01'?source.start:'2017-01-01',
      {...fees,capital:1e6,fee:3,slip:5},{keys:Object.keys(combo.names)},source,symbol);
    if(symbol==='sz399006'){
      assert.deepEqual(result.trades.map(t=>t.day),['2024-09-26','2024-12-17']);
      assert.ok(Math.abs(result.performance-.338318717476)<1e-10);
      assert.equal(result.variants[0].performance,result.performance);
    }
    if(['sh000016','sh000688','sh000905','sz399001'].includes(symbol))
      assert.equal(result.diagnostics.unknown,result.diagnostics.days);
  }
});
