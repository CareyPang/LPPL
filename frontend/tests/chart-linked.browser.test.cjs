'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const driver=process.env.LPPL_PLAYWRIGHT_MODULE;
if (driver) test('linked price charts preserve log axes, date and indicators across sizes and replay', async t=>{
  const {chromium}=require(driver);
  const browser=await chromium.launch({headless:true,executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(()=>browser.close());
  const front=path.resolve(__dirname,'..'),web=path.resolve(front,'../web');
  const page=await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
  const errors=[],writes=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(8000);
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if (req.method()!=='GET') writes.push(req.method());
    if (url.origin==='http://localhost') {
      const lab=url.pathname.startsWith('/lab/'),base=lab?web:front;
      const file=path.resolve(base,'.'+(lab?url.pathname.slice(4):url.pathname));
      if (file.startsWith(base+path.sep)&&fs.existsSync(file)&&fs.statSync(file).isFile())
        return route.fulfill({path:file});
    }
    return route.fulfill({status:404,contentType:'application/json',body:'{}',headers:{'access-control-allow-origin':'*'}});
  });
  await page.goto('http://localhost/chart.html?kind=index&code=sh000001');
  await page.waitForSelector('#chart-page[data-loaded=true]');
  await page.click('#studio-compare');
  await page.click('#cg-layout [data-layout="2"]');
  await page.waitForSelector('.cg-peer .cg-plot canvas');
  await page.click('#chart-log-toggle');
  assert.equal(await page.getAttribute('#chart-log-toggle','aria-pressed'),'true');
  await page.click('#cg-layout [data-layout="4"]');
  await page.waitForFunction(()=>document.querySelectorAll('.cg-peer .cg-plot canvas').length>=6);
  assert.equal(await page.locator('.cg-peer .cg-plot:visible').count(),3);
  await page.click('#chart-log-toggle');
  assert.equal(await page.getAttribute('#chart-log-toggle','aria-pressed'),'false');
  await page.locator('#chart-host').scrollIntoViewIfNeeded();
  await page.locator('#chart-host').hover({position:{x:160,y:90}});
  await page.waitForFunction(()=>{
    const labels=[...document.querySelectorAll('.cg-reading')].map(e=>e.textContent.slice(0,10));
    return labels.length===4 && new Set(labels).size===1 && /^\d{4}-/.test(labels[0]);
  });
  const initial=await page.innerText('.cg-main .cg-reading');
  await page.locator('#chart-host').hover({position:{x:260,y:90}});
  await page.waitForFunction(prev=>{
    const nodes=[...document.querySelectorAll('.cg-reading')];
    return nodes[0].textContent!==prev && new Set(nodes.map(n=>n.textContent.slice(0,10))).size===1;
  },initial);
  await page.click('#studio-overlays [data-study="ema"]');
  const state=await page.getAttribute('#studio-overlays [data-study="ema"]','aria-pressed');
  for(const width of [390,320,1440]){
    await page.setViewportSize({width,height:844});
    await page.waitForFunction(small=>!!document.querySelector('#study-strip')===small,width<600);
    assert.equal(await page.locator('#studio-settings').count(),1);
    assert.equal(await page.getAttribute('#studio-overlays [data-study="ema"]','aria-pressed'),state);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    await page.click('#chart-log-toggle');
    await page.click('#studio-settings');
    await page.waitForSelector('#study-dialog[open]');
    await page.keyboard.press('Escape');
  }
  await page.click('#cg-layout [data-layout="1"]');
  assert.equal(await page.locator('.cg-peer').count(),0);
  await page.click('#cc-close');
  await page.click('#combo-open');
  await page.click('#paper-form button[type=submit]');
  await page.waitForSelector('#paper-guidance');
  assert.equal(await page.getAttribute('#chart-log-toggle','aria-pressed'),'true');
  await page.click('#timeline-exit');
  assert.deepEqual(errors,[]);
  assert.deepEqual(writes,[]);
});
