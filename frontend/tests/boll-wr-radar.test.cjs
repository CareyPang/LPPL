'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const Radar = require('../app/boll-wr-radar.js');

const SAMPLE = {
  schema: 'boll_wr_scan.v1',
  asof: '2026-12-29',
  universe_scanned: 600,
  counts: { b_selected: 1, b_near: 1, t1_leaders: 1 },
  b_selected: [
    {
      code: '300421', name: '力星股份', close: 14.2, pct: 2.1, market_cap_yi: 47.6,
      pe_ttm: 120.5, bollb: 0.14, wrma: 0.78, lower: 14.04, init_stop_25: 11.1,
      met_count: 8, missing: [], tier: 'B', risk_tags: ['中小盘'],
    },
  ],
  b_near: [
    {
      code: '300502', name: '新易盛', close: 159.91, pct: 1.35, market_cap_yi: 2230,
      pe_ttm: 15.3, bollb: 0.18, wrma: 0.92, lower: 146.92, init_stop_25: 131.3,
      met_count: 7, missing: ['近8日破下轨'], dist_lower_pct: -8.1, tier: 'A', risk_tags: ['大市值龙头'],
    },
  ],
  t1_leaders: [
    {
      code: '600519', name: '贵州茅台', close: 1528, pct: 3.1, market_cap_yi: 19200,
      pe_ttm: 22.1, bollb: 0.94, wrma: 0.18, lower: 1410, init_stop_25: 1445,
      met_count: 3, missing: [], tier: 'A', risk_tags: ['大市值龙头'],
    },
  ],
  note: '仅作研究复盘，不构成投资建议。',
};

test('BollWrRadar renders all 3 tabs with clickable stock.html links and graceful unpublished state', () => {
  const emptyHtml = Radar.html(null);
  assert.match(emptyHtml, /待首期发布/);
  assert.match(emptyHtml, /boll_wr_scan_daily/);

  const bHtml = Radar.html(SAMPLE, 'b_selected');
  assert.match(bHtml, /href="stock\.html\?code=300421"/);
  assert.match(bHtml, /力星股份/);
  assert.match(bHtml, /已扫描活跃股 600 只/);

  const nearHtml = Radar.html(SAMPLE, 'b_near');
  assert.match(nearHtml, /href="stock\.html\?code=300502"/);
  assert.match(nearHtml, /7\/8/);
  assert.match(nearHtml, /近8日破下轨/);

  const t1Html = Radar.html({
    ...SAMPLE,
    zero_survivorship_audit: { verdict: '零幸存者全样本核验：仅作趋势行情辅助体检雷达' },
  }, 't1_leaders');
  assert.match(t1Html, /href="stock\.html\?code=600519"/);
  assert.match(t1Html, /大市值龙头/);
  assert.match(t1Html, /回测边界披露/);
  assert.doesNotMatch(t1Html, /建议买入|值得买入|必涨|高胜率|NaN|undefined/);
});

test('market.html wires boll-wr-radar inside s-styles without modifying lppl-data.js', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'market.html'), 'utf8');
  assert.match(html, /id="boll-wr-radar"/);
  assert.match(html, /app\/boll-wr-radar\.js/);
  assert.match(html, /market\/boll_wr_scan_latest\.json/);
});
