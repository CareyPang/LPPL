/* 个股结构观测台（双层结构 + 诊断与条件共振观测分离）：
   纯函数消费页面已拉取的后端与日线结构数据，零网络请求、不修改 lppl-data.js。
   Layer 1（中线结构观测）：融合 LPPLS 多尺度聚类/拟合、深跌与下跌类型、120 日区间位置、缠论中枢与可选大盘环境，
     输出未校准的启发式结构观测分（含逐项因子拆解）与多因子条件共振灯。
   Layer 2（短线 5–20 日客观结构位与四卡 + 分视角观察）：提炼上方最近结构位、下方最近结构位与历史极值观察带，
     渲染顶部区间、深跌止跌核对、短线结构条件对照、分视角结构观察（空仓观察 / 盈利持有观察 / 亏损持有观察 + 本地算术对照）。
   严格守住两条底线：历史回放（replay=true）零未来函数/隐藏事后统计；面向公众只做客观结构观察，不提供目标价、止损/止盈位、仓位或买卖操作建议。 */
(function (root, factory) {
  'use strict';
  var api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.LPPLStockWorkbench = api;
})(typeof window !== 'undefined' ? window : globalThis, function (root) {
  'use strict';

  var STANCES = [
    { id: 'flat', label: '空仓观察' },
    { id: 'profit', label: '盈利持有观察' },
    { id: 'loss', label: '亏损持有观察' },
  ];

  var EVIDENCE_LABELS = {
    historical_recompute: '历史重算',
    walk_forward: '历史重算',
    pass: '样本外通过',
    passed: '样本外通过',
    oos_passed: '样本外通过',
    descriptive: '描述统计',
    dev: '开发段',
    cal: '校准段',
    test: '测试段',
    dev_only: '仅开发段',
    dev_failed: '开发段未通过',
    research_candidate: '研究候选',
    none: '无证据',
    no_evidence: '无证据',
    not_computed: '未计算',
  };

  var STYLE_ID = 'lppl-swb-style';
  var STYLES = [
    '.swb{display:grid;gap:14px;border:1px solid var(--line,#E3E7EE);border-radius:16px;background:var(--glass,#FFFFFF);padding:16px;min-width:0;color:var(--ink,#131722);font-family:var(--f-u,"Inter","Noto Sans SC","PingFang SC","Microsoft YaHei UI",system-ui,sans-serif)}',
    '.swb *{box-sizing:border-box}',
    '.swb-head{display:flex;flex-wrap:wrap;align-items:flex-start;justify-content:space-between;gap:10px;padding-bottom:12px;border-bottom:1px solid var(--line,#E3E7EE)}',
    '.swb-title-wrap{min-width:0;display:grid;gap:4px}',
    '.swb-eyebrow{font-size:11px;font-weight:600;letter-spacing:.08em;color:var(--ink-3,#6A6D78);text-transform:uppercase}',
    '.swb-title{margin:0;font-size:18px;line-height:1.3;font-weight:700}',
    '.swb-meta{font-size:12px;color:var(--ink-3,#6A6D78)}',
    '.swb-replay{margin:0;padding:8px 12px;border-radius:10px;border:1px solid #C8D8F5;background:#EEF4FF;color:#1F4E9E;font-size:12.5px;line-height:1.5}',
    '.swb-light{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;padding:12px 14px;border-radius:12px;border:1px solid #D9E2EC;background:#F6F8FB}',
    '.swb-light[data-tone="red"]{border-color:#F5C2C7;background:#FFF5F5}',
    '.swb-light[data-tone="amber"]{border-color:#F3D9B1;background:#FFFBF2}',
    '.swb-light[data-tone="green"]{border-color:#BFE4D2;background:#F2FBF6}',
    '.swb-light[data-tone="blue"]{border-color:#BFD6FB;background:#EFF5FF}',
    '.swb-light-main{display:grid;gap:4px;min-width:0;flex:1 1 240px}',
    '.swb-light-pill{display:inline-flex;align-items:center;gap:6px;width:max-content;max-width:100%;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;background:#FFFFFF;border:1px solid currentColor}',
    '.swb-light[data-tone="red"] .swb-light-pill{color:#B4232C}',
    '.swb-light[data-tone="amber"] .swb-light-pill{color:#9A5B00}',
    '.swb-light[data-tone="green"] .swb-light-pill{color:#0E6545}',
    '.swb-light[data-tone="blue"] .swb-light-pill{color:#1F5FD6}',
    '.swb-light[data-tone="gray"] .swb-light-pill{color:#4C525E}',
    '.swb-light-headline{margin:0;font-size:14.5px;font-weight:600;color:var(--ink,#131722)}',
    '.swb-light-detail{margin:0;font-size:12.5px;color:var(--ink-2,#4C525E);line-height:1.55}',
    '.swb-scores-label{margin:0 0 -6px;font-size:12px;font-weight:600;color:var(--ink-2,#4C525E)}',
    '.swb-scores{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}',
    '.swb-score{border:1px solid var(--line,#E3E7EE);border-radius:12px;background:#FAFBFD;padding:10px 12px;display:grid;gap:6px;min-width:0}',
    '.swb-score-top{display:flex;align-items:baseline;justify-content:space-between;gap:8px}',
    '.swb-score-name{font-size:12.5px;font-weight:600;color:var(--ink-2,#4C525E)}',
    '.swb-score-val{font-family:var(--f-m,monospace);font-variant-numeric:tabular-nums;font-size:20px;font-weight:700;color:var(--ink,#131722)}',
    '.swb-score-val small{font-size:11px;font-weight:500;color:var(--ink-3,#6A6D78);margin-left:2px}',
    '.swb-bar{height:6px;border-radius:999px;background:#E6EBF3;overflow:hidden}',
    '.swb-bar>span{display:block;height:100%;border-radius:999px;background:var(--cyan,#1F5FD6)}',
    '.swb-score[data-metric="top"] .swb-bar>span{background:#D6303A}',
    '.swb-score[data-metric="bottom"] .swb-bar>span{background:#11845A}',
    '.swb-score[data-metric="swing"] .swb-bar>span{background:#1F5FD6}',
    '.swb-factors{margin:0;padding-left:16px;font-size:11.5px;color:var(--ink-3,#6A6D78);line-height:1.5}',
    '.swb-levels{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;padding:10px 12px;border-radius:12px;border:1px solid var(--line,#E3E7EE);background:#F6F8FB}',
    '.swb-lvl{min-width:0;display:grid;gap:2px}',
    '.swb-lvl small{font-size:11.5px;color:var(--ink-3,#6A6D78)}',
    '.swb-lvl b{font-family:var(--f-m,monospace);font-variant-numeric:tabular-nums;font-size:14px;color:var(--ink,#131722);overflow-wrap:anywhere}',
    '.swb-lvl span{font-size:11.5px;color:var(--ink-2,#4C525E);overflow-wrap:anywhere}',
    '.swb-controls{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px}',
    '.swb-tabs{display:inline-flex;flex-wrap:wrap;gap:6px}',
    '.swb-tab{min-height:36px;padding:6px 14px;border-radius:999px;border:1px solid var(--line-2,#C9D1DE);background:#FFFFFF;color:var(--ink-2,#4C525E);font-size:13px;font-weight:600;cursor:pointer}',
    '.swb-tab[aria-selected="true"]{background:var(--ink,#131722);border-color:var(--ink,#131722);color:#FFFFFF}',
    '.swb-cost{display:flex;flex-wrap:wrap;align-items:center;gap:8px;font-size:12.5px;color:var(--ink-2,#4C525E)}',
    '.swb-cost input{width:110px;min-height:34px;padding:4px 8px;border:1px solid var(--line-2,#C9D1DE);border-radius:8px;font-family:var(--f-m,monospace);font-size:13px;background:#FFFFFF;color:var(--ink,#131722)}',
    '.swb-cost-note{font-size:11.5px;color:var(--ink-3,#6A6D78)}',
    '.swb-cost-summary{margin:0;padding:8px 10px;border-radius:8px;background:#F6F8FB;border:1px dashed var(--line-2,#C9D1DE);font-size:12.5px;line-height:1.55;color:var(--ink,#131722)}',
    '.swb-cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}',
    '.swb-card{border:1px solid var(--line,#E3E7EE);border-radius:12px;background:#FFFFFF;padding:12px 14px;display:grid;gap:8px;align-content:start;min-width:0}',
    '.swb-card-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px}',
    '.swb-card-head h3{margin:0;font-size:15px;font-weight:700}',
    '.swb-tag{display:inline-flex;align-items:center;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:600;background:#EEF1F6;color:var(--ink-2,#4C525E)}',
    '.swb-tag[data-tone="red"]{background:#FDEEF0;color:#B4232C}',
    '.swb-tag[data-tone="amber"]{background:#FFF6E5;color:#9A5B00}',
    '.swb-tag[data-tone="green"]{background:#EFFAF4;color:#0E6545}',
    '.swb-tag[data-tone="blue"]{background:#EAF2FF;color:#1F5FD6}',
    '.swb-card p{margin:0;font-size:13px;line-height:1.6;color:var(--ink-2,#4C525E);overflow-wrap:anywhere}',
    '.swb-list{margin:0;padding-left:18px;display:grid;gap:4px;font-size:12.5px;line-height:1.55;color:var(--ink-2,#4C525E)}',
    '.swb-list li b{color:var(--ink,#131722)}',
    '.swb-kv{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 10px;margin:0}',
    '.swb-kv>div{min-width:0;padding:6px 8px;border-radius:8px;background:#F6F8FB}',
    '.swb-kv dt{font-size:11px;color:var(--ink-3,#6A6D78)}',
    '.swb-kv dd{margin:2px 0 0;font-family:var(--f-m,monospace);font-variant-numeric:tabular-nums;font-size:12.5px;font-weight:600;color:var(--ink,#131722);overflow-wrap:anywhere}',
    '.swb-check{list-style:none;margin:0;padding:0;display:grid;gap:4px;font-size:12.5px}',
    '.swb-check li{display:flex;align-items:flex-start;gap:6px;color:var(--ink-2,#4C525E)}',
    '.swb-check .ok{color:#0E6545;font-weight:700}',
    '.swb-check .no{color:#9A5B00;font-weight:700}',
    '.swb-check .na{color:#6A6D78;font-weight:700}',
    '.swb-foot{margin:0;font-size:12px;color:var(--ink-3,#6A6D78);line-height:1.5}',
    '@media (max-width:760px){.swb-scores,.swb-levels,.swb-cards{grid-template-columns:minmax(0,1fr)}}',
    '@media (max-width:560px){.swb{padding:12px;gap:12px}.swb-kv{grid-template-columns:minmax(0,1fr)}}',
  ].join('');

  function isFiniteNum(v) {
    return typeof v === 'number' && Number.isFinite(v);
  }

  function toNum(v) {
    if (v == null || v === '' || typeof v === 'boolean') return null;
    var n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function px(v) {
    var n = toNum(v);
    return n == null ? '—' : n.toFixed(2);
  }

  function pct(v, signed, digits) {
    var n = toNum(v);
    if (n == null) return '—';
    var d = digits == null ? 1 : digits;
    var prefix = signed ? (n > 0 ? '+' : n < 0 ? '−' : '') : (n < 0 ? '−' : '');
    return prefix + Math.abs(n * 100).toFixed(d) + '%';
  }

  function gap(price, close) {
    var p = toNum(price), c = toNum(close);
    if (p == null || c == null || c <= 0) return null;
    return p / c - 1;
  }

  function normalizeStance(stance) {
    var s = String(stance || 'flat').toLowerCase().trim();
    return s === 'profit' || s === 'loss' ? s : 'flat';
  }

  function parseCost(costPrice) {
    var n = toNum(costPrice);
    return n != null && n > 0 ? n : null;
  }

  function evLabel(code) {
    if (!code) return '未知';
    var key = String(code).trim();
    if (EVIDENCE_LABELS[key]) return EVIDENCE_LABELS[key];
    if (key.indexOf('fail') === 0) return '未过样本外';
    return key;
  }

  function isFailedEv(code) {
    var key = String(code || '').trim();
    return key === 'dev_failed' || key.indexOf('fail') === 0;
  }

  function validDate(s) {
    return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s);
  }

  function extractTopIntervals(top) {
    if (!top || typeof top !== 'object') return [];
    var out = [];
    var scales = ['6-12m', '12-24m'];
    scales.forEach(function (scale) {
      var clusters = top.scale_clusters && Array.isArray(top.scale_clusters[scale])
        ? top.scale_clusters[scale]
        : (top.clusters && Array.isArray(top.clusters[scale]) ? top.clusters[scale] : null);
      if (clusters && clusters.length) {
        var valid = clusters.filter(function (c) { return c && validDate(c.q20_date) && validDate(c.q80_date); });
        if (valid.length) {
          var main = valid.slice().sort(function (a, b) { return (toNum(b.share) || 0) - (toNum(a.share) || 0); })[0];
          out.push({
            scale: scale,
            kind: 'cluster',
            q20_date: main.q20_date,
            q80_date: main.q80_date,
            share: toNum(main.share),
            n: toNum(main.n),
            n_scale: toNum(main.n_scale),
          });
          return;
        }
      }
      var sw = Array.isArray(top.scale_windows)
        ? top.scale_windows.find(function (w) { return w && w.scale === scale && validDate(w.q20_date) && validDate(w.q80_date); })
        : null;
      if (sw) {
        out.push({
          scale: scale,
          kind: 'window',
          q20_date: sw.q20_date,
          q80_date: sw.q80_date,
          share: null,
          n: null,
          n_scale: null,
        });
        return;
      }
      if (scale === '6-12m' && top.window && validDate(top.window.start) && validDate(top.window.end)) {
        out.push({
          scale: scale,
          kind: 'window',
          q20_date: top.window.start,
          q80_date: top.window.end,
          share: null,
          n: null,
          n_scale: null,
        });
      }
    });
    return out;
  }

  function normalizeMarketContext(marketContext, replay, asof) {
    if (!marketContext || typeof marketContext !== 'object') return null;
    if (replay && validDate(marketContext.asof) && validDate(asof) && marketContext.asof > asof) {
      return null;
    }
    if (Array.isArray(marketContext.indices) && marketContext.indices.length) {
      var list = marketContext.indices.filter(function (it) { return it && typeof it === 'object'; });
      if (!list.length) return null;
      var bench = list.find(function (x) { return x.sym === 'sh000300'; })
        || list.find(function (x) { return x.sym === 'sh000001'; })
        || list[0];
      var topRiskCount = list.filter(function (x) { return x.has_top === true || x.tier === 'top_risk'; }).length;
      var bottomProbeCount = list.filter(function (x) { return x.tier === 'bottom_probe' || (toNum(x.bottom_score) || 0) >= 60; }).length;
      var scores = list.map(function (x) { return toNum(x.bottom_score); }).filter(isFiniteNum);
      var maxBottomScore = scores.length ? Math.max.apply(null, scores) : null;
      return {
        asof: marketContext.asof || bench.asof || null,
        indexName: bench.name || bench.sym || '宽基指数',
        bottomScore: toNum(bench.bottom_score) != null ? toNum(bench.bottom_score) : maxBottomScore,
        maxBottomScore: maxBottomScore,
        hasTop: topRiskCount > 0 || bench.has_top === true,
        topRiskCount: topRiskCount,
        bottomProbeCount: bottomProbeCount,
        totalIndices: list.length,
        tier: topRiskCount >= 2 ? 'top_risk' : (bottomProbeCount >= 2 ? 'bottom_probe' : (bench.tier || 'neutral')),
      };
    }
    var score = toNum(marketContext.bottomScore != null ? marketContext.bottomScore : marketContext.bottom_score);
    var hasTop = Boolean(marketContext.hasTop || marketContext.has_top || marketContext.tier === 'top_risk');
    var topCount = toNum(marketContext.topRiskCount) || (hasTop ? 1 : 0);
    var bottomCount = toNum(marketContext.bottomProbeCount) || (score != null && score >= 60 ? 1 : 0);
    return {
      asof: marketContext.asof || null,
      indexName: marketContext.indexName || marketContext.name || '大盘环境',
      bottomScore: score,
      maxBottomScore: score,
      hasTop: hasTop,
      topRiskCount: topCount,
      bottomProbeCount: bottomCount,
      totalIndices: toNum(marketContext.totalIndices) || 1,
      tier: marketContext.tier || (hasTop ? 'top_risk' : (score != null && score >= 60 ? 'bottom_probe' : 'neutral')),
    };
  }

  function resolveClose(pricePosition, holdingSituation, dip, record, replay, asof) {
    if (pricePosition && pricePosition.levels && isFiniteNum(pricePosition.levels.close)) return pricePosition.levels.close;
    if (holdingSituation && isFiniteNum(holdingSituation.close)) return holdingSituation.close;
    if (dip && dip.state && isFiniteNum(dip.state.close)) return dip.state.close;
    if (record && record.price_history && Array.isArray(record.price_history.close) && record.price_history.close.length) {
      var closes = record.price_history.close;
      var dates = record.price_history.dates;
      if (replay && validDate(asof)) {
        if (!Array.isArray(dates) || dates.length !== closes.length) return null;
        for (var k = dates.length - 1; k >= 0; k -= 1) {
          if (validDate(dates[k]) && dates[k] <= asof) {
            var v = toNum(closes[k]);
            if (v != null) return v;
          }
        }
        return null;
      }
      var last = toNum(closes[closes.length - 1]);
      if (last != null) return last;
    }
    return null;
  }

  function resolveAsof(record, pricePosition, holdingSituation, dip) {
    if (record && validDate(record.asof)) return record.asof;
    if (pricePosition && pricePosition.levels && validDate(pricePosition.levels.date)) return pricePosition.levels.date;
    if (holdingSituation && validDate(holdingSituation.date)) return holdingSituation.date;
    if (dip && dip.state && validDate(dip.state.asof)) return dip.state.asof;
    return '';
  }

  function classifyFallType(dip, pricePosition, holdingSituation) {
    var st = dip && dip.state ? dip.state : {};
    var reg = dip && dip.regime ? dip.regime : {};
    var dd = toNum(st.dd);
    var source = 'dip';
    if (dd == null && holdingSituation && isFiniteNum(holdingSituation.close) && isFiniteNum(holdingSituation.high) && holdingSituation.high > 0) {
      dd = holdingSituation.close / holdingSituation.high - 1;
      source = '120d';
    }
    if (dd == null && pricePosition && pricePosition.levels && isFiniteNum(pricePosition.levels.close) && isFiniteNum(pricePosition.levels.h60) && pricePosition.levels.h60 > 0) {
      dd = pricePosition.levels.close / pricePosition.levels.h60 - 1;
      source = '60d';
    }
    if (dd == null) {
      return {
        code: 'unknown',
        label: '数据不足',
        dd: null,
        speedPerDay: null,
        detail: '缺少距阶段高点的回撤数据，暂无法判定下跌类型。',
      };
    }

    var inStructure = Boolean(dip && dip.in_structure === true);
    if (dd > -0.20 && !inStructure) {
      return {
        code: 'not_deep',
        label: '非深跌',
        dd: dd,
        speedPerDay: null,
        detail: '距阶段高点回撤 ' + pct(dd, true) + '（浅于 −20%），不处于深跌结构区间。',
      };
    }

    var td = toNum(st.td_since_peak);
    var speed = td != null && td > 0 ? Math.abs(dd) / td : null;
    var rv20 = toNum(st.rv20);
    var rv20Pct = toNum(st.rv20_pct5y);
    var ret20 = toNum(st.ret20);
    var pHi = toNum(reg.p_hi_filtered);
    var amp = pricePosition && pricePosition.levels ? toNum(pricePosition.levels.amp) : null;

    var fastDrop = speed != null && speed >= 0.0045;
    var sharpRecent = ret20 != null && ret20 <= -0.15;
    var highVol = (pHi != null && pHi >= 0.65)
      || (rv20 != null && rv20 >= 0.50)
      || (rv20Pct != null && rv20Pct >= 0.80)
      || (amp != null && amp >= 0.055);
    var isPanic = fastDrop || sharpRecent || (highVol && (td == null || td <= 120));

    if (isPanic) {
      var reasons = [];
      if (fastDrop) reasons.push('回撤速率较快（' + Math.round(td) + ' 交易日跌 ' + pct(dd, true) + '）');
      if (sharpRecent) reasons.push('近 20 日急跌 ' + pct(ret20, true));
      if (highVol) {
        if (rv20 != null) reasons.push('近 20 日年化波动 ' + pct(rv20));
        else if (amp != null) reasons.push('近 20 日均振幅 ' + pct(amp));
      }
      return {
        code: 'panic_crash',
        label: '恐慌急跌型',
        dd: dd,
        speedPerDay: speed,
        detail: '属于急跌高波出清阶段（' + (reasons.join('、') || '波动偏高') + '），余震与反抽反复概率较高，优先等待波动降温后再观察。',
      };
    }

    var slowDesc = td != null
      ? ('历时 ' + Math.round(td) + ' 个交易日回撤 ' + pct(dd, true) + '，日均回撤速率平缓')
      : ('阶段回撤 ' + pct(dd, true) + '，短期波动处于常态区间（' + source + ' 口径）');
    return {
      code: 'slow_bleed',
      label: '阴跌型',
      dd: dd,
      speedPerDay: speed,
      detail: '属于缓跌阴跌结构（' + slowDesc + '），筹码消化周期较长，需等待右侧站稳均线或底部结构确认后再评估。',
    };
  }

  function extractLevels(pricePosition, holdingSituation, close) {
    var raw = [];
    function push(label, price, priority, tag) {
      var p = toNum(price);
      if (p == null || p <= 0) return;
      raw.push({ label: label, price: p, priority: priority || 5, tag: tag || 'level' });
    }
    if (holdingSituation) {
      push('中枢上沿 ZG', holdingSituation.zg, 1, 'centre');
      push('中枢下沿 ZD', holdingSituation.zd, 1, 'centre');
      push('120日高点', holdingSituation.high, 4, 'range');
      push('120日低点', holdingSituation.low, 4, 'range');
    }
    if (pricePosition && pricePosition.levels) {
      var L = pricePosition.levels;
      push('10日前高', L.h10, 2, 'high');
      push('20日前高', L.h20, 3, 'high');
      push('60日前高', L.h60, 2, 'high');
      push('20日均线', L.ma20, 2, 'ma');
      push('60日均线', L.ma60, 2, 'ma');
      push('120日均线', L.ma120, 3, 'ma');
      push('10日前低', L.l10, 2, 'low');
      push('20日前低', L.l20, 3, 'low');
      push('60日前低', L.l60, 2, 'low');
    }
    if (pricePosition && pricePosition.r3 && isFiniteNum(pricePosition.r3.level)) {
      push('R3历史中位反弹位（检验未通过）', pricePosition.r3.level, 2, 'r3');
    }

    if (close == null || !raw.length) {
      return {
        close: close,
        resistances: [],
        supports: [],
        nearestResistance: null,
        nearestSupport: null,
        defenseLevel: null,
        reduceZone: null,
        observeZone: null,
      };
    }

    function mergeSide(items, asc) {
      var sorted = items.slice().sort(function (a, b) {
        return asc ? (a.price - b.price || a.priority - b.priority) : (b.price - a.price || a.priority - b.priority);
      });
      var merged = [];
      sorted.forEach(function (it) {
        var last = merged.length ? merged[merged.length - 1] : null;
        if (last && Math.abs(it.price - last.price) / Math.max(close, 1e-6) <= 0.0015) {
          if (last.labels.indexOf(it.label) < 0) last.labels.push(it.label);
        } else {
          merged.push({
            price: it.price,
            labels: [it.label],
            label: it.label,
            gap: gap(it.price, close),
            tag: it.tag,
          });
        }
      });
      return merged.map(function (m) {
        return {
          price: m.price,
          label: m.labels.join(' / '),
          gap: m.gap,
          tag: m.tag,
        };
      });
    }

    var resistances = mergeSide(raw.filter(function (x) { return x.price >= close; }), true).slice(0, 3);
    var supports = mergeSide(raw.filter(function (x) { return x.price < close; }), false).slice(0, 3);
    var nearestResistance = resistances[0] || null;
    var nearestSupport = supports[0] || null;

    var defenseLevel = null;
    if (holdingSituation && holdingSituation.centre === 'above' && isFiniteNum(holdingSituation.zg) && holdingSituation.zg < close) {
      defenseLevel = { label: '中枢上沿 ZG', price: holdingSituation.zg, gap: gap(holdingSituation.zg, close) };
    } else if (holdingSituation && holdingSituation.centre === 'inside' && isFiniteNum(holdingSituation.zd) && holdingSituation.zd < close) {
      defenseLevel = { label: '中枢下沿 ZD', price: holdingSituation.zd, gap: gap(holdingSituation.zd, close) };
    } else if (pricePosition && pricePosition.r2 && pricePosition.r2.on && isFiniteNum(pricePosition.r2.floor) && pricePosition.r2.floor < close) {
      defenseLevel = { label: 'R2规则下沿（检验未通过）', price: pricePosition.r2.floor, gap: gap(pricePosition.r2.floor, close) };
    } else if (pricePosition && pricePosition.levels && isFiniteNum(pricePosition.levels.l10) && pricePosition.levels.l10 < close) {
      defenseLevel = { label: '10日前低', price: pricePosition.levels.l10, gap: gap(pricePosition.levels.l10, close) };
    } else if (nearestSupport) {
      defenseLevel = { label: nearestSupport.label, price: nearestSupport.price, gap: nearestSupport.gap };
    }

    var reduceZone = null;
    if (pricePosition && pricePosition.r3 && isFiniteNum(pricePosition.r3.level) && pricePosition.r3.level >= close) {
      reduceZone = {
        low: nearestResistance ? Math.min(nearestResistance.price, pricePosition.r3.level) : pricePosition.r3.level,
        high: nearestResistance ? Math.max(nearestResistance.price, pricePosition.r3.level) : pricePosition.r3.level,
        label: '上方历史极值观察带',
      };
    } else if (resistances.length >= 2) {
      reduceZone = { low: resistances[0].price, high: resistances[1].price, label: '上方历史极值观察带' };
    } else if (nearestResistance) {
      reduceZone = { low: nearestResistance.price, high: nearestResistance.price, label: '上方最近结构位' };
    }

    var observeZone = null;
    if (pricePosition && pricePosition.r1 && isFiniteNum(pricePosition.r1.low) && isFiniteNum(pricePosition.r1.band)) {
      observeZone = { low: pricePosition.r1.low, high: pricePosition.r1.band, label: 'R1 规则区间（检验未通过）' };
    } else if (nearestSupport) {
      observeZone = { low: nearestSupport.price, high: nearestSupport.price, label: '下方最近结构位' };
    }

    return {
      close: close,
      resistances: resistances,
      supports: supports,
      nearestResistance: nearestResistance,
      nearestSupport: nearestSupport,
      defenseLevel: defenseLevel,
      reduceZone: reduceZone,
      observeZone: observeZone,
    };
  }

  function computeTopRisk(record, history, dip, pricePosition, holdingSituation, market, replay, asof) {
    var top = record && record.top && typeof record.top === 'object' ? record.top : null;
    var intervals = extractTopIntervals(top);
    var conf = top && top.lppls_confidence ? top.lppls_confidence : {};
    var ind = top && top.indicators ? top.indicators : {};
    var conf6 = toNum(conf['6-12m'] != null ? conf['6-12m'] : (ind['6-12m'] && ind['6-12m'].confidence && ind['6-12m'].confidence.box));
    var conf12 = toNum(conf['12-24m'] != null ? conf['12-24m'] : (ind['12-24m'] && ind['12-24m'].confidence && ind['12-24m'].confidence.box));
    var nQual6 = ind['6-12m'] ? toNum(ind['6-12m'].n_qualified_standard) : null;
    var nQual12 = ind['12-24m'] ? toNum(ind['12-24m'].n_qualified_standard) : null;

    var hasAnyInput = Boolean(top || holdingSituation || (pricePosition && pricePosition.levels) || (dip && dip.state) || market);
    if (!hasAnyInput) {
      return { score: null, available: false, hasCluster: false, hasWindow: false, locked: false, intervals: [], factors: [], evidenceCode: 'none', evidenceLabel: '无证据' };
    }

    var factors = [];
    var total = 0;

    var int6 = intervals.find(function (x) { return x.scale === '6-12m'; }) || null;
    var int12 = intervals.find(function (x) { return x.scale === '12-24m'; }) || null;
    var hasCluster = intervals.some(function (x) { return x.kind === 'cluster'; });
    var hasWindow = intervals.length > 0;

    var lpplsPts = 0;
    var lpplsDetail = '6–12月与 12–24月未形成顶部聚类区间';
    if (int6) {
      var share6 = int6.share != null ? int6.share : 0.5;
      lpplsPts += int6.kind === 'cluster' ? Math.round(22 + share6 * 8) : 22;
      lpplsDetail = '6–12月顶部区间 ' + int6.q20_date + ' – ' + int6.q80_date + (int6.share != null ? '（占 ' + Math.round(int6.share * 100) + '%）' : '');
    }
    if (int12) {
      lpplsPts += 12;
      lpplsDetail += (int6 ? '；' : '') + '12–24月顶部区间 ' + int12.q20_date + ' – ' + int12.q80_date;
    }
    if (!int6 && !int12) {
      var maxConf = Math.max(conf6 || 0, conf12 || 0);
      if (maxConf > 0 || (nQual6 || 0) > 0 || (nQual12 || 0) > 0) {
        lpplsPts = Math.min(18, Math.max(6, Math.round(maxConf * 28)));
        lpplsDetail = '存在零散拟合（6–12月置信度 ' + pct(conf6) + '，12–24月 ' + pct(conf12) + '），尚未形成主簇';
      } else if (top && top.signal_status === 'signal') {
        lpplsPts = 12;
        lpplsDetail = '后端标记存在合格拟合，暂无聚类日期区间';
      } else if (!top || top.signal_status === 'not_computed' || top.signal_status === 'unknown') {
        lpplsDetail = 'LPPLS 顶部拟合未计算或暂无数据';
      }
    }
    factors.push({ id: 'lppls', label: 'LPPLS 多尺度顶部结构', points: lpplsPts, maxPoints: 42, detail: lpplsDetail });
    total += lpplsPts;

    // 连续 as-of 锁定检查（严格截断 <= asof，防未来函数）
    var locked = false;
    if (history && Array.isArray(history.frames) && history.frames.length >= 3 && hasWindow) {
      var eligibleFrames = history.frames
        .filter(function (f) {
          return f && validDate(f.asof) && (!asof || f.asof <= asof);
        })
        .slice()
        .sort(function (a, b) { return a.asof.localeCompare(b.asof); })
        .slice(-3);
      if (eligibleFrames.length >= 3 && eligibleFrames.every(function (f) {
        var c6 = f.clusters && Array.isArray(f.clusters['6-12m']) && f.clusters['6-12m'].length > 0;
        var w6 = f.w && Array.isArray(f.w['6-12m']) && f.w['6-12m'][0];
        return c6 || w6;
      })) {
        locked = true;
        factors.push({ id: 'convergence', label: '连续 as-of 顶部收敛', points: 8, maxPoints: 8, detail: '近 3 帧连续出现顶部区间，信号持续性增强' });
        total += 8;
      }
    }

    var posPts = 0;
    var posDetail = '位置居中或暂无区间位置数据';
    if (holdingSituation) {
      if (holdingSituation.position === 'upper') {
        posPts += 14;
        posDetail = '收盘位于近 120 日区间上沿（' + Math.round(holdingSituation.p * 100) + '% 分位）';
      } else if (holdingSituation.position === 'middle') {
        posPts += 5;
        posDetail = '收盘位于近 120 日区间中部（' + Math.round(holdingSituation.p * 100) + '% 分位）';
      } else {
        posDetail = '收盘位于近 120 日区间下沿（' + Math.round(holdingSituation.p * 100) + '% 分位）';
      }
      if (holdingSituation.centre === 'above') {
        posPts += 8;
        posDetail += '，且在中枢上方运行';
      }
      if (holdingSituation.sell3) {
        posPts += 4;
        posDetail += '，近期出现三卖结构';
      }
    } else if (pricePosition && pricePosition.levels) {
      var L = pricePosition.levels;
      if (isFiniteNum(L.h60) && L.close >= L.h60 * 0.96) {
        posPts += 12;
        posDetail = '收盘贴近 60 日前高结构位';
      } else if (isFiniteNum(L.ma60) && L.close >= L.ma60 * 1.15) {
        posPts += 10;
        posDetail = '收盘偏离 60 日均线超 +15%';
      }
    }
    factors.push({ id: 'position', label: '区间高位与结构拉伸', points: posPts, maxPoints: 26, detail: posDetail });
    total += posPts;

    var extPts = 0;
    var extParts = [];
    if (pricePosition && pricePosition.r3 && pricePosition.r3.fired) {
      extPts += 10;
      extParts.push('R3 本段反弹已达历史中位数位置（规则检验未通过）');
    }
    if (dip && dip.state) {
      var runup = toNum(dip.state.runup), dd = toNum(dip.state.dd), ret60 = toNum(dip.state.ret60);
      if (runup != null && runup >= 0.50 && (dd == null || dd > -0.12)) {
        extPts += 6;
        extParts.push('前期累计涨幅 ' + pct(runup, true) + ' 且回撤浅');
      }
      if (ret60 != null && ret60 >= 0.25) {
        extPts += 4;
        extParts.push('近 60 日上涨 ' + pct(ret60, true));
      }
    }
    if (extPts > 0) {
      factors.push({ id: 'extension', label: '涨幅透支与反弹幅度', points: Math.min(12, extPts), maxPoints: 12, detail: extParts.join('；') });
      total += Math.min(12, extPts);
    }

    if (market && market.hasTop) {
      factors.push({ id: 'market_top', label: '大盘顶部风险共振', points: 12, maxPoints: 12, detail: market.indexName + '等宽基出现顶部风险预警' });
      total += 12;
    }

    var evidenceCode = (top && (top.evidence_override || (top.lppls_confidence && top.lppls_confidence.evidence) || top.evidence))
      || (record && record.evidence)
      || 'none';

    return {
      score: clamp(Math.round(total), 0, 100),
      available: true,
      hasCluster: hasCluster,
      hasWindow: hasWindow,
      locked: locked,
      intervals: intervals,
      conf6: conf6,
      conf12: conf12,
      nQual6: nQual6,
      nQual12: nQual12,
      signalStatus: top && top.signal_status ? top.signal_status : 'not_computed',
      evidenceCode: evidenceCode,
      evidenceLabel: evLabel(evidenceCode),
      factors: factors,
    };
  }

  function computeBottomOpp(dip, pricePosition, holdingSituation, market, topRisk, fallType) {
    var hasAnyInput = Boolean((dip && dip.state) || holdingSituation || (pricePosition && pricePosition.levels) || market);
    if (!hasAnyInput) {
      return { score: null, available: false, checklist: [], passedChecks: 0, volCooling: false, factors: [] };
    }

    var st = dip && dip.state ? dip.state : {};
    var reg = dip && dip.regime ? dip.regime : {};
    var L = pricePosition && pricePosition.levels ? pricePosition.levels : null;
    var dd = fallType.dd;
    var factors = [];
    var total = 0;

    // 1. 回撤深度
    var ddPts = 0;
    if (dd != null) {
      if (dd <= -0.45) ddPts = 30;
      else if (dd <= -0.35) ddPts = 24;
      else if (dd <= -0.25) ddPts = 16;
      else if (dd <= -0.15) ddPts = 8;
    }
    if (dip && dip.in_structure === true) ddPts = Math.min(32, ddPts + 2);
    factors.push({
      id: 'drawdown',
      label: '回撤深度与下跌形态',
      points: ddPts,
      maxPoints: 32,
      detail: (dd != null ? '距阶段高点 ' + pct(dd, true) : '缺少回撤数据') + ' · ' + fallType.label,
    });
    total += ddPts;

    // 2. 止跌检查清单
    var pHi = toNum(reg.p_hi_filtered);
    var rv20Pct = toNum(st.rv20_pct5y);
    var amp = L ? toNum(L.amp) : null;
    var volCooling = null;
    var volDetail = '缺少波动率数据';
    if (pHi != null || rv20Pct != null || amp != null) {
      volCooling = (pHi == null || pHi < 0.50) && (rv20Pct == null || rv20Pct < 0.75) && (amp == null || amp < 0.045);
      volDetail = volCooling
        ? '短期波动未处极端状态（' + (pHi != null ? '高波概率 ' + pct(pHi) : (amp != null ? '日均振幅 ' + pct(amp) : '波动回落')) + '）'
        : '高波动/急跌余震未稳（' + (pHi != null ? '高波概率 ' + pct(pHi) : (amp != null ? '日均振幅 ' + pct(amp) : '波动偏高')) + '）';
    }

    var bounce = toNum(st.bounce_from_low);
    var notNewLow = null;
    var lowDetail = '缺少近期低点数据';
    if (L && isFiniteNum(L.l10) && isFiniteNum(L.close)) {
      notNewLow = L.close > L.l10 * 1.005;
      lowDetail = notNewLow ? '收盘站于 10 日前低 ' + px(L.l10) + ' 上方' : '收盘贴近或跌破 10 日前低 ' + px(L.l10);
    } else if (bounce != null) {
      notNewLow = bounce >= 0.04;
      lowDetail = '距近期低点反弹 ' + pct(bounce, true);
    }

    var reclaimMa = null;
    var maDetail = '缺少均线数据';
    if (L && isFiniteNum(L.ma20) && isFiniteNum(L.close)) {
      reclaimMa = L.close >= L.ma20 || Boolean(pricePosition.r1 && pricePosition.r1.on);
      maDetail = L.close >= L.ma20
        ? '收盘站上 20 日均线 ' + px(L.ma20)
        : (pricePosition.r1 && pricePosition.r1.on ? '触发 R1 历史规则区间（检验未通过）' : '收盘仍在 20 日均线 ' + px(L.ma20) + ' 下方');
    }

    var structOk = null;
    var structDetail = '缺少笔与中枢结构数据';
    if (holdingSituation) {
      structOk = holdingSituation.direction === 1 || holdingSituation.centre === 'inside' || holdingSituation.centre === 'above';
      structDetail = holdingSituation.direction === 1
        ? '最近已确认笔向上，结构出现止跌企稳迹象'
        : (holdingSituation.centre === 'inside' ? '回到中枢内部震荡消化' : '仍处中枢下方弱势延续');
    } else if (toNum(st.ret20) != null) {
      structOk = toNum(st.ret20) > 0;
      structDetail = '近 20 日涨跌 ' + pct(st.ret20, true);
    }

    var checklist = [
      { id: 'vol_cooling', label: '短期波动降温核对', passed: volCooling, detail: volDetail },
      { id: 'not_new_low', label: '近 10 日低点对照', passed: notNewLow, detail: lowDetail },
      { id: 'reclaim_ma20', label: '20 日均线站位核对', passed: reclaimMa, detail: maDetail },
      { id: 'structure_ok', label: '笔与中枢结构状态', passed: structOk, detail: structDetail },
    ];
    var passedChecks = checklist.filter(function (c) { return c.passed === true; }).length;

    var checkPts = (volCooling === true ? 8 : 0) + (notNewLow === true ? 7 : 0) + (reclaimMa === true ? 7 : 0) + (structOk === true ? 6 : 0);
    if (fallType.code === 'panic_crash' && volCooling !== true) {
      checkPts = Math.min(checkPts, 6);
    }
    if (fallType.code === 'not_deep') {
      checkPts = Math.round(checkPts * 0.35);
    }
    factors.push({
      id: 'stop_falling',
      label: '止跌特征核对（' + passedChecks + '/4 项满足）',
      points: checkPts,
      maxPoints: 28,
      detail: fallType.code === 'panic_crash' && volCooling !== true
        ? '恐慌急跌尚未降温，限制深跌观测分'
        : '满足 ' + passedChecks + ' 项客观止跌特征',
    });
    total += checkPts;

    // 3. 区间位置与筹码空间
    var locPts = 0;
    var locDetail = '未处于低位区间';
    if (holdingSituation) {
      if (holdingSituation.position === 'lower') {
        locPts += 14;
        locDetail = '处于近 120 日区间下沿（' + Math.round(holdingSituation.p * 100) + '% 分位）';
      } else if (holdingSituation.position === 'middle') {
        locPts += 5;
        locDetail = '处于近 120 日区间中部（' + Math.round(holdingSituation.p * 100) + '% 分位）';
      } else {
        locDetail = '处于近 120 日区间上沿，不具备低位赔率优势';
      }
    }
    var wellBelow = toNum(st.well_dist_below);
    if (dd != null && dd <= -0.25 && (wellBelow == null || wellBelow <= 0.06)) {
      locPts += 4;
      locDetail += '；下方套牢密集成交区较近或已出清';
    }
    factors.push({ id: 'location', label: '区间位置与下方空间', points: locPts, maxPoints: 18, detail: locDetail });
    total += locPts;

    // 4. 大盘底部共振
    var mktPts = 0;
    var mktDetail = '未接入大盘底部环境数据';
    if (market) {
      if (market.hasTop) {
        mktDetail = market.indexName + '处于顶部风险期，限制深跌共振特征';
      } else if ((market.bottomScore != null && market.bottomScore >= 60) || market.bottomProbeCount > 0) {
        mktPts = 22;
        mktDetail = market.indexName + '底分达标（' + (market.bottomScore != null ? Math.round(market.bottomScore) : '≥60') + '），大盘底部环境共振';
      } else if (market.bottomScore != null && market.bottomScore >= 40) {
        mktPts = 10;
        mktDetail = market.indexName + '底分 ' + Math.round(market.bottomScore) + '，接近底部观察区';
      } else {
        mktDetail = market.indexName + '当前底分未达标（' + (market.bottomScore != null ? Math.round(market.bottomScore) : '0') + '），以个股自身结构为主';
      }
    }
    factors.push({ id: 'market_bottom', label: '大盘底部环境特征', points: mktPts, maxPoints: 22, detail: mktDetail });
    total += mktPts;

    if (topRisk.available && topRisk.score >= 60) {
      total = Math.min(total, 25);
      factors.push({ id: 'top_cap', label: '顶部结构分压制', points: 0, maxPoints: 0, detail: '当前顶部结构观测分 ≥60，深跌止跌观测分上限锁定为 25' });
    }

    return {
      score: clamp(Math.round(total), 0, 100),
      available: true,
      checklist: checklist,
      passedChecks: passedChecks,
      volCooling: volCooling === true,
      factors: factors,
    };
  }

  function computeSwingStrength(pricePosition, holdingSituation, dip) {
    var L = pricePosition && pricePosition.levels ? pricePosition.levels : null;
    var ret20 = dip && dip.state ? toNum(dip.state.ret20) : null;
    if (!L && !holdingSituation && ret20 == null) {
      return { score: null, available: false, factors: [] };
    }

    var score = 50;
    var factors = [];

    if (L && isFiniteNum(L.close)) {
      var maDelta = 0;
      var maNotes = [];
      if (isFiniteNum(L.ma20)) {
        maDelta += L.close >= L.ma20 ? 10 : -10;
        maNotes.push(L.close >= L.ma20 ? '站上 20 日线' : '位于 20 日线下方');
      }
      if (isFiniteNum(L.ma60)) {
        maDelta += L.close >= L.ma60 ? 8 : -8;
        maNotes.push(L.close >= L.ma60 ? '站上 60 日线' : '位于 60 日线下方');
      }
      if (isFiniteNum(L.ma20) && isFiniteNum(L.ma60)) {
        maDelta += L.ma20 >= L.ma60 ? 6 : -6;
        maNotes.push(L.ma20 >= L.ma60 ? '均线多头排列' : '均线空头排列');
      }
      if (isFiniteNum(L.ma120)) {
        maDelta += L.close >= L.ma120 ? 4 : -4;
      }
      score += maDelta;
      factors.push({ id: 'ma_trend', label: '均线站位与排列', points: maDelta, maxPoints: 28, detail: maNotes.join('，') || '均线数据不足' });
    }

    if (holdingSituation) {
      var chDelta = 0;
      var chNotes = [];
      if (holdingSituation.centre === 'above') { chDelta += 12; chNotes.push('收盘在中枢上方'); }
      else if (holdingSituation.centre === 'below') { chDelta -= 12; chNotes.push('收盘在中枢下方'); }
      else if (holdingSituation.centre === 'inside') { chNotes.push('收盘在中枢内部震荡'); }
      if (holdingSituation.direction === 1) { chDelta += 6; chNotes.push('最近确认笔向上'); }
      else if (holdingSituation.direction === -1) { chDelta -= 6; chNotes.push('最近确认笔向下'); }
      if (holdingSituation.buy3) { chDelta += 6; chNotes.push('近期确认三买结构'); }
      if (holdingSituation.sell3) { chDelta -= 8; chNotes.push('近期确认三卖结构'); }
      if (holdingSituation.h4) { chDelta -= 8; chNotes.push('当日收盘跌破中枢下沿 ZD'); }
      score += chDelta;
      factors.push({ id: 'chan_structure', label: '缠论中枢与笔结构', points: chDelta, maxPoints: 24, detail: chNotes.join('，') || '尚未形成中枢' });
    }

    if (pricePosition) {
      var trigDelta = 0;
      var trigNotes = [];
      if (pricePosition.r2 && pricePosition.r2.on) { trigDelta += 6; trigNotes.push('触发 R2 突破 60 日前高条件（检验未通过）'); }
      if (pricePosition.r1 && pricePosition.r1.on) { trigDelta += 4; trigNotes.push('触发 R1 回踩条件（检验未通过）'); }
      if (pricePosition.r3 && pricePosition.r3.fired) { trigDelta -= 4; trigNotes.push('达到 R3 历史中位反弹幅度（检验未通过）'); }
      if (trigNotes.length) {
        score += trigDelta;
        factors.push({ id: 'price_rules', label: '历史登记规则触发状态（检验未通过）', points: trigDelta, maxPoints: 10, detail: trigNotes.join('；') });
      }
    } else if (ret20 != null) {
      var momDelta = ret20 >= 0.08 ? 10 : ret20 <= -0.08 ? -10 : Math.round(ret20 * 100);
      score += momDelta;
      factors.push({ id: 'ret20', label: '近 20 日短线动量', points: momDelta, maxPoints: 10, detail: '近 20 日涨跌 ' + pct(ret20, true) });
    }

    return {
      score: clamp(Math.round(score), 0, 100),
      available: true,
      factors: factors,
    };
  }

  function computeResonance(topRisk, bottomOpp, swingStrength, fallType, pricePosition, holdingSituation, market, levels) {
    var L = pricePosition && pricePosition.levels ? pricePosition.levels : null;
    var close = levels.close;

    // 1. 高位区间共振（必须有 LPPLS 顶部区间 + 至少一项高位/结构/大盘特征）
    var topConfirmers = [];
    if (holdingSituation && holdingSituation.position === 'upper') topConfirmers.push('处于 120 日区间上沿');
    if (holdingSituation && holdingSituation.centre === 'above') topConfirmers.push('位于中枢上方');
    if (pricePosition && pricePosition.r3 && pricePosition.r3.fired) topConfirmers.push('反弹幅度达 R3 历史中位数（规则检验未通过）');
    if (market && market.hasTop) topConfirmers.push('大盘同步出现顶部风险区间');
    if (topRisk.locked) topConfirmers.push('连续 as-of 顶部区间锁定');

    if (topRisk.available && (topRisk.hasCluster || topRisk.hasWindow) && (topConfirmers.length >= 1 || topRisk.score >= 70)) {
      return {
        code: 'top_alert',
        label: '高位区间共振',
        tone: 'red',
        headline: '高位区间多因子共振：LPPLS 顶部时间区间与高位技术结构重叠',
        detail: 'LPPLS 顶部区间与结构位置同时出现（' + (topConfirmers.join('、') || '顶部结构观测分 ≥70') + '），属于未校准的启发式结构观测，可结合下方最近结构位客观观察。',
        metConditions: ['LPPLS 顶部区间激活'].concat(topConfirmers),
        missingConditions: [],
      };
    }

    // 2. 结构下破观测（中枢/均线位于下方 + 至少两项弱势结构特征）
    var brokenStructure = Boolean(
      (holdingSituation && holdingSituation.h4)
      || (holdingSituation && holdingSituation.centre === 'below' && L && isFiniteNum(L.ma20) && isFiniteNum(L.ma60) && close != null && close < L.ma20 && close < L.ma60)
      || (L && isFiniteNum(L.ma20) && isFiniteNum(L.ma60) && isFiniteNum(L.l20) && close != null && close < L.ma20 && close < L.ma60 && close <= L.l20 * 1.005)
    );
    var breakConfirmers = [];
    if (holdingSituation && holdingSituation.h4) breakConfirmers.push('收盘跌破中枢下沿 ZD');
    if (holdingSituation && holdingSituation.sell3) breakConfirmers.push('近期确认三卖弱势结构');
    if (L && isFiniteNum(L.l10) && close != null && close <= L.l10 * 1.005) breakConfirmers.push('收盘低于或贴近 10 日前低');
    if (swingStrength.available && swingStrength.score <= 30) breakConfirmers.push('短线结构强弱分偏低（' + swingStrength.score + '）');
    if (fallType.code === 'panic_crash' && !bottomOpp.volCooling) breakConfirmers.push('恐慌急跌波动尚未降温');

    if (brokenStructure && breakConfirmers.length >= 2) {
      return {
        code: 'defense_break',
        label: '结构下破观测',
        tone: 'amber',
        headline: '多项弱势结构特征重叠：收盘位于中枢与短期均线结构下方',
        detail: '多项弱势技术特征同时出现（' + breakConfirmers.join('、') + '），属于未校准的启发式结构观测，可继续观察收盘能否重回上方最近结构位。',
        metConditions: breakConfirmers,
        missingConditions: ['收盘尚未回到 20 日均线与中枢结构上方'],
      };
    }

    // 3. 深跌企稳观测（无顶部区间 + 深跌 + 止跌特征满足 ≥2 含波动降温 + 低位或大盘底部特征）
    var deepOk = fallType.code === 'slow_bleed' || (fallType.code === 'panic_crash' && bottomOpp.volCooling);
    var marketBottomOk = Boolean(market && !market.hasTop && ((market.bottomScore != null && market.bottomScore >= 60) || market.bottomProbeCount > 0));
    var stockLowOk = Boolean(holdingSituation && holdingSituation.position === 'lower');
    var noTopBlock = !topRisk.available || topRisk.score < 45;
    if (bottomOpp.available && noTopBlock && !(market && market.hasTop) && deepOk && bottomOpp.volCooling
      && bottomOpp.passedChecks >= 2 && bottomOpp.score >= 65 && (marketBottomOk || (stockLowOk && bottomOpp.score >= 70))) {
      var botMet = ['深跌形态：' + fallType.label, '止跌特征满足 ' + bottomOpp.passedChecks + '/4 项（波动已降温）'];
      if (marketBottomOk) botMet.push('大盘底部环境特征共振');
      if (stockLowOk) botMet.push('股价位于近 120 日区间下沿');
      return {
        code: 'bottom_watch',
        label: '深跌企稳观测',
        tone: 'green',
        headline: '深跌后多项波动降温与止跌特征同时出现',
        detail: '满足深跌幅度、波动降温与结构特征核对（' + botMet.join('、') + '），属于未校准的启发式结构观测，不构成投资或买卖建议。',
        metConditions: botMet,
        missingConditions: [],
      };
    }

    // 4. 短线突破观测（无高位顶部区间 + 短线强弱分 ≥72 + 至少两项强趋势结构）
    var breakoutMet = [];
    if (pricePosition && pricePosition.r2 && pricePosition.r2.on) breakoutMet.push('满足 R2 突破 60 日前高条件（检验未通过）');
    if (holdingSituation && holdingSituation.buy3) breakoutMet.push('近期确认缠论三买结构');
    if (holdingSituation && holdingSituation.centre === 'above') breakoutMet.push('收盘位于最近中枢上方');
    if (L && isFiniteNum(L.ma20) && isFiniteNum(L.ma60) && close != null && close > L.ma20 && close > L.ma60 && L.ma20 >= L.ma60) {
      breakoutMet.push('收盘位于 20/60 日均线上方且均线多头排列');
    }
    if (swingStrength.available && swingStrength.score >= 72 && (!topRisk.available || topRisk.score < 50)
      && !(market && market.hasTop) && breakoutMet.length >= 2) {
      return {
        code: 'swing_breakout',
        label: '短线突破观测',
        tone: 'blue',
        headline: '短线多项趋势结构同时偏强：收盘位于中枢与主要均线上方',
        detail: '均线与中枢结构同步走强（' + breakoutMet.join('、') + '），且未出现 LPPLS 顶部区间；属于未校准的启发式结构观测。',
        metConditions: breakoutMet,
        missingConditions: [],
      };
    }

    // 5. 默认：中性观测
    var met = [];
    var missing = [];
    if (topRisk.hasWindow) {
      met.push('LPPLS 出现顶部区间');
      missing.push('尚缺区间高位/结构拉伸或大盘顶部特征');
    }
    if (fallType.code === 'panic_crash' && !bottomOpp.volCooling) {
      missing.push('恐慌急跌波动尚未降温，暂未满足深跌企稳特征');
    } else if (fallType.code === 'slow_bleed' && bottomOpp.passedChecks < 2) {
      missing.push('阴跌结构尚缺止跌特征确认（当前满足 ' + bottomOpp.passedChecks + '/4 项）');
    }
    if (swingStrength.available && swingStrength.score >= 55 && swingStrength.score < 72) {
      met.push('短线结构强弱分偏高（' + swingStrength.score + ' 分）');
      missing.push('未达多因子突破条件共振门槛');
    }
    if (!missing.length) {
      missing.push('中线结构与短线结构未形成同向条件共振');
    }
    return {
      code: 'neutral_wait',
      label: '中性观测',
      tone: 'gray',
      headline: '观望 / 持有跟踪：当前未触发多因子条件共振',
      detail: '客观结构位置与模型状态已汇总，当前未触发多因子条件共振灯；页面不提供仓位与操作建议。',
      metConditions: met,
      missingConditions: missing,
    };
  }

  function buildTopCard(topRisk, levels, replay) {
    var def = levels.defenseLevel;
    var failSuffix = isFailedEv(topRisk.evidenceCode) ? '（检验未通过）' : '';
    var status = topRisk.hasCluster
      ? '有顶部聚类区间' + failSuffix
      : topRisk.hasWindow
        ? '有顶部时间区间' + failSuffix
        : topRisk.signalStatus === 'no_qualified_fit'
          ? '已计算 · 无合格顶部区间'
          : topRisk.signalStatus === 'signal'
            ? '有合格拟合 · 未成簇' + failSuffix
            : '未计算 / 暂无数据';
    var tone = topRisk.hasCluster || topRisk.hasWindow ? 'red' : (topRisk.score != null && topRisk.score >= 50 ? 'amber' : 'gray');
    var backtestNote = replay
      ? '历史回放模式：仅展示截止日当时拟合与结构，不引入事后统计。'
      : ('证据等级：' + topRisk.evidenceLabel + failSuffix + '（6–12月/12–24月窗口支持率仅描述拟合占比，非已校准未来概率）。');
    var summary = topRisk.intervals.length
      ? topRisk.intervals.map(function (iv) {
        return (iv.scale === '6-12m' ? '6–12月' : '12–24月') + ' ' + iv.q20_date + ' – ' + iv.q80_date + (iv.share != null ? '（占比 ' + Math.round(iv.share * 100) + '%）' : '') + failSuffix;
      }).join('；')
      : (topRisk.signalStatus === 'not_computed' ? '当前标的暂未生成 LPPLS 顶部拟合区间。' : '当前未形成有效顶部聚类区间（不代表无下跌风险）。');

    return {
      id: 'top',
      title: 'LPPLS 顶部区间与风险结构',
      score: topRisk.score,
      status: status,
      tone: tone,
      summary: summary,
      intervals: topRisk.intervals,
      qualifiedShare: {
        '6-12m': topRisk.conf6,
        '12-24m': topRisk.conf12,
        nQual6: topRisk.nQual6,
        nQual12: topRisk.nQual12,
      },
      trailingDefense: def ? { label: def.label, price: def.price, gap: def.gap } : null,
      evidence: { code: topRisk.evidenceCode, label: topRisk.evidenceLabel, failed: isFailedEv(topRisk.evidenceCode) },
      backtestNote: backtestNote,
    };
  }

  function buildBottomCard(bottomOpp, fallType, dip, replay) {
    var st = dip && dip.state ? dip.state : {};
    var full = !replay && dip && dip.similar && dip.similar.full ? dip.similar.full : null;
    var fh60Hist = !replay && dip && dip.first_hit && dip.first_hit.fh60 && dip.first_hit.fh60.hist ? dip.first_hit.fh60.hist : null;
    var fh60Rw = !replay && dip && dip.first_hit && dip.first_hit.fh60 && dip.first_hit.fh60.rw ? dip.first_hit.fh60.rw : null;

    var similarStats = null;
    if (!replay && (full || fh60Hist)) {
      var q = full && full.q ? full.q : {};
      similarStats = {
        n: full ? toNum(full.n) : (fh60Hist ? toNum(fh60Hist.n) : null),
        r120Median: q.r120 ? toNum(q.r120[2]) : null,
        mdd120Median: q.mdd120 ? toNum(q.mdd120[2]) : null,
        pUp120Ge30: full ? toNum(full.p_up120_ge30) : null,
        fh60Up: fh60Hist ? toNum(fh60Hist.U) : null,
        fh60Down: fh60Hist ? toNum(fh60Hist.L) : null,
        fh60RwUp: fh60Rw ? toNum(fh60Rw.U) : null,
        fh60RwDown: fh60Rw ? toNum(fh60Rw.L) : null,
        oosLabel: dip && dip.oos && dip.oos.label ? dip.oos.label : '历史同类分位对照',
      };
    }

    var tone = fallType.code === 'panic_crash' ? 'amber'
      : (bottomOpp.score != null && bottomOpp.score >= 65 ? 'green' : 'gray');

    return {
      id: 'bottom',
      title: '深跌形态与止跌特征核对',
      score: bottomOpp.score,
      tone: tone,
      fallType: fallType,
      drawdown: fallType.dd,
      tdSincePeak: toNum(st.td_since_peak),
      bounceFromLow: toNum(st.bounce_from_low),
      inStructure: Boolean(dip && dip.in_structure === true),
      checklist: bottomOpp.checklist,
      passedChecks: bottomOpp.passedChecks,
      similarStats: similarStats,
      replaySuppressed: Boolean(replay),
    };
  }

  function buildSwingCard(swingStrength, levels, holdingSituation, pricePosition, replay) {
    var nr = levels.nearestResistance;
    var nextR = levels.resistances[1] || null;
    var def = levels.defenseLevel;

    var centreMap = { none: '尚未形成中枢', below: '位于中枢下方', inside: '位于中枢内部', above: '位于中枢上方' };
    var posMap = { lower: '区间下沿', middle: '区间中部', upper: '区间上沿' };
    var structureParts = [];
    if (holdingSituation) {
      structureParts.push('近 120 日' + (posMap[holdingSituation.position] || '—'));
      if (isFiniteNum(holdingSituation.zd) && isFiniteNum(holdingSituation.zg)) {
        structureParts.push('最近中枢 ' + px(holdingSituation.zd) + '–' + px(holdingSituation.zg) + '（' + (centreMap[holdingSituation.centre] || '') + '）');
      } else {
        structureParts.push(centreMap[holdingSituation.centre] || '尚未形成中枢');
      }
      structureParts.push('最近确认笔' + (holdingSituation.direction === 1 ? '向上' : '向下'));
    } else if (pricePosition && pricePosition.levels) {
      var L = pricePosition.levels;
      structureParts.push('收盘 ' + px(L.close) + '，20日线 ' + px(L.ma20) + '，60日线 ' + px(L.ma60));
    }
    var structureSummary = structureParts.length ? structureParts.join('；') + '。' : '日线样本不足，暂未计算短线笔中枢与均线结构。';

    var upScript = nr
      ? ('若后续收盘高于上方最近结构位 ' + nr.label + ' ' + px(nr.price) + '（' + pct(nr.gap, true) + '），收盘将上移至该结构位上方' + (nextR ? '，更上方结构位为 ' + nextR.label + ' ' + px(nextR.price) + '（' + pct(nextR.gap, true) + '）' : '') + '（未经回测检验，仅供客观结构观察）。')
      : '当前收盘高于近端前高与均线，上方暂无近端历史结构位。';

    var downScript = def
      ? ('若后续收盘低于下方最近结构位 ' + def.label + ' ' + px(def.price) + '（' + pct(def.gap, true) + '），收盘将下移至该结构位下方（未经回测检验，仅供客观结构观察）。')
      : '当前收盘低于近端前低与均线，下方暂无近端历史结构位。';

    var cellStats = null;
    if (!replay && holdingSituation && holdingSituation.stats && holdingSituation.stats.n) {
      var s = holdingSituation.stats;
      cellStats = {
        cell: holdingSituation.cell || '',
        n: s.n,
        median20d: toNum(s.median),
        q25: toNum(s.q25),
        q75: toNum(s.q75),
        downShare: toNum(s.down_share),
        dd15Share: toNum(s.dd15_share),
        relMedian: toNum(s.rel_median),
      };
    }

    var tone = swingStrength.score == null ? 'gray' : (swingStrength.score >= 65 ? 'blue' : swingStrength.score <= 35 ? 'amber' : 'gray');

    return {
      id: 'swing',
      title: '短线结构与客观条件对照',
      score: swingStrength.score,
      tone: tone,
      structureSummary: structureSummary,
      upScript: upScript,
      downScript: downScript,
      cellStats: cellStats,
      replaySuppressed: Boolean(replay),
    };
  }

  function buildActionCard(stance, costPrice, levels, resonance, topRisk, bottomOpp, fallType, pricePosition) {
    var stanceObj = STANCES.find(function (s) { return s.id === stance; }) || STANCES[0];
    var close = levels.close;
    var nr = levels.nearestResistance;
    var def = levels.defenseLevel;
    var obs = levels.observeZone;
    var red = levels.reduceZone;

    var costAnalysis = null;
    if (costPrice != null && close != null) {
      costAnalysis = {
        costPrice: costPrice,
        close: close,
        pnlPct: close / costPrice - 1,
        isProfit: close >= costPrice,
        toBreakevenPct: costPrice / close - 1,
        defensePrice: def ? def.price : null,
        pnlAtDefensePct: def ? def.price / costPrice - 1 : null,
        resistancePrice: nr ? nr.price : null,
        pnlAtResistancePct: nr ? nr.price / costPrice - 1 : null,
      };
    }

    var headline = '';
    var bullets = [];
    var costSummary = '';
    var defStr = def ? (def.label + ' ' + px(def.price) + '（' + pct(def.gap, true) + '）') : '近期前低与均线结构位';
    var resStr = nr ? (nr.label + ' ' + px(nr.price) + '（' + pct(nr.gap, true) + '）') : '上方前高与均线结构位';

    if (stance === 'flat') {
      if (resonance.code === 'top_alert') {
        headline = '空仓观察：当前处于高位区间共振观测状态';
        bullets.push('顶部结构观测分 ' + topRisk.score + '（启发式未校准），LPPLS 顶部时间区间与高位技术结构重叠。');
        bullets.push('客观结构对照：上方最近结构位 ' + resStr + '，下方最近结构位 ' + defStr + '（未经回测检验，仅供客观结构观察）。');
      } else if (resonance.code === 'bottom_watch') {
        headline = '空仓观察：当前出现深跌形态与多项止跌特征重叠';
        bullets.push('下跌形态归类为「' + fallType.label + '」，客观止跌特征满足 ' + bottomOpp.passedChecks + '/4 项。');
        bullets.push('客观结构对照：下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '（未经回测检验，仅供客观结构观察）。');
      } else if (resonance.code === 'swing_breakout') {
        headline = '空仓观察：当前短线均线与中枢结构同步偏强';
        bullets.push('短线趋势与中枢结构同时走强，且未出现 LPPLS 顶部区间。');
        bullets.push('客观结构对照：下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '（未经回测检验，仅供客观结构观察）。');
      } else if (resonance.code === 'defense_break') {
        headline = '空仓观察：当前多项弱势结构特征重叠';
        bullets.push('收盘位于关键中枢或短期均线结构下方，可继续观察后续收盘相对 ' + resStr + ' 的位置变化。');
      } else {
        headline = '空仓观察：当前未触发多因子条件共振';
        if (obs) {
          bullets.push('下方结构带对照：' + obs.label + '（' + px(obs.low) + (obs.high !== obs.low ? '–' + px(obs.high) : '') + '）；上方最近结构位 ' + resStr + '。');
        } else {
          bullets.push('客观结构对照：上方最近结构位 ' + resStr + '，下方最近结构位 ' + defStr + '。');
        }
      }
      if (pricePosition && pricePosition.r1 && pricePosition.r1.on) {
        bullets.push('当日满足 R1 历史登记规则条件（规则下沿 ' + px(pricePosition.r1.low) + '；该规则全市场检验未通过，仅供客观结构观察）。');
      }
      bullets.push('说明：以上价位与结构特征未经回测有效验证，页面不提供仓位与操作建议。');
    } else if (stance === 'profit') {
      if (costAnalysis) {
        costSummary = '本地成本算术对照：输入成本 ' + px(costAnalysis.costPrice) + '，按收盘 ' + px(close) + ' 计当前' + (costAnalysis.pnlPct >= 0 ? '浮盈 ' : '浮亏 ') + pct(costAnalysis.pnlPct, true) + (costAnalysis.pnlAtDefensePct != null ? '；若价格到达下方最近结构位 ' + px(costAnalysis.defensePrice) + '，相对输入成本为 ' + pct(costAnalysis.pnlAtDefensePct, true) : '') + (costAnalysis.pnlAtResistancePct != null ? '；若价格到达上方最近结构位 ' + px(costAnalysis.resistancePrice) + '，相对输入成本为 ' + pct(costAnalysis.pnlAtResistancePct, true) : '') + '。仅作本地算术参考，不构成操作建议。';
      }
      if (resonance.code === 'top_alert') {
        headline = '盈利持有观察：当前出现高位区间多因子共振';
        bullets.push('模型与结构要点：LPPLS 顶部时间区间激活，上方历史极值观察带 ' + (red ? px(red.low) + (red.high !== red.low ? '–' + px(red.high) : '') : resStr) + '，下方最近结构位 ' + defStr + '。');
      } else if (resonance.code === 'defense_break') {
        headline = '盈利持有观察：当前出现多项弱势结构下破特征';
        bullets.push('结构要点：收盘已位于关键中枢或均线下方，上方最近结构位 ' + resStr + '，下方最近结构位 ' + defStr + '。');
      } else {
        headline = '盈利持有观察：按客观结构位持续跟踪模型与区间变化';
        bullets.push('结构要点：下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '。');
      }
      bullets.push('说明：以上结构位与启发式观测分未经回测检验，页面不提供仓位与操作建议。');
    } else {
      // stance === 'loss' (亏损持有观察)
      if (costAnalysis) {
        costSummary = '本地成本算术对照：输入成本 ' + px(costAnalysis.costPrice) + '，当前' + (costAnalysis.pnlPct < 0 ? '浮亏 ' : '浮盈 ') + pct(costAnalysis.pnlPct, true) + (costAnalysis.toBreakevenPct > 0 ? '（回到输入成本线对应涨幅 ' + pct(costAnalysis.toBreakevenPct, true) + '）' : '') + (costAnalysis.pnlAtDefensePct != null ? '；若价格到达下方最近结构位 ' + px(costAnalysis.defensePrice) + '，相对输入成本为 ' + pct(costAnalysis.pnlAtDefensePct, true) : '') + '。仅作本地算术参考，不构成操作建议。';
      }
      if (resonance.code === 'top_alert') {
        headline = '亏损持有观察：当前高位区间共振灯亮起，留意区间与结构变化';
        bullets.push('客观结构对照：上方最近结构位 ' + resStr + '，下方最近结构位 ' + defStr + '。');
      } else if (fallType.code === 'panic_crash' && !bottomOpp.volCooling) {
        headline = '亏损持有观察：当前属于「恐慌急跌型」高波动阶段';
        bullets.push('波动核对显示短期波动尚未降温，下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '。');
      } else if (fallType.code === 'slow_bleed') {
        headline = '亏损持有观察：当前属于「阴跌型」缓跌消耗阶段';
        bullets.push('客观止跌特征当前满足 ' + bottomOpp.passedChecks + '/4 项，下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '。');
      } else if (resonance.code === 'bottom_watch') {
        headline = '亏损持有观察：当前出现深跌形态与多项止跌特征重叠';
        bullets.push('止跌特征满足 ' + bottomOpp.passedChecks + '/4 项，下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '。');
      } else {
        headline = '亏损持有观察：按客观结构位跟踪价格相对区间与中枢的位置变化';
        bullets.push('客观结构对照：下方最近结构位 ' + defStr + '，上方最近结构位 ' + resStr + '。');
      }
      bullets.push('说明：以上结构位与启发式观测分未经回测检验，页面不提供仓位与操作建议。');
    }

    return {
      id: 'action',
      title: '分视角结构观察',
      stance: stance,
      stanceLabel: stanceObj.label,
      tone: resonance.tone,
      headline: headline,
      bullets: bullets,
      costSummary: costSummary,
      costAnalysis: costAnalysis,
    };
  }

  function evaluate(inputs) {
    var cfg = inputs && typeof inputs === 'object' ? inputs : {};
    var replay = Boolean(cfg.replay);
    var record = cfg.record && typeof cfg.record === 'object' ? cfg.record : null;
    var history = cfg.history && typeof cfg.history === 'object' ? cfg.history : null;
    var pricePosition = cfg.pricePosition && typeof cfg.pricePosition === 'object' ? cfg.pricePosition : null;
    var holdingSituation = cfg.holdingSituation && typeof cfg.holdingSituation === 'object' ? cfg.holdingSituation : null;
    var asof = resolveAsof(record, pricePosition, holdingSituation, replay ? null : cfg.dip);
    var rawDip = cfg.dip && typeof cfg.dip === 'object'
      ? cfg.dip
      : (!replay && record && record.dip && typeof record.dip === 'object' ? record.dip : null);
    var dip = rawDip && !(replay && rawDip.state && validDate(rawDip.state.asof) && validDate(asof) && rawDip.state.asof > asof)
      ? rawDip
      : null;
    var market = normalizeMarketContext(cfg.marketContext, replay, asof);
    var stance = normalizeStance(cfg.stance);
    var costPrice = parseCost(cfg.costPrice);
    var close = resolveClose(pricePosition, holdingSituation, dip, record, replay, asof);

    var fallType = classifyFallType(dip, pricePosition, holdingSituation);
    var levels = extractLevels(pricePosition, holdingSituation, close);
    var topRisk = computeTopRisk(record, history, dip, pricePosition, holdingSituation, market, replay, asof);
    var bottomOpp = computeBottomOpp(dip, pricePosition, holdingSituation, market, topRisk, fallType);
    var swingStrength = computeSwingStrength(pricePosition, holdingSituation, dip);
    var resonance = computeResonance(topRisk, bottomOpp, swingStrength, fallType, pricePosition, holdingSituation, market, levels);

    var cards = {
      top: buildTopCard(topRisk, levels, replay),
      bottom: buildBottomCard(bottomOpp, fallType, dip, replay),
      swing: buildSwingCard(swingStrength, levels, holdingSituation, pricePosition, replay),
      action: buildActionCard(stance, costPrice, levels, resonance, topRisk, bottomOpp, fallType, pricePosition),
    };

    return {
      meta: {
        symbol: record && record.symbol ? String(record.symbol) : '',
        name: record && record.name ? String(record.name) : '',
        asof: asof,
        close: close,
        replay: replay,
        stance: stance,
        costPrice: costPrice,
        marketContext: market,
      },
      scores: {
        topRiskScore: topRisk.score,
        bottomOppScore: bottomOpp.score,
        swingStrengthScore: swingStrength.score,
        breakdown: {
          top: topRisk.factors,
          bottom: bottomOpp.factors,
          swing: swingStrength.factors,
        },
      },
      fallType: fallType,
      resonance: resonance,
      levels: levels,
      cards: cards,
      disclaimer: '以上为启发式多因子结构观测，未经回测检验，页面不提供仓位与操作建议，不构成投资或买卖建议。',
    };
  }

  function badgeHtml(code, label, detail, n) {
    var EB = root && root.CPEvidenceBadge;
    if (EB && typeof EB.html === 'function') {
      return EB.html(code || 'none', { label: label || evLabel(code), detail: detail || '', n: n });
    }
    return '<span class="swb-tag" data-tone="gray">' + esc(label || evLabel(code)) + '</span>';
  }

  function renderScoreBlock(metric, name, score, factors) {
    var shown = score == null ? '未计算' : String(score);
    var width = score == null ? 0 : clamp(score, 0, 100);
    var list = Array.isArray(factors) && factors.length
      ? '<ul class="swb-factors">' + factors.map(function (f) {
        var pts = isFiniteNum(f.points) ? (f.points > 0 ? '+' + f.points : String(f.points)) : '0';
        return '<li>' + esc(f.label) + '（' + esc(pts) + '）：' + esc(f.detail) + '</li>';
      }).join('') + '</ul>'
      : '<p class="swb-meta">暂无可拆解因子</p>';
    return '<div class="swb-score" data-metric="' + esc(metric) + '">' +
      '<div class="swb-score-top"><span class="swb-score-name">' + esc(name) + '</span>' +
      '<span class="swb-score-val">' + esc(shown) + (score == null ? '' : '<small>/100</small>') + '</span></div>' +
      '<div class="swb-bar"><span style="width:' + width + '%"></span></div>' +
      list +
      '</div>';
  }

  function renderHtml(model, opts) {
    if (!model || typeof model !== 'object') {
      return '<section class="swb"><p class="swb-foot">暂无可渲染的工作台数据。</p></section>';
    }
    var o = opts || {};
    var meta = model.meta || {};
    var scores = model.scores || {};
    var breakdown = scores.breakdown || {};
    var res = model.resonance || {};
    var lv = model.levels || {};
    var cards = model.cards || {};
    var topCard = cards.top || {};
    var botCard = cards.bottom || {};
    var swingCard = cards.swing || {};
    var actCard = cards.action || {};

    var titleName = [meta.name, meta.symbol].filter(Boolean).join(' · ') || '个股结构观测台';
    var metaLine = (meta.asof ? '截至 ' + meta.asof : '截止日未提供') +
      (meta.close != null ? ' · 收盘 ' + px(meta.close) : '') +
      (meta.marketContext ? ' · 大盘参照：' + meta.marketContext.indexName : '');

    var replayBanner = meta.replay
      ? '<p class="swb-replay" role="status">历史回放模式（截至 ' + esc(meta.asof || '—') + '）：仅使用截止日当时可见数据，所有事后历史回测统计与样本外结论均已隐藏。</p>'
      : '';

    var levelsHtml = '<div class="swb-levels">' +
      '<div class="swb-lvl"><small>上方最近结构位（前高 / 均线 / ZG）</small><b>' + (lv.nearestResistance ? esc(px(lv.nearestResistance.price)) + '（' + esc(pct(lv.nearestResistance.gap, true)) + '）' : '暂无') + '</b><span>' + (lv.nearestResistance ? esc(lv.nearestResistance.label) : '前高与均线均在收盘下方') + '</span></div>' +
      '<div class="swb-lvl"><small>下方最近结构位（前低 / 均线 / ZD）</small><b>' + (lv.defenseLevel ? esc(px(lv.defenseLevel.price)) + '（' + esc(pct(lv.defenseLevel.gap, true)) + '）' : '暂无') + '</b><span>' + (lv.defenseLevel ? esc(lv.defenseLevel.label) : '前低与均线均在收盘上方') + '</span></div>' +
      '<div class="swb-lvl"><small>上方历史极值观察带</small><b>' + (lv.reduceZone ? esc(px(lv.reduceZone.low)) + (lv.reduceZone.high !== lv.reduceZone.low ? ' – ' + esc(px(lv.reduceZone.high)) : '') : '暂无') + '</b><span>' + (lv.observeZone ? '下方结构带：' + esc(px(lv.observeZone.low)) + (lv.observeZone.high !== lv.observeZone.low ? '–' + esc(px(lv.observeZone.high)) : '') : '客观结构位未经回测检验') + '</span></div>' +
      '</div>';

    var tabsHtml = '<div class="swb-tabs" role="tablist" aria-label="观察视角切换">' +
      STANCES.map(function (st) {
        var on = st.id === meta.stance;
        return '<button type="button" class="swb-tab" role="tab" data-swb-stance="' + st.id + '" aria-selected="' + String(on) + '">' + esc(st.label) + '</button>';
      }).join('') +
      '</div>';

    var costHtml = o.hideCostInput
      ? ''
      : '<div class="swb-cost" data-ai-exclude>' +
        '<label>我的成本价 <input type="number" min="0" step="0.01" inputmode="decimal" data-swb-cost placeholder="可选" value="' + (meta.costPrice != null ? esc(String(meta.costPrice)) : '') + '"></label>' +
        '<span class="swb-cost-note">仅本机算术对照，不保存、不上传</span>' +
        '</div>';

    // Card 1: Top
    var topFailNote = topCard.evidence && topCard.evidence.failed ? '（检验未通过）' : '';
    var share6Txt = pct(topCard.qualifiedShare && topCard.qualifiedShare['6-12m']);
    var share12Txt = pct(topCard.qualifiedShare && topCard.qualifiedShare['12-24m']);
    var sharePairTxt = share6Txt + (share6Txt !== '—' ? topFailNote : '') + ' / ' + share12Txt + (share12Txt !== '—' ? topFailNote : '');
    var topCardHtml = '<article class="swb-card" data-swb-card="top">' +
      '<div class="swb-card-head"><h3>' + esc(topCard.title || 'LPPLS 顶部区间与风险结构') + '</h3>' +
      '<span class="swb-tag" data-tone="' + esc(topCard.tone || 'gray') + '">' + esc(topCard.status || '—') + '</span></div>' +
      '<p>' + esc(topCard.summary || '') + '</p>' +
      '<dl class="swb-kv">' +
      '<div><dt>6–12月 / 12–24月支持率</dt><dd>' + esc(sharePairTxt) + '</dd></div>' +
      '<div><dt>下方最近结构位</dt><dd>' + (topCard.trailingDefense ? esc(topCard.trailingDefense.label + ' ' + px(topCard.trailingDefense.price)) : '—') + '</dd></div>' +
      '</dl>' +
      '<p class="swb-meta">' + badgeHtml(topCard.evidence && topCard.evidence.code, topCard.evidence && topCard.evidence.label, topCard.backtestNote) + ' ' + esc(topCard.backtestNote || '') + '</p>' +
      '</article>';

    // Card 2: Bottom
    var checkHtml = Array.isArray(botCard.checklist) && botCard.checklist.length
      ? '<ul class="swb-check">' + botCard.checklist.map(function (c) {
        var mark = c.passed === true ? '<span class="ok">✓</span>' : c.passed === false ? '<span class="no">✕</span>' : '<span class="na">·</span>';
        return '<li>' + mark + '<span><b>' + esc(c.label) + '</b>：' + esc(c.detail) + '</span></li>';
      }).join('') + '</ul>'
      : '';
    var sim = !meta.replay ? botCard.similarStats : null;
    var simHtml = sim
      ? '<p class="swb-meta">历史同类深跌描述统计（n=' + esc(sim.n != null ? sim.n : '—') + ' · ' + esc(sim.oosLabel) + '）：120日收益中位数 ' + esc(pct(sim.r120Median, true)) + '，最深再跌中位数 ' + esc(pct(sim.mdd120Median, true)) + (sim.fh60Up != null ? '；60日先涨15%占 ' + esc(pct(sim.fh60Up)) + ' vs 先跌15%占 ' + esc(pct(sim.fh60Down)) : '') + '。</p>'
      : (meta.replay ? '<p class="swb-meta">历史回放模式不展示事后同类深跌统计。</p>' : '<p class="swb-meta">当前不满足深跌同类事件对照条件或暂无事件库数据。</p>');
    var botCardHtml = '<article class="swb-card" data-swb-card="bottom">' +
      '<div class="swb-card-head"><h3>' + esc(botCard.title || '深跌形态与止跌特征核对') + '</h3>' +
      '<span class="swb-tag" data-tone="' + esc(botCard.tone || 'gray') + '">' + esc(botCard.fallType ? botCard.fallType.label : '—') + '</span></div>' +
      '<p>' + esc(botCard.fallType ? botCard.fallType.detail : '') + '</p>' +
      checkHtml +
      simHtml +
      '</article>';

    // Card 3: Swing
    var cs = !meta.replay ? swingCard.cellStats : null;
    var cellHtml = cs
      ? '<p class="swb-meta">历史同结构 24 格描述统计（n=' + esc(cs.n.toLocaleString('en-US')) + '）：后 20 日涨跌中位数 ' + esc(pct(cs.median20d, true)) + '（IQR ' + esc(pct(cs.q25, true)) + ' 至 ' + esc(pct(cs.q75, true)) + '），期间最大回撤超 15% 占 ' + esc(pct(cs.dd15Share)) + '。</p>'
      : (meta.replay ? '<p class="swb-meta">历史回放模式不展示事后 24 格历史统计。</p>' : '<p class="swb-meta">暂无对应的 24 格历史统计记录。</p>');
    var swingCardHtml = '<article class="swb-card" data-swb-card="swing">' +
      '<div class="swb-card-head"><h3>' + esc(swingCard.title || '短线结构与客观条件对照') + '</h3>' +
      '<span class="swb-tag" data-tone="' + esc(swingCard.tone || 'gray') + '">' + (swingCard.score != null ? '观测分 ' + esc(String(swingCard.score)) : '未计算') + '</span></div>' +
      '<p>' + esc(swingCard.structureSummary || '') + '</p>' +
      '<ul class="swb-list">' +
      '<li><b>上行结构条件</b>：' + esc(swingCard.upScript || '') + '</li>' +
      '<li><b>下行结构条件</b>：' + esc(swingCard.downScript || '') + '</li>' +
      '</ul>' +
      cellHtml +
      '</article>';

    // Card 4: Action (Stance-aware objective observation)
    var costSummaryHtml = actCard.costSummary
      ? '<p class="swb-cost-summary" data-ai-exclude>' + esc(actCard.costSummary) + '</p>'
      : '';
    var actCardHtml = '<article class="swb-card" data-swb-card="action" data-stance="' + esc(actCard.stance || 'flat') + '">' +
      '<div class="swb-card-head"><h3>' + esc(actCard.title || '分视角结构观察') + ' · ' + esc(actCard.stanceLabel || '空仓观察') + '</h3>' +
      '<span class="swb-tag" data-tone="' + esc(actCard.tone || 'gray') + '">' + esc(res.label || '中性观测') + '</span></div>' +
      '<p><b>' + esc(actCard.headline || '') + '</b></p>' +
      costSummaryHtml +
      '<ul class="swb-list">' + (actCard.bullets || []).map(function (b) { return '<li>' + esc(b) + '</li>'; }).join('') + '</ul>' +
      '</article>';

    return '<section class="swb" data-swb-root data-resonance="' + esc(res.code || 'neutral_wait') + '" data-replay="' + String(Boolean(meta.replay)) + '" aria-label="个股结构观测台">' +
      '<header class="swb-head">' +
      '<div class="swb-title-wrap"><span class="swb-eyebrow">双层结构 · 启发式多因子结构观测台（未校准）</span><h2 class="swb-title">' + esc(titleName) + '</h2><span class="swb-meta">' + esc(metaLine) + '</span></div>' +
      '</header>' +
      replayBanner +
      '<div class="swb-light" data-tone="' + esc(res.tone || 'gray') + '" data-swb-light="' + esc(res.code || 'neutral_wait') + '">' +
      '<div class="swb-light-main">' +
      '<span class="swb-light-pill">多因子条件共振灯（启发式规则，未校准） · ' + esc(res.label || '中性观测') + '</span>' +
      '<p class="swb-light-headline">' + esc(res.headline || '') + '</p>' +
      '<p class="swb-light-detail">' + esc(res.detail || '') + '</p>' +
      '</div>' +
      '</div>' +
      '<p class="swb-scores-label">启发式多因子结构观测分（未校准，非回测胜率映射）</p>' +
      '<div class="swb-scores">' +
      renderScoreBlock('top', '顶部结构观测分', scores.topRiskScore, breakdown.top) +
      renderScoreBlock('bottom', '深跌止跌观测分', scores.bottomOppScore, breakdown.bottom) +
      renderScoreBlock('swing', '短线结构强弱分', scores.swingStrengthScore, breakdown.swing) +
      '</div>' +
      levelsHtml +
      '<div class="swb-controls">' + tabsHtml + costHtml + '</div>' +
      '<div class="swb-cards">' + topCardHtml + botCardHtml + swingCardHtml + actCardHtml + '</div>' +
      '<p class="swb-foot">' + esc(model.disclaimer || '') + '</p>' +
      '</section>';
  }

  function injectStyle(doc) {
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var st = doc.createElement('style');
    st.id = STYLE_ID;
    st.textContent = STYLES;
    doc.head.appendChild(st);
  }

  function mount(container, getInputs) {
    if (!container) {
      return {
        render: function () { return null; },
        setStance: function () { return null; },
        setCostPrice: function () { return null; },
        getState: function () { return { symbol: '', stance: 'flat', costPrice: null }; },
        destroy: function () {},
      };
    }
    var doc = container.ownerDocument || (typeof document !== 'undefined' ? document : null);
    injectStyle(doc);

    var state = { symbol: '', stance: 'flat', costPrice: null };
    var lastModel = null;

    function resolveInputs() {
      var raw = typeof getInputs === 'function' ? (getInputs() || {}) : (getInputs || {});
      var sym = raw && raw.record && raw.record.symbol ? String(raw.record.symbol) : '';
      if (sym && state.symbol && sym !== state.symbol) {
        // 切换标的时清除本地试算成本，避免串标。
        state.costPrice = null;
      }
      if (sym) state.symbol = sym;
      return Object.assign({}, raw, {
        stance: state.stance,
        costPrice: state.costPrice,
      });
    }

    function paint() {
      var model = evaluate(resolveInputs());
      lastModel = model;
      container.innerHTML = renderHtml(model);
      return model;
    }

    function onClick(ev) {
      var btn = ev && ev.target && ev.target.closest ? ev.target.closest('[data-swb-stance]') : null;
      if (!btn) return;
      var next = normalizeStance(btn.getAttribute('data-swb-stance'));
      if (next !== state.stance) {
        state.stance = next;
        paint();
      }
    }

    function onInput(ev) {
      var input = ev && ev.target && ev.target.matches && ev.target.matches('[data-swb-cost]') ? ev.target : null;
      if (!input) return;
      var rawValue = input.value;
      state.costPrice = parseCost(rawValue);
      var model = evaluate(resolveInputs());
      lastModel = model;
      // 更新持仓卡片而不销毁正在输入的 cost input，保持光标体验
      var cardHost = container.querySelector ? container.querySelector('[data-swb-card="action"]') : null;
      if (cardHost && typeof cardHost.outerHTML === 'string') {
        var html = renderHtml(model);
        var match = html.match(/<article class="swb-card" data-swb-card="action"[\s\S]*?<\/article>/);
        if (match) {
          cardHost.outerHTML = match[0];
          return;
        }
      }
      container.innerHTML = renderHtml(model);
    }

    if (typeof container.addEventListener === 'function') {
      container.addEventListener('click', onClick);
      container.addEventListener('input', onInput);
    }

    return {
      render: paint,
      setStance: function (next) {
        state.stance = normalizeStance(next);
        return paint();
      },
      setCostPrice: function (cost) {
        state.costPrice = parseCost(cost);
        return paint();
      },
      getState: function () {
        return { symbol: state.symbol, stance: state.stance, costPrice: state.costPrice, model: lastModel };
      },
      destroy: function () {
        if (typeof container.removeEventListener === 'function') {
          container.removeEventListener('click', onClick);
          container.removeEventListener('input', onInput);
        }
        container.innerHTML = '';
      },
    };
  }

  return {
    STANCES: STANCES,
    STYLES: STYLES,
    classifyFallType: classifyFallType,
    extractLevels: extractLevels,
    evaluate: evaluate,
    renderHtml: renderHtml,
    mount: mount,
  };
});
