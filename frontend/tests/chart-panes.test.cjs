const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const base = path.resolve(__dirname,'..');
const html = fs.readFileSync(path.join(base,'chart.html'),'utf8');
const fixture = file => JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures',file),'utf8'));

test('template controls belong to the chart and do not replace its period controls', () => {
  assert.match(html,/id="studio-presets"/);
  assert.match(html,/app\/chart-panes\.css/);
  assert.equal((html.match(/data-panel="(volume|macd|rsi|kdj|atr|obv)"/g) || []).length,6);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('native OBV, multi-pane layout, templates and replay on LWC', async t => {
  const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({ executablePath:process.env.LPPL_BROWSER_EXECUTABLE,headless:true });
  t.after(() => browser.close());
  const scripts = ['app/trading-days.js','app/top-clusters.js','vendor/lppl-lwc/1/lppl-lwc.js',
    'app/lppl-chart.js','app/chart-tools.js','app/chart-indicators.js','app/chart-studio.js'];
  const daily = fixture('stock_600519_market.json').price;
  const minute = fixture('stock_600519_kline_30.json');
  for (const width of [1440,390]) {
    const page = await browser.newPage({ viewport:{ width,height:900 } });
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror',e => errors.push(e.message));
    await page.route('**/*',route => {
      const name = new URL(route.request().url()).pathname;
      if (name === '/chart.html') return route.fulfill({contentType:'text/html',
        body:html.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi,'')});
      const file = path.resolve(base,'.'+name);
      if (file.startsWith(base+path.sep) && name.endsWith('.css') && fs.existsSync(file)) return route.fulfill({path:file});
      return route.fulfill({status:404,body:''});
    });
    const attach = async () => {
      await page.goto('http://localhost/chart.html');
      for (const file of scripts) await page.addScriptTag({path:path.join(base,file)});
      await page.evaluate(({daily,minute}) => {
        // The isolated adapter harness excludes the mobile evidence drawer controller.
        document.querySelector('#evidence-panel').remove();
        const adapter = window.adapter = LPPLChart.mount(document.querySelector('#chart-host'));
        window.chart = adapter.drawingTarget().chart;
        window.native = chart.panes()[2].getSeries()[0];
        window.daily = daily;
        window.minute = minute;
        ChartStudio.attach(adapter,() => {});
        adapter.setData({bars:daily});
      },{ daily,minute });
    };
    const layout = () => page.evaluate(() => chart.panes().map(p => p.getSeries().filter(s => s.options().visible).length));
    await attach();
    await page.click('[data-range="60"]');
    await page.waitForTimeout(70);
    const range = await page.evaluate(() => adapter.getVisibleRange());
    await page.click('#studio-multi');
    await page.click('[data-panel=macd]');
    await page.click('[data-panel=rsi]');
    await page.click('[data-panel=kdj]');
    assert.match(await page.textContent('#studio-feedback'), /三个/);
    assert.deepEqual((await layout()).slice(1),[1,3,1]);
    await page.waitForSelector('#chart-host [data-study-name="RSI"]', {state:'attached'});
    assert.deepEqual(await page.locator('#chart-host [data-study-name]').evaluateAll(
      nodes => nodes.map(el => el.dataset.studyName)), ['成交量','MACD','RSI']);
    const after = await page.evaluate(() => adapter.getVisibleRange());
    assert.ok(Math.abs(after.from-range.from)<0.2 && Math.abs(after.to-range.to)<0.2);
    await page.click('#studio-settings');
    await page.fill('input[name=rsiPeriod]','7');
    await page.click('#study-dialog button[type=submit]');
    await page.click('#studio-templates');
    await page.fill('#studio-template-name','<b>我的模板</b>');
    await page.click('#template-save button');
    assert.equal(await page.locator('#template-saved b').count(),0);
    assert.ok(await page.evaluate(() => document.querySelector('#studio-template-dialog').scrollWidth <=
      document.querySelector('#studio-template-dialog').clientWidth));
    await page.click('#template-presets button');
    assert.deepEqual((await layout()).slice(1),[1,0]);
    await attach();
    await page.click('#studio-templates');
    await page.click('#template-saved button:first-child');
    assert.match(await page.textContent('#studio-sub-values'), /RSI 7/);
    await page.evaluate(() => adapter.setData(minute));
    assert.ok(await page.evaluate(() => chart.panes()[2].getSeries().includes(native) && native.options().visible));
    assert.equal(await page.locator('[data-panel=obv]').isDisabled(),true);
    assert.equal((await page.textContent('#studio-sub-values')).match(/OBV/g).length,1);
    await page.evaluate(() => {
      for (const n of [44,48,61,64]) adapter.setData({bars:daily.slice(0,n)});
    });
    assert.deepEqual((await layout()).slice(1),[1,3,1]);
    assert.ok(await page.evaluate(() => chart.panes()[3].getSeries()[0].data().at(-1).time === daily[63].date));
    await page.locator('#chart-host').scrollIntoViewIfNeeded();
    await page.evaluate(() => chart.timeScale().fitContent());
    await page.waitForTimeout(70);
    // Move through all three lower panes. Date and RSI must refer to the same
    // candle even after shortening and extending the replay history.
    for (const slot of [1,2,3]) {
      const point = await page.evaluate(slot => {
        const index = 40 + slot * 3;
        const date = daily[index].date;
        const rect = chart.panes()[slot].getHTMLElement().getBoundingClientRect();
        const value = ChartIndicators.calculate(daily.slice(0,index+1),{rsiPeriod:7}).rsi[index];
        return { x:rect.left + chart.timeScale().timeToCoordinate(date), y:rect.top+rect.height/2,
          date, rsi:value.toFixed(value && value < 10 ? 3 : 2) };
      },slot);
      await page.mouse.move(point.x,point.y);
      await page.waitForFunction(date => document.querySelector('#studio-ohlc').textContent.includes(date),point.date);
      assert.ok((await page.textContent('#studio-sub-values')).includes('RSI 7 '+point.rsi));
    }
    await page.click('[data-panel=volume]');
    assert.deepEqual((await layout()).slice(1),[3,1]);
    assert.equal(await page.evaluate(() => chart.panes()[1].getSeries()[0].options().priceFormat.type),'price');
    await page.click('#studio-multi');
    assert.deepEqual((await layout()).slice(1),[3,0]);
    await page.click('#studio-templates');
    await page.click('#template-saved button:last-child');
    await page.click('#template-saved button:last-child');
    assert.equal(await page.locator('#template-saved button').count(),0);
    assert.deepEqual(errors,[]);
    await page.close();
  }
});
