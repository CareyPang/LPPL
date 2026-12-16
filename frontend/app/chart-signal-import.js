/* Local, data-only input for the simulator. Each row is a signal at the close
   of day D. The simulator can attempt execution at the next session's open.
   A CSV is neither executable Pine Script nor evidence of a historical fill. */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.ChartSignalImport = factory();
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';
  const maxBytes = 1024 * 1024;
  const maxSignals = 20000;
  const headers = new Map([
    ['日期','date'], ['方向','side'], ['标的','symbol'],
    ['date','date'], ['side','side'], ['symbol','symbol'],
  ]);
  const sides = new Map([
    ['b','buy'], ['buy','buy'], ['买','buy'], ['买入','buy'],
    ['s','sell'], ['sell','sell'], ['卖','sell'], ['卖出','sell'],
  ]);
  const code = /^[a-z0-9][a-z0-9_.-]{0,31}$/i;
  function validDate(day) {
    if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day) || day.startsWith('0000')) return false;
    const utc = new Date(day + 'T00:00:00Z');
    return Number.isFinite(utc.getTime()) && utc.toISOString().slice(0,10) === day;
  }

  // These three scalar fields cannot contain a comma, quote or line break.
  // Accept spreadsheet-style wrapping quotes, reject escaped or multiline data.
  function cells(line, row) {
    const where = '第 ' + row + ' 行';
    if (!line.trim()) throw new Error(where + '为空，请删除空行。');
    if (line.length > 256) throw new Error(where + '过长，请只保留日期、方向和标的。');
    if (/[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/.test(line)) {
      throw new Error(where + '含控制字符，请使用逗号分隔的 UTF-8 CSV。');
    }
    const parts = line.split(',');
    if (parts.length !== 3) throw new Error(where + '必须有三列，用英文逗号分隔日期、方向、标的。');
    return parts.map(part => {
      let value = part.trim();
      if (/^"[^"]*"$/.test(value)) value = value.slice(1,-1).trim();
      if (!value) throw new Error(where + '有空字段，日期、方向、标的都必填。');
      if (/^[=+@-]/.test(value)) throw new Error(where + '含公式或可执行前缀，只允许纯文本。');
      if (value.includes('"')) throw new Error(where + '的引号格式无效。');
      return value;
    });
  }
  function records(text, symbol, dates) {
    if (typeof text !== 'string') throw new Error('请提供 UTF-8 CSV 文本。');
    if (text.length > maxBytes || new TextEncoder().encode(text).length > maxBytes) {
      throw new Error('CSV 文件过大，最多 1 MiB。');
    }
    if (!text.trim()) throw new Error('CSV 为空，请先填写表头和信号。');
    if (text.includes('\ufffd')) throw new Error('无法识别文件编码，请另存为 UTF-8 CSV。');
    if (typeof symbol !== 'string' || !code.test(symbol)) throw new Error('当前图表缺少有效标的代码。');
    if (!Array.isArray(dates) || !dates.length) throw new Error('当前图表没有可核对的交易日。');
    const sessions = new Set();
    let last = '';
    for (const date of dates) {
      if (!validDate(date)) throw new Error('图表交易日格式无效，需要 YYYY-MM-DD。');
      sessions.add(date);
      if (date > last) last = date;
    }
    const lines = text.replace(/^\ufeff/,'').replace(/(?:\r\n|\r|\n)$/,'').split(/\r\n|\r|\n/,maxSignals+2);
    if (lines.length > maxSignals + 1) throw new Error('数据过多，每次最多 20,000 行。');
    return {lines,sessions,last};
  }
  function matched(asset, symbol, where) {
    if (!code.test(asset) || asset.toUpperCase() !== symbol.toUpperCase()) {
      throw new Error(where + '标的与当前图表不匹配，请按站内完整代码填写并保留前缀。');
    }
  }
  function finish(signals,last,warnings=[]) {
    if (signals.some((s,i) => i && signals[i-1].day > s.day)) {
      signals.sort((a,b) => a.day < b.day ? -1 : a.day > b.day ? 1 : 0);
      warnings.push('已按交易日从早到晚排列信号。');
    }
    if (signals.at(-1)?.day === last) warnings.push('最后一个交易日的信号尚无次日开盘价，不能计作成交。');
    return {signals,warnings};
  }
  function parse(text, symbol, dates) {
    const {lines,sessions,last} = records(text,symbol,dates);
    const columns = cells(lines[0],1).map(name => headers.get(name.toLowerCase()));
    if (columns.includes(undefined) || new Set(columns).size !== 3) {
      throw new Error('CSV 表头必须包含且仅包含日期,方向,标的（或 date,side,symbol），不能重复。');
    }
    if (lines.length === 1) throw new Error('CSV 只有表头，请至少提供一条信号。');
    const dateCol = columns.indexOf('date'), sideCol = columns.indexOf('side'), symbolCol = columns.indexOf('symbol');
    const signals = [], seen = new Set();
    for (let i = 1; i < lines.length; i++) {
      const record = cells(lines[i],i+1), where = '第 ' + (i+1) + ' 行';
      const day = record[dateCol], side = sides.get(record[sideCol].toLowerCase()), asset = record[symbolCol];
      if (!validDate(day)) throw new Error(where + '日期无效，请使用 YYYY-MM-DD。');
      if (!sessions.has(day)) throw new Error(where + '不在当前图表的可用交易日内。');
      if (!side) throw new Error(where + '方向无效，请用 B/S、buy/sell 或买入/卖出。');
      // Compare only the supplied identity. Never strip exchange prefixes or
      // guess whether "000001" denotes a Shenzhen stock or the Shanghai index.
      matched(asset,symbol,where);
      if (seen.has(day)) throw new Error(where + '日期重复，同一交易日只允许一条信号。');
      seen.add(day);
      signals.push({day,side});
    }
    return finish(signals,last);
  }

  // Chart exports may include quoted plot titles with commas. No multiline
  // records, executable code, inferred plot columns or fill-time conversions.
  const numeric = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
  const tradeField = /\b(?:trades?|entry|exit|fills?|contracts?|profit|commission|pnl|qty|type|side)\b|p&l|交易编号|交易清单|交易列表|开仓|平仓|入场|出场|进场|离场|成交时间|成交价|盈亏/i;
  function chartCells(line,where) {
    if (line.length > 16384) throw new Error(where + '过长，请使用离线转换工具。');
    if (/[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/.test(line)) {
      throw new Error(where + '含控制字符。');
    }
    const field = /(?: *"((?:[^"]|"")*)" *|([^",]*))(,|$)/y;
    const row = [];
    while (true) {
      const match = field.exec(line);
      if (!match) throw new Error(where + '引号格式无效，不支持跨行。');
      const value = (match[1] == null ? match[2] : match[1].replace(/""/g,'"')).trim();
      if (/^[=+@-]/.test(value) && !numeric.test(value)) throw new Error(where + '含公式或可执行前缀。');
      row.push(value);
      if (!match[3]) return row;
    }
  }
  function parseChart(text,symbol,dates) {
    const {lines,sessions,last} = records(text,symbol,dates);
    if (!/^(?:(?:sh|sz|bj)\d{6}|US_[a-z]+(?:\.[a-z]+)?|KR_(?:KOSPI|KOSDAQ|SKHYNIX)|JP_N225)$/i.test(symbol) ||
        (/^US_/i.test(symbol) && symbol.length > 9)) throw new Error('请明确指定带市场前缀的站内标的代码。');
    const columns = chartCells(lines[0],'第 1 行');
    const keys = columns.map(name => name.toLowerCase());
    if (keys.includes('') || new Set(keys).size !== keys.length) throw new Error('图表列名为空或重复。');
    if (columns.some(name => tradeField.test(name.replace(/_/g,' ')))) {
      throw new Error('不能导入成交清单或 List of trades，请使用自己的日线收盘信号。');
    }
    const time = columns.indexOf('time'), plot = columns.indexOf('LPPL_BS');
    if (time < 0 || plot < 0) throw new Error('图表 CSV 必须有 time 和 LPPL_BS 列，注意大小写。');
    const identities = new Set();
    keys.forEach((key,i) => { if (['symbol','ticker','标的'].includes(key)) identities.add(i); });
    const signals = [], seen = new Set();
    for (let i = 1; i < lines.length; i++) {
      const where = '第 '+(i+1)+' 行';
      const row = chartCells(lines[i],where);
      if (row.length !== columns.length) throw new Error(where + '列数与表头不符。');
      const day = row[time];
      if (!validDate(day)) throw new Error(where + '的 time 必须是日线日期 YYYY-MM-DD。');
      if (seen.has(day)) throw new Error(where + '日期重复，日线每天只允许一行。');
      seen.add(day);
      row.forEach((value,j) => {
        if (j === time || j === plot) return;
        if (identities.has(j)) matched(value,symbol,where);
        else if (value && !numeric.test(value)) throw new Error(where + '含未知的非数值图表字段。');
      });
      const value = /^([+-]?)([01])(?:\.0+)?$/.exec(row[plot]);
      if (!value) throw new Error(where + '的 LPPL_BS 只能为 +1、-1 或 0。');
      if (value[2] === '0') continue;
      if (!sessions.has(day)) throw new Error(where + '的信号不在当前图表的可用交易日内。');
      signals.push({day,side:value[1] === '-' ? 'sell' : 'buy'});
    }
    if (!signals.length) throw new Error('没有非零收盘信号。');
    return finish(signals,last,identities.size ? [] : ['文件没有标的列，已按你确认的当前图表代码导入。']);
  }
  return {parse,parseChart,maxBytes,maxSignals};
});
