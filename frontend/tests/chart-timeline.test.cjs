'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { aggregate } = require('../app/chart-timeline.js');

const candle = (date, open, high, low, close, volume) => ({date, open, high, low, close, volume});
test('weekly buckets start on Monday even across a year boundary, using only supplied sessions', () => {
  const rows = [
    candle('2025-01-06',20,26,19,22,0),
    candle('2024-12-30',12,17,11,15,400),
    candle('2025-01-03',17,19,13,18,300),
    candle('2024-12-31',15,22,9,17,200),
    candle('2024-12-29',11,12,9,10,100)
  ];
  const original = structuredClone(rows);
  assert.deepEqual(aggregate(rows, 'w'), [rows[4], candle('2025-01-03',12,22,9,18,900), rows[0]]);
  assert.deepEqual(aggregate(rows, 'm'), [candle('2024-12-31',11,22,9,17,700), candle('2025-01-06',17,26,13,22,300)]);
  assert.deepEqual(aggregate(rows.slice(1).filter(r => r.date <= '2024-12-31'), 'w'),
    [rows[4],candle('2024-12-31',12,22,9,17,600)]);
  assert.deepEqual(rows, original);
});

test('partial OHLC and incomplete volume remain unknown, zero volume and last correction survive', () => {
  const rows = [
    candle('2024-02-27',9,15,6,14,9),
    {date:'2024-02-28',close:11},
    candle('2024-02-29',5,9,4,9,4),
    candle('2024-02-29',7,8,6,7,0),
    candle('2024-02-30',7,18,6,17,100),
    {date:'2024-03-01',close:6, volume:4},
    {date:'2024-03-02',close:0, volume:1}
  ];
  assert.deepEqual(aggregate(rows, 'm'), [{date:'2024-02-29',close:7,volume:null},rows[5]]);
  assert.deepEqual(aggregate(rows, 'd'), [rows[0], {...rows[1],volume:null}, rows[3], rows[5]]);
  assert.deepEqual(aggregate(rows, '60'), []);
  assert.deepEqual(aggregate(null, 'w'), []);
  assert.deepEqual(aggregate([candle('2024-04-01',7,8,6,7,null)], 'w'), [candle('2024-04-01',7,8,6,7,null)]);
});

if (process.env.LPPL_PLAYWRIGHT_MODULE) test('replay clips to a prefix, seeks backwards on holidays and isolates keyboard and timers', async t => {
  const {chromium} = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({headless:true, executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(() => browser.close());
  const origin = 'http://127.0.0.1:8876';
  const page = await browser.newPage({viewport:{width:1440,height:844}, serviceWorkers:'block'});
  page.setDefaultTimeout(2600);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().method() !== 'GET') return route.abort();
    if (['/chart-timeline.js','/chart-timeline.css'].includes(url.pathname)) {
      return route.fulfill({path:path.join(__dirname, '../app', path.basename(url.pathname))});
    }
    return route.fulfill({contentType:'text/html; charset=utf-8', body:
      '<!doctype html><link rel="stylesheet" href="chart-timeline.css">' +
      '<div style="container-type:inline-size;margin:0 18px">' +
      '<button id="studio-replay"><svg width="16" height="16" aria-hidden="true"></svg>逐根回放</button><div id="studio-timeline" data-ai-exclude hidden></div></div>' +
      '<button id="tool" data-drawing-tool="line" aria-pressed="false">画线</button>' +
      '<div style="display:none"><div aria-modal="true"></div></div>' +
      '<script src="chart-timeline.js"></script>'});
  });
  await page.goto(origin);
  await page.evaluate(() => {
    window.framesShown = [];
    window.rows = ['2025-01-02','2025-01-03','2025-01-06','2025-01-07','2025-01-08','2025-01-09'].map(date => ({date}));
    window.player = ChartTimeline.attach({onChange:n => framesShown.push(n)});
    player.setBars(rows, 'd');
  });
  const last = () => page.evaluate(() => framesShown.at(-1));
  await page.click('#studio-replay');
  assert.equal(await last(), 4);
  for (const width of [1440,390,320]) {
    await page.setViewportSize({width,height:844});
    assert.ok(await page.locator('#studio-timeline').evaluate(el => el.scrollWidth <= el.clientWidth));
  }
  await page.keyboard.press('ArrowLeft');
  assert.equal(await last(), 3);
  await page.keyboard.press('ArrowRight');
  assert.equal(await last(), 4);
  await page.evaluate(() => document.querySelector('#tool').setAttribute('aria-pressed', 'true'));
  await page.keyboard.press('ArrowRight');
  assert.equal(await last(), 4);
  await page.evaluate(() => document.querySelector('#tool').setAttribute('aria-pressed', 'false'));
  await page.fill('#timeline-date', '2025-01-05');
  await page.click('#timeline-go');
  assert.equal(await last(), 2);
  assert.equal(await page.inputValue('#timeline-date'), '2025-01-03');
  await page.keyboard.press('ArrowLeft'); // focused button keeps its own keyboard behavior
  assert.equal(await last(), 2);
  await page.click('#timeline-prev');
  assert.ok(await page.isDisabled('#timeline-prev'));
  await page.locator('#timeline-range').evaluate(el => {
    el.value = '5'; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change'));
  });
  assert.equal(await last(), 5);
  await page.selectOption('#timeline-speed', '4');
  await page.focus('#studio-timeline');
  await page.keyboard.press('Space');
  await page.waitForFunction(() => document.querySelector('#timeline-play').textContent === '重播');
  assert.equal(await last(), 6);
  assert.ok(await page.evaluate(() => player.active()));
  await page.evaluate(() => {
    document.querySelector('#timeline-play').click();
    window.dispatchEvent(new Event('pagehide'));
  });
  assert.equal(await last(), 1);
  assert.equal(await page.innerText('#timeline-play'), '播放');
  await page.click('#timeline-exit');
  assert.equal(await page.locator('#studio-replay svg').count(), 1);
  assert.equal(await page.locator('#studio-replay').textContent(), '逐根回放');
  assert.equal(await last(), null);
  await page.click('#studio-replay');
  await page.click('#timeline-play');
  await page.evaluate(() => player.setBars([], '60'));
  assert.ok(await page.isHidden('#studio-replay'));
  assert.ok(!await page.evaluate(() => player.active()));
  assert.equal(await last(), 4);
  await page.evaluate(() => { player.setBars(rows, 'm'); player.stop(); });
  assert.equal(await last(), 4);
  assert.equal((await page.evaluate(() => framesShown)).filter(n => n === null).length, 1);
  assert.deepEqual(errors, []);
});
