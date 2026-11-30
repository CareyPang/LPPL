const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

test('EvidenceBadge renders compact tone-coded badge with tooltip detail', () => {
  const code = fs.readFileSync(path.join(ROOT, 'app', 'evidence-badge.js'), 'utf8');
  const ctx = { window: {} };
  ctx.globalThis = ctx;
  vm.runInNewContext(code, ctx);
  const EB = ctx.window.CPEvidenceBadge;
  assert.ok(EB);
  const okHtml = EB.html('passed', { n: 24 });
  assert.match(okHtml, /data-tone="ok"/);
  assert.match(okHtml, /样本外通过/);
  assert.match(okHtml, /样本 n = 24/);

  const warnHtml = EB.html('fail_i_iii');
  assert.match(warnHtml, /data-tone="warn"/);
  assert.match(warnHtml, /未过样本外/);
});

test('CPSCN exposes FCO red bar and first-alert flag renderers', () => {
  const code = fs.readFileSync(path.join(ROOT, 'app', 'scen-style.js'), 'utf8');
  const ctx = { window: {} };
  vm.runInNewContext(code, ctx);
  const S = ctx.window.CPSCN;
  assert.equal(S.FCO, '#D6303A');
  assert.equal(S.FCO_BOT, '#11845A');
  assert.equal(typeof S.drawFcoBar, 'function');
  assert.equal(typeof S.drawFcoBottomBar, 'function');
  assert.equal(typeof S.drawFirstAlert, 'function');

  const ops = [];
  const fakeCtx = {
    save() { ops.push('save'); },
    restore() { ops.push('restore'); },
    beginPath() {},
    moveTo() {},
    lineTo() {},
    arc() { ops.push('arc'); },
    stroke() { ops.push('stroke'); },
    fill() { ops.push('fill'); },
    setLineDash() {},
    measureText() { return { width: 42 }; },
    fillRect(x, y, w, h) { ops.push(['rect', x, y, w, h]); },
    fillText(t) { ops.push(['text', t]); },
  };
  S.drawFcoBar(fakeCtx, { x: 100, w: 6, bottom: 300, maxH: 80, intensity: 0.8, hot: false });
  assert.ok(ops.some((o) => Array.isArray(o) && o[0] === 'rect' && o[4] >= 60));

  S.drawFcoBottomBar(fakeCtx, { x: 140, w: 6, bottom: 300, maxH: 80, intensity: 0.75, hot: true });
  assert.ok(ops.some((o) => Array.isArray(o) && o[0] === 'rect' && o[1] === 137 && o[4] >= 58));

  S.drawFirstAlert(fakeCtx, { x: 120, y: 150, top: 20, bottom: 300, label: '首警 15-05', active: true });
  assert.ok(ops.some((o) => Array.isArray(o) && o[0] === 'text' && o[1] === '首警 15-05'));
});

test('index terminal exposes independent FCO toggle, backtest CTA, and puts cooling dashboard right under verdict', () => {
  const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  assert.match(html, /data-k="fcoTop"/);
  assert.match(html, /data-k="fcoBot"/);
  assert.doesNotMatch(html, /id="bt-cta"/);
  assert.match(html, /id="bt-top"[^>]*>顶部预警记录/);
  assert.match(html, /id="bt-bot"[^>]*>底分事件记录/);
  assert.match(html, /id="legacy-decision-panel"[^>]*aria-label="统一诊断与底部条件"/);
  assert.match(html, /LPPLDecisionPanel\.mount\(\$\('legacy-decision-panel'\)/);
  assert.match(html, /decisionPanel\.render\(R\.decision\)/);
  assert.doesNotMatch(html, /历史实证胜率|30%\s*\/\s*30%\s*\/\s*40%/);
  const verdictIdx = html.indexOf('id="vh"');
  const coolingIdx = html.indexOf('相态与冷却期检查');
  const scalesIdx = html.indexOf('id="phs"');
  assert.ok(verdictIdx > 0 && coolingIdx > verdictIdx && scalesIdx > coolingIdx);
});

test('scale picker shows the two primary scales and folds the rest into 更多尺度', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
  assert.match(html, /const PRIMARY_SCALES = \['6-12m', '12-24m'\];/);
  assert.match(html, /<details class="phs-more"\$\{open \? ' open' : ''\}><summary>更多尺度/);
  // 选中的尺度在折叠区时保持展开；方向键只在可见的格子之间移动。
  assert.match(html, /more\.some\(\(state\) => state\.scale === selectedScale\)/);
  assert.match(html, /button\.offsetParent !== null/);
  // 焦点在展开按钮上时方向键不切换尺度
  assert.match(html, /if \(current < 0\) return;/);
});

test('cluster list always shows the two primary scales and folds other scales that have no interval', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
  assert.match(html, /if \(PRIMARY_SCALES\.includes\(scale\) \|\| hasCluster\) kv\.push\(\[SCN\[scale\], value, ''\]\);/);
  assert.match(html, /kv\.push\(\['其余尺度', foldedScales\.join\('、'\)/);
});
