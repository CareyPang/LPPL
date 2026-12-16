'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const front = path.resolve(__dirname, '..');
const digits = require('../app/price-digits.js');
const fixture = require('./fixtures/digits_latest.json');
const group = {l1:'传媒', l2:'游戏Ⅱ', n:26, spike:24, share_pct:92.3, pattern:0,
  spike_codes:['300533','300052'], spike_names:['冰川网络','中青宝']};
const data = {...fixture, day_high:{...fixture.day_high, stocks:100, pattern:7, both:0,
  alerts:[group], tech_alert:null}};

test('market recap distinguishes zero, missing observations and published industry shares', () => {
  const html = digits.dayHighHtml(data);
  assert.match(html, /其中冲高回落<\/dt><dd>0<small>/);
  assert.match(digits.dayHighHtml({...data, day_high:{...data.day_high, both:null}}), /其中冲高回落<\/dt><dd>—<\/dd>/);
  assert.match(html, /<details class="digits-sector"><summary>[^]*24 \/ 26 只[^]*92\.3%[^]*<\/summary>/);
  assert.match(html, /最高价是不是对子没有带来差别/);
  assert.equal((html.match(/data-digits-spike=/g) || []).length,2);
  assert.doesNotMatch(digits.panelHtml(data,'bottom','all'), /digits-sector|digits-totals/);
});

// Deterministic panel-only fixture, with all external access disabled.
if (process.env.LPPL_PLAYWRIGHT_MODULE) test('market compact lists, sector keyboard controls, and focus after filtering', async t => {
  const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE, headless:true});
  t.after(() => browser.close());
  const html = fs.readFileSync(path.join(front,'market.html'),'utf8');
  const panel = html.match(/<section [^>]*id="s-digits"[\s\S]*?<\/section>/)[0];
  for (const width of [390,1366]) {
    const page = await browser.newPage({viewport:{width,height:844},reducedMotion:'reduce'});
    page.setDefaultTimeout(4000);
    await page.route('**/*', route => route.abort());
    await page.setContent('<!doctype html>'+html.match(/<style>[\s\S]*?<\/style>/)[0]+'<main>'+panel+'</main>');
    for (const file of ['observatory-ui.css','market-reading.css']) await page.addStyleTag({path:path.join(front,'app',file)});
    await page.addScriptTag({path:path.join(front,'app','price-digits.js')});
    await page.evaluate(d => PriceDigits.mount(document.getElementById('digits-body'), document.getElementById('digits-tabs'), d, () => Promise.reject()),data);
    await page.locator('.digits-sector > summary').first().click();
    await page.locator('.digits-stock').first().click();
    await page.keyboard.press('ArrowRight');
    assert.match(await page.locator('.digits-nav-at').innerText(), /中青宝/);
    await page.keyboard.press('Escape');
    assert.equal(await page.evaluate(()=>document.activeElement.textContent),'中青宝');
    await page.click('[data-digits-side="bottom"]');
    await page.click('[data-digits-jump]');
    assert.equal(await page.evaluate(()=>document.activeElement.matches('[data-digits-find]')),true);
    assert.equal(await page.evaluate(()=>document.querySelector('[data-digits-table] .table-scroll').scrollWidth <= document.querySelector('[data-digits-table] .table-scroll').clientWidth),true);
    await page.click('[data-digits-mark="record"]');
    assert.equal(await page.evaluate(()=>document.activeElement.matches('[data-digits-mark="record"][aria-pressed=true]')),true);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.close();
  }
});
