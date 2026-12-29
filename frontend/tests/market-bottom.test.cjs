const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
const start = html.indexOf('  function renderBottom(data) {');
const end = html.indexOf('\n  function renderAbnormal(data) {', start);
const renderSource = html.slice(start, end);

function render(data, ctx) {
  const elements = {
    'src-bottom': { textContent: '' },
    'bottom-body': { innerHTML: '' },
  };
  const context = vm.createContext({
    $: (id) => elements[id],
    esc: (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    })[ch]),
  });
  vm.runInContext(
    `const bottomBody = $('bottom-body');\n${renderSource}\nglobalThis.renderBottom = renderBottom;`,
    context,
  );
  context.renderBottom(data, ctx);
  return elements;
}

function panel(eventDate) {
  return {
    current: {
      erp: 0.05,
      erp_pct: 0.92,
      pbn_ratio: 0.12,
      pbn_pct: 0.91,
      signal: true,
      last_event_date: eventDate,
    },
    events: [{ date: eventDate, ret_250: 0.1, post_min: -0.05 }],
    summary: { n_events: 1, n_up_250: 1, n_with_250d: 1 },
    baseline: { share_up_250: 0.54 },
    notes: ['历史回测样本'],
  };
}

test('bottom signal renders separate HS300 and A500 panels and sample counts', () => {
  const elements = render({
    asof: '2026-11-13',
    current: panel('2024-01-19').current,
    events: panel('2024-01-19').events,
    summary: panel('2024-01-19').summary,
    baseline: panel('2024-01-19').baseline,
    notes: ['HS300 note'],
    sources: { ebs: 'AkShare' },
    a500: { ...panel('2024-06-25'), asof: '2026-11-12' },
  });

  assert.match(elements['bottom-body'].innerHTML, /沪深300/);
  assert.match(elements['bottom-body'].innerHTML, /中证A500/);
  assert.match(elements['bottom-body'].innerHTML, /2024-01-19/);
  assert.match(elements['bottom-body'].innerHTML, /2024-06-25/);
  assert.match(elements['bottom-body'].innerHTML, /截至 2026-11-13/);
  assert.match(
    elements['bottom-body'].innerHTML,
    /截至 2026-11-13 · 样本 n=1/,
  );
  assert.match(
    elements['bottom-body'].innerHTML,
    /截至 2026-11-12，滞后于沪深300（截至 2026-11-13） · 样本 n=1/,
  );
  assert.match(elements['bottom-body'].innerHTML, /历史分位。/);
  assert.equal(elements['src-bottom'].textContent, 'AkShare');
});

test('bottom signal shows an unloaded A500 panel when data is absent', () => {
  const elements = render({
    asof: '2026-11-13',
    ...panel('2024-01-19'),
    sources: { ebs: 'AkShare' },
  });

  assert.match(elements['bottom-body'].innerHTML, /沪深300/);
  assert.match(elements['bottom-body'].innerHTML, /中证A500 数据未加载。/);
  assert.match(elements['bottom-body'].innerHTML, /A 股破净率（PB &lt; 1）历史大底对比表/);
  assert.match(elements['bottom-body'].innerHTML, /2024-02 2635点当日/);
  assert.match(elements['bottom-body'].innerHTML, /乐咕破净口径说明/);
  assert.match(elements['bottom-body'].innerHTML, /五维底部综合核对矩阵/);
  assert.equal(elements['src-bottom'].textContent, 'AkShare');
});

test('bottom five-dimension matrix integrates breadth, Fed macro, yields, and stays free of advice words', () => {
  const elements = render(
    {
      asof: '2026-12-28',
      current: {
        erp: 0.0635,
        erp_pct: 0.528,
        pbn_ratio: 0.1246,
        pbn_pct: 0.895,
        signal: false,
        last_event_date: '2024-09-23',
      },
      events: [],
      summary: { n_events: 0, n_up_250: 0, n_with_250d: 0 },
      baseline: { share_up_250: 0.54 },
      notes: [],
      sources: { ebs: 'AkShare' },
      bond_yields: { date: '2026-12-28', cn_10y: 1.5456, us_10y: 5.04, spread_bp: -349.4 },
      pbn_table: {
        latest: { date: '2026-12-28', below_net_asset: 651, total_company: 5225, ratio: 0.1246, pct_all: 0.965, erp: 0.0635 },
      },
    },
    {
      breadth: {
        latest: {
          amount_yi: 11500.2,
          amount_ratio20: 0.727,
          MCL: -214.1,
          mcl_trend_days: -2,
          trin_amt: 0.68,
          P20: 0.209,
          P250: 0.092,
        },
        history: [{ amount_yi: 11500.2 }, { amount_yi: 16000 }, { amount_yi: 20000 }],
      },
      macro: {
        treasury: { latest: { date: '2026-12-28', curve: { '2 Yr': 4.85, '10 Yr': 5.04 } } },
        rates: {
          effr: { latest: { date: '2026-12-24', rate: 4.14, target_rate_from: 4.0, target_rate_to: 4.25 } },
          sofr: { latest: { date: '2026-12-24', rate: 4.22 } },
        },
        fx: { series: { CNY: { latest: { date: '2026-12-24', value: 6.6785 } } } },
      },
      market: {
        valuation: { indices: { '000300': { pe1: 13.93, pe_pct10y: 0.7355 } } },
        margin: { data: { fin_balance_all: 2177326203595, fin_balance_all_change_20d_pct: 0.0375 } },
      },
    },
  );
  const out = elements['bottom-body'].innerHTML;
  assert.match(out, /0 &lt; PB &lt; 1/);
  assert.match(out, /包含 ST\/\*ST/);
  assert.match(out, /美联储目标区间 4\.00%–4\.25%（EFFR 4\.14%）/);
  assert.match(out, /SOFR 4\.22%/);
  assert.match(out, /美债10Y 5\.04%/);
  assert.match(out, /中债10Y 1\.55%（中美利差 -349bp）/);
  assert.match(out, /USD\/CNY 6\.6785/);
  assert.match(out, /偏紧（外部压制）/);
  assert.match(out, /半达标（缩量但未拐头）/);
  assert.match(out, /结构性深跌 \/ 左侧磨底观察区/);
  assert.doesNotMatch(out, /买入|卖出|加仓|减仓|止损|止盈|建仓|清仓|抄底|逃顶|准确率|胜率/);
});
