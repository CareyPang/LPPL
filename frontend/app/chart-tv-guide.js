/* Right-sidebar interactive usage guide, live signal readout, and one-click backtest
   launcher for the 4 TradingView-inspired causal studies on chart.html.
   Pure local computation on already-loaded chart bars; zero extra network requests. */
(function (root, factory) {
  'use strict';
  const api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.ChartTvGuide = api;
})(typeof window !== 'undefined' ? window : globalThis, function (root) {
  'use strict';

  const GUIDES = [
    {
      key: 'kalman',
      strategyId: 'kalman_vtc',
      short: 'Kalman',
      name: 'Kalman Velocity 速度趋势通道',
      subtitle: 'QuantAlgo 思路 · 2D 位置-速度滤波',
      fit: '适合趋势波段与中大市值流畅标的，震荡横盘易来回打脸。',
      legend: [
        { swatch: '#0f766e', text: 'KF中轨（青实线）：卡尔曼滤波动态均衡价' },
        { swatch: '#059669', text: 'KF上轨 / 下轨（绿/红虚线）：中轨 ± 2×ATR14 通道' },
        { swatch: '#ba303d', text: '读数「速度v」：正值加速向上，负值动能转弱' },
      ],
      buyRule: '收盘站上 KF 中轨且速度 v > 0（上穿中轨，或在中轨上方速度由负转正），次日开盘模拟买入。',
      sellRule: '速度 v < 0 且收盘失守 KF 中轨，或收盘直接跌破 KF 下轨，次日开盘离场。',
    },
    {
      key: 'penumbra',
      strategyId: 'penumbra_sweep',
      short: '流动性',
      name: 'Penumbra 流动性扫单 · Spring 与双顶',
      subtitle: 'ProEA 思路 · 因果高低点流动性池',
      fit: '适合箱体震荡与急砸假跌破反抽；单边阴跌股慎接飞刀。',
      legend: [
        { swatch: '#0e7490', text: '青色虚线：下方流动性支撑池（已确认前低）' },
        { swatch: '#be123c', text: '红色虚线：上方流动性阻力池（已确认前高）' },
        { swatch: '#d6303a', text: '▲ Spring / ▼ 双顶Sweep + 横杠：扫单反转信号与硬止损失效位' },
      ],
      buyRule: '下影线刺破下方支撑池后收盘收回支撑上方（收阳或下影占比 ≥ 35%）触发 ▲ Spring，入场并锁定当日最低价作失效位。',
      sellRule: '上方触发 ▼ Sweep / ▼ 双顶Sweep 派发信号离场，或收盘跌破 Spring 失效位硬止损。',
    },
    {
      key: 'demark',
      strategyId: 'demark_9_13',
      short: 'TD 9-13',
      name: 'DeMARK 9-13 · TD 序列衰竭反转',
      subtitle: 'DeMARK 经典 · 9 转结构 + 13 倒计时',
      fit: '适合连续杀跌超卖择时与主升浪末端衰竭提示，须等阳线确认。',
      legend: [
        { swatch: '#c81e1e', text: '红标 底9 / 底9★(完美9) / 底13：下跌动能衰竭计数完成' },
        { swatch: '#047857', text: '绿标 顶9 / 顶9★ / 顶13：上涨动能衰竭预警' },
        { swatch: '#b91c1c', text: '虚线 TDST阻 / TDST撑：趋势强弱分界线，突破则取消反向 13 倒计时' },
      ],
      buyRule: '出现 底9 / 底9★ / 底13 后，3 个交易日内收阳且收盘高于前一日时确认入场，止损设在前 3 日最低点。',
      sellRule: '出现 顶9 / 顶13 衰竭信号离场，或收盘跌破入场前 3 日低点风险线止损。',
    },
    {
      key: 'cycles',
      strategyId: 'eliades_cycles',
      short: '周期投射',
      name: 'StockMarketCycles · Eliades 周期投射',
      subtitle: 'Hurst / Eliades 偏移均线对称测算',
      fit: '适合节奏清晰的波段标的，用虚线目标箱提前估算涨跌空间。',
      legend: [
        { swatch: '#d97706', text: '偏移MA10（橙实线）/ 偏移MA20（蓝虚线）：半周期中轴' },
        { swatch: '#b91c1c', text: '红色虚线箱（周期上投射）：向上目标测算区间' },
        { swatch: '#0f766e', text: '绿色虚线箱（周期下投射）：向下目标测算区间' },
      ],
      buyRule: '收盘连续 2 个交易日站上偏移 MA10（完成向上半周期突破并触发红色上投射目标带）时入场。',
      sellRule: '价格触及红色上投射目标带后收阴或失守偏移 MA10 止盈，或连续 2 日跌破偏移 MA10 离场。',
    },
  ];

  function fmtPx(n) {
    if (!Number.isFinite(n)) return '—';
    return n.toFixed(n !== 0 && Math.abs(n) < 10 ? 3 : 2);
  }

  function fmtPct(n, signed) {
    if (!Number.isFinite(n)) return '—';
    const v = n * 100;
    return (signed && v > 0 ? '+' : '') + v.toFixed(1) + '%';
  }

  function normalizeBars(bars) {
    if (!Array.isArray(bars)) return [];
    const out = [];
    for (const b of bars) {
      if (!b || !Number.isFinite(b.close) || b.close <= 0) continue;
      const date = typeof b.date === 'string' && b.date
        ? b.date
        : (typeof b.time === 'string' ? b.time : (typeof b.label === 'string' ? b.label.slice(0, 10) : ''));
      if (!date) continue;
      out.push({
        date,
        time: b.time || date,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
        volume: b.volume,
      });
    }
    return out;
  }

  function defaultPaperCfg(context) {
    const index = context?.assetType === 'index';
    const code = String(context?.code || '');
    const cnCode = /^\d{6}$/.test(code) ? (/^6/.test(code) ? 'sh' : 'sz') + code : code;
    const domestic = !index && context?.market === 'cn' && /^(?:sh6|sz0|sz3|bj[489])\d{5}$/.test(cnCode);
    if (domestic) {
      return { capital: 100000, fee: 3, slip: 5, tax: 5, minimum: 5, lot: /^sh68/.test(cnCode) ? 200 : 100, guard: true };
    }
    return { capital: 100000, fee: 3, slip: 5, tax: 0, minimum: 0, lot: !index && context?.market === 'cn' ? 100 : 1 };
  }

  function calcProfitLoss(rounds) {
    if (!Array.isArray(rounds)) return null;
    const closed = rounds.filter(r => r && r.exit && Number.isFinite(r.performance));
    const wins = closed.filter(r => r.performance > 0);
    const losses = closed.filter(r => r.performance <= 0);
    if (!wins.length || !losses.length) return null;
    const avgW = wins.reduce((s, r) => s + r.performance, 0) / wins.length;
    const avgL = Math.abs(losses.reduce((s, r) => s + r.performance, 0) / losses.length);
    return avgL > 1e-9 ? avgW / avgL : null;
  }

  function readIndicatorSnapshot(key, bars, tv) {
    const n = bars.length;
    if (!n || !tv) return { reading: '数据不足', badge: '等待行情', tone: 'neutral' };
    const i = n - 1;
    const b = bars[i];
    if (key === 'kalman') {
      const kf = tv.kalmanVelocityChannel(bars);
      const m = kf.mid[i], v = kf.velocity[i], up = kf.upper[i], lo = kf.lower[i];
      if (!Number.isFinite(m) || !Number.isFinite(v)) return { reading: '有效 K 线不足', badge: '预热中', tone: 'neutral' };
      const above = b.close > m;
      const badge = above && v > 0 ? '多头加速' : (!above && v < 0 ? '空头走弱' : '震荡过渡');
      const tone = above && v > 0 ? 'up' : (!above && v < 0 ? 'down' : 'neutral');
      return {
        badge,
        tone,
        reading: '中轨 ' + fmtPx(m) + ' · 通道 [' + fmtPx(lo) + ', ' + fmtPx(up) + '] · 速度v ' + (v > 0 ? '+' : '') + v.toFixed(3),
      };
    }
    if (key === 'penumbra') {
      const pn = tv.penumbraLiquidity(bars);
      const sup = pn.support[i], res = pn.resistance[i];
      const lastEv = pn.events.length ? pn.events[pn.events.length - 1] : null;
      const recent = lastEv && (i - lastEv.index) <= 5;
      const badge = recent
        ? (lastEv.side === 'buy' ? '近期 Spring 扫底' : '近期 ' + lastEv.label)
        : '等待扫单结构';
      const tone = recent ? (lastEv.side === 'buy' ? 'up' : 'down') : 'neutral';
      const parts = ['支撑池 ' + fmtPx(sup) + ' / 阻力池 ' + fmtPx(res)];
      if (lastEv) {
        parts.push('最近 ' + lastEv.label + '：' + lastEv.time + '（失效位 ' + fmtPx(lastEv.invalidation) + '）');
      }
      return { badge, tone, reading: parts.join(' · ') };
    }
    if (key === 'demark') {
      const dm = tv.demarkSequential(bars);
      const bs = dm.buySetup[i], ss = dm.sellSetup[i], bc = dm.buyCountdown[i], sc = dm.sellCountdown[i];
      const lastMark = dm.marks.length ? dm.marks[dm.marks.length - 1] : null;
      const counts = [];
      if (bs > 0) counts.push('买序列 ' + bs + (dm.buyPerfected[i] ? '★' : ''));
      if (ss > 0) counts.push('卖序列 ' + ss + (dm.sellPerfected[i] ? '★' : ''));
      if (bc > 0) counts.push('买倒计 ' + bc);
      if (sc > 0) counts.push('卖倒计 ' + sc);
      const tdst = [];
      if (Number.isFinite(dm.tdstSupport[i])) tdst.push('TDST撑 ' + fmtPx(dm.tdstSupport[i]));
      if (Number.isFinite(dm.tdstResistance[i])) tdst.push('TDST阻 ' + fmtPx(dm.tdstResistance[i]));
      const recentMark = lastMark && (i - lastMark.index) <= 4;
      const badge = recentMark
        ? '近期 ' + lastMark.text + (lastMark.side === 'buy' ? '（待阳线确认）' : '（衰竭预警）')
        : (counts[0] || '计数观察中');
      const tone = recentMark ? (lastMark.side === 'buy' ? 'up' : 'down') : 'neutral';
      const parts = [counts.length ? counts.join(' / ') : '当前无活跃序列'];
      if (tdst.length) parts.push(tdst.join(' · '));
      if (lastMark) parts.push('最近极值 ' + lastMark.text + '（' + lastMark.time + '）');
      return { badge, tone, reading: parts.join(' · ') };
    }
    if (key === 'cycles') {
      const cy = tv.eliadesCycles(bars);
      const s = cy.offsetShort[i], l = cy.offsetLong[i];
      const up = cy.projHigh[i], dn = cy.projLow[i];
      const lastBox = cy.boxes.length ? cy.boxes[cy.boxes.length - 1] : null;
      const badge = Number.isFinite(up) ? '向上周期投射' : (Number.isFinite(dn) ? '向下周期投射' : '均线观察中');
      const tone = Number.isFinite(up) ? 'up' : (Number.isFinite(dn) ? 'down' : 'neutral');
      const parts = ['偏移MA10 ' + fmtPx(s) + ' / MA20 ' + fmtPx(l)];
      if (Number.isFinite(up)) parts.push('上投射目标 ' + fmtPx(up));
      else if (Number.isFinite(dn)) parts.push('下投射目标 ' + fmtPx(dn));
      else if (lastBox) parts.push('最近投射 ' + lastBox.label);
      return { badge, tone, reading: parts.join(' · ') };
    }
    return { reading: '—', badge: '—', tone: 'neutral' };
  }

  function summarizeLive(rawBars, { tvStudies, strategies, paper, context, daily = true, closeOnly = false } = {}) {
    const tv = tvStudies || root.ChartTvStudies || null;
    const strat = strategies || root.ChartStrategies || null;
    const sim = paper || root.ChartPaper || null;
    const bars = normalizeBars(rawBars);
    const n = bars.length;
    const canBacktest = Boolean(daily && !closeOnly && n >= 30 && tv && strat && sim);
    const startIdx = Math.max(0, n - 750);
    const startDate = n ? bars[startIdx].date : '';
    const endDate = n ? bars[n - 1].date : '';
    const cfg = defaultPaperCfg(context);
    const items = {};

    for (const g of GUIDES) {
      const snap = closeOnly && g.key !== 'kalman'
        ? { badge: '缺少高低价', tone: 'neutral', reading: '当前数据仅含收盘价，无法识别高低点结构。' }
        : readIndicatorSnapshot(g.key, bars, tv);
      let backtest = null;
      let lastSignal = null;
      let stateTag = snap.badge;
      let stateTone = snap.tone;

      if (canBacktest) {
        try {
          const calc = strat.study(g.strategyId, bars);
          if (calc?.signals?.length) {
            const last = calc.signals[calc.signals.length - 1];
            const sigIdx = bars.findIndex(b => b.date === last.day);
            lastSignal = {
              day: last.day,
              side: last.side,
              note: last.note || '',
              barsAgo: sigIdx >= 0 ? (n - 1 - sigIdx) : null,
            };
          }
          const ledger = strat.run(sim, g.strategyId, bars, startDate, cfg);
          const filled = ledger.trades.filter(t => !t.error && t.qty > 0);
          const pl = calcProfitLoss(ledger.rounds);
          backtest = {
            start: startDate,
            end: endDate,
            filled: filled.length,
            closed: ledger.closed,
            wins: ledger.wins,
            winRate: ledger.closed ? ledger.wins / ledger.closed : null,
            performance: filled.length ? ledger.performance : null,
            hold: ledger.hold,
            maxDD: filled.length ? ledger.maxDD : null,
            pl,
            holding: ledger.qty > 0,
            pending: ledger.pending || null,
          };
          if (ledger.pending?.side === 'buy') {
            stateTag = '今日触发买点（次日开盘）';
            stateTone = 'up';
          } else if (ledger.pending?.side === 'sell') {
            stateTag = '今日触发卖点（次日开盘）';
            stateTone = 'down';
          } else if (ledger.qty > 0) {
            stateTag = '策略模拟持仓中';
            stateTone = 'hold';
          }
        } catch (_) {
          backtest = null;
        }
      }

      items[g.key] = {
        ...g,
        snapshot: snap,
        stateTag,
        stateTone,
        lastSignal,
        backtest,
        daily,
        closeOnly,
        barsCount: n,
      };
    }

    return { items, startDate, endDate, daily, closeOnly, barsCount: n };
  }

  function attach({ rootEl, adapter, context, getPaper, switchDaily }) {
    if (!rootEl || !adapter) return null;
    let activeKey = 'kalman';
    let lastSource = null;
    let summary = null;
    let visibleKeys = new Set();

    function readToolbarVisible() {
      const next = new Set();
      for (const g of GUIDES) {
        const btn = document.querySelector('#studio-overlays button[data-study="' + g.key + '"]');
        if (btn && btn.getAttribute('aria-pressed') === 'true') next.add(g.key);
      }
      visibleKeys = next;
    }

    function el(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function render() {
      readToolbarVisible();
      rootEl.replaceChildren();
      const head = el('div', 'tv-guide-head');
      const title = el('h2', '', 'TV 指标用法与信号');
      title.id = 'tv-guide-title';
      const pill = el('span', 'tv-guide-pill', '4 套 · 因果现算');
      head.append(title, pill);

      const tabs = el('div', 'tv-guide-tabs');
      tabs.setAttribute('role', 'tablist');
      tabs.setAttribute('aria-label', '选择 TradingView 指标');
      for (const g of GUIDES) {
        const btn = el('button', 'tv-guide-tab');
        btn.type = 'button';
        btn.setAttribute('role', 'tab');
        btn.dataset.tvKey = g.key;
        btn.setAttribute('aria-selected', String(g.key === activeKey));
        if (visibleKeys.has(g.key)) btn.dataset.onChart = 'true';
        btn.textContent = g.short;
        btn.title = g.name;
        btn.addEventListener('click', () => {
          activeKey = g.key;
          render();
        });
        tabs.append(btn);
      }

      const item = summary?.items?.[activeKey] || { ...GUIDES.find(g => g.key === activeKey), snapshot: null, backtest: null, stateTag: '等待数据', stateTone: 'neutral' };
      const body = el('div', 'tv-guide-body');

      // Title & live status
      const titleRow = el('div', 'tv-guide-name-row');
      const nameWrap = el('div', 'tv-guide-name-wrap');
      nameWrap.append(el('strong', 'tv-guide-name', item.name), el('small', 'tv-guide-sub', item.subtitle));
      const badge = el('span', 'tv-guide-state', item.stateTag || '等待数据');
      badge.dataset.tone = item.stateTone || 'neutral';
      titleRow.append(nameWrap, badge);
      body.append(titleRow);

      // Live indicator readout box
      const liveBox = el('div', 'tv-guide-live');
      liveBox.append(el('div', 'tv-guide-live-line', item.snapshot ? item.snapshot.reading : '加载 K 线后自动计算实时读数…'));
      if (item.lastSignal) {
        const sideLabel = item.lastSignal.side === 'buy' ? '买点' : '卖点';
        const ago = item.lastSignal.barsAgo === 0 ? '今日收盘' : (Number.isFinite(item.lastSignal.barsAgo) ? item.lastSignal.barsAgo + ' 交易日前' : '');
        const sigLine = el('div', 'tv-guide-sig-line', '最近信号：' + item.lastSignal.day + ' ' + sideLabel + (ago ? '（' + ago + '）' : '') + (item.lastSignal.note ? ' · ' + item.lastSignal.note : ''));
        sigLine.dataset.side = item.lastSignal.side;
        liveBox.append(sigLine);
      } else if (summary && summary.daily && !summary.closeOnly && summary.barsCount >= 30) {
        liveBox.append(el('div', 'tv-guide-sig-line', '当前日线区间暂未触发历史买卖信号。'));
      }
      body.append(liveBox);

      // Action buttons: toggle overlay & one-click run backtest with B/S marks
      const actions = el('div', 'tv-guide-actions');
      const onChart = visibleKeys.has(item.key);
      const overlayBtn = el('button', 'tv-guide-btn', onChart ? '主图已叠加 ✓' : '叠加到主图');
      overlayBtn.type = 'button';
      overlayBtn.setAttribute('aria-pressed', String(onChart));
      overlayBtn.addEventListener('click', () => {
        const toolbarBtn = document.querySelector('#studio-overlays button[data-study="' + item.key + '"]');
        if (toolbarBtn) toolbarBtn.click();
        render();
      });

      const btBtn = el('button', 'tv-guide-btn tv-guide-btn-primary', '图上标买卖点 + 回测');
      btBtn.type = 'button';
      btBtn.addEventListener('click', () => {
        const runNow = () => {
          const toolbarBtn = document.querySelector('#studio-overlays button[data-study="' + item.key + '"]');
          if (toolbarBtn && toolbarBtn.getAttribute('aria-pressed') !== 'true') toolbarBtn.click();
          const paper = typeof getPaper === 'function' ? getPaper() : null;
          if (paper && typeof paper.runStrategy === 'function') {
            paper.runStrategy(item.strategyId);
          } else {
            const quick = document.getElementById('strategy-open');
            if (quick) quick.click();
          }
          render();
        };
        if (lastSource && lastSource.frequency && lastSource.frequency !== 'd' && typeof switchDaily === 'function') {
          Promise.resolve(switchDaily()).then(() => { root.setTimeout(runNow, 80); });
        } else {
          runNow();
        }
      });
      actions.append(overlayBtn, btBtn);
      body.append(actions);

      // Quick backtest metrics strip
      const bt = item.backtest;
      if (bt) {
        const stats = el('div', 'tv-guide-stats');
        const cells = [
          ['收益 / 持有', (bt.performance == null ? '—' : fmtPct(bt.performance, true)) + ' / ' + (bt.hold == null ? '—' : fmtPct(bt.hold, true))],
          ['最大回撤', bt.maxDD == null ? '—' : '-' + fmtPct(bt.maxDD, false)],
          ['胜率 / 盈亏比', (bt.winRate == null ? '—' : fmtPct(bt.winRate, false)) + ' / ' + (bt.pl == null ? '—' : bt.pl.toFixed(2))],
          ['平仓 / 成交', bt.closed + ' 轮 / ' + bt.filled + ' 笔'],
        ];
        for (const [label, value] of cells) {
          const cell = el('div', 'tv-guide-stat');
          cell.append(el('span', '', label), el('strong', '', value));
          stats.append(cell);
        }
        body.append(stats);
        body.append(el('p', 'tv-guide-bt-note', '区间 ' + bt.start + ' → ' + bt.end + '（含佣金滑点，探索回测，非正式预警）。'));
      } else if (summary && !summary.daily) {
        body.append(el('p', 'tv-guide-bt-note', '当前为非日线周期；点击「图上标买卖点 + 回测」将自动切回日线运行回测。'));
      }

      // Legend: how to read the chart markings
      const legendWrap = el('div', 'tv-guide-section');
      legendWrap.append(el('h3', '', '图上怎么看'));
      const ul = el('ul', 'tv-guide-legend');
      for (const row of item.legend) {
        const li = el('li');
        const dot = el('i', 'tv-guide-dot');
        dot.style.background = row.swatch;
        li.append(dot, document.createTextNode(row.text));
        ul.append(li);
      }
      legendWrap.append(ul);
      body.append(legendWrap);

      // Buy & sell rules
      const rulesWrap = el('div', 'tv-guide-section tv-guide-rules');
      rulesWrap.append(el('h3', '', '买卖信号规则'));
      const buyP = el('p');
      buyP.append(el('span', 'tv-tag tv-tag-buy', '买点'), document.createTextNode(' ' + item.buyRule));
      const sellP = el('p');
      sellP.append(el('span', 'tv-tag tv-tag-sell', '卖/止损'), document.createTextNode(' ' + item.sellRule));
      const fitP = el('p', 'tv-guide-fit', '适用：' + item.fit);
      rulesWrap.append(buyP, sellP, fitP);
      body.append(rulesWrap);

      // All-4 quick comparison collapsible table
      if (summary?.daily && !summary.closeOnly && summary.barsCount >= 30) {
        const cmp = el('details', 'tv-guide-compare');
        cmp.append(el('summary', '', '本标的 4 套 TV 策略快速对比'));
        const tbl = el('table', 'tv-guide-table');
        tbl.innerHTML = '<thead><tr><th>策略</th><th class="r">收益</th><th class="r">回撤</th><th class="r">轮次</th></tr></thead>';
        const tb = el('tbody');
        for (const g of GUIDES) {
          const it = summary.items[g.key];
          const b = it.backtest;
          const tr = el('tr');
          if (g.key === activeKey) tr.dataset.active = 'true';
          tr.addEventListener('click', () => { activeKey = g.key; render(); });
          const td1 = el('td', '', g.short);
          const td2 = el('td', 'r', b && b.performance != null ? fmtPct(b.performance, true) : '—');
          const td3 = el('td', 'r', b && b.maxDD != null ? '-' + fmtPct(b.maxDD, false) : '—');
          const td4 = el('td', 'r', b ? String(b.closed) : '0');
          tr.append(td1, td2, td3, td4);
          tb.append(tr);
        }
        tbl.append(tb);
        cmp.append(tbl);
        body.append(cmp);
      }

      rootEl.append(head, tabs, body);
    }

    // Sync active tab whenever user clicks any of the 4 TV study buttons in the chart toolbar
    const toolbar = document.getElementById('studio-overlays');
    if (toolbar) {
      toolbar.addEventListener('click', ev => {
        const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-study]') : null;
        if (!btn) return;
        const study = btn.dataset.study;
        if (GUIDES.some(g => g.key === study)) {
          root.setTimeout(() => {
            if (btn.getAttribute('aria-pressed') === 'true') activeKey = study;
            render();
          }, 0);
        }
      });
    }

    adapter.on('bars', next => {
      lastSource = next;
      const bars = next?.bars || [];
      const isDaily = !next?.intraday && (!next?.frequency || next.frequency === 'd');
      summary = summarizeLive(bars, {
        context,
        daily: isDaily,
        closeOnly: Boolean(next?.closeOnly),
      });
      render();
    });

    render();
    return {
      select(key) {
        if (GUIDES.some(g => g.key === key)) {
          activeKey = key;
          render();
        }
      },
      refresh: render,
    };
  }

  return { GUIDES, summarizeLive, attach };
});
