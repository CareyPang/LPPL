'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const AlertEvidence = require('../app/alert-evidence.js');

test('per-scale dev evidence overrides global dev_only and allows numbers', () => {
  const history = {
    evidence: 'dev_only',
    scale_evidence: { '6-12m': 'dev', '12-24m': 'dev' },
  };

  assert.equal(AlertEvidence.forScale(history, '6-12m'), 'dev');
  assert.equal(AlertEvidence.showsNumbers(history, '6-12m'), true);
});

test('computed evidence levels including dev_only, research_candidate, historical_recompute, descriptive, and historical fail states allow numbers', () => {
  const legacy = { evidence: 'dev_only' };
  assert.equal(AlertEvidence.forScale(legacy, '12-24m'), 'dev_only');
  assert.equal(AlertEvidence.blocked('dev_only'), false);
  assert.equal(AlertEvidence.showsNumbers(legacy, '12-24m'), true);

  for (const evidence of ['dev_only', 'research_candidate', 'historical_recompute', 'descriptive', 'dev_failed', 'fail_i_iii']) {
    const history = { evidence: 'dev_only', scale_evidence: { '6-12m': evidence } };
    assert.equal(AlertEvidence.blocked(AlertEvidence.forScale(history, '6-12m')), false, evidence);
    assert.equal(AlertEvidence.showsNumbers(history, '6-12m'), true, evidence);
  }
});

test('missing, empty, none, no_evidence, and not_computed states remain blocked', () => {
  assert.equal(AlertEvidence.showsNumbers(null, '6-12m'), false);
  assert.equal(AlertEvidence.showsNumbers({}, '6-12m'), false);
  for (const evidence of ['', null, undefined, 'none', 'no_evidence', 'not_computed']) {
    const history = { scale_evidence: { '6-12m': evidence } };
    assert.equal(AlertEvidence.blocked(evidence), true, String(evidence));
    assert.equal(AlertEvidence.showsNumbers(history, '6-12m'), false, String(evidence));
  }
});
