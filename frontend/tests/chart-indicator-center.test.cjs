const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const site = path.resolve(__dirname,'..');

test('indicator center keeps preferences separate from templates and analytics', () => {
  const studio = fs.readFileSync(path.join(site,'app/chart-studio.js'),'utf8');
  assert.match(studio,/lppl\.chart\.favorites\.v1/);
  assert.match(studio,/lppl\.chart\.templates\.v1/);
  assert.doesNotMatch(studio,/\bfetch\(|\.postMessage\(|\.loadMarket\(|\.createChart\(/);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('indicator search, favorites, ordering, cancel and template restore on the chart', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE,headless:true});
  t.after(() => browser.close());
  for (const width of [1440,390]) {
    const page = await browser.newPage({viewport:{width,height:900},reducedMotion:'reduce'});
    const errors = [];
    page.setDefaultTimeout(5500);
    page.on('pageerror',e => errors.push(e.message));
    await page.route('**/*',route => {
      const url = new URL(route.request().url()), name = url.pathname;
      const fixture = {'/market':'stock_600519_market.json','/lab/mock/data/stock/600519.json':'stock_600519.json',
        '/kline':'stock_600519_kline_30.json'}[name];
      if (fixture) return route.fulfill({path:path.join(__dirname,'fixtures',fixture),contentType:'application/json',
        headers:{'access-control-allow-origin':'*'}});
      const file = path.resolve(site,'.'+name);
      if (name === '/app/lppl-chart.js') return route.fulfill({contentType:'text/javascript',
        body:fs.readFileSync(file,'utf8')+
          '\nconst mountChart=LPPLChart.mount;LPPLChart.mount=(...args)=>window.testChart=mountChart(...args);'});
      if (url.origin === 'http://localhost' && file.startsWith(site+path.sep) && fs.existsSync(file) &&
          fs.statSync(file).isFile()) return route.fulfill({path:file});
      return route.fulfill({status:404,body:'{}',contentType:'application/json'});
    });
    const load = async () => {
      await page.goto('http://localhost/chart.html?kind=stock&code=600519');
      await page.waitForSelector('#chart-page[data-loaded="true"] #studio-ohlc span');
    };
    const action = (id,k) => page.locator('[data-indicator="'+id+'"] [data-action="'+k+'"]');
    const open = () => page.click('#studio-settings');
    const apply = () => page.click('#study-dialog button[type=submit]');
    const order = () => page.evaluate(() => [...document.querySelectorAll('#studio-sub-values .pane-reading')].map(
      e => e.textContent.split(' ')[0]));
    const visibleSeries = () => page.evaluate(() => testChart.drawingTarget().chart.panes().slice(1)
      .map(p => p.getSeries().filter(s => s.options().visible).length));
    await load();
    await page.evaluate(() => localStorage.setItem('lppl.chart.favorites.v1','["fake",null,123]'));
    await open();
    await page.fill('#indicator-search','布林带');
    assert.equal(await page.locator('[data-indicator]').count(),1);
    await action('boll','favorite').click();
    await action('boll','show').click();
    await page.fill('#indicator-search','mAcD');
    await action('macd','show').click();
    await page.fill('#indicator-search','');
    await action('rsi','show').click();
    await action('atr','show').click();
    assert.match(await page.textContent('#indicator-hint'),/副图已满/);
    if (width === 1440) {
      await page.locator('[data-indicator="macd"]').dragTo(page.locator('[data-indicator="volume"]'));
    } else {
      await action('macd','up').click();
    }
    await action('boll','up').click();
    await action('rsi','params').click();
    assert.equal(await page.evaluate(() => document.activeElement.name),'rsiPeriod');
    await page.fill('input[name=rsiPeriod]','6');
    assert.ok(await page.evaluate(() => [...document.querySelectorAll('#study-dialog,#indicator-center,#indicator-list')]
      .every(el => el.scrollWidth <= el.clientWidth+1)));
    await apply();
    assert.deepEqual(await order(),['MACD','成交量','RSI']);
    assert.deepEqual(await visibleSeries(),[3,1,1]);
    assert.match(await page.textContent('#studio-values'),/^上轨/);
    assert.match(await page.textContent('#studio-sub-values'),/RSI 6/);
    assert.ok(await page.evaluate(() => {
      const p = testChart.drawingTarget().chart.panes();
      const initial = p[1].getSeries()[0].data(), reordered = p[2].getSeries().find(s => s.options().visible).data();
      return JSON.stringify(initial) === JSON.stringify(reordered);
    }));
    await page.click('#studio-templates');
    await page.fill('#studio-template-name','量价');
    await page.click('#template-save button');
    await page.click('#template-close');
    await load();
    await open();
    await page.click('[data-filter=favorites]');
    assert.deepEqual(await page.locator('[data-indicator]').evaluateAll(rows => rows.map(r => r.dataset.indicator)),['boll']);
    await action('boll','show').click();
    await page.keyboard.press('Escape');
    assert.match(await page.textContent('#studio-values'),/^上轨/);
    await open();
    await page.click('[data-filter=shown]');
    for (const id of ['volume','macd','rsi','ma','boll']) await action(id,'show').click();
    await apply();
    assert.deepEqual(await order(),[]);
    assert.deepEqual(await visibleSeries(),[0,0]);
    await page.click('#studio-templates');
    await page.click('#template-saved button:first-child');
    assert.deepEqual(await order(),['MACD','成交量','RSI']);
    await page.click('[data-period="30"]');
    await page.waitForSelector('#obv-caption');
    await open();
    assert.ok(await action('obv','show').isDisabled());
    await action('volume','up').click();
    await apply();
    assert.deepEqual(await order(),['成交量','OBV','MACD']);
    await page.click('[data-period=d]');
    assert.deepEqual(await order(),['MACD','成交量','RSI']);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
    assert.deepEqual(errors,[]);
    await page.close();
  }
});
