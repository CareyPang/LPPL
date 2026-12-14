(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.StockSearch = factory();
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  function rowRecord(row, fields) {
    if (Array.isArray(row)) {
      return {
        code: String(row[fields.code] || ''),
        name: String(row[fields.name] || ''),
        py: String(row[fields.py] || ''),
        kind: String(row[fields.kind] || ''),
      };
    }
    if (!row || typeof row !== 'object') return null;
    return {
      code: String(row.code || ''),
      name: String(row.name || ''),
      py: String(row.py || ''),
      kind: String(row.kind || ''),
    };
  }

  function codeForms(row) {
    var forms = [row.code.toLowerCase()];
    if (row.kind === 'us' && /^US_/i.test(row.code)) {
      forms.push(row.code.slice(3).toLowerCase());
    }
    if (row.kind === 'index' && /^[a-z]{2}\d{6}$/i.test(row.code)) {
      forms.push(row.code.slice(2).toLowerCase());
    }
    return forms;
  }

  /* 输入规范化：全角转半角，去掉代码里的空格，识别 sh600519 / 600519.SH / SH.600519 / 920002.BJ。
     返回 { q, code, full }：q 用于匹配；code 是 6 位代码（不是代码时为空）；full 是带市场前缀的写法。 */
  function normalize(query) {
    var raw = String(query == null ? '' : query);
    if (raw.normalize) raw = raw.normalize('NFKC');
    raw = raw.trim();
    var compact = raw.replace(/\s+/g, '');
    var m = /^(?:(sh|sz|bj)\.?)?(\d{6})(?:\.(sh|sz|bj|ss))?$/i.exec(compact);
    if (!m) return { q: raw, code: '', full: '' };
    var market = (m[1] || m[3] || '').toLowerCase();
    if (market === 'ss') market = 'sh';
    return { q: m[2], code: m[2], full: market ? market + m[2] : '' };
  }

  function match(rows, query, limit) {
    var norm = normalize(query);
    var q = norm.q.toLowerCase();
    if (!q) return [];
    var maximum = limit == null ? 10 : Math.max(0, Math.floor(Number(limit) || 0));
    if (!maximum) return [];
    var source = Array.isArray(rows) ? rows : rows && Array.isArray(rows.rows) ? rows.rows : [];
    var fields = { code: 0, name: 1, py: 2, kind: 3 };
    if (!Array.isArray(rows) && rows && Array.isArray(rows.fields)) {
      fields = {
        code: rows.fields.indexOf('code'),
        name: rows.fields.indexOf('name'),
        py: rows.fields.indexOf('py'),
        kind: rows.fields.indexOf('kind'),
      };
    }
    var ranked = [];
    source.forEach(function (raw, index) {
      var row = rowRecord(raw, fields);
      if (!row || !row.code) return;
      var codes = codeForms(row);
      if (norm.full && row.kind === 'index' && codes[0] !== norm.full) return;
      var name = row.name.toLowerCase();
      var py = row.py.toLowerCase();
      var rank = norm.full && codes.indexOf(norm.full) >= 0 ? -1
        : codes.some(function (code) { return code === q; }) ? 0
        : codes.some(function (code) { return code.indexOf(q) === 0; }) ? 1
          : name.indexOf(q) === 0 ? 2
            : py.indexOf(q) === 0 ? 3
              : name.indexOf(q) >= 0 ? 4
                : py.indexOf(q) >= 0 ? 5 : null;
      if (rank !== null) ranked.push({ row: row, index: index, rank: rank });
    });
    ranked.sort(function (left, right) {
      return left.rank - right.rank || left.index - right.index;
    });
    var seen = Object.create(null);
    var result = [];
    ranked.forEach(function (item) {
      var key = item.row.kind + ':' + item.row.code.toLowerCase();
      if (seen[key] || result.length >= maximum) return;
      seen[key] = true;
      result.push(item.row);
    });
    return result;
  }

  function selectedMatch(hits, query, hitsQuery, selectedIndex) {
    if (String(query == null ? '' : query) !== String(hitsQuery == null ? '' : hitsQuery) || !Array.isArray(hits)) return null;
    return hits[selectedIndex] || null;
  }

  function codeFallback(rows, query) {
    var q = normalize(query).code;
    if (!q) return null;
    var source = Array.isArray(rows) ? rows : rows && Array.isArray(rows.rows) ? rows.rows : [];
    var hasExactCode = match(rows, q, source.length).some(function (row) { return row.code === q; });
    return hasExactCode ? null : { t: q, s: '个股 · A 股', h: 'stock.html?code=' + q };
  }

  return { normalize: normalize, match: match, selectedMatch: selectedMatch, codeFallback: codeFallback };
});
