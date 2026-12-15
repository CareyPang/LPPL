/* 临界点 · 全局「☆ 自选」抽屉（Open Design 维护）
   任意页面从右侧滑出；指数自选读 IndexWatchlist（lppl.watchlist.idx.v1），个股自选读 StockWatchlist（lppl.watchlist.v1）。
   行情优先使用腾讯报价，缺失时只对指数回退到归档收盘价；模型状态 = 已发布 JSON 的 signal_status 文案。
   所有数据只经 window.LPPL 读取，本文件不计算任何模型值。 */
(function () {
  'use strict';
  var me = document.currentScript;
  var base = me && me.src ? me.src.replace(/[^/]*$/, '') : 'app/';
  var SIG = { signal: '顶部结构', no_qualified_fit: '无合格拟合', t1_not_qualified: '起点未达标', not_computed: '未计算', insufficient_data: '数据不足' };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function load(name) {
    if (name === 'watchlist.js' && window.IndexWatchlist) return Promise.resolve(true);
    if (name === 'stock-watchlist.js' && window.StockWatchlist) return Promise.resolve(true);
    return new Promise(function (resolve) {
      var s = document.createElement('script'); s.src = base + name;
      s.onload = function () { resolve(true); }; s.onerror = function () { resolve(false); };
      document.head.appendChild(s);
    });
  }
  var deps = null;
  function ready() {
    if (!deps) deps = Promise.all([load('stock-watchlist.js'), load('watchlist.js')]);
    return deps;
  }

  var bg = document.createElement('div'); bg.className = 'odw-bg';
  var box = document.createElement('aside'); box.className = 'odw'; box.hidden = true;
  box.setAttribute('role','dialog');
  box.setAttribute('aria-modal','true');
  box.setAttribute('aria-label','我的自选');
  var view = 'quote';
  box.innerHTML = '<div class="odw-h"><b>我的自选</b><span class="n" id="odw-n"></span><button type="button" class="odw-x" aria-label="关闭自选">×</button></div>' +
    '<div class="odw-v" role="group" aria-label="自选视图"><button type="button" data-v="quote" aria-pressed="true">行情</button><button type="button" data-v="model" aria-pressed="false">模型状态</button></div>' +
    '<div class="odw-b" id="odw-b"></div>' +
    '<div class="odw-message" hidden><span role="status"></span><button type="button" class="odw-undo">撤销</button></div>' +
    '<div class="odw-f"><p></p><a href="index.html?code=sh000001">到指数终端添加</a><a href="stock.html">到个股页添加</a></div>';
  document.body.appendChild(bg); document.body.appendChild(box);
  var body = box.querySelector('#odw-b'), nEl = box.querySelector('#odw-n');
  var feedback = box.querySelector('.odw-message'), undoButton = feedback.querySelector('button');
  var removals = [];
  function row(h) {
    var meta = h.kind === 'index' ? h.key.toUpperCase() : h.code;
    var date = h.asof ? '截至 ' + h.asof : '日期未提供';
    var value = view === 'quote'
      ? '<strong class="' + esc(h.cls || '') + '">' + esc(h.px || '—') + '</strong><small>' + esc(h.chg || (h.pending ? '正在读取' : '暂无报价')) + '</small>'
      : '<strong title="' + esc(h.statusTitle || '') + '">' + esc(h.status || (h.pending ? '正在读取' : '暂无结果')) + '</strong>';
    var note = view === 'quote' ? h.period : (h.pending ? '' : date);
    return '<div class="odw-i"><a class="nm" href="' + esc(h.h) + '"><span class="odw-name">' +
      '<b>' + esc(h.name || h.code) + '</b><small>' + esc(meta) + '</small></span>' +
      '<span class="odw-value">' + value + (note ? '<small>' + esc(note) + '</small>' : '') + '</span></a>' +
      '<button type="button" class="rm" data-rm="' + esc(h.key) + '" data-kind="' + h.kind + '" aria-label="移除 ' + esc(h.name || h.code) + '" title="移除自选">−</button></div>';
  }
  var cache = {};
  var quotePromise = null;
  function quoteSymbolFromCode(code) {
    var value = String(code || '');
    if (/^(?:sh|sz|bj)\d{6}$/i.test(value)) return value.toLowerCase();
    if (/^\d{6}$/.test(value)) {
      if (/^92/.test(value)) return 'bj' + value;
      if (/^[69]/.test(value)) return 'sh' + value;
      if (/^[03]/.test(value)) return 'sz' + value;
      if (/^[48]/.test(value)) return 'bj' + value;
    }
    return null;
  }
  function watchQuoteSymbol(item) {
    if (item.kind === 'stock') return quoteSymbolFromCode(item.key);
    var direct = quoteSymbolFromCode(item.key);
    if (direct) return direct;
    var L = window.LPPL, resolved = L && L.resolve ? L.resolve(item.key) : null;
    return quoteSymbolFromCode(resolved && resolved.code);
  }
  function liveQuotes(idx, stocks) {
    if (!quotePromise) {
      var L = window.LPPL;
      var symbols = idx.map(function (sym) {
        var direct = quoteSymbolFromCode(sym);
        if (direct) return direct;
        var resolved = L && L.resolve ? L.resolve(sym) : null;
        return quoteSymbolFromCode(resolved && resolved.code);
      }).concat(stocks.map(function (code) { return quoteSymbolFromCode(code); })).filter(Boolean);
      symbols = Array.from(new Set(symbols));
      quotePromise = !symbols.length || !L || typeof L.quote !== 'function'
        ? Promise.resolve({ quotes: {} })
        : Promise.resolve().then(function () { return L.quote(symbols); })
          .then(function (result) { return result || { quotes: {} }; })
          .catch(function () { return { quotes: {} }; });
    }
    return quotePromise;
  }
  function withLiveQuote(item, result) {
    if (view !== 'quote' || !result || !result.quotes) return item;
    var symbol = watchQuoteSymbol(item), quote = symbol && result.quotes[symbol];
    if (!quote || !Number.isFinite(Number(quote.price)) || Number(quote.price) <= 0 ||
        quote.pct == null || !Number.isFinite(Number(quote.pct))) return item;
    var timing = window.LPPL && window.LPPL.quoteTimeLabel
      ? window.LPPL.quoteTimeLabel(quote.time, quote.tz)
      : { label: '最新成交', time: '—', short: '—' };
    var pctValue = Number(quote.pct), changeValue = Number(quote.change);
    var movement = quote.change != null && Number.isFinite(changeValue) ? (changeValue >= 0 ? '+' : '') + changeValue.toFixed(2) + ' ' : '';
    var period = timing.label === '盘中' ? '盘中 ' + timing.short : timing.time === '—' ? '报价时间未知' : '报价 ' + timing.time;
    return Object.assign({}, item, {
      px: Number(quote.price).toFixed(2),
      chg: movement + (pctValue >= 0 ? '+' : '') + pctValue.toFixed(2) + '%',
      cls: pctValue > 0 ? 'up' : pctValue < 0 ? 'dn' : '',
      period,
    });
  }
  function list() {
    return ready().then(function () {
      var IW = window.IndexWatchlist, SW = window.StockWatchlist;
      var idx = IW ? IW.read() : [], stocks = IW ? IW.stocks() : (SW ? SW.read(window.localStorage) : []);
      return Promise.all([
        Promise.all(idx.map(idxItem)),
        Promise.all(stocks.map(stkItem)),
      ]).then(function (items) { return items[0].concat(items[1]); });
    });
  }
  function indexBase(sym) {
    var L = window.LPPL, S = L && L.resolve ? L.resolve(sym) : null;
    return { key:sym, kind:'index', code:(S && S.code) || sym, name:(S && S.name) || sym,
      h:'chart.html?kind=index&code=' + encodeURIComponent(sym), pending:true };
  }
  function stockBase(code) {
    return { key:code, kind:'stock', code:code, name:code,
      h:'stock.html?code=' + encodeURIComponent(code), pending:true };
  }
  function published(base, raw) {
    var t = raw.top || {};
    return Object.assign(base, {
      name:raw.name || base.name, asof:raw.asof,
      status:SIG[t.signal_status] || t.signal_status || '无状态',
      statusTitle:t.signal_status === 'signal' ? '按 FCO 标准过滤' : ''
    });
  }
  function idxItem(sym) {
    var L = window.LPPL, base0 = indexBase(sym);
    base0.pending = false;
    if (!L || !L.load) return Promise.resolve(base0);
    if (cache[sym]) return cache[sym];
    cache[sym] = L.load(sym).then(function (D) {
      var bars = D.bars || [], last = bars[bars.length-1], prev = bars[bars.length-2];
      var px = last && Number(last.close), prior = prev && Number(prev.close);
      var valid = Number.isFinite(px) && px > 0;
      var change = valid && Number.isFinite(prior) && prior > 0 ? (px / prior - 1) * 100 : null;
      var day = (last && last.date) || D.asof;
      return Object.assign(published(base0, D), {
        px:valid ? px.toFixed(2) : '—',
        chg:change == null ? '' : (change > 0 ? '+' : '') + change.toFixed(2) + '%',
        cls:change > 0 ? 'up' : change < 0 ? 'dn' : '',
        period:valid ? '收盘 ' + (day || '日期未知') : ''
      });
    }).catch(function () { return Object.assign(base0, { status:'数据未加载' }); });
    return cache[sym];
  }
  function stkItem(code) {
    var L = window.LPPL, base0 = stockBase(code);
    base0.pending = false;
    if (!L || !L.stock || typeof L.stock.latest !== 'function') return Promise.resolve(base0);
    if (cache[code]) return cache[code];
    // The model archive can contain HFQ prices. Only quote() supplies a stock quote here.
    cache[code] = L.stock.latest(code).then(function (J) {
      if (!J) return Object.assign(base0, { status:'未发布结果' });
      return published(base0, J);
    }).catch(function () { return Object.assign(base0, { status:'数据未加载' }); });
    return cache[code];
  }
  var seq = 0;
  function render() {
    var my = ++seq;
    ready().then(function () {
      if (my !== seq) return;
      var IW = window.IndexWatchlist;
      if (!IW || !IW.available()) {
        body.innerHTML = '<p class="odw-e">浏览器暂时无法访问本地自选。请检查存储设置。</p>';
        return;
      }
      var idx = IW.read(), stocks = IW.stocks();
      nEl.textContent = String(idx.length + stocks.length);
      box.querySelector('.odw-f p').textContent = view === 'quote'
        ? '腾讯未复权报价。缺价时指数显示归档收盘，个股留空。自选只存在本机。'
        : '按各标的已发布的模型结果显示。点击名称查看对应日期和证据。';
      if (!idx.length && !stocks.length) {
        body.innerHTML = '<div class="odw-e"><b>还没有自选</b>在下方打开指数终端或个股页，点「加自选」即可保存。</div>';
        return;
      }
      var quotes = null;
      var groups = [
        idx.map(function (key) { return indexBase(key); }),
        stocks.map(function (key) { return stockBase(key); })
      ];
      function paint() {
        if (my !== seq) return;
        var active = body.contains(document.activeElement) && document.activeElement;
        var pos = active && Array.prototype.indexOf.call(body.querySelectorAll('a,button'), active);
        var html = groups.map(function (items, i) {
          if (!items.length) return '';
          return '<h3 class="odw-g">' + (i ? '个股' : '指数') + ' <span>' + items.length + '</span></h3>' +
            items.map(function (item) { return row(withLiveQuote(item, quotes)); }).join('');
        }).join('');
        if (body.innerHTML !== html) body.innerHTML = html;
        if (active && !active.isConnected) {
          var next = body.querySelectorAll('a,button')[pos];
          if (next) next.focus({preventScroll:true});
          else box.querySelector('.odw-x').focus({preventScroll:true});
        }
      }
      paint();
      // Show each published result as it arrives, independently of the quote endpoint.
      var frame = 0;
      groups.forEach(function (items, i) {
        items.forEach(function (item, j) {
          (i ? stkItem : idxItem)(item.key).then(function (data) {
            if (my !== seq) return;
            items[j] = data;
            if (!frame) frame = requestAnimationFrame(function () { frame = 0; paint(); });
          });
        });
      });
      if (view === 'quote') liveQuotes(idx, stocks).then(function (result) { quotes = result; paint(); });
    });
  }
  var watchOpener = null;
  function open() {
    if (!isOpen()) watchOpener = document.activeElement;
    cache = {}; /* 每次打开重新取价，避免一直显示首次打开时的旧数据 */
    quotePromise = null;
    box.hidden = false;
    box.inert = false;
    document.documentElement.classList.add('odw-active');
    render();
    var x = box.querySelector('.odw-x'); if (x) x.focus({preventScroll:true});
    box.classList.add('on'); bg.classList.add('on');
    document.dispatchEvent(new CustomEvent('odw-open'));
  }
  function close() {
    box.classList.remove('on'); bg.classList.remove('on');
    box.inert = true;
    ++seq;
    document.documentElement.classList.remove('odw-active');
    document.dispatchEvent(new CustomEvent('odw-close'));
    if (watchOpener && watchOpener.isConnected) watchOpener.focus({preventScroll:true});
    watchOpener = null;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion:reduce)').matches) box.hidden = true;
    setTimeout(function () { if (!box.classList.contains('on')) box.hidden = true; }, 220);
  }
  function isOpen() { return box.classList.contains('on'); }
  bg.addEventListener('click', close);
  box.querySelector('.odw-x').addEventListener('click', close);
  box.querySelector('.odw-v').addEventListener('click', function (e) {
    var b = e.target.closest('button[data-v]'); if (!b) return;
    view = b.dataset.v;
    box.querySelectorAll('.odw-v button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
    render();
  });
  function notify(message) {
    feedback.hidden = false;
    feedback.querySelector('span').textContent = message;
    undoButton.hidden = !removals.length;
  }
  function updateWatch(change, restore) {
    var indexes = change.kind === 'index', IW = window.IndexWatchlist, SW = window.StockWatchlist;
    if (!IW || !IW.available() || (!indexes && !SW)) return false;
    var items = indexes ? IW.read() : IW.stocks();
    var i = items.indexOf(change.key);
    if (restore) {
      if (i !== -1) return true;
      if (!indexes && items.length >= SW.MAX) return false;
      items.splice(Math.min(change.at, items.length), 0, change.key);
    } else {
      if (i === -1) return false;
      change.at = i;
      items.splice(i, 1);
    }
    var saved = indexes ? IW.write(items) : SW.write(window.localStorage, items);
    if (!saved || saved.includes(change.key) !== restore) return false;
    window.dispatchEvent(new CustomEvent('lppl-watch'));
    return true;
  }
  body.addEventListener('click', function (e) {
    var b = e.target.closest('button[data-rm]'); if (!b) return;
    var change = { kind:b.dataset.kind, key:b.dataset.rm, name:b.closest('.odw-i').querySelector('b').textContent };
    if (!updateWatch(change, false)) { notify('移除未保存，请检查浏览器存储。'); return; }
    removals.push(change);
    notify('已移除 ' + change.name);
    undoButton.focus({preventScroll:true});
  });
  undoButton.addEventListener('click', function () {
    var change = removals[removals.length-1];
    if (!change) return;
    if (!updateWatch(change, true)) { notify('未恢复，请检查自选数量和浏览器存储。'); return; }
    removals.pop();
    notify('已恢复 ' + change.name);
    if (undoButton.hidden) box.querySelector('.odw-v [aria-pressed="true"]').focus({preventScroll:true});
  });
  box.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab' || !isOpen()) return;
    var first = box.querySelector('.odw-x'), last = box.querySelector('.odw-f a:last-child');
    if (e.shiftKey && e.target === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && e.target === last) { e.preventDefault(); first.focus(); }
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && isOpen()) close(); });
  function refresh() { quotePromise = null; if (isOpen()) render(); }
  window.addEventListener('lppl-watch', refresh);
  window.addEventListener('storage', function (e) {
    if (e.key == null || /^lppl\.watchlist\./.test(e.key)) refresh();
  });

  window.OdWatch = { open: open, close: close, toggle: function () { isOpen() ? close() : open(); }, isOpen: isOpen, render: render, list: list };
})();
