/* 研究助手（DeepSeek）：只把页面上已经显示的内容发给 Worker /ai；不读取、不计算业务数据。
   用法：<script src="app/ai-assistant.js" data-page="home|stock|index|backtest|market|tools|alert|workspace"></script>
   [data-ai-context="标题"] 标记要带上的页面区块（隐藏的不带）；[data-ai-anchor] 是窄屏时对话框插入的位置（其后）。 */
(function (root) {
  'use strict';
  var PRESETS = {
    home: ['7 个指数现在的风险状态怎么看？', '今日摘要里的几项分别表示什么？', '占比为什么不是概率？', '顶部聚类区间是什么意思？'],
    chart: ['哪些顶部区间仍然有效？', '哪些尺度支持这个判断？', '行情和模型的日期一致吗？'],
    stock: ['这只股票的研究结果怎么看？', '不同尺度的判断一致吗？', '没有聚类和未计算有什么区别？'],
    workspace: ['这份摘要里最值得关注什么？', '哪些尺度还缺数据？', '下一步可以核对哪些证据？'],
    index: ['现在的顶部聚类区间是什么意思？', '主簇和次级簇有什么区别？', '占比为什么不是概率？',
      '各尺度的证据等级说明了什么？', '拟合明细里的窗口数和合格拟合数是什么？', '历史背景这一块怎么看？'],
    backtest: ['这张回测图怎么读？', '提醒明细每一行是什么意思？', '“顶相对主簇”的早于、落在、晚于说明什么？',
      '为什么事后确认的顶不算命中率？', '开发段、校准段、测试段有什么区别？'],
    market: ['市场摘要里有哪些重要变化？', '市场宽度和指数变化一致吗？', '哪些指数的观察区间有变化？'],
    tools: ['这些工具的计算方式是什么？', '房贷等额本息和等额本金有什么区别？'],
    alert: ['顶部区间为什么只写区间不写日期？', '底分没评分是什么意思？', '期权隐含波动范围是怎么算出来的？'],
  };
  // 保持 Worker 已有页面枚举，专业图表仍使用 stock。
  var API_PAGE = { alert: 'market', workspace: 'stock' };
  var MAX_CONTEXT = 8000, MAX_KEEP = 12, MAX_SEND = 6, WIDE = 1200;
  var HOME_STORAGE_KEY = 'lppl.assistant.home';
  var me = document.currentScript;
  var page = (me && me.dataset.page) || 'stock';
  var defaultOpen = !!(me && me.dataset.default === 'open');

  var view = document.getElementById('chart-page') ? 'chart' : page;
  var chartContext = root.LPPLChartContext || {};
  var titles = { stock: '个股分析', index: '指数分析', home: '市场概览', chart: '专业图表',
    backtest: '历史回测', market: '市场复盘', workspace: '我的研究', tools: '工具', alert: '预警中心' };
  function textOf(selector) {
    var el = document.querySelector(selector);
    if (!el || el.closest('[hidden]')) return '';
    var value = clean(el.textContent);
    return value === '—' || /^(加载中|正在读取)/.test(value) ? '' : value;
  }
  function day(value) { return (String(value || '').match(/\b\d{4}-\d{2}-\d{2}\b/) || [''])[0]; }
  function scope() {
    var q = new URLSearchParams(location.search);
    var code = q.get('code') || q.get('sym') || q.get('s') || '';
    var replay = day(q.get('asof')), name = '', date = '', market = '', caption = '', scale = '', pending = false;
    if (view === 'chart') {
      code = chartContext.code || code;
      name = textOf('#asset-name') || chartContext.name || '';
      market = day(textOf('#market-date'));
      if (chartContext.replay) {
        var cursor = day(chartContext.asof);
        return {label:[name,code].filter(Boolean).join(' · '), stamp:'行情逐根回放 · ' + cursor,
          caption:chartContext.period, replay:cursor, code:code, draft:'price-replay:' + code,
          key:'price-replay:' + code + ':' + cursor, pending:true, priceOnly:true};
      }
      var modelDay = day(textOf('#model-date'));
      date = modelDay || day(chartContext.asof);
      scale = textOf('#scale-current');
      caption = [chartContext.period, chartContext.indicators, scale].filter(Boolean).join(' · ');
      pending = !!replay && date !== replay;
    } else if (view === 'workspace') {
      name = textOf('#detail-heading');
      code = textOf('#detail-code').split(' · ')[0];
      var tag = textOf('#detail-kind');
      date = day(tag);
      replay = /^本机回放/.test(tag) ? date : '';
    } else if (view === 'stock') {
      var quote = textOf('#market-name').split(' · ');
      name = quote[0] || textOf('#stock-name');
      code = quote[1] || code;
      var stamp = textOf('#market-date');
      market = day(stamp.match(/行情截至\s*(\d{4}-\d{2}-\d{2})/)?.[1]);
      date = day(stamp.split('模型截至')[1]) || day(textOf('#asof'));
      if (/历史补算/.test(stamp)) replay = day(stamp);
      pending = !!replay && !/历史补算/.test(stamp);
    } else if (view === 'index') {
      name = textOf('#sym-n');
      date = day(document.querySelector('#asof')?.value);
    } else {
      date = day(textOf('#asof') || textOf('.odn-asof'));
    }
    var label = [name || titles[view], code !== name ? code : ''].filter(Boolean).join(' · ');
    var stampText = replay ? '历史回放 · ' + replay :
      [market && '行情 ' + market, date && (view === 'stock' || view === 'chart' ? '模型 ' : '截至 ') + date].filter(Boolean).join(' · ');
    var draft = [view, code || name, replay || 'current'].join(':');
    return { label: label, stamp: stampText, caption: caption, replay: replay, code: code, draft: draft, pending: pending, scale: scale,
      key: ['lppl.ai.v2', draft, replay || date, replay ? '' : market, scale, q.get('rule') || ''].join(':') };
  }
  function preferenceKey() {
    if (page === 'home') return HOME_STORAGE_KEY;
    var filename = root.location.pathname.split('/').pop() || 'index.html';
    return 'lppl.assistant.wide:' + filename;
  }
  function readPreference() {
    try {
      var value = root.localStorage.getItem(preferenceKey());
      if (value === '1') return true;
      if (value === '0') return false;
    } catch (e) { /* optional */ }
    return defaultOpen;
  }
  function writePreference(open) {
    try { root.localStorage.setItem(preferenceKey(), open ? '1' : '0'); } catch (e) { /* optional */ }
  }
  function loadHistory(key) {
    try {
      var v = JSON.parse(localStorage.getItem(key) || '[]');
      return Array.isArray(v) ? v.filter(function (m) {
        return m && (m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string';
      }).slice(-MAX_KEEP) : [];
    } catch (e) { return []; }
  }
  function shown(el) {
    if (!el.isConnected || el.closest('[hidden]')) return false;
    // display:contents 的容器自己没有盒子，看它的子元素
    if (root.getComputedStyle(el).visibility !== 'visible') return false;
    if (root.getComputedStyle(el).display === 'contents') {
      return Array.prototype.some.call(el.children, shown);
    }
    var r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  }
  function clean(text) { return String(text || '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim(); }
  function collectContext() {
    var active = scope();
    var parts = [active.label, active.stamp].filter(Boolean);
    if (active.priceOnly) return parts.concat('逐根回放只显示行情，未附带模型结论。').join('\n');
    if (active.pending) return parts.concat('尚未读到所选日期的结果。').join('\n');
    if (active.scale) parts.push('当前尺度 ' + active.scale);
    var asof = document.querySelector('.odn-asof');
    if (!active.stamp && view !== 'workspace' && asof && shown(asof) && clean(asof.innerText)) parts.push('页面日期：' + clean(asof.innerText));
    // 只取明确允许的区块。图表的后来走势和画线、工作区的持仓与笔记均不在范围内。
    var blocks;
    if (view === 'chart') {
      blocks = { '.terminal-summary': '提醒与区间', '#evidence-panel': '区间与证据', '#model-status': '模型状态' };
      if (!active.replay) blocks['#decision-panel-host'] = '综合判断';
    } else if (view === 'workspace') {
      blocks = { '#detail-summary': '选中标的的研究摘要' };
    } else if (view === 'stock' && active.replay) {
      blocks = { '#summary': '历史分析' };
    } else if (view === 'index' && active.replay) {
      blocks = { '.side-lead': '结论与顶部聚类', '#kv': '顶部聚类时间', '#cluster-note': '区间说明' };
    }
    document.querySelectorAll(blocks ? Object.keys(blocks).join(',') : '[data-ai-context]').forEach(function (el) {
      if (!shown(el)) return;
      if (el.closest('[data-ai-exclude]')) return;
      var t = clean(el.innerText);
      el.querySelectorAll('[data-ai-exclude]').forEach(function (excluded) {
        var privateText = clean(excluded.innerText);
        if (privateText) t = t.split(privateText).join('').trim();
      });
      var heading = blocks ? blocks[Object.keys(blocks).find(function (key) { return el.matches(key); })] : el.getAttribute('data-ai-context');
      if (t) parts.push('【' + heading + '】\n' + t);
    });
    var out = parts.join('\n\n');
    var marker = '\n（页面内容较长，已截断）';
    return out.length > MAX_CONTEXT ? out.slice(0, MAX_CONTEXT - marker.length) + marker : out;
  }

  var css = document.createElement('style');
  css.textContent =
    '.ai-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;flex:none;height:32px;padding:0 12px;border-radius:8px;border:1px solid transparent;background:#315CF5;color:#fff;font:600 13px sans-serif;cursor:pointer;white-space:nowrap}' +
    '.ai-btn:hover,.odn:not(.odn-light) .ai-btn:hover{background:#2447c9}' +
    '.ai-btn[aria-expanded="true"],.odn:not(.odn-light) .ai-btn[aria-expanded="true"]{background:#1d3aa8}' +
    '.ai-btn svg{width:14px;height:14px;flex:none}' +
    '.ai-switch{display:none;align-items:center;gap:7px;height:34px;padding:0 8px;border:1px solid #d6dae3;border-radius:999px;background:#fff;color:#4c525e;font:600 12px/1 sans-serif;cursor:pointer;white-space:nowrap}' +
    '.ai-switch:focus-visible{outline:3px solid rgba(49,92,245,.18);outline-offset:2px}' +
    '.ai-switch i{position:relative;display:block;width:30px;height:18px;border-radius:999px;background:#aeb6c4;transition:background .15s;flex:none}' +
    '.ai-switch i::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;box-shadow:0 1px 2px rgba(19,23,34,.25);transition:transform .15s}' +
    '.ai-switch[aria-checked="true"]{border-color:#b9caff;background:#f5f8ff;color:#1f5fd6}' +
    '.ai-switch[aria-checked="true"] i{background:#315cf5}' +
    '.ai-switch[aria-checked="true"] i::after{transform:translateX(12px)}' +
    '.ai-ask-inline{display:inline-flex;align-items:center;justify-content:center;vertical-align:middle;height:28px;margin-left:8px;padding:0 9px;border:1px solid #315CF5;border-radius:6px;background:#fff;color:#315CF5;font:600 12px/1 sans-serif;white-space:nowrap;cursor:pointer}' +
    '.ai-ask-inline:hover{background:#f2f5ff}' +
    '.ai-panel{box-sizing:border-box;background:#fff;color:#131722;border:1px solid #e3e7ee;display:flex;flex-direction:column;font:14px/1.6 sans-serif;padding:0}' +
    '.ai-panel[hidden]{display:none}' +
    '.ai-panel [hidden]{display:none!important}' +
    '@media (min-width:' + WIDE + 'px){.ai-switch{display:inline-flex}.ai-btn{display:none}' +
    '.ai-panel.ai-dock{position:fixed;top:0;left:208px;right:auto;bottom:0;width:340px;z-index:65;border-width:0 1px 0 0}}' +
    '@media (max-width:' + (WIDE - 1) + 'px){.ai-switch{display:none!important}.ai-panel{margin:12px 0;border-radius:10px;max-height:72vh}.ai-panel .ai-log{min-height:120px}.ai-btn{padding:0 8px}}' +
    '@media (max-width:760px){.ai-btn{display:none!important}.ai-panel:not([hidden]){position:fixed;top:52px;right:0;bottom:0;left:0;width:100vw;height:calc(100vh - 52px);height:calc(100dvh - 52px);max-height:none;margin:0;border:0;border-radius:0;z-index:120}.ai-panel .ai-log{min-height:0}}';
  document.head.appendChild(css);

  var styles = document.createElement('link');
  styles.rel = 'stylesheet';
  styles.href = new URL('assistant-studio.css', me?.src || new URL('app/', document.baseURI)).href;
  document.head.appendChild(styles);

  var panel = document.createElement('section');
  panel.className = 'ai-panel';
  panel.id = 'assistant-studio';
  panel.dataset.aiExclude = 'true';
  var navHeader = document.querySelector('.odn');
  if (navHeader && !navHeader.classList.contains('odn-light')) panel.classList.add('ai-theme-dark');
  panel.hidden = true;
  panel.setAttribute('aria-label', '研究助手');
  panel.innerHTML =
    '<div class="ai-head"><b>研究助手</b><button type="button" class="ai-clear">清空对话</button>' +
    '<button type="button" class="ai-x" aria-label="关闭研究助手" title="关闭研究助手 (Esc)">×</button></div>' +
    '<div class="ai-identity" role="status"><strong></strong><span></span><small></small></div>' +
    '<div class="ai-log">' +
      '<div class="ai-presets"><svg class="ai-mark" viewBox="0 0 92 68" fill="none" aria-hidden="true">' +
        '<g stroke="currentColor" stroke-width="1.5" transform="translate(46 34)">' +
        [0, 22, 44, 66, 88, 110, 132, 154].map(function (angle) {
          return '<ellipse rx="32" ry="15" transform="rotate(' + angle + ')" opacity="' + (.4 + angle / 260) + '"/>';
        }).join('') + '</g><circle fill="currentColor" cx="46" cy="34" r="4"/></svg>' +
      '<h2>想先弄清哪一点？</h2><p>选择一个问题，改好后再发送。</p></div>' +
      '<div class="ai-thread" role="log" aria-live="polite" aria-label="对话记录"></div>' +
    '</div>' +
    '<form class="ai-form"><textarea maxlength="500" rows="2" placeholder="输入研究问题…" aria-label="输入问题"></textarea>' +
    '<div class="ai-actions"><span>Shift + Enter 换行</span><button type="button" class="ai-stop" hidden>停止</button>' +
    '<button type="submit">发送 ↑</button></div></form>' +
    '<p class="ai-note">发送时会将问题、本页相关摘要和近期对话交给 DeepSeek 解读。对话记录保存在本机。</p>';
  var log = panel.querySelector('.ai-log'), thread = panel.querySelector('.ai-thread');
  var presets = panel.querySelector('.ai-presets'), identity = panel.querySelector('.ai-identity');
  var form = panel.querySelector('.ai-form'), input = form.querySelector('textarea'), send = form.querySelector('[type="submit"]');
  var stop = form.querySelector('.ai-stop'), clear = panel.querySelector('.ai-clear');
  var historyKey = '', draftKey = '', history = [], controller = null, inFlight = '';
  var drafts = new Map();
  var questions = PRESETS[view] || PRESETS.stock;
  if (view === 'workspace') {
    panel.querySelector('.ai-note').textContent = '问题、当前标的摘要和近期对话会发给 DeepSeek。不会附带笔记、持仓或其他自选。';
    var choose = document.createElement('button');
    choose.type = 'button';
    choose.textContent = '返回研究清单';
    choose.addEventListener('click', function () {
      toggle(false, true);
      document.querySelector('#watch-heading')?.focus();
    });
    presets.appendChild(choose);
  }
  questions.forEach(function (q) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = q;
    b.addEventListener('click', function () { ask(q); });
    presets.appendChild(b);
  });

  function setBusy(value) {
    send.hidden = value;
    stop.hidden = !value;
    presets.querySelectorAll('button').forEach(function (b) { b.disabled = value; });
  }
  function cancel() {
    if (controller) controller.abort();
    controller = null;
    inFlight = '';
    setBusy(false);
  }
  function refreshScope() {
    var active = scope();
    var emptyWorkspace = view === 'workspace' && !active.code;
    var identityText = [active.label, active.stamp || (emptyWorkspace ? '尚未选择标的' : '以各区块标注的日期为准'), active.pending ? '尚未读到该日结果' : active.caption];
    Array.from(identity.children).forEach(function (node, i) {
      if (node.textContent !== identityText[i]) node.textContent = identityText[i];
    });
    if (historyKey === active.key) return false;
    if (controller && !input.value) input.value = inFlight;
    cancel();
    if (view === 'workspace') {
      presets.querySelector('h2').textContent = emptyWorkspace ? '从研究清单开始' : '想先弄清哪一点？';
      presets.querySelector('p').textContent = emptyWorkspace ? '选好标的后，可在这里解读公开结果。' : '选择一个问题，改好后再发送。';
      presets.querySelectorAll('button').forEach(function (b) { b.hidden = b === choose ? !emptyWorkspace : emptyWorkspace; });
      input.disabled = send.disabled = emptyWorkspace;
    }
    // 行情先到、模型后到时更新对话分区，保留同一标的正在编辑的草稿。
    if (draftKey !== active.draft) {
      if (input.value) drafts.set(draftKey, input.value);
      else drafts.delete(draftKey);
      draftKey = active.draft;
      input.value = drafts.get(draftKey) || '';
    }
    historyKey = active.key;
    history = loadHistory(historyKey);
    render();
    return true;
  }
  function saveHistory() {
    try { localStorage.setItem(historyKey, JSON.stringify(history)); } catch (e) { /* optional */ }
  }
  function bubble(role, text) {
    var d = document.createElement('div');
    d.className = 'ai-msg ' + (role === 'user' ? 'ai-u' : 'ai-a');
    d.textContent = text;
    thread.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }
  function tidy(text) { return String(text).replace(/\*\*/g, '').replace(/^#{1,6}\s*/gm, ''); }
  function render() {
    thread.textContent = '';
    presets.hidden = !!history.length;
    clear.hidden = !history.length;
    history.forEach(function (m) { bubble(m.role, m.role === 'assistant' ? tidy(m.content) : m.content); });
    if (!history.length) log.scrollTop = 0;
  }
  // 所有快捷入口只填草稿。发送和重试均要求用户明确操作。
  function ask(question) {
    refreshScope();
    input.value = question.slice(0, 500);
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }
  function failed(out, text, question, allowRetry) {
    out.classList.add('ai-err');
    out.textContent = text;
    var retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = allowRetry ? '重新发送' : '修改问题';
    retry.addEventListener('click', function () {
      if (!out.isConnected || refreshScope()) return;
      if (allowRetry) submitQuestion(question);
      else ask(question);
    });
    out.appendChild(retry);
    log.scrollTop = log.scrollHeight;
  }
  async function submitQuestion(question) {
    question = String(question || '').trim().slice(0, 500);
    if (!question || controller || refreshScope() || send.disabled) return;
    if (input.value.trim() === question) input.value = '';
    render();
    clear.hidden = false;
    presets.hidden = true;
    var prior = history.slice(-MAX_SEND);
    var payload = { page: API_PAGE[page] || page, question: question, context: collectContext(), history: prior };
    var encoder = new TextEncoder();
    while (prior.length && encoder.encode(JSON.stringify(payload)).length > 60000) prior.shift();
    bubble('user', question);
    var out = bubble('assistant', '正在解读本页内容…');
    setBusy(true);
    inFlight = question;
    var request = controller = new AbortController();
    var key = historyKey;
    function current() {
      if (request !== controller) return false;
      if (scope().key === key) return true;
      refreshScope();
      return false;
    }
    try {
      if (!root.LPPL || typeof root.LPPL.askAI !== 'function') throw new Error('研究助手未加载。');
      var r = await root.LPPL.askAI(payload, function (t) {
        if (!current() || request.signal.aborted) return;
        var atEnd = log.scrollHeight - log.clientHeight - log.scrollTop < 35;
        out.textContent = tidy(t);
        if (atEnd) log.scrollTop = log.scrollHeight;
      }, request.signal);
      if (!current()) return;
      if (request.signal.aborted) return failed(out, '已停止回答。', question, true);
      if (r.blocked) return failed(out, '这条回答涉及买卖建议或目标价。可以改问区间含义或证据等级。', question, false);
      if (!r.text || r.done === false) return failed(out, '未收到完整回答，请稍后重试。', question, true);
      out.textContent = tidy(r.text);
      history.push({ role: 'user', content: question }, { role: 'assistant', content: r.text });
      history = history.slice(-MAX_KEEP);
      saveHistory();
    } catch (e) {
      if (!current()) return;
      failed(out, request.signal.aborted ? '已停止回答。' : (e.message || '暂时无法回答，请稍后再试。'), question, true);
    } finally {
      if (request === controller) { controller = null; inFlight = ''; setBusy(false); }
    }
  }
  stop.addEventListener('click', function () { if (controller) controller.abort(); });
  form.addEventListener('submit', function (e) { e.preventDefault(); submitQuestion(input.value); });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); form.requestSubmit(); }
  });
  panel.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !e.isComposing) { e.stopPropagation(); toggle(false, true); }
  });
  clear.addEventListener('click', function () {
    if (refreshScope()) return;
    cancel();
    history = [];
    saveHistory();
    render();
    input.focus();
  });

  // 只观察小型身份与日期节点，不监听 K 线、十字线和流式回复。
  function syncVisible() { if (!panel.hidden) refreshScope(); }
  if (view === 'chart') {
    document.addEventListener('lppl:chart-context', function (event) {
      chartContext = event.detail || {};
      syncVisible();
    });
  }
  var observer = new MutationObserver(syncVisible);
  document.querySelectorAll('#detail-heading,#detail-kind,#detail-summary,#market-name,#market-date,#stock-name,#model-date,#scale-current,#asof,#sym-n,#tl-v,.odn-asof').forEach(function (el) {
    observer.observe(el, { childList: true, subtree: true, characterData: true });
  });
  var detail = document.getElementById('detail-content');
  if (detail) observer.observe(detail, { attributes: true, attributeFilter: ['hidden'] });
  root.addEventListener('popstate', syncVisible);

  var btn = document.createElement('button');
  btn.type = 'button'; btn.className = 'ai-btn';
  btn.innerHTML = '<svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H7l-3.5 2v-5.5A7.5 7.5 0 1 1 20 11.5Z"/><path d="M8 11h8M8 14h5"/></svg><span>研究助手</span>';
  btn.setAttribute('aria-label', '研究助手');
  btn.setAttribute('aria-expanded', 'false');
  btn.setAttribute('aria-controls', panel.id);
  function wide() { return root.matchMedia('(min-width:' + WIDE + 'px)').matches; }
  function mobile() { return root.matchMedia('(max-width:760px)').matches; }
  var switchButton = null;
  function syncSwitch(open) {
    if (switchButton) switchButton.setAttribute('aria-checked', String(open));
  }
  function placementVisible(el) {
    if (!el || !el.isConnected) return false;
    for (var node = el; node; node = node.parentElement) {
      if (node.hidden) return false;
      if (root.getComputedStyle) {
        var style = root.getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse') return false;
      }
    }
    var rect = el.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0;
  }
  function place() {
    if (wide()) {
      panel.classList.add('ai-dock');
      if (panel.parentNode !== document.body) document.body.appendChild(panel);
    } else {
      panel.classList.remove('ai-dock');
      var anchor = document.querySelector('[data-ai-anchor]');
      if (placementVisible(anchor)) {
        if (panel.previousElementSibling !== anchor) anchor.insertAdjacentElement('afterend', panel);
        return;
      }
      var fallback = document.querySelector('[data-ai-fallback]');
      if (!placementVisible(fallback)) {
        var mains = document.querySelectorAll('main');
        fallback = null;
        for (var i = 0; i < mains.length; i += 1) {
          if (placementVisible(mains[i])) { fallback = mains[i]; break; }
        }
      }
      if (!placementVisible(fallback)) fallback = document.querySelector('.bt-views');
      if (placementVisible(fallback)) {
        if (fallback.tagName === 'MAIN') {
          if (panel.parentNode !== fallback || fallback.firstElementChild !== panel) fallback.insertBefore(panel, fallback.firstChild);
        } else if (panel.previousElementSibling !== fallback) {
          fallback.insertAdjacentElement('afterend', panel);
        }
      } else if (panel.parentNode !== document.body) document.body.appendChild(panel);
    }
  }
  var previousFocus;
  function toggle(open, persist) {
    if (open && panel.hidden && persist) previousFocus = document.activeElement;
    panel.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
    syncSwitch(open);
    if (persist) writePreference(open);
    document.body.classList.toggle('ai-open', open && wide());
    document.body.classList.toggle('ai-closed', !open && wide());
    document.body.classList.toggle('ai-mobile-open', open && mobile());
    document.dispatchEvent(new CustomEvent('lppl:assistant-state', { detail: { open: open } }));
    if (open) {
      place(); refreshScope();
      if (!wide() && !mobile()) panel.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      if (persist) (mobile() || input.disabled ? panel.querySelector('.ai-x') : input).focus({ preventScroll: true });
    } else if (persist && previousFocus && previousFocus.isConnected) {
      previousFocus.focus({ preventScroll: true });
    }
    root.dispatchEvent(new Event('resize'));
  }
  btn.addEventListener('click', function () { toggle(panel.hidden, true); });
  root.LPPLAssistant = {
    open: function (question) {
      toggle(true, true);
      if (typeof question === 'string' && question.trim()) ask(question);
    },
    close: function () { toggle(false, true); },
    isOpen: function () { return !panel.hidden; },
    context: collectContext,
  };
  document.addEventListener('lppl:assistant-open', function (event) { root.LPPLAssistant.open(event.detail?.question); });
  document.addEventListener('lppl:assistant-close', function () { root.LPPLAssistant.close(); });
  document.addEventListener('click', function (e) {
    var target = e.target;
    var trigger = target && typeof target.closest === 'function' ? target.closest('[data-ai-ask]') : null;
    if (trigger) root.LPPLAssistant.open(trigger.dataset.aiAsk);
  });
  panel.querySelector('.ai-x').addEventListener('click', function () { toggle(false, true); });
  var lastWide = wide();
  root.matchMedia('(min-width:' + WIDE + 'px)').addEventListener('change', function (event) {
    if (event.matches) toggle(readPreference(), false);
    else if (lastWide) toggle(false, false);
    else if (!panel.hidden) { place(); root.dispatchEvent(new Event('resize')); }
    lastWide = event.matches;
  });
  root.matchMedia('(max-width:760px)').addEventListener('change', function (event) {
    document.body.classList.toggle('ai-mobile-open', !panel.hidden && event.matches);
    if (!panel.hidden) { place(); root.dispatchEvent(new Event('resize')); }
  });
  root.addEventListener('resize', function () { if (!panel.hidden) place(); });
  function mount() {
    var host = document.querySelector('.odn-r');
    if (host) {
      host.insertBefore(btn, host.firstChild);
      switchButton = document.createElement('button');
      switchButton.type = 'button';
      switchButton.setAttribute('aria-controls', panel.id);
      switchButton.className = 'ai-switch';
      switchButton.setAttribute('role', 'switch');
      switchButton.setAttribute('aria-checked', 'false');
      switchButton.innerHTML = '<span>研究助手</span><i aria-hidden="true"></i>';
      switchButton.addEventListener('click', function () { toggle(panel.hidden, true); });
      var help = host.querySelector('.odn-help');
      host.insertBefore(switchButton, help || null);
    }
    else { btn.style.cssText = 'position:fixed;top:12px;right:12px;z-index:61'; document.body.appendChild(btn); }
    var requested = new URLSearchParams(location.search).get('ai') === '1';
    if (wide()) toggle(readPreference(), false);
    else if (requested) toggle(true, false);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})(typeof window !== 'undefined' ? window : globalThis);
