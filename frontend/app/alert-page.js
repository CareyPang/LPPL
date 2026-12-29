/* “预警”页：把已发布的朝前看的读数排在一页（顶部区间、今日变化、底分、未来两周公告事件、ETF 期权）。
   只读 window.LPPL 的已发布结果，不重算模型，不产生新的结论。 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else { root.AlertPage = api; if (root.document) api.mount(root); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var DAY = 86400000, AHEAD = 14;
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var isDate = function (s) { return /^\d{4}-\d{2}-\d{2}$/.test(String(s || '')); };
  var plus = function (d, n) { return new Date(Date.parse(d + 'T00:00:00Z') + n * DAY).toISOString().slice(0, 10); };
  var yi = function (wan) { return !num(wan) ? '—' : wan < 1000 ? Math.round(wan) + ' 万' : (wan / 1e4).toFixed(wan >= 1e5 ? 0 : 1) + ' 亿'; };

  /** 底分：每个指数一行，分数缺失时写已发布的未评分原因，不补 0。 */
  function bottomRows(rows) {
    return (rows || []).filter(function (r) { return r && !r.error; }).map(function (r) {
      var a = r.action, gate = a && a.scoreGate;
      var text = !a ? (r.historyStatus === 'error' ? '底分未读取到' : '读取中…')
        : a.scoreStale ? '底分待更新'
        : gate ? (gate.short || gate.label || '未评分')
        : num(a.score) ? a.score + ' 分' : '未评分';
      return { sym: r.sym, name: r.name, text: text, detail: gate && gate.detail || '', asof: a && a.scoreAsOf || '' };
    });
  }
  function bottomHtml(rows) {
    var list = bottomRows(rows);
    if (!list.length) return '<tr><td colspan="3" class="hm-empty">结果未就绪</td></tr>';
    return list.map(function (x) {
      return '<tr><th scope="row"><a href="index.html?code=' + esc(x.sym) + '">' + esc(x.name) + '</a></th><td><b>' + esc(x.text) + '</b>' +
        (x.detail ? '<small>' + esc(x.detail) + '</small>' : '') + '</td><td>' + esc(x.asof || '—') + '</td></tr>';
    }).join('');
  }

  /** 公告事件：只取数据日之后 14 个自然日内、已经公告的解禁与除权除息。 */
  function eventModel(ev) {
    if (!ev || !isDate(ev.asof)) return null;
    var end = plus(ev.asof, AHEAD), by = ev.by_date || {};
    var days = Object.keys(by).filter(function (d) { return isDate(d) && d > ev.asof && d <= end; }).sort().map(function (d) {
      return { date: d, liftN: by[d].lift_n || 0, liftCap: by[d].lift_cap, divN: by[d].dividend_n || 0 };
    }).filter(function (x) { return x.liftN || x.divN; });
    var top = (ev.lift || []).filter(function (x) { return x && isDate(x.free_date) && x.free_date > ev.asof && x.free_date <= end && num(x.lift_market_cap_10k); })
      .sort(function (a, b) { return b.lift_market_cap_10k - a.lift_market_cap_10k; }).slice(0, 5);
    return { asof: ev.asof, end: end, days: days, top: top };
  }
  function eventHtml(ev) {
    var m = eventModel(ev);
    if (!m) return '<p class="hm-empty">公告事件数据暂未读取到。</p>';
    if (!m.days.length) return '<p class="hm-d">数据日 ' + esc(m.asof) + '。到 ' + esc(m.end) + ' 为止没有已公告的解禁或除权除息。</p>';
    return '<p class="hm-d">数据日 ' + esc(m.asof) + '，列到 ' + esc(m.end) + '。只含已经公告的事项，之后新公告的不在内。</p>' +
      '<div class="hm-now-wrap"><table class="hm-now-t"><thead><tr><th scope="col">日期</th><th scope="col">限售股解禁</th><th scope="col">除权除息</th></tr></thead><tbody>' +
      m.days.map(function (x) {
        return '<tr><th scope="row">' + esc(x.date) + '</th><td>' + (x.liftN ? x.liftN + ' 只 · 市值 ' + yi(x.liftCap) : '—') + '</td><td>' + (x.divN ? x.divN + ' 只' : '—') + '</td></tr>';
      }).join('') + '</tbody></table></div>' +
      (m.top.length ? '<p class="hm-now-note">解禁市值最大的 ' + m.top.length + ' 只：' + m.top.map(function (x) {
        return '<a href="stock.html?code=' + esc(x.code) + '">' + esc(x.name) + '</a>（' + esc(x.free_date.slice(5)) + '，' + yi(x.lift_market_cap_10k) + '）';
      }).join('、') + '。</p>' : '');
  }

  /** ETF 期权：每只取最近到期月份的平值隐含波动率和折算范围；数据缺失不写 0。 */
  function optionRows(nt) {
    var list = nt && nt.options && nt.options.underlyings || [];
    return list.map(function (u) {
      var e = (u.expiries || [])[0];
      return e ? { index: u.index, name: u.name, asof: u.asof, expire: e.expire_day, iv: e.atm_iv, range: e.range_pct, pc: e.put_call_oi } : null;
    }).filter(Boolean);
  }
  function optionHtml(nt) {
    var list = optionRows(nt);
    if (!list.length) return '<p class="hm-empty">ETF 期权数据暂未发布。</p>';
    var p = function (v) { return num(v) ? (v * 100).toFixed(1) + '%' : '—'; };
    var headings = ['标的', '到期日', '平值隐含波动率', '到期前涨跌范围', '认沽 ÷ 认购持仓', '数据日'];
    return '<div class="hm-now-wrap"><table class="hm-now-t" role="table" aria-labelledby="al-options-t"><thead role="rowgroup"><tr role="row">' +
      headings.map(function (title) { return '<th scope="col" role="columnheader">' + title + '</th>'; }).join('') + '</tr></thead><tbody role="rowgroup">' +
      list.map(function (x) {
        var values = [x.expire || '—', p(x.iv), num(x.range) ? '±' + p(x.range) : '—', num(x.pc) ? x.pc.toFixed(2) : '—', x.asof || '—'];
        return '<tr role="row"><th role="rowheader" scope="row"><a href="index.html?code=' + esc(x.index) + '">' + esc(x.name) + '</a></th>' +
          values.map(function (value, i) {
            return '<td role="cell"><span class="option-field" aria-hidden="true">' + headings[i + 1] + '</span><span>' + esc(value) + '</span></td>';
          }).join('') + '</tr>';
      }).join('') + '</tbody></table></div>';
  }

  function mount(win) {
    var doc = win.document, L = win.LPPL, H = win.HomeTV;
    if (!doc.body || !doc.body.classList.contains('alert-page') || !L || !H || !win.HOMEDATA) return;
    var $ = function (id) { return doc.getElementById(id); };
    var rows = {}, items = null;
    function markSection() {
      var links = doc.querySelectorAll('.al-nav a');
      var target = win.location.hash || '#top';
      links.forEach(function (a) {
        if (a.hash === target) a.setAttribute('aria-current', 'location');
        else a.removeAttribute('aria-current');
      });
    }
    markSection();
    win.addEventListener('hashchange', markSection);
    function paint() {
      var list = (L.SYMS || []).map(function (s) { return rows[s.sym]; }).filter(Boolean);
      var now = H.nowModel(list);
      if (now) {
        var fresh = items ? H.newClusters(list, items) : [];
        $('al-now-rows').innerHTML = H.renderNow(now, fresh);
        var summary = $('al-now-sum');
        var headline = now.summary, note = '';
        if (list.length < syms.length) {
          headline = '正在核对收盘结果，已读取 ' + list.length + ' / ' + syms.length + ' 个指数。';
        } else if (now.asof && !now.hot.length && !now.pending.length) {
          headline = '截至 ' + now.asof + ' 收盘，' + now.total + ' 个主要指数均未出现顶部区间。';
          if (now.loose.length) note = now.loose.join('、') + ' 通过筛选，尚未聚成区间。';
        }
        if (summary.textContent !== headline + note) {
          var lead = doc.createElement('strong');
          lead.textContent = headline;
          summary.replaceChildren(lead, note);
        }
        if (items) {
          var incomplete = list.length < items.length || now.pending.length || items.some(function (item) {
            return !item.history || !Array.isArray(item.history.frames) || !item.history.frames.length;
          });
          $('al-new').innerHTML = H.renderNew(fresh) + (incomplete
            ? '<p class="hm-d">部分指数的当前或历史结果未就绪，变化对照尚不完整。</p>'
            : fresh.length ? '' : '<p class="hm-d">与约两周前的已发布结果相比，没有新出现的顶部聚类。</p>');
        }
      } else {
        $('al-now-rows').innerHTML = '<tr><td colspan="3" class="hm-empty">结果未就绪</td></tr>';
        $('al-now-sum').textContent = '当前结果未就绪。';
        if (items) $('al-new').innerHTML = '<p class="hm-d">当前或历史结果未就绪，暂时无法对照。</p>';
      }
      $('al-bottom-rows').innerHTML = bottomHtml(list);
    }
    function take(r) { if (r && r.sym) { rows[r.sym] = r; } }
    var syms = (L.SYMS || []).filter(function (s) { return (s.market || 'cn') === 'cn'; });
    win.HOMEDATA.all('cn', function (r) { take(r); paint(); }).then(function (all) {
      all.forEach(function (r) { if (!rows[r.sym] || rows[r.sym].historyStatus === 'loading') take(r); });
      paint();
    }, paint);
    Promise.all(syms.map(function (s) {
      return Promise.resolve(L.history ? L.history(s.sym) : null).then(function (h) { return { sym: s.sym, history: h }; }, function () { return { sym: s.sym, history: null }; });
    })).then(function (list) { items = list; paint(); });
    var get = function (fn) { try { return Promise.resolve(fn()).catch(function () { return null; }); } catch (e) { return Promise.resolve(null); } };
    get(function () { return L.events(); }).then(function (ev) { $('al-events').innerHTML = eventHtml(ev); });
    get(function () { return L.ntEtf(); }).then(function (nt) { $('al-options').innerHTML = optionHtml(nt); });
    var mgHost = $('al-margin-watch');
    if (mgHost && win.MarginRatioPanel) {
      Promise.all([
        get(function () { return L.fetchResult ? L.fetchResult('market/margin_ratio_latest.json', { empty: function (d) { return !d || d.schema !== 'margin_ratio_v1'; } }) : null; }),
        get(function () { return L.smallcap ? L.smallcap() : null; }),
      ]).then(function (pair) {
        var panel = pair[0] && pair[0].data ? pair[0].data : null;
        var fallback = pair[1] && pair[1].margin ? pair[1].margin : null;
        mgHost.innerHTML = win.MarginRatioPanel.alertSnippetHtml(panel, fallback);
      });
    }
  }

  return { bottomRows: bottomRows, bottomHtml: bottomHtml, eventModel: eventModel, eventHtml: eventHtml, optionRows: optionRows, optionHtml: optionHtml, mount: mount };
});
