const test = require('node:test');
const assert = require('node:assert/strict');
const Replay = require('../app/replay-summary.js');

function bars(n) {
  const out = []; const d = new Date('2026-01-02T00:00:00Z');
  for (let i = 0; i < n; i++) { out.push({ date: d.toISOString().slice(0, 10), close: 100 + i }); d.setUTCDate(d.getUTCDate() + 1); }
  return out;
}

test('consecutive weeks with a window form one episode; later closes are measured from the first week', () => {
  const b = bars(120);
  const history = { frames: [
    { asof: b[0].date, w: { '6-12m': null, '12-24m': null } },
    { asof: b[5].date, w: { '6-12m': ['2026-06-01', '2026-07-01'] } },
    { asof: b[10].date, w: { '6-12m': ['2026-06-08', '2026-07-08'] } },
    { asof: b[15].date, w: { '6-12m': null } },
    { asof: b[100].date, w: { '12-24m': ['2027-01-01', '2027-03-01'] } },
  ] };
  const s = Replay.summarize(history, b);
  assert.equal(s.frames, 5);
  assert.equal(s.episodes.length, 2);
  assert.deepEqual([s.episodes[0].first, s.episodes[0].weeks, s.episodes[0].window], [b[5].date, 2, ['2026-06-01', '2026-07-01']]);
  assert.equal(s.episodes[0].later.complete, true);
  assert.equal(s.episodes[0].later.maxPct.toFixed(4), (165 / 105 - 1).toFixed(4));
  assert.equal(s.episodes[1].later.complete, false);
  assert.equal(s.episodes[1].later.days, 19);
  assert.match(Replay.headline(s), /共出现过 2 段顶部聚类/);
  const rows = Replay.rows(s);
  assert.match(rows[0].after, /^最高 \+57\.1%，最低 \+1\.0%$/);
  assert.match(rows[1].after, /只过了 19 个交易日/);
});

test('no windows: says none appeared; missing bars are reported, not guessed', () => {
  const none = Replay.summarize({ frames: [{ asof: '2026-01-02', w: {} }, { asof: '2026-01-09', w: {} }] }, []);
  assert.match(Replay.headline(none), /两档都没有出现过顶部聚类/);
  const s = Replay.summarize({ frames: [{ asof: '2026-01-03', w: { '6-12m': ['2026-06-01', '2026-07-01'] } }] }, [{ date: '2026-01-02', close: 1 }]);
  assert.equal(s.episodes[0].later, null);
  assert.equal(Replay.rows(s)[0].after, '行情未覆盖该日');
  assert.equal(Replay.headline(Replay.summarize(null, [])), '');
});

test('published per-scale clusters take precedence over the pooled fit range', () => {
  const s = Replay.summarize({ frames: [
    { asof: '2026-01-02', w: { '6-12m': ['2026-03-01', '2026-09-01'] },
      clusters: { '6-12m': [{ rank: 'secondary', q20_date: '2026-08-01', q80_date: '2026-09-01' }, { rank: 'main', q20_date: '2026-03-01', q80_date: '2026-03-20' }] } },
    { asof: '2026-01-09', w: { '12-24m': ['2026-03-01', '2026-09-01'] }, clusters: { '12-24m': [] } },
  ] }, []);
  assert.equal(s.episodes.length, 1);
  assert.deepEqual(s.episodes[0].window, ['2026-03-01', '2026-03-20']);
});
