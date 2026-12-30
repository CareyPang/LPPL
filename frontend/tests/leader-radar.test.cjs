const {test} = require('node:test');
const assert = require('node:assert/strict');
const {framesOf,shortlist,initial,timing,money,detail,rotation,rotationMatrix,overview} = require('../app/leader-radar.js');

const asof='2026-12-18';
function group(name, net, up=2) {
  return {name,kind:'theme',up,high:2,broken:0,stage:'发酵',down:0,flow:{net},
    roles:[{code:'000001',roles:['高度龙'],rank:1,later:1}],heights:['000001'],prior:[],ladder:[[2,1],[1,1]]};
}
function make(t) {
  return {asof,captured_at:asof+'T'+t+':00+08:00',source:'S',market:{up:{count:4},down:{count:1},broken:1},
    groups:[group('甲',null,4),group('乙',-4,2),group('丙',7,3)],
    stocks:{'000001':{name:'<b>银行</b>',streak:2,net:null,amount:213456789}}};
}
test('frame order, stale dates, playback and missing schema are separate states',()=>{
  const a=make('09:48'), b=make('14:46');
  assert.deepEqual(framesOf({asof,schema:1,frames:[b,{...b,asof:'x'},a,a,null]}),[a,b]);
  assert.deepEqual(framesOf({asof,schema:2,frames:[b]}),[]);
  assert.equal(timing(a,false,Date.parse(asof+'T02:25Z')),'更新滞后');
  assert.equal(timing(a,true),'历史回看');
  assert.equal(timing(b,false,Date.parse('2026-12-19T02:00Z')),'旧快照');
});
test('money rankings retain missing vs zero and sort real outflows first',()=>{
  const f=make('09:48'), s=initial();
  assert.equal(shortlist(f,s)[0].name,'甲');
  assert.equal(shortlist(f,{...s,sort:'net'})[0].name,'丙');
  assert.deepEqual(shortlist(f,{...s,sort:'out'}).map(g=>g.name),['乙','丙','甲']);
  assert.equal(shortlist(f,{...s,swap:true}).length,0);
  assert.equal(shortlist(f,{...s,query:'银行'}).length,3);
  assert.equal(shortlist(f,{...s,query:'000002'}).length,0);
  assert.equal(money(null),'缺数');
  assert.equal(money(0),'0.00亿');
});
test('render only supplied evidence; labels stay escaped and links use six digits',()=>{
  const f=make('09:48'), g=f.groups[0];
  g.name='<img src=x>'; g.stage='<script>'; g.change={old_name:'甲',new_name:'乙',state:'挑战',at:f.captured_at,since:f.captured_at};
  const html=detail(f,g,[f])+rotation(f,initial(),[g],g)+overview(f);
  assert.doesNotMatch(html,/<img|<script|<b>银行|NaN|undefined/);
  assert.match(html,/stock\.html\?code=000001/);
  assert.match(html,/挑战/);
  assert.match(html,/缺数/);
  assert.doesNotMatch(html,/三板龙/);
});
test('rotationMatrix highlights multi-day rising and fading themes side by side',()=>{
  const f=make('14:46');
  f.groups=[
    {...group('网安信创',9e8,10), prior:[['2026-12-15',1],['2026-12-16',2],['2026-12-17',3]]},
    {...group('老消费线',-5e8,1), prior:[['2026-12-15',8],['2026-12-16',7],['2026-12-17',6]]},
  ];
  const html=rotationMatrix(f,initial(),f.groups,f.groups[0]);
  assert.match(html,/近 4 日题材轮动热力矩阵/);
  assert.match(html,/今日崛起：.*网安信创（\+7）/);
  assert.match(html,/明显退潮：.*老消费线（-5）/);
  assert.match(html,/↗ 加速崛起/);
  assert.match(html,/↘ 明显退潮/);
  assert.match(html,/data-pick="网安信创"/);
  assert.doesNotMatch(html,/<b>银行|NaN|undefined/);
});
test('framesOf and timing accept valid overnight backfill frames while rejecting corrupt cross-day frames',()=>{
  const a=make('14:46');
  const bf={...make('01:45'),captured_at:'2026-12-19T01:45:00+08:00',backfill:true};
  const badUnflagged={...make('01:45'),captured_at:'2026-12-19T01:45:00+08:00'};
  const badLate={...make('09:20'),captured_at:'2026-12-19T09:20:00+08:00',backfill:true};
  assert.deepEqual(framesOf({asof,schema:1,frames:[bf,badUnflagged,badLate,a]}),[a,bf]);
  assert.equal(timing(bf,false,Date.parse('2026-12-19T08:30:00+08:00')),'盘后补采');
  assert.equal(timing(bf,false,Date.parse('2026-12-19T09:35:00+08:00')),'旧快照');
  assert.equal(timing(bf,true,Date.parse('2026-12-19T08:30:00+08:00')),'历史回看');
});
