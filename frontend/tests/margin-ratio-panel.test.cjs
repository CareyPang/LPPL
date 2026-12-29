'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const Panel = require('../app/margin-ratio-panel.js');

const SAMPLE_PANEL = {
  schema: 'margin_ratio_v1',
  asof: '2026-12-28',
  since: '2012-09-27',
  n: 3389,
  source: '东方财富数据中心·两融账户信息（转自中证数据）',
  latest: {
    date: '2026-12-28',
    ratio: 236.4,
    balance_yi: 21894,
    hs300: 3902.84,
    hs300_pct: -0.68,
    rank_pct: 12.4,
    median: 267.2,
    below_240_pct: 16.1,
    below_230_pct: 4.3,
    zone: 'watch_low',
    alert_level: 'elevated',
    alert_title: '已进入 220%–240% 左侧观察区（当前 236.40%）',
    alert_desc: '已落入历次大底与护盘高频出现的 220%–240% 区间。',
  },
  thresholds: { band_low: 220, deep: 230, watch: 240, low_median: 230.8, high_median: 283.3 },
  extrema: {
    lows: [{ date: '2024-02-05', ratio: 222.0 }, { date: '2024-09-18', ratio: 230.6 }],
    highs: [{ date: '2024-10-08', ratio: 299.8 }],
  },
  landmarks: [{ label: '2024-02 2635 汇金增持 ETF', date: '2024-02-05', ratio: 222.0 }],
  episodes: [{ threshold: 240, episodes: 18, win_60d_pct: 55.6, median_60d_pct: 4.1, win_120d_pct: 55.6, median_120d_pct: 5.8 }],
  series: [
    ['2024-02-05', 222.0, 14818, 3200.4],
    ['2024-09-18', 230.6, 13729, 3171.0],
    ['2024-10-08', 299.8, 15420, 4256.1],
    ['2026-12-28', 236.4, 21894, 3902.84],
  ],
};

test('MarginRatioPanel renders dual-axis chart, right-hand explainer, watch-zone alert, and fallback mode', () => {
  const fullHtml = Panel.html(SAMPLE_PANEL, null);
  assert.match(fullHtml, /已进入 220%–240% 左侧观察区/);
  assert.match(fullHtml, /class="mgr-svg"/);
  assert.match(fullHtml, /class="mgr-bal-svg"/);
  assert.match(fullHtml, /class="mgr-explain"/);
  assert.match(fullHtml, /指标解读与国家队托底对照/);
  assert.match(fullHtml, /2024-02 2635 汇金增持 ETF/);
  assert.match(fullHtml, /高点中位 283\.3%/);
  assert.match(fullHtml, /低点中位 230\.8%/);

  // Fallback to smallcap_latest.json.margin before first margin_ratio_latest.json is published
  const fbHtml = Panel.html(null, {
    asof: '2026-12-25',
    since: '2012-09-27',
    n: 3388,
    ratio: 244.9,
    balance_yi: 21938,
    rank_pct: 21,
    median: 267.2,
    below: [{ level: 240, pct: 16.1 }, { level: 230, pct: 4.3 }],
    recent: [
      { date: '2026-12-25', ratio: 244.9, balance_yi: 21938 },
      { date: '2026-12-24', ratio: 249.1, balance_yi: 22137 },
    ],
  });
  assert.match(fbHtml, /临近 240% 左侧观察线/);
  assert.match(fbHtml, /244\.90%/);

  // Alert page snippet
  const alertHtml = Panel.alertSnippetHtml(SAMPLE_PANEL, null);
  assert.match(alertHtml, /低位观察提醒/);
  assert.match(alertHtml, /market\.html#s-mg/);
});

test('market.html and alert.html wire margin-ratio-panel without touching lppl-data.js', () => {
  const market = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
  const alert = fs.readFileSync(path.join(__dirname, '..', 'alert.html'), 'utf8');
  assert.match(market, /id="mg-ratio-panel"/);
  assert.match(market, /app\/margin-ratio-panel\.js/);
  assert.match(market, /market\/margin_ratio_latest\.json/);
  assert.match(alert, /id="al-margin-watch"/);
  assert.match(alert, /app\/margin-ratio-panel\.js/);
});
