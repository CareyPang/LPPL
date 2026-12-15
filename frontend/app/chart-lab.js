/* Local shortcuts work only while the chart owns focus. Keep page search,
   text editing, drawing and the browser's modified shortcuts untouched. */
(function (root) {
  'use strict';
  function attach(chart) {
    const get = id => document.getElementById(id);
    const card = get('chart-card'), keys = get('lab-shortcuts'), host = get('chart-host');
    const frames = { d:'d',w:'w',m:'m' };
    get('lab-keys').addEventListener('click', () => keys.showModal());
    host.addEventListener('pointerdown', event => {
      if (event.target.tagName === 'CANVAS') host.focus({preventScroll:true});
    });
    card.addEventListener('keydown', event => {
      if (event.isComposing || event.keyCode === 229 || event.defaultPrevented ||
          event.ctrlKey || event.altKey || event.metaKey || (event.shiftKey && !['?', '+'].includes(event.key))) return;
      if (event.target.closest('input,select,textarea,a,dialog,[contenteditable],[role="textbox"],[role="slider"]') ||
          document.querySelector('dialog[open],.odm-bg.on,body.ai-mobile-open,#scale-selector:not([hidden])')) return;
      const key = event.key.toLowerCase();
      if (['+', '=', '-', '0'].includes(key)) {
        const range = chart.getVisibleRange();
        if (!range) return;
        event.preventDefault();
        if (key === '0') card.querySelector('[data-range="reset"]').click();
        else {
          const span = Math.max(3, (range.to - range.from) * (key === '-' ? 1.25 : .8));
          chart.setVisibleRange({from:Math.max(0,range.to - span), to:range.to});
        }
        return;
      }
      const actions = { '?':'lab-keys',c:'studio-compare',t:'studio-templates',r:'studio-replay',
        f:get('fullscreen-exit').hidden ? 'chart-fullscreen' : 'fullscreen-exit' };
      const node = Object.hasOwn(frames, key) ? card.querySelector('[data-period="' + key + '"]')
        : Object.hasOwn(actions, key) ? get(actions[key]) : null;
      if (!node) return;
      // Keep chart keys out of type-to-search even if playback locks a
      // timeframe, or the OS repeats a held key.
      event.preventDefault();
      if (!node.disabled && node.getClientRects().length && !event.repeat) node.click();
    });
  }
  root.ChartLab = {attach};
})(window);
