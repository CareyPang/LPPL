'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const root = path.resolve(__dirname, '..');
test('every page mounting global navigation also includes its shared watch and focus styles',()=>{
  for (const file of fs.readdirSync(root).filter(name=>name.endsWith('.html'))) {
    const html=fs.readFileSync(path.join(root,file),'utf8');
    if(html.includes('app/od-nav.js'))assert.equal(html.split('app/observatory-ui.css').length-1,1,file);
  }
});
test('watch quote path never treats adjusted model history as a stock quote',()=>{
  const src=fs.readFileSync(path.join(root,'app/od-watch.js'),'utf8');
  assert.doesNotMatch(src,/price_history|fetch\(/);
  assert.match(src,/L\.quote\(symbols\)/);
});
if(process.env.LPPL_PLAYWRIGHT_MODULE && process.env.LPPL_HOME_QA_URL) {
  test('watch drawer, saved cards and sidebar share one list without replacing other edits',async t=>{
    const base=new URL(process.env.LPPL_HOME_QA_URL);
    assert.ok(['localhost','127.0.0.1'].includes(base.hostname));
    const {chromium}=require(process.env.LPPL_PLAYWRIGHT_MODULE);
    const browser=await chromium.launch({headless:true,executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
    t.after(()=>browser.close());
    for (const width of [390,1366]) {
      const page=await browser.newPage({viewport:{width,height:844},reducedMotion:'reduce'});
      page.setDefaultTimeout(7000);
      const errors=[];
      page.on('pageerror',e=>errors.push(e.message));
      await page.addInitScript(()=>{
        localStorage.setItem('lppl.watchlist.v1','["600519","000001"]');
        localStorage.setItem('lppl.watchlist.idx.v1','["sh000001"]');
      });
      await page.route('**/*',route=>{
        const url=new URL(route.request().url());
        if(url.origin!==base.origin)return route.abort();
        if(url.pathname.endsWith('/stock/600519.json'))return route.fulfill({json:{
          name:'贵州茅台',code:'600519',asof:'2025-05-23',price_history:{close:[10000,12345.67]},
          top:{signal_status:'no_qualified_fit'}
        }});
        return route.continue();
      });
      await page.goto(new URL('home.html#mine',base).href);
      await page.waitForSelector('#wl .wi:has-text("贵州茅台")');
      assert.equal(await page.locator('#wl .wi').count(),3);
      await page.click('#manage-watch');
      const row=page.locator('.odw-i:has([data-rm="600519"])');
      await row.locator('b:has-text("贵州茅台")').waitFor();
      assert.doesNotMatch(await row.innerText(),/12345|12,345/);
      await page.click('.odw-v [data-v=model]');
      await row.locator('text=无合格拟合').waitFor();
      assert.match(await row.innerText(),/2025-05-23/);
      await row.locator('.rm').click();
      await page.waitForFunction(()=>document.querySelectorAll('#wl .wi').length===2);
      assert.equal(await page.locator('.odn-side-watch-item:has-text("贵州茅台")').count(),0);
      await page.evaluate(()=>localStorage.setItem('lppl.watchlist.v1','["000001","000002"]'));
      await page.click('.odw-undo');
      assert.deepEqual(await page.evaluate(()=>window.IndexWatchlist.stocks()),['600519','000001','000002']);
      await page.click('[data-rm="sh000001"]');
      await page.click('.odw-undo');
      assert.deepEqual(await page.evaluate(()=>window.IndexWatchlist.read()),['sh000001']);
      await page.keyboard.press('Escape');
      assert.equal(await page.evaluate(()=>document.activeElement.id),'manage-watch');
      assert.equal(await page.locator('.odn-star').getAttribute('aria-expanded'),'false');
      await page.evaluate(()=>{window.LPPL.quote=async()=>({quotes:{sh600519:{price:123.45,change:0,pct:0}}});});
      await page.click('.odn-star');
      await page.click('.odw-v [data-v=quote]');
      await row.locator('strong:has-text("123.45")').waitFor();
      assert.equal(await row.locator('.up,.dn').count(),0);
      await page.keyboard.press('Escape');
      if(width===390){
        await page.click('.odn-quick-search');
        await page.waitForSelector('#odm-i');
        await page.keyboard.press('Escape');
        assert.ok(await page.evaluate(()=>document.activeElement.matches('.odn-quick-search')));
      }
      assert.deepEqual(errors,[]);
      await page.close();
    }
  });
}
