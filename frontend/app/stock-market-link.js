/* 个股页「短线·龙虎榜·催化联动体检卡」：打通 stock.html 与 market.html 的大盘 G1 门控、龙虎榜游资动向、
   龙头双轨（含风控否决排雷）、事件驱动（含利空拦截）及布林威廉雷达（只读复用 LPPL.fetchResult，不修改 lppl-data.js）。 */
(function (G) {
  'use strict';

  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const fmtWan = v => {
    if (!finite(v)) return '—';
    const sign = v > 0 ? '+' : v < 0 ? '−' : '';
    const a = Math.abs(v);
    return a >= 1e8 ? sign + (a / 1e8).toFixed(2) + '亿' : sign + Math.round(a / 1e4) + '万';
  };
  const fmtPct = (v, d = 2) => finite(v)
    ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d) + '%'
    : '—';

  function bareCode(raw) {
    const m = /(?:^(?:sh|sz|bj))?(\d{6})$/i.exec(String(raw ?? '').trim());
    return m ? m[1] : '';
  }

  function extractLhbStatus(code, lhb) {
    if (!lhb || typeof lhb !== 'object') return null;
    const asof = lhb.asof || lhb.trade_date || lhb.date_badge || '';
    const st = lhb.strategy || {};
    const buckets = [
      ['picks', 'lhb_pick', 'pass', it => (it.caitian_combo ? '★ 彩田系双马甲合体' : (it.tag || '纯买锁仓精选'))],
      ['hold_green', 'lhb_green', 'pass', it => (it.tag || '持仓绿灯锁仓')],
      ['caution_orange', 'lhb_risk', 'warn', it => (it.caitian_exit ? '橙灯预警·彩田清仓' : (it.tag || '橙灯谨慎·做T/兑现'))],
      ['escape_red', 'lhb_risk', 'danger', it => (it.tag || '红灯避雷·散户接盘')],
    ];

    let matched = null;
    for (const [key, rule, tone, labelFn] of buckets) {
      const list = Array.isArray(st[key]) ? st[key] : [];
      const idx = list.findIndex(x => bareCode(x && x.code) === code);
      if (idx >= 0) {
        const it = list[idx];
        matched = {
          bucket: key,
          rule,
          rank: idx + 1,
          tone,
          label: labelFn(it),
          net: it.net,
          reason: it.reason || '',
          hint: it.action_hint || '',
          caitianMode: it.caitian_mode || null,
          caitianSeats: Array.isArray(it.caitian_seats) ? it.caitian_seats : [],
        };
        break;
      }
    }

    const seatMoves = [];
    for (const grp of Array.isArray(lhb.youzi) ? lhb.youzi : []) {
      const alias = grp && grp.alias ? String(grp.alias) : '';
      if (!alias) continue;
      for (const ch of Array.isArray(grp.chips) ? grp.chips : []) {
        if (bareCode(ch && ch.code) === code) {
          const amt = finite(ch.amount) ? Math.abs(ch.amount) : null;
          const amtTxt = amt == null ? '' : (amt >= 1e8 ? (amt / 1e8).toFixed(2) + '亿' : Math.round(amt / 1e4) + '万');
          seatMoves.push(alias + (ch.side === 'in' ? ' 买 ' : ' 卖 ') + amtTxt);
        }
      }
    }

    return { asof, matched, seatMoves };
  }

  function extractLeaderPools(code, dr) {
    if (!dr || typeof dr !== 'object') return { asof: '', hits: [], auctionItem: null };
    const asof = dr.asof || '';
    const hits = [];
    let auctionItem = null;

    const r7 = dr.l_r7 || {};
    const clean = Array.isArray(r7.clean_picks) ? r7.clean_picks : (Array.isArray(r7.picks) ? r7.picks : []);
    const cleanIdx = clean.findIndex(p => bareCode(p && p.code) === code);
    if (cleanIdx >= 0) {
      const p = clean[cleanIdx];
      const rank = cleanIdx + 1;
      const boostTxt = Array.isArray(p.conviction_tags) && p.conviction_tags.length
        ? ' · 增强信号：' + p.conviction_tags.join(' / ')
        : '';
      hits.push({
        tone: 'pass',
        badge: '连板精选 L-R7 #' + rank + (p.lhb_resonance ? ' · ' + p.lhb_resonance : ''),
        text: (p.streak ? p.streak + '连板 · ' : '') +
          (rank === 1 ? '唯一第1名：可对照锁溢价版（09:25 +3%~+8% · E7早盘落袋）或骑板版（+2%~+6% · X2）' : '对照 L-R8 骑板版（09:25 +2%~+6% · 纯 X2 骑行）') +
          boostTxt +
          (p.reason ? ' · 原因：' + p.reason : ''),
      });
      auctionItem = { code, name: p.name || code, rule: 'accel', groupKey: 'l_r7', groupLabel: '路线一·L-R7 #' + rank, rank };
    }

    const vetoed = Array.isArray(r7.vetoed_picks) ? r7.vetoed_picks : [];
    const vetoHit = vetoed.find(p => bareCode(p && p.code) === code);
    if (vetoHit) {
      hits.push({
        tone: 'danger',
        badge: 'L-R7 风控硬否决拦截',
        text: '虽过打分门槛，但因「' + ((vetoHit.veto_reasons || vetoHit.risk_flags || []).join('；') || '风控红牌') + '」已被剔除出精选名单',
      });
    }

    const pb = dr.pullback_watch || {};
    const young = pb.leaderlab_young && Array.isArray(pb.leaderlab_young.picks) ? pb.leaderlab_young.picks : [];
    const yIdx = young.findIndex(p => bareCode(p && p.code) === code);
    if (yIdx >= 0) {
      const p = young[yIdx];
      hits.push({
        tone: 'cool',
        badge: '路线二 · 回调早修 #' + (yIdx + 1),
        text: '峰后 ' + (p.days_from_peak ?? '—') + ' 日回撤 −' + (finite(p.drawdown_pct) ? p.drawdown_pct.toFixed(1) : '—') + '%' +
          (finite(p.stop_ref_atr) ? ' · 0.8×ATR10 防守参考 ' + p.stop_ref_atr.toFixed(2) : '') +
          ' · 纪律：次日 -4.5%~0% 低开 + 09:40 站回昨收与 VWAP（严禁追高开 >+1.5%）',
      });
      if (!auctionItem) {
        auctionItem = { code, name: p.name || code, rule: 'pullback_young', groupKey: 'young', groupLabel: '路线二·回调早修 #' + (yIdx + 1), rank: yIdx + 1 };
      }
    }

    const dh = pb.dh || {};
    const hitD = (Array.isArray(dh.D) ? dh.D : []).find(s => bareCode(s && s.code) === code);
    const hitH = (Array.isArray(dh.H) ? dh.H : []).find(s => bareCode(s && s.code) === code);
    if (hitD || hitH) {
      const tag = hitD && hitH ? 'D低位吸筹 + H辨识度' : (hitD ? 'D低位吸筹' : 'H辨识度');
      const s = hitD || hitH;
      hits.push({
        tone: 'plain',
        badge: '断板反包观察（' + tag + '）',
        text: '存档日 ' + (dh.date || '—') + (finite(s.limit_low) ? ' · 前涨停低点 ' + s.limit_low.toFixed(2) : '') + ' · 仅作盘中急砸承接观察，禁开盘盲买',
      });
      if (!auctionItem) {
        auctionItem = { code, name: s.name || code, rule: 'pullback_dh', groupKey: 'dh', groupLabel: '路线二·反包', rank: 0 };
      }
    }

    if (!cleanIdx || cleanIdx < 0) {
      for (const r of Array.isArray(dr.rules) ? dr.rules : []) {
        if (!r || !['Z1', 'Z2', 'L5'].includes(r.key)) continue;
        const found = (Array.isArray(r.picks) ? r.picks : []).find(p => bareCode(p && p.code) === code);
        if (found && !vetoHit && cleanIdx < 0) {
          hits.push({
            tone: r.key === 'Z1' && found.oneword ? 'warn' : 'plain',
            badge: '对照池 ' + r.key,
            text: (found.streak ? found.streak + '连板' : '候选') +
              (Array.isArray(found.risk_flags) && found.risk_flags.length ? ' · 风险提示：' + found.risk_flags.join('、') : ' · 无门槛对照排序'),
          });
          break;
        }
      }
    }
    return { asof, hits, auctionItem };
  }

  function extractEvents(code, ef) {
    if (!ef || typeof ef !== 'object' || !ef.current) return [];
    const out = [];
    for (const key of ['pre', 'close', 'noon']) {
      const g = ef.current[key];
      if (!g || typeof g !== 'object') continue;
      const sessLabel = g.label || key;
      const pickHit = (Array.isArray(g.picks) ? g.picks : []).find(s => bareCode(s && s.code) === code);
      const watchHit = !pickHit ? (Array.isArray(g.watch) ? g.watch : []).find(s => bareCode(s && s.code) === code) : null;
      const hit = pickHit || watchHit;
      if (hit) {
        const newsTitle = Array.isArray(hit.news) && hit.news[0] ? hit.news[0].title : '';
        out.push({
          tone: pickHit ? 'pass' : 'cool',
          badge: '事件驱动·' + sessLabel + (pickHit ? '精选' : '观察') + (hit.catalyst_grade ? ' [' + hit.catalyst_grade + ']' : ''),
          text: (hit.catalyst_reason || (Array.isArray(hit.kinds) ? hit.kinds.join('/') : '') || '公告电报点名') +
            (newsTitle ? '｜' + newsTitle : '') +
            (hit.auction_gate ? ' · 09:25竞价：' + hit.auction_gate : ' · 观察窗：09:25 竞价 +1.5%~+7.5%'),
        });
      }
      const negHit = (Array.isArray(g.out) ? g.out : []).find(s => bareCode(s && s.code) === code && String(s.reason || '').includes('利空'));
      if (negHit) {
        out.push({
          tone: 'danger',
          badge: '事件驱动·利空拦截（' + sessLabel + '）',
          text: String(negHit.reason || '检测到近期负向公告或风险提示'),
        });
      }
      for (const ev of Array.isArray(g.sector_events) ? g.sector_events : []) {
        const secHit = (Array.isArray(ev.picks) ? ev.picks : []).find(p => bareCode(p && p.code) === code);
        if (secHit) {
          out.push({
            tone: 'cool',
            badge: '大题材先锋·' + (ev.theme_name || '') + ' [' + (ev.grade || '') + ']',
            text: '预测 ' + (g.date || '') + ' · 题材记忆 ' + (secHit.memory_zt ?? 0) + ' 次涨停' +
              (secHit.auction_gate ? ' · 09:25竞价：' + secHit.auction_gate : ' · 需次日 09:25 竞价 +1.5%~+7.5% 领涨确认'),
          });
        }
      }
    }
    return out;
  }

  function extractBollScan(code, bw) {
    if (!bw || bw.schema !== 'boll_wr_scan.v1') return null;
    const buckets = [
      ['b_selected', 'pass', '布林威廉 R8a · 正式 B背精选'],
      ['t1_leaders', 'pass', '布林威廉 T1 · 大市值趋势突破'],
      ['b_near', 'cool', '布林威廉 · 准 B背盯盘（7/8）'],
    ];
    for (const [key, tone, label] of buckets) {
      const hit = (Array.isArray(bw[key]) ? bw[key] : []).find(r => bareCode(r && r.code) === code);
      if (hit) {
        return {
          asof: bw.asof || '',
          tone,
          badge: label,
          text: '截至 ' + (bw.asof || '—') +
            (finite(hit.bollb) ? ' · BOLLB ' + hit.bollb.toFixed(2) : '') +
            (finite(hit.wrma) ? ' / WRMA ' + hit.wrma.toFixed(2) : '') +
            (finite(hit.init_stop_25) ? ' · 2.5ATR 防守参考 ' + hit.init_stop_25.toFixed(2) : '') +
            (Array.isArray(hit.missing) && hit.missing.length ? ' · 差 1 项：' + hit.missing.slice(0, 2).join('、') : ''),
        };
      }
    }
    return null;
  }

  function evaluateStockLink(input) {
    const code = bareCode(input && input.code);
    if (!code) return null;
    const dr = input.dailyReview || null;
    const lhb = input.lhbSeats || null;
    const ef = input.eventForecast || null;
    const bw = input.bollWrScan || null;
    if (!dr && !lhb && !ef && !bw) return null;

    const reg = (dr && dr.market_regime) || null;
    const lhbInfo = extractLhbStatus(code, lhb);
    const leaderInfo = extractLeaderPools(code, dr);
    const eventHits = extractEvents(code, ef);
    const bollHit = extractBollScan(code, bw);

    let auctionEval = null;
    const auctionTarget = leaderInfo.auctionItem || (lhbInfo && lhbInfo.matched
      ? {
          code,
          name: input.name || code,
          rule: lhbInfo.matched.rule,
          groupKey: lhbInfo.matched.bucket,
          groupLabel: lhbInfo.matched.label,
          caitianMode: lhbInfo.matched.caitianMode || null,
          rank: lhbInfo.matched.rank,
        }
      : null);

    if (auctionTarget && input.quote && G.AuctionGate && typeof G.AuctionGate.evaluate === 'function') {
      const sigDate = leaderInfo.auctionItem ? leaderInfo.asof : ((lhb && (lhb.asof || lhb.trade_date)) || leaderInfo.asof);
      auctionEval = G.AuctionGate.evaluate(auctionTarget, input.quote, {
        signalAsof: sigDate,
        regimeBlocked: Boolean(reg && reg.block_entry),
        accelMode: 'x2',
      });
    }

    return {
      code,
      name: input.name || code,
      regime: reg,
      lhbInfo,
      leaderHits: leaderInfo.hits,
      eventHits,
      bollHit,
      auctionEval,
    };
  }

  function renderHtml(model) {
    if (!model) return '';
    const reg = model.regime;
    let regPill = '';
    let regDesc = '市场门控数据暂未同步';
    if (reg && reg.phase && reg.phase !== '未知') {
      const tone = reg.block_entry ? 'danger' : (reg.phase === '冰点' || reg.phase === '高潮' ? 'warn' : 'pass');
      const br = finite(reg.breadth) ? ' · 红盘 ' + (reg.breadth * 100).toFixed(1) + '%' : '';
      const zd = (finite(reg.sealed) || finite(reg.limit_down)) ? ' · 涨停 ' + (reg.sealed ?? '—') + ' / 跌停 ' + (reg.limit_down ?? '—') : '';
      const tip = reg.block_entry
        ? '（G1 硬停手已触发，次日短线禁开新仓）'
        : reg.phase === '高潮'
          ? '（普涨过热防次日分化，仅聚焦唯一核心，禁追后排跟风）'
          : reg.phase === '冰点'
            ? '（情绪偏弱，仅宜轻仓试错或等转强）'
            : '（门控放行，按各路线竞价区间确认）';
      regPill = '<span class="sml-badge tone-' + tone + '">大盘门控 · ' + esc(reg.phase) + '</span>';
      regDesc = '截至 ' + esc(reg.asof || '—') + br + zd + ' ' + esc(tip);
    }

    let lhbHtml = '<span class="sml-muted">最新盘后龙虎榜未上榜（无游资砸盘/散户接盘警报）</span>';
    if (model.lhbInfo) {
      const m = model.lhbInfo.matched;
      const moves = model.lhbInfo.seatMoves || [];
      const parts = [];
      if (m) {
        parts.push(
          '<span class="sml-badge tone-' + esc(m.tone) + '">' + esc(m.label) + '</span> ' +
          (finite(m.net) ? '<b>净 ' + esc(fmtWan(m.net)) + '</b> · ' : '') +
          esc(m.reason) +
          (m.hint ? ' <small>（' + esc(m.hint) + '）</small>' : '')
        );
      }
      if (moves.length) {
        parts.push('<span class="sml-seats">已识别席位动向：<b>' + esc(moves.join('；')) + '</b></span>');
      }
      if (parts.length) {
        lhbHtml = parts.join('<br>');
      } else if (model.lhbInfo.asof) {
        lhbHtml = '<span class="sml-muted">最新龙虎榜（' + esc(model.lhbInfo.asof) + '）未上榜</span>';
      }
    }

    const allHits = [
      ...model.leaderHits,
      ...model.eventHits,
      ...(model.bollHit ? [model.bollHit] : []),
    ];
    const poolsHtml = allHits.length
      ? '<ul class="sml-list">' + allHits.map(h =>
        '<li><span class="sml-badge tone-' + esc(h.tone) + '">' + esc(h.badge) + '</span> <span>' + esc(h.text) + '</span></li>'
      ).join('') + '</ul>'
      : '<span class="sml-muted">当日未进入连板精选、回调早修、事件驱动或布林威廉扫描榜（可结合下方个股 5 年布林体检与 LPPLS 区间独立评估）。</span>';

    const au = model.auctionEval;
    const auHtml = au
      ? '<div class="sml-row"><span class="sml-k">09:25 竞价核对</span><div class="sml-v">' +
        '<span class="sml-badge tone-' + esc(au.tone) + '">' + esc(au.label) + '</span> ' +
        (au.openPct != null ? '开盘 <b>' + esc(au.open.toFixed(2)) + '</b>（<b>' + esc(fmtPct(au.openPct)) + '</b>） · ' : '') +
        esc(au.detail || '') + '</div></div>'
      : '';

    return '<div class="sml-head"><h2 id="sml-title">短线 · 龙虎榜 · 催化联动体检</h2>' +
      '<div class="sml-links"><a href="market.html#s-leaders">龙头双轨 →</a><a href="market.html#s-lhb-seats">龙虎榜 →</a><a href="market.html#s-event-driver">事件驱动 →</a></div></div>' +
      '<div class="sml-grid">' +
      '<div class="sml-row"><span class="sml-k">全市场门控</span><div class="sml-v">' + regPill + ' <span>' + regDesc + '</span></div></div>' +
      '<div class="sml-row"><span class="sml-k">龙虎榜排雷</span><div class="sml-v">' + lhbHtml + '</div></div>' +
      '<div class="sml-row"><span class="sml-k">策略池命中</span><div class="sml-v">' + poolsHtml + '</div></div>' +
      auHtml +
      '</div>' +
      '<p class="sml-foot">注：自动汇总市场复盘页最新盘后榜单与风控排雷结果，仅作研究核对，不构成买卖建议。</p>';
  }

  let cachePromise = null;
  let cacheAt = 0;

  function fetchMarketBundle(api) {
    if (cachePromise && Date.now() - cacheAt < 60_000) return cachePromise;
    cacheAt = Date.now();
    const safeFetch = rel => (api && typeof api.fetchResult === 'function')
      ? api.fetchResult(rel).then(r => (r && r.data) || null).catch(() => null)
      : Promise.resolve(null);
    cachePromise = Promise.all([
      safeFetch('market/daily_review_latest.json'),
      safeFetch('market/lhb_seats_latest.json'),
      safeFetch('market/event_forecast_latest.json'),
      safeFetch('market/boll_wr_scan_latest.json'),
    ]).then(([dailyReview, lhbSeats, eventForecast, bollWrScan]) => ({
      dailyReview, lhbSeats, eventForecast, bollWrScan,
    }));
    return cachePromise;
  }

  function resetBundleCache() {
    cachePromise = null;
    cacheAt = 0;
  }

  async function mountForStock(host, opts, api) {
    if (!host) return null;
    const code = bareCode(opts && opts.code);
    if (!code || (opts && opts.isReplay)) {
      host.hidden = true;
      host.innerHTML = '';
      return null;
    }
    const bundle = await fetchMarketBundle(api);
    const model = evaluateStockLink({
      code,
      name: (opts && opts.name) || code,
      quote: (opts && opts.quote) || null,
      ...bundle,
    });
    if (!model) {
      host.hidden = true;
      host.innerHTML = '';
      return null;
    }
    host.innerHTML = renderHtml(model);
    host.hidden = false;
    return model;
  }

  const exported = {
    bareCode,
    extractLhbStatus,
    extractLeaderPools,
    extractEvents,
    extractBollScan,
    evaluateStockLink,
    renderHtml,
    mountForStock,
    resetBundleCache,
  };

  if (typeof module !== 'undefined') module.exports = exported;
  if (typeof window !== 'undefined') G.StockMarketLink = exported;
})(typeof window !== 'undefined' ? window : globalThis);
