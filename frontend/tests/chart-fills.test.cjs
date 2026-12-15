'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const Chart = require('../app/lppl-chart.js');
const {simulate} = require('../app/chart-paper.js');

const bars = ['2026-01-02','2026-01-05','2026-01-06','2026-01-07'].map((date,i) =>
  ({date,open:10+i,high:12+i,low:9+i,close:11+i}));
const events = [{date:bars[2].date,label:'事件'}];
const payload = {bars,events,replay:true,frequency:'d'};
const {trades,pending} = simulate(bars,[{day:bars[0].date,side:'buy',pct:100},
  {day:bars[1].date,side:'sell',pct:100},{day:bars[3].date,side:'buy',pct:100}],
  {capital:10000,fee:0,slip:0,tax:0,minimum:0,lot:1});

function fixture(t) {
  const noop = () => {};
  const plugins = new Set();
  let resize, spacing = 16;
  const axis = {
    setVisibleLogicalRange:noop,fitContent:noop,options:() => ({barSpacing:spacing}),
    subscribeVisibleLogicalRangeChange:fn => {resize = fn;},
    unsubscribeVisibleLogicalRangeChange:fn => {assert.equal(fn,resize);resize = null;},
  };
  const chart = {
    addSeries:() => ({applyOptions:noop,setData:noop,attachPrimitive:noop,detachPrimitive:noop}),
    panes:() => [],timeScale:() => axis,applyOptions:noop,remove:noop,
    subscribeCrosshairMove:noop,unsubscribeCrosshairMove:noop,
  };
  const old = global.LPPLLwc;
  t.after(() => {global.LPPLLwc = old;});
  global.LPPLLwc = {
    Accessibility:{addAccessibilityPlugin:noop},VerticalLine:{VerticalLine:class {}},
    LightweightCharts:{CrosshairMode:{Normal:0},createChart:() => chart,
      createSeriesMarkers(_,markers) {
        const handle = {markers,setMarkers(next) {this.markers = next;},detach() {plugins.delete(this);}};
        plugins.add(handle);
        return handle;
      }},
  };
  return {adapter:Chart.mount({clientHeight:500}),markers:() => [...plugins].flatMap(p => p.markers),
    zoom:value => {spacing = value;resize?.();}};
}

test('fills use execution candles, reject orders and invalid trades, and stack with existing events', t => {
  const {adapter,markers} = fixture(t);
  const [buy,sell] = trades;
  adapter.setData(payload);
  adapter.setPaperFills([null,pending,sell,buy,{...buy,error:'取消'},{...buy,qty:0},
    {...buy,qty:-5},{...buy,price:Infinity},{...buy,side:'other'},
    {...buy,day:'2026-01-04'},{...buy,decision:buy.day},{...sell,day:'2026-01-08'}]);
  assert.deepEqual(markers().map(m => [m.time,m.text,m.position,m.shape]),[
    [bars[1].date,'B','belowBar','arrowUp'],[bars[2].date,'S','aboveBar','arrowDown'],
    [bars[2].date,'事件','aboveBar','circle'],
  ]);
  adapter.setPaperFills(trades);
  assert.equal(markers().length,3);
  assert.equal(adapter.paperFillLabel(buy.day),'模拟 B 买入 909 × 11');
  assert.equal(adapter.paperFillLabel(sell.day),'模拟 S 卖出 909 × 12');
  assert.equal(adapter.paperFillLabel(pending.day),'');
  adapter.setPaperFills([]);
  assert.equal(adapter.paperFillLabel(buy.day),'');
  assert.deepEqual(markers().map(m => m.text),['事件']);
  adapter.destroy();
});

test('rewind, daily exit, weekly, monthly, intraday, close-only and destruction cannot leak fills', t => {
  const {adapter,markers} = fixture(t);
  adapter.setData(payload);
  adapter.setPaperFills(trades);
  adapter.setData({bars:bars.slice(0,2),replay:true});
  adapter.setPaperFills(trades);
  assert.deepEqual(markers().map(m => m.text),['B']);
  adapter.setData({...payload,asof:bars[1].date,events:[]});
  adapter.setPaperFills(trades);
  assert.deepEqual(markers().map(m => m.text),['B']);
  for (const change of [{replay:false},{frequency:'w'},{frequency:'m'},
    {schema:'kline_obv.v1',bars:[]},{bars:bars.map(({date,close}) => ({date,close}))}]) {
    adapter.setData({...payload,events:[],...change});
    adapter.setPaperFills(trades);
    assert.deepEqual(markers(),[]);
  }
  adapter.setData(payload);
  adapter.setPaperFills(trades);
  adapter.destroy();
  adapter.setPaperFills(trades);
  assert.deepEqual(markers(),[]);
  assert.equal(adapter.paperFillLabel(trades[0].day),'');
});

test('tight spacing retains every arrow and recovers letters with zoom', t => {
  const {adapter,markers,zoom} = fixture(t);
  adapter.setData({...payload,events:[]});
  adapter.setPaperFills([trades[0],{...trades[1],side:'buy'}]);
  zoom(4);
  assert.deepEqual(markers().map(m => m.shape),['arrowUp','arrowUp']);
  assert.deepEqual(markers().map(m => m.text),['B','']);
  zoom(16);
  assert.deepEqual(markers().map(m => m.text),['B','B']);
  adapter.destroy();
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('bundled LWC paints B/S on desktop and mobile, then removes only fills', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE,headless:true});
  t.after(() => browser.close());
  for (const width of [1440,390]) {
    const page = await browser.newPage({viewport:{width,height:740}});
    const errors = [];
    page.on('pageerror',e => errors.push(e.message));
    await page.route('**/*',r => r.abort());
    await page.setContent('<div id="host" style="height:500px"></div>');
    for (const s of ['app/trading-days.js','app/top-clusters.js','vendor/lppl-lwc/1/lppl-lwc.js','app/lppl-chart.js']) {
      await page.addScriptTag({path:path.resolve(__dirname,'..',s)});
    }
    const result = await page.evaluate(async ({payload,trades}) => {
      const adapter = LPPLChart.mount(document.querySelector('#host'));
      const canvas = CanvasRenderingContext2D.prototype;
      const fillText = canvas.fillText;
      const painted = new Set();
      canvas.fillText = function (text,...args) {painted.add(text);return fillText.call(this,text,...args);};
      async function draw(list) {
        painted.clear();
        adapter.setPaperFills(list);
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        return ['B','S','事件'].filter(v => painted.has(v));
      }
      adapter.setData(payload);
      const shown = await draw(trades), cleared = await draw([]);
      adapter.destroy();
      return {shown,cleared};
    },{payload,trades});
    assert.deepEqual(errors,[]);
    assert.deepEqual(result,{shown:['B','S','事件'],cleared:['事件']});
    await page.close();
  }
});
