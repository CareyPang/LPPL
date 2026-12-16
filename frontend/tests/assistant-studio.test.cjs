'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const app = path.resolve(__dirname, '../app');
const script = fs.readFileSync(path.join(app, 'ai-assistant.js'), 'utf8');

test('assistant uses the existing API only on submit or explicit retry', () => {
  assert.equal(script.match(/root\.LPPL\.askAI\(/g).length, 1);
  assert.doesNotMatch(script, /\bfetch\(|innerHTML\s*=\s*(?:question|r\.text|t)\b/);
  assert.match(script, /function ask\(question\) \{[^}]*input\.value = question\.slice/);
  assert.match(script, /workspace: 'stock'/);
  assert.match(script, /lppl:chart-context/);
  assert.match(script, /if \(request !== controller\) return false/);
  assert.ok(fs.existsSync(path.join(app, 'assistant-studio.css')));
});

// Isolated fixtures only. Every request is intercepted, including localhost.
if (process.env.LPPL_PLAYWRIGHT_MODULE) test('assistant keeps drafts, isolates replay, and never sends a quick prompt or private notes', async t => {
  const { chromium } = require(process.env.LPPL_PLAYWRIGHT_MODULE);
  const browser = await chromium.launch({headless:true, executablePath:process.env.LPPL_BROWSER_EXECUTABLE});
  t.after(() => browser.close());
  const origin = 'http://127.0.0.1:8876';
  const errors = [];
  const page = await browser.newPage({viewport:{width:1440,height:844}, serviceWorkers:'block'});
  page.setDefaultTimeout(4000);
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().method() !== 'GET') return route.abort();
    if (['/app/ai-assistant.js','/app/assistant-studio.css'].includes(url.pathname)) {
      return route.fulfill({path:path.join(app, path.basename(url.pathname))});
    }
    const chart = url.pathname === '/chart.html';
    const content = chart ?
      '<main id="chart-page" data-ai-context="完整图表"><h1 id="asset-name">上证指数</h1><b id="market-date"></b><i id="model-date"></i>' +
      '<div class="terminal-summary">历史区间依据<span data-ai-exclude>私人画线</span></div>' +
      '<section id="terminal-replay-summary">后续最高点</section></main>' :
      '<main><section id="detail-content" hidden><h2 id="detail-heading">贵州茅台</h2>' +
      '<span id="detail-code">600519 · 沪市</span><span id="detail-kind">本机回放 · 2025-03-01</span>' +
      '<div id="detail-summary">本机摘要</div><div data-ai-context="笔记">私人笔记和持仓</div></section></main>';
    return route.fulfill({contentType:'text/html; charset=utf-8', body:'<!doctype html><html lang="zh"><head></head><body>' +
      '<nav class="odn odn-light"><div class="odn-r"></div></nav><button data-ai-ask="区间在哪？">问助手</button>' +
      content + '<script src="/app/ai-assistant.js" data-page="' + (chart ? 'stock' : 'workspace') + '"></script></body></html>'});
  });
  await page.goto(origin + '/chart.html?code=sh000001');
  await page.evaluate(() => {
    window.calls = [];
    window.LPPL = {askAI:async (payload, write, signal) => {
      window.calls.push(payload);
      if (window.calls.length === 1) throw Error('临时网络错误');
      if (payload.question === '另一个问题') return new Promise(resolve => {
        window.late = () => { write('过期回复'); resolve({text:'过期回复'}); };
        window.signal = signal;
      });
      write('模拟回复');
      return {text:'模拟回复', done:true};
    }};
  });
  const input = page.locator('.ai-form textarea');
  await page.locator('[data-ai-ask]').click();
  assert.equal(await input.inputValue(), '区间在哪？');
  await page.locator('.ai-presets button').first().click();
  await input.fill('尚未发送的草稿');
  await page.evaluate(() => { document.querySelector('#market-date').textContent = '行情 2026-01-05'; });
  await page.evaluate(() => {
    document.querySelector('#model-date').textContent = '模型 2026-01-06';
    document.dispatchEvent(new CustomEvent('lppl:chart-context', {detail:{
      name:'上证指数', code:'sh000001', asof:'2026-01-06', period:'日线', indicators:'MA, RSI'
    }}));
  });
  assert.match(await page.locator('.ai-identity').innerText(), /日线 · MA, RSI/);
  assert.equal(await input.inputValue(), '尚未发送的草稿');
  await input.press('Shift+Enter');
  assert.equal(await page.evaluate(() => window.calls.length), 0);
  await input.fill('编辑过的问题');
  await input.press('Enter');
  await page.getByRole('button', {name:'重新发送'}).click();
  assert.equal(await page.locator('.ai-u').count(), 1);
  assert.equal(await page.locator('.ai-a').innerText(), '模拟回复');
  const request = await page.evaluate(() => window.calls.at(-1));
  assert.equal(request.question, '编辑过的问题');
  assert.doesNotMatch(request.context, /后续最高点|私人画线|MA, RSI/);
  await input.fill('另一个问题');
  await input.press('Enter');
  await page.evaluate(() => {
    history.replaceState(null, '', '?code=sh000001&asof=2025-03-01');
    document.querySelector('#model-date').textContent = '模型 2025-03-01';
    document.dispatchEvent(new CustomEvent('lppl:chart-context', {detail:{code:'sh000001', asof:'2025-03-01'}}));
    window.late();
  });
  assert.ok(await page.evaluate(() => window.signal.aborted));
  assert.equal(await page.locator('.ai-msg').count(), 0);
  const replay = await page.evaluate(() => window.LPPLAssistant.context());
  assert.match(replay, /2025-03-01[\s\S]*历史区间依据/);
  assert.doesNotMatch(replay, /2026-|过期回复|后续最高点|私人画线/);
  await input.fill('回放问题');
  await input.press('Enter');
  assert.deepEqual(await page.evaluate(() => window.calls.at(-1).history), []);
  await input.press('Escape');
  assert.equal(await page.locator('.ai-panel').isVisible(), false);
  await page.setViewportSize({width:390,height:844});
  await page.goto(origin + '/research-workspace.html');
  await page.evaluate(() => window.LPPLAssistant.open());
  assert.ok(await input.isDisabled());
  await page.evaluate(() => { document.querySelector('#detail-content').hidden = false; });
  assert.ok(await input.isEnabled());
  assert.equal((await page.locator('.ai-panel').boundingBox()).width, 390);
  assert.ok(await page.locator('.ai-log').evaluate(el => el.scrollWidth <= el.clientWidth));
  const workspace = await page.evaluate(() => window.LPPLAssistant.context());
  assert.match(workspace, /贵州茅台 · 600519[\s\S]*历史回放 · 2025-03-01[\s\S]*本机摘要/);
  assert.doesNotMatch(workspace, /私人笔记|持仓/);
  assert.deepEqual(errors, []);
});
