'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const alerts = require('../app/alert-page.js');
const home = require('../app/home-tv.js');
const front = path.resolve(__dirname, '..');

test('option rows keep all five field labels on compact screens and distinguish missing values from zero', () => {
  const html = alerts.optionHtml({options:{underlyings:[{
    name:'例子', index:'sh000300', expiries:[{atm_iv:0, put_call_oi:0}]
  }]}});
  assert.equal((html.match(/role="columnheader"/g)||[]).length,6);
  assert.equal((html.match(/class="option-field" aria-hidden="true"/g)||[]).length,5);
  assert.equal((html.match(/<span>—<\/span>/g)||[]).length,3);
  assert.match(html, /<span>0\.0%<\/span>/);
  assert.match(html, /<span>0\.00<\/span>/);
});

test('an incomplete archive cannot be summarized as a day without changes', async () => {
  const nodes = {};
  const doc = {
    body:{classList:{contains:s=>s==='alert-page'}},
    createElement:()=>({}),
    getElementById:id=>nodes[id] ||= {
      replaceChildren(lead,note) { this.textContent = lead.textContent + note; }
    },
    querySelectorAll:()=>[]
  };
  const row = {sym:'sh000001', name:'上证指数', asof:'2026-12-14',
    scaleStates:['6-12m','12-24m'].map(scale=>({scale, windows:[]}))};
  alerts.mount({document:doc,location:{hash:''},addEventListener(){},HomeTV:home,
    HOMEDATA:{all:async()=>[row]}, LPPL:{SYMS:[row],history:async()=>null}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(nodes['al-now-sum'].textContent,/2026-12-14/);
  assert.match(nodes['al-new'].innerHTML,/对照尚不完整/);
  assert.doesNotMatch(nodes['al-new'].innerHTML,/没有新出现/);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('offline tools allow filtering, editing, reset and keyboard return', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({headless:true, executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(()=>browser.close());
  const origin = 'http://tools.test';
  const page = await browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce'});
  page.setDefaultTimeout(5000);
  await page.route('**/*', route=>{
    const url = new URL(route.request().url());
    const file = path.resolve(front, '.'+url.pathname);
    if (url.origin===origin && file.startsWith(front+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile())
      return route.fulfill({path:file});
    return route.fulfill({status:404, body:'{}'});
  });
  await page.goto(origin+'/tools.html');
  await page.click('[data-group="loan"]');
  assert.equal(await page.locator('#tools .card:visible').count(),1);
  await page.click('[data-tool="loan"]');
  const original = await page.locator('#l-out .big').textContent();
  await page.fill('#l-r','4.5');
  assert.notEqual(await page.locator('#l-out .big').textContent(),original);
  await page.click('.dlg-h .reset');
  assert.equal(await page.locator('#l-out .big').textContent(),original);
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.tool),'loan');
  await page.click('[data-group="all"]');
  assert.equal(await page.locator('#tools .card:visible').count(),6);
  await page.click('[data-tool="fx"]');
  await page.fill('#f-names','USD/<b>label');
  assert.match(await page.locator('#f-out .big').textContent(),/<b>label/);
  assert.equal(await page.locator('#f-out .big b').count(),0);
  await page.close();
});
