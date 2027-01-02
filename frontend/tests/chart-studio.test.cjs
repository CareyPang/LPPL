const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = path.resolve(__dirname, '..');
const fixture = name => path.join(__dirname, 'fixtures', name);
const html = fs.readFileSync(path.join(base, 'chart.html'), 'utf8');

test('professional studies are opt-in at the chart page and do not import market adapters', () => {
  const modules = ['chart-tools','chart-indicators','chart-studio','chart-page'].map(id => html.indexOf('src="app/'+id+'.js"'));
  assert.ok(modules.every((offset, i) => offset > 0 && (!i || offset > modules[i-1])));
  assert.match(html, /行情工具，不作信号/);
  const js = fs.readFileSync(path.join(base, 'app', 'chart-studio.js'), 'utf8');
  assert.doesNotMatch(js, /\bfetch\(|\.stock\.|\.loadMarket\(|\.setIntraday\(|\.createChart\(/);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('studies, logical range and late period responses on the real chart', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({executablePath:process.env.LPPL_BROWSER_EXECUTABLE, headless:true});
  t.after(() => browser.close());
  for (const width of [1440,390]) {
    const page = await browser.newPage({viewport:{width,height:900}, reducedMotion:'reduce'});
    const errors = [], calls = [], origin = 'http://localhost';
    let release;
    const pending = new Promise(done => { release = done; });
    const files = {
      '/market':'stock_600519_market.json', '/lab/mock/data/stock/600519.json':'stock_600519.json',
      '/lab/mock/data/sh000001_latest.json':'sh000001_latest.json',
      '/lab/mock/data/sh000001_history.json':'sh000001_history.json'
    };
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(5500);
    await page.route('**/*', async route => {
      const url = new URL(route.request().url()), name = url.pathname;
      const headers = {'access-control-allow-origin':'*'};
      if (name === '/kline') {
        const period = url.searchParams.get('period');
        calls.push(period);
        const data = JSON.parse(fs.readFileSync(fixture('stock_600519_kline_30.json'), 'utf8'));
        if (period === '30') await pending;
        // The first 60m response is mismatched. Use a synthetic hourly fixture only
        // on retry to check recovery, never as market history or a performance result.
        if (period === '60' && calls.filter(id => id === '60').length > 1) {
          data.period = '60';
          data.bars = data.bars.filter((_, i) => i%2 === 1);
        }
        return route.fulfill({json:data,headers});
      }
      if (files[name]) return route.fulfill({path:fixture(files[name]),contentType:'application/json',headers});
      const file = path.resolve(base, '.' + name);
      if (name === '/app/lppl-chart.js') {
        // Isolated spy for chart identity and logical range, never shipped with the page.
        return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(file,'utf8') +
          '\nconst oldMount=LPPLChart.mount;window.mounts=0;LPPLChart.mount=(...args)=>{window.mounts++;return window.testChart=oldMount(...args)};'});
      }
      if (url.origin === origin && file.startsWith(base+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) return route.fulfill({path:file});
      return route.fulfill({status:404,body:'{}',headers});
    });
    const ready = () => page.waitForSelector('#chart-page[data-loaded="true"] #studio-values span');
    const settle = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const range = () => page.evaluate(() => testChart.getVisibleRange());
    function same(a,b) {
      assert.ok(Math.abs(a.from-b.from) < .2 && Math.abs(a.to-b.to) < .2, JSON.stringify({a,b}));
    }
    // Only the app and chart state below are prerequisites. Avoid waiting for
    // the window load event of unrelated assets on a busy test machine.
    await page.goto(origin + '/chart.html?kind=stock&code=600519', {waitUntil:'domcontentloaded'});
    await ready();
    await page.waitForFunction(() => document.querySelector('#chart-page').dataset.modelStatus !== 'loading');
    await settle();
    const n = JSON.parse(fs.readFileSync(fixture('stock_600519_market.json'),'utf8')).price.length;
    await page.click('#strategy-open');
    assert.equal(await page.inputValue('#paper-strategy'), '');
    assert.equal(await page.isDisabled('#paper-form button[type=submit]'),true);
    assert.match(await page.innerText('#paper-method'),/未经检验/);
    await page.selectOption('#paper-strategy','numericFile');
    await page.fill('#paper-form input[name=capital]','1000000');
    await page.setInputFiles('#paper-csv',{name:'test.csv',mimeType:'text/csv',
      buffer:Buffer.from('time,LPPL_BS\n2026-11-11,1\n2026-11-12,0\n2026-11-13,-1\n')});
    await page.click('#paper-form button');
    assert.match(await page.innerText('#paper-error'),/核对/);
    await page.check('#paper-match');
    await page.click('#paper-form button');
    await page.waitForSelector('#paper-log li');
    assert.equal(await page.locator('#paper-log li').count(),2);
    assert.match(await page.evaluate(()=>testChart.paperFillLabel('2026-11-12')), /B 买入/);
    assert.match(await page.evaluate(()=>testChart.paperFillLabel('2026-11-16')), /S 卖出/);
    await page.click('#paper-show');
    await page.click('#paper-earlier');
    assert.match(await page.innerText('#paper-locator'),/2026-11-12/);
    await page.fill('#timeline-date','2026-11-11');
    await page.click('#timeline-go');
    assert.equal(await page.locator('#paper-log li').count(),0);
    assert.equal(await page.evaluate(()=>testChart.paperFillLabel('2026-11-16')), '');
    await page.click('#timeline-exit');
    await page.click('[data-range="60"]');
    await settle();
    const view = await range();
    assert.ok(view.to - view.from < 66);
    const timing = await page.evaluate(async () => {
      const values = [];
      const buttons = document.querySelectorAll('#studio-panels button');
      for (let cycle=0; cycle<3; cycle++) for (const b of buttons) {
        const start = performance.now();
        b.click();
        values.push(performance.now()-start);
        await new Promise(requestAnimationFrame);
      }
      return values;
    });
    t.diagnostic(width + 'px local click handlers, 18 samples in ms ' + timing.map(v => v.toFixed(1)).join(' '));
    await settle();
    same(view,await range());
    if (width === 1440) {
      await page.evaluate(() => LPPLAssistant.open());
      await settle();
      assert.ok((await page.locator('#chart-host').boundingBox()).width > 650);
      assert.ok((await page.locator('.meta-card').boundingBox()).width > 290);
      same(view,await range());
      await page.evaluate(() => LPPLAssistant.close());
      await settle();
      same(view,await range());
    }
    await page.focus('[data-panel=volume]');
    await page.keyboard.press('ArrowRight');
    assert.match(await page.textContent('#studio-sub-values'), /DIF/);
    await page.click('[data-study=ema]');
    await page.click('[data-study=boll]');
    await page.click('[data-panel=rsi]');
    await page.click('#studio-settings');
    await page.fill('input[name=macdFast]','45');
    await page.click('#study-dialog button[type=submit]');
    assert.match(await page.textContent('#study-error'),/快线/);
    await page.fill('input[name=macdFast]','10');
    await page.fill('input[name=rsiPeriod]','7');
    await page.click('#study-dialog button[type=submit]');
    await settle();
    assert.match(await page.textContent('#studio-sub-values'),/RSI 7/);
    same(view,await range());
    await page.click('[data-range="reset"]');
    await settle();
    const reset = await range();
    // Reset should include the last bar with at least 120 preceding sessions.
    assert.ok(reset.from <= n-121 && reset.to >= n-1 && reset.to <= n+4, JSON.stringify(reset));
    await page.click('[data-range="60"]');
    await settle();
    await page.click('button[data-period="30"]');
    await page.click('button[data-period="60"]');
    await page.waitForFunction(() => document.querySelector('#intraday-notice').textContent.includes('读取失败'));
    assert.equal(await page.evaluate(() => LPPLChartContext.period), '日线');
    await page.click('button[data-period="30"]');
    await page.click('button[data-period="d"]');
    release();
    await page.waitForLoadState('networkidle');
    assert.equal(await page.evaluate(() => LPPLChartContext.period), '日线');
    await page.click('button[data-period="30"]');
    await page.waitForSelector('#obv-caption');
    await settle();
    assert.match(await page.textContent('#studio-sub-values'), /OBV/);
    await page.click('button[data-period="d"]');
    await settle();
    same(view,await range());
    await page.click('button[data-period="60"]');
    await page.waitForFunction(() => LPPLChartContext.period === '60 分钟');
    await page.click('button[data-period="30"]');
    await page.waitForFunction(() => LPPLChartContext.period === '30 分钟');
    await page.click('button[data-period="d"]');
    await settle();
    same(view,await range());
    assert.equal(await page.evaluate(() => window.mounts),1);
    assert.deepEqual(calls,['30','60','60']);
    await page.goto(origin + '/chart.html?kind=index&code=sh000001', {waitUntil:'domcontentloaded'});
    await ready();
    assert.match(await page.textContent('#studio-values'), /EMA12/);
    assert.match(await page.textContent('#studio-sub-values'), /RSI 7/);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth<=innerWidth), true);
    // Period changes and playback reuse the real chart. Compare actual candle
    // timestamps, not just the labels next to the player.
    const candles = () => page.evaluate(() =>
      testChart.drawingTarget().series.data().filter(row => row.close != null).map(row => row.time));
    const daily = await candles();
    await page.focus('#chart-host');
    await page.keyboard.press('w');
    await settle();
    const weekly = await candles();
    assert.ok(weekly.length < daily.length && weekly.at(-1) === daily.at(-1));
    await page.keyboard.press('m');
    await settle();
    assert.ok((await candles()).length < weekly.length);
    await page.keyboard.press('d');
    await settle();
    assert.deepEqual(await candles(),daily);
    await page.keyboard.press('r');
    await settle();
    const replay = await candles();
    assert.ok(replay.length > 1 && replay.length < daily.length);
    assert.deepEqual(replay,daily.slice(0,replay.length));
    assert.equal(await page.isVisible('#terminal-alert-status'),false);
    assert.equal(await page.isVisible('#evidence-toggle'),false);
    assert.equal(await page.evaluate(() => LPPLChartContext.asof),replay.at(-1));
    await page.keyboard.press('ArrowLeft');
    await settle();
    assert.deepEqual(await candles(),replay.slice(0,-1));
    await page.keyboard.press('w');
    assert.equal(await page.isDisabled('button[data-period=w]'),true);
    assert.equal(await page.isVisible('.odm-bg'),false);
    assert.deepEqual(await candles(),replay.slice(0,-1));
    await page.fill('#timeline-date',daily[0]);
    await page.click('#timeline-go');
    await settle();
    assert.deepEqual(await candles(),[daily[0]]);
    assert.equal(await page.isDisabled('#timeline-prev'),true);
    await page.click('#timeline-next');
    await settle();
    assert.deepEqual(await candles(),daily.slice(0,2));
    await page.click('#paper-toggle');
    await page.click('#paper-form button');
    await page.click('#paper-buy');
    assert.match(await page.textContent('#paper-status'), /待下一根/);
    assert.equal(await page.locator('#paper-log li').count(),0);
    await page.click('#paper-step');
    assert.equal(await page.locator('#paper-log li').count(),1);
    assert.equal(await page.locator('#paper-chart polyline').count(),3);
    assert.match(await page.textContent('#paper-log'),new RegExp(daily[1]+' → '+daily[2]));
    await page.click('#timeline-prev');
    assert.equal(await page.locator('#paper-log li').count(),0);
    assert.equal(await page.isVisible('#paper-cancel'),false);
    await page.click('#timeline-exit');
    assert.equal(await page.isVisible('#chart-paper'),false);
    await settle();
    assert.deepEqual(await candles(),daily);
    assert.equal(await page.isVisible('#terminal-alert-status'),true);
    assert.equal(await page.evaluate(() => window.mounts),1);
    assert.deepEqual(errors,[]);
    await page.close();
  }
});
