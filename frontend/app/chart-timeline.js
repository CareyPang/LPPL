/* Local chart replay. Nothing here changes the model's inputs or requests a fit. */
(function (root) {
  'use strict';
  const labels = {d:'日', w:'周', m:'月'};
  const distances = {d:60, w:24, m:12};
  function aggregate(dailyBars, freq) {
    if (!Array.isArray(dailyBars) || !Object.hasOwn(labels, freq)) return [];
    const daily = new Map();
    for (const row of dailyBars) {
      if (!row || !Number.isFinite(row.close) || row.close <= 0 || !/^\d{4}-\d{2}-\d{2}$/.test(row.date)) continue;
      const ms = Date.parse(row.date);
      if (!Number.isFinite(ms) || new Date(ms).toISOString().slice(0, 10) !== row.date) continue;
      // A corrected bar replaces the previous observation. Never count its volume twice.
      daily.set(row.date, row);
    }
    const result = [];
    let lastKey, group;
    for (const date of Array.from(daily.keys()).sort()) {
      const row = daily.get(date);
      // UTC day zero is Thursday. Offset three days to bucket Monday through Sunday.
      const key = freq === 'w' ? Math.floor((Date.parse(date) / 86400000 + 3) / 7) :
        freq === 'm' ? date.slice(0, 7) : date;
      const valid = [row.open, row.high, row.low].every(v => Number.isFinite(v) && v > 0)
        && row.high >= Math.max(row.open, row.close) && row.low <= Math.min(row.open, row.close);
      if (lastKey !== key) {
        lastKey = key;
        group = {date, close:row.close, volume:0};
        if (valid) Object.assign(group, {open:row.open, high:row.high, low:row.low});
        result.push(group);
      } else {
        group.date = date;
        group.close = row.close;
        if (valid && group.open != null) {
          group.high = Math.max(group.high, row.high);
          group.low = Math.min(group.low, row.low);
        } else if (!valid) {
          delete group.open;
          delete group.high;
          delete group.low;
        }
      }
      // Even one missing observation makes a period total unknown. Zero is a real value.
      group.volume = group.volume !== null && Number.isFinite(row.volume) && row.volume >= 0
        ? group.volume + row.volume : null;
    }
    return result;
  }

  function attach({onChange}) {
    const panel = document.getElementById('studio-timeline');
    const trigger = document.getElementById('studio-replay');
    // Update only the caption. The toolbar owns the SVG and the button itself.
    const caption = Array.from(trigger.childNodes).find(n => n.nodeType === 3 && n.nodeValue.trim())
      || trigger.appendChild(document.createTextNode('逐根回放'));
    const original = caption.nodeValue;
    const $ = id => panel.querySelector('#timeline-' + id);
    panel.tabIndex = -1;
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', '逐根回放控制');
    panel.innerHTML =
      '<div class="timeline-track">' +
        '<span id="timeline-position"></span>' +
        '<input id="timeline-range" type="range" min="1" step="1" aria-label="选择回放位置">' +
        '<span id="timeline-count"></span>' +
      '</div>' +
      '<div class="timeline-row">' +
        '<div class="timeline-step">' +
          '<button type="button" id="timeline-prev" aria-label="上一根" title="上一根 (←)">←</button>' +
          '<button type="button" id="timeline-play" title="播放或暂停 (空格)">播放</button>' +
          '<button type="button" id="timeline-next" aria-label="下一根" title="下一根 (→)">→</button>' +
          '<select id="timeline-speed" aria-label="回放速度" title="1× 每秒一根">' +
            '<option value="0.5">0.5×</option><option value="1" selected>1×</option>' +
            '<option value="2">2×</option><option value="4">4×</option>' +
          '</select>' +
        '</div>' +
        '<div class="timeline-jump">' +
          '<input id="timeline-date" type="date" aria-label="定位到不晚于所选日期的最后一根">' +
          '<button type="button" id="timeline-go">定位</button>' +
        '</div>' +
        '<button type="button" id="timeline-exit">退出回放</button>' +
      '</div>' +
      '<p id="timeline-message" role="status"></p>';
    trigger.setAttribute('aria-controls', panel.id);
    const play = $('play'), prev = $('prev'), next = $('next'), speed = $('speed');
    const date = $('date'), range = $('range'), note = $('message');
    const hint = '只回放行情。退出回放后可切换周期。';
    let bars = [], freq, count = 0, timer = null, frame = 0;
    const active = () => count > 0;
    function pause() {
      clearTimeout(timer);
      timer = null;
      play.textContent = count === bars.length ? '重播' : '播放';
    }
    function cancelDrag() {
      if (frame) root.cancelAnimationFrame(frame);
      frame = 0;
    }
    function hide() {
      pause();
      cancelDrag();
      count = 0;
      panel.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
      caption.nodeValue = original;
    }
    function stop() {
      if (!active()) return;
      const inside = panel.contains(document.activeElement);
      hide();
      onChange(null);
      if (inside) trigger.focus({preventScroll:true});
    }
    let openedCombo=false;
    function setBars(rows, frequency) {
      hide();
      freq = frequency;
      const supported = Object.hasOwn(labels, freq);
      bars = supported && Array.isArray(rows) ? rows : [];
      for (const key of ['strategy-open','combo-open']) {
        const quick = document.getElementById(key);
        if (!quick) continue;
        quick.hidden = freq !== 'd';
        quick.disabled = bars.length < 2;
      }
      if (freq==='d' && bars.length>1 && ['#combo','#combo-example'].includes(root.location?.hash) && !openedCombo) {
        openedCombo=true;
        root.requestAnimationFrame(()=>document.getElementById('combo-open')?.click());
      }
      trigger.hidden = !supported;
      trigger.disabled = bars.length < 2;
      trigger.title = trigger.disabled ? '至少需要两根可用 K 线' : '逐根查看当时已有的行情';
      date.min = bars[0]?.date || '';
      date.max = bars[bars.length - 1]?.date || '';
      range.max = String(Math.max(1, bars.length));
    }
    function position(value, message) {
      cancelDrag();
      if (panel.hidden || !bars.length) return;
      const previous = count;
      count = Math.min(bars.length, Math.max(1, value));
      const day = bars[count - 1].date;
      const end = count === bars.length;
      if (end || timer === null) pause();
      prev.disabled = count === 1;
      next.disabled = end;
      range.value = String(count);
      range.setAttribute('aria-valuetext', day + '，第 ' + count + ' 根');
      date.value = day;
      $('position').textContent = labels[freq] + '线 · ' + day;
      $('count').textContent = count + ' / ' + bars.length;
      const text = message || (end ? '已到最后一根。可重播或退出回放。' : hint);
      if (note.textContent !== text) note.textContent = text;
      if (previous !== count) onChange(count);
    }
    function step(delta) {
      pause();
      position(count + delta);
    }
    function schedule() {
      if (!active() || document.hidden || count >= bars.length) return pause();
      play.textContent = '暂停';
      timer = root.setTimeout(() => {
        if (document.hidden) return pause();
        position(count + 1);
        if (timer !== null) schedule();
      }, 1000 / Number(speed.value));
    }
    function togglePlay() {
      if (timer !== null) return pause();
      if (count === bars.length) position(1);
      schedule();
    }
    function jump() {
      pause();
      const target = date.value;
      if (!target || target < date.min || target > date.max) {
        note.textContent = '可选日期 ' + date.min + ' 至 ' + date.max + '。';
        return;
      }
      let start = 0, end = bars.length;
      while (start < end) {
        const mid = Math.floor((start + end) / 2);
        if (bars[mid].date <= target) start = mid + 1;
        else end = mid;
      }
      const actual = bars[start - 1].date;
      position(start, actual !== target ? '已定位到 ' + target + ' 前最近一根，截止 ' + actual + '。' : '');
    }
    function open(atEnd) {
      if (bars.length < 2) return;
      trigger.setAttribute('aria-expanded', 'true');
      caption.nodeValue = '回放中';
      panel.hidden = false;
      position(atEnd ? bars.length : bars.length - Math.min(distances[freq], Math.ceil(bars.length / 3)));
      panel.focus({preventScroll:true});
    }
    trigger.addEventListener('click', () => active() ? stop() : open(false));
    $('exit').addEventListener('click', stop);
    prev.addEventListener('click', () => step(-1));
    next.addEventListener('click', () => step(1));
    play.addEventListener('click', togglePlay);
    speed.addEventListener('change', () => {
      if (timer !== null) { pause(); schedule(); }
    });
    date.addEventListener('focus', pause);
    date.addEventListener('input', pause);
    date.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); jump(); }
    });
    $('go').addEventListener('click', jump);
    range.addEventListener('input', () => {
      pause();
      if (!frame) frame = root.requestAnimationFrame(() => { frame = 0; position(Number(range.value)); });
    });
    range.addEventListener('change', () => { pause(); position(Number(range.value)); });
    function backgroundPause() {
      if (timer === null) return;
      pause();
      note.textContent = '页面已离开前台，回放已暂停。';
    }
    document.addEventListener('visibilitychange', () => { if (document.hidden) backgroundPause(); });
    root.addEventListener('pagehide', backgroundPause);
    document.addEventListener('keydown', event => {
      if (!active() || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey ||
          event.shiftKey || event.isComposing || event.keyCode === 229) return;
      if (!['ArrowLeft','ArrowRight',' ','Spacebar'].includes(event.key)) return;
      const target = document.activeElement;
      if (target && target !== panel && target !== document.body && target.id !== 'chart-host') return;
      if (event.target.closest?.('button,input,textarea,select,a,[contenteditable],[role="button"],[role="slider"]')) return;
      if (document.querySelector('dialog[open],.odm-bg.on,.ai-mobile-open,#scale-selector:not([hidden])')) return;
      const conflicts = document.querySelectorAll('[aria-modal="true"],[data-drawing-tool][aria-pressed="true"]');
      if (Array.from(conflicts).some(el => el.getClientRects().length)) return;
      event.preventDefault();
      if (event.key === ' ' || event.key === 'Spacebar') { if (!event.repeat) togglePlay(); }
      else step(event.key === 'ArrowRight' ? 1 : -1);
    });
    setBars([], 'd');
    return {setBars, stop, active, pause, step, seekDate:value => { if (active()) { date.value=value; jump(); } }, openEnd:() => { if (!active()) open(true); }};
  }
  const api = {aggregate, attach};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ChartTimeline = api;
})(typeof window !== 'undefined' ? window : globalThis);
