/* Manual browser contract. Serve frontend/ on 127.0.0.1:8876 and set
 * LPPL_PLAYWRIGHT_MODULE and LPPL_BROWSER_EXECUTABLE if needed.
 * No live quotes, AI requests, or third-party resources are used. */
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE || 'playwright');
const Core = require('../app/research-workspace-core.js');
const origin = 'http://127.0.0.1:8876';
const workspace = origin + '/research-workspace.html';
const fixture = name => path.join(__dirname, 'fixtures', name);
const files = {
  '/lab/mock/data/stock/600519.json': fixture('stock_600519.json'),
  '/lab/mock/data/sh000001_latest.json': fixture('sh000001_latest.json')
};
const raw = require('./fixtures/stock_600519_2025-05-23.json');
const asset = Core.asset('stock', '600519', '贵州茅台');
const seed = Core.initial();
for (const id of ['A', 'B']) {
  const time = '2025-05-24T0' + (id === 'A' ? '1' : '2') + ':00:00.000Z';
  const summary = Core.summarize(asset, { ...raw, prediction_id: 'version-' + id, model_version: 'fixture-' + id }, time);
  Core.observe(seed, summary, time);
  Core.saveNote(seed, summary, '私人内容 ' + id, time);
}
assert.equal(seed.observations[asset.id].length, 2);

async function check(browser, width) {
  const context = await browser.newContext({ viewport: { width, height: 844 }, reducedMotion: 'reduce', serviceWorkers: 'block' });
  const errors = [];
  await context.route('**/*', route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin || req.method() !== 'GET') return route.abort();
    if (files[url.pathname]) return route.fulfill({ path: files[url.pathname] });
    if (url.pathname === '/lab/mock/data/stock/index.json') return route.fulfill({ json: { '600519': { name: asset.name, asof: raw.asof } } });
    if (url.pathname.startsWith('/lab/mock/data/')) return route.fulfill({ status: 404, json: {} });
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  page.on('pageerror', e => errors.push(e.message));
  const loc = selector => page.locator(selector);
  const ready = () => page.waitForFunction(() => document.getElementById('refresh-results')?.disabled === false);
  const noOverflow = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
  await page.goto(workspace);
  await page.evaluate(({ key, seed }) => {
    localStorage.setItem(key, JSON.stringify(seed));
    localStorage.setItem('lppl.watchlist.idx.v1', '["sh000001"]');
  }, { key: Core.KEY, seed });
  await page.goto(workspace + '?kind=stock&code=600519');
  await ready();
  assert.equal(await loc('#workspace-invite').isVisible(), true);
  assert.equal(await page.evaluate(() => localStorage.getItem('lppl.watchlist.v1')), null);
  await loc('#dismiss-invite').click();
  await loc('#open-discovery').click();
  await loc('#discovery-query').fill('茅台');
  await loc('[data-discover="600519"]').click();
  await ready();
  await page.waitForFunction(() => document.getElementById('detail-heading').textContent === '贵州茅台');
  assert.equal(await noOverflow(), true);
  assert.equal(await loc('#detail-summary .cp-evb').isVisible(), true);
  await loc('#list-search').fill('600519');
  await loc('#snapshot-select').selectOption('0');
  assert.equal(await loc('#research-note').inputValue(), '私人内容 A');
  assert.equal(new URL(page.url()).searchParams.get('asof'), raw.asof);
  assert.ok((await loc('#open-full-chart').innerText()).includes(raw.asof));
  assert.ok((await loc('#open-full-chart').getAttribute('href')).includes('asof=' + raw.asof));
  assert.doesNotMatch(await loc('#open-full-chart').getAttribute('href'), /version-A|fixture-A/);
  await loc('#open-full-chart').click();
  await page.waitForURL(/chart\.html/);
  await loc('#return-link').click();
  await page.waitForURL(/research-workspace\.html/);
  await ready();
  assert.equal(await loc('#research-note').inputValue(), '私人内容 A', 'return must not substitute a later revision on the same day');
  assert.equal(await loc('#list-search').inputValue(), '600519');
  assert.equal(await loc('#snapshot-select').inputValue(), '0');
  await loc('#snapshot-select').selectOption('1');
  assert.equal(await loc('#research-note').inputValue(), '私人内容 B');
  await loc('#exit-replay').click();
  assert.equal(new URL(page.url()).searchParams.has('asof'), false);
  await loc('#close-detail').click();
  assert.equal(await page.evaluate(() => document.activeElement?.dataset.select), asset.id);
  await loc('#list-search').fill('');
  await loc('[data-row="index:sh000001"] .row-state').click();
  assert.match(await loc('#open-full-chart').getAttribute('href'), /code=sh000001/);
  await loc('#open-full-chart').click();
  await page.waitForURL(/chart\.html/);
  await loc('#return-link').click();
  await page.waitForURL(/research-workspace\.html/);
  await ready();
  assert.equal(await loc('#detail-heading').innerText(), '上证指数');
  assert.equal(await loc('#snapshot-select').inputValue(), 'current');
  await page.goto(workspace + '?kind=stock&code=600519&asof=2025-01-02');
  await ready();
  assert.equal(await loc('#save-note').isDisabled(), true);
  assert.equal(await loc('#share-summary').isDisabled(), true);
  assert.match(await loc('#detail-summary').innerText(), /未替换为最新/);
  await loc('[data-select="index:sh000001"]').click();
  assert.equal(new URL(page.url()).searchParams.has('asof'), false);
  await loc('[data-select="stock:600519"]').click();
  assert.equal(await loc('#snapshot-select').inputValue(), 'current');
  assert.equal(await noOverflow(), true);
  if (width <= 760) {
    assert.equal(await loc('.odn-mobile-toggle').isVisible(), false);
    await loc('.ai-btn').click();
  } else await page.evaluate(() => window.LPPLAssistant.open());
  assert.equal(await loc('.ai-panel').isVisible(), true);
  assert.equal(await noOverflow(), true);
  if (width >= 1200) assert.equal(await page.evaluate(() =>
    document.querySelector('.ai-panel').getBoundingClientRect().right <= document.querySelector('.watch-panel').getBoundingClientRect().left
  ), true);
  await page.evaluate(() => window.LPPLAssistant.close());
  assert.deepEqual(errors, []);
  console.log('PASS', width, 'catalog, chart round trips, same-date revisions, missing records, focus, assistant');
  await context.close();
}

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.LPPL_BROWSER_EXECUTABLE || undefined });
  try {
    for (const width of [1440, 390, 820]) await check(browser, width);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
