'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const importer = require('../app/chart-signal-import.js');
const dates = Object.freeze(['2024-02-28','2024-02-29','2024-03-01','2024-03-04']);
const header = 'date,side,symbol\n';
const parse = text => importer.parse(text,'sh000001',dates);

test('UTF-8 BOM, quoted cells, CRLF, reordered columns and signal-day semantics', () => {
  const result = parse('\ufeff"标的",方向,日期\r\n"SH000001", 买入 ,"2024-02-28"\r\nsh000001,卖出,2024-03-01\r\n');
  assert.deepEqual(result,{signals:[
    {day:'2024-02-28',side:'buy'}, {day:'2024-03-01',side:'sell'},
  ],warnings:[]});
  for (const [side,normalized] of [['买','buy'],['B','buy'],['Buy','buy'],['s','sell'],['SELL','sell'],['卖','sell']]) {
    assert.equal(parse(header+'2024-02-29,'+side+',sh000001').signals[0].side,normalized);
  }
});

test('browser module uses only input data and matches the CommonJS result', () => {
  const window = {};
  const source = fs.readFileSync(require.resolve('../app/chart-signal-import.js'),'utf8');
  vm.runInNewContext(source,{window,TextEncoder});
  const text = 'SIDE,Symbol,DATE\nB,US_BRK.B,2024-02-28';
  const actual = window.ChartSignalImport.parse(text,'us_brk.b',dates);
  assert.deepEqual(JSON.parse(JSON.stringify(actual)),importer.parse(text,'us_brk.b',dates));
  const chart = window.ChartSignalImport.parseChart('time,symbol,LPPL_BS\n2024-02-28,US_BRK.B,1','us_brk.b',dates);
  assert.deepEqual(JSON.parse(JSON.stringify(chart)),importer.parse(text,'us_brk.b',dates));
});

test('sorts signals by date, retaining last signal with a next-open warning', () => {
  const result = parse(header+'2024-03-04,S,sh000001\n2024-02-28,B,sh000001');
  assert.deepEqual(result.signals,[{day:dates[0],side:'buy'},{day:dates[3],side:'sell'}]);
  assert.equal(result.warnings.length,2);
  assert.match(result.warnings[0],/排列/);
  assert.match(result.warnings[1],/尚无次日开盘价/);
});

test('never infers an exchange or maps an index to a stock, even as a later row', () => {
  for (const symbol of ['sz000001','000001','US_NVDA','sh600519']) {
    assert.throws(() => parse(header+'2024-02-28,B,sh000001\n2024-02-29,S,'+symbol),/第 3 行标的/);
  }
  assert.throws(() => importer.parse(header+'2024-02-28,B,sh000001','sz000001',dates),/标的/);
  assert.throws(() => importer.parse(header+'2024-02-28,B,sh000001','',dates),/标的/);
});

test('rejects out-of-sample days, invalid dates, duplicate signals and unsupported directions', () => {
  for (const day of ['2024-02-30','2023-02-29','2024-2-28','2024-02-28T12:00:00Z']) {
    assert.throws(() => parse(header+day+',买入,sh000001'),/日期无效/);
  }
  assert.throws(() => parse(header+'2024-03-02,B,sh000001'),/交易日内/);
  assert.throws(() => importer.parse(header,'sh000001',[]),/交易日/);
  assert.throws(() => importer.parse(header,'sh000001',['2024-02-30']),/交易日格式/);
  for (const side of ['卖出','B']) {
    assert.throws(() => parse(header+'2024-02-29,B,sh000001\n2024-02-29,'+side+',sh000001'),/日期重复/);
  }
  for (const side of ['hold','0','long','constructor','__proto__','BUY AND SELL']) {
    assert.throws(() => parse(header+'2024-02-28,'+side+',sh000001'),/方向无效/);
  }
});

test('empty input, unknown or duplicate headers and malformed rows fail as a whole', () => {
  for (const text of ['',null,'   ','\ufeff\r\n',header,'日期,方向','day,side,symbol','日期,方向,side',
    'date,side,symbol,qty','//@version=6\nstrategy("foo")',header+'2024-02-28,B,',
    header+'2024-02-28,"",sh000001',header+'\n2024-02-28,B,sh000001',
    header+'2024-02-28,"B,sh000001',header+'2024-02-28,B,sh000001,1',
    header+'2024-02-28,"B\n",sh000001',header+'2024-02-28,B,\ufffd']) {
    assert.throws(() => parse(text),Error);
  }
});

test('rejects spreadsheet formulas and invisible control characters without echoing their contents', () => {
  for (const bad of ['=1+1','+cmd','-cmd','@SUM','"  =A1"','\t=1','\x00B','B\u202e']) {
    assert.throws(() => parse(header+'2024-02-28,'+bad+',sh000001'), error =>
      /公式|控制字符/.test(error.message) && !error.message.includes(bad));
  }
  assert.throws(() => parse(header+'2024-02-28,B,"=A1"'),/公式/);
  assert.throws(() => parse(header+'<img>,B,sh000001'),/日期无效/);
});

test('limits file size in UTF-8 bytes, row count and individual line length before importing', () => {
  assert.throws(() => parse('数'.repeat(Math.ceil(importer.maxBytes/3))),/1 MiB/);
  assert.throws(() => parse(header+'2024-02-28,B,sh000001\n'.repeat(importer.maxSignals+1)),/20,000/);
  assert.throws(() => parse(header+'2024-02-28,B,'+'x'.repeat(260)),/过长/);
});

const numericFile = text => importer.parseChart(text,'sh000001',dates);
const chartHeader = 'time,LPPL_BS\n';

test('chart CSV reads only LPPL_BS and preserves the close date, including quoted plot names', () => {
  const data = numericFile('\ufeff"LPPL_BS",time,open,"EMA (20, ""close"")",close,Volume\r\n' +
    '0,2024-02-23,9,,8,100\r\n-1.000,2024-03-04,8,1,7,200\r\n' +
    '"+1",2024-02-28,7,-1,8,120\r\n0.00,2024-02-29,8,1,9,10\r\n');
  assert.deepEqual(data.signals,[{day:'2024-02-28',side:'buy'},{day:'2024-03-04',side:'sell'}]);
  assert.match(data.warnings.join(' '),/没有标的/);
  assert.match(data.warnings.join(' '),/排列/);
  assert.match(data.warnings.join(' '),/尚无次日开盘价/);
});

test('chart CSV checks identities even on zero days and never maps the stock to an index', () => {
  const raw = 'time,LPPL_BS,SYMBOL,ticker\n2024-02-28,1.00,SH000001,sh000001\n';
  assert.deepEqual(numericFile(raw),parse(header+'2024-02-28,B,sh000001'));
  assert.throws(() => numericFile(raw+'2024-02-29,0,sz000001,sh000001'),/标的/);
  assert.throws(() => numericFile(raw+'2024-02-29,-1,sh000001,'),/标的/);
  assert.throws(() => importer.parseChart(chartHeader+'2024-02-28,1','000001',dates),/市场前缀/);
  assert.throws(() => numericFile(chartHeader+'2024-03-02,1'),/交易日/);
});

test('chart CSV rejects trades, guessed fields, malformed lines and duplicate dates', () => {
  for (const input of ['Trade #,Type,Signal,Price\n1,Entry long,Buy,12',
    'time,LPPL_BS,Exit Price\n2024-02-28,1,20','time,成交价,LPPL_BS\n2024-02-28,1,1']) {
    assert.throws(() => numericFile(input),/成交清单/);
  }
  for (const input of ['Time,LPPL_BS','time,lppl_bs','time,LPPL_BS2','time,LPPL_BS,lppl_bs',
    'time,LPPL_BS,','time,LPPL_BS,volume\n2024-02-28,1','time,LPPL_BS\n2024-02-28,"1',
    chartHeader+'2024-02-28,0\n2024-02-28,1',chartHeader+'2024-02-28,0',
    chartHeader+'2024-02-28T00:00:00Z,1',chartHeader+'2024-02-30,1',chartHeader+'1709107200,1']) {
    assert.throws(() => numericFile(input),Error);
  }
});

test('chart CSV applies formula, exact value, size and row limits before returning anything', () => {
  for (const value of ['','1e0','1.00000000000000001','BUY','1.2','-2','NaN','-0.1','B']) {
    assert.throws(() => numericFile(chartHeader+'2024-02-28,'+value),/LPPL_BS/);
  }
  for (const value of ['=1+1','"+cmd"','@foo','-1+2','\u202e1','\t2']) {
    assert.throws(() => numericFile('time,LPPL_BS,close\n2024-02-28,1,'+value),/公式|控制字符/);
  }
  assert.throws(() => numericFile('数'.repeat(Math.ceil(importer.maxBytes/3))),/1 MiB/);
  assert.throws(() => numericFile(chartHeader+'2024-02-28,0\n'.repeat(20001)),/20,000/);
});
