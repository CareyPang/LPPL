'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const front=path.resolve(__dirname,'..');
const web=path.resolve(front,'../web');
const base='http://localhost';
const supported=process.env.LPPL_PLAYWRIGHT_MODULE;
if(supported) test('daily combination, price sample swap, B/S, evidence and loss of archive across screen sizes',async t=>{
  const {chromium}=require(supported);
  const browser=await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE,headless:true});
  t.after(()=>browser.close());
  for(const width of [1440,390]){
    const page=await browser.newPage({viewport:{width,height:844},reducedMotion:'reduce'});
    const errors=[],writes=[];
    page.setDefaultTimeout(7000);
    page.on('pageerror',e=>errors.push(e.message));
    let mode='live', release;
    const pending=new Promise(done=>{release=done;});
    await page.route('**/*',async route=>{
      const req=route.request(),url=new URL(req.url());
      if(req.method()!=='GET' && req.method()!=='HEAD') writes.push(req.method()+' '+url.pathname);
      if(url.origin===base) {
        const name=url.pathname;
        if(name.includes('combo-v1/') && mode==='offline') return route.fulfill({status:404,body:'{}'});
        if(name.includes('combo-v1/') && mode==='error') return route.fulfill({status:503,body:'{}'});
        if(name.endsWith('_bars.json') && mode==='slow') await pending;
        const paths=[[front,name],[web,name.slice(4)]];
        for(const [root,file] of paths) {
          if(root===web && !name.startsWith('/lab/')) continue;
          const target=path.resolve(root,'.'+file);
          if(target.startsWith(root+path.sep)&&fs.existsSync(target)&&fs.statSync(target).isFile())
            return route.fulfill({path:target});
        }
      }
      return route.fulfill({status:404,body:'{}',headers:{'access-control-allow-origin':'*'}});
    });
    const key='/chart.html?code=sz399006&kind=index';
    await page.goto(base+key+'#combo-example');
    await page.waitForFunction(()=>document.getElementById('combo-sample-status')?.textContent.includes('v20261104'));
    assert.equal(await page.inputValue('#paper-from'),'2017-01-01');
    assert.equal(await page.inputValue('#paper-until'),'2026-10-23');
    const submit='#paper-form button[type=submit]';
    const overflow=()=>page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);
    assert.equal(await overflow(),false);
    await page.click(submit);
    await page.waitForSelector('#combo-report');
    assert.match(await page.innerText('#paper-metrics'),/33\.83%/);
    assert.match(await page.innerText('#paper-metrics'),/20\.25%/);
    assert.match(await page.innerText('#combo-fills'),/2024-09-26/);
    assert.match(await page.innerText('#combo-verdict'),/买入日相同/);
    assert.equal(await page.locator('#paper-log li').count(),2);
    assert.equal(await page.getAttribute('#paper-guidance','data-action'),'wait');
    assert.match(await page.innerText('#paper-method'),/未登记检验/);
    assert.match(await page.innerText('#paper-legend'),/模拟成交 · 未登记检验/);
    await page.click('#paper-rounds summary');
    await page.waitForSelector('#paper-rounds[open] article button');
    const details=await page.innerText('#paper-rounds');
    assert.match(details,/持有 53 日/);
    assert.match(details,/最大浮盈 57\.15%/);
    assert.match(details,/2024-05-13 首报/);
    assert.match(details,/去掉LPPLS 底部区间，买入日不变/);
    await page.click('#paper-rounds summary');
    await page.click('#combo-review summary');
    assert.match(await page.innerText('#combo-trade-list'),/2024-09-26/);
    assert.match(await page.innerText('#combo-trade-list'),/2024-12-17/);
    assert.equal(await overflow(),false);
    await page.click('#combo-fills [data-side=buy]');
    assert.match(await page.innerText('#paper-locator'),/2024-09-26 B/);
    await page.click('#paper-later');
    assert.match(await page.innerText('#paper-locator'),/2024-12-17 S/);
    await page.click('#paper-back');
    await page.click('[data-compare=shift]');
    assert.equal(await page.locator('#paper-log li').count(),0);
    assert.equal(await page.isEnabled('#paper-show'),false);
    assert.equal(await page.locator('#combo-fills button').count(),0);
    await page.click('[data-compare=without-lppl]');
    assert.doesNotMatch(await page.innerText('#paper-log'),/2024-05-13/);
    await page.click('[data-compare=without-squeeze]');
    assert.match(await page.innerText('#combo-changes'),/新增 1 次/);
    await page.click('[data-compare=full]');
    for(const [day,count] of [['2024-09-25',0],['2024-09-26',1],['2024-12-17',2],['2024-09-24',0]]){
      await page.fill('#timeline-date',day);await page.click('#timeline-go');
      assert.equal(await page.locator('#paper-log li').count(),count);
      if(day==='2024-09-25') {
        assert.match(await page.innerText('#combo-fills'),/尚未成交/);
        assert.equal(await page.getAttribute('#paper-guidance','data-action'),'buy');
        await page.click('#plan-held');
        assert.equal(await page.getAttribute('#paper-guidance','data-action'),'hold');
        assert.equal(await page.isVisible('#plan-rotate'),false);
        await page.click('#plan-flat');
        assert.doesNotMatch(await page.innerText('#paper-desk'),/2024-12-17/);
      }
      if(day<'2024-12-17') assert.doesNotMatch(await page.innerText('#combo-report'),/2024-12-17/);
    }
    await page.click('#combo-edit');
    await page.selectOption('#combo-sample','chart');
    assert.equal(await page.inputValue('#paper-until'),'2026-10-30');
    await page.click('#timeline-exit');
    assert.equal(await page.isVisible('#chart-paper'),false);
    assert.equal(await page.isVisible('#paper-legend'),false);

    // A genuine absence cannot disable the three independent conditions.
    mode='offline';
    await page.goto(base+key+'&from=home.html#combo');
    await page.waitForFunction(()=>document.getElementById('combo-source')?.textContent.includes('没有底部档案'));
    assert.equal(await page.isDisabled('#combo-lppl'),true);
    await page.click(submit);
    await page.waitForSelector('#combo-report');
    assert.equal(await page.locator('[data-compare=with-lppl]').count(),0);
    await page.click('#timeline-exit');

    mode='error';
    await page.goto(base+key+'#combo');
    await page.waitForSelector('#combo-retry');
    mode='live';await page.click('#combo-retry');
    await page.waitForSelector('#combo-lppl:enabled');
    mode='slow';
    await page.selectOption('#combo-sample','long');
    assert.equal(await page.isDisabled(submit),true);
    await page.click('#timeline-exit');
    release();
    await page.waitForFunction(()=>!document.querySelector('#chart-page').dataset.replaying);
    await page.click('#combo-open');
    assert.equal(await page.inputValue('#combo-sample'),'chart');
    assert.equal(await page.isDisabled('#combo-sample'),false);
    assert.deepEqual(errors,[]);
    assert.deepEqual(writes,[]);
    await page.close();
  }
});
