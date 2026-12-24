// 候选股盘中判断：只取前一晚冻结名单里的十几只，按随名单冻结的买卖条件逐分钟判断。
// 条件没有回测；这里只记录哪一条在几点触发，不改名单、不改条件。
// 分时来自腾讯分钟线（每分钟一个收盘价和累计量额），看不到一分钟以内的开板。

export const INTRADAY_CRON = '* 1-7 * * 1-5'; // 北京时间 09:00–15:59，周一到周五
export const PLAN_VERSION = 'plan_v1';
export const MAX_SIGNAL_AGE_DAYS = 12;
const LISTS = { L5: '连板候选', S5: '首板候选', EV: '事件预测' };
const EPS = 0.0011;
const GAP = -0.03, STRONG = 0.05, SEAL_MINUTES = 3, VOL_MULT = 2;

export function beijingNow(now = Date.now()) {
  const d = new Date(now + 8 * 3600_000);
  return { date: d.toISOString().slice(0, 10), hhmm: d.toISOString().slice(11, 16).replace(':', ''), weekday: d.getUTCDay() };
}

/** 腾讯分钟线 → { date, prev, open, limitUp, name, bars:[{t, price, vol, vwap}] }；字段不全返回 null。 */
export function parseMinute(payload, symbol) {
  const node = payload?.data?.[symbol];
  const qt = node?.qt?.[symbol];
  const rows = node?.data?.data;
  const date = String(node?.data?.date || '');
  if (!Array.isArray(qt) || !Array.isArray(rows) || !/^\d{8}$/.test(date)) return null;
  const prev = Number(qt[4]), open = Number(qt[5]), limitUp = Number(qt[47]);
  if (!(prev > 0) || !(limitUp > 0)) return null;
  const bars = [];
  let lastVol = 0;
  for (const row of rows) {
    const [t, p, v, a] = String(row).split(' ');
    const price = Number(p), cumVol = Number(v), cumAmt = Number(a);
    if (!/^\d{4}$/.test(t) || !(price > 0) || !Number.isFinite(cumVol) || !Number.isFinite(cumAmt)) continue;
    if (t > '1500') break;
    // 累计量的单位是手；均价 = 累计额 / (累计量 × 100)。还没有成交时均价缺。
    bars.push({ t, price, vol: Math.max(0, cumVol - lastVol), vwap: cumVol > 0 ? cumAmt / (cumVol * 100) : null });
    lastVol = cumVol;
  }
  return {
    date: `${date.slice(0, 4)}-${date.slice(4, 6)}-${date.slice(6)}`, name: String(qt[1] || ''),
    prev, open: open > 0 ? open : null, limitUp, bars,
  };
}

// 涨跌幅取到万分之一的百分之一，避免 8.73 / 9 - 1 这类浮点误差让恰好等于阈值的情况漏判。
const pct = (price, prev) => Math.round((price / prev - 1) * 1e6) / 1e6;
const clock = (t) => `${t.slice(0, 2)}:${t.slice(2)}`;
const event = (id, kind, bar, note) => ({ id, kind, time: clock(bar.t), price: bar.price, ...(note ? { note } : {}) });

/** 买入日：返回按时间排序的触发记录。每个条件最多触发一次（第一次）。 */
export function evaluateBuy(m) {
  const { bars, prev, open, limitUp } = m;
  const at = (bar) => bar.price >= limitUp - EPS;
  const out = [];
  const once = (e) => { if (!out.some((x) => x.id === e.id)) out.push(e); };
  if (!bars.length || open === null) return out;
  const gap = pct(open, prev);
  if (open >= limitUp - EPS) once(event('skip_oneword', 'skip', bars[0]));
  let run = 0, volSum = 0, above = true;
  bars.forEach((bar, i) => {
    if (bar.t >= '0931' && bar.vwap !== null && bar.price < bar.vwap - 1e-9) above = false;
    if (bar.t === '0945' && gap <= GAP && bar.vwap !== null && bar.price < bar.vwap) once(event('skip_gap_down', 'skip', bar));
    if (bar.t >= '0931' && bar.t <= '1000' && bar.price < prev && i > 1 && bar.vol >= VOL_MULT * (volSum / i)) {
      once(event('skip_break_prev', 'skip', bar));
    }
    run = at(bar) ? run + 1 : 0;
    if (run === SEAL_MINUTES && bar.t >= '0931') once({ ...event('buy_sealed', 'buy', bar), price: limitUp });
    if (bar.t === '1450' && at(bar)) once({ ...event('buy_late', 'buy', bar), price: limitUp });
    if (bar.t >= '0931' && above && pct(bar.price, prev) >= STRONG && !at(bar)) once(event('watch_strong', 'watch', bar));
    volSum += bar.vol;
  });
  return out;
}

/** 卖出日（买入日的下一个交易日）：假设前一日已买入。 */
export function evaluateSell(m) {
  const { bars, prev, open, limitUp } = m;
  const at = (bar) => bar.price >= limitUp - EPS;
  const out = [];
  const once = (e) => { if (!out.some((x) => x.id === e.id)) out.push(e); };
  if (!bars.length || open === null) return out;
  const gap = pct(open, prev);
  let sealed = false, openRun = 0, peaked = false;
  for (const bar of bars) {
    if (at(bar)) {
      if (!sealed && bar.t <= '0940') once(event('hold_sealed', 'hold', bar));
      sealed = true; openRun = 0;
    } else if (sealed) {
      openRun += 1;
      if (openRun > SEAL_MINUTES) once(event('sell_open_board', 'sell', bar));
    }
    if (bar.t === '0935' && gap <= GAP && bar.vwap !== null && bar.price < bar.vwap) once(event('sell_gap_down', 'sell', bar));
    if (pct(bar.price, prev) >= STRONG) peaked = true;
    if (peaked && !sealed && bar.vwap !== null && bar.price < bar.vwap && bar.t >= '0940') once(event('sell_fade', 'sell', bar));
    if (bar.t === '1450' && !at(bar)) once(event('sell_late', 'sell', bar));
  }
  return out;
}

/** 一只股票当前的结论：买入日看第一条不买或买点，卖出日看第一条卖点。 */
export function decide(role, events) {
  if (role === 'buy') {
    const first = events.find((e) => e.kind === 'skip' || e.kind === 'buy');
    if (first) return { state: first.kind, by: first.id, time: first.time, price: first.kind === 'buy' ? first.price : null };
    return { state: events.some((e) => e.kind === 'watch') ? 'watch' : 'wait', by: null, time: null, price: null };
  }
  const sell = events.find((e) => e.kind === 'sell');
  if (sell) return { state: 'sell', by: sell.id, time: sell.time, price: sell.price };
  return { state: events.some((e) => e.kind === 'hold') ? 'hold' : 'wait', by: null, time: null, price: null };
}

const symbolOf = (code) => `${code.startsWith('6') ? 'sh' : 'sz'}${code}`;

/** 从已发布的每日复盘和事件预测里取今天要看的名单：最近一个信号日是买入日，再前一个是卖出日。 */
export function watchlist(review, forecast, today) {
  const out = [];
  const add = (role, list, signal, p) => {
    if (!/^[036]\d{5}$/.test(String(p?.code || '')) || out.some((x) => x.code === p.code && x.role === role)) return;
    out.push({ code: p.code, name: String(p.name || ''), list, role, signal_date: signal });
  };
  const days = (Array.isArray(review?.history) ? review.history : [])
    .filter((h) => typeof h?.date === 'string' && h.date < today && Array.isArray(h.picks))
    .sort((a, b) => b.date.localeCompare(a.date));
  const fresh = (d) => (Date.parse(today) - Date.parse(d)) / 86_400_000 <= MAX_SIGNAL_AGE_DAYS;
  [['buy', days[0]], ['sell', days[1]]].forEach(([role, day]) => {
    if (!day || !fresh(day.date)) return;
    day.picks.filter((p) => p.rule === 'L5' || p.rule === 'S5').forEach((p) => add(role, p.rule, day.date, p));
  });
  const ev = forecast?.current?.close;
  if (ev && ev.date === today && Array.isArray(ev.picks) && typeof ev.score_date === 'string') {
    ev.picks.forEach((p) => add('buy', 'EV', ev.score_date, p));
  }
  return out;
}

/**
 * 合并一次判断结果到当天的状态。已记录的触发不改（时间、价格、第一次看到的时刻都保留），只追加新的。
 * fetched 是 { code: parseMinute 的结果或 null }。
 */
export function merge(previous, list, fetched, now = Date.now()) {
  const { date, hhmm } = beijingNow(now);
  const state = previous && previous.date === date ? previous : { schema: 'intraday_v1', plan: PLAN_VERSION, date, stocks: {} };
  const seen = new Date(now).toISOString();
  for (const item of list) {
    const key = `${item.role}:${item.code}`;
    const old = state.stocks[key] || { ...item, list_label: LISTS[item.list] || item.list, events: [], first_seen: seen };
    const m = fetched[item.code];
    if (!m || m.date !== date) {
      state.stocks[key] = { ...old, problem: m ? `行情日期是 ${m.date}，不是今天` : '分时没有取到' };
      continue;
    }
    const events = item.role === 'buy' ? evaluateBuy(m) : evaluateSell(m);
    const kept = [...old.events];
    for (const e of events) if (!kept.some((x) => x.id === e.id)) kept.push({ ...e, seen_at: seen });
    const last = m.bars[m.bars.length - 1] || null;
    state.stocks[key] = {
      ...old, name: old.name || m.name, problem: null, events: kept, decision: decide(item.role, kept),
      prev_close: m.prev, open: m.open, limit_up: m.limitUp, bars: m.bars.length,
      last: last ? { time: clock(last.t), price: last.price, vwap: last.vwap === null ? null : Math.round(last.vwap * 1000) / 1000,
        pct: Math.round((last.price / m.prev - 1) * 10000) / 100, sealed: last.price >= m.limitUp - EPS } : null,
    };
  }
  state.updated_at = seen;
  state.updated_hhmm = hhmm;
  state.source = '腾讯分钟线（每分钟收盘价）；名单来自前一晚冻结的每日复盘和事件预测';
  state.note = '买卖条件没有回测，只记录触发；不是买入或卖出建议。';
  return state;
}
