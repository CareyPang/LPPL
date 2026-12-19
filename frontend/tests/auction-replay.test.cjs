const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const view = require('../app/auction-replay.js');
const day = '2000-01-04';
const stamp = time => day + 'T' + time + '+08:00';
const keys = ['Auction_Spoof_Drop','Auction_Commit_Slope','Auction_Burn_Ratio','OBI_0925'];
function sample(overrides = {}) {
  const row = {code:'000002',name:'测试甲', book_time:stamp('09:25:00'), book_received:stamp('09:25:05'),
    Auction_Spoof_Drop:0, Auction_Commit_Slope:-.021, Auction_Burn_Ratio:.005, OBI_0925:.3855, missing:[], ...overrides};
  return {
    schema:'ortho.auction.v1', trade_date:day, asof:stamp('09:25:05'), generated_at:stamp('09:35:01.112'),
    phase:'morning', source:'qq', universe_count:2, coverage_count:1, complete_count:1,
    factor_counts:Object.fromEntries(keys.map(k => [k, 1])),
    stocks:[row,{code:'000001',name:'测试乙',book_time:null,book_received:null,missing:keys}],
  };
}
test('auction replay uses the shared data adapter, with no uploads or persistent local state', () => {
  const s = fs.readFileSync(path.join(__dirname, '../app/auction-replay.js'), 'utf8');
  assert.match(s,/api\.fetchResult\(path\)/);
  assert.match(s,/market\/auction_latest\.json/);
  assert.doesNotMatch(s,/fetch\(|XMLHttpRequest|localStorage|sessionStorage|sendBeacon|WebSocket|location\.href/);
  const html = fs.readFileSync(path.join(__dirname, '../market.html'), 'utf8');
  assert.match(html,/id="s-auction"/);
  assert.match(html,/id="auction-replay" data-ai-exclude/);
});
test('expired dates are explicit, null and zero stay distinct, private fields and markup never render', () => {
  const s = view.parse(sample({name:'<script>hi</script>',private:'private-pool'}));
  assert.equal(s.covered, 1);
  assert.equal(s.complete, 1);
  assert.equal(s.mismatch, false);
  const html = view.render(s.stocks) + view.summary(s);
  assert.match(html,/历史归档/);
  assert.match(html,/缺数/);
  assert.match(html,/0\.00%/);
  assert.match(html,/38\.55%/);
  assert.doesNotMatch(html,/NaN|undefined|<script>|private-pool/);
  assert.equal(view.select(s.stocks,'乙','all','code')[0].code, '000001');
  assert.equal(view.select(s.stocks,'','partial','code').length, 1);
  assert.equal(view.select(s.stocks,'','full','code').length, 1);
  assert.equal(view.select(s.stocks,'','unstamped','code').length, 1);
  assert.equal(view.select(s.stocks,'','all','Auction_Commit_Slope')[0].code,'000002');
});
test('ignore late or unclocked books, including microsecond overruns, and retain the independent drop observation', () => {
  for (const invalid of [{book_time:null}, {book_received:null}, {book_time:stamp('09:24:59.999999')},
    {book_time:stamp('09:25:04'),book_received:stamp('09:25:03')},
    {book_received:stamp('09:25:05.000001')}, {book_received:'1999-12-28T09:25:02+08:00'},
    {book_time:'2000-01-04T09:25:03Z'}]) {
    const s = view.parse(sample(invalid));
    assert.equal(s.complete, 0);
    assert.equal(s.covered, 1);
    assert.equal(s.stocks[0].count, 1);
    assert.ok(s.stocks[0].reason);
    assert.equal(s.stocks[0].Auction_Spoof_Drop, 0);
    assert.equal(s.stocks[0].OBI_0925, null);
    assert.ok(s.mismatch);
  }
});
test('wrong dates, duplicate rows, unknown versions and synthetic published data fail closed', () => {
  const a = sample();
  for (const invalid of [{trade_date:'2000-02-30'},{generated_at:stamp('09:24:58')},
    {schema:'ortho.auction.v2'},{asof:stamp('09:25:06')},{universe_count:320},
    {stocks:[a.stocks[0],a.stocks[0]]},{synthetic:true}]) assert.throws(() => view.parse({...a,...invalid}));
  assert.match(view.summary(view.parse({...a,synthetic:true},true)),/合成测试/);
  const d = view.parse(sample({OBI_0925:1.05,Auction_Burn_Ratio:-1,Auction_Commit_Slope:'0.5'}));
  assert.equal(d.stocks[0].count,1);
  assert.throws(() => view.parse(a,false,Date.parse(stamp('09:34:00'))));
});
