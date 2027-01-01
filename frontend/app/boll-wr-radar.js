/* 临界点 · 市场页「布林威廉 V2 每日盘后扫描雷达」组件
   读取 market/boll_wr_scan_latest.json，展示 B背精选 / 准B背盯盘 / 大市值龙头 T1 突破三组榜单，
   点击任意标的直达 stock.html?code=XXXXXX 查看完整 5 年体检台。 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.BollWrRadar = factory();
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  const TABS = [
    ['b_selected', '今日 B背 精选（R8a·深跌超卖优先）'],
    ['b_near', '准 B背 盯盘池（7/8 达标）'],
    ['t1_leaders', '大市值龙头 T1 趋势观察'],
  ];

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[ch]);
  }
  function num(v, d = 2) {
    return Number.isFinite(Number(v)) ? Number(v).toFixed(d) : '—';
  }
  function signedPct(v) {
    if (!Number.isFinite(Number(v))) return '—';
    const x = Number(v);
    return `${x > 0 ? '+' : ''}${x.toFixed(2)}%`;
  }

  function renderTable(tab, rows) {
    if (!Array.isArray(rows) || !rows.length) {
      const emptyCopy = {
        b_selected: '当日扫描池中暂无同时满足全部 8 项条件的正式 B背（R8a）标的。',
        b_near: '当日暂无 7/8 达标或贴近布林下轨的准 B背 盯盘标的。',
        t1_leaders: '当日暂无满足大市值流动门槛且触发 T1 突破的趋势龙头。',
      };
      return `<p class="note">${esc(emptyCopy[tab] || '当前榜单暂无符合条件标的。')}</p>`;
    }
    const extraHead = tab === 'b_near' ? '<th>亮灯与缺口</th>' : '<th>风险与股性</th>';
    const bodyRows = rows.map((r) => {
      const tags = (Array.isArray(r.risk_tags) ? r.risk_tags : [])
        .map((t) => `<span class="bwr-tag ${t.includes('亏损') ? 'is-warn' : ''}">${esc(t)}</span>`)
        .join('');
      const extraCell = tab === 'b_near'
        ? `<td><strong>${r.met_count ?? '—'}/8</strong> · 缺 ${esc((r.missing || []).slice(0, 2).join('、') || '—')}${Number.isFinite(r.dist_lower_pct) ? `（距下轨 ${r.dist_lower_pct.toFixed(1)}%）` : ''}</td>`
        : `<td>${tags || esc(r.tier || '—')}</td>`;
      const pctCls = Number(r.pct) > 0 ? 'up' : Number(r.pct) < 0 ? 'dn' : '';
      return `<tr>
        <td><a class="bwr-link" href="stock.html?code=${encodeURIComponent(r.code)}"><strong>${esc(r.name)}</strong> <small>${esc(r.code)}</small></a></td>
        <td class="r">${num(r.close, 2)}</td>
        <td class="r ${pctCls}">${signedPct(r.pct)}</td>
        <td class="r">${num(r.market_cap_yi, 0)}亿</td>
        <td class="r">${num(r.pe_ttm, 1)}</td>
        <td class="r">${num(r.bollb, 2)} / ${num(r.wrma, 2)}</td>
        <td class="r">${num(r.lower, 2)} / ${num(r.init_stop_25, 2)}</td>
        ${extraCell}
      </tr>`;
    }).join('');
    return `<div class="table-scroll"><p class="bwr-swipe-hint">← 左右滑动查看完整指标 →</p><table class="bwr-table"><thead><tr>
      <th>标的（点进 5 年体检）</th><th class="r">收盘</th><th class="r">涨跌</th>
      <th class="r">总市值</th><th class="r">PE</th><th class="r">BOLLB / WRMA</th>
      <th class="r">下轨 / 2.5ATR防守</th>${extraHead}
    </tr></thead><tbody>${bodyRows}</tbody></table></div>`;
  }

  function html(data, activeTab) {
    if (!data || data.schema !== 'boll_wr_scan.v1') {
      return `<div class="bwr-box">
        <div class="bwr-head"><h3>布林威廉 V2 · 每日盘后扫描雷达</h3><span class="bwr-meta">待首期发布</span></div>
        <p class="note">每日盘后扫描数据尚未发布首份快照；工作流 <code>boll_wr_scan_daily</code> 运行后将自动展示当日 B背 精选、准 B背 盯盘池与大市值龙头 T1 突破榜单，点击直达个股 5 年体检台。</p>
      </div>`;
    }
    const counts = data.counts || {};
    const tab = TABS.some(([id]) => id === activeTab)
      ? activeTab
      : ((counts.b_selected || 0) > 0 ? 'b_selected' : ((counts.b_near || 0) > 0 ? 'b_near' : 't1_leaders'));
    const tabButtons = TABS.map(([id, label]) => {
      const n = counts[id] ?? (Array.isArray(data[id]) ? data[id].length : 0);
      return `<button type="button" class="bwr-tab" data-bwr-tab="${id}" aria-pressed="${String(id === tab)}">${esc(label)} <small>(${n})</small></button>`;
    }).join('');
    const auditVerdict = data.zero_survivorship_audit && data.zero_survivorship_audit.verdict
      ? `<p class="note"><strong>回测边界披露</strong>：${esc(data.zero_survivorship_audit.verdict)}</p>`
      : '';
    return `<div class="bwr-box" aria-label="布林威廉 V2 每日盘后扫描雷达">
      <div class="bwr-head">
        <h3>布林威廉 V2 · 每日盘后扫描雷达 <small>（辅助体检·非独立买点）</small></h3>
        <span class="bwr-meta">截至 ${esc(data.asof || '—')} · 前复权（QFQ）实盘价 · 已扫描活跃股 ${data.universe_scanned ?? '—'} 只</span>
      </div>
      <div class="bwr-tabs" role="group" aria-label="扫描榜单切换">${tabButtons}</div>
      ${renderTable(tab, data[tab])}
      ${auditVerdict}
      <p class="note">${esc(data.note || '仅作研究复盘筛选，不构成投资建议。')}</p>
    </div>`;
  }

  function mount(el, data) {
    if (!el) return;
    let currentData = data;
    let activeTab = null;
    const draw = () => { el.innerHTML = html(currentData, activeTab); };
    el.addEventListener('click', (event) => {
      const btn = event.target.closest('[data-bwr-tab]');
      if (!btn) return;
      activeTab = btn.dataset.bwrTab;
      draw();
    });
    draw();
    return {
      update(nextData) { currentData = nextData; draw(); },
    };
  }

  return { TABS, html, mount };
});
