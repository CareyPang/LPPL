/* 图表共用：纵轴线性 / 对数换算、对数坐标偏好、多张图之间的光标日期联动 */
(function (root, factory) {
  var api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.ChartScale = api;
})(typeof window !== 'undefined' ? window : globalThis, function (root) {
  'use strict';
  var KEY = 'lppl.chart.log.v1';
  var listeners = [], cursor = null;

  /* min 不大于 0 时对数无定义，退回线性并在返回值里标出 */
  function scaler(min, max, top, bottom, wantLog) {
    var log = !!wantLog && min > 0 && max > min;
    var a = log ? Math.log(min) : min, b = log ? Math.log(max) : max;
    var span = b - a || 1;
    return {
      log: log,
      y: function (p) { return top + (b - (log ? Math.log(p) : p)) / span * (bottom - top); },
      ticks: function (n) {
        var out = [];
        for (var i = 0; i <= n; i++) {
          var v = a + span * i / n;
          out.push(log ? Math.exp(v) : v);
        }
        return out;
      },
    };
  }

  /* dates 升序；返回不晚于 date 的最后一个位置，date 早于全部时返回 -1 */
  function indexAtOrBefore(dates, date) {
    var lo = 0, hi = dates.length - 1, hit = -1;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (dates[mid] <= date) { hit = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return hit;
  }

  function isLog(storage) {
    try { return (storage || root.localStorage).getItem(KEY) === '1'; } catch (e) { return false; }
  }
  function setLog(on, storage) {
    try { (storage || root.localStorage).setItem(KEY, on ? '1' : '0'); } catch (e) { /* 隐私模式下只在本次生效 */ }
    return !!on;
  }

  function onCursor(fn) {
    listeners.push(fn);
    return function () { listeners = listeners.filter(function (item) { return item !== fn; }); };
  }
  /* source 是发出方的名字；监听方据此跳过自己发出的事件。同一日期不重复通知 */
  function setCursor(date, source) {
    date = date || null;
    if (date === cursor) return;
    cursor = date;
    listeners.slice().forEach(function (fn) { fn(date, source); });
  }

  return {
    scaler: scaler, indexAtOrBefore: indexAtOrBefore, isLog: isLog, setLog: setLog,
    onCursor: onCursor, setCursor: setCursor, cursor: function () { return cursor; },
  };
});
