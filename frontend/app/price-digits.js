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
  function spikeLine(a) {
    var extra = a.pattern
      ? '，其中 ' + a.pattern + ' 只的最高价是对子等形态或整数' + (a.pattern_names && a.pattern_names.length ? '（' + a.pattern_names.join('、') + (a.pattern > a.pattern_names.length ? ' 等' : '') + '）' : '')
      : '';
    return a.l2 + '（' + a.l1 + '）：' + a.n + ' 只里 ' + a.spike + ' 只冲高回落，占 ' + a.share_pct.toFixed(1) + '%' + extra;
  }
  function spikeNamesHtml(a, key) {
    var names = (a && a.spike_names) || [], codes = (a && a.spike_codes) || [];
    if (!names.length) return '';
    var more = a.spike > names.length ? '<span class="note"> 等 ' + a.spike + ' 只</span>' : '';
    if (codes.length !== names.length) {
      return '<details class="digits-names"><summary>冲高回落的 ' + a.spike + ' 只</summary><p class="note">' + esc(names.join('、')) + more + '</p></details>';
    }
    return '<div class="digits-stocks" role="group" aria-label="' + esc((a.l2 || '科技') + ' 冲高回落的股票，点名字看 K 线') + '">' +
      names.map(function (n, i) {
        return '<button class="digits-stock" type="button" data-digits-spike="' + esc(key) + '" data-digits-i="' + i + '" aria-expanded="false">' + esc(n) + '</button>';
      }).join('') + more + '</div>';
  }
  function spikeList(a, asof) {
    var names = (a && a.spike_names) || [], codes = (a && a.spike_codes) || [];
    if (codes.length !== names.length) return [];
    return names.map(function (n, i) { return { code: codes[i], name: n, date: asof, side: 'top' }; });
  }
  function dayList(data) {
    var h = (data && data.day_high) || {};
    return (h.items || []).map(function (e) { return { code: e.code, name: e.name, date: h.asof, side: 'top' }; });
  }
  function step(i, n, d) { return n > 0 ? ((i + d) % n + n) % n : -1; }
  function navHtml(list, i) {
    var e = list[i];
    return '<div class="digits-nav"><button class="chip" type="button" data-digits-step="-1" aria-label="上一只"' + (list.length < 2 ? ' disabled' : '') + '>‹ 上一只</button>' +
      '<span class="digits-nav-at" aria-live="polite"><strong>' + esc(e.name) + '</strong> <small>' + esc(e.code) + '</small> · ' + (i + 1) + ' / ' + list.length + '</span>' +
      '<button class="chip" type="button" data-digits-step="1" aria-label="下一只"' + (list.length < 2 ? ' disabled' : '') + '>下一只 ›</button>' +
      '<button class="chip" type="button" data-digits-close>关闭</button>' +
      '<small class="digits-nav-tip">键盘 ← → 切换，Esc 关闭</small></div>';
  }
  function techLine(t) {
    var names = t.pattern_names || [];
    return '科技（' + (t.l1 || []).join('、') + '）：' + t.n + ' 只里 ' + t.spike + ' 只冲高回落，占 ' + t.share_pct.toFixed(1) + '%。' +
      '分行业：' + (t.parts || []).map(function (p) { return p.l2 + ' ' + p.share_pct.toFixed(1) + '%'; }).join('，') + '。' +
      (t.pattern ? '其中 ' + t.pattern + ' 只的最高价是对子等形态或整数（' + names.join('、') + (t.pattern > names.length ? ' 等' : '') + '）' : '');
  }
  // Show published counts side by side, keeping every name and the original evidence in reach.
  function sectorHtml(group, key, text) {
    var pct = group.share_pct.toFixed(1);
    return '<li><details class="digits-sector"><summary>' +
      '<span>' + esc(key === 'tech' ? '科技股' : group.l2) + '</span>' +
      '<span class="digits-count">' + esc(group.spike) + ' / ' + esc(group.n) + ' 只</span>' +
      '<meter aria-hidden="true" max="100" value="' + pct + '"></meter>' +
      '<b>' + pct + '%</b></summary>' +
      '<p class="note">' + esc(text) + '</p>' + spikeNamesHtml(group, key) + '</details></li>';
  }
  function dayHighHtml(data) {
    var h = data && data.day_high;
    if (!h) return '';
    var ev = data.evidence || {}, sp = ((data.params || {}).spike) || {};
    var up = Math.round((sp.up || 0.03) * 100), back = Math.round((sp.back || 0.03) * 100), line = Math.round((sp.alert || 0.3) * 100);
    var alerts = h.alerts || [], items = h.items || [], past = h.history || [];
    var html = '<section class="digits-dayhigh"><h3>当日最高价对子（不要求新高）</h3>';
    html += '<dl class="digits-totals">' +
      [['全市场', h.stocks], ['形态或整数', h.pattern], ['其中冲高回落', h.both]].map(function (item) {
        return '<div><dt>' + item[0] + '</dt><dd>' +
          (Number.isFinite(item[1]) ? item[1].toLocaleString('zh-CN') + '<small> 只</small>' : '—') + '</dd></div>';
      }).join('') + '</dl><p class="note">' + esc(h.asof) + ' · 冲高回落指最高价比前收盘高 ' +
      up + '% 以上，收盘比最高价低 ' + back + '% 以上。</p>';
    var tech = h.tech_alert, techPast = h.tech_history || [];
    if (tech) alerts = alerts.filter(function (a) { return (tech.l1 || []).indexOf(a.l1) < 0; });
    if (tech) {
      html += '<div class="digits-alert digits-tech"><strong>科技股集体冲高回落警告（' + esc(h.asof) + '）</strong><ul>' +
        sectorHtml(tech, 'tech', techLine(tech)) + '</ul><p class="note">' + esc(ev.tech_spike || '') + '。只作记录。</p></div>';
    }
    if (alerts.length) {
      html += '<div class="digits-alert"><strong>' + (tech ? '其他' : '') + '行业集体冲高回落警告（' + esc(h.asof) + '）</strong>' +
        '<p class="note">冲高回落只数 / 行业总数 · 展开查看详情</p><ul>' +
        alerts.map(function (a) { return sectorHtml(a, a.l2, spikeLine(a)); }).join('') +
        '</ul><p class="note">' + esc(ev.industry_spike || '') + '。幅度不大，是提示不是结论。</p></div>';
    } else if (!tech) {
      html += '<p class="note">' + esc(h.asof) + ' 没有行业达到集体冲高回落警告线（行业内冲高回落的股票占比 ≥ ' + line + '%）。</p>';
    }
    if (items.length) {
      html += '<details class="digits-history"><summary>名单（' + items.length + ' 只，冲高回落的排在前面）</summary><div class="table-scroll"><table class="digits-day-table" role="table"><thead><tr>' +
        '<th>股票（点一行，在表上方看 K 线）</th><th>行业</th><th class="r">最高价</th><th>数字</th><th class="r">最高比前收盘</th><th class="r">收盘比最高</th><th>冲高回落</th></tr></thead><tbody>' +
        items.map(function (e, i) {
          return '<tr class="digits-row" data-digits-day="' + i + '" tabindex="0" aria-expanded="false"><td><a href="stock.html?code=' + esc(e.code) + '">' + esc(e.name) + '</a> <small>' + esc(e.code) + '</small></td><td>' + esc(e.l2 || '—') +
            '</td><td class="r">' + px(e.price) + '</td><td>' + esc(e.type) + '</td><td class="r">' + pct(e.up_pct) + '</td><td class="r">' + pct(e.back_pct) +
            '</td><td>' + (e.spike ? '是' : '') + '</td></tr>';
        }).join('') + '</tbody></table></div></details>';
    }
    if (techPast.length) {
      html += '<details class="digits-history"><summary>此前的科技股集体冲高回落记录（' + techPast.length + ' 条）</summary><div class="table-scroll"><table><thead><tr>' +
        '<th>日期</th><th class="r">成分</th><th class="r">冲高回落</th><th class="r">占比</th><th class="r">其中形态或整数</th><th>占比最高的行业</th></tr></thead><tbody>' +
        techPast.map(function (a) {
          return '<tr><td>' + esc(a.date) + '</td><td class="r">' + a.n + '</td><td class="r">' + a.spike + '</td><td class="r">' + a.share_pct.toFixed(1) +
            '%</td><td class="r">' + a.pattern + '</td><td>' + esc((a.parts || []).slice(0, 3).map(function (p) { return p.l2 + ' ' + p.share_pct.toFixed(1) + '%'; }).join('，')) + '</td></tr>';
        }).join('') + '</tbody></table></div></details>';
    }
    if (past.length) {
      html += '<details class="digits-history"><summary>此前的行业集体冲高回落记录（' + past.length + ' 条）</summary><div class="table-scroll"><table><thead><tr>' +
        '<th>日期</th><th>行业</th><th class="r">成分</th><th class="r">冲高回落</th><th class="r">占比</th><th class="r">其中形态或整数</th></tr></thead><tbody>' +
        past.map(function (a) {
          return '<tr><td>' + esc(a.date) + '</td><td>' + esc(a.l2) + ' <small>' + esc(a.l1) + '</small></td><td class="r">' + a.n +
            '</td><td class="r">' + a.spike + '</td><td class="r">' + a.share_pct.toFixed(1) + '%</td><td class="r">' + a.pattern + '</td></tr>';
        }).join('') + '</tbody></table></div></details>';
    }
    return html + '<p class="note">回测（2015–2025，分三段）：' + esc(ev.day_high || '') + '。' + esc(ev.spike || '') +
      '。也就是说，之后偏弱来自冲高回落本身，最高价是不是对子没有带来差别，最高价是整数的弱一些；这一栏只作记录。</p></section>';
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
  /* marks：{ record, cci } 两个可叠加的筛选；find：名称或代码。都在截取显示条数之前生效。 */
  function pick(data, side, filter, marks, find) {
    var m = marks || {}, q = String(find || '').trim().toLowerCase();
    return list(data, side).filter(function (e) {
      return (filter === 'all' || e.status === filter) && (!m.record || e.record) && (!m.cci || e.cci) &&
        (!q || (e.code + ' ' + e.name).toLowerCase().indexOf(q) >= 0);
    });
  }
  function tableHtml(data, side, filter, marks, find) {
    var rows = pick(data, side, filter, marks, find);
    if (!rows.length && String(find || '').trim()) return '<p class="note">名单里没有这只股票。</p>';
    if (!rows.length) return '<p class="note">这一类目前没有记录。</p>';
    var shown = rows.slice(0, 1500);
    var top = side === 'top';
    return '<div class="table-scroll"><table class="digits-table" role="table"><thead><tr><th>日期</th><th>股票</th><th>行业</th><th class="r">' +
      (top ? '最高价' : '最低价') + '</th><th>形态</th><th>标记</th><th>状态</th><th class="r">最新收盘</th><th class="r">距该价</th></tr></thead><tbody>' +
      shown.map(function (e, i) {
        return '<tr class="digits-row" data-digits-key="' + esc(e.code + ' ' + e.name) + '" data-digits-id="' + esc(e.code + '|' + e.date) + '" data-digits-i="' + i + '" tabindex="0" aria-expanded="false"><td>' + esc(md(e.date)) + '</td><td><a href="stock.html?code=' + esc(e.code) + '">' + esc(e.name) + '</a> <small>' + esc(e.code) +
          '</small></td><td>' + esc(e.l2 || '未分类') + '</td><td class="r m">' + px(e.price) + '</td><td>' + esc(e.type) +
          (e.nine ? ' <small>' + (top ? '高 9' : '低 9') + '</small>' : '') + '</td><td>' +
          esc([e.record ? (top ? '新高' : '新低') : '', e.cci ? 'CCI' : ''].filter(Boolean).join(' · ') || '—') + '</td><td' + (e.status === 'warn' ? ' class="wn"' : '') + '>' +
          esc(statusText(e)) + '</td><td class="r m">' + px(e.close) + '</td><td class="r m">' + pct(e.from_price_pct) + '</td></tr>';
      }).join('') + '</tbody></table></div>' +
      (rows.length > shown.length ? '<p class="note">共 ' + rows.length + ' 条，显示最近 ' + shown.length + ' 条。</p>' : '');
  }
  function ruleText(data, side) {
    var p = (data && data.params) || {}, ev = (data && data.evidence) || {};
    var w = p.window || 120;
    if (side === 'top') {
      return '对子顶：当天最高价是五种形态之一就列入，不要求创新高，也不要求 CCI。“新高”指高于此前 ' + w + ' 个交易日的最高价，“CCI”指 CCI(14) 高于 100，两项只作标记和筛选。' +
        (ev.marks ? '回测：' + ev.marks + '。' : '') + '之后 ' + p.top.wait +
        ' 个交易日内，收盘跌破那根 K 线的最低价且成交量达到前 5 日均量的 ' + p.top.vol + ' 倍，标为“放量跌破”。最高价被突破后不再算。回测：' + ev.top_warn + '；' + ev.digits + '。';
    }
    return '对子底：当天最低价是五种形态之一就列入，不要求创新低，也不要求 CCI。“新低”指低于此前 ' + w + ' 个交易日的最低价，“CCI”指 CCI(14) 低于 −100，两项只作标记和筛选。之后 ' + p.bottom.wait +
      ' 个交易日内，收盘站上那根 K 线的最高价且成交量达到前 5 日均量的 ' + p.bottom.vol + ' 倍，标为“已突破”。最低价被跌破后不算。回测：' + ev.bottom + '；' + ev.digits + '。';
  }
  var BAR_W = 8, CHART_H = 260, PAD_T = 22, PAD_B = 22, CHART_BARS = 250;
  /* bars：LPPL.stock.kline(code, 'd') 的前复权日线；返回图和那根 K 线的横坐标，供定位用。 */
  function chartHtml(bars, e) {
    var all = (bars || []).filter(function (b) { return b && Number.isFinite(b.h) && Number.isFinite(b.l); });
    var at = -1;
    all.forEach(function (b, i) { if (b.t === e.date) at = i; });
    if (at < 0) return { html: '<p class="note">日线里没有 ' + esc(e.date) + ' 这一天，画不出位置。</p>', x: null };
    var from = Math.max(0, Math.min(at - 60, all.length - CHART_BARS));
    var rows = all.slice(from), k = at - from, top = e.side === 'top';
    var hi = Math.max.apply(null, rows.map(function (b) { return b.h; }));
    var lo = Math.min.apply(null, rows.map(function (b) { return b.l; }));
    var span = hi - lo || 1, w = rows.length * BAR_W + 56;
    var y = function (v) { return PAD_T + (hi - v) / span * (CHART_H - PAD_T - PAD_B); };
    var cx = function (i) { return i * BAR_W + BAR_W / 2; };
    var mark = rows[k], level = top ? mark.l : mark.h, ext = top ? mark.h : mark.l;
    var idx = function (d) { var n = -1; rows.forEach(function (b, i) { if (b.t === d) n = i; }); return n; };
    var out = '<rect class="digits-band" x="' + (k * BAR_W - 1) + '" y="0" width="' + (BAR_W + 2) + '" height="' + CHART_H + '"/>';
    out += rows.map(function (b, i) {
      var up = b.c >= b.o, a = y(Math.max(b.o, b.c)), z = y(Math.min(b.o, b.c));
      return '<g class="' + (up ? 'k-up' : 'k-dn') + '"><line x1="' + cx(i) + '" x2="' + cx(i) + '" y1="' + y(b.h).toFixed(1) + '" y2="' + y(b.l).toFixed(1) +
        '"/><rect x="' + (i * BAR_W + 1) + '" y="' + a.toFixed(1) + '" width="' + (BAR_W - 2) + '" height="' + Math.max(z - a, 1).toFixed(1) + '"/></g>';
    }).join('');
    out += '<line class="digits-level" x1="' + (k * BAR_W) + '" x2="' + (rows.length * BAR_W) + '" y1="' + y(level).toFixed(1) + '" y2="' + y(level).toFixed(1) + '"/>' +
      '<text class="digits-tag" x="' + (rows.length * BAR_W + 3) + '" y="' + (y(level) + 4).toFixed(1) + '">' + px(level) + '</text>' +
      '<text class="digits-tag digits-mark" text-anchor="middle" x="' + cx(k) + '" y="' + (top ? Math.max(y(ext) - 6, 10) : Math.min(y(ext) + 14, CHART_H - 4)).toFixed(1) + '">' +
      esc(md(e.date) + (top ? ' 最高 ' : ' 最低 ') + px(ext)) + '</text>';
    [[e.confirm_date, top ? '放量跌破' : '放量突破'], [e.void_date, top ? '被突破' : '跌破']].forEach(function (m) {
      var n = m[0] ? idx(m[0]) : -1;
      if (n < 0) return;
      out += '<line class="digits-after" x1="' + cx(n) + '" x2="' + cx(n) + '" y1="' + PAD_T + '" y2="' + (CHART_H - PAD_B) + '"/>' +
        '<text class="digits-tag" text-anchor="middle" x="' + cx(n) + '" y="' + (PAD_T - 6) + '">' + esc(md(m[0]) + ' ' + m[1]) + '</text>';
    });
    var last = rows[rows.length - 1];
    return {
      html: '<p class="note">' + esc(e.name + ' 日线（前复权，' + rows[0].t + ' 至 ' + last.t + '）。竖条是 ' + md(e.date) + (e.plain ? ' 的' : top ? ' 的对子顶' : ' 的对子底') +
        ' K 线，横线是它的' + (top ? '最低价 ' : '最高价 ') + px(level) + '。前复权价和名单里的盘面价在除权除息后会不同。') +
        ' <a href="stock.html?code=' + esc(e.code) + '">打开个股页</a></p>' +
        '<div class="digits-chart" data-digits-chart><svg width="' + w + '" height="' + CHART_H + '" viewBox="0 0 ' + w + ' ' + CHART_H +
        '" role="img" aria-label="' + esc(e.name + ' 日 K 线，标出 ' + e.date + ' 的 K 线') + '">' + out + '</svg></div>',
      x: cx(k)
    };
  }
  function keepText(data, side) {
    var p = (data && data.params) || {}, d = p.list_days, top = side === 'top';
    if (!d) return '';
    if (!p.plain_days) return '<p class="note">名单只保留最近 ' + d[side] + ' 个交易日出现的' + (top ? '对子顶' : '对子底，其中已跌破的只保留最近 10 个交易日') + '；更早的不在表里。</p>';
    return '<p class="note">保留天数：带“' + (top ? '新高' : '新低') + '”或“CCI”标记的保留最近 ' + d[side] + ' 个交易日（其中已' + (top ? '被突破' : '跌破') + '的 ' + p.void_days +
      ' 个交易日），两项都没有的只保留最近 ' + p.plain_days + ' 个交易日；更早的不在表里。</p>';
  }
  function panelHtml(data, side, filter, marks, find) {
    var c = counts(data, side), m = marks || {}, top = side === 'top';
    var n = function (k) { return list(data, side).filter(function (e) { return e[k]; }).length; };
    var toggles = [['record', top ? '创 120 日新高' : '创 120 日新低'], ['cci', top ? 'CCI 高于 100' : 'CCI 低于 −100']].map(function (t) {
      return '<button class="chip" type="button" data-digits-mark="' + t[0] + '" aria-pressed="' + !!m[t[0]] + '">' + t[1] + ' <small>' + n(t[0]) + '</small></button>';
    }).join('');
    var chips = FILTERS[side].map(function (f) {
      return '<button class="chip" type="button" data-digits-filter="' + f[0] + '" aria-pressed="' + (f[0] === filter) + '">' + f[1] +
        ' <small>' + (c[f[0]] || 0) + '</small></button>';
    }).join('');
    return (top ? alertHtml(data) + dayHighHtml(data) : '') +
      '<h3 class="digits-list-title">' + (top ? '对子顶' : '对子底') + '名单</h3>' +
      '<p class="note">点击行展开日 K 线，点击股票名称进入个股页。</p>' +
      '<div class="chips digits-filters" role="group" aria-label="状态">' + chips +
      '<input class="digits-find" type="search" data-digits-find placeholder="名称或代码" aria-label="在名单里查找股票"></div>' +
      '<div class="chips digits-filters" role="group" aria-label="只看">' + toggles + '</div>' + keepText(data, side) +
      '<div data-digits-table>' + tableHtml(data, side, filter, m, find) + '</div>' +
      industryHtml(data, side) + conceptRankHtml(data, side) +
      (top ? historyHtml(data) + conceptHtml(data) : '') + '<p class="note">' + esc(ruleText(data, side)) +
      ' 五种形态：对子（小数两位相同）、豹子（小数两位相同且等于整数个位）、拖拉机（整数个位和小数两位连续递增）、AABB、ABAB。</p>';
  }

  function mount(body, tabs, data, loadBars) {
    var side = 'top', filter = defaultFilter(data, side), find = '', cache = {}, marks = { record: false, cci: false };
    var nav = null;
    function closeChart(restore) {
      var opener = restore && nav && nav.ctx.el(nav.i);
      var old = body.querySelector('.digits-detail');
      if (old) old.remove();
      body.querySelectorAll('[aria-expanded="true"][data-digits-i], [aria-expanded="true"][data-digits-day]').forEach(function (r) { r.setAttribute('aria-expanded', 'false'); });
      nav = null;
      if (opener && opener.isConnected) opener.focus({ preventScroll: false });
    }
    // ctx: { key, list, place(row), el(i) }；同一份名单里用 ← → 换股票
    function showAt(ctx, i) {
      var e = ctx.list[i], same = nav && nav.key === ctx.key && nav.i === i;
      closeChart();
      if (!e || same) return;
      nav = { key: ctx.key, i: i, ctx: ctx };
      var el = ctx.el(i);
      if (el) { el.setAttribute('aria-expanded', 'true'); if (el.scrollIntoView) el.scrollIntoView({ block: 'nearest' }); }
      var row = document.createElement('div');
      row.className = 'digits-detail';
      row.innerHTML = navHtml(ctx.list, i) + '<div data-digits-chart-box><p class="note">日线加载中。</p></div>';
      ctx.place(row);
      row.querySelectorAll('[data-digits-step]').forEach(function (b) {
        b.addEventListener('click', function () { move(Number(b.dataset.digitsStep), true); });
      });
      row.querySelector('[data-digits-close]').addEventListener('click', function () { closeChart(true); });
      row.scrollIntoView({ block: 'nearest' });
      var out = row.querySelector('[data-digits-chart-box]');
      if (!loadBars) { out.innerHTML = '<p class="note">这里取不到日线。</p>'; return; }
      (cache[e.code] || (cache[e.code] = Promise.resolve().then(function () { return loadBars(e.code); }))).then(function (res) {
        if (!row.isConnected) return;
        var c = chartHtml(res && res.bars, e);
        out.innerHTML = c.html;
        var box = row.querySelector('[data-digits-chart]');
        if (box && c.x != null) box.scrollLeft = Math.max(c.x - box.clientWidth / 2, 0);
      }).catch(function () {
        delete cache[e.code];
        if (row.isConnected) out.innerHTML = '<p class="note">日线没有取到，稍后再点一次。</p>';
      });
    }
    function move(d, refocus) {
      if (!nav || nav.ctx.list.length < 2) return;
      showAt(nav.ctx, step(nav.i, nav.ctx.list.length, d));
      var b = refocus && body.querySelector('.digits-detail [data-digits-step="' + d + '"]');
      if (b) b.focus();
    }
    function tableCtx() {
      var wrap = body.querySelector('[data-digits-table] .table-scroll');
      return {
        key: 'table', list: pick(data, side, filter, marks, find).slice(0, 1500),
        place: function (row) { wrap.before(row); },
        el: function (i) { return wrap.querySelector('.digits-row[data-digits-i="' + i + '"]'); }
      };
    }
    function dayCtx() {
      var wrap = body.querySelector('.digits-dayhigh [data-digits-day]').closest('.table-scroll');
      return {
        key: 'day', list: dayList(data).map(function (e) { e.plain = true; return e; }),
        place: function (row) { wrap.before(row); },
        el: function (i) { return wrap.querySelector('[data-digits-day="' + i + '"]'); }
      };
    }
    function spikeCtx(btn) {
      var h = data.day_high || {}, key = btn.dataset.digitsSpike, group = btn.closest('.digits-stocks');
      var a = key === 'tech' ? h.tech_alert : (h.alerts || []).filter(function (x) { return x.l2 === key; })[0];
      return {
        key: 'spike:' + key, list: spikeList(a, h.asof).map(function (e) { e.plain = true; return e; }),
        place: function (row) { group.after(row); },
        el: function (i) { return group.querySelector('[data-digits-i="' + i + '"]'); }
      };
    }
    function onRow(tr, fn) {
      tr.addEventListener('click', function (ev) { if (!ev.target.closest('a')) fn(); });
      tr.addEventListener('keydown', function (ev) {
        if (ev.target === tr && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); fn(); }
      });
    }
    function bindRows() {
      body.querySelectorAll('[data-digits-table] .digits-row').forEach(function (tr) {
        onRow(tr, function () { showAt(tableCtx(), Number(tr.dataset.digitsI)); });
      });
    }
    function bindDay() {
      body.querySelectorAll('[data-digits-day]').forEach(function (tr) {
        onRow(tr, function () { showAt(dayCtx(), Number(tr.dataset.digitsDay)); });
      });
      body.querySelectorAll('[data-digits-spike]').forEach(function (b) {
        b.addEventListener('click', function () { showAt(spikeCtx(b), Number(b.dataset.digitsI)); });
      });
    }
    document.addEventListener('keydown', function (ev) {
      if (!nav || !body.isConnected || !body.getClientRects().length || ev.altKey || ev.ctrlKey || ev.metaKey) return;
      if (!body.contains(ev.target) && ev.target !== document.body) return;
      var detail = body.querySelector('.digits-detail');
      if (!detail || !detail.getClientRects().length) return;
      var t = ev.target, tag = t && t.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
      if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') { if (nav.ctx.list.length < 2) return; ev.preventDefault(); move(ev.key === 'ArrowLeft' ? -1 : 1, true); }
      else if (ev.key === 'Escape') closeChart(true);
    });
    function drawTable() {
      if (nav && nav.key === 'table') closeChart();
      var box = body.querySelector('[data-digits-table]');
      if (box) { box.innerHTML = tableHtml(data, side, filter, marks, find); bindRows(); }
    }
    function draw() {
      body.innerHTML = panelHtml(data, side, filter, marks, find);
      nav = null;
      bindRows();
      bindDay();
      var box = body.querySelector('[data-digits-find]');
      if (box) { box.value = find; box.addEventListener('input', function () { find = box.value; drawTable(); }); }
      var filters = body.querySelectorAll('[data-digits-filter]');
      filters.forEach(function (b) {
        b.addEventListener('click', function () {
          filter = b.dataset.digitsFilter;
          filters.forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
          drawTable();
        });
      });
      body.querySelectorAll('[data-digits-mark]').forEach(function (b) {
        b.addEventListener('click', function () {
          var key = b.dataset.digitsMark;
          marks[key] = !marks[key];
          b.setAttribute('aria-pressed', String(marks[key]));
          drawTable();
        });
      });
    }
    var jump = tabs.parentElement && tabs.parentElement.querySelector('[data-digits-jump]');
    if (jump) {
      jump.hidden = false;
      jump.addEventListener('click', function () {
        body.querySelector('[data-digits-find]').focus({ preventScroll: true });
        body.querySelector('.digits-list-title').scrollIntoView({ block: 'start' });
      });
    }
    tabs.querySelectorAll('[data-digits-side]').forEach(function (b) {
      b.addEventListener('click', function () {
        side = b.dataset.digitsSide; filter = defaultFilter(data, side); marks = { record: false, cci: false };
        tabs.querySelectorAll('[data-digits-side]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
        draw();
      });
    });
    draw();
  }

  return { statusText: statusText, counts: counts, defaultFilter: defaultFilter, alertHtml: alertHtml, dayHighHtml: dayHighHtml, historyHtml: historyHtml, conceptHtml: conceptHtml, conceptRankHtml: conceptRankHtml, namesHtml: namesHtml,
    industryHtml: industryHtml, pick: pick, spikeNamesHtml: spikeNamesHtml, spikeList: spikeList, dayList: dayList, step: step, navHtml: navHtml, tableHtml: tableHtml, chartHtml: chartHtml, panelHtml: panelHtml, ruleText: ruleText, mount: mount };
});
