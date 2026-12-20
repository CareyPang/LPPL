(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.CPAlertEvidence = api;
})(typeof window !== 'undefined' ? window : globalThis, function () {
  'use strict';

  function forScale(history, scale) {
    return history && history.scale_evidence && history.scale_evidence[scale] ||
      history && history.evidence || null;
  }

  function blocked(evidence) {
    var value = String(evidence || '').trim();
    return !value || value === 'none' || value === 'no_evidence' || value === 'not_computed';
  }

  function showsNumbers(history, scale) {
    var evidence = forScale(history, scale);
    return !blocked(evidence);
  }

  return { forScale: forScale, blocked: blocked, showsNumbers: showsNumbers };
});
