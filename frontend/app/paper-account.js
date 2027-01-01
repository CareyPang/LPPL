/* 临界点 · 市场页「双核策略模拟账户与四层仓位风控台」组件
   读取 market/paper_account_latest.json，严格分离「2026单次留存集历史回放段」与「2027自动前瞻记账段」。
   本机试算沙盒（资金规模 / 个股波动率定仓试算）仅保存在当前页面会话内存，不写入 URL 或发送网络请求。
   仅作量化策略前瞻验证与规则记账，不构成任何投资建议。 */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PaperAccount = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  const RISK_BUDGET = 0.024;
  const SLIP_SIDE = 0.001;
  const FEE_RATE = 0.00025;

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
  function signedPct(v, d = 2) {
    const x = Number(v);
    if (!Number.isFinite(x)) return '—';
    return `${x > 0 ? '+' : ''}${x.toFixed(d)}%`;
  }
  function money(v) {
    const x = Number(v);
    if (!Number.isFinite(x)) return '—';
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
    if (track === 'L-R9_Clean') return '连板 L-R9';
    if (track === 'LHB-R3_B3') return '龙虎榜 R3';
    return String(track || '—');
  }

  function calcTrialPosition(opts) {
    const capital = Math.max(10000, Number(opts.capital) || 1000000);
    const tier = String(opts.tier || 'S').toUpperCase() === 'S' ? 'S' : 'A';
    const price = Math.max(0.5, Number(opts.price) || 15.0);
    const atrPct = Math.min(0.20, Math.max(0.02, (Number(opts.atrPct) || 5.5) / 100));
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
        reason: '当前市场制度触发硬停手（新开上限 0%），禁止新开仓位。',
      };
    }
    const baseW = tier === 'S' ? 0.25 : 0.20;
    const estTail = Math.max(0.08, 1.6 * atrPct);
    const volCapW = Math.min(baseW, RISK_BUDGET / estTail);
    const finalW = Math.min(regimeMaxExp, volCapW * regimeMult * ddMult);
    const budget = capital * finalW;
    const fillPx = price * (1 + SLIP_SIDE);
    const qty = Math.floor(budget / (fillPx * (1 + FEE_RATE)) / 100) * 100;
    const actualAmt = qty >= 100 ? qty * fillPx : 0;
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
      reason: qty >= 100
        ? `${tier}档基准 ${Math.round(baseW * 100)}% × ATR波动压降（预估尾亏 ${num(estTail * 100, 1)}%）× 制度系数 ${num(regimeMult, 2)}${ddMult < 1 ? ` × 回撤系数 ${num(ddMult, 2)}` : ''}`
        : '试算本金在当前股价下不足买进 1 手（100股）。',
    };
  }

  function sliceNavByRange(series, rangeKey) {
    if (!Array.isArray(series) || !series.length) return [];
    const counts = { '1m': 22, '3m': 66, '6m': 125, all: series.length };
    const n = counts[rangeKey] || series.length;
    return series.slice(-n);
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

  function renderPositionsTab(data, scaleRatio, liveStatus) {
    const openPos = Array.isArray(data.open_positions) ? data.open_positions : [];
    const staged = Array.isArray(data.staged_orders) ? data.staged_orders : [];
    const watchQ = Array.isArray(data.watch_queue) ? data.watch_queue : [];
    const vetos = Array.isArray(data.vetoed_watch_examples) ? data.vetoed_watch_examples : [];
    const rb = data.regime_budget || {};
    const summ = data.summary || {};

    const openHtml = openPos.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>持仓标的</th><th>策略与档位</th><th class="r">建仓日 / 成本价</th>
          <th class="r">持仓股数 / 占比</th><th class="r">最新价 / 浮动盈亏</th><th>T+1 状态与退出纪律</th>
        </tr></thead><tbody>${openPos.map((p) => {
          const qtyScaled = Math.max(100, Math.floor(((Number(p.qty) || 0) * scaleRatio) / 100) * 100);
          const entryFill = Number(p.entry_fill) || Number(p.entry_open) || 0;
          const lastPx = Number(p.last_px) || entryFill;
          const uPnl = (lastPx - entryFill) * qtyScaled - (Number(p.buy_fee) || 5) * scaleRatio;
          const uPct = entryFill > 0 ? (lastPx / entryFill - 1) * 100 : 0;
          const cls = uPnl > 0 ? 'up' : uPnl < 0 ? 'dn' : '';
          const locked = p.entry_date === data.asof;
          return `<tr>
            <td><a href="stock.html?code=${encodeURIComponent(p.code)}">${esc(p.name)}</a> <small>${esc(p.code)}</small></td>
            <td><span class="pa-tag tier-${String(p.tier || 'a').toLowerCase()}">${esc(trackShort(p.track))} · ${esc(p.tier || 'A')}档</span></td>
            <td class="r">${esc(p.entry_date)}<small>均价 ${num(entryFill, 2)}</small></td>
            <td class="r">${qtyScaled.toLocaleString('zh-CN')}股<small>${num(p.target_weight_pct, 1)}%</small></td>
            <td class="r ${cls}">${num(lastPx, 2)}<small>${signedMoney(uPnl)}（${signedPct(uPct)}）</small></td>
            <td><span class="pa-tag">${locked ? 'T+1 锁仓中' : `持仓第 ${p.hold_days || 1} 日·可平仓`}</span><small>${esc(p.exit_rule || '按 X2 / Wave_Close 收盘结算')}</small></td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : `<div class="pa-empty"><strong>当前实盘持仓：0 只（100% 现金待命 · 可用现金 ${money((summ.cash || 0) * scaleRatio)}）</strong><br>最近一笔持仓（<code>002439 启明星辰</code>）已按断板收盘纪律自动平仓落袋；在无高性价比达标信号或节前情绪高潮兑现期，双核账户保持现金空仓以严控回撤。</div>`;

    const stagedHtml = staged.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>预备标的</th><th>策略与档位</th><th class="r">09:25 允许开盘窗口</th>
          <th class="r">拟配仓位 / 预估整手</th><th>定仓依据与退出规则</th>
        </tr></thead><tbody>${staged.map((s) => {
          const qtyScaled = Math.max(100, Math.floor(((Number(s.est_qty) || 0) * scaleRatio) / 100) * 100);
          return `<tr>
            <td><a href="stock.html?code=${encodeURIComponent(s.code)}">${esc(s.name)}</a> <small>${esc(s.code)}</small></td>
            <td><span class="pa-tag tier-${String(s.tier || 'a').toLowerCase()}">${esc(trackShort(s.track))} · ${esc(s.tier || 'A')}档</span></td>
            <td class="r">${signedPct(s.open_min_pct, 1)} ～ ${signedPct(s.open_max_pct, 1)}<small>${num(s.open_min_px, 2)} ～ ${num(s.open_max_px, 2)} 元</small></td>
            <td class="r">${num(s.target_weight_pct, 1)}%<small>${qtyScaled.toLocaleString('zh-CN')}股（${money((s.budget_yuan || 0) * scaleRatio)}）</small></td>
            <td>${esc(s.sizing_note || '')}<small>${esc(s.exit_rule || '')}</small></td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : `<div class="pa-empty"><strong>下一交易日双核 09:25 隔夜预备单：0 只（主账本轮空待命）</strong><br>基于截至 <code>${esc(data.staged_asof || data.asof || '—')}</code> 盘后信号，<code>L-R9 Clean</code>（连板精选）与 <code>LHB-R3_B3</code>（龙虎榜精选）均已通过流动性、异动、振幅与游资出货硬否决拦截低质候选，当前制度状态：<strong>${esc(rb.label || '常态')}</strong>（${esc(rb.reason || '')}）。</div>`;

    const watchHtml = watchQ.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>观察标的（非主账本自动成交）</th><th>来源赛道</th><th>盘中 09:25 / 09:40 触发门控</th>
          <th class="r">试错参考上限</th><th>催化与风控备注</th>
        </tr></thead><tbody>${watchQ.map((w) => `<tr>
          <td><a href="stock.html?code=${encodeURIComponent(w.code)}">${esc(w.name)}</a> <small>${esc(w.code)}</small></td>
          <td><span class="pa-tag">${esc(w.source_track)}</span></td>
          <td>${esc(w.gate_rule)}</td>
          <td class="r">≤ ${num(w.trial_cap_pct, 0)}%<small>仅盘中确认观察</small></td>
          <td>${esc(w.note || '')}</td>
        </tr>`).join('')}</tbody></table></div>`
      : '<p class="note">当前无盘中观察沙盒候选。</p>';

    const vetoHtml = vetos.length
      ? `<div class="pa-veto-box"><b>盘后龙虎榜交叉排雷已自动剔除</b>（即使命中题材或首板高分亦禁止混入观察池）：${vetos.map((v) => `<code>${esc(v.code)}</code> ${esc(v.reason)}`).join('；')}。</div>`
      : '';

    return `<div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>1. 当前实盘持仓（A 股 T+1 整手盯市）</h4>
          <span class="bwr-meta">${esc(liveStatus || `结算基准截至 ${data.asof || '—'}`)}</span>
        </div>
        ${openHtml}
      </div>
      <div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>2. 下一交易日双核 09:25 集合竞价预备单（信号截止 ${esc(data.staged_asof || data.asof || '—')}）</h4>
          <span class="pa-tag">09:26 工作流自动核验开盘价执行</span>
        </div>
        ${stagedHtml}
      </div>
      <div class="pa-subsec">
        <div class="pa-subsec-h">
          <h4>3. 盘中 09:40 分时点火 / 事件重组观察沙盒（独立隔离 · 不计入双核验证主账本净值）</h4>
          <span class="pa-tag">跨周期分歧披露 · 仅作盘中门控对照</span>
        </div>
        ${watchHtml}
        ${vetoHtml}
      </div>`;
  }

  function renderTradesTab(data, filterTrack, scaleRatio) {
    const all = (Array.isArray(data.closed_trades) ? data.closed_trades : []).slice().reverse();
    const rows = all.filter((t) => {
      if (filterTrack === 'lr9') return t.track === 'L-R9_Clean';
      if (filterTrack === 'lhb') return t.track === 'LHB-R3_B3';
      if (filterTrack === 'forward') return t.mode === 'live_forward';
      return true;
    });
    const nLr9 = all.filter((t) => t.track === 'L-R9_Clean').length;
    const nLhb = all.filter((t) => t.track === 'LHB-R3_B3').length;
    const nFwd = all.filter((t) => t.mode === 'live_forward').length;

    const filterBtns = [
      ['all', `全部交割 (${all.length})`],
      ['lr9', `连板 L-R9 (${nLr9})`],
      ['lhb', `龙虎榜 LHB-R3 (${nLhb})`],
      ['forward', `2027前瞻实盘 (${nFwd})`],
    ].map(([id, lbl]) => `<button type="button" class="pa-rbtn" data-pa-tfilter="${id}" aria-pressed="${String(filterTrack === id)}">${esc(lbl)}</button>`).join('');

    const tableHtml = rows.length
      ? `<div class="table-scroll"><table class="pa-table"><thead><tr>
          <th>单号 / 分段</th><th>标的</th><th>策略与档位</th>
          <th class="r">建仓日 / 成交均价</th><th class="r">平仓日 / 成交均价</th>
          <th class="r">整手股数 / 仓位</th><th class="r">税费摩擦</th><th class="r">净盈亏 / 净收益率</th><th>平仓规则与选股依据</th>
        </tr></thead><tbody>${rows.map((t) => {
          const cls = Number(t.pnl_yuan) > 0 ? 'up' : Number(t.pnl_yuan) < 0 ? 'dn' : '';
          const isFwd = t.mode === 'live_forward';
          const qtyScaled = Math.max(100, Math.floor(((Number(t.qty) || 0) * scaleRatio) / 100) * 100);
          return `<tr>
            <td><code>${esc(t.trade_id)}</code><small><span class="pa-tag ${isFwd ? 'mode-fwd' : ''}">${isFwd ? '27前瞻记账' : '26留存回放'}</span></small></td>
            <td><a href="stock.html?code=${encodeURIComponent(t.code)}">${esc(t.name)}</a> <small>${esc(t.code)}</small></td>
            <td><span class="pa-tag tier-${String(t.tier || 'a').toLowerCase()}">${esc(trackShort(t.track))} · ${esc(t.tier)}档</span></td>
            <td class="r">${esc(t.entry_date)}<small>开 ${num(t.entry_px, 2)} / 含滑 ${num(t.entry_fill, 3)}</small></td>
            <td class="r">${esc(t.exit_date)}（${t.hold_days}日）<small>收 ${num(t.exit_px, 2)} / 含滑 ${num(t.exit_fill, 3)}</small></td>
            <td class="r">${qtyScaled.toLocaleString('zh-CN')}股<small>${num(t.weight_pct, 1)}%</small></td>
            <td class="r">${money((t.fees_yuan || 0) * scaleRatio)}</td>
            <td class="r ${cls}"><strong>${signedMoney((t.pnl_yuan || 0) * scaleRatio)}</strong><small>${signedPct(t.ret_pct)}</small></td>
            <td>${esc(t.exit_reason)}<small>${esc(t.entry_reason || '')}</small></td>
          </tr>`;
        }).join('')}</tbody></table></div>`
      : '<div class="pa-empty">该筛选条件下暂无已平仓交割记录（2027-01-04 开市后自动追加前瞻交割单）。</div>';

    return `<div class="pa-sub-filters" role="group" aria-label="交割流水筛选">${filterBtns}</div>${tableHtml}`;
  }

  function renderSkippedTab(data) {
    const skipped = (Array.isArray(data.skipped_recent) ? data.skipped_recent : []).slice().reverse();
    if (!skipped.length) {
      return '<div class="pa-empty">暂无因集合竞价越界或一字封死而撤单的记录。</div>';
    }
    return `<p class="note" style="margin:0 0 8px">以下为盘后入选但次日 <code>09:25</code> 集合竞价未落入有效窗口或一字涨停封死买不进、按机械纪律自动放弃的记录（严防回测偷吃一字板或盲接低开核按钮）：</p>
      <div class="table-scroll"><table class="pa-table"><thead><tr>
        <th>信号日 → 竞价日</th><th>标的</th><th>策略轨道</th><th class="r">09:25 竞价涨幅</th><th>纪律撤单原因</th>
      </tr></thead><tbody>${skipped.map((s) => `<tr>
        <td>${esc(s.sig_date)} → ${esc(s.entry_date)}</td>
        <td><a href="stock.html?code=${encodeURIComponent(s.code6 || s.code)}">${esc(s.name || s.code6 || s.code)}</a> <small>${esc(s.code6 || s.code)}</small></td>
        <td><span class="pa-tag">${esc(trackShort(s.track))}</span></td>
        <td class="r ${Number(s.open_pct) > 0 ? 'up' : Number(s.open_pct) < 0 ? 'dn' : ''}">${signedPct(s.open_pct)}</td>
        <td>${esc(s.skip_reason)}</td>
      </tr>`).join('')}</tbody></table></div>`;
  }

  function html(data, uiState) {
    if (!data || data.schema !== 'paper_account.v1') {
      return `<div class="pa-empty">模拟账户账本尚未加载；工作流运行后将自动展示双核策略（<code>L-R9 Clean</code> + <code>LHB-R3_B3</code>）净值曲线、四层仓位风控状态与每日交割流水。</div>`;
    }
    const st = Object.assign({
      tab: 'positions',
      range: 'all',
      tradeFilter: 'all',
      trialCapital: 1000000,
      trialTier: 'S',
      trialPrice: 16.5,
      trialAtrPct: 5.5,
      liveStatus: '',
    }, uiState || {});

    const summ = data.summary || {};
    const rb = data.regime_budget || {};
    const baseCap = Number(summ.init_capital) || 1000000;
    const trialCap = Math.max(10000, Number(st.trialCapital) || baseCap);
    const scaleRatio = trialCap / baseCap;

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
      price: st.trialPrice,
      atrPct: st.trialAtrPct,
      regimeMult: isNum(rb.mult) ? rb.mult : 1.0,
      regimeMaxExp: isNum(rb.max_exposure) ? rb.max_exposure : 0.80,
      ddPct: Number(summ.current_dd_pct) || 0,
    });

    const layers = ((data.position_rules || {}).layers) || [];

    let bodyContent = '';
    if (st.tab === 'trades') bodyContent = renderTradesTab(data, st.tradeFilter, scaleRatio);
    else if (st.tab === 'skipped') bodyContent = renderSkippedTab(data);
    else bodyContent = renderPositionsTab(data, scaleRatio, st.liveStatus);

    return `<div class="pa-wrap" aria-label="双核策略模拟账户与四层仓位风控台">
      <div class="pa-banner">
        <div>
          <strong>双核量化规则模拟账户（L-R9 Clean 连板精选 + LHB-R3_B3 龙虎榜精选）</strong>：严格分段展示
          <code>2026-01-05..2026-12-31</code> 单次留存集历史回放段（${summ.n_holdout_trades ?? 27} 笔）与
          <code>${esc(data.forward_since || '2027-01-04')}</code> 起盘中/盘后自动前瞻记账段（${summ.n_forward_trades ?? 0} 笔）。
          全部成交按 100 股整手、佣金万2.5、卖出印花税万5、双边滑点 20bp 及 A 股 T+1 锁仓机械结算；<strong>仅作策略前瞻检验，不构成买卖依据或投资建议。</strong>
        </div>
        <div class="pa-badges">
          <span class="pa-badge is-core">双核单次留存验证</span>
          <span class="pa-badge ${rbBadgeCls}">${esc(rb.label || '常态活跃档')}</span>
          ${scaleRatio !== 1 ? `<span class="pa-badge is-climax">本机试算折算：${money(trialCap)}本金</span>` : ''}
        </div>
      </div>

      <div class="pa-kpis">
        <div class="pa-kpi">
          <small>模拟总资产（初始 ${money(trialCap)}）</small>
          <strong class="${pnlTotal >= 0 ? 'up' : 'dn'}">${money(eqScaled)}</strong>
          <span>净盈亏 ${signedMoney(pnlTotal)}（净值 ${num(summ.nav, 4)}）</span>
        </div>
        <div class="pa-kpi">
          <small>累计净收益率 vs 沪深300</small>
          <strong class="${Number(summ.total_return_pct) >= 0 ? 'up' : 'dn'}">${signedPct(summ.total_return_pct)}</strong>
          <span>同期沪深300 ${signedPct(summ.hs300_return_pct)} · 超额 ${signedPct(summ.alpha_pct)}</span>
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
          <small>风险调整收益（Calmar / Sortino）</small>
          <strong>${num(summ.calmar, 2)} / ${num(summ.sortino, 2)}</strong>
          <span>年化夏普 ${num(summ.sharpe, 2)} · 日均敞口 ${num(summ.avg_exposure_pct, 1)}%</span>
        </div>
        <div class="pa-kpi">
          <small>已平仓盈亏比 PL / 利润因子 PF</small>
          <strong>${num(summ.pl_ratio, 2)} / ${num(summ.pf, 2)}</strong>
          <span>共 ${summ.n_trades ?? 0} 笔 · 正收益占比 ${num(summ.win_rate_pct, 1)}%</span>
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
            <span><i class="pa-dot eq"></i>双核模拟账户净值</span>
            <span><i class="pa-dot hs"></i>同期沪深300基准</span>
            <span><i class="pa-dot dd"></i>水下回撤带（橙虚线为 -8% 半仓防守线，蓝柱为当日仓位%）</span>
          </div>
          <div class="pa-hover" data-pa-hover>${esc(hoverDefault)}</div>
          ${buildEquitySvg(navSlice)}
        </div>

        <div class="pa-card">
          <div class="pa-card-head">
            <h3>四层仓位风控与本机定仓试算器</h3>
            <span class="bwr-meta">仅本机内存试算 · 不入网址</span>
          </div>
          <div class="pa-sizer">
            <div class="pa-presets" role="group" aria-label="本机试算本金">
              ${[[100000, '10万'], [500000, '50万'], [1000000, '100万(标准)'], [2000000, '200万']].map(([cap, lbl]) => (
                `<button type="button" class="pa-preset" data-pa-cap="${cap}" aria-pressed="${String(trialCap === cap)}">${lbl}</button>`
              )).join('')}
            </div>
            <div class="pa-form-row">
              <div class="pa-field">
                <label for="pa-inp-tier">信号确信度档位</label>
                <select id="pa-inp-tier" data-pa-input="trialTier">
                  <option value="S" ${st.trialTier === 'S' ? 'selected' : ''}>S档（彩田合体/P82高效用·上限25%）</option>
                  <option value="A" ${st.trialTier === 'A' ? 'selected' : ''}>A档（标准L-R9/动态EB·上限20%）</option>
                </select>
              </div>
              <div class="pa-field">
                <label for="pa-inp-px">拟建仓参考股价（元）</label>
                <input id="pa-inp-px" type="number" min="1" max="500" step="0.5" value="${esc(st.trialPrice)}" data-pa-input="trialPrice" />
              </div>
            </div>
            <div class="pa-form-row">
              <div class="pa-field">
                <label for="pa-inp-atr">个股日均波幅 ATR14%（越高越缩仓）</label>
                <input id="pa-inp-atr" type="number" min="2" max="15" step="0.5" value="${esc(st.trialAtrPct)}" data-pa-input="trialAtrPct" />
              </div>
              <div class="pa-field">
                <label for="pa-inp-cap">自定义试算本金（万元）</label>
                <input id="pa-inp-cap" type="number" min="1" max="50000" step="5" value="${esc(Math.round(trialCap / 10000))}" data-pa-input="trialCapWan" />
              </div>
            </div>
            <div class="pa-sizer-out">
              <div><strong>当前制度下实配单笔仓位：${num(trialPlan.weightPct, 1)}%（${trialPlan.lots} 手 / ${trialPlan.qty.toLocaleString('zh-CN')} 股）</strong></div>
              <div>预算占用：${money(trialPlan.amount)} · 单笔 2.4% 风险预算对应最大容忍亏损：${money(trialPlan.maxRiskYuan)}</div>
              <div style="color:var(--ink-3)">定仓拆解：${esc(trialPlan.reason)}</div>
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
            <button type="button" class="pa-tab" data-pa-tab="positions" aria-pressed="${String(st.tab === 'positions')}">今日持仓与待执行计划 (${(data.open_positions || []).length + (data.staged_orders || []).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="trades" aria-pressed="${String(st.tab === 'trades')}">历史交割流水 (${(data.closed_trades || []).length})</button>
            <button type="button" class="pa-tab" data-pa-tab="skipped" aria-pressed="${String(st.tab === 'skipped')}">09:25 竞价纪律放弃 (${(data.skipped_recent || []).length})</button>
          </div>
          <button type="button" class="pa-rbtn" data-pa-refresh>刷新盘中盯市</button>
        </div>
        ${bodyContent}
      </div>
    </div>`;
  }

  function mount(el, initialData, opts) {
    if (!el) return null;
    let currentData = initialData;
    const options = opts || {};
    const uiState = {
      tab: 'positions',
      range: 'all',
      tradeFilter: 'all',
      trialCapital: 1000000,
      trialTier: 'S',
      trialPrice: 16.5,
      trialAtrPct: 5.5,
      liveStatus: '',
    };

    const draw = () => {
      el.innerHTML = html(currentData, uiState);
    };

    async function refreshLiveQuotes() {
      if (!currentData || typeof options.quote !== 'function') return;
      const openPos = Array.isArray(currentData.open_positions) ? currentData.open_positions : [];
      if (!openPos.length) {
        uiState.liveStatus = `当前无在途持仓，无需盘中询价（结算截至 ${currentData.asof || '—'}）`;
        draw();
        return;
      }
      try {
        const codes = openPos.map((p) => (String(p.code).startsWith('6') ? 'sh' : 'sz') + p.code);
        const res = await options.quote(codes);
        const qmap = (res && res.quotes) || res || {};
        let updated = 0;
        openPos.forEach((p) => {
          const sym = (String(p.code).startsWith('6') ? 'sh' : 'sz') + p.code;
          const q = qmap[sym] || qmap[p.code];
          const px = q && Number(q.price);
          if (Number.isFinite(px) && px > 0) {
            p.last_px = px;
            updated += 1;
          }
        });
        uiState.liveStatus = updated > 0 ? `已刷新 ${updated} 只持仓盘中最新价` : `沿用最近结算快照（截至 ${currentData.asof || '—'}）`;
      } catch (_err) {
        uiState.liveStatus = `实时行情暂不可用，展示盘后结算快照（截至 ${currentData.asof || '—'}）`;
      }
      draw();
    }

    el.addEventListener('click', (ev) => {
      const tabBtn = ev.target.closest('[data-pa-tab]');
      if (tabBtn) {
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
      const capBtn = ev.target.closest('[data-pa-cap]');
      if (capBtn) {
        uiState.trialCapital = Number(capBtn.dataset.paCap) || 1000000;
        draw();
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
      if (key === 'trialTier') uiState.trialTier = inp.value === 'A' ? 'A' : 'S';
      else if (key === 'trialPrice') uiState.trialPrice = Math.max(0.5, Number(inp.value) || 16.5);
      else if (key === 'trialAtrPct') uiState.trialAtrPct = Math.min(20, Math.max(2, Number(inp.value) || 5.5));
      else if (key === 'trialCapWan') uiState.trialCapital = Math.max(10000, (Number(inp.value) || 100) * 10000);
      draw();
    });

    el.addEventListener('mousemove', (ev) => {
      const svg = ev.target.closest('.pa-svg');
      if (!svg || !currentData) return;
      const hoverBox = el.querySelector('[data-pa-hover]');
      const series = sliceNavByRange(currentData.nav_series || [], uiState.range);
      if (!hoverBox || series.length < 2 || typeof svg.getBoundingClientRect !== 'function') return;
      const rect = svg.getBoundingClientRect();
      if (!rect || rect.width <= 0) return;
      const padLFrac = 50 / 680, padRFrac = 16 / 680;
      const relX = (ev.clientX - rect.left) / rect.width;
      const norm = Math.min(1, Math.max(0, (relX - padLFrac) / (1 - padLFrac - padRFrac)));
      const idx = Math.min(series.length - 1, Math.max(0, Math.round(norm * (series.length - 1))));
      const pt = series[idx];
      const baseCap = Number((currentData.summary || {}).init_capital) || 1000000;
      const scale = Math.max(10000, Number(uiState.trialCapital) || baseCap) / baseCap;
      hoverBox.textContent = `${pt.date} [${pt.mode === 'live_forward' ? '27前瞻记账' : '26留存回放'}] · 总资产 ${money(pt.equity * scale)}（净值 ${num(pt.nav, 4)}） · 沪深300基准 ${num(pt.hs300_nav, 4)} · 动态回撤 ${num(pt.dd_pct, 2)}% · 持仓 ${pt.n_pos || 0} 槽（${num(pt.exposure_pct, 1)}%）`;
    });

    draw();
    return {
      update(nextData) {
        currentData = nextData;
        draw();
      },
      getState() {
        return Object.assign({}, uiState);
      },
    };
  }

  return { calcTrialPosition, buildEquitySvg, html, mount };
});
