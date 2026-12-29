(function (root, factory) {
  'use strict';
  var api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.ChartDrawing = api;
})(typeof window !== 'undefined' ? window : globalThis, function (root) {
  'use strict';

  var TYPES = ['trend-line', 'horizontal-line', 'rectangle', 'text', 'fib-retracement'];
  var TOOL_LABELS = {
    'trend-line': '趋势线',
    'horizontal-line': '水平线',
    rectangle: '矩形',
    text: '文字',
    'fib-retracement': '斐波那契回撤',
  };
  var SAVE_ERROR = '画线保存失败（浏览器存储不可用）';
  var CAPTION = '画线仅保存在此浏览器，是你自己的标注，不是模型结果';
  // Temporary measurements never enter the five-kind local drawing archive.
  var MEASURE = 'date-and-price-range';
  var PREF_KEY = 'lppl.drawing-options.v1';

  function timeKey(time) {
    if (Number.isFinite(time)) return time;
    if (typeof time === 'string') return Date.parse(time) / 1000;
    return time ? Date.UTC(time.year, time.month - 1, time.day) / 1000 : NaN;
  }
  function barIndex(bars) {
    var map = new Map();
    bars.forEach(function (bar, index) {
      var ts = timeKey(bar.time);
      if (!Number.isFinite(ts) || !Number.isFinite(bar.close ?? bar.value)) return;
      var hasRange = Number.isFinite(bar.high) && Number.isFinite(bar.low) && bar.high >= bar.low && bar.low > 0;
      map.set(ts, { index:index, values:hasRange ? [bar.high, bar.low] : [] });
    });
    return map;
  }
  function signed(number, digits) {
    return (number > 0 ? '+' : '') + number.toFixed(digits);
  }
  function priceChange(start, end) {
    if (!(Number.isFinite(start) && start > 0 && Number.isFinite(end) && end > 0)) return '价差不可用';
    return signed(end - start, Math.min(start, end) < 10 ? 3 : 2) + ' (' + signed((end - start) / start * 100, 2) + '%)';
  }
  function defaultColor(kind) {
    return kind === 'rectangle' || kind === 'fib-retracement' ? '#8745a5' : '#d56a13';
  }
  function validColor(color) { return /^#[a-f0-9]{6}$/i.test(color); }
  function paint(drawing, settings) {
    var style = Object.assign({}, drawing.style);
    var options = settings || {};
    var color = validColor(options.color) ? options.color : defaultColor(drawing.kind);
    style.color = style.textColor = color;
    if (drawing.kind === 'text') {
      if ([12,14,16,20,24,32].includes(options.fontSize)) style.fontSize = options.fontSize;
    } else {
      if ([1,2,3,4,5].includes(options.width)) style.width = options.width;
      if (['solid','dashed','dotted'].includes(options.lineStyle)) style.lineStyle = options.lineStyle;
    }
    if (drawing.kind === 'rectangle') {
      style.fillBackground = true;
      style.backgroundColor = color;
      style.transparency = 78;
    }
    if (drawing.kind === 'fib-retracement' && Array.isArray(style.levels)) {
      style.levels = style.levels.map(function (level) {
        return Object.assign({}, level, { color:color, width:style.width, style:style.lineStyle || 'solid' });
      });
    }
    return Object.assign({}, drawing, { style:style });
  }

  function validDate(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    var parts = value.split('-').map(Number);
    var date = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return date.getUTCFullYear() === parts[0] && date.getUTCMonth() === parts[1] - 1 &&
      date.getUTCDate() === parts[2];
  }

  function shanghaiDate(value) {
    var date = value instanceof Date ? value : new Date(value == null ? Date.now() : value);
    var parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(date);
    var fields = {};
    parts.forEach(function (part) { if (part.type !== 'literal') fields[part.type] = part.value; });
    return fields.year + '-' + fields.month + '-' + fields.day;
  }

  function filterDrawings(drawings) {
    return (Array.isArray(drawings) ? drawings : []).filter(function (drawing) {
      return drawing && TYPES.indexOf(drawing.kind) >= 0;
    });
  }

  function wrapStorage(items, today) {
    var created = validDate(today) ? today : shanghaiDate();
    return {
      v: 1,
      items: (Array.isArray(items) ? items : []).reduce(function (result, item) {
        var drawing = item && item.drawing ? item.drawing : item;
        if (!drawing || TYPES.indexOf(drawing.kind) < 0) return result;
        var createdAt = item && item.drawing && validDate(item.createdAt) ? item.createdAt : created;
        result.push({ createdAt: createdAt, drawing: drawing });
        return result;
      }, []),
    };
  }

  function unwrapStorage(value) {
    var parsed = value;
    try { if (typeof parsed === 'string') parsed = JSON.parse(parsed); } catch (_) { return []; }
    if (!parsed || parsed.v !== 1 || !Array.isArray(parsed.items)) return [];
    return parsed.items.filter(function (item) {
      return item && validDate(item.createdAt) && item.drawing &&
        TYPES.indexOf(item.drawing.kind) >= 0;
    }).map(function (item) {
      return { createdAt: item.createdAt, drawing: item.drawing };
    });
  }

  function historyVisibility(asof) {
    return !validDate(asof);
  }

  function lateDrawingDates(items, asof) {
    if (!validDate(asof)) return [];
    return Array.from(new Set((Array.isArray(items) ? items : [])
      .filter(function (item) { return item && validDate(item.createdAt) && item.createdAt > asof; })
      .map(function (item) { return item.createdAt; }))).sort();
  }

  function pushUndo(stack, snapshot, limit) {
    var next = Array.isArray(stack) ? stack.slice() : [];
    var cap = Number.isInteger(limit) && limit > 0 ? limit : 50;
    if (typeof snapshot !== 'string' || next[next.length - 1] === snapshot) return next;
    next.push(snapshot);
    return next.length > cap ? next.slice(next.length - cap) : next;
  }

  function mergeRecords(current, stored, deletedIds, changedIds) {
    var merged = new Map();
    var deleted = deletedIds instanceof Set ? deletedIds : new Set(deletedIds || []);
    var changed = changedIds instanceof Set ? changedIds : new Set(changedIds || []);
    var local = new Map();
    (Array.isArray(stored) ? stored : []).forEach(function (item) {
      var id = item && item.drawing && item.drawing.id;
      if (id) merged.set(id, item);
    });
    (Array.isArray(current) ? current : []).forEach(function (item) {
      var id = item && item.drawing && item.drawing.id;
      if (id) local.set(id, item);
    });
    changed.forEach(function (id) {
      var item = local.get(id);
      if (item && !deleted.has(id)) merged.set(id, item);
    });
    deleted.forEach(function (id) { merged.delete(id); });
    return Array.from(merged.values());
  }

  function closeEditorIfDeleted(editing, selectedIds, pendingIds, close) {
    var id = editing && editing.drawing && editing.drawing.id;
    var selected = selectedIds instanceof Set ? selectedIds : new Set(selectedIds || []);
    if (!id || !selected.has(id)) return false;
    if (pendingIds) pendingIds.delete(id);
    if (typeof close === 'function') close();
    return true;
  }

  function sameRecords(left, right) {
    var leftById = new Map();
    var rightById = new Map();
    (Array.isArray(left) ? left : []).forEach(function (item) {
      var id = item && item.drawing && item.drawing.id;
      if (id) leftById.set(id, item);
    });
    (Array.isArray(right) ? right : []).forEach(function (item) {
      var id = item && item.drawing && item.drawing.id;
      if (id) rightById.set(id, item);
    });
    if (leftById.size !== rightById.size) return false;
    return Array.from(leftById.entries()).every(function (entry) {
      return JSON.stringify(entry[1]) === JSON.stringify(rightById.get(entry[0]));
    });
  }

  function isImeCompositionKey(event) {
    return !!(event && (event.isComposing || event.keyCode === 229));
  }

  function hasTextContent(text) {
    return typeof text === 'string' && text.trim().length > 0;
  }

  function attach(chartApi, initialContext) {
    var target = chartApi.drawingTarget();
    var chart = target.chart;
    var host = document.getElementById('chart-host');
    var card = document.getElementById('chart-card');
    var toolbar = document.getElementById('drawing-toolbar');
    if (!host || !card || !toolbar) throw new Error('图表画线工具未就绪');
    function addButton(parent, label, attribute, value) {
      var button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.setAttribute(attribute, value);
      parent.appendChild(button);
      return button;
    }
    if (!toolbar.querySelector('[data-drawing-tool]')) {
      toolbar.classList.add('chart-drawing-toolbar');
      var group = document.createElement('div');
      group.className = 'chart-drawing-tools';
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', '画线工具');
      addButton(group, '高低点吸附', 'data-drawing-snap', '');
      addButton(group, '测量区间', 'data-drawing-measure', '').title = '在主图点两次，测量两点涨跌幅';
      addButton(group, '画线属性', 'data-drawing-properties', '');
      TYPES.forEach(function (kind) { addButton(group, TOOL_LABELS[kind], 'data-drawing-tool', kind); });
      addButton(group, '撤销', 'data-drawing-undo', '');
      addButton(group, '删除选中', 'data-drawing-delete', '');
      addButton(group, '清空', 'data-drawing-clear', '');
      addButton(group, '全部隐藏', 'data-drawing-visibility', '');
      toolbar.appendChild(group);
      var caption = document.createElement('p');
      caption.className = 'chart-drawing-caption';
      caption.textContent = CAPTION;
      toolbar.appendChild(caption);
      var history = document.createElement('p');
      history.className = 'chart-drawing-history';
      history.setAttribute('data-drawing-history', '');
      history.setAttribute('role', 'status');
      history.hidden = true;
      toolbar.appendChild(history);
      var dateList = document.createElement('div');
      dateList.className = 'chart-drawing-date-list';
      dateList.setAttribute('data-drawing-dates', '');
      dateList.setAttribute('aria-label', '画线创建日期');
      dateList.hidden = true;
      toolbar.appendChild(dateList);
      var message = document.createElement('p');
      message.className = 'chart-drawing-status';
      message.setAttribute('data-drawing-status', '');
      message.setAttribute('role', 'status');
      message.setAttribute('aria-live', 'polite');
      toolbar.appendChild(message);
    }
    var buttons = Array.prototype.slice.call(toolbar.querySelectorAll('[data-drawing-tool]'));
    var undoButton = toolbar.querySelector('[data-drawing-undo]');
    var deleteButton = toolbar.querySelector('[data-drawing-delete]');
    var clearButton = toolbar.querySelector('[data-drawing-clear]');
    var visibilityButton = toolbar.querySelector('[data-drawing-visibility]');
    var status = toolbar.querySelector('[data-drawing-status]');
    var snap = toolbar.querySelector('[data-drawing-snap]');
    var measure = toolbar.querySelector('[data-drawing-measure]');
    var properties = toolbar.querySelector('[data-drawing-properties]');
    var historyCaption = toolbar.querySelector('[data-drawing-history]');
    var dateList = toolbar.querySelector('[data-drawing-dates]');
    var Drawing = root.LPPLLwc && root.LPPLLwc.Drawing;
    if (!Drawing || !Drawing.DrawingManager) throw new Error('画线库未加载');

    var context = { symbol: '', asof: null };
    var key = '';
    var records = [];
    var manager = null;
    var editable = true;
    var currentSeries = target.series;
    var visible = true;
    var undoStack = [];
    var committedSnapshot = '[]';
    var managerOff = [];
    var domOff = [];
    var temporarilyHidden = new Set();
    var offSeries = null;
    var editing = null;
    var pendingTextIds = new Set();
    var changedDrawingIds = new Set();
    var deletedDrawingIds = new Set();
    var storageSyncPending = false;
    var pointerActive = false;
    var textInput = document.createElement('input');
    var detached = false;
    var prefs = {};
    try { prefs = JSON.parse(root.localStorage.getItem(PREF_KEY)) || {}; } catch (_) { /* optional */ }
    var magnet = prefs.magnet !== false;
    var defaults = prefs.defaults || null;
    var indexedBars = barIndex(currentSeries.data());
    var hasRange = Array.from(indexedBars.values()).some(function (bar) { return bar.values.length; });
    var intraday = false;
    var styleIds = [];

    textInput.type = 'text';
    textInput.className = 'chart-drawing-text-editor';
    textInput.setAttribute('aria-label', '画线文字');
    textInput.autocomplete = 'off';
    textInput.maxLength = 240;
    textInput.hidden = true;
    host.appendChild(textInput);
    toolbar.dataset.aiExclude = 'true';

    function setStatus(message) { status.textContent = message || ''; }

    function savePreferences(message) {
      try {
        root.localStorage.setItem(PREF_KEY, JSON.stringify({ magnet:magnet, defaults:defaults }));
        setStatus(message);
      } catch (_) { setStatus('浏览器未能保存偏好，本次设置仍有效。'); }
    }
    function snapState() {
      var enabled = magnet && hasRange;
      snap.setAttribute('aria-pressed', String(enabled));
      snap.disabled = !hasRange;
      snap.title = hasRange ? '端点吸附至同根 K 线最近的最高价或最低价' : '当前只有收盘价，无法吸附高低点';
      if (manager) manager.setMagnet(enabled ? 'strong' : 'off');
    }
    function measureResult(drawing) {
      var from = drawing.points[0], to = drawing.points[1];
      var a = indexedBars.get(timeKey(from.time)), b = indexedBars.get(timeKey(to.time));
      var span = a && b ? ' · 间隔 ' + Math.abs(a.index - b.index) + ' 根' : ' · 含无行情位置';
      setStatus('两点价差 ' + priceChange(from.price, to.price) + span + ' · 临时测量');
    }
    function measurements() {
      return manager ? manager.drawings().filter(function (d) { return d.kind === MEASURE; }) : [];
    }
    function clearMeasure() {
      if (!manager) return;
      var measuring = manager.tool() === MEASURE, list = measurements();
      if (!measuring && !list.length) return;
      if (measuring) manager.setTool(null);
      list.forEach(function (drawing) { manager.remove(drawing.id); });
      if (!visible) manager.setDrawingsVisible(false);
      setStatus('');
    }
    function selected() {
      return !manager ? [] : manager.selection().map(function (id) { return manager.get(id); })
        .filter(function (d) { return d && TYPES.includes(d.kind) && !d.hidden; });
    }

    var dialog = document.createElement('dialog');
    dialog.className = 'drawing-properties';
    dialog.setAttribute('aria-labelledby', 'drawing-properties-title');
    dialog.dataset.aiExclude = 'true';
    dialog.innerHTML =
      '<form><h3 id="drawing-properties-title"></h3>' +
      '<p class="drawing-hint"></p><div class="drawing-palette" role="group" aria-label="常用颜色"></div>' +
      '<label>自选颜色<input type="color" name="color" value="#075ca8"></label>' +
      '<label>线宽<select name="width">' +
        [1,2,3,4,5].map(function (n) { return '<option value="' + n + '">' + n + ' px</option>'; }).join('') +
      '</select></label><label>线型<select name="lineStyle"><option value="solid">实线</option>' +
      '<option value="dashed">虚线</option><option value="dotted">点线</option></select></label>' +
      '<label>字号<select name="fontSize">' +
        [12,14,16,20,24,32].map(function (n) { return '<option value="' + n + '">' + n + ' px</option>'; }).join('') +
      '</select></label><div class="drawing-sample" aria-hidden="true"><i></i><span>标注</span></div>' +
      '<div class="drawing-dialog-actions"><button type="button" data-reset>恢复默认</button>' +
      '<button type="button" data-cancel>取消</button><button type="submit">应用</button></div></form>';
    card.appendChild(dialog);
    properties.setAttribute('aria-haspopup', 'dialog');
    var form = dialog.querySelector('form'), values = form.elements;
    var sample = dialog.querySelector('.drawing-sample');
    var palette = dialog.querySelector('.drawing-palette');
    function preview() {
      var color = values.color.value;
      sample.style.color = color;
      sample.querySelector('i').style.borderTop = values.width.value + 'px ' + values.lineStyle.value + ' currentColor';
      sample.querySelector('span').style.fontSize = values.fontSize.value + 'px';
      Array.from(palette.children).forEach(function (el) {
        el.setAttribute('aria-pressed', String(el.dataset.swatch === color));
      });
    }
    [['#075ca8','海蓝'],['#8745a5','紫藤'],['#d56a13','琥珀'],['#ab2942','深红'],['#047363','松绿'],['#16324a','墨蓝']]
      .forEach(function (item) {
        var swatch = addButton(palette, '', 'data-swatch', item[0]);
        swatch.style.setProperty('--swatch', item[0]);
        swatch.setAttribute('aria-label', item[1]);
        swatch.addEventListener('click', function () { values.color.value = item[0]; preview(); });
      });
    function showStyle(style) {
      values.color.value = validColor(style.color) ? style.color : '#d56a13';
      values.width.value = String(style.width || 2);
      values.lineStyle.value = style.lineStyle || 'solid';
      values.fontSize.value = String(style.fontSize || 14);
      preview();
    }
    function openStyle() {
      if (!editable || !manager) return;
      var items = selected();
      styleIds = items.map(function (item) { return item.id; });
      var lines = !items.length || items.some(function (d) { return d.kind !== 'text'; });
      var text = !items.length || items.some(function (d) { return d.kind === 'text'; });
      dialog.querySelector('h3').textContent = items.length ? '修改选中标注' : '新画线样式';
      dialog.querySelector('.drawing-hint').textContent = items.length
        ? '对选中的 ' + items.length + ' 条标注生效，可撤销。' : '只影响以后添加的画线。要修改已有画线，先在图上选中它。';
      values.width.parentElement.hidden = values.lineStyle.parentElement.hidden = sample.querySelector('i').hidden = !lines;
      values.fontSize.parentElement.hidden = sample.querySelector('span').hidden = !text;
      showStyle(items.length ? items[0].style : defaults || {});
      dialog.showModal();
    }
    listen(properties, 'click', openStyle);
    listen(form, 'input', preview);
    listen(dialog.querySelector('[data-cancel]'), 'click', function () { dialog.close(); });
    listen(dialog.querySelector('[data-reset]'), 'click', function () {
      if (!styleIds.length) {
        defaults = null;
        savePreferences('已恢复默认画线样式');
        dialog.close();
      } else showStyle({color:defaultColor(manager.get(styleIds[0]).kind)});
    });
    listen(form, 'submit', function (event) {
      event.preventDefault();
      var settings = { color:values.color.value, width:Number(values.width.value),
        lineStyle:values.lineStyle.value, fontSize:Number(values.fontSize.value) };
      if (storageSyncPending) {
        dialog.close();
        flushStorageSync();
        setStatus('其他标签页修改了画线，请重新选择后编辑。');
        return;
      }
      if (styleIds.length) {
        styleIds.forEach(function (id) {
          var drawing = manager.get(id);
          if (drawing) manager.update(paint(drawing, settings));
        });
        commitMutation();
      } else {
        defaults = settings;
        savePreferences('已保存新画线样式');
      }
      dialog.close();
    });
    listen(dialog, 'close', flushStorageSync);

    function symbolKey(symbol) {
      var normalized = String(symbol || '').trim().toLowerCase();
      return normalized ? 'lppl.drawings.v1:' + normalized : '';
    }

    function readRecords(nextKey) {
      try {
        if (!root.localStorage || !nextKey) return [];
        return unwrapStorage(root.localStorage.getItem(nextKey));
      } catch (_) {
        setStatus(SAVE_ERROR);
        return [];
      }
    }

    function managerDrawings() {
      if (!manager) return [];
      var drawings;
      try { drawings = JSON.parse(manager.exportJSON()); } catch (_) { drawings = []; }
      var prior = new Map(records.map(function (item) { return [item.drawing.id, item]; }));
      return filterDrawings(drawings).filter(function (drawing) {
        return !pendingTextIds.has(drawing.id);
      }).map(function (drawing) {
        var old = prior.get(drawing.id);
        if (old && temporarilyHidden.has(drawing.id)) {
          drawing = Object.assign({}, drawing, { hidden: old.drawing.hidden });
        }
        return {
          createdAt: old && validDate(old.createdAt) ? old.createdAt : shanghaiDate(),
          drawing: drawing,
        };
      });
    }

    function writeRecords(items) {
      try {
        if (!root.localStorage || !key) throw new Error('storage unavailable');
        var current = wrapStorage(items).items;
        var merged = wrapStorage(mergeRecords(
          items, readRecords(key), deletedDrawingIds, changedDrawingIds,
        )).items;
        root.localStorage.setItem(key, JSON.stringify(wrapStorage(merged)));
        if (!sameRecords(merged, current)) storageSyncPending = true;
        changedDrawingIds.clear();
        deletedDrawingIds.clear();
        setStatus(merged.length ? '已保存 ' + merged.length + ' 条画线' : '画线已清空并保存');
        return true;
      } catch (_) {
        setStatus(SAVE_ERROR);
        return false;
      }
    }

    function render() {
      var count = manager ? filterDrawings(manager.drawings()).length : records.length;
      toolbar.dataset.drawingCount = String(count);
      undoButton.disabled = undoStack.length === 0;
      deleteButton.disabled = !manager || manager.selection().length === 0;
      var currentTool = manager && manager.tool();
      var measuring = currentTool === MEASURE;
      measure.setAttribute('aria-pressed', String(measuring || !!measurements().length));
      measure.textContent = measuring ? '取消测量' : measurements().length ? '清除测量' : '测量区间';
      properties.textContent = selected().length ? '编辑属性' : '画线属性';
      properties.disabled = !!editing || measuring || !!(manager && manager.selection().length && !selected().length);
      buttons.forEach(function (button) {
        button.setAttribute('aria-pressed', String(button.dataset.drawingTool === currentTool));
      });
      visibilityButton.textContent = visible ? '全部隐藏' : '显示我的画线';
      visibilityButton.setAttribute('aria-pressed', String(visible));
      var dates = lateDrawingDates(records, context.asof);
      historyCaption.hidden = !context.asof || !visible || dates.length === 0;
      historyCaption.textContent = historyCaption.hidden ? '' :
        '这些画线创建于 ' + dates.join('、') + '，晚于当前截止日 ' + context.asof;
      dateList.replaceChildren();
      records.forEach(function (item) {
        var label = document.createElement('span');
        label.textContent = (TOOL_LABELS[item.drawing.kind] || item.drawing.kind) + ' · 创建于 ' + item.createdAt;
        dateList.appendChild(label);
      });
      dateList.hidden = !visible || records.length === 0;
    }

    function snapshot() { return JSON.stringify(records); }

    function trackRecordChanges(previous, next) {
      var previousById = new Map();
      var nextById = new Map();
      previous.forEach(function (item) { previousById.set(item.drawing.id, item); });
      next.forEach(function (item) { nextById.set(item.drawing.id, item); });
      previousById.forEach(function (item, id) {
        if (!nextById.has(id)) {
          deletedDrawingIds.add(id);
          changedDrawingIds.delete(id);
        }
      });
      nextById.forEach(function (item, id) {
        var prior = previousById.get(id);
        if (!prior || JSON.stringify(prior) !== JSON.stringify(item)) {
          changedDrawingIds.add(id);
          deletedDrawingIds.delete(id);
        }
      });
    }

    function commitMutation() {
      var previousRecords = records;
      var nextRecords = managerDrawings();
      trackRecordChanges(previousRecords, nextRecords);
      records = nextRecords;
      var next = snapshot();
      if (next !== committedSnapshot) {
        undoStack = pushUndo(undoStack, committedSnapshot, 50);
        committedSnapshot = next;
        writeRecords(records);
      }
      render();
    }

    function importRecords(items) {
      records = wrapStorage(items).items;
      changedDrawingIds.clear();
      deletedDrawingIds.clear();
      if (manager) {
        manager.importJSON(JSON.stringify(records.map(function (item) { return item.drawing; })));
        manager.setDrawingsVisible(visible);
      }
      committedSnapshot = snapshot();
      render();
    }

    function flushStorageSync() {
      if (!storageSyncPending || editing || dialog.open || pointerActive || (manager && manager.tool())) return;
      storageSyncPending = false;
      var stored = readRecords(key);
      var storedIds = new Set(stored.map(function (item) { return item.drawing.id; }));
      deletedDrawingIds.forEach(function (id) {
        if (!storedIds.has(id)) deletedDrawingIds.delete(id);
      });
      importRecords(mergeRecords([], stored, deletedDrawingIds));
      undoStack = [];
      render();
    }

    function bindManager(series, preserveVisibility) {
      var priorVisibility = preserveVisibility ? visible : historyVisibility(context.asof);
      if (manager) manager.destroy();
      managerOff.forEach(function (off) { off(); });
      managerOff = [];
      currentSeries = series;
      manager = new Drawing.DrawingManager(chart, series, {
        keyboard: false,
        fontFamily: '"Microsoft YaHei", "Noto Sans SC", sans-serif',
        timeInfo: function () { return { timeZone: 'Asia/Shanghai', intraday: intraday }; },
        magnetSource: function (time) {
          var bar = indexedBars.get(timeKey(time));
          return bar && bar.values.length ? { time:time, values:bar.values } : null;
        },
        formatLabel: function (label) {
          if (label.kind === MEASURE) {
            if (label.id === 'price-range') return priceChange(label.price0, label.price1);
            if (label.id === 'bars-range') return '间隔 ' + Math.abs(label.bars) + ' 根';
            if (label.id === 'time-span' || label.id === 'volume') return '';
          }
          return label.id === 'caption' && label.text === 'Add text' ? '输入文字' : undefined;
        },
      });
      manager.setInteractive(editable);
      snapState();
      manager.importJSON(JSON.stringify(records.map(function (item) { return item.drawing; })));
      temporarilyHidden.forEach(function (id) {
        if (manager.get(id)) manager.setHidden(id, true);
      });
      visible = priorVisibility;
      manager.setDrawingsVisible(priorVisibility);
      managerOff.push(manager.on('add', function (drawing) {
        if (drawing.kind === MEASURE) {
          manager.update(Object.assign({}, drawing, {style:Object.assign({}, drawing.style, {
            color:'#075ca8', backgroundColor:'#075ca8', drawBorder:true, borderColor:'#075ca8',
            showVolume:false, showPipsPriceRange:false, showDateTimeRange:false
          })}));
          return;
        }
        var next = paint(drawing, defaults);
        if (JSON.stringify(next) !== JSON.stringify(drawing)) manager.update(next);
        if (drawing.kind === 'text') {
          pendingTextIds.add(drawing.id);
          return;
        }
        commitMutation();
      }));
      managerOff.push(manager.on('update', function (drawing) {
        if (drawing.kind === MEASURE) measureResult(drawing);
      }));
      managerOff.push(manager.on('remove', function (drawing) {
        if (drawing.kind === MEASURE) { setStatus(''); render(); }
        else commitMutation();
      }));
      managerOff.push(manager.on('gestureEnd', function () {
        commitMutation();
        flushStorageSync();
      }));
      managerOff.push(manager.on('selection', render));
      managerOff.push(manager.on('tool', function () {
        render();
        flushStorageSync();
      }));
      managerOff.push(manager.on('visibility', render));
      managerOff.push(manager.on('textEdit', openTextEditor));
      render();
    }

    function openTextEditor(drawing, point) {
      editing = { drawing: drawing, original: drawing.text || '' };
      var pane = currentSeries && currentSeries.getPane && currentSeries.getPane();
      var paneElement = pane && pane.getHTMLElement && pane.getHTMLElement();
      var paneRect = paneElement ? paneElement.getBoundingClientRect() : host.getBoundingClientRect();
      var hostRect = host.getBoundingClientRect();
      textInput.style.left = Math.max(0, point.x + paneRect.left - hostRect.left) + 'px';
      textInput.style.top = Math.max(0, point.y + paneRect.top - hostRect.top) + 'px';
      textInput.value = editing.original;
      textInput.hidden = false;
      textInput.focus();
      textInput.select();
    }

    function closeTextEditor() {
      editing = null;
      textInput.hidden = true;
      textInput.value = '';
      render();
      host.focus({ preventScroll: true });
    }

    function saveTextEditor() {
      if (!editing || !manager) return;
      var drawing = manager.get(editing.drawing.id);
      if (!drawing) {
        pendingTextIds.delete(editing.drawing.id);
        closeTextEditor();
        return;
      }
      var text = textInput.value;
      var pending = pendingTextIds.has(drawing.id);
      if (!hasTextContent(text)) {
        if (pending || !editing.original) {
          pendingTextIds.delete(drawing.id);
          manager.remove(drawing.id);
        } else {
          manager.update(Object.assign({}, drawing, { text: editing.original }));
        }
        closeTextEditor();
        flushStorageSync();
        return;
      }
      pendingTextIds.delete(drawing.id);
      manager.update(Object.assign({}, drawing, { text: text }));
      commitMutation();
      closeTextEditor();
      flushStorageSync();
    }

    function cancelTextEditor() {
      if (!editing || !manager) return;
      var drawing = manager.get(editing.drawing.id);
      if (!drawing) {
        pendingTextIds.delete(editing.drawing.id);
        closeTextEditor();
        return;
      }
      if (pendingTextIds.delete(drawing.id) || !editing.original) manager.remove(drawing.id);
      else manager.update(Object.assign({}, drawing, { text: editing.original }));
      closeTextEditor();
      flushStorageSync();
    }

    function activateTool(kind) {
      if (!manager || !editable) return;
      if (kind !== MEASURE) clearMeasure();
      if (!manager.drawingsVisible()) {
        records.forEach(function (item) {
          var drawing = manager.get(item.drawing.id);
          if (drawing && !drawing.hidden) {
            temporarilyHidden.add(drawing.id);
            manager.setHidden(drawing.id, true);
          }
        });
      }
      manager.setTool(manager.tool() === kind ? null : kind);
    }

    function listen(element, name, handler) {
      element.addEventListener(name, handler);
      domOff.push(function () { element.removeEventListener(name, handler); });
    }

    function onStorage(event) {
      if (event.key !== key && event.key !== null) return;
      storageSyncPending = true;
      flushStorageSync();
    }
    function onPointerDown(event) {
      if (card.contains(event.target)) pointerActive = true;
    }
    function onPointerEnd() {
      if (!pointerActive) return;
      pointerActive = false;
      flushStorageSync();
    }
    root.addEventListener('storage', onStorage);
    document.addEventListener('pointerdown', onPointerDown, true);
    root.addEventListener('pointerup', onPointerEnd);
    root.addEventListener('pointercancel', onPointerEnd);
    domOff.push(function () { root.removeEventListener('storage', onStorage); });
    domOff.push(function () { document.removeEventListener('pointerdown', onPointerDown, true); });
    domOff.push(function () { root.removeEventListener('pointerup', onPointerEnd); });
    domOff.push(function () { root.removeEventListener('pointercancel', onPointerEnd); });

    buttons.forEach(function (button) {
      listen(button, 'click', function () { activateTool(button.dataset.drawingTool); });
    });
    listen(snap, 'click', function () {
      magnet = !magnet;
      snapState();
      savePreferences(magnet ? '端点会吸附至同根 K 线最近的高点或低点。' : '已关闭高低点吸附。');
    });
    listen(measure, 'click', function () {
      if (!manager || !editable) return;
      if (manager.tool() === MEASURE || measurements().length) {
        clearMeasure();
        setStatus('');
      } else {
        activateTool(MEASURE);
        setStatus('在主图依次点起点、终点。测量只供本次查看。');
      }
    });
    listen(undoButton, 'click', function () { undo(); });
    listen(deleteButton, 'click', function () { removeSelected(); });
    listen(clearButton, 'click', function () {
      if (editing) cancelTextEditor();
      if (!manager) return;
      var stored = readRecords(key);
      if (!manager.drawings().length && !stored.length) return;
      if (!root.confirm('确定清空此标的的全部画线吗？')) return;
      stored.forEach(function (item) { deletedDrawingIds.add(item.drawing.id); });
      manager.clear();
      commitMutation();
      if (stored.length) writeRecords(records);
      flushStorageSync();
    });
    listen(visibilityButton, 'click', function () {
      if (!manager) return;
      clearMeasure();
      var show = !visible;
      if (show) {
        temporarilyHidden.forEach(function (id) {
          var item = records.find(function (record) { return record.drawing.id === id; });
          if (item && manager.get(id)) manager.setHidden(id, !!item.drawing.hidden);
        });
        temporarilyHidden.clear();
      }
      visible = show;
      manager.setDrawingsVisible(show);
      render();
    });

    function undo() {
      if (!manager || !undoStack.length) return;
      if (editing) cancelTextEditor();
      var previous = undoStack.pop();
      var restored;
      try { restored = unwrapStorage({ v: 1, items: JSON.parse(previous) }); } catch (_) { return; }
      trackRecordChanges(records, restored);
      records = restored;
      manager.importJSON(JSON.stringify(records.map(function (item) { return item.drawing; })));
      manager.setDrawingsVisible(visible);
      committedSnapshot = snapshot();
      writeRecords(records);
      render();
      flushStorageSync();
    }

    function removeSelected() {
      if (!manager) return;
      var selected = manager.selection().slice();
      closeEditorIfDeleted(editing, selected, pendingTextIds, closeTextEditor);
      selected.forEach(function (id) { manager.remove(id); });
      render();
      flushStorageSync();
    }

    function onCardKeydown(event) {
      if (!card.contains(event.target) || !card.contains(document.activeElement)) return;
      if (!editable || dialog.open || event.defaultPrevented || isImeCompositionKey(event) ||
          event.target.closest('input,select,textarea,[contenteditable],dialog')) return;
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === 'z') {
        event.preventDefault();
        undo();
        return;
      }
      if ((event.key === 'Delete' || event.key === 'Backspace') && manager && manager.selection().length) {
        event.preventDefault();
        removeSelected();
      } else if (event.key === 'Escape' && manager) {
        if (manager.tool() || manager.selection().length || measurements().length) event.stopPropagation();
        if (manager.tool() === MEASURE || measurements().length) { clearMeasure(); setStatus(''); }
        manager.cancelPending();
        manager.setTool(null);
        manager.select([]);
        render();
      }
    }

    function onTextKeydown(event) {
      if (event.key !== 'Enter' && event.key !== 'Escape') return;
      event.stopPropagation();
      if (isImeCompositionKey(event)) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        saveTextEditor();
      } else {
        event.preventDefault();
        cancelTextEditor();
      }
    }

    listen(card, 'keydown', onCardKeydown);
    listen(textInput, 'keydown', onTextKeydown);
    listen(host, 'pointerdown', function () { host.focus({ preventScroll: true }); });

    function setContext(next) {
      next = next || {};
      var nextSymbol = String(next.symbol || '').toLowerCase();
      var nextKey = symbolKey(nextSymbol);
      var nextAsof = validDate(next.asof) ? next.asof : null;
      var symbolChanged = nextKey !== key;
      var asofChanged = nextAsof !== context.asof;
      if (symbolChanged || asofChanged) {
        if (dialog.open) dialog.close();
        clearMeasure();
        if (manager) { manager.cancelPending(); manager.setTool(null); }
      }
      context = { symbol: nextSymbol, asof: nextAsof };
      if (symbolChanged) {
        key = nextKey;
        records = readRecords(key);
        undoStack = [];
        changedDrawingIds.clear();
        deletedDrawingIds.clear();
        storageSyncPending = false;
        temporarilyHidden.clear();
        visible = historyVisibility(context.asof);
        if (manager) {
          manager.importJSON(JSON.stringify(records.map(function (item) { return item.drawing; })));
          manager.setDrawingsVisible(visible);
        }
        committedSnapshot = snapshot();
      } else if (asofChanged && manager) {
        visible = historyVisibility(context.asof);
        if (!context.asof) {
          temporarilyHidden.forEach(function (id) {
            var item = records.find(function (record) { return record.drawing.id === id; });
            if (item && manager.get(id)) manager.setHidden(id, !!item.drawing.hidden);
          });
          temporarilyHidden.clear();
        }
        manager.setDrawingsVisible(visible);
      }
      render();
    }

    setContext(initialContext);
    bindManager(target.series, false);
    if (chartApi.on) {
      domOff.push(chartApi.on('beforeBars', function () {
        clearMeasure();
        if (manager && manager.tool()) { manager.cancelPending(); manager.setTool(null); }
        if (dialog.open) dialog.close();
      }));
      domOff.push(chartApi.on('bars', function (payload) {
        // Replay is read-only. Avoid rebuilding a long snap index on every tick.
        if (payload.replay) return;
        intraday = !!payload.intraday;
        indexedBars = barIndex(payload.bars);
        hasRange = !payload.closeOnly && indexedBars.size > 0;
        snapState();
      }));
      offSeries = chartApi.on('priceSeries', function (series) {
        if (manager) records = managerDrawings();
        bindManager(series, true);
      });
    }

    function detach() {
      if (detached) return;
      detached = true;
      if (offSeries) offSeries();
      managerOff.forEach(function (off) { off(); });
      managerOff = [];
      if (manager) manager.destroy();
      manager = null;
      domOff.forEach(function (off) { off(); });
      domOff = [];
      textInput.remove();
      dialog.remove();
      records = [];
    }

    return {
      setContext: setContext,
      setVisibleForScreenshot: function (value) {
        if (manager) manager.setDrawingsVisible(!!value);
      },
      composeScreenshot: function (canvas) {
        if (!canvas || !currentSeries) return canvas;
        var pane = currentSeries.getPane();
        var paneElement = pane && pane.getHTMLElement();
        var host = root.document.getElementById('chart-host');
        if (!paneElement || !host) return canvas;
        var hostRect = host.getBoundingClientRect();
        if (!hostRect.width || !hostRect.height) return canvas;
        var scaleX = canvas.width / hostRect.width;
        var scaleY = canvas.height / hostRect.height;
        var context = canvas.getContext('2d');
        Array.prototype.forEach.call(paneElement.querySelectorAll('canvas'), function (layer) {
          if (Number(root.getComputedStyle(layer).zIndex) < 2) return;
          var rect = layer.getBoundingClientRect();
          context.drawImage(layer, (rect.left - hostRect.left) * scaleX,
            (rect.top - hostRect.top) * scaleY, rect.width * scaleX, rect.height * scaleY);
        });
        return canvas;
      },
      setDrawingsVisible: function (value) {
        if (manager) manager.setDrawingsVisible(!!value);
      },
      drawingsVisible: function () { return !!manager && manager.drawingsVisible(); },
      // 工具栏不可见时停止编辑：放下当前工具和未完成的画线，已有画线只显示不可改。
      setEditable: function (value) {
        editable = !!value;
        if (!manager) return;
        if (!editable) {
          if (dialog.open) dialog.close();
          clearMeasure();
          cancelTextEditor();
          manager.cancelPending();
          manager.setTool(null);
        }
        manager.setInteractive(editable);
        render();
      },
      detach: detach,
    };
  }

  return {
    TYPES: TYPES.slice(),
    barIndex: barIndex,
    priceChange: priceChange,
    paint: paint,
    SAVE_ERROR: SAVE_ERROR,
    CAPTION: CAPTION,
    filterDrawings: filterDrawings,
    shanghaiDate: shanghaiDate,
    wrapStorage: wrapStorage,
    unwrapStorage: unwrapStorage,
    historyVisibility: historyVisibility,
    lateDrawingDates: lateDrawingDates,
    pushUndo: pushUndo,
    mergeRecords: mergeRecords,
    closeEditorIfDeleted: closeEditorIfDeleted,
    isImeCompositionKey: isImeCompositionKey,
    hasTextContent: hasTextContent,
    storageKey: function (symbol) {
      var normalized = String(symbol || '').trim().toLowerCase();
      return normalized ? 'lppl.drawings.v1:' + normalized : '';
    },
    attach: attach,
  };
});
