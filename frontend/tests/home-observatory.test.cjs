'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const home = require('../app/home-tv.js');

test('mixed dates and partial coverage never get a shared latest date', () => {
  const quiet = ['6-12m','12-24m'].map(scale => ({scale, status:'none', windows:[], nQualified:0, nWindows:20}));
  const m = home.nowModel([
    {name:'甲', asof:'2026-01-08', scaleStates:quiet},
    {name:'乙', asof:'2026-01-07', scaleStates:quiet},
    {name:'丙', error:true}
  ]);
  assert.equal(m.asof, '');
  assert.deepEqual(m.pending, ['丙']);
  assert.doesNotMatch(home.topAnswer(m).text, /最新|截至|都未出现/);
  assert.match(home.topAnswer(m).text, /待更新/);
  assert.match(home.renderNow(m, []), /2026-01-07/);
});

test('mobile quote labels stay attached to their own values and missing is distinct from zero', () => {
  const html = home.renderCalm([{sym:'sh000001',name:'上证指数',day:0,dd:null,close:3999,bottom:'未评分'}]);
  assert.match(html, /role="rowheader"/);
  assert.equal(html.split('role="cell"').length-1,4);
  assert.match(html, />52 周回撤<\/span><b>—/);
  assert.match(html, />底分<\/span><b>未评分/);
  assert.match(html, /class="num"><b>\+0.00%/);
  assert.doesNotMatch(html,/class="num (up|dn)"/);
});

test('hero has no runtime image dependency or video and its local file stays small', () => {
  const front = path.resolve(__dirname,'..');
  const html = fs.readFileSync(path.join(front,'home.html'),'utf8');
  const hero = html.match(/<section class="hm-hero"[\s\S]*?<\/section>/)[0];
  assert.match(hero, /<button class="hsrch" id="hs-i"[^>]+aria-haspopup="dialog"/);
  assert.doesNotMatch(hero,/<video|<audio|https?:/);
  const rel = hero.match(/<img[^>]+src="(assets\/[\w-]+\.webp)"[^>]+alt=""/)[1];
  assert.ok(fs.statSync(path.join(front,rel)).size < 300*1024);
});

// Run against a locally assembled Pages site, never a public deployment.
if (process.env.LPPL_HOME_QA_URL && process.env.LPPL_PLAYWRIGHT_MODULE) {
  test('local dashboard supports focus return, manual disclosure, large text and market changes', async t => {
    const base = new URL(process.env.LPPL_HOME_QA_URL);
    assert.ok(['localhost','127.0.0.1'].includes(base.hostname));
    const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
    const browser = await chromium.launch({headless:true,executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
    t.after(() => browser.close());
    const errors = [];
    for (const width of [390, 1366]) {
      const page = await browser.newPage({viewport:{width,height:844},reducedMotion:'reduce'});
      page.setDefaultTimeout(5500);
      page.on('pageerror',err => errors.push(err.message));
      await page.route('**/*',route => new URL(route.request().url()).origin===base.origin ? route.continue() : route.abort());
      await page.goto(new URL('/home.html',base).href);
      await page.waitForSelector('#rows a.row');
      for (const selector of width>760 ? ['#odn-q-i','#hs-i'] : ['#hs-i']) {
        await page.focus(selector);
        assert.equal(await page.locator('#odm-i').isVisible(),false);
        await page.keyboard.press('Enter');
        await page.waitForSelector('#odm-i');
        await page.keyboard.press('Escape');
        assert.equal(await page.evaluate(()=>document.activeElement.id),selector.slice(1));
      }
      if (width > 760) {
        await page.waitForSelector('.odw', {state:'attached'});
        assert.equal(await page.locator('.odw').isVisible(),false);
        await page.click('.odn-star');
        await page.waitForSelector('.odw.on .odw-x');
        assert.equal(await page.evaluate(()=>document.activeElement.matches('.odw-x')),true);
        await page.keyboard.press('Escape');
        await page.waitForSelector('.odw', {state:'hidden'});
        assert.equal(await page.evaluate(()=>document.activeElement.matches('.odn-star')),true);
      }
      await page.click('#hm-now-detail summary');
      const open = await page.locator('#hm-now-detail').evaluate(el=>el.open);
      await page.evaluate(()=>document.dispatchEvent(new CustomEvent('home:rows',{detail:window.__homeRows})));
      assert.equal(await page.locator('#hm-now-detail').evaluate(el=>el.open),open);
      for (const w of [width,320,768,1024]) {
        await page.setViewportSize({width:w,height:844});
        for (const size of [100,200]) {
          const overflow = await page.evaluate(s=>{
            document.documentElement.style.fontSize=s+'%';
            return document.documentElement.scrollWidth-innerWidth;
          },size);
          assert.ok(overflow<=1,'overflow at '+w+' px / '+size+'%');
        }
      }
      await page.evaluate(()=>document.documentElement.style.fontSize='');
      await page.click('#market-us');
      await page.waitForSelector('#rows a.row');
      assert.equal(new URL(page.url()).searchParams.get('market'),'us');
      await page.close();
    }
    assert.deepEqual(errors,[]);
  });
}
