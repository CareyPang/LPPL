/* Offline integration: uses the production adapter and real Lightweight Charts.
 * Set LPPL_PLAYWRIGHT_MODULE, LPPL_BROWSER_EXECUTABLE and LPPL_SCREENSHOT_DIR.
 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../..'), front = path.join(root, 'frontend'), fixtures = path.join(__dirname, 'fixtures');
const read = f => fs.readFileSync(path.join(fixtures, f), 'utf8');
const indexRaw = JSON.parse(read('sh000001_latest.json'));
const requests = [], errors = [], checks = [];
let releaseModel;
const modelReady = new Promise(resolve => { releaseModel = resolve; });
let modelMissing = false, replayReady = true, closeOnlyReplay = false, modelOverride = null;
const mime = { '.html':'text/html', '.js':'text/javascript', '.css':'text/css', '.json':'application/json', '.svg':'image/svg+xml' };
const files = { '/lab/mock/data/sh000001_latest.json':'sh000001_latest.json', '/lab/mock/data/sh000001_history.json':'sh000001_history.json', '/lab/mock/data/stock/600519.json':'stock_600519.json' };
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost'); requests.push({ method:req.method, path:url.pathname });
  if (req.method !== 'GET') { res.writeHead(405); return res.end(); }
  if (url.pathname === '/lab/mock/data/events/events_latest.json') { res.writeHead(503); return res.end('{}'); }
  if (modelMissing && url.pathname === '/lab/mock/data/stock/600519.json') { res.writeHead(404); return res.end('{}'); }
  let file = files[url.pathname] ? path.join(fixtures, files[url.pathname]) : path.resolve(front, '.' + url.pathname);
  if (url.pathname === '/lab/mock/data/sh000001_2015-06-12.json') file = path.join(root, 'web/mock/data/sh000001_2015-06-12.json');
  if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404); return res.end('{}'); }
  const send = () => {
    res.writeHead(200, { 'content-type':mime[path.extname(file)] || 'application/octet-stream', 'cache-control':'no-store' });
    if (modelOverride && url.pathname === '/lab/mock/data/stock/600519.json') return res.end(JSON.stringify(modelOverride));
    if (url.pathname === '/app/lppl-chart.js') {
      // Expose only in this local QA response, not in shipped app code.
      return res.end(fs.readFileSync(file, 'utf8') + '\n;const originalMount=LPPLChart.mount;LPPLChart.mount=function(...args){window.__qaChart=originalMount(...args);window.__qaInitialPriceSeries=window.__qaChart.drawingTarget().series;window.__qaPriceSeriesEvents=[];window.__qaChart.on("priceSeries",series=>window.__qaPriceSeriesEvents.push(series));const originalSetData=window.__qaChart.setData;window.__qaChart.setData=function(data){window.__qaChartData=data;return originalSetData(data);};return window.__qaChart;};');
    }
    fs.createReadStream(file).pipe(res);
  };
  if (url.pathname === '/lab/mock/data/stock/600519.json') modelReady.then(send); else send();
});
(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ headless:true, ...(process.env.LPPL_BROWSER_EXECUTABLE ? { executablePath:process.env.LPPL_BROWSER_EXECUTABLE } : {}) });
  const output = process.env.LPPL_SCREENSHOT_DIR;
  if (output) fs.mkdirSync(output, { recursive:true });
  const pass = text => { checks.push(text); console.log('PASS ' + text); };
  async function make(width) {
    const ctx = await browser.newContext({ viewport:{ width, height:900 }, acceptDownloads:true });
    await ctx.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin === origin) return route.continue();
      requests.push({ method:req.method(), path:url.pathname });
      if (url.pathname === '/market') return route.fulfill({ status:200, contentType:'application/json', body:read('stock_600519_market.json'), headers:{ 'access-control-allow-origin':'*' } });
      if (url.pathname === '/replay/result') {
        const result = closeOnlyReplay ? { ...indexRaw, price_history:{ dates:indexRaw.price_history.dates, close:indexRaw.price_history.close } } : indexRaw;
        return route.fulfill({ status:200, contentType:'application/json',
          body:JSON.stringify(replayReady ? { status:'ready', result } : { status:'missing' }), headers:{ 'access-control-allow-origin':'*' } });
      }
      return route.fulfill({ status:503, contentType:'application/json', body:'{}', headers:{ 'access-control-allow-origin':'*' } });
    });
    const page = await ctx.newPage(); page.on('pageerror', e => errors.push(e.message)); return { ctx, page };
  }
  async function overflow(page) { assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true); }
  try {
    const desktop = await make(1440), page = desktop.page;
    await page.goto(origin + '/chart.html?code=600519&kind=stock&scale=3-6m&from=research-workspace.html');
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    assert.equal(await page.locator('#chart-page').getAttribute('data-model-status'), 'loading');
    assert.equal(await page.locator('#asset-type').innerText(), 'A 股个股 · 人民币');
    assert.equal(await page.locator('#return-link').getAttribute('href'), 'research-workspace.html');
    const marketClose = await page.locator('#chart-page').getAttribute('data-last-close');
    await page.evaluate(() => window.__qaChart.setVisibleRange({ from:100, to:150 }));
    await page.waitForFunction(() => window.__qaChart.getVisibleRange().from === 100);
    const view = await page.evaluate(() => window.__qaChart.getVisibleRange());
    releaseModel();
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.modelStatus === 'ok');
    assert.deepEqual(await page.evaluate(() => window.__qaChart.getVisibleRange()), view);
    assert.equal(await page.locator('#chart-page').getAttribute('data-last-close'), marketClose);
    pass('market renders before delayed model; model completion preserves candles and user zoom');
    await overflow(page);
    if (output) await page.screenshot({ path:path.join(output, 'chart-desktop.png'), fullPage:true });
    const download = page.waitForEvent('download'); await page.locator('#share-card').click();
    const card = await download; const cardPath = await card.path(); const svg = fs.readFileSync(cardPath, 'utf8');
    assert.match(svg, /贵州茅台/); assert.match(svg, /模型/); assert.match(svg, /首次可见时间 未知/);
    assert.equal(await page.locator('#first-visible').textContent(), '未知');
    if (output) await card.saveAs(path.join(output, 'chart-research-card.svg'));
    const pngDownload = page.waitForEvent('download'); await page.locator('#share-screenshot').click();
    const png = await pngDownload;
    if (output) await png.saveAs(path.join(output, 'chart-with-evidence.png'));
    const picture = fs.readFileSync(await png.path());
    assert.ok(picture.length > 10000);
    assert.equal(picture.readUInt32BE(16), await page.evaluate(() => window.__qaChart.takeScreenshot(false).width));
    assert.match(svg, /来源 腾讯行情/);
    assert.match(svg, /图上行情 未复权/);
    assert.match(svg, /LPPLS 日线拟合 后复权/);
    assert.match(await page.locator('#studio-basis').textContent(), /图上行情 未复权.*LPPLS 日线拟合 后复权/);
    assert.doesNotMatch(svg, /vendor_native|tencent_fqkline|行情复权 none/);
    pass('anonymous SVG card and actual chart PNG download with evidence metadata');
    await page.locator('#evidence-close').click(); assert.equal(await page.locator('#evidence-panel').isVisible(), false);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'evidence-toggle');
    await page.locator('#evidence-toggle').click(); pass('desktop auxiliary evidence can close and restores focus');
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    await page.locator('#identity-strip').waitFor({ state:'visible' });
    assert.equal(await page.locator('#identity-strip-name').innerText(), '贵州茅台');
    assert.equal(await page.locator('#identity-strip-code').innerText(), '600519');
    assert.equal(await page.locator('#asset-code').innerText(), '600519');
    assert.equal(await page.locator('#trading-status').innerText(), '交易状态：未知（源未提供）');
    assert.equal(await page.locator('#identity-strip-meta').innerText(), '上海证券交易所 · CNY · 元 · 交易状态：未知（源未提供）');
    const identityBox = await page.locator('#identity-strip').boundingBox();
    assert.ok(identityBox.x >= 0 && identityBox.x + identityBox.width <= 1440);
    if (output) await page.screenshot({ path:path.join(output, 'chart-desktop-sticky-identity.png'), fullPage:false });
    await page.evaluate(() => scrollTo(0, 0));
    await page.locator('#identity-strip').waitFor({ state:'hidden' });
    pass('desktop compact identity appears only after original identity leaves the viewport');

    // These mutated fields test evidence presentation only; they are not a new
    // fit or a claim that the source published these hypothetical date bands.
    modelOverride = JSON.parse(read('stock_600519.json'));
    modelOverride.top.lppls_confidence.scale_evidence['6-12m'] = 'dev';
    modelOverride.top.lppls_confidence['6-12m'] = 0.25;
    modelOverride.top.indicators['6-12m'] = { signal_status:'signal', n_windows:20 };
    modelOverride.stock_meta.evidence = 'research_candidate';
    modelOverride.first_visible_at = '2026-11-17T09:31:00+08:00';
    modelOverride.top.scale_windows = [{ scale:'6-12m', q20_date:'2026-11-18', q80_date:'2026-11-30', n:4 }];
    async function gateReload() {
      await page.goto(origin + '/chart.html?code=600519&kind=stock&scale=6-12m');
      await page.waitForFunction(() => document.querySelector('#chart-page').dataset.modelStatus === 'ok');
    }
    await gateReload();
    assert.match(await page.locator('#evidence-state').innerText(), /研究候选/);
    assert.equal(await page.locator('#first-visible').textContent(), modelOverride.first_visible_at);
    const knownDownload = page.waitForEvent('download');
    await page.locator('#share-card').click();
    const known = fs.readFileSync(await (await knownDownload).path(), 'utf8');
    assert.ok(known.includes('首次可见时间 ' + modelOverride.first_visible_at));
    assert.doesNotMatch(known, /首次可见时间 未知/);
    assert.match(await page.locator('#interval-list').innerText(), /2026-11-18[\s\S]*非正式提醒/);
    assert.equal(await page.evaluate(() => LPPLChart.bandsForAllScales(window.__qaChartData).length), 1);
    modelOverride.stock_meta.evidence = 'fail_i'; await gateReload();
    assert.equal(await page.locator('#interval-list span').count(), 0);
    assert.equal(await page.evaluate(() => LPPLChart.bandsForAllScales(window.__qaChartData).length), 0);
    modelOverride.stock_meta.evidence = 'research_candidate';
    modelOverride.top.scale_windows[0].evidence = 'fail_i'; await gateReload();
    assert.equal(await page.locator('#interval-list span').count(), 0);
    assert.equal(await page.evaluate(() => LPPLChart.bandsForAllScales(window.__qaChartData).length), 0);
    modelOverride.top.scale_windows[0].evidence = 'descriptive'; modelOverride.top.scale_windows[0].n = 0; await gateReload();
    assert.equal(await page.locator('#interval-list span').count(), 0);
    modelOverride.top.scale_windows[0].n = 4; await gateReload();
    assert.match(await page.locator('#interval-list').innerText(), /n=4；历史分位/);
    modelOverride.top.indicators['6-12m'].signal_status = 'not_computed'; await gateReload();
    assert.equal(await page.locator('#interval-list span').count(), 0);
    assert.equal(await page.evaluate(() => LPPLChart.bandsForAllScales(window.__qaChartData).length), 0);
    modelOverride = null;
    pass('candidate bands remain visible, restrictive stock/band evidence and not_computed hide numbers; descriptive keeps n gate');

    modelMissing = true;
    await page.reload(); await page.waitForFunction(() => document.querySelector('#chart-page').dataset.modelStatus === 'missing');
    assert.equal(await page.locator('#chart-page').getAttribute('data-last-close'), marketClose);
    assert.match(await page.locator('#evidence-state').innerText(), /当前没有可用的已发布模型结果/);
    assert.equal(await page.locator('#interval-list button').count(), 0);
    const noModel = page.waitForEvent('download'); await page.locator('#share-card').click();
    const onlyPrice = fs.readFileSync(await (await noModel).path(), 'utf8');
    assert.match(onlyPrice, /暂无模型结果/);
    assert.match(onlyPrice, /LPPLS 日线拟合 暂无结果/);
    assert.doesNotMatch(onlyPrice, /后复权/);
    assert.match(onlyPrice, /首次可见时间 未知/);
    assert.doesNotMatch(onlyPrice, /模型截止|当前研究结果|已发布研究结果|Prediction ID/);
    pass('missing model and failed events keep market candles without invented intervals');

    modelMissing = false;
    const phone = await make(390), mobile = phone.page;
    await mobile.goto(origin + '/chart.html?code=600519&kind=stock');
    await mobile.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    await overflow(mobile); assert.equal(await mobile.locator('#evidence-panel').isVisible(), false);
    await mobile.waitForFunction(() => document.querySelector('#chart-page').dataset.modelStatus === 'ok');
    assert.match(await mobile.locator('#studio-basis').textContent(), /图上行情 未复权.*LPPLS 日线拟合 后复权/);
    if (output) await mobile.screenshot({ path:path.join(output, 'chart-mobile-price.png') });
    const phoneShot = mobile.waitForEvent('download');
    await mobile.locator('#share-screenshot').click();
    const narrow = await phoneShot;
    assert.equal(fs.readFileSync(await narrow.path()).readUInt32BE(16), await mobile.evaluate(() => window.__qaChart.takeScreenshot(false).width));
    if (output) await narrow.saveAs(path.join(output, 'chart-mobile-export.png'));
    await mobile.locator('#evidence-toggle').click();
    assert.equal(await mobile.locator('#evidence-panel').getAttribute('aria-modal'), 'true');
    if (output) await mobile.screenshot({ path:path.join(output, 'chart-mobile-evidence.png'), fullPage:true });
    await mobile.keyboard.press('Escape');
    assert.equal(await mobile.locator('#evidence-panel').isVisible(), false);
    assert.equal(await mobile.evaluate(() => document.activeElement.id), 'evidence-toggle');
    await mobile.locator('#chart-fullscreen').click();
    await mobile.locator('#fullscreen-exit').waitFor({ state:'visible' });
    await mobile.locator('#fullscreen-exit').click();
    assert.equal(await mobile.locator('#chart-fullscreen').getAttribute('aria-pressed'), 'false');
    await overflow(mobile);
    await mobile.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    await mobile.locator('#identity-strip').waitFor({ state:'visible' });
    const mobileIdentity = await mobile.locator('#identity-strip').boundingBox();
    const lastAction = await mobile.locator('#events-retry').boundingBox();
    assert.ok(mobileIdentity.height <= 110 && mobileIdentity.width <= 390);
    assert.ok(lastAction.y + lastAction.height < mobileIdentity.y, 'reserved bottom space keeps the final action above the identity strip');
    assert.match(await mobile.locator('#identity-strip').innerText(), /交易状态：未知/);
    if (output) await mobile.screenshot({ path:path.join(output, 'chart-mobile-sticky-identity.png'), fullPage:false });
    await mobile.evaluate(() => scrollTo(0, 0));
    await mobile.locator('#identity-strip').waitFor({ state:'hidden' });
    if (output) await mobile.screenshot({ path:path.join(output, 'chart-mobile.png'), fullPage:true });
    pass('390px has no overflow; evidence drawer Escape and chart fullscreen exit restore usable page');
    pass('390px scroll identity retains exchange/unit/status and reserved space avoids covering final controls');

    await page.goto(origin + '/chart.html?code=sh000001&asof=2015-06-12');
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    assert.equal(await page.locator('#chart-page').getAttribute('data-model-as-of'), '2015-06-12');
    assert.match(await page.locator('#asof-tag').innerText(), /2015-06-12.*封存回放/);
    assert.ok((await page.locator('#chart-page').getAttribute('data-last-bar-date')) <= '2015-06-12');
    pass('legacy static allowlisted archive remains available without a computation request');
    await page.goto(origin + '/chart.html?code=sh000001&asof=' + indexRaw.asof + '&scale=6-12m&from=research-workspace.html');
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    assert.equal(await page.locator('#chart-page').getAttribute('data-model-as-of'), indexRaw.asof);
    await page.locator('#scale-toggle').click(); await page.locator('[data-scale="3-6m"]').click();
    assert.equal(new URL(page.url()).searchParams.get('asof'), indexRaw.asof);
    assert.match(await page.locator('#asof-notice').innerText(), /只读查看此日期的封存结果。历史重放不等同于当时发布/);
    if (output) await page.screenshot({ path:path.join(output, 'chart-index-archive.png'), fullPage:true });
    pass('exact historical archive keeps cutoff and source context across scale changes');
    await page.locator('#chart-fullscreen').click();
    await page.locator('#fullscreen-exit').waitFor({ state:'visible' });
    await page.locator('[data-drawing-tool="horizontal-line"]').click();
    await page.locator('#chart-host').click({ position:{ x:420, y:180 } });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('lppl.drawings.v1:sh000001') || '{"items":[]}').items.length === 1);
    await page.locator('#fullscreen-exit').click();
    await page.locator('#fullscreen-exit').waitFor({ state:'hidden' });
    closeOnlyReplay = true;
    await page.reload(); await page.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    assert.equal(await page.locator('#chart-page').getAttribute('data-price-mode'), 'close');
    assert.match(await page.locator('#price-mode-note').innerText(), /真实收盘线，不补造 K 线/);
    const seriesState = await page.evaluate(() => ({
      changed: window.__qaInitialPriceSeries !== window.__qaChart.drawingTarget().series,
      eventFired: window.__qaPriceSeriesEvents.length > 0,
      eventMatchesVisible: window.__qaPriceSeriesEvents.at(-1) === window.__qaChart.drawingTarget().series,
      drawingCount: JSON.parse(localStorage.getItem('lppl.drawings.v1:sh000001')).items.length,
    }));
    assert.deepEqual(seriesState, {
      changed:true, eventFired:true, eventMatchesVisible:true, drawingCount:1,
    });
    if (output) await page.screenshot({ path:path.join(output, 'chart-close-only.png'), fullPage:true });
    pass('close-only source reattaches persisted drawings to the visible close series');
    replayReady = false;
    await page.goto(origin + '/chart.html?code=sh000001&asof=2025-08-11');
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.loaded === 'true');
    assert.equal(await page.locator('#chart-page').getAttribute('data-model-as-of'), '2025-08-11');
    assert.ok((await page.locator('#chart-page').getAttribute('data-last-bar-date')) <= '2025-08-11');
    assert.match(await page.locator('#asof-notice').innerText(), /历史重放不等同于当时发布/);
    pass('exact published history frame fallback clips market bars and labels revision limits');
    await page.goto(origin + '/chart.html?code=sh000001&asof=2026-06-26');
    await page.locator('#error-panel').waitFor({ state:'visible' });
    assert.match(await page.locator('#error-message').innerText(), /只读访问未发起计算/);
    assert.notEqual(await page.locator('#chart-page').getAttribute('data-loaded'), 'true');
    await page.goto(origin + '/chart.html?code=sh000001&asof=2026-02-29');
    await page.locator('#error-panel').waitFor({ state:'visible' });
    assert.match(await page.locator('#error-message').innerText(), /历史截止日无效/);
    assert.deepEqual(requests.filter(r => r.method !== 'GET'), []);
    pass('missing/invalid historical dates never display latest or issue POST');
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ passed:checks.length, pageErrors:errors, writes:requests.filter(r => r.method !== 'GET').length }));
  } finally { releaseModel(); await browser.close(); server.close(); }
})().catch(error => { console.error(error); process.exitCode=1; server.close(); });
