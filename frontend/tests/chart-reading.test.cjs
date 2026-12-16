'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const front = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(front, 'chart.html'), 'utf8');
const css = fs.readFileSync(path.join(front, 'app/chart-reading.css'), 'utf8');

test('chart reading controls keep one target per action and name the focused chart', () => {
  assert.match(html, /href="app\/chart-reading\.css"/);
  for (const id of ['asset-name','price-heading','chart-help','evidence-toggle','chart-fullscreen',
    'chart-host','share-card','share-screenshot','include-drawings','action-feedback']) {
    assert.equal(html.split('id="' + id + '"').length, 2, id);
  }
  assert.match(html, /id="chart-host"[^>]*aria-labelledby="asset-name price-heading"[^>]*aria-describedby="chart-help"/);
  assert.ok(html.indexOf('id="evidence-toggle"') < html.indexOf('id="chart-host"'));
  assert.ok(html.indexOf('id="share-card"') > html.indexOf('id="chart-host"'));
  assert.match(css, /#stock-conclusion-lines\[hidden\].*:not\(:has\(a,button,input,select\)\)/);
});

test('terminal accent and secondary text retain normal-text contrast on both surfaces', () => {
  function luminance(token) {
    const hex = css.match(new RegExp('--terminal-' + token + ': #([0-9a-f]{6})'))[1];
    const [r,g,b] = hex.match(/../g).map(x => parseInt(x,16)/255)
      .map(x => x <= .04045 ? x/12.92 : ((x+.055)/1.055)**2.4);
    return .2126*r + .7152*g + .0722*b;
  }
  for (const fg of ['ink','muted','blue']) for (const bg of ['surface','blue-soft']) {
    assert.ok((luminance(bg)+.05)/(luminance(fg)+.05) >= 4.5, fg + ' on ' + bg);
  }
});

// Optional local Playwright pass. Intercept all requests, including the archived data.
if (process.env.LPPL_PLAYWRIGHT_MODULE) test('index reading flow, focus, mobile evidence and stock order', async t => {
  const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({headless:true, executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(() => browser.close());
  const fixtures = path.join(__dirname, 'fixtures');
  const responses = new Map([
    ['/lab/mock/data/sh000001_latest.json', 'sh000001_latest.json'],
    ['/lab/mock/data/sh000001_history.json', 'sh000001_history.json'],
    ['/lab/mock/data/stock/600519.json', 'stock_600519.json'],
    ['/market', 'stock_600519_market.json']
  ]);
  const origin = 'http://localhost';
  const errors = [];
  for (const width of [1366, 390, 320]) {
    const page = await browser.newPage({viewport:{width,height:844}, reducedMotion:'reduce'});
    page.setDefaultTimeout(4500);
    page.on('pageerror', err => errors.push(err.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const file = path.resolve(front, '.' + url.pathname);
      const headers = {'access-control-allow-origin':'*'};
      if (responses.has(url.pathname)) return route.fulfill({
        path:path.join(fixtures, responses.get(url.pathname)), contentType:'application/json', headers
      });
      if (url.origin === origin && file.startsWith(front+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile())
        return route.fulfill({path:file});
      return route.fulfill({status:404,body:'{}',headers});
    });
    await page.goto(origin + '/chart.html?code=sh000001&kind=index&from=home.html');
    await page.waitForSelector('#chart-page[data-loaded="true"]');
    await page.waitForSelector('#stock-stance');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const top = async selector => (await page.locator(selector).boundingBox()).y;
    assert.ok(await top('#chart-host') < 844);
    assert.ok(await top('.terminal-summary') < await top('#chart-host'));
    assert.ok(await top('#chart-host') < await top('#stock-stance'));
    assert.ok(await page.evaluate(() => [...document.querySelectorAll('.chart-actions button, .terminal-mode button, .scale-toggle')]
      .filter(el => el.offsetWidth).every(el => el.offsetHeight >= 44)));
    await page.focus('#terminal-asset');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'terminal-mode-diagnosis');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'evidence-toggle');
    if (width > 600) {
      const close = page.getByRole('button', {name:'关闭证据'});
      const button = await close.boundingBox();
      assert.ok(button.width >= 44 && button.height >= 44);
      assert.ok(Math.abs(button.y - await top('#evidence-title')) < 30);
      await close.click();
      assert.equal(await page.evaluate(() => document.activeElement.id), 'evidence-toggle');
      await page.keyboard.press('Enter');
    }
    if (width <= 390) {
      await page.keyboard.press('Enter');
      assert.equal(await page.evaluate(() => document.activeElement.id), 'evidence-close');
      await page.keyboard.press('Escape');
      assert.equal(await page.evaluate(() => document.activeElement.id), 'evidence-toggle');
    }
    await page.click('#chart-fullscreen');
    await page.waitForSelector('#fullscreen-exit');
    assert.equal(await page.isVisible('#drawing-toolbar'), true);
    assert.equal(await page.isVisible('#evidence-toggle'), false);
    await page.click('#fullscreen-exit');
    await page.waitForSelector('#chart-fullscreen');
    await page.click('#terminal-mode-replay');
    await page.waitForSelector('#terminal-replay-controls');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.addStyleTag({content:'html { font-size: 200%; }'});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.goto(origin + '/chart.html?code=600519&kind=stock&from=home.html');
    await page.waitForSelector('#stock-conclusion-lines');
    assert.ok(await top('#stock-conclusion-lines') < await top('#chart-host'));
    assert.equal(await page.isVisible('#index-replay'), false);
    await page.close();
  }
  assert.deepEqual(errors, []);
});
