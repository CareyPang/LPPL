'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const pro = require('../app/chart-drawing.js');

test('snap index uses only observed extremes with no close fallback, and skips future whitespace', () => {
  const bars = pro.barIndex([
    {time:'2025-01-01',high:11,low:7,open:10,close:8},
    {time:{year:2025,month:1,day:2},close:9},
    {time:'2025-01-03'}, {time:1736013700,high:22,low:15,close:18}
  ]);
  assert.deepEqual(bars.get(Date.parse('2025-01-01')/1000).values,[11,7]);
  assert.deepEqual(bars.get(Date.parse('2025-01-02')/1000).values,[]);
  assert.equal(bars.has(Date.parse('2025-01-03')/1000), false);
  assert.deepEqual(bars.get(1736013700).values,[22,15]);
});

test('temporary ruler reports directional percent from the first price and stays out of storage', () => {
  assert.equal(pro.priceChange(120,150), '+30.00 (+25.00%)');
  assert.equal(pro.priceChange(150,120), '-30.00 (-20.00%)');
  assert.equal(pro.priceChange(0,150), '价差不可用');
  assert.deepEqual(pro.wrapStorage([{kind:'date-and-price-range',id:'temporary'}]).items, []);
});

test('style edits keep anchors and level metadata without mutating snapshots', () => {
  const fib = {kind:'fib-retracement', points:[{price:100}],style:{levels:[{coeff:.5,visible:true}]}};
  const paint = pro.paint(fib,{width:3,color:'#123456',lineStyle:'dotted'});
  assert.deepEqual(paint.style.levels[0],{coeff:.5,visible:true,color:'#123456',width:3,style:'dotted'});
  assert.equal(paint.style.width,3);
  assert.deepEqual(paint.points,fib.points);
  assert.equal(fib.style.levels[0].color,undefined);
  assert.equal(pro.paint({kind:'text'},{fontSize:24,color:'#123456'}).style.textColor,'#123456');
  assert.equal(pro.paint({kind:'rectangle'},{color:'#123456'}).style.backgroundColor,'#123456');
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('real chart snap, measurement, edit, undo, local reload and replay isolation', async t => {
  const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE,headless:true});
  t.after(() => browser.close());
  const base = path.resolve(__dirname,'..'), origin = 'http://127.0.0.1:8876';
  for (const width of [1440,390]) {
    const page = await browser.newPage({viewport:{width,height:900}, serviceWorkers:'block'});
    const errors = [];
    page.setDefaultTimeout(4500);
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url()), name = url.pathname;
      const headers = {'access-control-allow-origin':'*'};
      const fixture = {'/market':'stock_600519_market.json','/lab/mock/data/stock/600519.json':'stock_600519.json'}[name];
      if (fixture) return route.fulfill({path:path.join(__dirname,'fixtures',fixture),contentType:'application/json',headers});
      const file = path.resolve(base, '.' + name);
      if (url.origin !== origin || !file.startsWith(base + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile())
        return route.fulfill({status:404,body:'{}',headers});
      if (name === '/app/lppl-chart.js') return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(file,'utf8') +
        '\nconst originalMount=LPPLChart.mount; LPPLChart.mount=(...args)=>window.qaChart=originalMount(...args);'});
      return route.fulfill({path:file});
    });
    const settle = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const open = async () => {
      await page.waitForSelector('#chart-page[data-loaded="true"]');
      await page.click('#chart-fullscreen');
      await page.waitForSelector('[data-drawing-snap]:enabled');
      await settle();
    };
    const saved = () => page.evaluate(() => {
      const key = Object.keys(localStorage).find(k => k.startsWith('lppl.drawings.v1:'));
      return key ? JSON.parse(localStorage[key]).items.map(x => x.drawing) : [];
    });
    await page.goto(origin + '/chart.html?kind=stock&code=600519');
    await open();
    assert.equal(await page.locator('[data-drawing-tool]').count(), 5);
    // High/low magnet snap is enabled by default; verify toggle off -> on persists.
    assert.equal(await page.getAttribute('[data-drawing-snap]','aria-pressed'),'true');
    await page.click('[data-drawing-snap]');
    assert.equal(await page.getAttribute('[data-drawing-snap]','aria-pressed'),'false');
    await page.click('[data-drawing-snap]');
    assert.equal(await page.getAttribute('[data-drawing-snap]','aria-pressed'),'true');
    const host = page.locator('#chart-host');
    const point = async (at, field) => page.evaluate(([at,field]) => {
      const {chart,series} = qaChart.drawingTarget();
      const rows = series.data().filter(b => b.low > 0 && b.high > b.low);
      const view = chart.timeScale().getVisibleLogicalRange();
      const index = Math.min(rows.length-1, Math.max(0, Math.round(view.from + (view.to-view.from)*at)));
      const bar = rows[index];
      const x = chart.timeScale().timeToCoordinate(bar.time);
      const high = series.priceToCoordinate(bar.high), low = series.priceToCoordinate(bar.low);
      return {x, y:field === 'high' ? high - 4 : low + 4, price:bar[field]};
    }, [at,field]);
    await page.click('[data-drawing-tool="horizontal-line"]');
    const high = await point(.34, 'high');
    await host.click({position:{x:high.x,y:high.y}});
    await settle();
    const initial = await saved();
    assert.equal(initial.length,1);
    assert.equal(initial[0].points[0].price,high.price);
    await page.click('[data-drawing-properties]');
    assert.match(await page.innerText('.drawing-properties h3'), /选中/);
    await page.click('[data-swatch="#075ca8"]');
    await page.selectOption('.drawing-properties [name="width"]','4');
    await page.selectOption('.drawing-properties [name="lineStyle"]','dashed');
    await page.click('.drawing-properties [type=submit]');
    const changed = (await saved())[0];
    assert.equal(changed.style.color,'#075ca8');
    assert.equal(changed.style.width,4);
    assert.equal(changed.style.lineStyle,'dashed');
    await page.click('[data-drawing-undo]');
    assert.deepEqual(await saved(), initial);
    await page.click('[data-drawing-measure]');
    const first = await point(.18,'low'), second = await point(.76,'high');
    for (const p of [first,second]) await host.click({position:{x:p.x,y:p.y}});
    assert.ok((await page.innerText('[data-drawing-status]')).includes(pro.priceChange(first.price,second.price)));
    assert.equal((await saved()).length,1);
    assert.ok(await page.locator('#drawing-toolbar').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
    await page.click('[data-drawing-measure]');
    await page.click('[data-drawing-properties]');
    await page.click('[data-swatch="#16324a"]');
    await page.click('.drawing-properties [type=submit]');
    await page.click('[data-drawing-tool="horizontal-line"]');
    await host.click({position:{x:first.x,y:first.y}});
    assert.equal((await saved()).at(-1).style.color,'#16324a');
    await page.reload();
    await open();
    assert.equal((await saved()).at(-1).style.color,'#16324a');
    assert.equal(await page.getAttribute('[data-drawing-snap]','aria-pressed'),'true');
    await page.click('#studio-replay');
    assert.equal(await page.isVisible('#drawing-toolbar'),false);
    await page.click('#timeline-exit');
    assert.equal(await page.isVisible('#drawing-toolbar'),true);
    assert.equal((await saved()).length,2);
    assert.deepEqual(errors,[]);
    await page.close();
  }
});
