/* 龙头 + 龙虎榜 09:25 实时竞价筛选（前端经现有 LPPL.quote 秒级直拉 + 后端 auction_gate_latest.json 存档兜底，不修改 lppl-data.js）。 */
(function (G) {
  'use strict';

  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const fmtPct = (v, d) => finite(v)
    ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d == null ? 2 : d) + '%'
    : '—';
  const fmtPx = v => (finite(v) && v > 0 ? v.toFixed(2) : '—');
  const fmtTone = v => (!finite(v) || v === 0 ? '' : v > 0 ? 'ag-up' : 'ag-dn');

  const STATUS_ORDER = {
    pass: 0,
    watch: 1,
    blocked: 2,
    pre: 3,
    oneword: 4,
    overheat: 5,
    reject: 6,
    risk_down: 7,
    risk_flat: 8,
    risk_up: 9,
    waiting: 10,
    missing: 11,
  };

  function bareCode(code) {
    const s = String(code ?? '').trim().toLowerCase();
    const m = /(?:^(?:sh|sz|bj))?(\d{6})$/.exec(s);
    return m ? m[1] : '';
  }

  function toPrefixedCode(code) {
    const raw = String(code ?? '').trim().toLowerCase();
    if (/^(?:sh|sz|bj)\d{6}$/.test(raw)) return raw;
    const c = bareCode(raw);
    if (!c) return '';
    if (c.startsWith('6') || c.startsWith('90') || c.startsWith('11')) return 'sh' + c;
    if (c.startsWith('0') || c.startsWith('3') || c.startsWith('2') || c.startsWith('12')) return 'sz' + c;
    if (/^(?:4|8|92)/.test(c)) return 'bj' + c;
    return '';
  }

  function boardLimitPct(code, name) {
    const nm = String(name || '').toUpperCase();
    if (nm.includes('ST')) return 5;
    const c = bareCode(code);
    if (c.startsWith('30') || c.startsWith('68') || c.startsWith('11') || c.startsWith('12')) return 20;
    if (/^(?:43|83|87|92)/.test(c)) return 30;
    return 10;
  }

  function parseQuoteDateTime(timeStr) {
    const s = String(timeStr || '').trim();
    let m = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(?:\d{2})?$/.exec(s);
    if (!m) m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::\d{2})?$/.exec(s);
    if (!m) return null;
    const hh = Number(m[4]), mm = Number(m[5]);
    if (hh > 23 || mm > 59) return null;
    return {
      date: m[1] + '-' + m[2] + '-' + m[3],
      hhmm: m[4] + ':' + m[5],
      minuteOfDay: hh * 60 + mm,
    };
  }

  function beijingNowParts(now) {
    const d = now == null ? new Date() : new Date(now);
    if (Number.isNaN(d.getTime())) return null;
    const parts = {};
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(d).forEach(p => { if (p.type !== 'literal') parts[p.type] = p.value; });
    const hh = Number(parts.hour), mm = Number(parts.minute);
    return {
      date: parts.year + '-' + parts.month + '-' + parts.day,
      hhmm: parts.hour + ':' + parts.minute,
      minuteOfDay: hh * 60 + mm,
    };
  }

  function isMorningAuctionWindow(now) {
    const bj = beijingNowParts(now);
    if (!bj) return false;
    return bj.minuteOfDay >= 555 && bj.minuteOfDay <= 585; // 09:15 - 09:45
  }

  /**
   * 评估单只候选在 09:25 实时竞价下的门控状态。
   * 严格校验 quoteDate > signalAsof，避免把信号日当日的旧开盘价错当成次日集合竞价。
   */
  function evaluate(item, quote, opts) {
    const cfg = opts || {};
    const signalAsof = String(cfg.signalAsof || '');
    const regimeBlocked = Boolean(cfg.regimeBlocked);
    const accelMode = cfg.accelMode === 'win' ? 'win' : 'x2';
    const limitPct = boardLimitPct(item.code, item.name);

    const base = {
      ...item,
      prefixed: toPrefixedCode(item.code),
      limitPct,
      quoteDate: null,
      quoteTime: null,
      open: null,
      prevClose: null,
      price: null,
      openPct: null,
      livePct: null,
      status: 'missing',
      tone: 'plain',
      label: '暂无实时行情',
      ruleHint: item.ruleHint || '',
      rawPass: false,
    };

    if (!quote || typeof quote !== 'object') return base;
    const dt = parseQuoteDateTime(quote.time);
    const prevClose = finite(quote.prev_close) && quote.prev_close > 0 ? quote.prev_close : null;
    const open = finite(quote.open) && quote.open > 0 ? quote.open : null;
    const price = finite(quote.price) && quote.price > 0 ? quote.price : null;
    const livePct = finite(quote.pct)
      ? quote.pct
      : (price && prevClose ? ((price / prevClose) - 1) * 100 : null);

    base.quoteDate = dt ? dt.date : null;
    base.quoteTime = dt ? dt.hhmm : null;
    base.prevClose = prevClose;
    base.open = open;
    base.price = price;
    base.livePct = livePct;

    if (signalAsof && dt && dt.date <= signalAsof) {
      return {
        ...base,
        status: 'waiting',
        tone: 'plain',
        label: '待次日 09:25',
        detail: '当前行情仍为 ' + dt.date + ' 收盘，尚未进入下一交易日集合竞价',
      };
    }

    if (dt && dt.minuteOfDay < 565) {
      const prePct = open && prevClose ? ((open / prevClose) - 1) * 100 : null;
      return {
        ...base,
        openPct: prePct,
        status: 'pre',
        tone: 'warn',
        label: prePct == null ? '待 09:25 定型' : '预竞价未锁定',
        detail: '09:25 前竞价仍可撤单，待 09:25 锁定开盘价后再判定',
      };
    }

    if (!open || !prevClose) {
      return {
        ...base,
        status: 'waiting',
        tone: 'warn',
        label: '开盘价未出',
        detail: '停牌或集合竞价尚未撮合成交',
      };
    }

    const openPct = ((open / prevClose) - 1) * 100;
    base.openPct = openPct;
    const isOneWord = openPct >= limitPct - 0.25;
    const isLimitDown = openPct <= -(limitPct - 0.25);

    if (item.rule === 'lhb_risk') {
      if (isLimitDown || openPct <= -5) {
        return { ...base, status: 'risk_down', tone: 'danger', label: '核按钮低开（警示）', detail: '持仓风控警报兑现，警惕低开踩踏' };
      }
      if (openPct < 0) {
        return { ...base, status: 'risk_down', tone: 'warn', label: '低开承压', detail: '橙/红灯持仓标的低开，按风控优先防回撤' };
      }
      return { ...base, status: 'risk_up', tone: 'plain', label: isOneWord ? '一字开盘' : '红开观察', detail: '橙/红灯标的仅作持仓风控核对，不作新开仓候选' };
    }

    if (isOneWord) {
      return { ...base, status: 'oneword', tone: 'warn', label: '一字买不到', detail: '集合竞价直接封死涨停，无法按开盘价买进' };
    }
    if (isLimitDown) {
      return { ...base, status: 'reject', tone: 'danger', label: '跌停核按钮', detail: '集合竞价直接按死跌停，淘汰' };
    }

    let status = 'reject';
    let tone = 'plain';
    let label = '未通过';
    let detail = '';

    if (item.rule === 'accel') {
      if (accelMode === 'win') {
        const isFirst = item.rank === 1 && item.groupKey === 'l_r7';
        if (openPct >= 3.0 && openPct < 8.0) {
          if (isFirst) {
            status = 'pass';
            tone = 'pass';
            label = '竞价通过（+3%~+8%）';
            detail = '满足唯一龙头第1名 + [+3%, +8%) 强确认；封板次日不开一字早盘落袋（E7 口径）';
          } else {
            status = 'watch';
            tone: 'cool';
            label = '竞价在区间（非第1名）';
            detail = '开盘落在 +3%~+8%，但非 L-R7 评分唯一第1名，仅作对照观察';
          }
        } else if (openPct >= 8.0) {
          status = 'overheat';
          tone = 'warn';
          label = '高开过热（≥+8%）';
          detail = '开盘过高接近涨停，追高赔率显著下降';
        } else {
          status = 'reject';
          tone = openPct < 0 ? 'danger' : 'plain';
          label = openPct < 0 ? '低开淘汰' : '竞价偏弱（<+3%）';
          detail = '未达唯一龙头溢价版 +3% 强确认下限';
        }
      } else {
        if (openPct >= 2.0 && openPct < 6.0) {
          status = item.groupKey === 'z2' ? 'watch' : 'pass';
          tone = item.groupKey === 'z2' ? 'cool' : 'pass';
          label = item.groupKey === 'z2' ? 'Z2 区间观察（+2%~+6%）' : '竞价通过（L-R8 +2%~+6%）';
          detail = item.groupKey === 'z2'
            ? 'Z2 不含一字第1名落入 +2%~+6% 区间（无 L-R7 门槛，仅作对照观察）'
            : '满足 L-R8 [+2%, +6%) 竞价确认；按纯 X2 封板骑行纪律跟踪';
        } else if (openPct >= 6.0) {
          status = 'overheat';
          tone = 'warn';
          label = '高开过热（≥+6%）';
          detail = '超过 L-R8 +6% 上限，防追高炸板';
        } else {
          status = 'reject';
          tone = openPct < 0 ? 'danger' : 'plain';
          label = openPct < 0 ? '低开淘汰' : '竞价偏弱（<+2%）';
          detail = '未达 L-R8 +2% 强势确认下限';
        }
      }
    } else if (item.rule === 'pullback_young') {
      if (openPct >= -4.5 && openPct < 0) {
        status = 'watch';
        tone = 'cool';
        label = '待09:40确认（禁09:25买）';
        detail = '落入 -4.5%~0% 早修观察窗；十年零幸存者回测证伪 09:25 低开直买（PF 0.73–0.96），须等 09:40 两根 5m 低点抬高且站回昨收与 VWAP';
      } else if (openPct >= 0 && openPct <= 1.5) {
        status = 'watch';
        tone = 'cool';
        label = '放宽观察（0%~+1.5%）';
        detail = '落入 broad 放宽观察窗（2021–2024 缩量期未过检验），同样须 09:40 分时承接确认';
      } else if (openPct < -4.5) {
        status = 'reject';
        tone = 'danger';
        label = '核按钮低开（<-4.5%）';
        detail = '低开过深击穿早修下限，严禁盲目抄底接飞刀';
      } else {
        status = 'overheat';
        tone = 'warn';
        label = '高开淘汰（>+1.5%）';
        detail = '回调线严禁追高开 >+1.5%（三段历史均负收益）';
      }
      const m5 = cfg.intraday5mMap && cfg.intraday5mMap['pullback_young:' + bareCode(item.code)];
      if (status === 'watch' && m5) {
        if (m5.status_0940 === 'reject_0940') {
          status = 'reject';
          tone = 'danger';
          label = m5.label_0940 || '09:40 分时转弱淘汰';
          detail = m5.detail_0940 || detail;
        } else if (m5.status_0940 === 'watch_0940') {
          status = 'watch';
          tone = 'cool';
          label = m5.label_0940 || '09:40 站回VWAP观察';
          detail = m5.detail_0940 || detail;
        } else if (m5.status_0940 === 'sealed_0940') {
          status = 'overheat';
          tone = 'warn';
          label = m5.label_0940 || '09:40 已封涨停';
          detail = m5.detail_0940 || detail;
        }
      }
    } else if (item.rule === 'pullback_dh') {
      if (openPct >= -4.5 && openPct <= 1.5) {
        status = 'watch';
        tone = 'cool';
        label = '早盘观察（-4.5%~+1.5%）';
        detail = '未触发高开追涨红线，仅作盘中急砸承接前瞻观察（禁开盘盲买）';
      } else if (openPct < -4.5) {
        status = 'reject';
        tone = 'danger';
        label = '低开过深（<-4.5%）';
        detail = '低开跌幅过大，先观望防踩踏';
      } else {
        status = 'overheat';
        tone = 'warn';
        label = '高开淘汰（>+1.5%）';
        detail = '反包线严禁追高开 >+1.5%';
      }
    } else if (item.rule === 'lhb_pick' || item.rule === 'lhb_green') {
      const ctMode = item.rule === 'lhb_pick' ? (item.caitianMode || null) : null;
      if (ctMode === 'caitian_m2') {
        if (openPct >= -2.0 && openPct <= 6.5) {
          status = 'pass';
          tone = 'pass';
          label = '竞价通过（彩田主升 -2%~+6.5%）';
          detail = '彩田涨停主升不透支区间（CT-R2/R3b 实证 PF 3.81~4.19）；T+2 浮亏截亏、浮盈半仓锁利+半仓博 T+5';
        } else if (openPct > 6.5) {
          status = 'overheat';
          tone = 'warn';
          label = '高开过热（>+6.5%）';
          detail = '高开偏大，谨防高位冲高兑现';
        } else {
          status = 'reject';
          tone = 'danger';
          label = '深低开淘汰（<-2%）';
          detail = '涨停板次日低开超过 -2% 偏弱，防分歧踩踏';
        }
      } else if (ctMode === 'caitian_m13') {
        if (openPct >= -6.0 && openPct <= 3.5) {
          status = 'pass';
          tone = 'pass';
          label = '竞价通过（彩田低平开 -6%~+3.5%）';
          detail = '彩田非板吸筹/黄金坑不透支区间（避免 >+3.5% 高开兑现坑）；T+2 浮亏截亏、浮盈半仓博 T+5';
        } else if (openPct > 3.5) {
          status = 'overheat';
          tone = 'warn';
          label = '非板高开防透支（>+3.5%）';
          detail = '非涨停吸筹票次日高开 >+3.5% 实证易遭短线兑现（PF 0.72）';
        } else {
          status = 'reject';
          tone = 'danger';
          label = '核按钮过深（<-6%）';
          detail = '低开跌幅过深（<-6%），先观望等止跌承接';
        }
      } else {
        if (openPct >= 2.0 && openPct < 7.0) {
          status = 'pass';
          tone = 'pass';
          label = '竞价通过（+2%~+7%）';
          detail = item.rule === 'lhb_pick'
            ? '纯买锁仓精选次日走强确认（L10/EB 口径，纯 X2 封板骑行）'
            : '全绿灯锁仓次日走强确认（L4 2024–2026 三年全正，纯 X2 骑行）';
        } else if (openPct >= 7.0) {
          status = 'overheat';
          tone = 'warn';
          label = '高开过热（≥+7%）';
          detail = '高开偏大，谨防游资借高开兑现';
        } else {
          status = 'reject';
          tone = openPct < 0 ? 'danger' : 'plain';
          label = openPct < 0 ? '低开禁吸' : '竞价偏弱（<+2%）';
          detail = '2024–2026 实证普通龙虎榜低开/走弱低吸三年全亏，严禁逆势抄底';
        }
      }
    }

    const rawPass = status === 'pass' || status === 'watch';
    if (regimeBlocked && rawPass) {
      return {
        ...base,
        status: 'blocked',
        tone: 'danger',
        label: '退潮停手（禁开）',
        detail: 'G1 退潮硬停手已触发，虽开盘落入观察区间，但按纪律今日禁开新仓（原判：' + label + '）',
        rawPass: true,
      };
    }
    return { ...base, status, tone, label, detail, rawPass };
  }

  function collectLeaders(d) {
    if (!d || typeof d !== 'object') return [];
    const out = [];
    const seen = new Set();
    const push = (row) => {
      const c = bareCode(row.code);
      if (!c) return;
      const key = (row.rule === 'accel' ? 'accel' : 'pullback') + ':' + c;
      if (seen.has(key)) return;
      seen.add(key);
      out.push({ ...row, code: c });
    };

    const r7Obj = d.l_r7 || {};
    const r7Picks = Array.isArray(r7Obj.clean_picks) ? r7Obj.clean_picks : (Array.isArray(r7Obj.picks) ? r7Obj.picks : []);
    r7Picks.forEach((p, idx) => push({
      code: p.code,
      name: p.name || p.code,
      rule: 'accel',
      groupKey: 'l_r7',
      groupLabel: '路线一·L-R7 #' + (idx + 1),
      rank: idx + 1,
      score: p.score,
      streak: p.streak,
      boostTags: Array.isArray(p.conviction_tags) ? p.conviction_tags : [],
      flags: Array.isArray(p.risk_flags) ? p.risk_flags : [],
    }));

    const z2Rule = Array.isArray(d.rules) ? d.rules.find(r => r && r.key === 'Z2') : null;
    const z2Picks = z2Rule && Array.isArray(z2Rule.picks) ? z2Rule.picks : [];
    z2Picks.forEach((p) => {
      const c = bareCode(p.code);
      if (!c || seen.has('accel:' + c)) return;
      push({
        code: c,
        name: p.name || c,
        rule: 'accel',
        groupKey: 'z2',
        groupLabel: '路线一·Z2 对照',
        rank: 0,
        score: p.score,
        streak: p.streak,
        flags: Array.isArray(p.risk_flags) ? p.risk_flags : [],
      });
    });

    const pb = d.pullback_watch || {};
    const young = pb.leaderlab_young && Array.isArray(pb.leaderlab_young.picks) ? pb.leaderlab_young.picks : [];
    young.forEach((p, idx) => push({
      code: p.code,
      name: p.name || p.code,
      rule: 'pullback_young',
      groupKey: 'young',
      groupLabel: '路线二·回调早修 #' + (idx + 1),
      rank: idx + 1,
      stopRef: p.stop_ref_atr,
      flags: [],
    }));

    const dh = pb.dh || {};
    (Array.isArray(dh.D) ? dh.D : []).slice(0, 5).forEach(s => push({
      code: s.code,
      name: s.name || s.code,
      rule: 'pullback_dh',
      groupKey: 'dh_d',
      groupLabel: '路线二·D反包',
      rank: 0,
      flags: [],
    }));
    (Array.isArray(dh.H) ? dh.H : []).slice(0, 5).forEach(s => push({
      code: s.code,
      name: s.name || s.code,
      rule: 'pullback_dh',
      groupKey: 'dh_h',
      groupLabel: '路线二·H辨识度',
      rank: 0,
      flags: [],
    }));
    return out;
  }

  function collectLhb(st, includeRisk) {
    if (!st || typeof st !== 'object') return [];
    const out = [];
    const seen = new Set();
    const push = (row) => {
      const c = bareCode(row.code);
      if (!c || seen.has(c)) return;
      seen.add(c);
      out.push({ ...row, code: c });
    };
    (Array.isArray(st.picks) ? st.picks : []).forEach((it, idx) => {
      const gLbl = it.caitian_combo
        ? '★ 彩田合体'
        : (it.track === '彩田系单核重仓主导' ? '★ 彩田单核' : ('纯买精选 #' + (idx + 1)));
      const boostTags = [];
      if (it.caitian_sweet_spot) boostTags.push('★<15元甜点');
      if (it.eb_positive) boostTags.push('EB正期望');
      push({
        code: it.code,
        name: it.name || it.code,
        rule: 'lhb_pick',
        groupKey: 'lhb_pick',
        groupLabel: gLbl,
        caitianMode: it.caitian_mode || null,
        rank: idx + 1,
        net: it.net,
        tag: it.tag || '',
        boostTags,
        flags: [],
      });
    });
    (Array.isArray(st.hold_green) ? st.hold_green : []).slice(0, 12).forEach((it) => push({
      code: it.code,
      name: it.name || it.code,
      rule: 'lhb_green',
      groupKey: 'lhb_green',
      groupLabel: '绿灯锁仓',
      rank: 0,
      net: it.net,
      tag: it.tag || '',
      flags: [],
    }));
    if (includeRisk || out.length === 0) {
      (Array.isArray(st.caution_orange) ? st.caution_orange : []).slice(0, 6).forEach((it) => push({
        code: it.code,
        name: it.name || it.code,
        rule: 'lhb_risk',
        groupKey: 'lhb_orange',
        groupLabel: it.caitian_exit ? '橙灯·彩田清仓' : '橙灯谨慎',
        rank: 0,
        net: it.net,
        tag: it.tag || '',
        flags: ['仅持仓风控'],
      }));
      (Array.isArray(st.escape_red) ? st.escape_red : []).slice(0, 4).forEach((it) => push({
        code: it.code,
        name: it.name || it.code,
        rule: 'lhb_risk',
        groupKey: 'lhb_red',
        groupLabel: '红灯避雷',
        rank: 0,
        net: it.net,
        tag: it.tag || '',
        flags: ['散户接盘'],
      }));
    }
    return out;
  }

  function renderPanel(cfg) {
    const scope = cfg.scope === 'lhb' ? 'lhb' : 'leaders';
    const title = scope === 'lhb' ? '龙虎榜 09:25 实时竞价筛选' : '龙头双轨 09:25 实时竞价筛选';
    const items = Array.isArray(cfg.items) ? cfg.items : [];
    const quotes = cfg.quotes || {};
    const regime = cfg.regime || null;
    const regimeBlocked = Boolean(regime && regime.block_entry);
    const accelMode = cfg.accelMode === 'win' ? 'win' : 'x2';
    const onlyPass = Boolean(cfg.onlyPass);
    const loading = Boolean(cfg.loading);
    const errorMsg = cfg.errorMsg || '';
    const sourceLabel = cfg.sourceLabel || '';
    const autoOn = Boolean(cfg.autoRefresh);
    const signalAsof = String(cfg.signalAsof || '');
    const intraday5mMap = cfg.intraday5mMap || null;
    const sIgnitionWatches = Array.isArray(cfg.sIgnitionWatches) ? cfg.sIgnitionWatches : [];

    const evaluated = items
      .map(it => evaluate(it, quotes[toPrefixedCode(it.code)], { signalAsof, regimeBlocked, accelMode, intraday5mMap }))
      .sort((a, b) => (STATUS_ORDER[a.status] ?? 99) - (STATUS_ORDER[b.status] ?? 99));

    const counts = { pass: 0, watch: 0, blocked: 0, oneword: 0, reject: 0, waiting: 0 };
    evaluated.forEach(r => {
      if (r.status === 'pass') counts.pass += 1;
      else if (r.status === 'watch') counts.watch += 1;
      else if (r.status === 'blocked') counts.blocked += 1;
      else if (r.status === 'oneword' || r.status === 'overheat') counts.oneword += 1;
      else if (r.status === 'reject' || r.status === 'risk_down') counts.reject += 1;
      else counts.waiting += 1;
    });

    const visible = onlyPass
      ? evaluated.filter(r => r.status === 'pass' || r.status === 'watch' || r.status === 'blocked')
      : evaluated;

    const latestStamp = evaluated.reduce((acc, r) => {
      if (r.quoteDate && r.quoteTime) {
        const s = r.quoteDate + ' ' + r.quoteTime;
        return s > acc ? s : acc;
      }
      return acc;
    }, '');

    const modeSwitcher = scope === 'leaders'
      ? '<div class="ag-modes" role="group" aria-label="连板竞价口径">' +
        '<button type="button" class="ag-mode" data-ag-mode="x2" aria-pressed="' + (accelMode === 'x2') + '">L-R8 骑板版（+2%~+6%）</button>' +
        '<button type="button" class="ag-mode" data-ag-mode="win" aria-pressed="' + (accelMode === 'win') + '">唯一龙头溢价版（#1 · +3%~+8%）</button>' +
        '</div>'
      : '';

    const earlyBrake = Boolean(scope === 'leaders' && !regimeBlocked && regime && regime.early_brake);
    const g1Alert = regimeBlocked
      ? '<p class="ag-g1-warn" role="alert"><strong>G1 退潮硬停手已触发</strong>：' + esc(regime.reason || '市场处于退潮阶段') + '——即使下方标的开盘落入区间，也自动改标为「退潮停手（禁开）」，仅作盘面观测。</p>'
      : earlyBrake
        ? '<p class="ag-g1-warn" role="status"><strong>打板退潮早刹预警</strong>：' + esc(regime.early_brake_reason || '全市场炸板率 ≥ 40%') + '——实证炸板率偏高期连板接力期望下滑，建议缩小仓位或优先看「效用高确信 + 低振幅干净板」核心。</p>'
        : '';

    const noBuyPoolNote = scope === 'lhb' && !items.some(it => it.rule === 'lhb_pick' || it.rule === 'lhb_green')
      ? '<p class="ag-note">今日龙虎榜纯买精选与绿灯锁仓均为 <b>0 只</b>（无开仓候选），下方自动切换为橙/红灯高危标的 09:25 持仓风控监控。</p>'
      : '';
    const sIgnitionNote = scope === 'leaders' && !regimeBlocked && sIgnitionWatches.length
      ? '<p class="ag-note" data-ag-s5-ignition><strong>09:40 首板池（S5）站稳 VWAP 点火观察</strong>：' +
        sIgnitionWatches.map(w =>
          '<a class="ag-stock" href="stock.html?code=' + encodeURIComponent(w.code) + '">' + esc(w.name) + ' <small>' + esc(w.code) + '</small></a>' +
          '（' + esc(w.label_0940 || '09:40 站稳VWAP观察') + (finite(w.am10_ret_pct) ? ' · 09:40 ' + fmtPct(w.am10_ret_pct) : '') + '）'
        ).join('、') +
        ' <span class="ag-muted">— 2025–2026 放量期胜率 55.0% / PF 1.89，2021–2024 缩量期未过检验，仅作前瞻观察</span></p>'
      : '';

    const rowsHtml = !items.length
      ? '<p class="ag-empty">当前信号日无可筛候选标的。</p>'
      : !visible.length
        ? '<p class="ag-empty">当前没有通过 09:25 竞价门控的标的（可取消“仅看通过/观察”查看淘汰原因）。</p>'
        : '<div class="ag-scroll"><table class="ag-table"><thead><tr>' +
          '<th>标的</th><th>来源路线</th><th class="r">09:25 开盘</th><th class="r">最新现价</th><th>门控判读</th><th>纪律与风控</th>' +
          '</tr></thead><tbody>' + visible.map(r => {
            const boostHtml = Array.isArray(r.boostTags) && r.boostTags.length
              ? ' ' + r.boostTags.map(b => '<span class="ag-chip pass">' + esc(b) + '</span>').join(' ')
              : '';
            const flagHtml = Array.isArray(r.flags) && r.flags.length
              ? ' ' + r.flags.map(f => '<span class="ag-chip warn">' + esc(f) + '</span>').join(' ')
              : '';
            const openCell = r.openPct != null
              ? '<b>' + fmtPx(r.open) + '</b> <span class="' + fmtTone(r.openPct) + '">' + fmtPct(r.openPct) + '</span>'
              : '<span class="ag-muted">—</span>';
            const liveCell = r.price != null
              ? fmtPx(r.price) + ' <span class="' + fmtTone(r.livePct) + '">' + fmtPct(r.livePct) + '</span>'
              : '<span class="ag-muted">—</span>';
            return '<tr class="ag-row is-' + esc(r.status) + '">' +
              '<td><a class="ag-stock" href="stock.html?code=' + encodeURIComponent(r.code) + '">' + esc(r.name) + ' <small>' + esc(r.code) + '</small></a></td>' +
              '<td><span class="ag-group">' + esc(r.groupLabel) + '</span>' + boostHtml + flagHtml + '</td>' +
              '<td class="r">' + openCell + '</td>' +
              '<td class="r">' + liveCell + '</td>' +
              '<td><span class="ag-badge tone-' + esc(r.tone) + '">' + esc(r.label) + '</span></td>' +
              '<td class="ag-detail">' + esc(r.detail || r.ruleHint || '') + '</td>' +
              '</tr>';
          }).join('') + '</tbody></table></div>';

    const ruleSummary = scope === 'lhb'
      ? '实证纪律：彩田系（<25元非ST主板）按信号日形态分流——涨停主升板认 -2%～+6.5%、非板吸筹/黄金坑认 -6%～+3.5%（T+2 截亏、浮盈半仓博 T+5）；普通纯买/绿灯锁仓仍须 +2%～+7% 走强确认；非买入建议。'
      : '实证纪律：路线一连板只看高开走强（L-R8 +2%~+6% 骑板 / 唯一龙头第1名 +3%~+8% E7 落袋；不在 T+2 早盘核按钮割肉），路线二回调只看低开早修（-4.5%~0% + 09:40 站回 VWAP）；非买入建议。';

    return '<section class="ag-panel" data-ag-scope="' + scope + '" aria-label="' + title + '">' +
      '<header class="ag-head">' +
      '<div class="ag-title-wrap"><h4>' + title + '</h4>' +
      '<span class="ag-meta">' +
      (signalAsof ? '信号日 ' + esc(signalAsof) : '') +
      (latestStamp ? ' · 行情 ' + esc(latestStamp) : '') +
      (sourceLabel ? ' · ' + esc(sourceLabel) : '') +
      '</span></div>' +
      '<div class="ag-actions">' +
      '<label class="ag-check"><input type="checkbox" data-ag-only' + (onlyPass ? ' checked' : '') + '> 仅看通过/观察</label>' +
      '<label class="ag-check"><input type="checkbox" data-ag-auto' + (autoOn ? ' checked' : '') + '> 30s自动刷</label>' +
      '<button type="button" class="ag-btn" data-ag-refresh' + (loading ? ' disabled' : '') + '>' + (loading ? '拉取中…' : '刷新实时竞价') + '</button>' +
      '</div></header>' +
      modeSwitcher +
      '<div class="ag-pills">' +
      '<span class="ag-pill tone-pass">竞价通过 ' + counts.pass + '</span>' +
      (counts.watch ? '<span class="ag-pill tone-cool">观察 ' + counts.watch + '</span>' : '') +
      (counts.blocked ? '<span class="ag-pill tone-danger">退潮拦截 ' + counts.blocked + '</span>' : '') +
      '<span class="ag-pill tone-warn">一字/过热 ' + counts.oneword + '</span>' +
      '<span class="ag-pill tone-plain">淘汰/警示 ' + counts.reject + '</span>' +
      (counts.waiting ? '<span class="ag-pill tone-plain">待竞价 ' + counts.waiting + '</span>' : '') +
      '</div>' +
      g1Alert +
      noBuyPoolNote +
      sIgnitionNote +
      (errorMsg ? '<p class="ag-err" role="status">' + esc(errorMsg) + '</p>' : '') +
      rowsHtml +
      '<p class="ag-foot">' + ruleSummary + '</p>' +
      '</section>';
  }

  function intraday5mToMap(doc, signalAsof) {
    if (!doc || doc.schema !== 'intraday_5m_gate.v1') return null;
    if (signalAsof && doc.trade_date && doc.trade_date <= signalAsof) return null;
    const rows = Array.isArray(doc.items) ? doc.items : [];
    const byTrackCode = {};
    const sIgnitionWatches = [];
    rows.forEach(r => {
      const c = bareCode(r && r.code);
      const track = String((r && r.track) || '');
      if (!c || !track) return;
      byTrackCode[track + ':' + c] = r;
      if (track === 'first_board_s' && r.status_0940 === 'watch_0940') {
        sIgnitionWatches.push({ ...r, code: c, name: r.name || c });
      }
    });
    return { byTrackCode, sIgnitionWatches, tradeDate: doc.trade_date };
  }

  function archiveQuotesToMap(archive, scope, signalAsof) {
    if (!archive || archive.schema !== 'auction_gate.v1') return null;
    if (signalAsof && archive.trade_date && archive.trade_date <= signalAsof) return null;
    const rows = Array.isArray(archive[scope]) ? archive[scope] : [];
    const map = {};
    rows.forEach(r => {
      const pref = toPrefixedCode(r.code);
      if (!pref || !finite(r.open) || !finite(r.prev_close)) return;
      map[pref] = {
        open: r.open,
        prev_close: r.prev_close,
        price: finite(r.price) ? r.price : r.open,
        pct: finite(r.live_pct) ? r.live_pct : r.open_pct,
        time: String(r.quote_time || ((archive.trade_date || '').replace(/-/g, '') + '092600')),
      };
    });
    return Object.keys(map).length ? { quotes: map, tradeDate: archive.trade_date, recordedAt: archive.recorded_at } : null;
  }

  async function fetchQuotesBatched(api, codes) {
    const unique = [...new Set(codes.map(toPrefixedCode).filter(Boolean))];
    if (!unique.length || !api || typeof api.quote !== 'function') return { quotes: {}, missing: [] };
    const quotes = {};
    const missing = [];
    for (let i = 0; i < unique.length; i += 50) {
      const chunk = unique.slice(i, i + 50);
      const res = await api.quote(chunk);
      Object.assign(quotes, (res && res.quotes) || {});
      if (res && Array.isArray(res.missing)) missing.push(...res.missing);
    }
    return { quotes, missing };
  }

  const STATE_CACHE = new WeakMap();
  const SCOPE_CACHE = Object.create(null);

  function resetCache() {
    Object.keys(SCOPE_CACHE).forEach(k => { delete SCOPE_CACHE[k]; });
  }

  function mountScope(host, api, cfg) {
    if (!host) return null;
    const prev = STATE_CACHE.get(host);
    if (prev && prev.timer) {
      clearInterval(prev.timer);
      prev.timer = null;
    }
    const memo = SCOPE_CACHE[cfg.scope];
    const sameMemo = Boolean(memo && memo.signalAsof === (cfg.signalAsof || ''));
    const seed = prev || (sameMemo ? memo : null);

    const state = {
      scope: cfg.scope,
      signalAsof: cfg.signalAsof || '',
      regime: cfg.regime || (sameMemo ? memo.regime : null),
      items: cfg.items || [],
      quotes: (seed && seed.signalAsof === (cfg.signalAsof || '') && seed.quotes) ? seed.quotes : {},
      intraday5mMap: (seed && seed.signalAsof === (cfg.signalAsof || '') && seed.intraday5mMap) ? seed.intraday5mMap : null,
      sIgnitionWatches: (seed && seed.signalAsof === (cfg.signalAsof || '') && Array.isArray(seed.sIgnitionWatches)) ? seed.sIgnitionWatches : [],
      sourceLabel: (seed && seed.signalAsof === (cfg.signalAsof || '') && seed.sourceLabel) ? seed.sourceLabel : '准备拉取实时竞价',
      accelMode: (seed && seed.accelMode) || 'x2',
      onlyPass: Boolean(seed && seed.onlyPass),
      autoRefresh: seed ? Boolean(seed.autoRefresh) : isMorningAuctionWindow(),
      lastFetchedAt: (seed && seed.lastFetchedAt) || 0,
      loading: false,
      errorMsg: '',
      timer: null,
      seq: 0,
    };

    const persistMemo = () => {
      SCOPE_CACHE[state.scope] = {
        signalAsof: state.signalAsof,
        regime: state.regime,
        quotes: state.quotes,
        intraday5mMap: state.intraday5mMap,
        sIgnitionWatches: state.sIgnitionWatches,
        sourceLabel: state.sourceLabel,
        accelMode: state.accelMode,
        onlyPass: state.onlyPass,
        autoRefresh: state.autoRefresh,
        lastFetchedAt: state.lastFetchedAt,
      };
    };

    const draw = () => {
      if (!host.isConnected && typeof document !== 'undefined') {
        if (state.timer) { clearInterval(state.timer); state.timer = null; }
        return;
      }
      persistMemo();
      host.innerHTML = renderPanel(state);
    };

    const syncTimer = () => {
      if (state.timer) { clearInterval(state.timer); state.timer = null; }
      if (state.autoRefresh && typeof setInterval === 'function') {
        state.timer = setInterval(() => {
          if (typeof document !== 'undefined' && (!host.isConnected || document.hidden)) return;
          refresh();
        }, 30_000);
      }
    };

    async function refresh() {
      const mySeq = ++state.seq;
      state.loading = true;
      state.errorMsg = '';
      draw();
      const codes = state.items.map(it => it.code);
      if (state.scope === 'leaders' && api && typeof api.fetchResult === 'function') {
        api.fetchResult('market/intraday_5m_latest.json').then(m5Res => {
          const parsed = intraday5mToMap(m5Res && m5Res.data, state.signalAsof);
          if (parsed && mySeq === state.seq) {
            state.intraday5mMap = parsed.byTrackCode;
            state.sIgnitionWatches = parsed.sIgnitionWatches;
            draw();
          }
        }).catch(() => {});
      }
      try {
        const res = await fetchQuotesBatched(api, codes);
        if (mySeq !== state.seq) return;
        if (Object.keys(res.quotes).length) {
          state.quotes = res.quotes;
          state.sourceLabel = '腾讯实时直连';
          state.lastFetchedAt = Date.now();
          state.loading = false;
          draw();
          return;
        }
        throw new Error('empty_quotes');
      } catch (_) {
        if (mySeq !== state.seq) return;
        // Fallback to backend 09:26 archive if available
        let usedArchive = false;
        if (api && typeof api.fetchResult === 'function') {
          try {
            const arch = await api.fetchResult('market/auction_gate_latest.json');
            const mapped = archiveQuotesToMap(arch && arch.data, state.scope, state.signalAsof);
            if (mapped && mySeq === state.seq) {
              state.quotes = mapped.quotes;
              state.sourceLabel = '后端 09:26 存档兜底';
              state.lastFetchedAt = Date.now();
              usedArchive = true;
            }
          } catch (_) { /* ignore fallback failure */ }
        }
        if (mySeq !== state.seq) return;
        if (!usedArchive) {
          state.errorMsg = '实时行情接口暂时不可用，请稍后点击“刷新实时竞价”重试。';
          state.sourceLabel = '行情未连通';
        }
        state.loading = false;
        draw();
      }
    }

    if (!host._agBound) {
      host._agBound = true;
      host.addEventListener('click', (e) => {
        const cur = STATE_CACHE.get(host);
        if (!cur) return;
        if (e.target.closest('[data-ag-refresh]')) {
          cur.refresh();
          return;
        }
        const modeBtn = e.target.closest('[data-ag-mode]');
        if (modeBtn) {
          cur.accelMode = modeBtn.dataset.agMode === 'win' ? 'win' : 'x2';
          cur.draw();
        }
      });
      host.addEventListener('change', (e) => {
        const cur = STATE_CACHE.get(host);
        if (!cur) return;
        if (e.target.matches('[data-ag-only]')) {
          cur.onlyPass = Boolean(e.target.checked);
          cur.draw();
        } else if (e.target.matches('[data-ag-auto]')) {
          cur.autoRefresh = Boolean(e.target.checked);
          cur.syncTimer();
          cur.draw();
        }
      });
    }

    state.draw = draw;
    state.refresh = refresh;
    state.syncTimer = syncTimer;
    STATE_CACHE.set(host, state);
    draw();
    syncTimer();
    const freshEnough = Object.keys(state.quotes).length > 0 && (Date.now() - state.lastFetchedAt < 25_000);
    if (state.items.length && !freshEnough) {
      refresh();
    }
    return state;
  }

  function mountLeaders(host, dailyReviewData, api) {
    if (!host || !dailyReviewData) return null;
    const items = collectLeaders(dailyReviewData);
    return mountScope(host, api, {
      scope: 'leaders',
      signalAsof: dailyReviewData.asof || '',
      regime: dailyReviewData.market_regime || null,
      items,
    });
  }

  function mountLhb(host, lhbData, api, opts) {
    if (!host || !lhbData || !lhbData.strategy) return null;
    const items = collectLhb(lhbData.strategy, false);
    const signalAsof = lhbData.asof || lhbData.trade_date || '';
    const st = mountScope(host, api, {
      scope: 'lhb',
      signalAsof,
      regime: (opts && opts.regime) || null,
      items,
    });
    // Also fetch latest market_regime from daily_review if caller did not pass it
    if (st && !(opts && opts.regime) && api && typeof api.fetchResult === 'function') {
      api.fetchResult('market/daily_review_latest.json').then(res => {
        const reg = res && res.data && res.data.market_regime;
        if (reg && st === STATE_CACHE.get(host)) {
          st.regime = reg;
          st.draw();
        }
      }).catch(() => {});
    }
    return st;
  }

  const exported = {
    bareCode,
    toPrefixedCode,
    boardLimitPct,
    parseQuoteDateTime,
    isMorningAuctionWindow,
    evaluate,
    collectLeaders,
    collectLhb,
    renderPanel,
    intraday5mToMap,
    archiveQuotesToMap,
    mountLeaders,
    mountLhb,
    resetCache,
  };

  if (typeof module !== 'undefined') module.exports = exported;
  if (typeof window !== 'undefined') G.AuctionGate = exported;
})(typeof window !== 'undefined' ? window : globalThis);
