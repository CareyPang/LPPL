/* 市场页「盘口数字」：对子顶 / 对子底名单、行业分布和行业集体新高报警。
   只排版 LPPL.digits() 的已发布结果，不在前端重算。口径和回测见 docs/price_digits_v1.md。 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.PriceDigits = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var px = function (v) { return Number.isFinite(v) ? v.toFixed(2) : '—'; };
  var pct = function (v) { return Number.isFinite(v) ? (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(1) + '%' : '—'; };
  var md = function (d) { return String(d || '').slice(5); };

  var STATUS = {
    top: {
      warn: function (e) { return md(e.confirm_date) + ' 放量跌破 ' + px(e.line); },
      waiting: function (e) { return '观察中，观察期还剩 ' + e.days_left + ' 个交易日'; },
      record: function () { return '5 日内没有放量跌破'; },
      void: function (e) { return md(e.void_date) + ' 已被突破'; }
    },
    bottom: {
      broke_out: function (e) { return md(e.confirm_date) + ' 放量突破 ' + px(e.line) + '，仍在线上'; },
      fell_back: function (e) { return md(e.confirm_date) + ' 突破后收盘跌回 ' + px(e.line) + ' 以下'; },
      waiting: function (e) { return '等待放量突破 ' + px(e.line) + '，观察期还剩 ' + e.days_left + ' 个交易日'; },
      expired: function (e) { return '10 日内没有放量突破 ' + px(e.line); },
      void: function (e) { return md(e.void_date) + ' 跌破，不算'; }
    }
  };
  var FILTERS = {
    top: [['all', '全部'], ['warn', '放量跌破'], ['waiting', '观察中'], ['record', '未跌破'], ['void', '已被突破']],
    bottom: [['all', '全部'], ['waiting', '等待突破'], ['broke_out', '已突破'], ['fell_back', '突破后跌回'], ['expired', '未突破'], ['void', '已跌破']]
  };

  function statusText(e) {
    var f = (STATUS[e.side] || {})[e.status];
    return f ? f(e) : '—';
  }
  function list(data, side) { return (data && (side === 'top' ? data.tops : data.bottoms)) || []; }
  function counts(data, side) {
    var out = { all: list(data, side).length };
    list(data, side).forEach(function (e) { out[e.status] = (out[e.status] || 0) + 1; });
    return out;
  }
  function defaultFilter(data, side) {
    return FILTERS[side][0][0];
  }

  function alertLine(a) {
    var extra = a.pattern_tops
      ? '，其中 ' + a.pattern_tops + ' 只的最高价是对子等形态' + (a.pattern_names && a.pattern_names.length ? '（' + a.pattern_names.join('、') + '）' : '')
      : '';
    return a.l2 + '（' + a.l1 + '）：' + a.n + ' 只里 ' + a.new_high + ' 只创 60 日新高，占 ' + a.share_pct.toFixed(1) + '%' + extra;
  }
  function namesHtml(a) {
    var names = (a && a.high_names) || [];
    if (!names.length) return '';
    var more = a.new_high > names.length ? ' 等 ' + a.new_high + ' 只' : '';
    return '<details class="digits-names"><summary>创新高的 ' + a.new_high + ' 只</summary><p class="note">' + esc(names.join('、') + more) + '</p></details>';
  }
  function conceptRankHtml(data, side) {
    var c = (data && data.concepts) || {}, rows = c[side] || [];
    if (!rows.length) return '';
    var top = side === 'top', word = top ? '对子顶' : '对子底', base = (c.market_pct || {})[side];
    return '<div class="digits-concepts"><p class="note"><strong>' + word + '最多的概念板块</strong>（' + (c.boards || 0) + ' 个概念按名单上的只数排名，不含已' +
      (top ? '被突破' : '跌破') + '的；成分是 ' + esc(c.snapshot || '') + ' 的名单）' +
      (base == null ? '' : '。全部股票里这个占比是 ' + base.toFixed(1) + '%，成分多的概念只数自然多，要对照占比看') + '。</p>' +
      '<div class="table-scroll"><table class="digits-rank"><thead><tr><th>概念</th><th class="r">' + word + '</th><th class="r">其中当天新出现</th><th class="r">成分</th><th class="r">占比</th><th>股票</th></tr></thead><tbody>' +
      rows.slice(0, 10).map(function (r) {
        return '<tr><td>' + esc(r.concept) + '</td><td class="r m">' + r.count + '</td><td class="r m">' + r.today + '</td><td class="r m">' + r.n +
          '</td><td class="r m">' + r.share_pct.toFixed(1) + '%</td><td>' + esc((r.names || []).slice(0, 6).join('、')) + (r.count > 6 ? ' 等' : '') + '</td></tr>';
      }).join('') + '</tbody></table></div><p class="note">概念成分用的是现在的名单，不是当时的名单，没有做过回测，只作记录，不报警。</p></div>';
  }
  function conceptHtml(data) {
    var c = (data && data.concepts) || {}, today = c.today || [], past = c.history || [];
    if (!today.length && !past.length) return '';
    var html = '<div class="digits-concepts"><p class="note"><strong>概念板块集体新高</strong>（' + esc(c.snapshot || '') + ' 的成分名单）当天创 60 日新高占比达到 30% 的：' +
      esc(today.map(function (r) { return r.concept + ' ' + r.n + ' 只里 ' + r.new_high + ' 只（' + r.share_pct.toFixed(1) + '%）'; }).join('；') || '没有') +
      '。成分用的是现在的名单，不是当时的名单，也没有做过回测，只作记录，不报警。</p>';
    if (past.length) {
      html += '<details class="digits-history"><summary>此前概念板块占比达到 40% 的记录（' + past.length + ' 条）</summary><div class="table-scroll"><table><thead><tr>' +
        '<th>日期</th><th>概念</th><th class="r">成分</th><th class="r">60 日新高</th><th class="r">占比</th><th class="r">其中形态顶</th><th>名单</th></tr></thead><tbody>' +
        past.map(function (a) {
          return '<tr><td>' + esc(a.date) + '</td><td>' + esc(a.concept) + '</td><td class="r">' + a.n + '</td><td class="r">' + a.new_high +
            '</td><td class="r">' + a.share_pct.toFixed(1) + '%</td><td class="r">' + a.pattern_tops + '</td><td>' + namesHtml(a) + '</td></tr>';
        }).join('') + '</tbody></table></div></details>';
    }
    return html + '</div>';
  }
  function alertHtml(data) {
    var all = (data && data.alerts) || [];
    var hot = all.filter(function (a) { return a.level === 'alert'; });
    var near = all.filter(function (a) { return a.level !== 'alert'; });
    var html = '';
    if (hot.length) {
      html += '<div class="digits-alert" role="status"><strong>行业集体新高报警（' + esc(data.asof) + '）</strong><ul>' +
        hot.map(function (a) { return '<li>' + esc(alertLine(a)) + namesHtml(a) + '</li>'; }).join('') +
        '</ul><p class="note">' + esc((data.evidence || {}).industry || '') + '。幅度不大，是提示不是结论。</p></div>';
    } else {
      html += '<p class="note">' + esc(data.asof) + ' 没有行业达到集体新高报警线（行业内创 60 日新高的股票占比 ≥ 40%）。</p>';
    }
    if (near.length) {
      html += '<p class="note">接近报警线（30%–40%）：' + esc(near.map(function (a) { return a.l2 + ' ' + a.share_pct.toFixed(1) + '%'; }).join('；')) + '</p>';
    }
    return html;
  }
  function historyHtml(data) {
    var rows = ((data && data.alert_history) || []).filter(function (a) { return a.level === 'alert'; }).slice(0, 30);
    if (!rows.length) return '';
    return '<details class="digits-history"><summary>此前的行业集体新高记录（' + rows.length + ' 条）</summary><div class="table-scroll"><table><thead><tr>' +
      '<th>日期</th><th>行业</th><th class="r">成分</th><th class="r">60 日新高</th><th class="r">占比</th><th class="r">其中形态顶</th><th>名单</th></tr></thead><tbody>' +
      rows.map(function (a) {
        return '<tr><td>' + esc(a.date) + '</td><td>' + esc(a.l2) + ' <small>' + esc(a.l1) + '</small></td><td class="r">' + a.n +
          '</td><td class="r">' + a.new_high + '</td><td class="r">' + a.share_pct.toFixed(1) + '%</td><td class="r">' + a.pattern_tops + '</td><td>' + namesHtml(a) + '</td></tr>';
      }).join('') + '</tbody></table></div></details>';
  }
  function industryHtml(data, side) {
    var rows = ((data && data.industries) || {})[side] || [];
    if (!rows.length) return '';
    return '<p class="note digits-ind">行业分布（不含已' + (side === 'top' ? '被突破' : '跌破') + '的）：' +
      esc(rows.slice(0, 10).map(function (r) { return r.l2 + ' ' + r.count + ' 只'; }).join('，')) + '</p>';
  }
  function tableHtml(data, side, filter) {
    var rows = list(data, side).filter(function (e) { return filter === 'all' || e.status === filter; });
    if (!rows.length) return '<p class="note">这一类目前没有记录。</p>';
    var shown = rows.slice(0, 600);
    var top = side === 'top';
    return '<div class="table-scroll"><table class="digits-table"><thead><tr><th>日期</th><th>股票</th><th>行业</th><th class="r">' +
      (top ? '最高价' : '最低价') + '</th><th>形态</th><th>状态</th><th class="r">最新收盘</th><th class="r">距该价</th></tr></thead><tbody>' +
      shown.map(function (e) {
        return '<tr data-digits-key="' + esc(e.code + ' ' + e.name) + '"><td>' + esc(md(e.date)) + '</td><td><a href="stock.html?code=' + esc(e.code) + '">' + esc(e.name) + '</a> <small>' + esc(e.code) +
          '</small></td><td>' + esc(e.l2 || '未分类') + '</td><td class="r m">' + px(e.price) + '</td><td>' + esc(e.type) +
          (e.nine ? ' <small>' + (top ? '高 9' : '低 9') + '</small>' : '') + '</td><td' + (e.status === 'warn' ? ' class="wn"' : '') + '>' +
          esc(statusText(e)) + '</td><td class="r m">' + px(e.close) + '</td><td class="r m">' + pct(e.from_price_pct) + '</td></tr>';
      }).join('') + '</tbody></table></div><p class="note" data-digits-none hidden>名单里没有这只股票。</p>' +
      (rows.length > shown.length ? '<p class="note">共 ' + rows.length + ' 条，显示最近 ' + shown.length + ' 条。</p>' : '');
  }
  function ruleText(data, side) {
    var p = (data && data.params) || {}, ev = (data && data.evidence) || {};
    var w = p.window || 120;
    if (side === 'top') {
      return '对子顶：当天最高价是五种形态之一、高于此前 ' + w + ' 个交易日的最高价，并且 CCI(14) 高于 100。之后 ' + p.top.wait +
        ' 个交易日内，收盘跌破那根 K 线的最低价且成交量达到前 5 日均量的 ' + p.top.vol + ' 倍，标为“放量跌破”。最高价被突破后不再算。回测：' + ev.top_warn + '；' + ev.digits + '。';
    }
    return '对子底：当天最低价是五种形态之一、低于此前 ' + w + ' 个交易日的最低价，并且 CCI(14) 低于 −100。之后 ' + p.bottom.wait +
      ' 个交易日内，收盘站上那根 K 线的最高价且成交量达到前 5 日均量的 ' + p.bottom.vol + ' 倍，标为“已突破”。最低价被跌破后不算。回测：' + ev.bottom + '；' + ev.digits + '。';
  }
  function keepText(data, side) {
    var d = ((data && data.params) || {}).list_days;
    if (!d) return '';
    return '<p class="note">名单只保留最近 ' + d[side] + ' 个交易日出现的' + (side === 'top' ? '对子顶' : '对子底，其中已跌破的只保留最近 10 个交易日') + '；更早的不在表里。</p>';
  }
  function panelHtml(data, side, filter) {
    var c = counts(data, side);
    var chips = FILTERS[side].map(function (f) {
      return '<button class="chip" type="button" data-digits-filter="' + f[0] + '" aria-pressed="' + (f[0] === filter) + '">' + f[1] +
        ' <small>' + (c[f[0]] || 0) + '</small></button>';
    }).join('');
    return (side === 'top' ? alertHtml(data) : '') + industryHtml(data, side) + conceptRankHtml(data, side) +
      '<div class="chips digits-filters" role="group" aria-label="状态">' + chips +
      '<input class="digits-find" type="search" data-digits-find placeholder="名称或代码" aria-label="在名单里查找股票"></div>' + keepText(data, side) + tableHtml(data, side, filter) +
      (side === 'top' ? historyHtml(data) + conceptHtml(data) : '') + '<p class="note">' + esc(ruleText(data, side)) +
      ' 五种形态：对子（小数两位相同）、豹子（小数两位相同且等于整数个位）、拖拉机（整数个位和小数两位连续递增）、AABB、ABAB。</p>';
  }

  function mount(body, tabs, data) {
    var side = 'top', filter = defaultFilter(data, side), find = '';
    function applyFind() {
      var q = find.trim().toLowerCase(), any = false;
      body.querySelectorAll('[data-digits-key]').forEach(function (tr) {
        tr.hidden = !!q && tr.dataset.digitsKey.toLowerCase().indexOf(q) < 0;
        if (!tr.hidden) any = true;
      });
      var none = body.querySelector('[data-digits-none]');
      if (none) none.hidden = any || !q;
    }
    function draw() {
      body.innerHTML = panelHtml(data, side, filter);
      var box = body.querySelector('[data-digits-find]');
      if (box) { box.value = find; box.addEventListener('input', function () { find = box.value; applyFind(); }); }
      applyFind();
      body.querySelectorAll('[data-digits-filter]').forEach(function (b) {
        b.addEventListener('click', function () { filter = b.dataset.digitsFilter; draw(); });
      });
    }
    tabs.querySelectorAll('[data-digits-side]').forEach(function (b) {
      b.addEventListener('click', function () {
        side = b.dataset.digitsSide; filter = defaultFilter(data, side);
        tabs.querySelectorAll('[data-digits-side]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
        draw();
      });
    });
    draw();
  }

  return { statusText: statusText, counts: counts, defaultFilter: defaultFilter, alertHtml: alertHtml, historyHtml: historyHtml, conceptHtml: conceptHtml, conceptRankHtml: conceptRankHtml, namesHtml: namesHtml,
    industryHtml: industryHtml, tableHtml: tableHtml, panelHtml: panelHtml, ruleText: ruleText, mount: mount };
});
