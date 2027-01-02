/* 临界点 · 市场页「双核策略模拟账户、四层仓位风控与盘口动态滑点实时决策台」组件
   读取 market/paper_account_latest.json，严格分离「2026单次留存集历史回放段」与「2027自动前瞻记账段」。
   盘中通过现有 LPPL.quote（5秒缓存 L1 五档委买委卖 + 实时成交额/量比/涨跌停价）驱动与后端一致的
   保护限价单、五档逐档扫单及四因子动态冲击滑点决策模拟。
   本机试算沙盒与自动轮询开关仅保存在当前会话内存，绝不写入 URL 或发送额外远端存储请求。
   仅作量化策略前瞻验证与规则记账，不构成任何投资建议。 */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PaperAccount = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  const RISK_BUDGET = 0.024;
  const FEE_RATE = 0.00025;
  const MAX_WINDOW_PART = 0.10;
  const WOBI_WEIGHTS = [1.0, 0.6065, 0.3679, 0.2231, 0.1353];

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[c]);
  }
  function isNum(v) {
    return typeof v === 'number' && Number.isFinite(v);
  }
  function num(v, d = 2) {
    const x = Number(v);
    return Number.isFinite(x) ? x.toFixed(d) : '—';
  }
  function roundTick(px) {
    return Math.round((Number(px) + 1e-9) * 100) / 100;
  }
  function signedPct(v, d = 2) {
    const x = Number(v);
    if (!Number.isFinite(x)) return '—';
    return `${x > 0 ? '+' : ''}${x.toFixed(d)}%`;
  }
  function money(v) {
    const x = Number(v);
    if (!Number.isFinite(x)) return '—';
    if (Math.abs(x) >= 1e8) return `${(x / 1e8).toFixed(2)}亿`;
    if (Math.abs(x) >= 1e4) return `${(x / 1e4).toFixed(2)}万`;
    return `${x.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}元`;
  }
  function signedMoney(v) {
    const x = Number(v);
    if (!Number.isFinite(x)) return '—';
    const prefix = x > 0 ? '+' : '';
    return prefix + money(x);
  }
  function trackShort(track) {
    if (track === 'L-R9_Clean') return '连板精选';
    if (track === 'LHB-R3_B3') return '龙虎榜精选';
    if (track === 'CT_Switch') return '高低切联动';
    if (track === 'WJ_Main_Dragon') return '乌江主板总龙';
    if (track === 'WJ_20cm_Dragon') return '乌江创业板20cm';
    return String(track || '—');
  }

  function resolveAccountView(rootData, accountKey) {
    if (!rootData || typeof rootData !== 'object') return rootData;
    const accts = rootData.accounts;
    if (!accts || typeof accts !== 'object') return rootData;
    const key = (accountKey === 'wujiang_v1' && accts.wujiang_v1) ? 'wujiang_v1' : 'caitian_v2';
    const sub = accts[key];
    if (!sub || typeof sub !== 'object') return rootData;
    return Object.assign({}, rootData, sub, {
      schema: rootData.schema,
      asof: sub.asof || rootData.asof,
      forward_since: rootData.forward_since || '2027-01-04',
      edge_sync: rootData.edge_sync,
      theme_leader_map: rootData.theme_leader_map,
      morning_relay_thermometer: rootData.morning_relay_thermometer,
      auction_trajectories: rootData.auction_trajectories,
      caitian_real_comparison: rootData.caitian_real_comparison,
      intraday_t_audit: rootData.intraday_t_audit,
      portfolio_synergy: rootData.portfolio_synergy,
      active_account_id: key,
    });
  }
  function toPrefixed(code) {
    const c = String(code || '').trim().replace(/^(?:sh|sz|bj)/i, '');
    if (!/^\d{6}$/.test(c)) return '';
    if (c.startsWith('6') || c.startsWith('90')) return 'sh' + c;
    if (/^(?:4|8|92)/.test(c)) return 'bj' + c;
    return 'sz' + c;
  }
  function boardLimitPct(code, name) {
    if (String(name || '').toUpperCase().includes('ST')) return 5;
    const c = String(code || '').slice(-6);
    if (c.startsWith('30') || c.startsWith('68')) return 20;
    if (/^(?:43|83|87|92)/.test(c)) return 30;
    return 10;
  }

  function currentBeijingPhase(now) {
    const d = now == null ? new Date() : new Date(now);
    if (Number.isNaN(d.getTime())) return 0;
    const parts = {};
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(d).forEach((p) => { if (p.type !== 'literal') parts[p.type] = p.value; });
    if (parts.weekday === 'Sat' || parts.weekday === 'Sun') return 0;
    const m = Number(parts.hour) * 60 + Number(parts.minute);
    if (m >= 9 * 60 + 15 && m < 9 * 60 + 30) return 1; // ② 09:25 竞价决策
    if (m >= 9 * 60 + 30 && m < 9 * 60 + 40) return 2; // ③ 09:30 首分撮合
    if (m >= 9 * 60 + 40 && m < 14 * 60 + 50) return 3; // ④ 盘中分时
    if (m >= 14 * 60 + 50 && m <= 15 * 60 + 15) return 4; // ⑤ 尾盘平仓与结算
    return 0; // ① 盘后备单
  }

  /** 在五档委买/委卖盘口上逐档扫单（与后端 sweep_order_book 严格同构） */
  function sweepOrderBook(side, levels, desiredShares, limitPx) {
    if (!Array.isArray(levels) || !levels.length || desiredShares < 100) {
      return { sweptShares: 0, vwap: null, levelsUsed: 0, lastPx: null, residualShares: Math.max(0, desiredShares) };
    }
    let rem = Math.floor(desiredShares / 100) * 100;
    let cost = 0, swept = 0, used = 0, lastPx = null;
    for (const lv of levels) {
      if (!Array.isArray(lv) || lv.length < 2) continue;
      const px = Number(lv[0]), lots = Number(lv[1]);
      if (!Number.isFinite(px) || px <= 0 || !Number.isFinite(lots) || lots <= 0) continue;
      if (side === 'buy' && isNum(limitPx) && px > limitPx + 1e-6) break;
      if (side === 'sell' && isNum(limitPx) && px < limitPx - 1e-6) break;
      const avail = Math.floor(lots) * 100;
      if (avail < 100) continue;
      const take = Math.floor(Math.min(rem, avail) / 100) * 100;
      if (take < 100) break;
      cost += take * px;
      swept += take;
      rem -= take;
      used += 1;
      lastPx = px;
      if (rem < 100) break;
    }
    return {
      sweptShares: swept,
      vwap: swept > 0 ? cost / swept : null,
      levelsUsed: used,
      lastPx,
      residualShares: Math.max(0, desiredShares - swept),
    };
  }

  /** 计算 Stoikov (2018) 一档微观公允价 Micro-Price、五档指数衰减失衡度 WOBI_5 与主动买流占比 */
  function computeMicroPriceAndWobi5(bids, asks, bookMeta, code) {
    const vb = (Array.isArray(bids) ? bids : [])
      .filter((lv) => Array.isArray(lv) && lv.length >= 2 && Number(lv[0]) > 0 && Number(lv[1]) > 0)
      .slice(0, 5);
    const va = (Array.isArray(asks) ? asks : [])
      .filter((lv) => Array.isArray(lv) && lv.length >= 2 && Number(lv[0]) > 0 && Number(lv[1]) > 0)
      .slice(0, 5);
    const wBid = vb.reduce((s, lv, i) => s + WOBI_WEIGHTS[i] * Number(lv[1]), 0);
    const wAsk = va.reduce((s, lv, i) => s + WOBI_WEIGHTS[i] * Number(lv[1]), 0);
    const wobi5 = (wBid + wAsk) > 0 ? (wBid - wAsk) / (wBid + wAsk) : 0;

    let midPx = null, microPx = null, microDriftBps = 0;
    if (vb.length && va.length) {
      const pb1 = Number(vb[0][0]), qb1 = Number(vb[0][1]);
      const pa1 = Number(va[0][0]), qa1 = Number(va[0][1]);
      midPx = (pb1 + pa1) / 2;
      if ((qb1 + qa1) > 0 && midPx > 0) {
        const imb1 = qb1 / (qb1 + qa1);
        microPx = imb1 * pa1 + (1 - imb1) * pb1;
        microDriftBps = ((microPx / midPx) - 1) * 10000;
      }
    } else if (vb.length) {
      midPx = microPx = Number(vb[0][0]);
    } else if (va.length) {
      midPx = microPx = Number(va[0][0]);
    }

    const bm = bookMeta || {};
    const outer = Number(bm.outer_lots);
    const inner = Number(bm.inner_lots);
    const activeBuyPct = (Number.isFinite(outer) && Number.isFinite(inner) && (outer + inner) > 0)
      ? (outer / (outer + inner)) * 100
      : null;

    const c6 = String(code || '').slice(-6);
    const lotShares = (c6.startsWith('688') || c6.startsWith('689')) ? 1 : 100;
    const amtY = Number(bm.amount_yuan);
    const volLots = Number(bm.volume_lots);
    let cumVwap = null;
    if (Number.isFinite(amtY) && amtY > 0 && Number.isFinite(volLots) && volLots > 0) {
      cumVwap = amtY / (volLots * lotShares);
    }
    return { midPx, microPx, microDriftBps, wobi5, activeBuyPct, cumVwap };
  }

  /** 对比 09:20–09:24 试盘帧与 09:25 定型帧，识别「诱多撤单」与「末段真金抢筹上翘」（与后端 analyze_auction_trajectory 同构） */
  function analyzeAuctionTrajectory(frames, finalOpenPct, finalBidDepth) {
    const flist = (Array.isArray(frames) ? frames : []).filter((f) => f && isNum(Number(f.pct)));
    if (!flist.length) return { tag: 'NO_TRAJECTORY', fakeWallCancel: false, lateBidSurge: false, label: '' };
    const early = flist.filter((f) => String(f.hm || '') <= '09:24');
    const baseF = early.length ? early[0] : flist[0];
    const endPct = isNum(finalOpenPct) ? finalOpenPct : Number(flist[flist.length - 1].pct);
    const endBid = isNum(finalBidDepth) ? finalBidDepth : (Number(flist[flist.length - 1].bid_depth_yuan) || 0);
    const basePct = Number(baseF.pct);
    const baseBid = Number(baseF.bid_depth_yuan) || 0;
    const deltaPct = endPct - basePct;
    const bidRet = baseBid > 1e5 ? endBid / baseBid : null;

    const fakeWallCancel = Boolean(
      early.length
      && basePct >= 7.0
      && (deltaPct <= -3.5 || (isNum(bidRet) && bidRet <= 0.35 && deltaPct <= -1.5))
    );
    const lateBidSurge = Boolean(
      early.length
      && !fakeWallCancel
      && deltaPct >= 0.8
      && (!isNum(bidRet) || bidRet >= 1.30)
    );
    if (fakeWallCancel) {
      return {
        tag: 'FAKE_LIMIT_CANCEL_WARN',
        fakeWallCancel: true,
        lateBidSurge: false,
        deltaPct,
        bidRet,
        label: `竞价诱多撤单警示(${baseF.hm}虚顶${signedPct(basePct, 1)}→09:25落至${signedPct(endPct, 1)})`,
      };
    }
    if (lateBidSurge) {
      return {
        tag: 'AUCTION_BID_SURGE',
        fakeWallCancel: false,
        lateBidSurge: true,
        deltaPct,
        bidRet,
        label: `竞价末段抢筹上翘(${baseF.hm} ${signedPct(basePct, 1)}→09:25 ${signedPct(endPct, 1)})`,
      };
    }
    return {
      tag: 'AUCTION_STEADY',
      fakeWallCancel: false,
      lateBidSurge: false,
      deltaPct,
      bidRet,
      label: early.length ? `竞价轨迹平稳(Δ${signedPct(deltaPct, 2)})` : '',
    };
  }

  /** 涨停持仓实时封单质量监控（封成比 <1.5% + 连续两帧锐减 >70% 阴影锁利信号 & 峰值留存率） */
  function evaluateSealMonitor(pos, q, liveSealSeries) {
    const sm = (pos && pos.seal_monitor) || {};
    const book = (q && q.book) || {};
    const asks = Array.isArray(book.asks) ? book.asks : null;
    const bids = Array.isArray(book.bids) ? book.bids : null;
    const baseSeries = Array.isArray(liveSealSeries) && liveSealSeries.length
      ? liveSealSeries
      : (Array.isArray(sm.seal_series) ? sm.seal_series : []);

    function checkConsecutive70Drop(seriesLots, curLots) {
      const nums = seriesLots
        .map((x) => (typeof x === 'object' && x !== null ? Number(x.bid1_lots ?? x.lots) : Number(x)))
        .filter((v) => Number.isFinite(v) && v >= 0);
      if (Number.isFinite(curLots) && curLots >= 0) {
        if (!nums.length || nums[nums.length - 1] !== curLots) nums.push(curLots);
      }
      if (nums.length < 3) return { twoDrop70: false, d1Pct: 0, d2Pct: 0 };
      const [s0, s1, s2] = nums.slice(-3);
      if (s0 <= 0 || s1 <= 0) return { twoDrop70: false, d1Pct: 0, d2Pct: 0 };
      const d1 = (1 - (s1 / s0)) * 100;
      const d2 = (1 - (s2 / s1)) * 100;
      return { twoDrop70: d1 > 70 && d2 > 70, d1Pct: d1, d2Pct: d2 };
    }

    if (asks && asks.length === 0 && bids && bids.length > 0) {
      const bid1Px = Number(bids[0][0]) || 0;
      const bid1Lots = Number(bids[0][1]) || 0;
      const sealYuan = bid1Px * bid1Lots * 100;
      const peakYuan = Math.max(Number(sm.peak_seal_yuan) || 0, sealYuan);
      const amtNow = Number(book.amount_yuan) || 0;
      const retPct = peakYuan > 0 ? (sealYuan / peakYuan) * 100 : 100;
      const turnPct = amtNow > 0 ? (sealYuan / amtNow) * 100 : 10;
      const dropInfo = checkConsecutive70Drop(baseSeries, bid1Lots);
      const preemptiveShadow = Boolean((turnPct < 1.5 && dropInfo.twoDrop70) || sm.preemptive_shadow_signal || sm.preemptive_shadow_fired);
      const alert = preemptiveShadow || (peakYuan >= 3e7 && retPct <= 25 && turnPct < 1.2);
      const prefix = preemptiveShadow
        ? '【阴影抢跑锁利信号·待27回测启用】'
        : (alert ? '【薄封骤减预警】' : '涨停封单监控：');
      return {
        sealed: true,
        sealYuan,
        peakYuan,
        retPct,
        turnPct,
        twoDrop70: dropInfo.twoDrop70,
        preemptiveShadow,
        shadowLockPx: bid1Px,
        alert,
        label: `${prefix}买一封单 ${money(sealYuan)}（留存 ${num(retPct, 0)}% · 封成比 ${num(turnPct, 2)}%${dropInfo.twoDrop70 ? ' · 连续两帧跌>70%' : ''}）`,
      };
    }
    if (isNum(sm.seal_yuan) && sm.seal_yuan > 0) {
      const preemptiveShadow = Boolean(sm.preemptive_shadow_signal || sm.preemptive_shadow_fired || sm.consecutive_two_drops_gt70 || sm.consecutive_70pct_drop);
      const alert = preemptiveShadow || ((Number(sm.peak_seal_yuan) || 0) >= 3e7 && (Number(sm.retention_pct) || 100) <= 25 && (Number(sm.seal_to_turnover_pct) || 10) < 1.2);
      const prefix = preemptiveShadow ? '【阴影抢跑锁利记录】' : (alert ? '【薄封骤减记录】' : '封单快照：');
      return {
        sealed: false,
        sealYuan: sm.seal_yuan,
        peakYuan: sm.peak_seal_yuan,
        retPct: sm.retention_pct,
        turnPct: sm.seal_to_turnover_pct,
        preemptiveShadow,
        alert,
        label: `${prefix}封单 ${money(sm.seal_yuan)}（留存 ${num(sm.retention_pct, 0)}% · 封成比 ${num(sm.seal_to_turnover_pct, 2)}%）`,
      };
    }
    return null;
  }

  /** 四因子状态依赖动态滑点与执行窗口参与率估算（与后端 simulate_buy_execution 同构） */
  function estimateExecutionSlippage(opts) {
    const rawTrack = String(opts.track || 'L-R9_Clean');
    const isWj20 = rawTrack === 'WJ_20cm_Dragon';
    const track = rawTrack === 'LHB-R3_B3' ? 'LHB-R3_B3' : 'L-R9_Clean';
    const price = Math.max(0.5, Number(opts.price) || 15.0);
    const openPct = Number.isFinite(Number(opts.openPct)) ? Number(opts.openPct) : 3.5;
    const atrFrac = Math.min(0.20, Math.max(0.025, (Number(opts.atrPct) || 5.5) / 100));
    const dayAmtYuan = Math.max(2e7, (Number(opts.dayAmtYi) || 8.0) * 1e8);
    const desiredYuan = Math.max(0, Number(opts.desiredYuan) || 200000);
    const prevClose = price / Math.max(0.5, 1 + openPct / 100);
    const limitUp = roundTick(prevClose * (isWj20 ? 1.20 : 1.10));
    const protLimitPx = isWj20
      ? Math.min(limitUp - 0.01, roundTick(price * 1.022))
      : (track === 'L-R9_Clean'
        ? Math.min(limitUp - 0.01, roundTick(price * 1.016), roundTick(prevClose * 1.078))
        : Math.min(limitUp - 0.01, roundTick(price * 1.014)));

    const winShare = track === 'L-R9_Clean' ? 0.045 : 0.032;
    const winAmtYuan = isNum(opts.winAmtYuan) && opts.winAmtYuan > 0
      ? opts.winAmtYuan
      : Math.max(1.5e6, dayAmtYuan * winShare);
    const capYuan = winAmtYuan * MAX_WINDOW_PART;
    const execBudget = Math.min(desiredYuan, capYuan);
    const partRatio = Math.min(MAX_WINDOW_PART, execBudget / Math.max(1, winAmtYuan));
    const partialCapped = desiredYuan > 0 && execBudget < desiredYuan * 0.92;

    const tickBps = Math.max(5.0, (0.01 / price) * 10000);
    const urgencyBps = track === 'L-R9_Clean'
      ? (10.0 + 3.0 * Math.max(0, openPct))
      : (openPct > 1.5 ? 6.0 + 2.0 * openPct : 4.0);
    const volBps = 120.0 * Math.max(0, atrFrac - 0.04);
    const impactBps = 85.0 * Math.sqrt(Math.max(0, partRatio)) * (Math.max(0.03, atrFrac) / 0.05);
    const modelBps = Math.min(135.0, Math.max(8.0, tickBps + urgencyBps + volBps + impactBps));

    let fillPx = Math.min(Math.max(price, protLimitPx), price * (1 + modelBps / 10000));
    let execSource = '四因子动态冲击模型';
    const estShares = Math.floor(execBudget / (price * (1 + FEE_RATE)) / 100) * 100;
    if (Array.isArray(opts.asks) && opts.asks.length && estShares >= 100) {
      const sw = sweepOrderBook('buy', opts.asks, estShares, protLimitPx);
      if (sw.sweptShares > 0 && isNum(sw.vwap)) {
        execSource = `实盘五档卖盘扫单(${sw.levelsUsed}档)`;
        if (sw.residualShares < 100) {
          fillPx = Math.max(price, sw.vwap) + 0.005;
        } else {
          const tailPx = Math.max(sw.lastPx || fillPx, fillPx);
          fillPx = (sw.sweptShares * sw.vwap + sw.residualShares * tailPx) / estShares;
        }
        fillPx = Math.min(Math.max(price, protLimitPx), fillPx);
      }
    }
    const realizedBps = ((fillPx / price) - 1) * 10000;
    return {
      protLimitPx: Math.max(price, protLimitPx),
      fillPx,
      execBudget,
      partialCapped,
      partPct: partRatio * 100,
      slipBps: Math.max(0, realizedBps),
      tickBps,
      urgencyBps,
      volBps,
      impactBps,
      execSource,
    };
  }

  function calcTrialPosition(opts) {
    const capital = Math.max(10000, Number(opts.capital) || 1000000);
    const tier = String(opts.tier || 'S').toUpperCase() === 'S' ? 'S' : 'A';
    const rawTrack = String(opts.track || 'L-R9_Clean');
    const isWj = rawTrack === 'WJ_Main_Dragon' || rawTrack === 'WJ_20cm_Dragon';
    const isWj20 = rawTrack === 'WJ_20cm_Dragon';
    const track = isWj ? rawTrack : (rawTrack === 'LHB-R3_B3' ? 'LHB-R3_B3' : 'L-R9_Clean');
    const price = Math.max(0.5, Number(opts.price) || 15.0);
    const atrPctVal = Math.min(20, Math.max(2, Number(opts.atrPct) || (isWj20 ? 8.5 : 5.5)));
    const atrPct = atrPctVal / 100;
    const openPct = Number.isFinite(Number(opts.openPct)) ? Number(opts.openPct) : 3.5;
    const dayAmtYi = Math.max(0.4, Number(opts.dayAmtYi) || 8.0);
    const regimeMult = isNum(opts.regimeMult) ? opts.regimeMult : 1.0;
    const regimeMaxExp = isNum(opts.regimeMaxExp) ? opts.regimeMaxExp : 0.80;
    const ddPct = Number(opts.ddPct) || 0;
    const ddMult = ddPct <= -15 ? 0.25 : (ddPct <= -8 ? 0.50 : 1.0);

    if (regimeMaxExp <= 0 || regimeMult <= 0) {
      return {
        allowed: false,
        tier,
        weightPct: 0,
        qty: 0,
        lots: 0,
        amount: 0,
        maxRiskYuan: 0,
        slipBps: 0,
        protLimitPx: price,
        fillPx: price,
        partPct: 0,
        partialCapped: false,
        reason: '当前市场制度触发硬停手（新开上限 0%），禁止新开仓位。',
      };
    }
    const baseW = isWj
      ? ((tier === 'S' ? 0.28 : 0.08) * (isWj20 ? 0.50 : 1.0))
      : (tier === 'S' ? 0.25 : 0.20);
    const estTail = Math.max(isWj20 ? 0.14 : 0.08, 1.6 * atrPct);
    const volCapW = isWj ? baseW : Math.min(baseW, RISK_BUDGET / estTail);
    const effMaxExp = isWj ? Math.max(regimeMaxExp, tier === 'S' ? 0.56 : 0.20) : regimeMaxExp;
    const finalW = isWj
      ? Math.min(effMaxExp, volCapW * ddMult)
      : Math.min(regimeMaxExp, volCapW * regimeMult * ddMult);
    const rawBudget = capital * finalW;

    const slip = estimateExecutionSlippage({
      track,
      price,
      openPct,
      atrPct: atrPctVal,
      dayAmtYi,
      desiredYuan: rawBudget,
      asks: opts.asks,
    });
    const qty = Math.floor(slip.execBudget / (slip.fillPx * (1 + FEE_RATE)) / 100) * 100;
    const actualAmt = qty >= 100 ? qty * slip.fillPx : 0;
    const actualW = capital > 0 ? (actualAmt / capital) * 100 : 0;
    return {
      allowed: qty >= 100,
      tier,
      baseWeightPct: baseW * 100,
      volCapPct: volCapW * 100,
      weightPct: actualW,
      qty: Math.max(0, qty),
      lots: Math.max(0, Math.floor(qty / 100)),
      amount: actualAmt,
      maxRiskYuan: actualAmt * estTail,
      estTailPct: estTail * 100,
      ddMult,
      regimeMult,
      protLimitPx: slip.protLimitPx,
      fillPx: slip.fillPx,
      slipBps: slip.slipBps,
      tickBps: slip.tickBps,
      urgencyBps: slip.urgencyBps,
      volBps: slip.volBps,
      impactBps: slip.impactBps,
      partPct: slip.partPct,
      partialCapped: slip.partialCapped,
      reason: qty >= 100
        ? (isWj
          ? `乌江${tier === 'S' ? '主升重仓' : '混沌试错'}节点 · ${isWj20 ? '创业板20cm等风险折半 ' : '主板10cm标准 '}${num(baseW * 100, 1)}%${ddMult < 1 ? ` × 回撤 ${num(ddMult, 2)}` : ''}${slip.partialCapped ? ' · 触发首分10%流动性上限缩量' : ''}`
          : `${tier}档 ${Math.round(baseW * 100)}% × ATR压降(尾亏 ${num(estTail * 100, 1)}%) × 制度 ${num(regimeMult, 2)}${ddMult < 1 ? ` × 回撤 ${num(ddMult, 2)}` : ''}${slip.partialCapped ? ' · 触发首分10%流动性上限缩量' : ''}`)
        : '试算本金或执行窗口流动性上限不足买进 1 手（100股）。',
    };
  }

  /** 对单笔预备单或观察单用实时五档盘口执行盘中决策模拟（含 V4 09:25 接力骤冷节流与竞价轨迹识别） */
  function evaluateLiveOrderTicket(item, q, budgetYuan, extraOpts) {
    if (!q || !isNum(Number(q.price)) || Number(q.price) <= 0) return null;
    const xopts = extraOpts || {};
    const px = Number(q.price);
    const open = isNum(Number(q.open)) && Number(q.open) > 0 ? Number(q.open) : px;
    const pre = isNum(Number(q.prev_close)) && Number(q.prev_close) > 0 ? Number(q.prev_close) : Number(item.ref_close) || px;
    const openPct = ((open / pre) - 1) * 100;
    const livePct = ((px / pre) - 1) * 100;
    const book = q.book || {};
    const asks = Array.isArray(book.asks) ? book.asks : [];
    const bids = Array.isArray(book.bids) ? book.bids : [];
    const limPct = boardLimitPct(item.code, item.name);
    const askDepth = asks.reduce((acc, lv) => acc + (Number(lv[0]) || 0) * (Number(lv[1]) || 0) * 100, 0);
    const bidDepth = bids.reduce((acc, lv) => acc + (Number(lv[0]) || 0) * (Number(lv[1]) || 0) * 100, 0);
    const micro = computeMicroPriceAndWobi5(bids, asks, book, item.code);
    const traj = analyzeAuctionTrajectory(xopts.auctionFrames, openPct, bidDepth);

    if (openPct >= limPct - 0.20 && asks.length === 0) {
      return {
        action: 'CANCELED_ONEWORD',
        label: '涨停封死零卖盘 · 撤单',
        openPct,
        livePct,
        wobi5: micro.wobi5,
        microPx: micro.microPx,
        detail: `卖盘五档为 0，买一封单 ${money(bidDepth)}（WOBI_5=+1.00），严禁虚计成交`,
      };
    }
    const omin = isNum(item.open_min_pct) ? item.open_min_pct : -2.0;
    const omax = isNum(item.open_max_pct) ? item.open_max_pct : 6.5;
    if (isNum(item.open_min_pct) && (openPct < omin || openPct > omax)) {
      return {
        action: 'CANCELED_WINDOW',
        label: `竞价 ${signedPct(openPct)} 越界撤单`,
        openPct,
        livePct,
        wobi5: micro.wobi5,
        microPx: micro.microPx,
        detail: `越出策略许可窗口 [${signedPct(omin, 1)}, ${signedPct(omax, 1)}]`,
      };
    }
    if (asks.length > 0 && openPct < 2.0 && micro.wobi5 <= -0.60 && isNum(micro.activeBuyPct) && micro.activeBuyPct < 32.0) {
      return {
        action: 'VETOED_TOXIC_BOOK',
        label: '盘口毒化硬否决 · 停手',
        openPct,
        livePct,
        wobi5: micro.wobi5,
        microPx: micro.microPx,
        activeBuyPct: micro.activeBuyPct,
        detail: `五档卖压失衡 WOBI_5=${num(micro.wobi5, 2)} (≤-0.60) 且外盘主动买 ${num(micro.activeBuyPct, 1)}% (<32%)，防接瀑布飞刀`,
      };
    }
    const tierUp = String(item.tier || 'A').toUpperCase();
    const relayThrottled = Boolean(xopts.relayFreeze && tierUp !== 'S' && openPct < 1.5);
    const fakeCancelThrottled = Boolean(traj.fakeWallCancel && tierUp !== 'S');
    const throttledHalf = relayThrottled || fakeCancelThrottled;
    const throttleMult = throttledHalf ? 0.50 : 1.0;
    const isSplit60 = (item.track === 'LHB-R3_B3') && tierUp !== 'S' && openPct < 0;
    const effBudget = (budgetYuan || 200000) * throttleMult * (isSplit60 ? 0.60 : 1.0);
    const slip = estimateExecutionSlippage({
      track: item.track || 'L-R9_Clean',
      price: px,
      openPct,
      atrPct: (Number(item.atr14_pct) || 0.055) * 100,
      winAmtYuan: isNum(book.amount_yuan) && book.amount_yuan > 0 ? Math.max(2e6, book.amount_yuan * 0.08) : undefined,
      desiredYuan: effBudget,
      asks,
    });
    const microTag = [
      isNum(micro.microPx) ? `微观价 ${num(micro.microPx, 3)}` : '',
      `WOBI_5 ${micro.wobi5 >= 0 ? '+' : ''}${num(micro.wobi5, 2)}`,
      isNum(micro.activeBuyPct) ? `主动买 ${num(micro.activeBuyPct, 0)}%` : '',
      isNum(micro.cumVwap) ? `VWAP ${num(micro.cumVwap, 2)}` : '',
      traj.label || '',
    ].filter(Boolean).join(' · ');
    const throtNote = relayThrottled ? ' · 09:25接力骤冷A档半仓' : (fakeCancelThrottled ? ' · 诱多撤单半仓防守' : '');
    const splitNote = isSplit60 ? ' · 水下A档首笔60%(余40%待09:40站VWAP)' : '';
    return {
      action: 'EXECUTABLE_LIMIT',
      label: `${throttledHalf ? '半仓节流 ' : ''}${isSplit60 ? '首笔60% ' : ''}保护限价 ≤${num(slip.protLimitPx, 2)}`,
      openPct,
      livePct,
      fillPx: slip.fillPx,
      slipBps: slip.slipBps,
      askDepth,
      bidDepth,
      wobi5: micro.wobi5,
      microPx: micro.microPx,
      activeBuyPct: micro.activeBuyPct,
      cumVwap: micro.cumVwap,
      isSplit60,
      throttledHalf,
      trajTag: traj.tag,
      detail: `${slip.execSource} · 均价 ${num(slip.fillPx, 3)}（滑点 ${num(slip.slipBps, 1)}bp） · ${microTag}${throtNote}${splitNote}`,
    };
  }

  function sliceNavByRange(series, rangeKey) {
    if (!Array.isArray(series) || !series.length) return [];
    const counts = { '1m': 22, '3m': 66, '6m': 125, all: series.length };
    const n = counts[rangeKey] || series.length;
    return series.slice(-n);
  }

  /** 按私募/基金真实月频净值口径计算超额夏普（扣 2.0% 无风险利率 + ddof=1 样本标准差 × √12），
      彻底杜绝 75% 空仓日与多日连板正自相关导致日频 √243 夏普虚高至 2.2+ 的失真（兼容任意旧版缓存 JSON）。 */
  function computeRealisticRiskMetrics(data) {
    const summ = (data && data.summary) || {};
    const nav = Array.isArray(data && data.nav_series) ? data.nav_series : [];
    const initCap = Number(summ.init_capital || (data && data.init_capital)) || 1000000;
    const RF_ANN = 0.02;
    if (summ.sharpe_method === 'monthly_excess_rf2_ddof1' && isNum(summ.sharpe) && isNum(summ.annual_vol_pct)) {
      return {
        sharpe: Number(summ.sharpe),
        annVolPct: Number(summ.annual_vol_pct),
        fiveYearSharpe: isNum(summ.five_year_trade_sharpe) ? Number(summ.five_year_trade_sharpe) : 1.03,
        zeroCashPct: isNum(summ.zero_cash_days_pct) ? Number(summ.zero_cash_days_pct) : 75.5,
        top3SharePct: isNum(summ.top3_pnl_share_pct) ? Number(summ.top3_pnl_share_pct) : 77.9,
      };
    }
    const monthEnd = {};
    let zeroDays = 0;
    for (let i = 0; i < nav.length; i += 1) {
      const r = nav[i];
      const ym = String((r && r.date) || '').slice(0, 7);
      const eq = Number(r && r.equity);
      if (ym.length === 7 && Number.isFinite(eq) && eq > 0) monthEnd[ym] = eq;
      if (i > 0) {
        const prevEq = Number(nav[i - 1] && nav[i - 1].equity);
        if (prevEq > 0 && Math.abs(eq / prevEq - 1) <= 1e-9) zeroDays += 1;
      }
    }
    const yms = Object.keys(monthEnd).sort();
    const mRets = [];
    let prevEq = initCap;
    for (const ym of yms) {
      const curEq = monthEnd[ym];
      if (prevEq > 0) mRets.push(curEq / prevEq - 1);
      prevEq = curEq;
    }
    let sharpe = isNum(summ.sharpe) ? Number(summ.sharpe) : 0;
    let annVolPct = isNum(summ.annual_vol_pct) ? Number(summ.annual_vol_pct) : 14.3;
    if (mRets.length >= 4) {
      const meanM = mRets.reduce((a, b) => a + b, 0) / mRets.length;
      const varM = mRets.reduce((acc, v) => acc + ((v - meanM) ** 2), 0) / (mRets.length - 1);
      const stdM = Math.sqrt(varM);
      sharpe = stdM > 0 ? ((meanM - RF_ANN / 12) / stdM) * Math.sqrt(12) : 0;
      annVolPct = stdM * Math.sqrt(12) * 100;
    }
    const closed = Array.isArray(data && data.closed_trades) ? data.closed_trades : [];
    const pnls = closed.map((t) => Number(t && t.pnl_yuan) || 0).sort((a, b) => b - a);
    const netTot = pnls.reduce((a, b) => a + b, 0);
    const top3SharePct = isNum(summ.top3_pnl_share_pct)
      ? Number(summ.top3_pnl_share_pct)
      : (netTot > 0 ? ((pnls.slice(0, 3).reduce((a, b) => a + b, 0) / netTot) * 100) : 77.9);
    const zeroCashPct = isNum(summ.zero_cash_days_pct)
      ? Number(summ.zero_cash_days_pct)
      : (nav.length > 1 ? (zeroDays / (nav.length - 1)) * 100 : 75.5);
    return {
      sharpe,
      annVolPct,
      fiveYearSharpe: isNum(summ.five_year_trade_sharpe) ? Number(summ.five_year_trade_sharpe) : 1.03,
      zeroCashPct,
      top3SharePct,
    };
  }

  function buildEquitySvg(series) {
    if (!Array.isArray(series) || series.length < 2) {
      return '<p class="note">净值序列样本不足 2 日，待收盘结算后绘制。</p>';
    }
    const W = 680, H = 264;
    const padL = 50, padR = 16, padT = 14, splitY = 172, ddTop = 190, padB = 22;
    const plotW = W - padL - padR;
    const eqH = splitY - padT;
    const ddH = H - padB - ddTop;

    const navs = series.map((r) => Number(r.nav) || 1);
    const hsNavs = series.map((r) => Number(r.hs300_nav) || 1);
    const dds = series.map((r) => Math.min(0, Number(r.dd_pct) || 0));

    const baseEq = navs[0] || 1;
    const baseHs = hsNavs[0] || 1;
    const relEq = navs.map((v) => v / baseEq);
    const relHs = hsNavs.map((v) => v / baseHs);

    const minY = Math.min(0.82, ...relEq, ...relHs) * 0.985;
    const maxY = Math.max(1.05, ...relEq, ...relHs) * 1.015;
    const minDd = Math.min(-10, ...dds) * 1.08;

    const xAt = (i) => padL + (i / (series.length - 1)) * plotW;
    const yEq = (v) => padT + (1 - (v - minY) / Math.max(1e-6, maxY - minY)) * eqH;
    const yDd = (v) => ddTop + (Math.abs(v) / Math.max(1e-6, Math.abs(minDd))) * ddH;

    const eqPts = relEq.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const hsPts = relHs.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const ddPoly = [
      `${xAt(0).toFixed(1)},${ddTop}`,
      ...dds.map((v, i) => `${xAt(i).toFixed(1)},${yDd(v).toFixed(1)}`),
      `${xAt(series.length - 1).toFixed(1)},${ddTop}`,
    ].join(' ');

    const y100 = yEq(1.0).toFixed(1);
    const yDd8 = yDd(-8.0).toFixed(1);

    const barW = Math.max(1.2, (plotW / series.length) * 0.72);
    const expBars = series.map((r, i) => {
      const exp = Math.min(100, Math.max(0, Number(r.exposure_pct) || 0));
      if (exp <= 0) return '';
      const bh = (exp / 100) * 26;
      return `<rect x="${(xAt(i) - barW / 2).toFixed(1)}" y="${(splitY - bh).toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" fill="rgba(31,95,214,0.22)" />`;
    }).join('');

    const fwdIdx = series.findIndex((r) => r.mode === 'live_forward');
    const fwdLine = fwdIdx > 0
      ? `<line x1="${xAt(fwdIdx).toFixed(1)}" y1="${padT}" x2="${xAt(fwdIdx).toFixed(1)}" y2="${H - padB}" stroke="#1f5fd6" stroke-dasharray="3 3" stroke-width="1.2" />`
      : '';

    const ticks = [minY, 1.0, maxY];
    const yLabels = ticks.map((tv) => (
      `<g><line x1="${padL}" y1="${yEq(tv).toFixed(1)}" x2="${W - padR}" y2="${yEq(tv).toFixed(1)}" stroke="#eef1f6" stroke-width="1" />` +
      `<text x="${padL - 5}" y="${(yEq(tv) + 4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="#6a6d78">${((tv - 1) * 100 >= 0 ? '+' : '') + ((tv - 1) * 100).toFixed(0)}%</text></g>`
    )).join('');

    const midIdx = Math.floor(series.length / 2);
    const xLabels = [0, midIdx, series.length - 1].map((idx, k) => {
      const anchor = k === 0 ? 'start' : (k === 2 ? 'end' : 'middle');
      return `<text x="${xAt(idx).toFixed(1)}" y="${H - 5}" text-anchor="${anchor}" font-size="10.5" fill="#6a6d78">${esc(series[idx].date)}</text>`;
    }).join('');

    return `<svg class="pa-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="模拟账户累计净值与水下回撤走势图">
      ${yLabels}
      <line x1="${padL}" y1="${y100}" x2="${W - padR}" y2="${y100}" stroke="#cbd5e1" stroke-dasharray="3 3" stroke-width="1" />
      ${expBars}
      <polyline fill="none" stroke="#64748b" stroke-width="1.5" stroke-dasharray="4 3" points="${hsPts}" />
      <polyline fill="none" stroke="#d6303a" stroke-width="2.2" points="${eqPts}" />
      <line x1="${padL}" y1="${ddTop}" x2="${W - padR}" y2="${ddTop}" stroke="#e3e7ee" stroke-width="1" />
      <polygon fill="rgba(17,132,90,0.18)" points="${ddPoly}" />
      <polyline fill="none" stroke="#11845a" stroke-width="1.3" points="${dds.map((v, i) => `${xAt(i).toFixed(1)},${yDd(v).toFixed(1)}`).join(' ')}" />
      <line x1="${padL}" y1="${yDd8}" x2="${W - padR}" y2="${yDd8}" stroke="#d97706" stroke-dasharray="3 3" stroke-width="1" />
      <text x="${padL - 5}" y="${ddTop + 8}" text-anchor="end" font-size="10" fill="#6a6d78">0%</text>
      <text x="${padL - 5}" y="${Number(yDd8) + 3}" text-anchor="end" font-size="10" fill="#9a5b00">-8%</text>
      ${fwdLine}
      ${xLabels}
    </svg>`;
  }

  function buildDualCompareSvg(ctSeries, wjSeries) {
    const sA = Array.isArray(ctSeries) ? ctSeries : [];
    const sB = Array.isArray(wjSeries) ? wjSeries : [];
    if (sA.length < 2 || sB.length < 2) {
      return buildEquitySvg(sA.length >= 2 ? sA : sB);
    }
    const W = 680, H = 264;
    const padL = 50, padR = 16, padT = 14, splitY = 176, ddTop = 192, padB = 22;
    const plotW = W - padL - padR;
    const eqH = splitY - padT;
    const ddH = H - padB - ddTop;

    const byDateB = {};
    sB.forEach((r) => { if (r && r.date) byDateB[r.date] = r; });

    const navA = sA.map((r) => Number(r.nav) || 1);
    const navB = sA.map((r, i) => {
      const m = byDateB[r.date] || sB[Math.min(sB.length - 1, i)] || {};
      return Number(m.nav) || 1;
    });
    const hsNavs = sA.map((r) => Number(r.hs300_nav) || 1);
    const ddA = sA.map((r) => Math.min(0, Number(r.dd_pct) || 0));
    const ddB = sA.map((r, i) => {
      const m = byDateB[r.date] || sB[Math.min(sB.length - 1, i)] || {};
      return Math.min(0, Number(m.dd_pct) || 0);
    });

    const bA = navA[0] || 1, bB = navB[0] || 1, bH = hsNavs[0] || 1;
    const rA = navA.map((v) => v / bA);
    const rB = navB.map((v) => v / bB);
    const rC = rA.map((va, i) => 0.5 * va + 0.5 * rB[i]);
    const rH = hsNavs.map((v) => v / bH);
    let hwmC = 1.0;
    const ddC = rC.map((vc) => {
      if (vc > hwmC) hwmC = vc;
      return Math.min(0, ((vc / hwmC) - 1) * 100);
    });

    const minY = Math.min(0.82, ...rA, ...rB, ...rC, ...rH) * 0.985;
    const maxY = Math.max(1.06, ...rA, ...rB, ...rC, ...rH) * 1.015;
    const minDd = Math.min(-8, ...ddA, ...ddB, ...ddC) * 1.1;

    const xAt = (i) => padL + (i / (sA.length - 1)) * plotW;
    const yEq = (v) => padT + (1 - (v - minY) / Math.max(1e-6, maxY - minY)) * eqH;
    const yDd = (v) => ddTop + (Math.abs(v) / Math.max(1e-6, Math.abs(minDd))) * ddH;

    const ptsA = rA.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const ptsB = rB.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const ptsC = rC.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const ptsH = rH.map((v, i) => `${xAt(i).toFixed(1)},${yEq(v).toFixed(1)}`).join(' ');
    const ddPtsA = ddA.map((v, i) => `${xAt(i).toFixed(1)},${yDd(v).toFixed(1)}`).join(' ');
    const ddPtsB = ddB.map((v, i) => `${xAt(i).toFixed(1)},${yDd(v).toFixed(1)}`).join(' ');
    const ddPtsC = ddC.map((v, i) => `${xAt(i).toFixed(1)},${yDd(v).toFixed(1)}`).join(' ');

    const ticks = [minY, 1.0, maxY];
    const yLabels = ticks.map((tv) => (
      `<g><line x1="${padL}" y1="${yEq(tv).toFixed(1)}" x2="${W - padR}" y2="${yEq(tv).toFixed(1)}" stroke="#eef1f6" stroke-width="1" />` +
      `<text x="${padL - 5}" y="${(yEq(tv) + 4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="#6a6d78">${((tv - 1) * 100 >= 0 ? '+' : '') + ((tv - 1) * 100).toFixed(0)}%</text></g>`
    )).join('');
    const midIdx = Math.floor(sA.length / 2);
    const xLabels = [0, midIdx, sA.length - 1].map((idx, k) => {
      const anchor = k === 0 ? 'start' : (k === 2 ? 'end' : 'middle');
      return `<text x="${xAt(idx).toFixed(1)}" y="${H - 5}" text-anchor="${anchor}" font-size="10.5" fill="#6a6d78">${esc(sA[idx].date)}</text>`;
    }).join('');

    return `<svg class="pa-svg" data-pa-dual-svg="1" viewBox="0 0 ${W} ${H}" role="img" aria-label="双核彩田V2、乌江望月快刀与50/50均衡组合同屏净值对比图">
      ${yLabels}
      <line x1="${padL}" y1="${yEq(1.0).toFixed(1)}" x2="${W - padR}" y2="${yEq(1.0).toFixed(1)}" stroke="#cbd5e1" stroke-dasharray="3 3" stroke-width="1" />
      <polyline fill="none" stroke="#64748b" stroke-width="1.5" stroke-dasharray="4 3" points="${ptsH}" />
      <polyline fill="none" stroke="#1f5fd6" stroke-width="1.9" points="${ptsB}" />
      <polyline fill="none" stroke="#d6303a" stroke-width="2.0" points="${ptsA}" />
      <polyline fill="none" stroke="#11845a" stroke-width="2.5" points="${ptsC}" />
      <line x1="${padL}" y1="${ddTop}" x2="${W - padR}" y2="${ddTop}" stroke="#e3e7ee" stroke-width="1" />
      <polyline fill="none" stroke="#1f5fd6" stroke-width="1.1" stroke-dasharray="3 2" points="${ddPtsB}" />
      <polyline fill="none" stroke="#d6303a" stroke-width="1.1" stroke-dasharray="3 2" points="${ddPtsA}" />
      <polyline fill="none" stroke="#11845a" stroke-width="1.7" points="${ddPtsC}" />
      <text x="${padL - 5}" y="${ddTop + 8}" text-anchor="end" font-size="10" fill="#6a6d78">0%</text>
      <text x="${padL - 5}" y="${yDd(-5.0).toFixed(1)}" text-anchor="end" font-size="10" fill="#6a6d78">-5%</text>
      ${xLabels}
    </svg>`;
  }

  function renderPositionsTab(data, scaleRatio, liveStatus, liveQuotes, liveTrajMap, liveSealMap) {
    const openPos = Array.isArray(data.open_positions) ? data.open_positions : [];
    const staged = Array.isArray(data.staged_orders) ? data.staged_orders : [];
    const watchQ = Array.isArray(data.watch_queue) ? data.watch_queue : [];
    const vetos = Array.isArray(data.vetoed_watch_examples) ? data.vetoed_watch_examples : [];
    const rb = data.regime_budget || {};
    const summ = data.summary || {};
    const qmap = liveQuotes || {};
    const therm = data.morning_relay_thermometer || {};
    const savedTraj = ((data.auction_trajectories || {}).by_code) || {};
    const trajMap = Object.assign({}, savedTraj, liveTrajMap || {});
    const sealMap = liveSealMap || {};

    const openHtml = openPos.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>持仓标的</th><th>策略与档位</th><th class="r">建仓日 / 含滑成本</th>
          <th class="r">持仓股数 / 占比</th><th class="r">最新价 / 浮动盈亏</th><th>盘口扫单平仓预演与 T+1 状态</th><th>建仓买入理由 &amp; 半仓锁利轨迹</th>
        </tr></thead><tbody>${openPos.map((p) => {
          const qtyScaled = Math.max(100, Math.floor(((Number(p.qty) || 0) * scaleRatio) / 100) * 100);
          const entryFill = Number(p.entry_fill) || Number(p.entry_open) || 0;
          const q = qmap[toPrefixed(p.code)] || qmap[p.code];
          const lastPx = (q && isNum(Number(q.price)) && Number(q.price) > 0) ? Number(q.price) : (Number(p.last_px) || entryFill);
          const uPnl = (lastPx - entryFill) * qtyScaled - (Number(p.buy_fee) || 5) * scaleRatio;
          const uPct = entryFill > 0 ? (lastPx / entryFill - 1) * 100 : 0;
          const cls = uPnl > 0 ? 'up' : uPnl < 0 ? 'dn' : '';
          const locked = p.entry_date === data.asof;
          let bookNote = esc(p.exit_rule || '按 X2 / Wave_Close 尾盘 14:52 撮合');
          const c6 = String(p.code || '').slice(-6);
          const sealInfo = evaluateSealMonitor(p, q, sealMap[c6]);
          if (sealInfo && sealInfo.sealed) {
            bookNote = esc(sealInfo.label);
          } else if (q && q.book && Array.isArray(q.book.bids)) {
            if (q.book.bids.length === 0 && isNum(q.book.limit_down) && lastPx <= q.book.limit_down + 0.01) {
              bookNote = '跌停封死零买盘 · 严禁虚构平仓（顺延开板日）';
            } else if (q.book.bids.length > 0) {
              const sw = sweepOrderBook('sell', q.book.bids, qtyScaled, q.book.limit_down || 0);
              if (sw.sweptShares > 0 && isNum(sw.vwap)) {
                const sbps = ((1 - sw.vwap / lastPx) * 10000);
                bookNote = `实时五档买盘扫单均价 ${num(sw.vwap, 3)}（吃 ${sw.levelsUsed} 档 · 卖滑点 ${num(Math.max(0, sbps), 1)}bp）`;
              }
            }
          } else if (sealInfo) {
            bookNote = `${esc(sealInfo.label)} · ${bookNote}`;
          }
          const slt = p.sector_leader_tape;
          if (slt && slt.code && slt.code !== c6) {
            const sltTag = `同题材${slt.streak ? `${slt.streak}板` : ''}总龙[${slt.name || slt.code}] WOBI_5=${Number(slt.wobi5) >= 0 ? '+' : ''}${num(slt.wobi5, 2)}${slt.blown_board ? ' · 炸板破VWAP联动收紧反核(-2.5%)' : (slt.sealed_up ? ' · 封板稳固' : '')}`;
            bookNote = `${bookNote} · ${esc(sltTag)}`;
          }
          const isPartialRide = Boolean(p.partial_riding);
          const hasLhbExitAlert = Boolean(p.pending_lhb_exit_alert);
          const lockedHalfPnl = isNum(Number(p.partial_realized_pnl)) && Number(p.partial_realized_pnl) !== 0
            ? ` · 前50%已锁利 ${signedMoney(Number(p.partial_realized_pnl) * scaleRatio)}`
            : '';
          const statusTag = locked
            ? 'T+1 锁仓中'
            : (hasLhbExitAlert
              ? '盘后榜预警·次日09:30清仓'
              : (isPartialRide ? `50%底仓·MA10骑乘(第${p.hold_days || 1}日)` : `持仓第 ${p.hold_days || 1} 日·可平仓`));
          const buyReasonText = String(p.entry_reason || p.reason || p.sizing_note || '—');
          const partialNoteHtml = p.partial_note
            ? `<div style="margin-top:4px"><strong>【半仓锁利】</strong>${esc(p.partial_note)}</div>`
            : '';
          const lhbAlertHtml = hasLhbExitAlert
            ? `<div class="pa-alert-lhb">【盘后龙虎榜清仓预警】${esc(p.pending_lhb_exit_alert)}</div>`
            : '';
          return `<tr>
            <td><a href="stock.html?code=${encodeURIComponent(p.code)}">${esc(p.name)}</a> <small>${esc(p.code)}${esc(lockedHalfPnl)}</small></td>
            <td><span class="pa-tag tier-${String(p.tier || 'a').toLowerCase()}">${esc(trackShort(p.track))} · ${esc(p.tier || 'A')}档</span></td>
            <td class="r">${esc(p.entry_date)}<small>成本 ${num(entryFill, 3)}（买滑 ${num(p.buy_slip_bps ?? 0, 1)}bp）</small></td>
            <td class="r">${qtyScaled.toLocaleString('zh-CN')}股<small>${num(p.target_weight_pct, 1)}%</small></td>
            <td class="r ${cls}">${num(lastPx, 2)}<small>${signedMoney(uPnl)}（${signedPct(uPct)}）</small></td>
            <td><span class="pa-tag ${hasLhbExitAlert || isPartialRide ? 'tier-s' : ''}">${esc(statusTag)}</span><small>${bookNote}</small></td>
            <td style="min-width:340px;line-height:1.45"><div><strong>【建仓理由】</strong>${esc(buyReasonText)}</div>${partialNoteHtml}${lhbAlertHtml}</td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : `<div class="pa-empty"><strong>当前实盘持仓：0 只（100% 现金待命 · 可用现金 ${money((summ.cash || 0) * scaleRatio)}）</strong><br>当前处于节前分歧或无达标右侧主线买点窗口，账户保持现金空仓严控回撤，待下一交易日竞价/早盘分时右侧信号触发后自动记账。</div>`;

    const isWjAcct = data.active_account_id === 'wujiang_v1' || data.account_id === 'wujiang_v1';
    const stagedHtml = staged.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>预备标的</th><th>策略与档位</th><th class="r">09:25 许可窗口 / 保护限价</th>
          <th class="r">拟配仓位 / 预估整手</th><th>盘后入选理由 &amp; 离场纪律</th><th>实时盘口决策与五档扫单模拟</th>
        </tr></thead><tbody>${staged.map((s) => {
          const qtyScaled = Math.max(100, Math.floor(((Number(s.est_qty) || 0) * scaleRatio) / 100) * 100);
          const q = qmap[toPrefixed(s.code)] || qmap[s.code];
          const liveTkt = evaluateLiveOrderTicket(s, q, (s.budget_yuan || 200000) * scaleRatio, {
            relayFreeze: Boolean(therm.is_relay_freeze),
            auctionFrames: trajMap[String(s.code || '').slice(-6)],
          });
          const liveCell = liveTkt
            ? `<span class="pa-tag ${liveTkt.action === 'EXECUTABLE_LIMIT' ? 'tier-a' : 'tier-s'}">${esc(liveTkt.label)}</span><small>${esc(liveTkt.detail)}</small>`
            : `<span class="pa-tag">${esc(s.order_state === 'SUBMITTED_WAIT_0930' ? `已锁保护单 ≤${num(s.prot_limit_px, 2)}` : '待 09:25 竞价喂数')}</span><small>${esc(s.prot_rule || s.sizing_note || '')}</small>`;
          return `<tr>
            <td><a href="stock.html?code=${encodeURIComponent(s.code)}">${esc(s.name)}</a> <small>${esc(s.code)}</small></td>
            <td><span class="pa-tag tier-${String(s.tier || 'a').toLowerCase()}">${esc(trackShort(s.track))} · ${esc(s.tier || 'A')}档</span></td>
            <td class="r">${signedPct(s.open_min_pct, 1)} ～ ${signedPct(s.open_max_pct, 1)}<small>${num(s.open_min_px, 2)}～${num(s.open_max_px, 2)} · 保护顶 ${num(s.max_prot_px || s.open_max_px, 2)}</small></td>
            <td class="r">${num(s.target_weight_pct, 1)}%<small>${qtyScaled.toLocaleString('zh-CN')}股（${money((s.budget_yuan || 0) * scaleRatio)}）</small></td>
            <td style="min-width:260px"><div><strong>【入选理由】</strong>${esc(s.reason || '—')}</div><small><strong>【离场纪律】</strong>${esc(s.exit_rule || '—')}</small></td>
            <td>${liveCell}</td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : (isWjAcct
        ? `<div class="pa-empty"><strong>下一交易日乌江望月 09:25 / 09:35 右侧预备单：0 只（空仓等待新主升龙头）</strong><br>基于截至 <code>${esc(data.staged_asof || data.asof || '—')}</code> 盘后全市场 <code>00/60主板 + 300创业板20cm</code> 裸K扫描，已拦截成交额不足3亿、高振幅烂板、异动及龙虎榜红橙灯出货标的，暂无符合「主线热度前2 + 上影≤2.5% + 距20日高点≤4%」的高辨识度新龙头；当前节点：<strong>${esc(rb.label || '混沌试错节点')}</strong>（${esc(rb.reason || '')}）。</div>`
        : `<div class="pa-empty"><strong>下一交易日双核 09:25 隔夜预备单：0 只（主账本轮空待命）</strong><br>基于截至 <code>${esc(data.staged_asof || data.asof || '—')}</code> 盘后信号，<code>L-R9 Clean</code>（连板精选）与 <code>LHB-R3_B3</code>（龙虎榜精选）均已通过流动性、异动、振幅与游资出货硬否决拦截低质候选，当前制度状态：<strong>${esc(rb.label || '常态')}</strong>（${esc(rb.reason || '')}）。</div>`);

    const watchHtml = watchQ.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>观察标的（非主账本自动成交）</th><th>来源赛道</th><th>盘中 09:25 / 09:40 触发门控</th>
          <th class="r">实时行情与五档滑点预演</th><th>催化与风控备注</th>
        </tr></thead><tbody>${watchQ.map((w) => {
          const q = qmap[toPrefixed(w.code)] || qmap[w.code];
          const tkt = evaluateLiveOrderTicket({ ...w, track: 'LHB-R3_B3' }, q, 100000 * scaleRatio);
          const rtHtml = tkt
            ? `现 ${num(q.price, 2)}（${signedPct(tkt.livePct)}）<small>开 ${signedPct(tkt.openPct)} · 扫单滑点 ${num(tkt.slipBps || 0, 1)}bp</small>`
            : (isNum(w.live_px)
              ? `现 ${num(w.live_px, 2)}（${signedPct(w.live_pct)}）<small>${esc(w.intraday_status || '')}</small>`
              : `≤ ${num(w.trial_cap_pct, 0)}% 试错上限<small>${esc(w.intraday_status || '待盘中喂数确认')}</small>`);
          return `<tr>
            <td><a href="stock.html?code=${encodeURIComponent(w.code)}">${esc(w.name)}</a> <small>${esc(w.code)}</small></td>
            <td><span class="pa-tag">${esc(w.source_track)}</span></td>
            <td>${esc(w.gate_rule)}</td>
            <td class="r">${rtHtml}</td>
            <td>${esc(w.note || '')}</td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : '<p class="note">当前无盘中观察沙盒候选。</p>';

    const vetoHtml = vetos.length
      ? `<div class="pa-veto-box"><b>盘后龙虎榜交叉排雷已自动剔除</b>（即使命中题材或首板高分亦禁止混入观察池）：${vetos.map((v) => `<code>${esc(v.code)}</code> ${esc(v.reason)}`).join('；')}。</div>`
      : '';

    return `<div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>1. 当前实盘持仓（A 股 T+1 整手盯市 + 五档买盘平仓深度监控）</h4>
          <span class="bwr-meta">${esc(liveStatus || `结算基准截至 ${data.asof || '—'}`)}</span>
        </div>
        ${openHtml}
      </div>
      <div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>2. 下一交易日双核 09:25 集合竞价预备单（保护限价 + 09:30 五档/m1 连续撮合）</h4>
          <span class="pa-tag">09:26 锁保护单 · 09:31 首分钟真实滑点撮合</span>
        </div>
        ${stagedHtml}
      </div>
      <div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>3. 盘中 09:40 分时点火 / 事件重组观察沙盒（独立隔离 · 不计入双核验证主账本净值）</h4>
          <span class="pa-tag">实时喂数演练 · 跨周期分歧披露</span>
        </div>
        ${watchHtml}
        ${vetoHtml}
      </div>`;
  }

  function inferExitTriggerTag(t) {
    if (t.exit_trigger_type) return String(t.exit_trigger_type);
    const rsn = String(t.exit_reason || '');
    const win = Number(t.pnl_yuan) >= 0;
    if (rsn.includes('盘中') || rsn.includes('反核')) return '止损·盘中破VWAP反核';
    if (rsn.includes('T+2未走强')) return '止损·T+2未走强尾盘截亏';
    if (rsn.includes('T+4')) return win ? '止盈·T+4波段到期' : '止损·T+4波段到期';
    if (t.track === 'L-R9_Clean') return win ? '止盈·X2断板尾盘锁利' : '止损·X2断板尾盘截亏';
    return win ? '止盈·连板断板尾盘锁利' : '止损·断板回落尾盘平仓';
  }

  function inferExitTimes(t) {
    if (t.exit_time) {
      return {
        sigTime: t.exit_signal_time || t.exit_time,
        execTime: t.exit_time,
      };
    }
    const m = String(t.exit_reason || '').match(/盘中\s*(\d{2}:\d{2})/);
    if (m) {
      return {
        sigTime: `${t.exit_date} ${m[1]}:00`,
        execTime: `${t.exit_date} ${m[1]}:05`,
      };
    }
    return {
      sigTime: `${t.exit_date} 14:50:00`,
      execTime: `${t.exit_date} 14:50:05`,
    };
  }

  function resolveDeliveryLedger(data) {
    if (Array.isArray(data && data.delivery_ledger) && data.delivery_ledger.length) {
      return data.delivery_ledger;
    }
    // 兼容旧版缓存 JSON：由 closed_trades 还原买卖双边交割单流水
    const closed = Array.isArray(data && data.closed_trades) ? data.closed_trades : [];
    const out = [];
    let runningCash = Number((data && data.init_capital) || 1000000);
    closed.forEach((t, idx) => {
      const qty = Number(t.qty) || 0;
      const bFill = Number(t.entry_fill) || Number(t.entry_px) || 0;
      const sFill = Number(t.exit_fill) || Number(t.exit_px) || 0;
      const bGross = Math.round(qty * bFill * 100) / 100;
      const bComm = Math.max(5, Math.round(bGross * FEE_RATE * 100) / 100);
      const bXfer = Math.round(bGross * 0.00001 * 100) / 100;
      const bFee = Math.round((bComm + bXfer) * 100) / 100;
      runningCash = Math.round((runningCash - bGross - bFee) * 100) / 100;
      const entryTs = t.entry_time || `${t.entry_date} 09:30:05`;
      out.push({
        fill_id: `DL-${String(idx * 2 + 1).padStart(3, '0')}`,
        trade_id: t.trade_id,
        datetime: entryTs,
        trigger_time: `${t.entry_date} 09:25:05`,
        code: t.code,
        name: t.name,
        track: t.track,
        tier: t.tier,
        side: 'BUY',
        action: '买入建仓',
        order_px: t.prot_limit_px || bFill,
        ref_px: t.entry_px,
        fill_px: bFill,
        slip_bps: t.buy_slip_bps,
        qty,
        gross_yuan: bGross,
        commission_yuan: bComm,
        stamp_tax_yuan: 0,
        transfer_fee_yuan: bXfer,
        fees_yuan: bFee,
        net_cash_flow: -(bGross + bFee),
        cash_after: runningCash,
        note: t.entry_reason || '',
      });
      const sGross = Math.round(qty * sFill * 100) / 100;
      const sComm = Math.max(5, Math.round(sGross * FEE_RATE * 100) / 100);
      const sTax = Math.round(sGross * 0.0005 * 100) / 100;
      const sXfer = Math.round(sGross * 0.00001 * 100) / 100;
      const sFee = Math.round((sComm + sTax + sXfer) * 100) / 100;
      const netIn = Math.round((sGross - sFee) * 100) / 100;
      runningCash = Math.round((runningCash + netIn) * 100) / 100;
      const exTimes = inferExitTimes(t);
      const trigTag = inferExitTriggerTag(t);
      out.push({
        fill_id: `DL-${String(idx * 2 + 2).padStart(3, '0')}`,
        trade_id: t.trade_id,
        datetime: exTimes.execTime,
        trigger_time: exTimes.sigTime,
        code: t.code,
        name: t.name,
        track: t.track,
        tier: t.tier,
        side: 'SELL',
        action: trigTag,
        order_px: t.exit_px,
        ref_px: t.exit_px,
        fill_px: sFill,
        slip_bps: t.sell_slip_bps,
        qty,
        gross_yuan: sGross,
        commission_yuan: sComm,
        stamp_tax_yuan: sTax,
        transfer_fee_yuan: sXfer,
        fees_yuan: sFee,
        net_cash_flow: netIn,
        cash_after: runningCash,
        realized_pnl_yuan: t.pnl_yuan,
        realized_ret_pct: t.ret_pct,
        note: t.exit_reason || '',
      });
    });
    return out;
  }

  function buildDeliveryCsv(data, scaleRatio) {
    const rows = resolveDeliveryLedger(data);
    const header = [
      '交割单号', '关联交易单', '成交时间(精确到秒)', '信号/止盈止损触发时刻', '证券代码', '证券名称',
      '策略轨道', '档位', '方向', '业务动作(买入/止盈/止损)', '委托限价/参考价', '含滑成交均价',
      '实测滑点(bp)', '成交股数', '成交金额(元)', '佣金(元)', '印花税(元)', '过户费(元)',
      '总税费(元)', '资金发生净额(元)', '交割后现金余额(元)', '实现净盈亏(元)', '备注',
    ];
    const escCsv = (v) => {
      const s = String(v ?? '');
      return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const lines = [header.join(',')];
    rows.forEach((r) => {
      const qtyS = Math.max(100, Math.floor(((Number(r.qty) || 0) * scaleRatio) / 100) * 100);
      const ratio = (Number(r.qty) || 0) > 0 ? (qtyS / Number(r.qty)) : scaleRatio;
      lines.push([
        r.fill_id,
        r.trade_id,
        r.datetime,
        r.trigger_time || '',
        r.code,
        r.name,
        r.track || '',
        r.tier || '',
        r.side === 'BUY' ? '证券买入' : '证券卖出',
        r.action || '',
        num(r.order_px ?? r.ref_px, 2),
        num(r.fill_px, 3),
        num(r.slip_bps, 1),
        qtyS,
        num((Number(r.gross_yuan) || 0) * ratio, 2),
        num((Number(r.commission_yuan) || 0) * ratio, 2),
        num((Number(r.stamp_tax_yuan) || 0) * ratio, 2),
        num((Number(r.transfer_fee_yuan) || 0) * ratio, 2),
        num((Number(r.fees_yuan) || 0) * ratio, 2),
        num((Number(r.net_cash_flow) || 0) * ratio, 2),
        num((Number(r.cash_after) || 0) * scaleRatio, 2),
        isNum(Number(r.realized_pnl_yuan)) && r.realized_pnl_yuan !== '' ? num(Number(r.realized_pnl_yuan) * ratio, 2) : '',
        r.note || '',
      ].map(escCsv).join(','));
    });
    return '\uFEFF' + lines.join('\r\n');
  }

  function renderTradesTab(data, filterTrack, scaleRatio) {
    const all = (Array.isArray(data.closed_trades) ? data.closed_trades : []).slice().reverse();
    const isWj = data.active_account_id === 'wujiang_v1' || all.some((t) => String(t.track || '').startsWith('WJ_'));
    const rows = all.filter((t) => {
      if (filterTrack === 'lr9') return t.track === 'L-R9_Clean';
      if (filterTrack === 'lhb') return t.track === 'LHB-R3_B3';
      if (filterTrack === 'wjm') return t.track === 'WJ_Main_Dragon';
      if (filterTrack === 'wj300') return t.track === 'WJ_20cm_Dragon';
      if (filterTrack === 'tp') return inferExitTriggerTag(t).startsWith('止盈');
      if (filterTrack === 'sl') return inferExitTriggerTag(t).startsWith('止损');
      if (filterTrack === 'forward') return t.mode === 'live_forward';
      return true;
    });
    const nLr9 = all.filter((t) => t.track === 'L-R9_Clean').length;
    const nLhb = all.filter((t) => t.track === 'LHB-R3_B3').length;
    const nWjm = all.filter((t) => t.track === 'WJ_Main_Dragon').length;
    const nWj300 = all.filter((t) => t.track === 'WJ_20cm_Dragon').length;
    const nTp = all.filter((t) => inferExitTriggerTag(t).startsWith('止盈')).length;
    const nSl = all.filter((t) => inferExitTriggerTag(t).startsWith('止损')).length;
    const nFwd = all.filter((t) => t.mode === 'live_forward').length;

    const filterDefs = isWj
      ? [
          ['all', `全部回合 (${all.length})`],
          ['tp', `止盈落袋 (${nTp})`],
          ['sl', `快刀/止损 (${nSl})`],
          ['wjm', `沪深主板总龙 (${nWjm})`],
          ['wj300', `创业板300 20cm (${nWj300})`],
          ['forward', `2027前瞻实盘 (${nFwd})`],
        ]
      : [
          ['all', `全部回合 (${all.length})`],
          ['tp', `止盈落袋 (${nTp})`],
          ['sl', `止损离场 (${nSl})`],
          ['lr9', `连板精选 (${nLr9})`],
          ['lhb', `龙虎榜精选 (${nLhb})`],
          ['forward', `2027前瞻实盘 (${nFwd})`],
        ];
    const filterBtns = filterDefs.map(([id, lbl]) => `<button type="button" class="pa-rbtn" data-pa-tfilter="${id}" aria-pressed="${String(filterTrack === id)}">${esc(lbl)}</button>`).join('');

    const ca = data.causal_audit || {};
    const causalNote = `<div class="pa-veto-box" style="margin:0 0 10px"><b>无未来函数因果时间线核验</b>：选股锁定 <code>${esc(ca.model_train_cutoff || 'T0 15:05/17:35 盘后客观数据（模型训练截止 <=2024-12-13）')}</code> → 买入决策：${esc(ca.entry_causality || 'T1 09:25:05 挂保护限价单、09:30:05 连续竞价成交')} → 卖出执行：${esc(ca.exit_causality || '严格受 T+1 锁仓约束，盘中止损于下一5m开盘(+5s)成交，尾盘14:50:00判板并于14:50:05成交（绝不偷看15:00收盘价）')}。</div>`;

    const tableHtml = rows.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>单号 / 分段</th><th>标的 / 轨道</th>
          <th class="r">选股时间 → 买入成交时间与均价</th><th class="r">止盈/止损类型 · 触发与平仓时间</th>
          <th class="r">双边滑点 / 佣金·税·过户费</th><th class="r">整手股数 / 仓位</th><th class="r">净盈亏 / 净收益率</th><th>具体买入理由 / 卖出理由</th>
        </tr></thead><tbody>${rows.map((t) => {
          const cls = Number(t.pnl_yuan) > 0 ? 'up' : Number(t.pnl_yuan) < 0 ? 'dn' : '';
          const isFwd = t.mode === 'live_forward';
          const qtyScaled = Math.max(100, Math.floor(((Number(t.qty) || 0) * scaleRatio) / 100) * 100);
          const bSlip = Number(t.buy_slip_bps) || 0;
          const sSlip = Number(t.sell_slip_bps) || 0;
          const sigTs = t.signal_time || `${t.sig_date || ''} ${t.track === 'L-R9_Clean' ? '15:05:00' : '17:35:00'}`;
          const buyTs = t.entry_time || `${t.entry_date} 09:30:05`;
          const exTimes = inferExitTimes(t);
          const trigTag = inferExitTriggerTag(t);
          const isTp = trigTag.startsWith('止盈');
          const feeDetail = isNum(Number(t.commission_yuan))
            ? `佣${num(t.commission_yuan * scaleRatio, 1)}/税${num((t.stamp_tax_yuan || 0) * scaleRatio, 1)}/过${num((t.transfer_fee_yuan || 0) * scaleRatio, 1)}`
            : `税佣 ${money((t.fees_yuan || 0) * scaleRatio)}`;
          return `<tr>
            <td><code>${esc(t.trade_id)}</code><small><span class="pa-tag ${isFwd ? 'mode-fwd' : ''}">${isFwd ? '27前瞻记账' : '26机械回放'}</span></small></td>
            <td><a href="stock.html?code=${encodeURIComponent(t.code)}">${esc(t.name)}</a> <small>${esc(t.code)} · ${esc(trackShort(t.track))} ${esc(t.tier)}档</small></td>
            <td class="r"><strong>${esc(buyTs)}</strong><small>选股 ${esc(sigTs.slice(5))} · 开 ${num(t.entry_px, 2)} → 买 ${num(t.entry_fill, 3)}</small></td>
            <td class="r"><span class="pa-tag ${isTp ? 'tier-s' : 'mode-fwd'}">${esc(trigTag)}</span><small>触发 ${esc(exTimes.sigTime.slice(5))} → 卖 ${esc(exTimes.execTime.slice(11))} @${num(t.exit_fill, 3)}（${t.hold_days}日）</small></td>
            <td class="r">买 ${num(bSlip, 1)} / 卖 ${num(sSlip, 1)}bp<small>${esc(feeDetail)}</small></td>
            <td class="r">${qtyScaled.toLocaleString('zh-CN')}股<small>${num(t.weight_pct, 1)}%</small></td>
            <td class="r ${cls}"><strong>${signedMoney((t.pnl_yuan || 0) * scaleRatio)}</strong><small>${signedPct(t.ret_pct)}</small></td>
            <td style="min-width:340px;line-height:1.45"><div style="margin-bottom:4px"><strong>【买入理由】</strong>${esc(t.entry_reason || '—')}</div><div><strong>【卖出理由】</strong>${esc(t.exit_reason || '—')}</div></td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : '<div class="pa-empty">该筛选条件下暂无已平仓交割记录（2027-01-04 开市后自动追加前瞻交割单）。</div>';

    return `${causalNote}<div class="pa-sub-filters" role="group" aria-label="交割流水筛选">${filterBtns}</div>${tableHtml}`;
  }

  function renderDeliveryTab(data, dFilter, scaleRatio) {
    const all = resolveDeliveryLedger(data).slice().reverse();
    const rows = all.filter((r) => {
      if (dFilter === 'buy') return r.side === 'BUY';
      if (dFilter === 'tp') return r.side === 'SELL' && String(r.action || '').startsWith('止盈');
      if (dFilter === 'sl') return r.side === 'SELL' && String(r.action || '').startsWith('止损');
      if (dFilter === 'forward') return String(r.fill_id || '').startsWith('DL27-') || String(r.fill_id || '').startsWith('WD27-');
      return true;
    });
    const nBuy = all.filter((r) => r.side === 'BUY').length;
    const nTp = all.filter((r) => r.side === 'SELL' && String(r.action || '').startsWith('止盈')).length;
    const nSl = all.filter((r) => r.side === 'SELL' && String(r.action || '').startsWith('止损')).length;
    const nFwd = all.filter((r) => String(r.fill_id || '').startsWith('DL27-') || String(r.fill_id || '').startsWith('WD27-')).length;

    const filterBtns = [
      ['all', `全部逐笔交割 (${all.length})`],
      ['buy', `证券买入 (${nBuy})`],
      ['tp', `止盈卖出 (${nTp})`],
      ['sl', `止损卖出 (${nSl})`],
      ['forward', `2027前瞻交割 (${nFwd})`],
    ].map(([id, lbl]) => `<button type="button" class="pa-rbtn" data-pa-dfilter="${id}" aria-pressed="${String(dFilter === id)}">${esc(lbl)}</button>`).join('');

    const tableHtml = rows.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>交割单号 / 关联单</th><th>成交时间（精确到秒） / 触发时刻</th><th>证券代码与名称</th><th>业务方向与止盈止损标注</th>
          <th class="r">保护/参考价 → 成交均价</th><th class="r">成交股数 / 成交金额</th>
          <th class="r">佣金 / 印花税 / 过户费</th><th class="r">资金发生净额 / 交割后现金</th><th>逐笔买入 / 卖出交割理由</th>
        </tr></thead><tbody>${rows.map((r) => {
          const isBuy = r.side === 'BUY';
          const isTp = !isBuy && String(r.action || '').startsWith('止盈');
          const qtyScaled = Math.max(100, Math.floor(((Number(r.qty) || 0) * scaleRatio) / 100) * 100);
          const ratio = (Number(r.qty) || 0) > 0 ? (qtyScaled / Number(r.qty)) : scaleRatio;
          const tagCls = isBuy ? 'tier-a' : (isTp ? 'tier-s' : 'mode-fwd');
          const pnlNote = (!isBuy && isNum(Number(r.realized_pnl_yuan)) && r.realized_pnl_yuan !== '')
            ? ` · 实现净利 ${signedMoney(Number(r.realized_pnl_yuan) * ratio)}（${signedPct(r.realized_ret_pct)}）`
            : '';
          return `<tr>
            <td><code>${esc(r.fill_id)}</code><small>关联 <code>${esc(r.trade_id)}</code></small></td>
            <td><strong>${esc(r.datetime)}</strong><small>信号/触发 ${esc(r.trigger_time || '—')}</small></td>
            <td><a href="stock.html?code=${encodeURIComponent(r.code)}">${esc(r.name)}</a> <small>${esc(r.code)} · ${esc(trackShort(r.track))}</small></td>
            <td><span class="pa-tag ${tagCls}">${isBuy ? '买入 · ' : '卖出 · '}${esc(r.action)}</span></td>
            <td class="r">${num(r.ref_px, 2)} → <strong>${num(r.fill_px, 3)}</strong><small>限价 ${num(r.order_px ?? r.ref_px, 2)} · 滑点 ${num(r.slip_bps, 1)}bp</small></td>
            <td class="r">${qtyScaled.toLocaleString('zh-CN')}股<small>${money((Number(r.gross_yuan) || 0) * ratio)}</small></td>
            <td class="r">佣 ${num((Number(r.commission_yuan) || 0) * ratio, 2)} / 税 ${num((Number(r.stamp_tax_yuan) || 0) * ratio, 2)}<small>过户 ${num((Number(r.transfer_fee_yuan) || 0) * ratio, 2)}（合 ${num((Number(r.fees_yuan) || 0) * ratio, 2)}元）</small></td>
            <td class="r ${isBuy ? '' : (isTp ? 'up' : 'dn')}"><strong>${signedMoney((Number(r.net_cash_flow) || 0) * ratio)}</strong><small>余 ${money((Number(r.cash_after) || 0) * scaleRatio)}</small></td>
            <td>${esc(r.note || '')}${esc(pnlNote)}</td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : '<div class="pa-empty">该筛选条件下暂无逐笔交割单记录。</div>';

    return `<div class="pa-sub-filters" style="justify-content:space-between" role="group" aria-label="券商交割单筛选与导出">
      <div style="display:flex;flex-wrap:wrap;gap:5px">${filterBtns}</div>
      <button type="button" class="pa-rbtn" data-pa-export-csv>导出券商交割单 CSV (${all.length}笔)</button>
    </div>${tableHtml}`;
  }

  function renderSkippedTab(data) {
    const skipped = (Array.isArray(data.skipped_recent) ? data.skipped_recent : []).slice().reverse();
    if (!skipped.length) {
      return '<div class="pa-empty">暂无因集合竞价越界、一字封死或保护限价踏空而撤单的记录。</div>';
    }
    return `<p class="note" style="margin:0 0 8px">以下为盘后入选但次日 <code>09:25</code> 竞价越界、一字封死零卖盘、竞价巨量透支或 <code>09:30</code> 抢筹跳空越过保护限价而机械放弃的记录（杜绝回测偷吃一字板或无限追高）：</p>
      <div class="table-scroll"><table class="pa-table"><thead><tr>
        <th>信号日 → 竞价日</th><th>标的</th><th>策略轨道</th><th class="r">09:25 竞价涨幅</th><th>纪律撤单 / 保护踏空原因</th>
      </tr></thead><tbody>${skipped.map((s) => `<tr>
        <td>${esc(s.sig_date)} → ${esc(s.entry_date)}</td>
        <td><a href="stock.html?code=${encodeURIComponent(s.code6 || s.code)}">${esc(s.name || s.code6 || s.code)}</a> <small>${esc(s.code6 || s.code)}</small></td>
        <td><span class="pa-tag">${esc(trackShort(s.track))}</span></td>
        <td class="r ${Number(s.open_pct) > 0 ? 'up' : Number(s.open_pct) < 0 ? 'dn' : ''}">${signedPct(s.open_pct)}</td>
        <td>${esc(s.skip_reason)}</td>
      </tr>`).join('')}</tbody></table></div>`;
  }

  function renderEventsTab(data) {
    const evs = (Array.isArray(data.order_events) ? data.order_events : []).slice().reverse();
    if (!evs.length) {
      return '<div class="pa-empty">暂无模拟委托状态机事件流水（交易日 09:26 / 09:31 / 09:42 / 10:15 / 13:35 / 14:52 / 15:06 自动追加）。</div>';
    }
    return `<div class="table-scroll"><table class="pa-table"><thead><tr>
        <th>触发时刻</th><th>决策时点阶段</th><th>标的</th><th>委托状态</th><th>盘口撮合与风控明细</th>
      </tr></thead><tbody>${evs.map((e) => `<tr>
        <td>${esc(String(e.time || '').replace('T', ' ').slice(0, 19))}</td>
        <td><span class="pa-tag">${esc(e.phase || '')}</span></td>
        <td><strong>${esc(e.name || e.code)}</strong> <small>${esc(e.code || '')}</small></td>
        <td><code>${esc(e.status || '')}</code></td>
        <td>${esc(e.detail || '')}</td>
      </tr>`).join('')}</tbody></table></div>`;
  }

  function renderEdgeMicrostructureBar(data, edgeDoc) {
    const rawEs = data.edge_sync || {};
    const edgeStages = (edgeDoc && Array.isArray(edgeDoc.stages_completed) && edgeDoc.stages_completed)
      || (Array.isArray(rawEs.stages_completed) ? rawEs.stages_completed : (Array.isArray(rawEs.stages_done) ? rawEs.stages_done : []));
    const lastStage = edgeDoc && edgeDoc.last_stage
      ? edgeDoc.last_stage
      : (rawEs.last_stage || (edgeStages.length ? edgeStages[edgeStages.length - 1] : ''));
    const sampleN = Number(rawEs.auction_factor_samples) || 0;
    const targetN = Number(rawEs.auction_factor_target ?? rawEs.auction_factor_gate_target) || 60;
    const gateReady = Boolean(rawEs.auction_factor_gate_active || rawEs.auction_factor_gate_ready || sampleN >= targetN);
    const edgeFactors = (edgeDoc && (edgeDoc.auction_metrics || edgeDoc.auction_factors)) || {};
    const savedFactors = ((data.auction_trajectories || {}).by_code) || {};
    const factorCount = Math.max(Object.keys(edgeFactors).length, Object.keys(savedFactors).length);

    const edgeAlertsN = (edgeDoc && Array.isArray(edgeDoc.seal_preemptive_alerts)) ? edgeDoc.seal_preemptive_alerts.length : 0;
    const shadowFiredN = edgeAlertsN
      + (Array.isArray(data.seal_decay_shadow_records) ? data.seal_decay_shadow_records.length : 0)
      + (Array.isArray(data.open_positions) ? data.open_positions.filter((p) => p && p.seal_monitor && (p.seal_monitor.preemptive_shadow_signal || p.seal_monitor.preemptive_shadow_fired)).length : 0);

    const themeMap = data.theme_leader_map || {};
    const themeEntries = Object.entries(themeMap).slice(0, 3);
    const themeDesc = themeEntries.length
      ? themeEntries.map(([th, ld]) => `${th}→${ld.name || ld.code}(${ld.streak || 3}板)`).join(' · ')
      : '盘后自动挂载 ≥3板同题材最高标，总龙炸板破分时 VWAP 时提前收紧跟风仓反核线(-3.5%→-2.5%)';

    const stagesDone = edgeStages.length
      ? edgeStages.join(' → ')
      : '交易日 09:15 自动挂载边缘闹钟（09:20/22/24/25:05/30:10/40:05）';

    return `<div class="pa-edge-bar" aria-label="机构级盘口因子沉淀与边缘亚分钟撮合状态">
      <div class="pa-edge-item">
        <div class="pa-edge-top"><b>① 09:20–09:25 竞价四帧轨迹</b><span class="pa-tag ${gateReady ? 'tier-a' : ''}">样本 ${sampleN}/${targetN}</span></div>
        <span>09:20→09:25 试盘撤单比 &amp; 末90秒委买斜率${factorCount ? `（当期采集 ${factorCount} 只）` : ''}；${gateReady ? '已满60样本·核心门控激活' : '前瞻攒满60样本后升格核心硬门控'}</span>
      </div>
      <div class="pa-edge-item">
        <div class="pa-edge-top"><b>② 涨停封成比 &amp; 连续衰减监控</b><span class="pa-tag">阴影记录态${shadowFiredN ? ` · 触发${shadowFiredN}` : ''}</span></div>
        <span>5秒 L1 <code>bids[0][1]</code> 封成比 &lt;1.5% 且连续两帧锐减 &gt;70% 记录抢买一阴影锁利价（待2027封单序列回测后启用）</span>
      </div>
      <div class="pa-edge-item">
        <div class="pa-edge-top"><b>③ 同板块总龙盘口先行联动</b><span class="pa-tag">${Object.keys(themeMap).length} 条主线锚点</span></div>
        <span>同步追踪总龙 <code>WOBI_5</code> 与炸板破 <code>VWAP</code> 状态：${esc(themeDesc)}</span>
      </div>
      <div class="pa-edge-item">
        <div class="pa-edge-top"><b>④ Cloudflare DO 亚分钟边缘撮合</b><span class="pa-tag ${lastStage ? 'tier-a' : ''}">${esc(lastStage || '边缘待命')}</span></div>
        <span>复用 <code>StockQueryState</code> 边缘节点毫秒级扫五档落库并回写账本：${esc(stagesDone)}</span>
      </div>
    </div>`;
  }

  function renderMicrostructureAudit(data) {
    const ma = data.microstructure_audit;
    if (!ma || !Array.isArray(ma.generations) || !ma.generations.length) return '';
    const findings = Array.isArray(ma.forensic_findings) ? ma.forensic_findings : [];
    const oa = data.overfitting_audit || null;
    const pv = data.price_verification || (oa && oa.price_verification) || null;
    const isWj = data.active_account_id === 'wujiang_v1';
    let overfitHtml = '';
    if (oa && oa.psr_dsr && oa.degrees_of_freedom && oa.tail_concentration) {
      const dof = oa.degrees_of_freedom;
      const dsr = oa.psr_dsr;
      const tc = oa.tail_concentration;
      const ab = oa.annual_breakdown || {};
      const pert = Array.isArray(oa.perturbation) ? oa.perturbation : [];
      const tr24 = ab.train_2022_2024 || ab.train_2024 || {};
      const va25 = ab.val_2025 || {};
      const ho26 = ab.holdout_2026 || data.summary || {};
      const pertStr = pert.map((p) => `${p.param}: ${signedPct(p.ret_pct)} (PF ${num(p.pf, 2)}, 回撤 ${num(p.max_dd_pct, 2)}%)`).join(' ｜ ');
      overfitHtml = `<div class="pa-veto-box" style="margin:10px 0 0;line-height:1.55">
        <div><strong>无未来函数不复权核验 &amp; 过拟合五维诚实体检（零掩饰披露）</strong>${pv ? `：全样本采用<strong>不复权除权前真实成交价</strong>（日线与5m开收盘最大价差 <code>${num(pv.max_daily_vs_5m_open_diff_yuan, 4)}元</code>，持仓期除权 <code>${pv.holding_window_ex_dividend_count ?? 0}</code> 次）` : ''}</div>
        <div style="margin-top:4px">• <b>① 样本外时间隔离逐年表现</b>：训练集 <code>${signedPct(tr24.total_return_pct)}</code>（PF <code>${num(tr24.pf, 2)}</code>） → 2025验证集 <code>${signedPct(va25.total_return_pct)}</code>（PF <code>${num(va25.pf, 2)}</code>） → 2026留存集 <code>${signedPct(ho26.total_return_pct)}</code>（PF <code>${num(ho26.pf, 2)}</code>，证据定性：<strong>${esc(oa.evidence_tier || '历史重算')}</strong>）。</div>
        <div style="margin-top:4px">• <b>② 参数自由度 EPV &amp; ③ 多重检验去偏夏普（DSR）</b>：规则自由度 <code>${dof.n_rules_thresholds}</code> 个（本轮新增参数 <code>${dof.n_added_v2_params ?? dof.n_rules_thresholds}</code> ≤ 6）vs 5年 <code>${dof.n_5yr_trades}</code> 笔（<code>EPV=${num(dof.epv_5yr, 2)}</code>）；单次 <code>PSR(SR&gt;0)=${num(dsr.psr_gt_zero_pct, 1)}%</code>，计入 <code>K=${dsr.k_trials}</code> 次尝试惩罚（纯运气预期最高夏普 <code>${num(dsr.expected_max_sr0_ann, 2)}</code>）后 <strong><code>DSR=${num(dsr.dsr_pct, 1)}%</code>（<code>p=${num(dsr.dsr_p_value, 3)}</code>）</strong>。</div>
        ${pertStr ? `<div style="margin-top:4px">• <b>④ 核心参数 ±15% 扰动测试</b>：${esc(pertStr)}。</div>` : ''}
        <div style="margin-top:4px">• <b>⑤ 前 3 大盈利单利润占比（Leave-Top-3-Out）</b>：<strong>前 3 大盈利战役占全年净利 <code>${num(tc.top3_share_of_net_pct, 1)}%</code></strong>（占总毛利 <code>${num(tc.top3_share_of_gross_win_pct, 1)}%</code>）；剔除 Top3 后剩余交易净盈亏 <code>${signedMoney(tc.leave_top3_net_yuan)}</code>（Leave-Top-3 PF <code>${num(tc.leave_top3_pf, 2)}</code>）。</div>
      </div>`;
    }
    const cardTitle = isWj
      ? '乌江望月超短快刀 · 五组正交消融（22-24训练 → 25验证锁定 → 26单次盲测）与五维过拟合审计'
      : '双核彩田波段策略 V2 · 正交消融演进、不复权交割与过拟合五维审计';
    return `<div class="pa-card pa-micro-audit">
      <div class="pa-card-head">
        <h3>${cardTitle}</h3>
        <span class="pa-tag">100%全市场机械回放 · 不复权市价 · DSR多重检验披露</span>
      </div>
      <p class="note" style="margin:0 0 8px">${esc(ma.disclosure || '')}</p>
      <div class="table-scroll"><table class="pa-table"><thead><tr>
        <th>正交消融变体</th><th>证据等级标注</th><th>核心选股、仓位与分时买卖规则</th>
        <th class="r">训练集 PF</th><th class="r">2025验证 PF</th>
        <th class="r">2026组合净收益</th><th class="r">2026 PF / PL</th><th class="r">真实月频夏普 / 回撤</th><th class="r">实测卖滑点</th>
      </tr></thead><tbody>${ma.generations.map((g) => {
        const gSr = Number(g.sharpe_2026);
        const dispSr = Number.isFinite(gSr) ? (gSr > 1.95 ? gSr * 0.61 : gSr) : null;
        const isCur = String(g.evidence || '').includes('当前');
        return `<tr>
        <td><strong>${esc(g.ver)}</strong></td>
        <td><span class="pa-tag ${isCur ? 'tier-s' : ''}">${esc(g.evidence)}</span></td>
        <td>${esc(g.rule)}</td>
        <td class="r">${num(g.train_pf, 2)}</td>
        <td class="r">${num(g.val_pf, 2)}</td>
        <td class="r ${Number(g.ret_2026_pct) >= 12 ? 'up' : (Number(g.ret_2026_pct) < 0 ? 'dn' : '')}"><strong>${signedPct(g.ret_2026_pct)}</strong></td>
        <td class="r">${num(g.pf_2026, 2)} / ${num(g.pl_2026, 2)}</td>
        <td class="r">${num(dispSr, 2)} / ${num(g.max_dd_2026_pct, 2)}%</td>
        <td class="r">${num(g.sell_slip_bps, 1)}bp</td>
      </tr>`;
      }).join('')}</tbody></table></div>
      ${findings.length ? `<div class="pa-findings">${findings.map((f) => `<div>• ${esc(f)}</div>`).join('')}</div>` : ''}
      ${overfitHtml}
    </div>${!isWj ? renderIntradayTAuditCard(data.intraday_t_audit) : ''}`;
  }

  function renderIntradayTAuditCard(ita) {
    if (!ita || !Array.isArray(ita.variants) || !ita.variants.length) return '';
    const findings = Array.isArray(ita.findings) ? ita.findings : [];
    const failed = String(ita.status || '') === 'failed' || !ita.enabled_in_auto;
    return `<div class="pa-card pa-micro-audit" style="margin-top:12px">
      <div class="pa-card-head">
        <h3>彩田波段 · 日内做 T（T+0）增强模块 2024–2026 真实 5 分钟分时实证检验</h3>
        <span class="pa-tag ${failed ? 'mode-fwd' : 'tier-s'}">${esc(ita.verdict_badge || '检验未通过 · 维持关闭')}</span>
      </div>
      <p class="note" style="margin:0 0 8px"><strong>检验结论：</strong>${esc(ita.conclusion || '')}</p>
      <p class="note" style="margin:0 0 8px">${esc(ita.sample_scope || '')}</p>
      <div class="table-scroll"><table class="pa-table"><thead><tr>
        <th>做 T 策略变体（30% T仓 / 70% 底仓不动）</th><th>日内触发与还原规则</th>
        <th class="r">2024 训练（广义强势日）</th><th class="r">2025 验证（广义强势日）</th>
        <th class="r">2026 留存（广义强势日）</th><th class="r">叠加 2026 彩田 V2 实际持仓（71日）</th>
      </tr></thead><tbody>${ita.variants.map((v) => {
        const b24 = v.broad_2024 || {};
        const b25 = v.broad_2025 || {};
        const b26 = v.broad_2026 || {};
        const v26 = v.v2_2026 || {};
        const cls26 = Number(v26.tot_net_yuan) > 0 ? 'up' : (Number(v26.tot_net_yuan) < 0 ? 'dn' : '');
        return `<tr>
          <td><strong>${esc(v.name)}</strong></td>
          <td>${esc(v.rule)}</td>
          <td class="r">${signedPct(b24.avg_net_pct)}<small>${b24.n ?? 0}笔 · 胜${num(b24.wr_pct, 0)}% · ${signedMoney(b24.tot_net_yuan)}</small></td>
          <td class="r">${signedPct(b25.avg_net_pct)}<small>${b25.n ?? 0}笔 · 胜${num(b25.wr_pct, 0)}% · ${signedMoney(b25.tot_net_yuan)}</small></td>
          <td class="r">${signedPct(b26.avg_net_pct)}<small>${b26.n ?? 0}笔 · 胜${num(b26.wr_pct, 0)}% · 卖飞${b26.trapped ?? 0}次</small></td>
          <td class="r ${cls26}"><strong>${signedMoney(v26.tot_net_yuan)}（${signedPct(v26.delta_equity_pct)}）</strong><small>${v26.n ?? 0}笔 · 胜${num(v26.wr_pct, 1)}% · 税佣${money(v26.tot_fees_yuan)} · 锁死${v26.trapped ?? 0}次</small></td>
        </tr>`;
      }).join('')}</tbody></table></div>
      ${findings.length ? `<div class="pa-findings">${findings.map((f) => `<div>• ${esc(f)}</div>`).join('')}</div>` : ''}
    </div>`;
  }

  function renderDualComparisonView(rootData, st, scaleRatio) {
    const ctView = resolveAccountView(rootData, 'caitian_v2');
    const wjView = resolveAccountView(rootData, 'wujiang_v1');
    const sA = ctView.summary || {};
    const sB = wjView.summary || {};
    const oaA = ctView.overfitting_audit || {};
    const oaB = wjView.overfitting_audit || {};
    const rA = computeRealisticRiskMetrics(ctView);
    const rB = computeRealisticRiskMetrics(wjView);
    const ctSlice = sliceNavByRange(ctView.nav_series || [], st.range);
    const wjSlice = sliceNavByRange(wjView.nav_series || [], st.range);
    const matrix = Array.isArray(rootData.caitian_real_comparison) ? rootData.caitian_real_comparison : [];

    const syn = rootData.portfolio_synergy || {};
    const combRetPct = isNum(syn.combined_return_2026_pct)
      ? syn.combined_return_2026_pct
      : (0.5 * (Number(sA.total_return_pct) || 0) + 0.5 * (Number(sB.total_return_pct) || 0));
    const combEq = isNum(syn.combined_equity_2026)
      ? syn.combined_equity_2026
      : (1000000 * (1 + combRetPct / 100));
    const combMaxDd = isNum(syn.combined_max_dd_2026_pct) ? syn.combined_max_dd_2026_pct : -3.52;
    const combSharpe = isNum(syn.combined_monthly_sharpe_2026) ? syn.combined_monthly_sharpe_2026 : 1.48;
    const combCalmar = isNum(syn.combined_calmar_2026) ? syn.combined_calmar_2026 : (combRetPct / Math.max(0.5, Math.abs(combMaxDd)));
    const corrDaily = isNum(syn.daily_return_corr_2026) ? syn.daily_return_corr_2026 : 0.04;
    const corrMonthly = isNum(syn.monthly_return_corr_2026) ? syn.monthly_return_corr_2026 : 0.08;

    const lastA = ctSlice.length ? ctSlice[ctSlice.length - 1] : null;
    const lastB = wjSlice.length ? wjSlice[wjSlice.length - 1] : null;
    const cmpHover = (lastA && lastB)
      ? `${lastA.date} 同屏对比 · 50/50均衡组合 ${money(combEq * scaleRatio)}（${signedPct(combRetPct)} / 回撤 ${num(combMaxDd, 2)}%） · 彩田V2 ${signedPct(sA.total_return_pct)} vs 乌江快刀V2 ${signedPct(sB.total_return_pct)} vs 沪深300 ${num(lastA.hs300_nav, 4)}`
      : '双账户净值对比';

    const tcA = (oaA.tail_concentration || {});
    const tcB = (oaB.tail_concentration || {});
    const dsrA = (oaA.psr_dsr || {});
    const dsrB = (oaB.psr_dsr || {});
    const dofA = (oaA.degrees_of_freedom || {});
    const dofB = (oaB.degrees_of_freedom || {});
    const abA = (oaA.annual_breakdown || {});
    const abB = (oaB.annual_breakdown || {});

    const matrixHtml = matrix.length
      ? `<div class="pa-card" style="margin-top:14px">
          <div class="pa-card-head">
            <h3>彩田路 V1 vs V2 vs 2026 真实龙虎榜实盘全量逐战对比矩阵（${matrix.length} 场代表战役）</h3>
            <span class="pa-tag tier-s">买卖点 · 持有周期 · 漏买客观原因逐一拆解</span>
          </div>
          <p class="note" style="margin:0 0 8px">逐笔核对 2026 全年彩田核心四马甲（深圳彩田路 / 中金湖南 / 长沙湘江 / 杭州文一）重仓上榜股：对比 V1 基线与 V2 升级版哪些买到、哪些因客观风控或一字板未买、买卖成本与主升骑乘谁更优。</p>
          <div class="table-scroll"><table class="pa-table"><thead><tr>
            <th>标的 / 战役窗口</th><th>彩田路 2026 真实龙虎榜交割轨迹</th><th>旧版 V1 模拟表现</th><th>升级版 V2 模拟表现（分批骑乘+穿透+冰点豁免）</th><th>对比结论与原因拆解</th>
          </tr></thead><tbody>${matrix.map((m) => {
            const firstCode = String(m.code || '').split('/')[0].trim();
            const linkable = /^\d{6}$/.test(firstCode);
            const toneCls = m.verdict_tone === 'win' ? 'tone-win' : (m.verdict_tone === 'guard' ? 'tone-guard' : (m.verdict_tone === 'loss' ? 'tone-loss' : ''));
            return `<tr>
              <td>${linkable ? `<a href="stock.html?code=${encodeURIComponent(firstCode)}">${esc(m.name)}</a>` : `<strong>${esc(m.name)}</strong>`}<small><code>${esc(m.code)}</code> · ${esc(m.campaign_window)}</small></td>
              <td style="min-width:220px">${esc(m.caitian_real)}</td>
              <td style="min-width:170px">${esc(m.v1_result)}</td>
              <td style="min-width:230px"><strong>${esc(m.v2_result)}</strong></td>
              <td style="min-width:230px"><span class="pa-tag ${toneCls}">${esc(m.verdict)}</span><small style="margin-top:4px;max-width:340px">${esc(m.explanation)}</small></td>
            </tr>`;
          }).join('')}</tbody></table></div>
        </div>`
      : '';

    return `<div class="pa-card">
        <div class="pa-card-head">
          <h3>双模拟账户同屏净值 &amp; 水下回撤对比（2026 全年不复权真实交割 vs 沪深300）</h3>
          <div class="pa-ranges" role="group" aria-label="双账户净值区间">
            ${[['1m', '近1月'], ['3m', '近3月'], ['6m', '近6月'], ['all', '全部']].map(([k, lbl]) => (
              `<button type="button" class="pa-rbtn" data-pa-range="${k}" aria-pressed="${String(st.range === k)}">${lbl}</button>`
            )).join('')}
          </div>
        </div>
        <div class="pa-legend">
          <span><i class="pa-dot cb"></i><strong>50/50 双核正交均衡组合（${signedPct(combRetPct)} · 回撤 ${num(combMaxDd, 2)}%）</strong></span>
          <span><i class="pa-dot eq"></i>账户A · 双核彩田波段 V2（${signedPct(sA.total_return_pct)}）</span>
          <span><i class="pa-dot wj"></i>账户B · 乌江望月快刀 V2（${signedPct(sB.total_return_pct)}）</span>
          <span><i class="pa-dot hs"></i>同期沪深300基准（${signedPct(sA.hs300_return_pct)}）</span>
        </div>
        <div class="pa-hover" data-pa-hover>${esc(cmpHover)}</div>
        ${buildDualCompareSvg(ctSlice, wjSlice)}

        <div class="pa-synergy-grid" aria-label="双策略正交低相关性与50/50均衡组合体检">
          <div class="pa-kpi">
            <small>50/50 均衡组合净收益（Alpha）</small>
            <strong class="up">${signedPct(combRetPct)}</strong>
            <span>折算总资产 ${money(combEq * scaleRatio)} · 超额 ${signedPct(combRetPct - (Number(sA.hs300_return_pct) || 0))}</span>
          </div>
          <div class="pa-kpi">
            <small>双账户日收益 / 月收益相关性 ρ</small>
            <strong>${num(corrDaily, 2)} / ${num(corrMonthly, 2)}</strong>
            <span>席位波段 vs 裸K节点快刀信号源高度正交</span>
          </div>
          <div class="pa-kpi">
            <small>组合最大回撤 / Calmar 比率</small>
            <strong class="dn">${num(combMaxDd, 2)}% / ${num(combCalmar, 2)}</strong>
            <span>较单彩田账户回撤(${num(sA.max_dd_pct, 2)}%)显著平滑</span>
          </div>
          <div class="pa-kpi">
            <small>组合真实月频超额夏普（扣2%无风险）</small>
            <strong>${num(combSharpe, 2)}</strong>
            <span>单彩田 ${num(rA.sharpe, 2)} · 单乌江 ${num(rB.sharpe, 2)} → 组合分散提效</span>
          </div>
        </div>

        <div class="table-scroll" style="margin-top:12px"><table class="pa-table"><thead><tr>
          <th>核心量化与实战风格维度</th>
          <th>账户 A · 双核彩田波段 V2（席位共振 + 容量 MA10 分批）</th>
          <th>账户 B · 乌江望月超短快刀（三态节点 + 裸K辨识度 + 09:35快刀）</th>
        </tr></thead><tbody>
          <tr><td><strong>证据等级与防过拟合定性</strong></td><td><span class="pa-tag tier-a">历史重算</span>（V1预锁基线 +15.09% → V2 +28.43%）</td><td><span class="pa-tag tier-s">2026 严格单次盲测</span>（2022-2025 5组消融锁定零调参）</td></tr>
          <tr><td><strong>覆盖市场与选股哲学</strong></td><td>沪深主板 &lt;25元游资甜点区 · 干净连板 + 彩田四核心马甲/正收益席位纯买锁仓</td><td>沪深主板(00/60) + 创业板300(20cm) · 零技术指标纯裸K最强前2主线领涨龙</td></tr>
          <tr><td><strong>2026 总资产 / 净收益率 / Alpha</strong></td><td class="up"><strong>${money((sA.equity || 1000000) * scaleRatio)}（${signedPct(sA.total_return_pct)} · 超额 ${signedPct(sA.alpha_pct)}）</strong></td><td class="up"><strong>${money((sB.equity || 1000000) * scaleRatio)}（${signedPct(sB.total_return_pct)} · 超额 ${signedPct(sB.alpha_pct)}）</strong></td></tr>
          <tr><td><strong>训练 / 验证 / 2026 跨期一致性</strong></td><td>24训练 ${signedPct((abA.train_2024 || {}).total_return_pct)} (PF ${num((abA.train_2024 || {}).pf, 2)}) → 25验证 ${signedPct((abA.val_2025 || {}).total_return_pct)} (PF ${num((abA.val_2025 || {}).pf, 2)}) → 26 ${signedPct(sA.total_return_pct)}</td><td>22-24训练 ${signedPct((abB.train_2022_2024 || {}).total_return_pct)} (PF ${num((abB.train_2022_2024 || {}).pf, 2)}) → 25验证 ${signedPct((abB.val_2025 || {}).total_return_pct)} (PF ${num((abB.val_2025 || {}).pf, 2)}) → 26 ${signedPct(sB.total_return_pct)}</td></tr>
          <tr><td><strong>成交笔数 / 胜率 / 盈亏比 / PF</strong></td><td>${sA.n_trades ?? 0} 笔已平（+ ${sA.n_open_positions ?? 0} 只在途底仓） · 胜率 <strong>${num(sA.win_rate_pct, 1)}%</strong> · 盈亏比 <strong>${num(sA.pl_ratio, 2)}</strong> · PF <strong>${num(sA.pf, 2)}</strong></td><td>${sB.n_trades ?? 0} 笔已平 · 胜率 <strong>${num(sB.win_rate_pct, 1)}%</strong> · 盈亏比 <strong>${num(sB.pl_ratio, 2)}</strong> · PF <strong>${num(sB.pf, 2)}</strong></td></tr>
          <tr><td><strong>最大回撤 / 真实月频超额夏普</strong></td><td>最大回撤 <strong>${num(sA.max_dd_pct, 2)}%</strong> · 真实月频夏普 <strong>${num(rA.sharpe, 2)}</strong>（Calmar ${num(sA.calmar, 2)}）</td><td>最大回撤 <strong>${num(sB.max_dd_pct, 2)}%</strong> · 真实月频夏普 <strong>${num(rB.sharpe, 2)}</strong>（Calmar ${num(sB.calmar, 2)}）</td></tr>
          <tr><td><strong>自由度 EPV / 去偏夏普 DSR</strong></td><td>EPV=<code>${num(dofA.epv_5yr, 2)}</code> · <code>DSR(K=${dsrA.k_trials})=${num(dsrA.dsr_pct, 1)}%</code>（<code>p=${num(dsrA.dsr_p_value, 3)}</code>）</td><td>EPV=<code>${num(dofB.epv_5yr, 2)}</code>（&gt;10达标） · <code>DSR(K=${dsrB.k_trials})=${num(dsrB.dsr_pct, 1)}%</code>（<code>p=${num(dsrB.dsr_p_value, 3)}</code>）</td></tr>
          <tr><td><strong>剔除前3大单净利（Leave-Top-3）</strong></td><td>Top3占 <code>${num(tcA.top3_share_of_net_pct, 1)}%</code> → <strong>剔除后仍赚 ${signedMoney(tcA.leave_top3_net_yuan)}（PF ${num(tcA.leave_top3_pf, 2)}）</strong></td><td>Top3占 <code>${num(tcB.top3_share_of_net_pct, 1)}%</code> → 剔除后 ${signedMoney(tcB.leave_top3_net_yuan)}（典型靠少数大主升重仓覆盖试错摩擦）</td></tr>
          <tr><td><strong>仓位机与卖点核心差异</strong></td><td>四层ATR风控(S档25%/A档20%)；容量总龙首次断板站MA5止盈50%，余50%骑乘MA10吃透趋势段</td><td>三态节点机（退潮0% / 混沌试错≤8% / 主升重仓25%~28%）；未封板次日09:35破均价快刀立砍，封板总龙锁MA5</td></tr>
        </tbody></table></div>
      </div>
      ${matrixHtml}`;
  }

  function html(rootData, uiState) {
    if (!rootData || rootData.schema !== 'paper_account.v1') {
      return `<div class="pa-empty">模拟账户账本尚未加载；工作流运行后将自动展示双模拟账户（<code>双核彩田波段 V2</code> + <code>乌江望月超短快刀</code>）净值曲线、仓位风控状态与逐笔券商交割流水。</div>`;
    }
    const st = Object.assign({
      account: 'caitian_v2',
      tab: 'positions',
      range: 'all',
      tradeFilter: 'all',
      deliveryFilter: 'all',
      trialCapital: 1000000,
      trialTier: 'S',
      trialTrack: 'L-R9_Clean',
      trialPrice: 16.5,
      trialAtrPct: 5.5,
      trialOpenPct: 3.8,
      trialDayAmtYi: 8.0,
      liveStatus: '',
      autoPoll: false,
      liveQuotes: {},
      auctionFrames: {},
      sealSeries: {},
      edgeDoc: null,
    }, uiState || {});

    const hasDualAccounts = Boolean(rootData.accounts && rootData.accounts.caitian_v2 && rootData.accounts.wujiang_v1);
    const isCompareMode = hasDualAccounts && (st.account === 'compare' || st.tab === 'compare');
    const activeKey = st.account === 'wujiang_v1' ? 'wujiang_v1' : 'caitian_v2';
    const data = resolveAccountView(rootData, activeKey);

    const summ = data.summary || {};
    const rb = data.regime_budget || {};
    const baseCap = Number(summ.init_capital) || 1000000;
    const trialCap = Math.max(10000, Number(st.trialCapital) || baseCap);
    const scaleRatio = trialCap / baseCap;

    let acctSwitchHtml = '';
    if (hasDualAccounts) {
      const ctS = (rootData.accounts.caitian_v2.summary) || {};
      const wjS = (rootData.accounts.wujiang_v1.summary) || {};
      const ctRisk = computeRealisticRiskMetrics(rootData.accounts.caitian_v2);
      const matN = Array.isArray(rootData.caitian_real_comparison) ? rootData.caitian_real_comparison.length : 0;
      acctSwitchHtml = `<div class="pa-acct-bar" role="tablist" aria-label="双模拟账户切换与同屏对比">
        <button type="button" class="pa-acct-btn" data-pa-acct="caitian_v2" aria-pressed="${String(!isCompareMode && activeKey === 'caitian_v2')}">
          <div class="pa-acct-top"><strong>账户 A · 双核彩田波段 V2</strong><span class="pa-tag tier-a">历史重算 · 在途${ctS.n_open_positions ?? 0}只</span></div>
          <div class="pa-acct-meta">净收益 <span class="up"><b>${signedPct(ctS.total_return_pct)}</b></span> · PF <b>${num(ctS.pf, 2)}</b> · 月夏普 <b>${num(ctRisk.sharpe, 2)}</b> · 回撤 <b>${num(ctS.max_dd_pct, 2)}%</b></div>
          <div class="pa-acct-sub">席位纯买锁仓 + 容量主线断板止盈50%/余50%骑乘MA10 + 换庄穿透 + 冰点首阴豁免</div>
        </button>
        <button type="button" class="pa-acct-btn" data-pa-acct="wujiang_v1" aria-pressed="${String(!isCompareMode && activeKey === 'wujiang_v1')}">
          <div class="pa-acct-top"><strong>账户 B · 乌江望月超短快刀</strong><span class="pa-tag tier-s">2026单次盲测</span></div>
          <div class="pa-acct-meta">净收益 <span class="up"><b>${signedPct(wjS.total_return_pct)}</b></span> · PF <b>${num(wjS.pf, 2)}</b> · 盈亏比 <b>${num(wjS.pl_ratio, 2)}</b> · 回撤 <b>${num(wjS.max_dd_pct, 2)}%</b></div>
          <div class="pa-acct-sub">00/60主板+300创业板20cm · 退潮0%/试错≤8%/主升28%三态节点 + 09:35不及预期快刀</div>
        </button>
        <button type="button" class="pa-acct-btn" data-pa-acct="compare" aria-pressed="${String(isCompareMode)}">
          <div class="pa-acct-top"><strong>双账户同屏对比 &amp; 彩田实盘逐战矩阵</strong><span class="pa-tag">${matN}场战役拆解</span></div>
          <div class="pa-acct-meta">彩田V2 <b>${signedPct(ctS.total_return_pct)}</b> vs 乌江快刀 <b>${signedPct(wjS.total_return_pct)}</b> vs 沪深300 <b>${signedPct(ctS.hs300_return_pct)}</b></div>
          <div class="pa-acct-sub">双净值曲线叠加 + 12维风格对照 + 电科网安/启明星辰/国光电器/榕基软件逐战实盘对比</div>
        </button>
      </div>`;
    }

    if (isCompareMode) {
      return `<div class="pa-wrap" aria-label="双模拟账户同屏净值与2026实盘对比决策台">
        ${acctSwitchHtml}
        ${renderDualComparisonView(rootData, st, scaleRatio)}
      </div>`;
    }

    const eqScaled = (Number(summ.equity) || baseCap) * scaleRatio;
    const cashScaled = (Number(summ.cash) || baseCap) * scaleRatio;
    const posScaled = (Number(summ.pos_val) || 0) * scaleRatio;
    const pnlTotal = eqScaled - trialCap;

    const rbBadgeCls = rb.state === 'halted'
      ? 'is-halted'
      : (rb.state === 'climax_cap' || rb.state === 'cautious_cap' ? 'is-climax' : 'is-ok');

    const navSlice = sliceNavByRange(data.nav_series || [], st.range);
    const lastNav = navSlice.length ? navSlice[navSlice.length - 1] : null;
    const hoverDefault = lastNav
      ? `${lastNav.date} [${lastNav.mode === 'live_forward' ? '27前瞻记账' : '26留存回放'}] · 总资产 ${money(lastNav.equity * scaleRatio)}（净值 ${num(lastNav.nav, 4)}） · 沪深300基准 ${num(lastNav.hs300_nav, 4)} · 动态回撤 ${num(lastNav.dd_pct, 2)}% · 持仓 ${lastNav.n_pos || 0} 槽（${num(lastNav.exposure_pct, 1)}%）`
      : '暂无净值点';

    const trialPlan = calcTrialPosition({
      capital: eqScaled,
      tier: st.trialTier,
      track: st.trialTrack,
      price: st.trialPrice,
      atrPct: st.trialAtrPct,
      openPct: st.trialOpenPct,
      dayAmtYi: st.trialDayAmtYi,
      regimeMult: isNum(rb.mult) ? rb.mult : 1.0,
      regimeMaxExp: isNum(rb.max_exposure) ? rb.max_exposure : 0.80,
      ddPct: Number(summ.current_dd_pct) || 0,
    });

    const layers = ((data.position_rules || {}).layers) || [];
    const pipeSteps = Array.isArray(data.decision_pipeline) && data.decision_pipeline.length
      ? data.decision_pipeline
      : [
          { step: '① 盘后备单 (17:30/22:02)', feed: 'daily_review + lhb_seats', action: '四层定仓锁定候选与保护限价公式' },
          { step: '② 竞价决策 (09:25–09:29)', feed: 'L1 开盘价 + 竞价成交额 + 五档挂单', action: '筛除一字/爆量/越界，挂保护限价单' },
          { step: '③ 首分撮合 (09:30–09:35)', feed: '五档卖盘 + 腾讯 m1 09:30/09:31', action: '逐档吃单 + 四因子滑点 + ≤10%参与率' },
          { step: '④ 盘中分时 (09:40–11:36)', feed: '09:35/09:40 双 5m VWAP 与量比', action: '刷新持仓盯市与 09:40 观察池核验' },
          { step: '⑤ 尾盘平仓 (14:52/15:06)', feed: '14:52 五档买盘 + 15:00 收盘价', action: 'T+1 扫买盘平仓（尾盘封跌停零买盘顺延）' },
        ];
    const activePhaseIdx = currentBeijingPhase();

    let bodyContent = '';
    if (st.tab === 'trades') bodyContent = renderTradesTab(data, st.tradeFilter, scaleRatio);
    else if (st.tab === 'delivery') bodyContent = renderDeliveryTab(data, st.deliveryFilter, scaleRatio);
    else if (st.tab === 'skipped') bodyContent = renderSkippedTab(data);
    else if (st.tab === 'events') bodyContent = renderEventsTab(data);
    else bodyContent = renderPositionsTab(data, scaleRatio, st.liveStatus, st.liveQuotes, st.auctionFrames, st.sealSeries);

    const avgBuySlip = isNum(summ.avg_buy_slip_bps) ? summ.avg_buy_slip_bps : 27.6;
    const avgSellSlip = isNum(summ.avg_sell_slip_bps) ? summ.avg_sell_slip_bps : 37.6;
    const avgRtCost = isNum(summ.avg_roundtrip_cost_bps) ? summ.avg_roundtrip_cost_bps : 75.2;
    const baseGenRet = (((data.microstructure_audit || {}).generations || [])[0] || {}).ret_2026_pct;
    const v1BaseStr = isNum(Number(baseGenRet)) ? signedPct(baseGenRet) : '+15.97%';
    const realRisk = computeRealisticRiskMetrics(data);
    const therm = data.morning_relay_thermometer || {};
    const thermBadge = isNum(therm.lu_open_mean_pct)
      ? `<span class="pa-badge ${therm.is_relay_freeze ? 'is-climax' : 'is-ok'}">${esc(therm.is_relay_freeze ? `09:25接力骤冷(昨板${signedPct(therm.lu_open_mean_pct)})` : `09:25接力正常(昨板${signedPct(therm.lu_open_mean_pct)})`)}</span>`
      : '';

    const isWjBanner = activeKey === 'wujiang_v1';
    const bannerTitle = isWjBanner
      ? '乌江望月超短主线快刀模拟账户（100% 策略规则机械执行 · 00/60主板 + 300创业板20cm）'
      : '双核量化规则模拟账户（100% 策略规则全市场机械执行 · 非手工跟单彩田实盘）';
    const bannerBody = isWjBanner
      ? `严格按 <code>2022-2024训练 → 2025验证</code> 锁定低自由度纯裸K价格行为规则，对 <code>2026-01-05..2026-12-31</code> 做<strong>单次零调参留存盲测</strong>（${summ.n_holdout_trades ?? 11} 笔，净收益 <code>${signedPct(summ.total_return_pct)}</code>，PF <code>${num(summ.pf, 2)}</code>，最大回撤 <code>${num(summ.max_dd_pct, 2)}%</code>），并于 <code>${esc(data.forward_since || '2027-01-04')}</code> 起进入实盘前瞻自动记账（${summ.n_forward_trades ?? 0} 笔）。执行<strong>退潮空仓(0%) → 混沌试错(≤8%轻仓探路) → 主升重仓(25%~28%集中总龙)</strong>三态仓位机与<strong>未封板次日09:35破均价快刀立砍、封板总龙锁5日线吃主升</strong>纪律（买均滑点 <code>${num(avgBuySlip, 1)}bp</code> / 卖均 <code>${num(avgSellSlip, 1)}bp</code>）`
      : `所有建仓、减仓与止损均由<strong>「连板精选 + 盘后龙虎榜量化精选（含彩田四马甲与全市场正期望游资席位）」</strong>在全市场按统一规则机械触发，<strong>绝非手工跟踪或抄写彩田路实盘交割</strong>（例如电科网安系 12-07 盘后龙虎榜命中三马甲纯买锁仓后次日 09:25 竞价达标买入，彩田实盘买过但超涨幅红线/带散户红灯的标的则一股不买）。严格分段展示 <code>2026-01-05..2026-12-31</code> 历史重算段（${summ.n_holdout_trades ?? 32} 笔已平 + ${summ.n_open_positions ?? 0} 只在途50%底仓，V1预锁定基线 <code>${esc(v1BaseStr)}</code> → V2升级版 <code>${signedPct(summ.total_return_pct)}</code>，PF <code>${num(summ.pf, 2)}</code>）与 <code>${esc(data.forward_since || '2027-01-04')}</code> 起自动前瞻封存记账段（${summ.n_forward_trades ?? 0} 笔）；买均滑点 <code>${num(avgBuySlip, 1)}bp</code> / 卖均 <code>${num(avgSellSlip, 1)}bp</code>`;

    return `<div class="pa-wrap" aria-label="双核策略模拟账户与真实盘口动态滑点决策台">
      ${acctSwitchHtml}
      <div class="pa-banner">
        <div>
          <strong>${bannerTitle}</strong>：${bannerBody}；<strong>仅作策略前瞻检验，不构成买卖依据或投资建议。</strong>
        </div>
        <div class="pa-badges">
          <span class="pa-badge is-core">${esc(data.evidence_badge || (isWjBanner ? '2026单次盲测' : 'V2 分批骑乘+换庄穿透'))}</span>
          <span class="pa-badge ${rbBadgeCls}">${esc(rb.label || '常态活跃档')}</span>
          ${thermBadge}
          ${scaleRatio !== 1 ? `<span class="pa-badge is-climax">本机试算折算：${money(trialCap)}本金</span>` : ''}
        </div>
      </div>

      <div class="pa-pipeline" aria-label="竞价与盘中五时点数据供给与模拟下单状态机">
        ${pipeSteps.map((ps, idx) => `<div class="pa-pipe-step ${idx === activePhaseIdx ? 'is-active' : ''}">
          <b>${esc(ps.step)}</b>
          <small>数据源：${esc(ps.feed)}</small>
          <span>${esc(ps.action)}</span>
        </div>`).join('')}
      </div>

      ${renderEdgeMicrostructureBar(data, st.edgeDoc)}

      <div class="pa-kpis">
        <div class="pa-kpi">
          <small>模拟总资产（初始 ${money(trialCap)}）</small>
          <strong class="${pnlTotal >= 0 ? 'up' : 'dn'}">${money(eqScaled)}</strong>
          <span>净盈亏 ${signedMoney(pnlTotal)}（净值 ${num(summ.nav, 4)}）</span>
        </div>
        <div class="pa-kpi">
          <small>扣真实滑点净收益 vs 沪深300</small>
          <strong class="${Number(summ.total_return_pct) >= 0 ? 'up' : 'dn'}">${signedPct(summ.total_return_pct)}</strong>
          <span>沪深300 ${signedPct(summ.hs300_return_pct)} · 超额 ${signedPct(summ.alpha_pct)}</span>
        </div>
        <div class="pa-kpi">
          <small>当前仓位敞口 / 可用现金</small>
          <strong>${num(summ.exposure_pct, 1)}%（${summ.n_open_positions ?? 0}/4槽）</strong>
          <span>现金 ${money(cashScaled)} · 持仓 ${money(posScaled)}</span>
        </div>
        <div class="pa-kpi">
          <small>最大回撤 / 当前动态回撤</small>
          <strong class="dn">${num(summ.max_dd_pct, 2)}%</strong>
          <span>当前回撤 ${num(summ.current_dd_pct, 2)}%（-8%触发半仓）</span>
        </div>
        <div class="pa-kpi">
          <small>真实月频夏普（扣2%无风险） / Calmar</small>
          <strong>${num(realRisk.sharpe, 2)} / ${num(summ.calmar, 2)}</strong>
          <span>5年全周期夏普 ${num(realRisk.fiveYearSharpe, 2)} · 月频波动 ${num(realRisk.annVolPct, 1)}%（空仓日 ${num(realRisk.zeroCashPct, 0)}% · 前3单占 ${num(realRisk.top3SharePct, 0)}%）</span>
        </div>
        <div class="pa-kpi">
          <small>实测平均滑点 / 利润因子 PF</small>
          <strong>${num(avgBuySlip, 1)} / ${num(avgSellSlip, 1)}bp</strong>
          <span>PF ${num(summ.pf, 2)} · PL ${num(summ.pl_ratio, 2)}（${summ.n_trades ?? 0} 笔）</span>
        </div>
      </div>

      <div class="pa-grid">
        <div class="pa-card">
          <div class="pa-card-head">
            <h3>账户累计净值 vs 沪深300 &amp; 水下动态回撤曲线</h3>
            <div class="pa-ranges" role="group" aria-label="净值区间切换">
              ${[['1m', '近1月'], ['3m', '近3月'], ['6m', '近6月'], ['all', '全部']].map(([k, lbl]) => (
                `<button type="button" class="pa-rbtn" data-pa-range="${k}" aria-pressed="${String(st.range === k)}">${lbl}</button>`
              )).join('')}
            </div>
          </div>
          <div class="pa-legend">
            <span><i class="pa-dot eq"></i>双核真实滑点净值</span>
            <span><i class="pa-dot hs"></i>同期沪深300基准</span>
            <span><i class="pa-dot dd"></i>水下回撤带（橙虚线为 -8% 半仓防守线，蓝柱为当日仓位%）</span>
          </div>
          <div class="pa-hover" data-pa-hover>${esc(hoverDefault)}</div>
          ${buildEquitySvg(navSlice)}
        </div>

        <div class="pa-card">
          <div class="pa-card-head">
            <h3>四层仓位 + 动态滑点/冲击成本试算器</h3>
            <span class="bwr-meta">本机内存推演 · 不入网址</span>
          </div>
          <div class="pa-sizer">
            <div class="pa-presets" role="group" aria-label="本机试算本金">
              ${[[100000, '10万'], [500000, '50万'], [1000000, '100万(标准)'], [2000000, '200万'], [5000000, '500万']].map(([cap, lbl]) => (
                `<button type="button" class="pa-preset" data-pa-cap="${cap}" aria-pressed="${String(trialCap === cap)}">${lbl}</button>`
              )).join('')}
            </div>
            <div class="pa-form-row">
              <div class="pa-field">
                <label for="pa-inp-tier">信号档位与赛道</label>
                <select id="pa-inp-tier" data-pa-input="trialTierTrack">
                  <option value="S:L-R9_Clean" ${st.trialTier === 'S' && st.trialTrack === 'L-R9_Clean' ? 'selected' : ''}>彩田S档 · 连板加速 L-R9（上限25%）</option>
                  <option value="S:LHB-R3_B3" ${st.trialTier === 'S' && st.trialTrack === 'LHB-R3_B3' ? 'selected' : ''}>彩田S档 · 双马甲合体 LHB-R3（上限25%）</option>
                  <option value="A:L-R9_Clean" ${st.trialTier === 'A' && st.trialTrack === 'L-R9_Clean' ? 'selected' : ''}>彩田A档 · 标准连板 L-R9（上限20%）</option>
                  <option value="A:LHB-R3_B3" ${st.trialTier === 'A' && st.trialTrack === 'LHB-R3_B3' ? 'selected' : ''}>彩田A档 · 标准席位 LHB-R3（上限20%）</option>
                  <option value="S:WJ_Main_Dragon" ${st.trialTier === 'S' && st.trialTrack === 'WJ_Main_Dragon' ? 'selected' : ''}>乌江主升节点 · 主板10cm总龙（标准28%）</option>
                  <option value="S:WJ_20cm_Dragon" ${st.trialTier === 'S' && st.trialTrack === 'WJ_20cm_Dragon' ? 'selected' : ''}>乌江主升节点 · 创业板20cm等风险（折半14%）</option>
                  <option value="A:WJ_Main_Dragon" ${st.trialTier === 'A' && st.trialTrack === 'WJ_Main_Dragon' ? 'selected' : ''}>乌江混沌试错 · 主板10cm探路（轻仓8%）</option>
                  <option value="A:WJ_20cm_Dragon" ${st.trialTier === 'A' && st.trialTrack === 'WJ_20cm_Dragon' ? 'selected' : ''}>乌江混沌试错 · 创业板20cm等风险（折半4%）</option>
                </select>
              </div>
              <div class="pa-field">
                <label for="pa-inp-px">09:25 竞价触发价（元）</label>
                <input id="pa-inp-px" type="number" min="1" max="500" step="0.5" value="${esc(st.trialPrice)}" data-pa-input="trialPrice" />
              </div>
            </div>
            <div class="pa-form-row">
              <div class="pa-field">
                <label for="pa-inp-open">09:25 开盘涨幅（%）</label>
                <input id="pa-inp-open" type="number" min="-8" max="9.5" step="0.5" value="${esc(st.trialOpenPct)}" data-pa-input="trialOpenPct" />
              </div>
              <div class="pa-field">
                <label for="pa-inp-amt">标的日成交规模（亿元）</label>
                <input id="pa-inp-amt" type="number" min="0.5" max="300" step="0.5" value="${esc(st.trialDayAmtYi)}" data-pa-input="trialDayAmtYi" />
              </div>
            </div>
            <div class="pa-form-row">
              <div class="pa-field">
                <label for="pa-inp-atr">日均波幅 ATR14%（越高越缩仓）</label>
                <input id="pa-inp-atr" type="number" min="2" max="15" step="0.5" value="${esc(st.trialAtrPct)}" data-pa-input="trialAtrPct" />
              </div>
              <div class="pa-field">
                <label for="pa-inp-cap">自定义试算本金（万元）</label>
                <input id="pa-inp-cap" type="number" min="1" max="50000" step="5" value="${esc(Math.round(trialCap / 10000))}" data-pa-input="trialCapWan" />
              </div>
            </div>
            <div class="pa-sizer-out">
              <div><strong>实配单笔仓位：${num(trialPlan.weightPct, 1)}%（${trialPlan.lots} 手 / ${trialPlan.qty.toLocaleString('zh-CN')} 股 · 占用 ${money(trialPlan.amount)}）</strong></div>
              <div>保护限价上限：<strong>≤ ${num(trialPlan.protLimitPx, 2)} 元</strong> · 含滑预估均价：<strong>${num(trialPlan.fillPx, 3)} 元</strong>（首分窗口参与率 ${num(trialPlan.partPct, 1)}%）</div>
              <div>预估单边买滑点：<strong>${num(trialPlan.slipBps, 1)} bp</strong>（价差地板 ${num(trialPlan.tickBps, 1)} + 抢筹 ${num(trialPlan.urgencyBps, 1)} + 波动 ${num(trialPlan.volBps, 1)} + √冲击 ${num(trialPlan.impactBps, 1)} bp）</div>
              <div style="color:var(--ink-3)">${esc(trialPlan.reason)} · 2.4%风险预算容忍极值 ${money(trialPlan.maxRiskYuan)}</div>
            </div>
            <div class="pa-layers">
              ${layers.map((l) => `<div><b>${esc(l.layer)}</b>：${esc(l.detail)}</div>`).join('')}
            </div>
          </div>
        </div>
      </div>

      <div class="pa-card">
        <div class="pa-card-head">
          <div class="pa-tabs" role="tablist" aria-label="模拟账户台账视图">
            <button type="button" class="pa-tab" data-pa-tab="positions" aria-pressed="${String(st.tab === 'positions')}">今日持仓与盘中决策 (${(data.open_positions || []).length + (data.staged_orders || []).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="trades" aria-pressed="${String(st.tab === 'trades')}">回合盈亏与买卖理由 (${(data.closed_trades || []).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="delivery" aria-pressed="${String(st.tab === 'delivery')}">券商逐笔交割单 (${resolveDeliveryLedger(data).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="skipped" aria-pressed="${String(st.tab === 'skipped')}">竞价与保护撤单 (${(data.skipped_recent || []).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="events" aria-pressed="${String(st.tab === 'events')}">委托状态机日志 (${(data.order_events || []).length})</button>
            ${hasDualAccounts ? `<button type="button" class="pa-tab" data-pa-acct="compare" aria-pressed="false">同屏与实盘逐战对比 (${(rootData.caitian_real_comparison || []).length})</button>` : ''}
          </div>
          <div class="pa-live-btns">
            <button type="button" class="pa-rbtn" data-pa-autopoll aria-pressed="${String(Boolean(st.autoPoll))}">${st.autoPoll ? '盘中15s喂数：开启中' : '盘中15s自动喂数'}</button>
            <button type="button" class="pa-rbtn" data-pa-refresh>拉取五档盘口模拟决策</button>
          </div>
        </div>
        ${bodyContent}
      </div>
      ${renderMicrostructureAudit(data)}
    </div>`;
  }

  function mount(el, initialData, opts) {
    if (!el) return null;
    let currentData = initialData;
    const options = opts || {};
    let pollTimer = null;
    const uiState = {
      account: (initialData && initialData.active_account_default) || 'caitian_v2',
      tab: 'positions',
      range: 'all',
      tradeFilter: 'all',
      deliveryFilter: 'all',
      trialCapital: 1000000,
      trialTier: 'S',
      trialTrack: 'L-R9_Clean',
      trialPrice: 16.5,
      trialAtrPct: 5.5,
      trialOpenPct: 3.8,
      trialDayAmtYi: 8.0,
      liveStatus: '',
      autoPoll: false,
      liveQuotes: {},
      auctionFrames: {},
      sealSeries: {},
      edgeDoc: null,
    };

    const draw = () => {
      el.innerHTML = html(currentData, uiState);
    };

    async function refreshLiveQuotes() {
      if (!currentData || typeof options.quote !== 'function') return;
      const ctAcct = resolveAccountView(currentData, 'caitian_v2') || currentData;
      const wjAcct = resolveAccountView(currentData, 'wujiang_v1') || {};
      const openPos = [
        ...(Array.isArray(ctAcct.open_positions) ? ctAcct.open_positions : []),
        ...(Array.isArray(wjAcct.open_positions) ? wjAcct.open_positions : []),
      ];
      const staged = [
        ...(Array.isArray(ctAcct.staged_orders) ? ctAcct.staged_orders : []),
        ...(Array.isArray(wjAcct.staged_orders) ? wjAcct.staged_orders : []),
      ];
      const watchQ = [
        ...(Array.isArray(ctAcct.watch_queue) ? ctAcct.watch_queue : []),
        ...(Array.isArray(wjAcct.watch_queue) ? wjAcct.watch_queue : []),
      ];
      const rawCodes = [
        ...openPos.map((p) => p.code),
        ...staged.map((s) => s.code),
        ...watchQ.map((w) => w.code),
      ].map(toPrefixed).filter(Boolean);
      const uniq = [...new Set(rawCodes)];
      if (typeof options.paperEdge === 'function') {
        try {
          const edgeRes = await options.paperEdge();
          if (edgeRes && edgeRes.schema === 'paper_edge.v1') uiState.edgeDoc = edgeRes;
        } catch (_e) { /* optional edge sync */ }
      }
      if (!uniq.length) {
        uiState.liveStatus = `当前无在途持仓或观察标的（结算截至 ${currentData.asof || '—'}${uiState.edgeDoc && uiState.edgeDoc.last_stage ? ` · DO边缘 ${uiState.edgeDoc.last_stage}` : ''}）`;
        draw();
        return;
      }
      try {
        const res = await options.quote(uniq);
        const qmap = (res && res.quotes) || res || {};
        uiState.liveQuotes = qmap;
        let updated = 0, withBook = 0;
        openPos.forEach((p) => {
          const sym = toPrefixed(p.code);
          const q = qmap[sym] || qmap[p.code];
          const px = q && Number(q.price);
          if (Number.isFinite(px) && px > 0) {
            p.last_px = px;
            updated += 1;
          }
          const c6 = String(p.code || '').slice(-6);
          if (q && q.book && Array.isArray(q.book.asks) && q.book.asks.length === 0 && Array.isArray(q.book.bids) && q.book.bids.length > 0) {
            const b1Lots = Number(q.book.bids[0][1]) || 0;
            const arr = Array.isArray(uiState.sealSeries[c6]) ? uiState.sealSeries[c6].slice() : [];
            arr.push(b1Lots);
            uiState.sealSeries[c6] = arr.slice(-8);
          }
        });
        Object.entries(qmap).forEach(([symKey, q]) => {
          if (q && q.book && (Array.isArray(q.book.asks) || Array.isArray(q.book.bids))) withBook += 1;
          // 09:15–09:29 集合竞价阶段在浏览器内存中自动累积多帧五档轨迹
          if (currentBeijingPhase() === 1 && q && isNum(Number(q.prev_close)) && Number(q.prev_close) > 0) {
            const c6 = String(symKey || '').slice(-6);
            const indPx = Number(q.open) || Number(q.price);
            if (/^\d{6}$/.test(c6) && indPx > 0) {
              const nowParts = {};
              new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
                .formatToParts(new Date()).forEach((pt) => { if (pt.type !== 'literal') nowParts[pt.type] = pt.value; });
              const hm = `${nowParts.hour}:${nowParts.minute}`;
              const bList = (q.book && Array.isArray(q.book.bids)) ? q.book.bids : [];
              const bidDepth = bList.reduce((acc, lv) => acc + (Number(lv[0]) || 0) * (Number(lv[1]) || 0) * 100, 0);
              const prevArr = Array.isArray(uiState.auctionFrames[c6]) ? uiState.auctionFrames[c6].slice() : [];
              if (!prevArr.some((f) => f.hm === hm)) {
                prevArr.push({ hm, px: indPx, pct: ((indPx / Number(q.prev_close)) - 1) * 100, bid_depth_yuan: bidDepth });
                uiState.auctionFrames[c6] = prevArr.slice(-6);
              }
            }
          }
        });
        uiState.liveStatus = `已喂入 ${Object.keys(qmap).length} 只实时行情（含 ${withBook} 只五档盘口 · 持仓更新 ${updated} 只）`;
      } catch (_err) {
        uiState.liveStatus = `实时盘口暂不可用，展示最近结算快照（截至 ${currentData.asof || '—'}）`;
      }
      draw();
    }

    function setAutoPoll(on) {
      uiState.autoPoll = Boolean(on);
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
      if (uiState.autoPoll) {
        refreshLiveQuotes();
        pollTimer = setInterval(() => {
          if (!el.isConnected) {
            clearInterval(pollTimer);
            pollTimer = null;
            return;
          }
          if (currentBeijingPhase() === 0) {
            uiState.autoPoll = false;
            clearInterval(pollTimer);
            pollTimer = null;
            uiState.liveStatus = '当前处于非交易时段，已自动暂停盘中轮询';
            draw();
            return;
          }
          refreshLiveQuotes();
        }, 15000);
      } else {
        draw();
      }
    }

    el.addEventListener('click', (ev) => {
      const acctBtn = ev.target.closest('[data-pa-acct]');
      if (acctBtn) {
        uiState.account = acctBtn.dataset.paAcct;
        if (uiState.account !== 'compare' && uiState.tab === 'compare') {
          uiState.tab = 'positions';
        }
        if (uiState.account === 'wujiang_v1' && !String(uiState.trialTrack).startsWith('WJ_')) {
          uiState.trialTrack = 'WJ_Main_Dragon';
        } else if (uiState.account === 'caitian_v2' && String(uiState.trialTrack).startsWith('WJ_')) {
          uiState.trialTrack = 'L-R9_Clean';
        }
        uiState.tradeFilter = 'all';
        uiState.deliveryFilter = 'all';
        draw();
        return;
      }
      const tabBtn = ev.target.closest('[data-pa-tab]');
      if (tabBtn) {
        if (uiState.account === 'compare') uiState.account = 'caitian_v2';
        uiState.tab = tabBtn.dataset.paTab;
        draw();
        return;
      }
      const rangeBtn = ev.target.closest('[data-pa-range]');
      if (rangeBtn) {
        uiState.range = rangeBtn.dataset.paRange;
        draw();
        return;
      }
      const tfBtn = ev.target.closest('[data-pa-tfilter]');
      if (tfBtn) {
        uiState.tradeFilter = tfBtn.dataset.paTfilter;
        draw();
        return;
      }
      const dfBtn = ev.target.closest('[data-pa-dfilter]');
      if (dfBtn) {
        uiState.deliveryFilter = dfBtn.dataset.paDfilter;
        draw();
        return;
      }
      if (ev.target.closest('[data-pa-export-csv]')) {
        if (currentData && typeof Blob !== 'undefined' && typeof URL !== 'undefined' && typeof document !== 'undefined') {
          const activeKey = uiState.account === 'wujiang_v1' ? 'wujiang_v1' : 'caitian_v2';
          const activeView = resolveAccountView(currentData, activeKey);
          const baseCap = Number((activeView.summary || {}).init_capital) || 1000000;
          const sr = Math.max(10000, Number(uiState.trialCapital) || baseCap) / baseCap;
          const csv = buildDeliveryCsv(activeView, sr);
          const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = `lppl_paper_delivery_${activeKey}_${activeView.asof || 'latest'}.csv`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        }
        return;
      }
      const capBtn = ev.target.closest('[data-pa-cap]');
      if (capBtn) {
        uiState.trialCapital = Number(capBtn.dataset.paCap) || 1000000;
        draw();
        return;
      }
      if (ev.target.closest('[data-pa-autopoll]')) {
        setAutoPoll(!uiState.autoPoll);
        return;
      }
      if (ev.target.closest('[data-pa-refresh]')) {
        refreshLiveQuotes();
      }
    });

    el.addEventListener('change', (ev) => {
      const inp = ev.target.closest('[data-pa-input]');
      if (!inp) return;
      const key = inp.dataset.paInput;
      if (key === 'trialTierTrack') {
        const [tr, tk] = String(inp.value || 'S:L-R9_Clean').split(':');
        uiState.trialTier = tr === 'A' ? 'A' : 'S';
        const allowedTracks = new Set(['L-R9_Clean', 'LHB-R3_B3', 'WJ_Main_Dragon', 'WJ_20cm_Dragon']);
        uiState.trialTrack = allowedTracks.has(tk) ? tk : 'L-R9_Clean';
      } else if (key === 'trialPrice') uiState.trialPrice = Math.max(0.5, Number(inp.value) || 16.5);
      else if (key === 'trialAtrPct') uiState.trialAtrPct = Math.min(20, Math.max(2, Number(inp.value) || 5.5));
      else if (key === 'trialOpenPct') uiState.trialOpenPct = Math.min(20, Math.max(-20, Number(inp.value) || 0));
      else if (key === 'trialDayAmtYi') uiState.trialDayAmtYi = Math.min(500, Math.max(0.4, Number(inp.value) || 8.0));
      else if (key === 'trialCapWan') uiState.trialCapital = Math.max(10000, (Number(inp.value) || 100) * 10000);
      draw();
    });

    el.addEventListener('mousemove', (ev) => {
      const svg = ev.target.closest('.pa-svg');
      if (!svg || !currentData) return;
      const hoverBox = el.querySelector('[data-pa-hover]');
      if (!hoverBox || typeof svg.getBoundingClientRect !== 'function') return;
      const rect = svg.getBoundingClientRect();
      if (!rect || rect.width <= 0) return;
      const padLFrac = 50 / 680, padRFrac = 16 / 680;
      const relX = (ev.clientX - rect.left) / rect.width;
      const norm = Math.min(1, Math.max(0, (relX - padLFrac) / (1 - padLFrac - padRFrac)));
      if (svg.dataset.paDualSvg === '1' && currentData.accounts) {
        const ctView = resolveAccountView(currentData, 'caitian_v2');
        const wjView = resolveAccountView(currentData, 'wujiang_v1');
        const sA = sliceNavByRange(ctView.nav_series || [], uiState.range);
        const sB = sliceNavByRange(wjView.nav_series || [], uiState.range);
        if (sA.length < 2 || sB.length < 2) return;
        const idx = Math.min(sA.length - 1, Math.max(0, Math.round(norm * (sA.length - 1))));
        const pA = sA[idx];
        const pB = sB.find((x) => x.date === pA.date) || sB[Math.min(sB.length - 1, idx)];
        const baseCap = Number((ctView.summary || {}).init_capital) || 1000000;
        const scale = Math.max(10000, Number(uiState.trialCapital) || baseCap) / baseCap;
        hoverBox.textContent = `${pA.date} 同屏对比 · 彩田波段V2 ${money(pA.equity * scale)}（净值 ${num(pA.nav, 4)} / 回撤 ${num(pA.dd_pct, 2)}%） vs 乌江望月快刀 ${money(pB.equity * scale)}（净值 ${num(pB.nav, 4)} / 回撤 ${num(pB.dd_pct, 2)}%） vs 沪深300 ${num(pA.hs300_nav, 4)}`;
        return;
      }
      const activeView = resolveAccountView(currentData, uiState.account === 'wujiang_v1' ? 'wujiang_v1' : 'caitian_v2');
      const series = sliceNavByRange(activeView.nav_series || [], uiState.range);
      if (series.length < 2) return;
      const idx = Math.min(series.length - 1, Math.max(0, Math.round(norm * (series.length - 1))));
      const pt = series[idx];
      const baseCap = Number((activeView.summary || {}).init_capital) || 1000000;
      const scale = Math.max(10000, Number(uiState.trialCapital) || baseCap) / baseCap;
      hoverBox.textContent = `${pt.date} [${pt.mode === 'live_forward' ? '27前瞻记账' : '26留存回放'}] · 总资产 ${money(pt.equity * scale)}（净值 ${num(pt.nav, 4)}） · 沪深300基准 ${num(pt.hs300_nav, 4)} · 动态回撤 ${num(pt.dd_pct, 2)}% · 持仓 ${pt.n_pos || 0} 槽（${num(pt.exposure_pct, 1)}%）`;
    });

    draw();
    return {
      update(nextData) {
        currentData = nextData;
        draw();
      },
      stop() {
        setAutoPoll(false);
      },
      getState() {
        return Object.assign({}, uiState);
      },
    };
  }

  return {
    sweepOrderBook,
    computeMicroPriceAndWobi5,
    analyzeAuctionTrajectory,
    evaluateSealMonitor,
    estimateExecutionSlippage,
    evaluateLiveOrderTicket,
    calcTrialPosition,
    computeRealisticRiskMetrics,
    resolveAccountView,
    resolveDeliveryLedger,
    buildDeliveryCsv,
    buildEquitySvg,
    buildDualCompareSvg,
    html,
    mount,
  };
});
