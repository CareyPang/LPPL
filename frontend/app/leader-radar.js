/* Descriptive snapshots only. Rankings, roles and phase come from the published producer. */
(function (G) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
  const finite = Number.isFinite;
  const num = v => finite(v) ? String(v) : '—';
  const time = t => t ? esc(t.slice(11, 16)) : '—';
  const cls = v => !finite(v) || v === 0 ? '' : v > 0 ? 'lr-red' : 'lr-green';
  const signed = (v, digits = 0) => finite(v) ? (v > 0 ? '+' : '') + v.toFixed(digits) : '—';
  function money(v, sign = true) {
    if (!finite(v)) return '缺数';
    const amount = Math.abs(v), wan = amount > 0 && amount < 1e7;
    const scaled = amount / (wan ? 1e4 : 1e8);
    const prefix = v < 0 ? '−' : sign && v > 0 ? '+' : '';
    return prefix + scaled.toFixed(wan ? 0 : 2) + (wan ? '万' : '亿');
  }
  const net = v => '<span class="' + cls(v) + '">' + money(v) + '</span>';
  const percent = v => finite(v) ? v.toFixed(2) + '%' : '—';
  const stage = g => '<span class="lr-phase" data-phase="' + esc(g.stage) + '">' + esc(g.stage) + '</span>';
  const mark = (txt, active, action, key) => '<button type="button" data-' + action + '="' + esc(key) +
    '" aria-pressed="' + active + '">' + esc(txt) + '</button>';
  const choice = (value, txt, chosen) => '<option value="' + esc(value) + '"' +
    (value === chosen ? ' selected' : '') + '>' + esc(txt) + '</option>';
  const sorts = { up: '涨停家数', net: '净流入优先', out: '净流出优先', net_change: '区间净流入', delta: '成交占比增量', high: '连板高度', swap: '换位与挑战' };
  const names = { theme: '题材', industry: '行业', reason: '涨停原因' };
  const initial = () => ({ index: -1, kind: 'theme', sort: 'up', chosen: '', query: '', phase: '', swap: false });
  function framesOf(data) {
    if (data?.schema !== 1 || !Array.isArray(data.frames)) return [];
    const seen = new Map();
    for (const f of data.frames) {
      const sameDay = f?.captured_at?.slice(0, 10) === data.asof;
      const validBackfill = f?.backfill === true &&
        typeof f?.captured_at === 'string' &&
        f.captured_at.slice(0, 10) > data.asof &&
        f.captured_at.slice(11, 16) < '09:15';
      if (f?.asof !== data.asof || (!sameDay && !validBackfill) ||
        !finite(Date.parse(f.captured_at)) || !f.market?.up || !f.market?.down || !f.stocks ||
        !Array.isArray(f.groups) || !f.groups.every(g => g && g.flow && Array.isArray(g.roles) &&
          Array.isArray(g.ladder) && Array.isArray(g.prior) && Array.isArray(g.heights))) continue;
      seen.set(f.captured_at, f);
    }
    return [...seen.values()].sort((a, b) => Date.parse(a.captured_at) - Date.parse(b.captured_at));
  }
  function shortlist(f, s) {
    const query = s.query.trim().toLowerCase();
    const score = g => {
      if (s.sort === 'net' || s.sort === 'out') return finite(g.flow.net) ? g.flow.net * (s.sort === 'out' ? -1 : 1) : -Infinity;
      if (s.sort === 'swap') return g.change?.state === '换位' ? 2 : g.change ? 1 : 0;
      return finite(g[s.sort]) ? g[s.sort] : -Infinity;
    };
    return f.groups.filter(g => g.kind === s.kind && (!s.phase || s.phase === g.stage) &&
      (!s.swap || g.change) && (!query || g.name.toLowerCase().includes(query) || g.roles.some(r =>
        (r.code + ' ' + (f.stocks[r.code]?.name || '')).toLowerCase().includes(query))))
      .sort((a,b) => score(b) - score(a) || b.up - a.up || b.high - a.high ||
        (b.flow.net ?? -Infinity) - (a.flow.net ?? -Infinity) || a.name.localeCompare(b.name, 'zh'));
  }
  function timing(f, reviewing, now = Date.now()) {
    const age = (now - Date.parse(f.captured_at)) / 60000;
    const cnIso = new Date(now + 28800000).toISOString();
    const date = cnIso.slice(0, 10);
    if (reviewing) return '历史回看';
    if (age < -1) return '检查本机时钟';
    if (date !== f.asof) {
      if (f.backfill === true && f.captured_at?.slice(0, 10) === date && cnIso.slice(11, 16) < '09:30') {
        return '盘后补采';
      }
      return '旧快照';
    }
    if (f.captured_at.slice(11,16) >= '15:00') return '盘后快照';
    return age >= 20 ? '更新滞后' : '盘中快照';
  }
  function overview(f) {
    const m = f.market;
    function metric(t, count, r, tone) {
      return '<div><small>' + t + '</small><strong class="' + tone + '">' + num(count) + '<i> 家</i></strong>' +
        '<b>净额 ' + net(r.net) + '</b><small>流入 ' + money(r.inflow, false) + '<br>流出 ' + money(r.outflow, false) +
        ' · ' + num(r.covered) + '/' + num(r.members) + '</small></div>';
    }
    return '<div class="lr-over"><div><small>沪深 A 股 · ' + (m.priced ? num(m.priced)+' 家有成交额' : '资金源缺失') + '</small><strong>' + net(m.net) +
      '</strong><b>全市场净额</b><small>流入 ' + money(m.inflow,false) + '<br>流出 ' + money(m.outflow,false) + '</small></div>' +
      metric('涨停池', m.up.count, m.up, 'lr-red') + metric('跌停池', m.down.count, m.down, 'lr-green') +
      '<div><small>市场情绪 · 观察</small><strong>' + esc(m.mood || '待观察') + '</strong><b>最高 ' + num(m.height) +
      ' 板</b><small>炸板 ' + num(m.broken) + ' 家　炸板率 ' +
      percent(m.up.count + m.broken ? m.broken * 100 / (m.up.count + m.broken) : null) + '</small></div></div>';
  }
  function rotationMatrix(f, s, allRows, activeGroup, statusLabel) {
    const pool = (allRows || []).filter(g => g && g.kind === s.kind);
    if (!pool.length) return '';
    const dateSet = new Set();
    pool.forEach(g => (g.prior || []).forEach(([d]) => { if (d) dateSet.add(d); }));
    if (f.asof) dateSet.add(f.asof);
    const dates = [...dateSet].sort().slice(-6);
    if (dates.length < 2) return '';
    const todayDate = dates[dates.length - 1];
    const prevDate = dates[dates.length - 2];
    const scored = pool.map(g => {
      const byDay = new Map((g.prior || []).map(([d, n]) => [d, finite(n) ? n : 0]));
      byDay.set(f.asof, finite(g.up) ? g.up : 0);
      const vals = dates.map(d => byDay.has(d) ? byDay.get(d) : null);
      const cur = byDay.get(todayDate) || 0;
      const prev = byDay.get(prevDate) || 0;
      const sum = vals.reduce((a, b) => a + (finite(b) ? b : 0), 0);
      const diff = cur - prev;
      let trend = '· 分化', toneCls = 'flat';
      if (cur >= 3 && prev === 0) { trend = '⚡ 新启动'; toneCls = 'rise'; }
      else if (diff >= 2 && cur >= 2) { trend = '↗ 加速崛起'; toneCls = 'rise'; }
      else if ((prev >= 3 && cur <= prev * 0.5) || (prev >= 3 && cur === 0)) { trend = '↘ 明显退潮'; toneCls = 'fade'; }
      else if (cur >= 2 && prev >= 2) { trend = '→ 主线持续'; toneCls = 'hold'; }
      const weight = Math.max(cur * 2 + prev, sum);
      return { g, vals, cur, prev, diff, sum, trend, toneCls, weight };
    }).filter(x => x.sum > 0).sort((a, b) => b.weight - a.weight || b.cur - a.cur || b.diff - a.diff).slice(0, 10);
    if (!scored.length) return '';
    const rising = scored.filter(x => x.toneCls === 'rise').slice(0, 3).map(x => esc(x.g.name) + '（+' + x.diff + '）');
    const fading = scored.filter(x => x.toneCls === 'fade').slice(0, 3).map(x => esc(x.g.name) + '（' + x.diff + '）');
    const summaryLine = (rising.length || fading.length)
      ? '<p class="lr-mx-sum">' +
        (rising.length ? '<b class="lr-red">今日崛起：</b>' + rising.join('、') : '') +
        (rising.length && fading.length ? '　｜　' : '') +
        (fading.length ? '<b class="lr-green">明显退潮：</b>' + fading.join('、') : '') + '</p>'
      : '';
    const heat = v => !finite(v) || v <= 0 ? 0 : v === 1 ? 1 : v <= 3 ? 2 : v <= 5 ? 3 : 4;
    const headDates = dates.map((d, idx) => '<th class="r">' + esc(d.slice(5)) + (idx === dates.length - 1 ? '<br><small>今日</small>' : '') + '</th>').join('');
    const body = scored.map(x => {
      const cells = x.vals.map(v => '<td class="r lr-heat" data-heat="' + heat(v) + '">' + (finite(v) ? v : '—') + '</td>').join('');
      const dStr = x.diff > 0 ? '+' + x.diff : x.diff < 0 ? '−' + Math.abs(x.diff) : '0';
      const lead = (x.g.heights && x.g.heights[0] ? person(f, x.g.heights[0]) : (x.g.capacity ? person(f, x.g.capacity) : '—'));
      return '<tr class="' + (activeGroup === x.g ? 'is-active' : '') + '">' +
        '<td><button type="button" class="lr-mx-btn" data-pick="' + esc(x.g.name) + '"><b>' + esc(x.g.name) + '</b></button></td>' +
        '<td><span class="lr-trend is-' + x.toneCls + '">' + x.trend + '</span></td>' +
        cells +
        '<td class="r ' + cls(x.diff) + '"><b>' + dStr + '</b></td>' +
        '<td>' + lead + (x.g.high ? ' <small>' + num(x.g.high) + '板</small>' : '') + '</td></tr>';
    }).join('');
    const staleTag = /旧快照|滞后/.test(String(statusLabel || ''))
      ? ' <span class="lr-trend is-warn">历史快照 · 截至 ' + esc(f.asof) + '</span>'
      : '';
    return '<section class="lr-mx-box" aria-label="近5日题材轮动对比矩阵">' +
      '<div class="lr-mx-head"><h3>近 ' + dates.length + ' 日' + names[s.kind] + '轮动热力矩阵' + staleTag + '</h3><small>按多日活跃度精选前 10，一眼对比“谁在崛起、谁在退潮”；点击行查看下方梯队</small></div>' +
      summaryLine +
      '<p class="lr-swipe-hint">← 窄屏可左右滑动查看完整日期列 →</p>' +
      '<div class="lr-mx-scroll"><table class="lr-mx-tbl"><thead><tr><th>' + names[s.kind] + '</th><th>轮动趋势</th>' + headDates + '<th class="r">较昨日</th><th>高度/容量龙</th></tr></thead><tbody>' + body + '</tbody></table></div></section>';
  }
  function rotation(f, s, rows, g) {
    const field = r => s.sort === 'net_change' ? r.net_change : r.flow.net;
    const mx = Math.max(1,...rows.map(r => Math.abs(field(r) || 0)));
    return '<div class="lr-cols"><span>板块 / 梯队阶段</span><span>' + (s.sort === 'net_change' ? '区间净额' : '资金净额') + '</span><span>成交占比<br>变化 · 百分点</span><span>涨 / 跌停<br>最高板</span></div>' +
      '<div class="lr-list" role="group" aria-label="板块排行">' + (rows.map((r,i) =>
        '<button type="button" class="lr-cols" data-row="' + i + '" aria-pressed="' + (g === r) + '">' +
        '<span><b>' + esc(r.name) + '</b>' + stage(r) + (r.change ? ' <em>' + esc(r.change.state) + '</em>' : '') + '</span>' +
        '<span>' + net(field(r)) + '<i class="lr-meter"><i class="' + cls(field(r)) + '" style="width:' +
        Math.round(Math.abs(field(r) || 0) * 100 / mx) + '%"></i></i></span><span>' + percent(r.share) + '<small class="' +
        cls(r.delta) + '">' + signed(r.delta, 3) + '</small></span><span><b class="lr-red">' + num(r.up) +
        '</b> / <b class="lr-green">' + num(r.down) + '</b><small>' + (r.high ? num(r.high) + ' 板' : '—') + '</small></span></button>'
      ).join('') || '<p class="lr-empty">当前筛选没有板块。<button data-reset>清除筛选</button></p>') + '</div>' +
      '<div class="lr-foot">' + rows.length + ' 个' + names[s.kind] + ' · ' +
      (s.kind === 'reason' ? '按在封股票涨停原因分组，无整板资金。' : '点选板块查看梯队。同一只股票可属于多个题材。') + '</div>';
  }
  function movers(rows, kind) {
    if (kind==='reason') return '';
    const groups=rows.filter(g=>g.kind===kind);
    function lane(label, value, positive) {
      const top=groups.filter(g=>finite(value(g)) && (positive?value(g)>0:value(g)<0))
        .sort((a,b)=>(value(b)-value(a))*(positive?1:-1))[0];
      if (!top) return '';
      const text=value(top);
      return '<button data-mover="'+esc(top.name)+'"><small>'+label+'</small><strong>'+esc(top.name)+'</strong> '+net(text)+'</button>';
    }
    const items=lane('累计净流入',r=>r.flow.net,true)+lane('累计净流出',r=>r.flow.net,false)+
      lane('区间流入',r=>r.net_change,true)+lane('区间流出',r=>r.net_change,false);
    return items ? '<div class="lr-movers">'+items+'</div>' : '';
  }
  function person(f,c) {
    const a = f.stocks[c];
    if (!a || !/^\d{6}$/.test(c)) return '待辨';
    return '<a href="stock.html?code=' + c + '">' + esc(a.name) + '</a>';
  }
  function rotationEvent(m) {
    return '<span class="lr-alert"><b>' + esc(m.state) + '</b> ' + esc(m.old_name) + ' → ' + esc(m.new_name) +
      ' · ' + time(m.since) + (m.since !== m.at ? ' 至 ' + time(m.at) : '') +
      '　原龙炸板，新股成交 ' + money(m.new_amount,false) + ' 超过原龙 ' + money(m.old_amount,false) + '</span>';
  }
  function detail(f,g,past) {
    if (!g) return '<p class="lr-empty">选择左侧或上方的板块查看详情。</p>';
    const flow = g.flow, noFlow = g.kind === 'reason';
    const max = Math.max(g.up,1,...g.prior.map(d => d[1]));
    const track = [...g.prior,[f.asof,g.up]].map(([d,n]) =>
      '<span><b>' + num(n) + '</b><i style="height:' + Math.max(1,Math.round(n * 30 / max)) + 'px"></i><small>' + esc(d.slice(5)) + '</small></span>').join('');
    const metrics = noFlow ? '<p class="lr-foot">仅覆盖当前在封且带该标签的股票，不能推算整个板块净额。</p>' :
      '<div class="lr-facts"><span>流入<b>' + money(flow.inflow,false) + '</b></span><span>流出<b>' +
      money(flow.outflow,false) + '</b></span><span>净额<b>' + net(flow.net) + '</b></span><span>净额覆盖<b>' +
      num(flow.covered) + ' / ' + num(flow.members) + '</b></span></div>';
    const events = past.flatMap(x => x.groups.filter(r => r.kind === g.kind && r.name === g.name && r.change).map(r => r.change));
    const list = g.roles.map(r => {
      const a = f.stocks[r.code] || {};
      const later = finite(r.later) ? '后续 ' + num(r.later) + ' 家首封' : '首封时间缺失';
      return '<div class="lr-stock"><div><b>' + person(f,r.code) + '</b><small>' + esc(r.code) + ' · ' +
        num(a.streak) + ' 板</small></div><div><b>' + r.roles.map(esc).join(' / ') +
        '</b><small>' + later + '</small></div><div>' + money(a.amount,false) + '<small>额排名 ' + num(r.rank) +
        '</small></div><div>' + net(a.net) + '<small>炸板 ' + num(a.break_times) + ' 次</small></div><div>' +
        esc(a.first_seal || '—') + '<small>' + esc(a.last_seal || '—') + '</small></div></div>';
    }).join('');
    return '<div class="lr-title"><h3>' + esc(g.name) + '</h3>' + stage(g) + '<span>' + num(g.up) + ' 涨停' +
      (g.up_delta == null ? '' : ' （' + signed(g.up_delta) + '）') + ' · ' + num(g.broken) + ' 炸板 · ' +
      num(g.down) + ' 跌停</span></div><p class="lr-why">' + esc(g.reason) + '</p>' +
      (g.tension ? '<div class="lr-alert"><b>资金与梯队不一致</b>　' + esc(g.tension) + '。阶段只描述封板结构。</div>' : '') + metrics +
      '<p class="lr-flowline">涨停池成交占比 ' + percent(g.sealed_share) +
      (noFlow ? '' : '　较上次净额变化 ' + net(g.net_change)) + '</p>' +
      '<div class="lr-pair"><div><small>涨停家数 · 近几个可用收盘与本次</small><div class="lr-track">' + track +
      '</div></div><div><small>当前连板梯队</small><div class="lr-ladder">' +
      (g.ladder.slice().reverse().map(([n,k]) => '<span>' + (n===1?'首':num(n)) + '板 <b>' + num(k) + '</b></span>').join('') || '暂无封板') +
      '</div></div></div><div class="lr-heads"><span>高度龙　<b>' + (g.heights.map(c => person(f,c)).join('、') || '待辨') +
      '</b></span><span>容量龙　<b>' + person(f,g.capacity) + '</b></span></div>' +
      (events.length ? '<div class="lr-events">' + events.slice(-3).reverse().map(rotationEvent).join('') + '</div>' :
        '<p class="lr-foot">' + (past.length===1?'仅有一次快照，换位待核。':'截至本次，尚无满足条件的换位记录。') + '</p>') +
      '<div class="lr-stock lr-th"><span>在封个股</span><span>组内角色</span><span>成交额</span><span>资金净额</span><span>首封 / 末封</span></div>' +
      '<div class="lr-roster">' + (list || '<p class="lr-empty">当前无在封个股。</p>') + '</div>';
  }


  function methodology(f) {
    return '<details class="lr-method"><summary>数据口径与判定规则</summary><div>' +
      '<p>东财涨跌停与炸板池 · 同花顺涨停原因覆盖 ' + num(f.market.tagged) + '/' + num(f.market.up.count) +
      ' · 题材成分 ' + esc(f.snapshot || '缺失') + ' · 行业按申万一级。近五个可见收盘以本次成分重算，早于成分快照的题材历史不填。原因标签允许重叠。</p>' +
      '<p>资金来自' + esc(f.source || '缺失') + '，按有值股票汇总供应商流入、流出和净额。覆盖不足时只是已覆盖部分。成交占比是板块成交额占有成交的沪深 A 股成交额的比例，变化比较当日相邻、同源同覆盖快照。区间净额比较板块内相同覆盖股票的两次累计净额。涨停池成交占比只比较该组在封个股与全部在封个股的成交额。横线表示不可比。不能把成交占比或封单当成净流入。</p>' +
      '<p>阶段仅描述封板结构，资金净额独立展示。三家以上在封而净流出，或分歧退潮时净流入，均提示交叉核对。封板家数从不足两家增至两家为初期，至少三股且有连板为发酵，上个可用收盘至少三家且当前五家以上、达到三板时标主升。封板减少或炸板集中优先标分歧，从至少三家减半，或尾盘较上个强势收盘减半且低于三板，才标退潮。收缩后回升标修复。全市场情绪单独按涨跌停、炸板和封板变化判断。</p>' +
      '<p>角色只在所选板块的在封股内比较。最高连板至少二板才有高度龙，并列单列。容量龙须成交额独居第一、炸板至多一次且首封后至少再有两股首封。中军需至少三股在封，成交前二且占在封成交至少四分之一。已有三板梯队，晚于连板股封住的首板可列补涨，其他较晚封板列跟风。时间先后不能证明带动关系。</p>' +
      '<p>原容量龙炸板、新容量龙在封且累计成交超过原龙，先提示挑战。至少相隔一分钟的两次连续同源观察均满足后标换位。时点为实际采集时间，可能有延迟或漏采。仅供研究，未验证交易胜率。</p></div></details>';
  }

  function mount(root, api) {
    let frames = [], s = initial(), busy = false, loadedAt = 0, problem = '';
    const active = () => frames[s.index < 0 ? frames.length-1 : s.index];
    function display() {
      const f = active();
      if (!f) return;
      const seen = frames.slice(0, frames.indexOf(f)+1);
      const rows = shortlist(f,s), g = rows.find(x => x.name === s.chosen) || rows[0];

      const badge = G.CPEvidenceBadge?.html?.('candidate', {label:'研究观察',detail:'板块与角色按当时快照描述，未做交易胜率校准。'}) || '';
      const old = root.querySelector('.lr-list')?.scrollTop ?? 0;
      const detailScroll = root.querySelector('.lr-roster')?.scrollTop ?? 0;
      const sameBoard = root.querySelector('.lr-title h3')?.textContent === g?.name;
      const wasOpen = root.querySelector('details')?.open;
      const status = timing(f,s.index >= 0);
      const warn = [...(f.warnings || []),problem].filter(Boolean);
      const picks = (obj,n) => Object.keys(obj).map(v => choice(v,obj[v],s[n])).join('');
      const stages = ['初期','发酵','主升','分歧','修复','退潮','待观察'];
      const changed = seen.flatMap(x => x.groups.filter(r => r.change && r.kind === s.kind).map(r => ({...r.change,name:r.name})));
      root.innerHTML = '<div class="lr-top"><div><h2>题材轮动与龙头</h2>' + badge + '</div>' +
        '<div><span class="lr-status" data-late="' + /滞后|旧|检查/.test(status) + '">' + status + ' · ' + esc(f.asof) +
        ' ' + (f.backfill ? '次日 ' : '') + time(f.captured_at) + ' 北京时间</span>' +
        '<select data-filter="index" aria-label="查看盘中快照">' + choice(-1,'最新快照',s.index) +
        frames.map((x,i) => choice(i,(x.backfill ? '次日 ' : '') + time(x.captured_at) + ' 回看',s.index)).join('') +
        '</select><button data-refresh type="button">刷新</button></div></div>' +
        (warn.length ? '<p class="lr-warning" role="status">' + warn.map(esc).join(' · ') + '</p>' : '') +
        '<p class="lr-warning">角色基于在封池 V1 口径 · 仅供盘面结构观察</p>' +
        overview(f) +
        '<div class="lr-controls"><div class="lr-tabs">' +
        Object.entries(names).map(([k,l])=>mark(l,k===s.kind,'kind',k)).join('') + '</div>' +
        '<input aria-label="搜索板块或在封个股" type="search" placeholder="板块、股票或代码" value="' + esc(s.query) + '">' +
        '<select data-filter="sort" aria-label="板块排序">' + picks(sorts,'sort') +
        '</select><select data-filter="phase" aria-label="所处阶段">' + choice('','全部阶段',s.phase) +
        stages.map(v=>choice(v,v,s.phase)).join('') + '</select>' +
        mark('挑战 / 换位 ' + f.groups.filter(x=>x.kind===s.kind && x.change).length,s.swap,'switch','') + '</div>' +
        movers(f.groups,s.kind) +
        rotationMatrix(f,s,f.groups,g,status) +
        (changed.length ? '<div class="lr-history">盘中记录 ' + changed.slice(-4).reverse().map(c =>
          '<button data-jump="' + esc(c.name) + '" data-at="' + esc(c.at) + '">' + time(c.at) + '　' + esc(c.name) +
          ' · ' + esc(c.state) + '　' + esc(c.old_name) + ' → ' + esc(c.new_name) + '</button>').join('') + '</div>' : '') +
        '<div class="lr-layout"><div class="lr-left">' + rotation(f,s,rows,g) +
        '</div><div class="lr-right" aria-live="polite">' + detail(f,g,seen) + '</div></div>' +
        '<div class="lr-foot">采集 ' + time(f.captured_at) + '　上次 ' + time(f.previous) + '　' + esc(f.source) +
        ' · 仅显示已发布快照，延迟或缺口不补写。' + '</div>' + methodology(f);
      root.querySelector('.lr-list').scrollTop = old;
      root.querySelector('details').open = !!wasOpen;
      if (g && sameBoard) root.querySelector('.lr-roster').scrollTop = detailScroll;
    }
    function resetList() {
      const list = root.querySelector('.lr-list');
      if (list) list.scrollTop=0;
      s.chosen='';
    }
    async function refresh() {
      if (busy) return;
      busy=true;
      if (!frames.length) root.innerHTML='<p role="status">正在读取已发布的题材与龙头快照…</p>';
      try {
        const res = await api.fetchResult('market/leaders_latest.json');
        const incoming = framesOf(res?.data);
        if (!incoming.length) throw new Error('empty');
        if (frames.length && Date.parse(incoming.at(-1).captured_at) < Date.parse(frames.at(-1).captured_at)) throw new Error('old');
        const pinned = s.index >= 0 && active()?.captured_at;
        if (pinned && !incoming.some(x=>x.captured_at===pinned)) {
          problem='已有新交易日快照，退出回看后刷新。';
        } else {
          if (frames.length && frames[0].asof !== incoming[0].asof) s=initial();
          frames=incoming;
          s.index=pinned ? frames.findIndex(x=>x.captured_at===pinned) : -1;
          if (!frames.at(-1).snapshot && s.kind==='theme') s.kind='reason';
          problem='';
        }
      } catch (_) {
        problem='快照更新失败，保留上次可用记录。';
        if (!frames.length) {
          let day;
          try { day=await api.market(); } catch (_) { /* The dated archive is optional. */ }
          const p=day?.limit_pools;
          root.innerHTML='<h2>题材轮动与龙头</h2><p class="lr-warning" role="status">盘中快照尚未发布或暂时不可用。阶段、龙头和换位均待核。</p>' +
            (p ? '<p>最近日档 ' + esc(day.asof) + '　涨停 ' + num(p.zt) + '　跌停 ' + num(p.dt) + '　炸板 ' + num(p.zb) + '</p>' : '') +
            '<p class="lr-controls"><a href="#s-board">查看资金</a><a href="#s-ladder">查看涨停梯队</a><button data-refresh>重新读取</button></p>';
        }
      } finally { busy=false; loadedAt=Date.now(); }
      if (frames.length) display();
    }
    root.addEventListener('click', e=>{
      const btn=e.target.closest('button');
      if (!btn) return;
      const d=btn.dataset;
      if ('refresh' in d) { refresh(); return; }
      if ('kind' in d) {
        s.kind=d.kind; s.swap=false; s.phase='';s.query=''; resetList();
        if (d.kind==='reason' && ['net','out','net_change','delta'].includes(s.sort)) s.sort='up';
      } else if ('mover' in d) {
        s={...initial(),index:s.index,kind:s.kind,chosen:d.mover,query:d.mover};
      } else if ('pick' in d) {
        s.chosen=d.pick;
      } else if ('row' in d) {
        s.chosen=shortlist(active(),s)[Number(d.row)]?.name || '';
      } else if ('jump' in d) {
        s={...initial(),kind:s.kind,chosen:d.jump,index:frames.findIndex(x=>x.captured_at===d.at)};
      } else if ('switch' in d) {
        s.swap=!s.swap;resetList();
      } else if ('reset' in d) {
        s={...initial(),kind:s.kind,index:s.index};
      } else return;
      display();
      if (('row' in d || 'mover' in d || 'pick' in d) && root.clientWidth < 960) root.querySelector('.lr-right').scrollIntoView({block:'nearest'});
      if ('row' in d) root.querySelector('[data-row="'+d.row+'"]')?.focus({preventScroll:true});
    });
    root.addEventListener('change', e=>{
      const field=e.target.dataset.filter;
      if (!['index','phase','sort'].includes(field)) return;
      s[field]=field==='index' ? Number(e.target.value) : e.target.value;
      if (field!=='index') resetList();
      display();
      root.querySelector('[data-filter="'+field+'"]').focus({preventScroll:true});
    });
    function search(e){
      if (e.target.type!=='search' || e.isComposing) return;
      s.query=e.target.value;resetList();display();
      root.querySelector('input').focus({preventScroll:true});
    }
    root.addEventListener('input',search);
    root.addEventListener('compositionend',search);
    const visible = () => !document.hidden && root.getClientRects().length>0;
    function check() {
      if (visible() && Date.now()-loadedAt>=60000 && !root.querySelector('input:focus')) refresh();
    }
    G.addEventListener('resize',check);
    G.addEventListener('hashchange',check);
    document.addEventListener('visibilitychange',check);
    setInterval(check,60000);
    check();
    return refresh;
  }
  if (typeof module!=='undefined') module.exports={framesOf,shortlist,initial,timing,money,detail,rotation,rotationMatrix,overview};
  if (typeof document!=='undefined') document.addEventListener('DOMContentLoaded',()=>{
    const host=document.getElementById('leader-radar');
    if (host && G.LPPL) mount(host,G.LPPL);
  });
})(typeof window !== 'undefined' ? window : globalThis);
