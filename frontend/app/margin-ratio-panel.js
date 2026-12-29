/* 临界点 · 市场页「两融平均维持担保比例 vs 沪深300」双轴交互历史图 + 右侧文字解释 + 观察区提醒组件
   读取 market/margin_ratio_latest.json（首期未发布前自动降级读取 smallcap_latest.json.margin）；
   纯描述统计与历史对照，不构成买卖指令。 */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.MarginRatioPanel = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  const E = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);
  const num = (v) => typeof v === 'number' && Number.isFinite(v);
  const fmtPct = (v, d = 2) => (num(v) ? v.toFixed(d) + '%' : '—');
  const fmtYi = (v) => {
    if (!num(v)) return '—';
    return v >= 10000 ? (v / 10000).toFixed(2) + '万亿' : Math.round(v).toLocaleString('en-US') + '亿';
  };

  function classifyZone(ratio) {
    if (!num(ratio)) {
      return {
        zone: 'unknown', alert_level: 'normal',
        alert_title: '担保比例暂未读取',
        alert_desc: '等待盘后数据发布。',
      };
    }
    if (ratio <= 230) {
      return {
        zone: 'deep_low', alert_level: 'high',
        alert_title: `已跌破 230% 深度低位观察带（当前 ${ratio.toFixed(2)}%）`,
        alert_desc: '处于 2012 年以来极低 5% 分位附近，左尾高杠杆融资盘逼近追加/平仓线；建议同步核对宽基 ETF 放量与破净/右侧止跌信号，防范 2018 年式阴跌钝化。',
      };
    }
    if (ratio <= 240) {
      return {
        zone: 'watch_low', alert_level: 'elevated',
        alert_title: `已进入 220%–240% 左侧观察区（当前 ${ratio.toFixed(2)}%）`,
        alert_desc: '已落入历次大底与护盘高频出现的 220%–240% 区间；历史不保证即刻止跌，宜联动核对宽基 ETF 份额与右侧止跌确认。',
      };
    }
    if (ratio <= 250) {
      return {
        zone: 'approaching', alert_level: 'watch',
        alert_title: `临近 240% 左侧观察线（当前 ${ratio.toFixed(2)}%，距 240% 仅 +${(ratio - 240).toFixed(2)} 个百分点）`,
        alert_desc: '融资账户安全垫已收窄至历史偏低区间，若继续回落至 240% 以下将点亮左侧观察提醒。',
      };
    }
    if (ratio >= 280) {
      return {
        zone: 'high', alert_level: 'warm',
        alert_title: `处于高位安全垫区间（当前 ${ratio.toFixed(2)}%）`,
        alert_desc: '接近历史阶段高点中位线，杠杆盘整体安全垫厚、短期情绪偏热。',
      };
    }
    return {
      zone: 'neutral', alert_level: 'normal',
      alert_title: `处于常态区间（当前 ${ratio.toFixed(2)}%）`,
      alert_desc: '位于 250%–280% 中性区间，融资账户安全垫平稳。',
    };
  }

  function normalizePayload(panel, fallbackMargin) {
    if (panel && panel.schema === 'margin_ratio_v1' && Array.isArray(panel.series) && panel.series.length) {
      return panel;
    }
    if (fallbackMargin && num(fallbackMargin.ratio) && fallbackMargin.asof) {
      const series = (fallbackMargin.recent || []).slice().reverse().map((r) => [
        r.date, r.ratio, r.balance_yi ?? null, null,
      ]);
      const zone = classifyZone(fallbackMargin.ratio);
      const b240 = (fallbackMargin.below || []).find((x) => x.level === 240);
      const b230 = (fallbackMargin.below || []).find((x) => x.level === 230);
      return {
        schema: 'margin_ratio_v1',
        partial: true,
        asof: fallbackMargin.asof,
        since: fallbackMargin.since || (series[0] ? series[0][0] : ''),
        n: fallbackMargin.n || series.length,
        source: fallbackMargin.source || '东方财富数据中心·两融账户信息（转自中证数据）',
        note: fallbackMargin.note || '',
        latest: {
          date: fallbackMargin.asof,
          ratio: fallbackMargin.ratio,
          balance_yi: fallbackMargin.balance_yi ?? null,
          hs300: null,
          hs300_pct: null,
          rank_pct: fallbackMargin.rank_pct ?? null,
          median: fallbackMargin.median ?? 267.2,
          below_240_pct: b240 ? b240.pct : null,
          below_230_pct: b230 ? b230.pct : null,
          ...zone,
        },
        thresholds: { band_low: 220, deep: 230, watch: 240, low_median: 230.8, high_median: 283.3 },
        extrema: { lows: [], highs: [] },
        landmarks: [
          { label: '2015-08 股灾 2.0', date: '2015-08-26', ratio: 226.2 },
          { label: '2016-01 熔断底', date: '2016-01-28', ratio: 225.5 },
          { label: '2018-10 政策底', date: '2018-10-18', ratio: 215.6 },
          { label: '2019-01 2440 底', date: '2019-01-03', ratio: 228.9 },
          { label: '2022-04 2863 底', date: '2022-04-26', ratio: 235.1 },
          { label: '2024-02 2635 汇金增持 ETF', date: '2024-02-05', ratio: 222.0 },
          { label: '2024-09 924 前夕', date: '2024-09-18', ratio: 230.6 },
          { label: '2025-04 关税冲击托底', date: '2025-04-07', ratio: 240.5 },
        ],
        episodes: [],
        series,
      };
    }
    return null;
  }

  function renderChartSvg(data, startIdx, endIdx) {
    const all = data.series || [];
    const nAll = all.length;
    if (nAll < 2) return '<p class="note">历史序列不足，暂无法绘制双轴图。</p>';
    const s = Math.max(0, Math.min(nAll - 2, startIdx));
    const e = Math.max(s + 1, Math.min(nAll - 1, endIdx));
    const slice = all.slice(s, e + 1);
    const n = slice.length;

    // Main chart geometry
    const W = 760, H = 310, padL = 44, padR = 72, padT = 18, padB = 26;
    const plotW = W - padL - padR, plotH = H - padT - padB;

    const ratios = slice.map((r) => r[1]).filter(num);
    const hsVals = slice.map((r) => r[3]).filter(num);
    const th = data.thresholds || { low_median: 230.8, high_median: 283.3, watch: 240, band_low: 220 };
    const rMinRaw = Math.min(...ratios, th.band_low || 220, th.low_median || 230.8);
    const rMaxRaw = Math.max(...ratios, th.high_median || 283.3);
    const rMin = Math.floor((rMinRaw - 6) / 10) * 10;
    const rMax = Math.ceil((rMaxRaw + 6) / 10) * 10;
    const hasHs = hsVals.length >= 2;
    const hMin = hasHs ? Math.floor((Math.min(...hsVals) * 0.96) / 100) * 100 : 2000;
    const hMax = hasHs ? Math.ceil((Math.max(...hsVals) * 1.04) / 100) * 100 : 6000;

    const xOf = (i) => padL + (i / Math.max(1, n - 1)) * plotW;
    const yR = (v) => padT + (1 - (v - rMin) / Math.max(1, rMax - rMin)) * plotH;
    const yH = (v) => padT + (1 - (v - hMin) / Math.max(1, hMax - hMin)) * plotH;

    // Grid lines & axis ticks
    const rStep = (rMax - rMin) > 80 ? 20 : 10;
    const gridLines = [];
    for (let v = Math.ceil(rMin / rStep) * rStep; v <= rMax; v += rStep) {
      const y = yR(v);
      gridLines.push(`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#e5e9f0" stroke-width="1"/>`);
      gridLines.push(`<text x="${padL - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="#b91c1c" font-size="10">${v}%</text>`);
    }
    if (hasHs) {
      for (let k = 0; k <= 4; k++) {
        const hv = hMin + (hMax - hMin) * (k / 4);
        const y = yH(hv);
        gridLines.push(`<text x="${W - padR + 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="start" fill="#1d4ed8" font-size="10">${Math.round(hv).toLocaleString('en-US')}</text>`);
      }
    }

    // X-axis labels (5-6 evenly spaced dates)
    const xTicks = [];
    const nTicks = Math.min(6, n);
    for (let k = 0; k < nTicks; k++) {
      const idx = Math.round(k * (n - 1) / Math.max(1, nTicks - 1));
      const x = xOf(idx);
      const d = slice[idx][0];
      const lbl = n > 500 ? d.slice(0, 7) : d.slice(2, 10);
      xTicks.push(`<text x="${x.toFixed(1)}" y="${H - 7}" text-anchor="middle" fill="#64748b" font-size="10">${E(lbl)}</text>`);
    }

    // 220%-240% observation band shading
    const y240 = yR(Math.min(rMax, 240));
    const y220 = yR(Math.max(rMin, 220));
    const bandRect = y220 > y240
      ? `<rect x="${padL}" y="${y240.toFixed(1)}" width="${plotW}" height="${(y220 - y240).toFixed(1)}" fill="rgba(220,38,38,0.07)"/>`
      : '';

    // High / low median reference lines
    const yHighMed = yR(th.high_median || 283.3);
    const yLowMed = yR(th.low_median || 230.8);
    const refLines = `
      <line x1="${padL}" y1="${yHighMed.toFixed(1)}" x2="${W - padR}" y2="${yHighMed.toFixed(1)}" stroke="#10b981" stroke-width="1" stroke-dasharray="4 3"/>
      <text x="${W - padR + 5}" y="${(yHighMed - 2).toFixed(1)}" fill="#059669" font-size="9.5" font-weight="600">高点中位 ${(th.high_median || 283.3).toFixed(1)}%</text>
      <line x1="${padL}" y1="${yLowMed.toFixed(1)}" x2="${W - padR}" y2="${yLowMed.toFixed(1)}" stroke="#dc2626" stroke-width="1" stroke-dasharray="4 3"/>
      <text x="${W - padR + 5}" y="${(yLowMed + 10).toFixed(1)}" fill="#dc2626" font-size="9.5" font-weight="600">低点中位 ${(th.low_median || 230.8).toFixed(1)}%</text>
    `;

    // Build SVG polylines (stride slightly if >900 points for crisp performance)
    const stride = n > 900 ? Math.ceil(n / 900) : 1;
    const ratioPts = [];
    const hsPts = [];
    for (let i = 0; i < n; i += stride) {
      const row = slice[i];
      if (num(row[1])) ratioPts.push(`${xOf(i).toFixed(1)},${yR(row[1]).toFixed(1)}`);
      if (hasHs && num(row[3])) hsPts.push(`${xOf(i).toFixed(1)},${yH(row[3]).toFixed(1)}`);
    }
    // Always include the exact final point
    const lastRow = slice[n - 1];
    if (num(lastRow[1])) ratioPts.push(`${xOf(n - 1).toFixed(1)},${yR(lastRow[1]).toFixed(1)}`);
    if (hasHs && num(lastRow[3])) hsPts.push(`${xOf(n - 1).toFixed(1)},${yH(lastRow[3]).toFixed(1)}`);

    // Extrema markers inside visible range
    const dateToSliceIdx = new Map();
    slice.forEach((row, idx) => dateToSliceIdx.set(row[0], idx));
    const extMarkers = [];
    const drawExtrema = (list, color, isLow) => {
      let lastX = -999;
      (list || []).forEach((pt) => {
        const idx = dateToSliceIdx.get(pt.date);
        if (idx == null) return;
        const x = xOf(idx);
        if (x - lastX < 42) return;
        lastX = x;
        const y = yR(pt.ratio);
        const dy = isLow ? 13 : -7;
        extMarkers.push(
          `<polygon points="${x.toFixed(1)},${(y - 3.5).toFixed(1)} ${(x + 3.5).toFixed(1)},${y.toFixed(1)} ${x.toFixed(1)},${(y + 3.5).toFixed(1)} ${(x - 3.5).toFixed(1)},${y.toFixed(1)}" fill="${color}"/>` +
          `<text x="${x.toFixed(1)}" y="${(y + dy).toFixed(1)}" text-anchor="middle" fill="${color}" font-size="9.5" font-weight="600">${pt.ratio.toFixed(1)}%</text>`
        );
      });
    };
    drawExtrema(data.extrema?.lows, '#b45309', true);
    drawExtrema(data.extrema?.highs, '#047857', false);

    // Current value badges on right axis
    const curY = num(lastRow[1]) ? yR(lastRow[1]) : padT;
    const curBadge = `
      <rect x="${W - padR + 2}" y="${(curY - 9).toFixed(1)}" width="66" height="18" rx="4" fill="#fff1f2" stroke="#dc2626"/>
      <text x="${W - padR + 35}" y="${(curY + 3.5).toFixed(1)}" text-anchor="middle" fill="#b91c1c" font-size="10.5" font-weight="700">${fmtPct(lastRow[1], 2)}</text>
    `;

    // Bottom panoramic financing balance mini-chart (full 2012-present history)
    const BH = 64, bPadT = 8, bPadB = 16, bPlotH = BH - bPadT - bPadB;
    const bals = all.map((r) => r[2]).filter(num);
    const bMax = bals.length ? Math.max(...bals) * 1.08 : 25000;
    const bxOf = (idx) => padL + (idx / Math.max(1, nAll - 1)) * plotW;
    const byOf = (v) => bPadT + (1 - Math.max(0, v) / Math.max(1, bMax)) * bPlotH;
    const bStride = nAll > 500 ? Math.ceil(nAll / 500) : 1;
    const bPts = [];
    for (let i = 0; i < nAll; i += bStride) {
      if (num(all[i][2])) bPts.push(`${bxOf(i).toFixed(1)},${byOf(all[i][2]).toFixed(1)}`);
    }
    if (num(all[nAll - 1][2])) bPts.push(`${bxOf(nAll - 1).toFixed(1)},${byOf(all[nAll - 1][2]).toFixed(1)}`);
    const areaPath = bPts.length > 1
      ? `M ${bPts[0]} L ${bPts.slice(1).join(' L ')} L ${bxOf(nAll - 1).toFixed(1)},${(BH - bPadB).toFixed(1)} L ${padL},${(BH - bPadB).toFixed(1)} Z`
      : '';
    const winX1 = bxOf(s), winX2 = bxOf(e);

    return `
      <div class="mgr-svg-wrap" data-mgr-start="${s}" data-mgr-end="${e}">
        <svg class="mgr-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="两融平均维持担保比例与沪深300历史对照图">
          ${bandRect}
          ${gridLines.join('')}
          ${refLines}
          ${hasHs ? `<polyline fill="none" stroke="#1d4ed8" stroke-width="1.35" points="${hsPts.join(' ')}"/>` : ''}
          <polyline fill="none" stroke="#dc2626" stroke-width="1.6" points="${ratioPts.join(' ')}"/>
          ${extMarkers.join('')}
          ${curBadge}
          ${xTicks.join('')}
          <line class="mgr-cross-x" x1="0" y1="${padT}" x2="0" y2="${H - padB}" stroke="#64748b" stroke-width="1" stroke-dasharray="3 2" visibility="hidden"/>
        </svg>
        <div class="mgr-bal-head"><span>全市场两融余额（亿元）· 全景</span><span>最新 ${E(fmtYi(data.latest?.balance_yi))}</span></div>
        <svg class="mgr-bal-svg" viewBox="0 0 ${W} ${BH}" role="img" aria-label="全市场两融余额全景图">
          ${areaPath ? `<path d="${areaPath}" fill="rgba(180,83,9,0.12)" stroke="#b45309" stroke-width="1.2"/>` : ''}
          <rect x="${winX1.toFixed(1)}" y="${bPadT}" width="${Math.max(4, winX2 - winX1).toFixed(1)}" height="${bPlotH}" fill="rgba(37,99,235,0.14)" stroke="#2563eb" stroke-width="1"/>
          <text x="${padL - 4}" y="${bPadT + 8}" text-anchor="end" fill="#64748b" font-size="9">${(bMax / 10000).toFixed(1)}万亿</text>
          <text x="${padL - 4}" y="${BH - bPadB}" text-anchor="end" fill="#64748b" font-size="9">0</text>
          <text x="${padL + 2}" y="${BH - 3}" fill="#64748b" font-size="9">${E(all[0][0].slice(0, 7))}</text>
          <text x="${W - padR}" y="${BH - 3}" text-anchor="end" fill="#64748b" font-size="9">${E(all[nAll - 1][0].slice(0, 7))}</text>
        </svg>
      </div>`;
  }

  function renderExplainer(data) {
    const lat = data.latest || {};
    const th = data.thresholds || { low_median: 230.8, high_median: 283.3 };
    const landmarksHtml = (data.landmarks || []).map((lm) => `
      <tr>
        <td>${E(lm.label)}</td>
        <td class="r"><strong>${fmtPct(lm.ratio, 1)}</strong></td>
        <td class="r">${E(lm.date.slice(0, 7))}</td>
      </tr>`).join('');
    const epHtml = (data.episodes || []).map((ep) => `
      <tr>
        <td>≤ ${ep.threshold}%</td>
        <td class="r">${ep.episodes} 段</td>
        <td class="r">${ep.win_60d_pct == null ? '—' : ep.win_60d_pct.toFixed(0) + '%'}（${ep.median_60d_pct == null ? '—' : (ep.median_60d_pct > 0 ? '+' : '') + ep.median_60d_pct.toFixed(1) + '%'}）</td>
        <td class="r">${ep.win_120d_pct == null ? '—' : ep.win_120d_pct.toFixed(0) + '%'}（${ep.median_120d_pct == null ? '—' : (ep.median_120d_pct > 0 ? '+' : '') + ep.median_120d_pct.toFixed(1) + '%'}）</td>
      </tr>`).join('');

    return `
      <aside class="mgr-explain" aria-label="两融维持担保比例文字解释">
        <h4>指标解读与国家队托底对照</h4>
        <div class="mgr-exp-block">
          <b>1. 什么是维持担保比例？</b>
          <p>反映全市场两融账户「总担保资产 ÷ 两融负债」的平均安全垫（中证数据 T+1 公布）。平均值跌向 <b>220%–240%</b> 时，尾部高杠杆融资盘已逼近 <b>140% 警戒线 / 130% 平仓线</b>，容易引发连环强平与流动性踩踏。</p>
        </div>
        <div class="mgr-exp-block">
          <b>2. 国家队都在 220%–240% 进场吗？</b>
          <p>2015 年以来多数急跌大底与护盘确实落在 <b>220%–240%</b>（低点中位线约 <b>${(th.low_median || 230.8).toFixed(1)}%</b>），但<b>并无官方明文红线</b>——如 2020-03（256.5%）、2023-10 汇金增持 ETF（247.0%）均未跌破 240%。</p>
        </div>
        <div class="mgr-exp-block">
          <b>3. 到达观察带如何防“接飞刀”？</b>
          <p>熊市阴跌会钝化：2018-06 首次跌破 240%（234%）后仍阴跌 4 个月至 215.6%。进入 240% 以下建议三步核对：<b>① 看 <a href="nt.html">宽基 ETF 份额</a>是否同步放量</b>；<b>② 看 <a href="#s-bottom">五维底部与破净率</a></b>；<b>③ 等右侧站回均线确认</b>。</p>
        </div>
        ${landmarksHtml ? `<details class="mgr-details" open><summary>历次大底与护盘窗口实测值</summary>
          <table class="mgr-mini-t"><thead><tr><th>阶段</th><th class="r">最低担保比</th><th class="r">时间</th></tr></thead><tbody>${landmarksHtml}</tbody></table>
        </details>` : ''}
        ${epHtml ? `<details class="mgr-details"><summary>独立事件段（间隔 ≥ 60 日）沪深 300 统计</summary>
          <table class="mgr-mini-t"><thead><tr><th>首次触及</th><th class="r">段数</th><th class="r">+60日胜(中位)</th><th class="r">+120日胜(中位)</th></tr></thead><tbody>${epHtml}</tbody></table>
          <p class="note">仅作历史描述统计，含 2013–2015 早期阶段；不构成投资建议。</p>
        </details>` : ''}
        <p class="note">当前 ${fmtPct(lat.ratio, 2)}（${E(lat.date || data.asof || '—')}），位于 ${E(data.since || '2012')} 以来 ${num(lat.rank_pct) ? lat.rank_pct + '%' : '—'} 分位；低于 240% 交易日占 ${num(lat.below_240_pct) ? lat.below_240_pct + '%' : '—'}，低于 230% 占 ${num(lat.below_230_pct) ? lat.below_230_pct + '%' : '—'}。</p>
      </aside>`;
  }

  function html(panel, fallbackMargin, opts) {
    const data = normalizePayload(panel, fallbackMargin);
    if (!data) {
      return '<div class="mgr-box"><h3>全市场两融平均维持担保比例</h3><p class="note">担保比例数据暂未加载。</p></div>';
    }
    const lat = data.latest || {};
    const all = data.series || [];
    const nAll = all.length;
    const rangeKey = opts?.rangeKey || (nAll > 760 ? '3y' : 'all');
    let startIdx = opts?.startIdx;
    let endIdx = opts?.endIdx;
    if (!Number.isInteger(startIdx) || !Number.isInteger(endIdx)) {
      endIdx = Math.max(0, nAll - 1);
      const span = rangeKey === '1y' ? 245 : rangeKey === '3y' ? 735 : rangeKey === '5y' ? 1220 : nAll;
      startIdx = Math.max(0, nAll - span);
    }
    const alertCls = lat.alert_level === 'high' ? 'is-high'
      : lat.alert_level === 'elevated' ? 'is-elevated'
      : lat.alert_level === 'watch' ? 'is-watch'
      : lat.alert_level === 'warm' ? 'is-warm' : 'is-normal';

    const rangeBtns = [
      ['1y', '近1年'], ['3y', '近3年'], ['5y', '近5年'], ['all', '全景(2012+)'],
    ].map(([k, lbl]) => `<button type="button" class="mgr-rbtn" data-mgr-range="${k}" aria-pressed="${String(rangeKey === k)}">${lbl}</button>`).join('');

    return `
      <div class="mgr-box" aria-label="全市场两融平均维持担保比例历史与解读">
        <div class="mgr-alert ${alertCls}" role="status">
          <div class="mgr-alert-main">
            <strong>${E(lat.alert_title || '两融平均维持担保比例')}</strong>
            <span>${E(lat.alert_desc || '')}</span>
          </div>
          <div class="mgr-alert-links">
            <a href="nt.html">核对宽基 ETF 份额 ›</a>
            <a href="#s-bottom">五维底部矩阵 ›</a>
          </div>
        </div>

        <div class="mgr-grid">
          <div class="mgr-left">
            <div class="mgr-toolbar">
              <div class="mgr-legend">
                <span class="mgr-dot-r">平均维持担保比例（左轴）</span>
                <span class="mgr-dot-b">沪深300（右轴）</span>
                <span class="mgr-dot-band">220%–240% 观察带</span>
              </div>
              <div class="mgr-ranges" role="group" aria-label="担保比例区间切换">${rangeBtns}</div>
            </div>
            <div class="mgr-hover" data-mgr-hover>
              截至 <b>${E(lat.date || data.asof || '—')}</b> · 担保比例 <b class="up">${fmtPct(lat.ratio, 2)}</b> · 融资余额 <b>${E(fmtYi(lat.balance_yi))}</b>${num(lat.hs300) ? ` · 沪深300 <b>${lat.hs300.toFixed(2)}</b>` : ''}
            </div>
            ${renderChartSvg(data, startIdx, endIdx)}
            ${nAll > 30 ? `<div class="mgr-sliders" aria-label="拖动缩放历史窗口">
              <label>起点 <input type="range" data-mgr-slider="start" min="0" max="${Math.max(0, nAll - 21)}" value="${startIdx}"></label>
              <label>终点 <input type="range" data-mgr-slider="end" min="20" max="${nAll - 1}" value="${endIdx}"></label>
            </div>` : ''}
            <p class="note">${data.partial ? '完整 2012 年以来长历史序列将在下次盘后日更自动发布，当前先展示最近 20 日实时监控与历史对照。' : `来源：${E(data.source)}，截至 ${E(data.asof)}（共 ${data.n} 个交易日）。比行情晚一个交易日公布；只作历史对照，不构成投资建议。`}</p>
          </div>
          ${renderExplainer(data)}
        </div>
      </div>`;
  }

  function alertSnippetHtml(panel, fallbackMargin) {
    const data = normalizePayload(panel, fallbackMargin);
    if (!data || !data.latest || !num(data.latest.ratio)) return '';
    const lat = data.latest;
    const tone = lat.alert_level === 'high' ? 'high' : lat.alert_level === 'elevated' ? 'elevated' : lat.alert_level === 'watch' ? 'watch' : 'normal';
    const badge = lat.zone === 'deep_low' ? '深度低位提醒'
      : lat.zone === 'watch_low' ? '低位观察提醒'
      : lat.zone === 'approaching' ? '临近 240% 观察线'
      : lat.zone === 'high' ? '高位安全垫' : '常态区间';
    return `<div class="al-margin-box is-${tone}">
      <div><b>两融平均维持担保比例</b> · <strong>${fmtPct(lat.ratio, 2)}</strong>（${E(lat.date)}，历史 ${num(lat.rank_pct) ? lat.rank_pct + '%' : '—'} 分位）· <span class="al-margin-tag">${E(badge)}</span></div>
      <p>${E(lat.alert_desc)} <a href="market.html#s-mg">查看完整历史对照图与文字解释 ›</a></p>
    </div>`;
  }

  function mount(el, panel, fallbackMargin) {
    if (!el) return;
    const data = normalizePayload(panel, fallbackMargin);
    if (!data) {
      el.innerHTML = html(null, null);
      return;
    }
    const nAll = (data.series || []).length;
    let rangeKey = nAll > 760 ? '3y' : 'all';
    let endIdx = Math.max(0, nAll - 1);
    let startIdx = Math.max(0, nAll - (rangeKey === '3y' ? 735 : nAll));

    function draw() {
      el.innerHTML = html(data, null, { rangeKey, startIdx, endIdx });
      const svg = el.querySelector('.mgr-svg');
      const hover = el.querySelector('[data-mgr-hover]');
      const cross = el.querySelector('.mgr-cross-x');
      if (svg && hover && nAll > 1) {
        const slice = data.series.slice(startIdx, endIdx + 1);
        const onMove = (ev) => {
          const rect = svg.getBoundingClientRect();
          if (!rect.width) return;
          const xSvg = ((ev.clientX - rect.left) / rect.width) * 760;
          const rel = Math.max(0, Math.min(1, (xSvg - 44) / (760 - 44 - 72)));
          const idx = Math.round(rel * (slice.length - 1));
          const row = slice[idx];
          if (!row) return;
          const cx = 44 + (idx / Math.max(1, slice.length - 1)) * (760 - 44 - 72);
          if (cross) {
            cross.setAttribute('x1', cx.toFixed(1));
            cross.setAttribute('x2', cx.toFixed(1));
            cross.setAttribute('visibility', 'visible');
          }
          hover.innerHTML = `日期 <b>${E(row[0])}</b> · 担保比例 <b class="up">${fmtPct(row[1], 2)}</b> · 融资余额 <b>${E(fmtYi(row[2]))}</b>${num(row[3]) ? ` · 沪深300 <b>${row[3].toFixed(2)}</b>` : ''}`;
        };
        svg.addEventListener('mousemove', onMove);
        svg.addEventListener('mouseleave', () => {
          if (cross) cross.setAttribute('visibility', 'hidden');
        });
      }
    }

    el.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-mgr-range]');
      if (!btn) return;
      rangeKey = btn.dataset.mgrRange;
      endIdx = Math.max(0, nAll - 1);
      const span = rangeKey === '1y' ? 245 : rangeKey === '3y' ? 735 : rangeKey === '5y' ? 1220 : nAll;
      startIdx = Math.max(0, nAll - span);
      draw();
    });

    el.addEventListener('input', (ev) => {
      const slider = ev.target.closest('[data-mgr-slider]');
      if (!slider) return;
      rangeKey = 'custom';
      const val = Number(slider.value);
      if (slider.dataset.mgrSlider === 'start') {
        startIdx = Math.min(val, Math.max(0, endIdx - 20));
      } else {
        endIdx = Math.max(val, Math.min(nAll - 1, startIdx + 20));
      }
      draw();
    });

    draw();
  }

  return { classifyZone, normalizePayload, html, alertSnippetHtml, mount };
});
