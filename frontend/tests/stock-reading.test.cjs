'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const front = path.resolve(__dirname, '..');

test('stock detail keeps a single conclusion, direct links and a native disclosure', () => {
  const html = fs.readFileSync(path.join(front,'stock.html'),'utf8');
  for (const id of ['stock-first','stock-first-chart','stock-proof','stock-conclusion','market-panel']) {
    assert.equal(html.split('id="' + id + '"').length, 2, id);
  }
  assert.match(html,/href="#stock-proof"/);
  assert.match(html,/href="app\/stock-reading\.css"/);
  assert.doesNotMatch(html,/fonts\.googleapis\.com/);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('offline stock directory, reading order and keyboard return', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({headless:true,executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(() => browser.close());
  const origin = 'http://localhost';
  const fixtures = path.join(__dirname,'fixtures');
  const responses = new Map([
    ['/lab/mock/data/catalog.json',path.join(front,'../web/mock/data/catalog.json')],
    ['/lab/mock/data/stock/600519.json',path.join(fixtures,'stock_600519_latest.json')],
    ['/market',path.join(fixtures,'stock_600519_market.json')]
  ]);
  const errors = [];
  const page = await browser.newPage({viewport:{width:390,height:844},reducedMotion:'reduce'});
  page.on('pageerror', error => errors.push(error.message));
  page.setDefaultTimeout(7000);
  await page.route('**/*',route=>{
    const url = new URL(route.request().url());
    const headers = {'access-control-allow-origin':'*'};
    const file = path.resolve(front, '.' + url.pathname);
    if (responses.has(url.pathname)) return route.fulfill({path:responses.get(url.pathname),headers,contentType:'application/json'});
    if (url.origin === origin && file.startsWith(front+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile())
      return route.fulfill({path:file});
    return route.fulfill({status:404,body:'{}',headers});
  });
  await page.goto(origin+'/stock.html');
  await page.click('button[data-f="type"][data-v="stock"]');
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.v),'stock');
  await page.fill('.cat-q','贵州茅台');
  await page.getByRole('button',{name:'加入自选 贵州茅台'}).click();
  assert.equal(await page.evaluate(()=>document.activeElement.getAttribute('aria-pressed')),'true');
  await page.getByRole('table',{name:'标的列表'}).getByRole('link',{name:'贵州茅台'}).click();
  await page.waitForSelector('#market-plot');
  await page.waitForSelector('#stock-first-chart');
  assert.equal(await page.getAttribute('#stock-first-chart','href'),await page.getAttribute('#sh-chart','href'));
  const comboHref=new URL(await page.getAttribute('#stock-combo-chart','href'),page.url());
  assert.equal(comboHref.searchParams.get('kind'),'stock');
  assert.equal(comboHref.hash,'#combo');
  assert.equal(comboHref.searchParams.get('code'),new URL(await page.getAttribute('#sh-chart','href'),page.url()).searchParams.get('code'));
  assert.equal(await page.isVisible('#stock-stance'),false);
  assert.equal(await page.locator('#stock-conclusion-lines .stock-conclusion-row').count(),3);
  await page.click('.stock-context summary');
  assert.equal(await page.isVisible('#stock-stance'),true);
  await page.click('.stock-context summary');
  await page.click('#menu-scale summary');
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(()=>document.activeElement.closest('details')?.id),'menu-scale');
  assert.equal(await page.isVisible('#stock-scales'),false);
  await page.click('.stock-proof-link');
  assert.ok((await page.locator('#stock-proof').boundingBox()).y >= (await page.locator('header.odn').boundingBox()).height);
  for (const width of [320,390,1366]) {
    await page.setViewportSize({width,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'overflow at '+width);
  }
  assert.deepEqual(errors,[]);
});
