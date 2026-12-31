import assert from 'node:assert/strict';
import { test } from 'node:test';
import { AI_SYSTEM_PROMPT, aiBlocked } from '../src/ai-policy.js';
import worker, {
  replayFailureActive,
  dispatchesForSlot,
  StockQueryState,
  QueryBudget,
  normalizeMarket,
  closedCutoff,
  fetchJSON,
  fetchNewsSource,
  lastCloseInstant,
  md5,
} from '../src/index.js';

const ORIGIN = 'https://careypang.github.io';
const SHA = 'a'.repeat(40);
const OTHER_SHA = 'b'.repeat(40);
const TOKEN = 'fixture-secret-never-expose';

class MemoryStorage {
  values = new Map();
  async get(key) { return structuredClone(this.values.get(key)); }
  async put(key, value) {
    if (typeof key === 'object') {
      for (const [k, v] of Object.entries(key)) this.values.set(k, structuredClone(v));
    } else this.values.set(key, structuredClone(value));
  }
}

class Namespace {
  objects = new Map();
  storage = new Map();
  constructor(Type, env) { this.Type = Type; this.env = env; }
  idFromName(name) { return name; }
  get(name) {
    if (!this.storage.has(name)) this.storage.set(name, new MemoryStorage());
    if (!this.objects.has(name)) this.objects.set(name, new this.Type({ storage: this.storage.get(name) }, this.env));
    return this.objects.get(name);
  }
  evict(name) { this.objects.delete(name); }
}

function environment(extra = {}) {
  const env = { GH_TOKEN: TOKEN, ...extra };
  env.STOCK_JOBS = new Namespace(StockQueryState, env);
  env.QUERY_BUDGET = new Namespace(QueryBudget, env);
  return env;
}

function request(path, { method = 'GET', origin = ORIGIN, body, ip = '203.0.113.1' } = {}) {
  const headers = { 'CF-Connecting-IP': ip };
  if (origin !== null) headers.Origin = origin;
  return new Request(`https://worker.test${path}`, { method, headers,
    body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
}

function query(env, body = { code: '600519' }, ip) {
  return worker.fetch(request('/query', { method: 'POST', body, ip }), env);
}

function marketFixture(symbol = 'sh600519') {
  return { data: { [symbol]: { qt: { [symbol]: ['1', '示例股份'] }, day: [
    ['2026-11-04', '10', '11', '12', '9', '100'],
    ['2026-11-05', '11', '12', '13', '10', '200'],
    ['2026-11-06', '12', '13', '14', '11', '300'],
  ] } } };
}

test('health reports configured bindings without exposing the token', async () => {
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    const env = environment({
      REPO: 'example/stocks',
      ALLOWED_ORIGIN: 'https://example.test',
      DEEPSEEK_API_KEY: TOKEN,
    });
    const response = await worker.fetch(request('/health', { origin: 'https://example.test' }), env);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Cache-Control'), 'no-store');
    const text = await response.text();
    assert.doesNotMatch(text, new RegExp(TOKEN));
    const health = JSON.parse(text);
    assert.equal(health.ok, true);
    assert.equal(health.service, 'lppl-stock-query');
    assert.ok(Number.isFinite(Date.parse(health.time)));
    assert.deepEqual(health.bindings, { STOCK_JOBS: true, QUERY_BUDGET: true });
    assert.equal(health.gh_token, true);
    assert.equal(health.ai_key, true);
    assert.equal(health.repo, 'example/stocks');
    assert.equal(health.allowed_origin, 'https://example.test');
    assert.deepEqual(health.routes, ['/health', '/market', '/news', '/ai', '/quote', '/kline', '/query', '/status', '/result', '/replay', '/replay/result']);
  });
});

test('health returns unavailable when token and bindings are missing', async () => {
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    const response = await worker.fetch(request('/health'), {});
    assert.equal(response.status, 503);
    const health = await response.json();
    assert.equal(health.ok, false);
    assert.equal(health.gh_token, false);
    assert.deepEqual(health.bindings, { STOCK_JOBS: false, QUERY_BUDGET: false });
  });
});

test('health rejects non-GET methods', async () => {
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    const response = await worker.fetch(request('/health', { method: 'POST' }), environment());
    assert.equal(response.status, 405);
    assert.equal((await response.json()).error_code, 'METHOD_NOT_ALLOWED');
  });
});

function upstream(overrides = {}) {
  const calls = [];
  const dispatches = [];
  const outputs = new Map();
  let runs = [];
  return { calls, dispatches, outputs,
    set runs(value) { runs = value; },
    async fetch(url, init = {}) {
      const text = String(url); calls.push(text);
      if (overrides.handle) {
        const value = await overrides.handle(text, init);
        if (value !== undefined) return value;
      }
      if (text.includes('/commits/main')) return Response.json({ sha: SHA });
      if (text.endsWith('/dispatches')) {
        dispatches.push(JSON.parse(init.body).client_payload);
        assert.equal(init.headers.Authorization, `Bearer ${TOKEN}`);
        return new Response(null, { status: 204 });
      }
      if (text.includes('/contents/')) {
        const path = new URL(text).pathname.split('/contents/')[1];
        return outputs.has(path) ? Response.json(outputs.get(path)) : new Response(null, { status: 404 });
      }
      if (text.includes('/runs?')) return Response.json({ workflow_runs: runs });
      if (text.startsWith('https://web.ifzq.gtimg.cn/')) return Response.json(marketFixture());
      assert.fail(`Unexpected network request: ${text}`);
    },
  };
}

async function withUpstream(server, callback) {
  const previous = globalThis.fetch;
  globalThis.fetch = server.fetch.bind(server);
  try { await callback(server); } finally { globalThis.fetch = previous; }
}

function resultFor(job, extra = {}) {
  return { code: job.code, job_id: job.job_id, mode: job.mode, source_sha: job.source_sha,
    requested_at: job.requested_at, ...extra };
}

function lastCloseDate(now = Date.now()) {
  return new Date(lastCloseInstant(now) + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function previousDate(value) {
  return new Date(Date.parse(`${value}T00:00:00Z`) - 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function publishedEntry(extra = {}) {
  const lastClose = lastCloseInstant(Date.now());
  return { status: 'eligible', asof: new Date(lastClose + 8 * 60 * 60 * 1000).toISOString().slice(0, 10),
    fit_code_version: 'fit-v1', source_sha: SHA,
    generated_at: new Date(lastClose + 1000).toISOString(),
    history_compatible: false, history_asof: null, history_weeks: 0, ...extra };
}

test('lastCloseInstant uses the latest weekday close in Shanghai time', () => {
  const cases = [
    ['Tuesday before close', '2026-11-10T07:29:59Z', '2026-11-09T07:30:00.000Z'],
    ['Tuesday after close', '2026-11-10T07:30:00Z', '2026-11-10T07:30:00.000Z'],
    ['Saturday', '2026-11-14T04:00:00Z', '2026-11-13T07:30:00.000Z'],
    ['Sunday', '2026-11-15T04:00:00Z', '2026-11-13T07:30:00.000Z'],
    ['Monday morning', '2026-11-09T01:00:00Z', '2026-11-06T07:30:00.000Z'],
  ];
  for (const [label, now, expected] of cases) {
    assert.equal(new Date(lastCloseInstant(Date.parse(now))).toISOString(), expected, label);
  }
});

test('CORS, methods and invalid inputs fail before upstream requests', async () => {
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    const env = environment();
    const options = await worker.fetch(request('/query', { method: 'OPTIONS' }), env);
    assert.equal(options.status, 204);
    assert.equal(options.headers.get('Access-Control-Allow-Origin'), ORIGIN);
    const forbidden = await worker.fetch(request('/market?code=600519', { origin: 'https://evil.test' }), env);
    assert.equal(forbidden.status, 403);
    assert.equal(forbidden.headers.get('Access-Control-Allow-Origin'), null);
    for (const code of ['123456', 'sh600519', 600519, '../600519', '', null]) {
      assert.equal((await query(env, { code })).status, 400);
    }
    for (const body of [{ code: '600519', mode: 'all' }, { code: '600519', mode: 'history', history_weeks: 157 },
      { code: '600519', mode: 'history', history_weeks: 0 }, { code: '600519', mode: 'history', history_weeks: 1.5 }]) {
      assert.equal((await query(env, body)).status, 400);
    }
    assert.equal((await query(env, '{')).status, 400);
    assert.equal((await worker.fetch(request('/status?code=600519&job_id=../../bad'), env)).status, 400);
    assert.equal((await worker.fetch(request('/status?code=600519&since=yesterday'), env)).status, 400);
    assert.equal((await worker.fetch(request('/market?code=600519', { method: 'POST' }), env)).status, 405);
  });
});

test('missing or broken coordination and secret fail closed', async () => {
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    for (const env of [{ GH_TOKEN: TOKEN }, { ...environment(), STOCK_JOBS: null },
      { ...environment(), QUERY_BUDGET: {} }, environment({ GH_TOKEN: '' })]) {
      const response = await query(env);
      assert.equal(response.status, 503);
      assert.match((await response.json()).error_code, /UNAVAILABLE/);
    }
  });
});

test('fresh published current result is returned before deduplication, budget or dispatch', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry();
    server.outputs.set('stock/index.json', {
      '600519': entry,
      '600520': { status: 'eligible', payload: 'x'.repeat(100_000) },
    });
    const env = environment();
    const response = await query(env);
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), {
      schema_version: 'stock_query_v1', queued: false, cached: true, deduped: false,
      code: '600519', mode: 'current', history_weeks: 0, asof: entry.asof,
      generated_at: entry.generated_at,
      job_id: null, source_sha: SHA, phase: 'current_ready', current_ready: true,
      history_ready: false, reuse_reason: 'published_after_last_close',
    });
    assert.equal(server.dispatches.length, 0);
    assert.equal(env.QUERY_BUDGET.storage.get('global')?.values.size ?? 0, 0);
    assert.equal(server.calls.filter(url => url.includes('/contents/stock/index.json')).length, 1);
    const stored = await env.STOCK_JOBS.storage.get('600519').get('published_stock_index');
    assert.deepEqual(Object.keys(stored).sort(), ['at', 'value']);
    assert.deepEqual(stored.value, entry);
    assert.equal(Object.hasOwn(stored.value, '600520'), false);
  });
});

test('published result before the last close is recomputed', async () => {
  await withUpstream(upstream(), async server => {
    server.outputs.set('stock/index.json', { '600519': publishedEntry({
      generated_at: new Date(lastCloseInstant(Date.now()) - 1).toISOString(),
    }) });
    const response = await query(environment());
    assert.equal(response.status, 202);
    assert.equal(server.dispatches.length, 1);
  });
});

test('nightly published result without a job id is reused with null job_id', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry();
    delete entry.job_id;
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment());
    assert.equal(response.status, 200);
    assert.equal((await response.json()).job_id, null);
    assert.equal(server.dispatches.length, 0);
  });
});

test('nightly result older than the last-close date dispatches despite a fresh generated_at', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry();
    entry.asof = previousDate(entry.asof);
    delete entry.job_id;
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment());
    assert.equal(response.status, 202);
    assert.equal(server.dispatches.length, 1);
  });
});

test('nightly result on the last-close date is reusable without a job id', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry();
    delete entry.job_id;
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment());
    assert.equal(response.status, 200);
    assert.equal((await response.json()).cached, true);
    assert.equal(server.dispatches.length, 0);
  });
});

test('query result produced after close may reuse an older asof', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry({ job_id: '00000000-0000-4000-8000-000000000001' });
    entry.asof = previousDate(entry.asof);
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment());
    assert.equal(response.status, 200);
    assert.equal((await response.json()).job_id, entry.job_id);
    assert.equal(server.dispatches.length, 0);
  });
});

test('missing, unreadable or malformed published index falls through to dispatch', async () => {
  for (const [label, response] of [
    ['404', new Response(null, { status: 404 })],
    ['500', new Response(null, { status: 500 })],
    ['malformed', new Response('not-json', { status: 200 })],
  ]) {
    const server = upstream({ handle: async url =>
      url.includes('/contents/stock/index.json') ? response : undefined });
    await withUpstream(server, async () => {
      const env = environment();
      assert.equal((await query(env)).status, 202, label);
      assert.equal(server.dispatches.length, 1, label);
      assert.equal((await env.STOCK_JOBS.storage.get('600519').get('published_stock_index')).value, null);
    });
  }
});

test('published history requires sufficient weeks and matching current asof', async () => {
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry({ history_compatible: true, history_weeks: 26 });
    entry.history_asof = entry.asof;
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment(), { code: '600519', mode: 'history', history_weeks: 104 });
    assert.equal(response.status, 202);
    assert.equal(server.dispatches.length, 1);
  });
  await withUpstream(upstream(), async server => {
    const entry = publishedEntry({ history_compatible: true, history_weeks: 104 });
    entry.history_asof = entry.asof;
    server.outputs.set('stock/index.json', { '600519': entry });
    const response = await query(environment(), { code: '600519', mode: 'history', history_weeks: 26 });
    assert.equal(response.status, 200);
    assert.equal((await response.json()).history_weeks, 104);
    assert.equal(server.dispatches.length, 0);
  });
});

test('active history upgrades only to a larger requested range', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment();
    const first = await (await query(env, { code: '600519', mode: 'history', history_weeks: 26 })).json();
    const larger = await (await query(env, { code: '600519', mode: 'history', history_weeks: 104 })).json();
    assert.notEqual(larger.job_id, first.job_id);
    assert.equal(larger.history_weeks, 104);
    const storage = env.STOCK_JOBS.storage.get('600519');
    assert.equal((await storage.get('active:history')), larger.job_id);
    assert.ok(await storage.get(`job:${first.job_id}`), 'the smaller job remains queryable');
    assert.equal(server.dispatches.length, 2);
  });
  await withUpstream(upstream(), async server => {
    const env = environment();
    const first = await (await query(env, { code: '600519', mode: 'history', history_weeks: 104 })).json();
    const smaller = await (await query(env, { code: '600519', mode: 'history', history_weeks: 26 })).json();
    assert.equal(smaller.job_id, first.job_id);
    assert.equal(smaller.deduped, true);
    assert.equal(server.dispatches.length, 1);
  });
});

test('current dispatch fixes variant, zero history and trusted source; returns identity', async () => {
  await withUpstream(upstream(), async (server) => {
    const response = await query(environment(), { code: '600519', variant: 'expensive', history_weeks: 156,
      source_sha: OTHER_SHA, job_id: 'client-forged' });
    assert.equal(response.status, 202);
    const body = await response.json();
    assert.equal(body.mode, 'current'); assert.equal(body.history_weeks, 0);
    assert.equal(body.source_sha, SHA); assert.equal(body.ratelimit, 'enabled');
    assert.equal(body.since, body.requested_at);
    assert.match(body.job_id, /^[a-f\d-]{36}$/);
    assert.equal(server.dispatches.length, 1);
    assert.deepEqual(server.dispatches[0], { code: '600519', variant: 'stk_lite', mode: 'current',
      history_weeks: '0', job_id: body.job_id, requested_at: body.requested_at, source_sha: SHA });
    assert.doesNotMatch(JSON.stringify(body), new RegExp(TOKEN));
  });
});

test('history is a separate explicit job, default 104 and allowed maximum 156', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment();
    const current = await (await query(env)).json();
    const history = await (await query(env, { code: '600519', mode: 'history' })).json();
    assert.notEqual(current.job_id, history.job_id); assert.equal(history.history_weeks, 104);
    const maximum = await (await query(env, { code: '600520', mode: 'history', history_weeks: 156 })).json();
    assert.equal(maximum.history_weeks, 156); assert.equal(server.dispatches.length, 3);
  });
});

test('concurrent same-code queries dispatch once and survive object eviction', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment();
    const responses = await Promise.all(Array.from({ length: 12 }, () => query(env)));
    const bodies = await Promise.all(responses.map((r) => r.json()));
    assert.ok(responses.every((r) => r.status === 202));
    assert.equal(new Set(bodies.map((r) => r.job_id)).size, 1);
    assert.equal(bodies.filter((r) => r.deduped).length, 11);
    env.STOCK_JOBS.evict('600519');
    const afterRestart = await (await query(env)).json();
    assert.equal(afterRestart.job_id, bodies[0].job_id);
    assert.equal(server.dispatches.length, 1);
  });
});

test('global budget is atomic across different stock objects and persists after eviction', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment({ QUERIES_PER_HOUR: '3' });
    const responses = await Promise.all(Array.from({ length: 8 }, (_, i) =>
      query(env, { code: `60000${i}` }, `203.0.113.${i}`)));
    assert.equal(responses.filter((r) => r.status === 202).length, 3);
    assert.equal(responses.filter((r) => r.status === 429).length, 5);
    env.QUERY_BUDGET.evict('global');
    assert.equal((await query(env, { code: '600099' }, '203.0.113.99')).status, 429);
    assert.equal(server.dispatches.length, 3);
  });
});

test('IP budget counts new jobs, not repeated active-job reads', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment();
    for (let i = 0; i < 5; i += 1) assert.equal((await query(env, { code: `60000${i}` })).status, 202);
    assert.equal((await query(env, { code: '600006' })).status, 429);
    assert.equal((await query(env, { code: '600000' })).status, 202);
    assert.equal(server.dispatches.length, 5);
  });
});

test('definite dispatch rejection is sanitized and permits a subsequent attempt', async () => {
  let attempts = 0;
  const server = upstream({ handle: async (url) => {
    if (url.endsWith('/dispatches') && attempts++ === 0) return new Response(`private ${TOKEN}`, { status: 403 });
  } });
  await withUpstream(server, async () => {
    const env = environment();
    const failed = await query(env); assert.equal(failed.status, 502);
    const text = await failed.text(); assert.doesNotMatch(text, /private|fixture-secret/);
    assert.equal(JSON.parse(text).error_code, 'DISPATCH_FAILED');
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${JSON.parse(text).job_id}`), env)).json();
    assert.equal(status.phase, 'dispatch_failed'); assert.equal(status.conclusion, 'failure');
    assert.equal((await query(env)).status, 202);
    assert.equal(attempts, 2);
  });
});

test('lost dispatch acknowledgement retains its job instead of dispatching twice', async () => {
  let attempts = 0;
  await withUpstream(upstream({ handle: async (url) => {
    if (url.endsWith('/dispatches')) { attempts += 1; throw new Error(`private ${TOKEN}`); }
  } }), async () => {
    const env = environment();
    const first = await (await query(env)).json();
    const again = await (await query(env)).json();
    assert.equal(first.status, 'dispatch_unknown'); assert.equal(again.job_id, first.job_id);
    assert.equal(again.deduped, true); assert.equal(attempts, 1);
  });
});

test('source lookup failure never dispatches unpinned computation', async () => {
  await withUpstream(upstream({ handle: async (url) => {
    if (url.includes('/commits/main')) return Response.json({ sha: 'main' });
  } }), async (server) => {
    const response = await query(environment());
    assert.equal(response.status, 502); assert.equal((await response.json()).error_code, 'SOURCE_UNAVAILABLE');
    assert.equal(server.dispatches.length, 0);
  });
});

test('upstream 5xx acknowledgement is uncertain and must not trigger a duplicate dispatch', async () => {
  let attempts = 0;
  await withUpstream(upstream({ handle: async (url) => {
    if (url.endsWith('/dispatches')) { attempts += 1; return new Response(null, { status: 503 }); }
  } }), async () => {
    const env = environment();
    const first = await (await query(env)).json();
    const again = await (await query(env)).json();
    assert.equal(first.status, 'dispatch_unknown'); assert.equal(again.job_id, first.job_id);
    assert.equal(attempts, 1);
  });
});

test('job status uses exact run identity, never an older same-code success', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.runs = [{ display_title: 'stock_query 600519', status: 'completed', conclusion: 'success', created_at: job.requested_at },
      { display_title: `stock_query 600519 ${job.job_id}`, status: 'in_progress', created_at: job.requested_at }];
    const response = await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env);
    const status = await response.json(); assert.equal(status.status, 'in_progress');
    assert.equal(status.current_ready, false); assert.equal(status.history_ready, false);
    assert.equal((await worker.fetch(request(`/status?code=600520&job_id=${job.job_id}`), env)).status, 404);
  });
});

test('current is ready from its verified artifact without waiting for whole workflow', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job));
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(status.status, 'completed'); assert.equal(status.conclusion, 'success');
    assert.equal(status.current_ready, true); assert.equal(status.history_ready, false);
    assert.equal(status.phase, 'current_ready');
    assert.equal(server.calls.filter((url) => url.includes('/runs?')).length, 0);
  });
});

test('approval-waiting Actions runs remain active and cannot be duplicated', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.runs = [{ display_title: `stock_query 600519 ${job.job_id}`, status: 'waiting', created_at: job.requested_at }];
    const repeated = await (await query(env)).json();
    assert.equal(repeated.job_id, job.job_id); assert.equal(repeated.status, 'waiting');
    assert.equal(server.dispatches.length, 1);
    const queryURL = new URL(server.calls.find((url) => url.includes('/runs?')));
    assert.match(queryURL.searchParams.get('created'), /^>=/);
  });
});

test('history-only artifact makes history ready without requiring another current result', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env, { code: '600519', mode: 'history' })).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519_history.json`, resultFor(job));
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(status.history_ready, true); assert.equal(status.current_ready, false);
    assert.equal(status.phase, 'history_ready'); assert.equal(status.conclusion, 'success');
  });
});

test('wrong result source or job identity cannot become a ready state', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job, { source_sha: OTHER_SHA }));
    const response = await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env);
    assert.equal(response.status, 502);
    assert.equal((await (await query(env)).json()).job_id, job.job_id);
    assert.equal(server.dispatches.length, 1);
  });
});

test('successful workflow without published result is not reported as a successful analysis', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.runs = [{ display_title: `stock_query 600519 ${job.job_id}`, status: 'completed', conclusion: 'success',
      created_at: job.requested_at, updated_at: '2020-01-01T00:00:00Z' }];
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(status.conclusion, 'failure'); assert.equal(status.phase, 'publish_failed');
    assert.equal(status.error_code, 'RESULT_NOT_PUBLISHED');
  });
});

test('recent completion allows a bounded publication visibility grace period', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.runs = [{ display_title: `stock_query 600519 ${job.job_id}`, status: 'completed', conclusion: 'success',
      created_at: job.requested_at, updated_at: new Date().toISOString() }];
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(status.status, 'in_progress'); assert.equal(status.phase, 'publishing');
  });
});

test('job-specific error results distinguish a completed failure from no result', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519_error.json`, resultFor(job, { error_code: 'DATA_MISSING' }));
    const status = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(status.error_ready, true); assert.equal(status.conclusion, 'failure');
  });
});

test('legacy since status and unscoped result remain readable', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment();
    server.runs = [{ display_title: 'stock_query 600519', status: 'completed', conclusion: 'success', created_at: '2026-11-01T00:00:00Z' }];
    assert.equal((await (await worker.fetch(request('/status?code=600519'), env)).json()).status, 'completed');
    assert.equal((await (await worker.fetch(request('/status?code=600519&since=2026-11-02T00:00:00Z'), env)).json()).status, 'pending');
    server.outputs.set('stock/600519.json', { code: '600519', old_schema: true });
    const result = await worker.fetch(request('/result?code=600519&kind=latest'), env);
    assert.equal(result.status, 200); assert.equal(result.headers.get('Cache-Control'), 'no-store');
    assert.equal((await result.json()).old_schema, true);
    const missing = await worker.fetch(request('/result?code=600519&kind=history'), env);
    assert.equal(missing.status, 404); assert.equal((await missing.json()).error_code, 'RESULT_NOT_FOUND');
  });
});

test('job result reads cannot fall back to another job or the latest pointer', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set('stock/600519.json', resultFor(job));
    const url = `/result?code=600519&kind=latest&job_id=${job.job_id}`;
    assert.equal((await worker.fetch(request(url), env)).status, 404);
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job, { code: '600520' }));
    assert.equal((await worker.fetch(request(url), env)).status, 502);
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job));
    assert.equal((await worker.fetch(request(url), env)).status, 200);
  });
});

test('market excludes unclosed, future, weekend and malformed bars, preserving raw OHLC', () => {
  const payload = marketFixture();
  payload.data.sh600519.day.push(['2026-11-07', '12', '13', '14', '11', '300'],
    ['2026-11-09', '12', '13', '14', '11', '300'], ['2026-02-30', '12', '13', '14', '11', '300'],
    ['2026-11-03', '12', '13', '10', '11', '300'], ['2026-11-02', '', '13', '14', '11', '300']);
  const before = normalizeMarket(payload, '600519', new Date('2026-11-06T07:29:59Z'));
  assert.equal(before.asof, '2026-11-05'); assert.equal(before.price.length, 2);
  assert.equal(before.adjustment, 'none'); assert.equal(before.model_computed, false);
  const after = normalizeMarket(payload, '600519', new Date('2026-11-06T07:30:00Z'));
  assert.equal(after.asof, '2026-11-06'); assert.equal(after.price.length, 3);
  assert.equal(after.latest.open, 12); assert.equal(after.latest.close, 13);
  assert.equal(closedCutoff(new Date('2026-11-06T07:29:59Z')), '2026-11-05');
});

test('market routes Beijing exchange explicitly rather than treating it as Shenzhen', () => {
  const result = normalizeMarket(marketFixture('bj920001'), '920001', new Date('2026-11-06T08:00:00Z'));
  assert.equal(result.symbol, 'bj920001'); assert.equal(result.exchange, 'bj');
  assert.throws(() => normalizeMarket(marketFixture('sz920001'), '920001'), /market_empty/);
});

test('market extracts optional quote_meta turnover and market cap from Tencent qt row', () => {
  const payload = marketFixture('sz300502');
  const qt = new Array(50).fill('');
  qt[1] = '新易盛';
  qt[3] = '163.92';
  qt[38] = '3.51';
  qt[39] = '15.68';
  qt[44] = '2056.7';
  qt[45] = '2286.3';
  payload.data.sz300502.qt = { sz300502: qt };
  const result = normalizeMarket(payload, '300502', new Date('2026-11-06T08:00:00Z'));
  assert.deepEqual(result.quote_meta, {
    price: 163.92,
    turnover_pct: 3.51,
    pe_ttm: 15.68,
    float_cap_yi: 2056.7,
    market_cap_yi: 2286.3,
  });
});

test('market is independent of fitting, deduplicates concurrent downloads and caches expected source', async () => {
  await withUpstream(upstream(), async (server) => {
    const env = environment();
    const responses = await Promise.all(Array.from({ length: 4 }, () => worker.fetch(request('/market?code=600519'), env)));
    const bodies = await Promise.all(responses.map((r) => r.json()));
    assert.ok(responses.every((r) => r.status === 200));
    assert.equal(bodies[0].cache, 'miss'); assert.equal(bodies[1].cache, 'hit');
    assert.equal(bodies[0].expected_source_sha, SHA);
    assert.equal(server.calls.filter((url) => url.includes('gtimg.cn')).length, 1);
    assert.equal(server.calls.filter((url) => url.includes('/commits/main')).length, 1);
    assert.equal(server.dispatches.length, 0);
  });
});

test('market remains readable when optional GitHub metadata is unavailable', async () => {
  await withUpstream(upstream({ handle: async (url) => {
    if (url.includes('/commits/main')) return new Response(null, { status: 403 });
  } }), async () => {
    const response = await worker.fetch(request('/market?code=600519'), environment({ GH_TOKEN: '' }));
    assert.equal(response.status, 200); assert.equal((await response.json()).expected_source_sha, null);
  });
});

test('slow same-stock dispatch does not serialize an independent market response behind it', async () => {
  let release;
  let signalStarted;
  const started = new Promise((resolve) => { signalStarted = resolve; });
  const held = new Promise((resolve) => { release = resolve; });
  let sourceCalls = 0;
  await withUpstream(upstream({ handle: async (url) => {
    if (url.includes('/commits/main') && sourceCalls++ === 0) {
      signalStarted(); return held;
    }
  } }), async () => {
    const env = environment();
    const submitting = query(env);
    await started;
    let timer;
    try {
      const response = await Promise.race([
        worker.fetch(request('/market?code=600519'), env),
        new Promise((_resolve, reject) => { timer = setTimeout(() => reject(new Error('market blocked')), 500); }),
      ]);
      assert.equal(response.status, 200);
    } finally {
      clearTimeout(timer);
      release(Response.json({ sha: SHA }));
      await submitting;
    }
  });
});

test('expired market cache is explicitly stale on upstream failure and is never overwritten', async () => {
  let failMarket = false;
  await withUpstream(upstream({ handle: async (url) => {
    if (failMarket && url.includes('gtimg.cn')) return new Response('vendor private error', { status: 500 });
  } }), async () => {
    const env = environment();
    const first = await (await worker.fetch(request('/market?code=600519'), env)).json();
    const storage = env.STOCK_JOBS.storage.get('market:600519');
    const cached = await storage.get('market'); cached.at -= 120_000; await storage.put('market', cached);
    failMarket = true;
    const stale = await (await worker.fetch(request('/market?code=600519'), env)).json();
    assert.equal(stale.stale, true); assert.equal(stale.warning_code, 'MARKET_UNAVAILABLE');
    assert.equal(stale.asof, first.asof); assert.equal(stale.generated_at, first.generated_at);
    assert.deepEqual(await storage.get('market'), cached);
    assert.doesNotMatch(JSON.stringify(stale), /vendor private/);
  });
});

test('fetch helper aborts overdue requests instead of allowing an unbounded upstream wait', async () => {
  await withUpstream({ fetch: async (_url, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
  }) }, async () => {
    await assert.rejects(fetchJSON('https://fixture.test', {}, 5), /aborted/);
  });
});

test('queued and history_running phases remain distinct from current readiness', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment();
    const job = await (await query(env, { code: '600519', mode: 'history' })).json();
    assert.equal(job.phase, 'queued');
    assert.equal(job.first_visible_at, null);
    const url = `/status?code=600519&job_id=${job.job_id}`;
    server.runs = [{ display_title: `stock_query 600519 ${job.job_id}`, status: 'in_progress', created_at: job.requested_at }];
    const state = await (await worker.fetch(request(url), env)).json();
    assert.equal(state.phase, 'history_running');
    assert.equal(state.workflow_status, 'in_progress');
    assert.equal(state.first_worker_observed_at, null);
    assert.equal(state.current_ready, false);
    assert.equal(state.history_ready, false);
    const deduped = await (await query(env, { code: '600519', mode: 'history' })).json();
    assert.equal(deduped.phase, 'history_running');
  });
});

test('failed refresh retains stale metadata without calling the old result this job ready', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519_error.json`, resultFor(job, { error_code: 'DATA_MISSING' }));
    const prior = { code: '600519', asof: '2026-11-05', generated_at: '2026-11-05T09:00:00Z', evidence: 'research_candidate' };
    server.outputs.set('stock/600519.json', prior);
    const state = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(state.phase, 'stale'); assert.equal(state.stale, true);
    assert.equal(state.conclusion, 'failure'); assert.equal(state.current_ready, false);
    assert.equal(state.asof, prior.asof); assert.equal(state.last_success_at, prior.generated_at);
    assert.equal(state.stale_reason, 'refresh_failed_previous_result_retained');
    assert.equal(state.first_visible_at, null);
    assert.deepEqual(server.outputs.get('stock/600519.json'), prior);
  });
});

test('wrong-symbol fallback cannot manufacture a stale success', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    server.outputs.set(`stock/jobs/${job.job_id}/600519_error.json`, resultFor(job));
    server.outputs.set('stock/600519.json', { code: '600520', asof: '2026-11-05' });
    const state = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(state.phase, 'failed'); assert.equal(state.stale, false);
  });
});

test('first result observation persists through eviction and never claims browser visibility', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    const artifact = resultFor(job, { asof: '2026-11-05', generated_at: '2026-11-05T09:00:00Z' });
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, artifact);
    const state = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.ok(Number.isFinite(Date.parse(state.first_worker_observed_at)));
    env.STOCK_JOBS.evict('600519');
    const result = await (await worker.fetch(request(`/result?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(result.delivery_observation.first_worker_observed_at, state.first_worker_observed_at);
    assert.equal(result.delivery_observation.first_visible_at, null);
    assert.equal(result.delivery_observation.public_first_published_at, null);
    assert.equal(result.delivery_observation.evidence, 'worker_read_observation_only');
    assert.match(result.delivery_observation.result_hash, /^[a-f0-9]{64}$/);
    assert.equal(server.outputs.get(`stock/jobs/${job.job_id}/600519.json`).delivery_observation, undefined);
  });
});

test('result route rejects correct job id with wrong source or mode', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    for (const extra of [{ source_sha: OTHER_SHA }, { mode: 'history' }]) {
      server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job, extra));
      assert.equal((await worker.fetch(request(`/result?code=600519&job_id=${job.job_id}`), env)).status, 502);
    }
  });
});

test('legacy read-only result works without coordinator but cannot claim observation time', async () => {
  await withUpstream(upstream(), async server => {
    server.outputs.set('stock/600519.json', { code: '600519', asof: '2026-11-05' });
    const response = await worker.fetch(request('/result?code=600519'), { GH_TOKEN: TOKEN });
    assert.equal(response.status, 200);
    assert.equal((await response.json()).delivery_observation, undefined);
  });
});

test('latest pointer with missing or conflicting asset identity is rejected before observation', async () => {
  await withUpstream(upstream(), async server => {
    for (const data of [{ code: '600520' }, { code: '600519', symbol: 'sh600520' }, {}, []]) {
      server.outputs.set('stock/600519.json', data);
      const env = environment();
      assert.equal((await worker.fetch(request('/result?code=600519'), env)).status, 502);
      assert.equal(env.STOCK_JOBS.storage.get('600519').values.size, 0);
      assert.equal((await worker.fetch(request('/result?code=600519'), { GH_TOKEN: TOKEN })).status, 502);
    }
  });
});

test('long unconfirmed dispatch requests reconciliation without duplicating the job', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    const storage = env.STOCK_JOBS.storage.get('600519');
    const saved = await storage.get(`job:${job.job_id}`);
    saved.requested_at = new Date(Date.now() - 31 * 60_000).toISOString();
    await storage.put(`job:${job.job_id}`, saved);
    const state = await (await worker.fetch(request(`/status?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(state.reconciliation_required, true); assert.equal(state.phase, 'queued');
    assert.equal((await (await query(env)).json()).job_id, job.job_id);
    assert.equal(server.dispatches.length, 1);
  });
});

test('scoped result without retained job still validates mode and version metadata', async () => {
  await withUpstream(upstream(), async server => {
    const env = environment(); const job = await (await query(env)).json();
    env.STOCK_JOBS.storage.get('600519').values.clear();
    for (const extra of [{ mode: 'history' }, { source_sha: '' }]) {
      server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job, extra));
      assert.equal((await worker.fetch(request(`/result?code=600519&job_id=${job.job_id}`), env)).status, 502);
    }
    server.outputs.set(`stock/jobs/${job.job_id}/600519.json`, resultFor(job));
    const data = await (await worker.fetch(request(`/result?code=600519&job_id=${job.job_id}`), env)).json();
    assert.equal(data.delivery_observation.identity_verified_against, 'artifact_metadata_only');
  });
});

function clsNewsFixture() {
  return { data: { roll_data: [{
    title: '财联社测试快讯',
    brief: '摘要',
    ctime: Date.parse('2026-11-15T06:30:00Z') / 1000,
    shareurl: 'https://www.cls.cn/detail/1',
  }] } };
}

function eastmoneyNewsFixture() {
  return { data: { fastNewsList: [{
    title: '东方财富测试快讯',
    summary: '摘要',
    showTime: '2026-11-15 14:32:00',
    shareUrl: 'https://kuaixun.eastmoney.com/detail/1',
  }] } };
}

async function withCaches(cache, callback) {
  const hadCaches = Object.hasOwn(globalThis, 'caches');
  const previous = globalThis.caches;
  globalThis.caches = { default: cache };
  try { await callback(); }
  finally {
    if (hadCaches) globalThis.caches = previous;
    else delete globalThis.caches;
  }
}

function memoryCache() {
  const entries = new Map();
  return {
    get size() { return entries.size; },
    async match(request) { return entries.get(String(request.url))?.clone(); },
    async put(request, response) { entries.set(String(request.url), response.clone()); },
  };
}

test('MD5 helper matches hashlib vectors and the CLS query digest', () => {
  assert.equal(md5(''), 'd41d8cd98f00b204e9800998ecf8427e');
  assert.equal(md5('abc'), '900150983cd24fb0d6963f7d28e17f72');
  assert.equal(md5('7cb2289dd0100f885293f6de731effdd8a27bde3'), 'b849fe86598f3ceca205eda7b33a49a1');
});

test('GET /news fetches CLS and Eastmoney with signed params and parses Shanghai times', async () => {
  const calls = [];
  await withUpstream({ fetch: async (url, init) => {
    const text = String(url);
    calls.push(text);
    assert.equal(init.headers['User-Agent'], 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36');
    if (text.startsWith('https://www.cls.cn/')) {
      assert.equal(init.headers.Referer, 'https://www.cls.cn/');
      const parsed = new URL(text);
      assert.equal(parsed.searchParams.get('appName'), 'CailianpressWeb');
      assert.equal(parsed.searchParams.get('rn'), '50');
      assert.equal(parsed.searchParams.get('sign'), 'b849fe86598f3ceca205eda7b33a49a1');
      return Response.json(clsNewsFixture());
    }
    if (text.startsWith('https://np-weblist.eastmoney.com/')) {
      assert.equal(init.headers.Referer, 'https://kuaixun.eastmoney.com/');
      const parsed = new URL(text);
      assert.equal(parsed.searchParams.get('client'), 'web');
      assert.equal(parsed.searchParams.get('biz'), 'web_724');
      assert.equal(parsed.searchParams.get('fastColumn'), '102');
      return Response.json(eastmoneyNewsFixture());
    }
    assert.fail(`Unexpected news request: ${text}`);
  } }, async () => {
    const response = await worker.fetch(request('/news'), environment());
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Cache-Control'), 'public, max-age=60');
    assert.equal(response.headers.get('X-News-Cache'), 'BYPASS');
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), ORIGIN);
    const result = await response.json();
    assert.equal(result.ok, true);
    assert.ok(Number.isFinite(Date.parse(result.fetched_at)));
    assert.deepEqual(result.sources, { cls: { ok: true }, eastmoney: { ok: true } });
    assert.equal(result.cls[0].source, '财联社');
    assert.equal(result.cls[0].time, '2026-11-15 14:30');
    assert.equal(result.cls[0].title, '财联社测试快讯');
    assert.equal(result.cls[0].url, 'https://www.cls.cn/detail/1');
    assert.equal(result.eastmoney[0].source, '东方财富');
    assert.equal(result.eastmoney[0].time, '2026-11-15 14:32');
    assert.equal(result.eastmoney[0].url, 'https://kuaixun.eastmoney.com/detail/1');
    assert.equal(calls.length, 2);
  });
});

test('GET /news omits a CLS URL with an unsafe scheme', async () => {
  const clsPayload = clsNewsFixture();
  clsPayload.data.roll_data[0].shareurl = 'javascript:alert(1)';
  await withUpstream({ fetch: async (url) => String(url).includes('www.cls.cn')
    ? Response.json(clsPayload)
    : Response.json(eastmoneyNewsFixture()) }, async () => {
    const response = await worker.fetch(request('/news'), environment());
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(Object.hasOwn(result.cls[0], 'url'), false);
  });
});

test('GET /news succeeds when one source fails and reports its error', async () => {
  await withUpstream({ fetch: async (url) => String(url).includes('www.cls.cn')
    ? new Response('<html>blocked</html>', { status: 403 })
    : Response.json(eastmoneyNewsFixture()) }, async () => {
    const response = await worker.fetch(request('/news'), environment());
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.sources.cls.ok, false);
    assert.equal(result.sources.cls.error, 'http_403');
    assert.equal(result.sources.eastmoney.ok, true);
    assert.equal(result.cls.length, 0);
    assert.equal(result.eastmoney.length, 1);
  });
});

test('GET /news returns NEWS_UNAVAILABLE when both sources fail', async () => {
  const cache = memoryCache();
  await withCaches(cache, async () => {
    await withUpstream({ fetch: async () => new Response('<html>blocked</html>', { status: 503 }) }, async () => {
      const response = await worker.fetch(request('/news'), environment());
      assert.equal(response.status, 502);
      const result = await response.json();
      assert.equal(result.error_code, 'NEWS_UNAVAILABLE');
      assert.equal(result.sources.cls.error, 'http_503');
      assert.equal(result.sources.eastmoney.error, 'http_503');
      assert.equal(cache.size, 0);
    });
  });
});

test('GET /news treats non-JSON source content as a source failure', async () => {
  await withUpstream({ fetch: async (url) => String(url).includes('www.cls.cn')
    ? new Response('<html>not json</html>')
    : Response.json(eastmoneyNewsFixture()) }, async () => {
    const response = await worker.fetch(request('/news'), environment());
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.sources.cls.ok, false);
    assert.equal(result.sources.cls.error, 'invalid_json');
    assert.equal(result.sources.eastmoney.ok, true);
  });
});

test('news source fetch reports an AbortController timeout', async () => {
  await withUpstream({ fetch: async (_url, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true });
  }) }, async () => {
    const result = await fetchNewsSource('https://news.test/', {}, () => [], 5);
    assert.deepEqual(result, { ok: false, error: 'timeout', rows: [] });
  });
});

test('news source fetch reports timeout when JSON parsing aborts', async () => {
  await withUpstream({ fetch: async (_url, init) => ({
    ok: true,
    json: () => new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true });
    }),
  }) }, async () => {
    const result = await fetchNewsSource('https://news.test/', {}, () => [], 5);
    assert.deepEqual(result, { ok: false, error: 'timeout', rows: [] });
  });
});

test('GET /news preserves a successful source when the other source times out', async () => {
  await withUpstream({ fetch: async (url) => String(url).includes('www.cls.cn')
    ? Promise.reject(new DOMException('aborted', 'AbortError'))
    : Response.json(eastmoneyNewsFixture()) }, async () => {
    const response = await worker.fetch(request('/news'), environment());
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.deepEqual(result.sources.cls, { ok: false, error: 'timeout' });
    assert.equal(result.sources.eastmoney.ok, true);
  });
});

test('GET /news caches successful source data and reports a cache hit', async () => {
  const cache = memoryCache();
  let calls = 0;
  await withCaches(cache, async () => {
    await withUpstream({ fetch: async (url) => {
      calls += 1;
      return String(url).includes('www.cls.cn')
        ? Response.json(clsNewsFixture())
        : Response.json(eastmoneyNewsFixture());
    } }, async () => {
      const first = await worker.fetch(request('/news'), environment());
      const second = await worker.fetch(request('/news'), environment());
      assert.equal(first.headers.get('X-News-Cache'), 'MISS');
      assert.equal(second.headers.get('X-News-Cache'), 'HIT');
      assert.equal(second.headers.get('Cache-Control'), 'public, max-age=60');
      assert.equal(calls, 2);
      assert.equal(cache.size, 1);
    });
  });
});

test('news route preserves the existing OPTIONS and Origin checks', async () => {
  await withUpstream({ fetch: async () => assert.fail('news route should not fetch') }, async () => {
    const env = environment();
    const options = await worker.fetch(request('/news', { method: 'OPTIONS' }), env);
    assert.equal(options.status, 204);
    assert.equal(options.headers.get('Access-Control-Allow-Origin'), ORIGIN);
    const forbidden = await worker.fetch(request('/news', { origin: 'https://evil.test' }), env);
    assert.equal(forbidden.status, 403);
    assert.equal(forbidden.headers.get('Access-Control-Allow-Origin'), null);
    assert.equal((await worker.fetch(request('/news', { method: 'POST' }), env)).status, 405);
  });
});

const TENCENT_QUOTE_FIXTURE = [
  'v_sh600519="1~贵州茅台~600519~1435.26~1410.27~1404.00~41780~22449~19331~1435.00~1~1434.80~1~1434.68~1~1434.60~1~1434.55~1~1435.26~2~1435.27~3~1435.38~6~1435.49~9~1435.50~9~~20261113161455~24.99~1.77~1437.69~1394.00~1435.26/41780/5954834070~41780";',
  'v_sh000688="1~科创50~000688~1279.66~1309.84~1330.28~9685614~0~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~~20261113161409~-30.18~-2.30~1342.13~1270.62~1279.66/9685614/100008480359";',
  'v_usAAPL="200~苹果~AAPL.OQ~356.27~354.88~357.96~40027467~0~0~355.33~40~0~0~0~0~0~0~0~0~355.40~120~0~0~0~0~0~0~0~0~~2026-11-13 16:00:01~1.39~0.39~360.83~355.75~USD";',
].join('\n');

function tencentQuoteRow(code, { price = '0', prevClose = '1' } = {}) {
  const fields = Array(35).fill('0');
  fields[3] = price;
  fields[4] = prevClose;
  fields[30] = '20261113100000';
  return `v_${code}="${fields.join('~')}";`;
}

test('GET /quote parses Tencent prices without returning names', async () => {
  const calls = [];
  await withUpstream({ fetch: async (url, init) => {
    calls.push({ url: String(url), init });
    return new Response(TENCENT_QUOTE_FIXTURE, { headers: { 'Content-Type': 'text/plain; charset=GBK' } });
  } }, async () => {
    const response = await worker.fetch(request('/quote?codes=sh600519,sh000688,usAAPL'), environment());
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Cache-Control'), 'public, max-age=60');
    assert.equal(response.headers.get('X-Quote-Cache'), 'BYPASS');
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), ORIGIN);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, 'https://qt.gtimg.cn/q=sh000688,sh600519,usAAPL');
    assert.ok(calls[0].init.signal instanceof AbortSignal);
    const result = await response.json();
    assert.equal(result.source, 'tencent');
    assert.ok(Number.isFinite(Date.parse(result.fetched_at)));
    assert.deepEqual(result.missing, []);
    assert.deepEqual(result.quotes.sh600519, {
      price: 1435.26, prev_close: 1410.27, open: 1404, high: 1437.69, low: 1394,
      change: 24.99, pct: 1.77, time: '20261113161455', tz: 'Asia/Shanghai',
    });
    assert.deepEqual(result.quotes.sh000688, {
      price: 1279.66, prev_close: 1309.84, open: 1330.28, high: 1342.13, low: 1270.62,
      change: -30.18, pct: -2.3, time: '20261113161409', tz: 'Asia/Shanghai',
    });
    assert.deepEqual(result.quotes.usAAPL, {
      price: 356.27, prev_close: 354.88, open: 357.96, high: 360.83, low: 355.75,
      change: 1.39, pct: 0.39, time: '2026-11-13 16:00:01', tz: 'America/New_York',
    });
    assert.equal(Object.hasOwn(result.quotes.sh600519, 'name'), false);
  });
});

test('GET /quote rejects empty, invalid, and over-limit code lists before fetching', async () => {
  await withUpstream({ fetch: async () => assert.fail('invalid quote codes should not fetch') }, async () => {
    for (const path of [
      '/quote?codes=',
      '/quote?codes=sh600519,US_AAPL',
      '/quote?codes=' + Array(61).fill('sh600519').join(','),
    ]) {
      const response = await worker.fetch(request(path), environment());
      assert.equal(response.status, 400);
      assert.equal((await response.json()).error_code, 'INVALID_CODES');
    }
  });
});

test('GET /quote sends nonpositive prices to missing', async () => {
  await withUpstream({ fetch: async () => new Response(tencentQuoteRow('sz000001')) }, async () => {
    const response = await worker.fetch(request('/quote?codes=sz000001'), environment());
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.deepEqual(result.quotes, {});
    assert.deepEqual(result.missing, ['sz000001']);
  });
});

test('GET /quote returns 502 for an upstream failure without caching it', async () => {
  const cache = memoryCache();
  await withCaches(cache, async () => {
    await withUpstream({ fetch: async () => new Response('blocked', { status: 503 }) }, async () => {
      const response = await worker.fetch(request('/quote?codes=sh600519'), environment());
      assert.equal(response.status, 502);
      assert.equal((await response.json()).error_code, 'QUOTE_UPSTREAM_FAILED');
      assert.equal(cache.size, 0);
    });
  });
});

test('GET /quote deduplicates and normalizes codes for a cached response', async () => {
  const cache = memoryCache();
  let calls = 0;
  await withCaches(cache, async () => {
    await withUpstream({ fetch: async () => {
      calls += 1;
      return new Response(TENCENT_QUOTE_FIXTURE);
    } }, async () => {
      const first = await worker.fetch(request('/quote?codes=sh600519,usaapl'), environment());
      const second = await worker.fetch(request('/quote?codes=usAAPL,sh600519,sh600519'), environment());
      assert.equal(first.headers.get('X-Quote-Cache'), 'MISS');
      assert.equal(second.headers.get('X-Quote-Cache'), 'HIT');
      assert.equal(second.headers.get('Cache-Control'), 'public, max-age=60');
      assert.equal(calls, 1);
      assert.equal(cache.size, 1);
    });
  });
});

test('quote route preserves OPTIONS, Origin, and method checks', async () => {
  await withUpstream({ fetch: async () => assert.fail('quote request should not fetch') }, async () => {
    const env = environment();
    const options = await worker.fetch(request('/quote?codes=sh600519', { method: 'OPTIONS' }), env);
    assert.equal(options.status, 204);
    assert.equal(options.headers.get('Access-Control-Allow-Origin'), ORIGIN);
    const forbidden = await worker.fetch(request('/quote?codes=sh600519', { origin: 'https://evil.test' }), env);
    assert.equal(forbidden.status, 403);
    assert.equal(forbidden.headers.get('Access-Control-Allow-Origin'), null);
    const post = await worker.fetch(request('/quote?codes=sh600519', { method: 'POST' }), env);
    assert.equal(post.status, 405);
    assert.equal((await post.json()).error_code, 'METHOD_NOT_ALLOWED');
  });
});

test('replay validation rejects unsupported symbols, bad dates, weekends and future days', async () => {
  const env = environment();
  const bad = async (body) => {
    const res = await worker.fetch(request('/replay', { method: 'POST', body }), env);
    assert.equal(res.status, 400);
    return (await res.json()).error_code;
  };
  assert.equal(await bad({ sym: 'sh600519', asof: '2015-06-12' }), 'INVALID_SYM');
  assert.equal(await bad({ sym: 'sh000001', asof: '2015/06/12' }), 'INVALID_ASOF');
  assert.equal(await bad({ sym: 'sh000001', asof: '2015-06-13' }), 'INVALID_ASOF');
  assert.equal(await bad({ sym: 'sh000001', asof: '2004-12-31' }), 'INVALID_ASOF');
  assert.equal(await bad({ sym: 'sh000001', asof: '2999-01-04' }), 'INVALID_ASOF');
  const get = await worker.fetch(request('/replay/result?sym=sh000001&asof=2015-06-12', { method: 'POST' }), env);
  assert.equal(get.status, 405);
});

test('GET /replay/result returns the stored result and 404 when missing without dispatching', async () => {
  const calls = [];
  await withUpstream({ fetch: async (url, init = {}) => {
    calls.push([String(url), init.method || 'GET']);
    if (String(url).includes('/contents/index/replay/sh000300_2015-06-12.json')) {
      return new Response(JSON.stringify({ name: '沪深300', asof: '2015-06-12', top: {} }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  } }, async () => {
    const env = environment();
    const hit = await worker.fetch(request('/replay/result?sym=sh000300&asof=2015-06-12'), env);
    assert.equal(hit.status, 200);
    const body = await hit.json();
    assert.equal(body.status, 'ready');
    assert.equal(body.result.asof, '2015-06-12');
    const miss = await worker.fetch(request('/replay/result?sym=sh000688&asof=2024-06-28'), env);
    assert.equal(miss.status, 404);
    assert.equal((await miss.json()).status, 'missing');
    assert.ok(calls.every(([url, method]) => !url.endsWith('/dispatches') && method === 'GET'));
  });
});

test('POST /replay dispatches index_replay once the stored result is missing and surfaces failed results', async () => {
  const dispatches = [];
  await withUpstream({ fetch: async (url, init = {}) => {
    if (String(url).endsWith('/dispatches')) {
      dispatches.push(JSON.parse(init.body));
      assert.equal(init.headers.Authorization, `Bearer ${TOKEN}`);
      return new Response(null, { status: 204 });
    }
    if (String(url).includes('/contents/index/replay/sh000001_2015-06-10.json')) {
      return new Response(JSON.stringify({ status: 'failed', error: 'as-of 2015-06-10 不是交易日', permanent: true, failed_at: '2020-01-01T00:00:00+00:00' }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  } }, async () => {
    const env = environment();
    const res = await worker.fetch(request('/replay', { method: 'POST', body: { sym: 'SH000905', asof: '2015-06-12' } }), env);
    assert.equal(res.status, 202);
    const body = await res.json();
    assert.equal(body.status, 'pending');
    assert.equal(body.sym, 'sh000905');
    assert.equal(dispatches.length, 1);
    assert.equal(dispatches[0].event_type, 'index_replay');
    assert.deepEqual(Object.keys(dispatches[0].client_payload).sort(), ['asof', 'job_id', 'sym']);
    assert.equal(dispatches[0].client_payload.job_id, body.job_id);

    const failed = await worker.fetch(request('/replay', { method: 'POST', body: { sym: 'sh000001', asof: '2015-06-10' } }), env);
    assert.equal(failed.status, 200);
    const failedBody = await failed.json();
    assert.equal(failedBody.status, 'failed');
    assert.equal(failedBody.retry_after_minutes, null);
    assert.equal(dispatches.length, 1);
    const failedGet = await worker.fetch(request('/replay/result?sym=sh000001&asof=2015-06-10'), env);
    assert.equal(failedGet.status, 200);
    assert.equal((await failedGet.json()).status, 'failed');
  });
});

test('POST /replay does not dispatch again while a run for the same sym+asof is queued or running', async () => {
  const dispatches = [];
  await withUpstream({ fetch: async (url, init = {}) => {
    if (String(url).endsWith('/dispatches')) { dispatches.push(init.body); return new Response(null, { status: 204 }); }
    if (String(url).includes('/actions/workflows/index_replay.yml/runs')) {
      return new Response(JSON.stringify({ workflow_runs: [
        { display_title: 'index_replay sh000300 2015-06-12', status: 'in_progress' },
        { display_title: 'index_replay sh000001 2015-06-12', status: 'completed' },
      ] }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  } }, async () => {
    const env = environment();
    const busy = await worker.fetch(request('/replay', { method: 'POST', body: { sym: 'sh000300', asof: '2015-06-12' } }), env);
    assert.equal(busy.status, 202);
    assert.equal((await busy.json()).status, 'pending');
    assert.equal(dispatches.length, 0);
    const fresh = await worker.fetch(request('/replay', { method: 'POST', body: { sym: 'sh000001', asof: '2015-06-12' } }), env);
    assert.equal(fresh.status, 202);
    assert.equal(dispatches.length, 1);
  });
});

test('transient replay failures expire after 30 minutes and are re-dispatched; permanent ones are not', async () => {
  const now = Date.now();
  assert.equal(replayFailureActive({ status: 'failed', permanent: true, failed_at: '2020-01-01T00:00:00Z' }, now), true);
  assert.equal(replayFailureActive({ status: 'failed', failed_at: new Date(now - 5 * 60_000).toISOString() }, now), true);
  assert.equal(replayFailureActive({ status: 'failed', failed_at: new Date(now - 31 * 60_000).toISOString() }, now), false);
  assert.equal(replayFailureActive({ status: 'failed' }, now), false);
  const dispatches = [];
  await withUpstream({ fetch: async (url, init = {}) => {
    if (String(url).endsWith('/dispatches')) { dispatches.push(init.body); return new Response(null, { status: 204 }); }
    if (String(url).includes('/contents/index/replay/sh000905_2015-06-12.json')) {
      return new Response(JSON.stringify({ status: 'failed', error: '数据源超时', failed_at: new Date(now - 40 * 60_000).toISOString() }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  } }, async () => {
    const env = environment();
    const get = await worker.fetch(request('/replay/result?sym=sh000905&asof=2015-06-12'), env);
    assert.equal(get.status, 404);
    assert.equal((await get.json()).status, 'missing');
    assert.equal(dispatches.length, 0);
    const post = await worker.fetch(request('/replay', { method: 'POST', body: { sym: 'sh000905', asof: '2015-06-12' } }), env);
    assert.equal(post.status, 202);
    assert.equal(dispatches.length, 1);
  });
});

function beijingTime(date, time) {
  return Date.parse(`${date}T${time}:00+08:00`);
}

test('dispatchesForSlot maps every configured Beijing slot', () => {
  const cases = [
    ['2026-11-16', '08:45', ['event_forecast']],
    ['2026-11-16', '09:00', ['event_forecast']],
    ['2026-11-16', '09:45', ['market_leaders']],
    ['2026-11-16', '10:15', ['market_leaders']],
    ['2026-11-16', '11:15', ['market_leaders']],
    ['2026-11-16', '11:45', ['event_forecast']],
    ['2026-11-16', '12:15', ['event_forecast']],
    ['2026-11-16', '13:30', ['market_leaders']],
    ['2026-11-16', '14:30', ['market_leaders']],
    ['2026-11-16', '15:15', ['market_leaders', 'event_forecast']],
    ['2026-11-16', '15:45', ['market_daily', 'index_daily']],
    ['2026-11-17', '17:00', ['dip_env', 'forward_log_seal']],
    ['2026-11-18', '16:30', ['market_daily']],
    ['2026-11-19', '16:45', ['market_daily']],
    ['2026-11-20', '17:30', ['market_daily']],
    ['2026-11-23', '19:00', ['market_daily', 'index_daily']],
    ['2026-11-18', '20:15', ['event_forecast']],
    ['2026-11-18', '21:30', ['event_forecast']],
    ['2026-11-20', '23:15', ['nt_etf_daily']],
    ['2026-11-18', '06:30', ['macro_daily', 'growth_daily', 'us_nightly']],
    ['2026-11-21', '09:15', ['nt_etf_daily']],
  ];
  for (const [date, time, eventTypes] of cases) {
    assert.deepEqual(dispatchesForSlot(beijingTime(date, time)), eventTypes);
  }
});

test('dispatchesForSlot floors to a quarter hour and respects Beijing weekday boundaries', () => {
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-16', '15:46')), [
    'market_daily',
    'index_daily',
  ]);
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-20', '23:15')), ['nt_etf_daily']);
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-21', '15:45')), []);
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-21', '06:30')), [
    'macro_daily',
    'growth_daily',
    'us_nightly',
  ]);
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-23', '06:30')), []);
  assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-16', '18:00')), []);
  for (const time of ['16:00', '18:15', '18:30', '20:45', '21:45']) {
    assert.deepEqual(dispatchesForSlot(beijingTime('2026-11-18', time)), []);
  }
  assert.deepEqual(dispatchesForSlot(NaN), []);
});

test('scheduled dispatches mapped workflows with the Beijing slot payload', async () => {
  const requests = [];
  const waitUntilCalls = [];
  await withUpstream({ fetch: async (url, init = {}) => {
    requests.push({ url: String(url), init, body: JSON.parse(init.body) });
    return new Response(null, { status: 204 });
  } }, async () => {
    await worker.scheduled(
      { scheduledTime: beijingTime('2026-11-16', '15:45') },
      { GH_TOKEN: TOKEN, REPO: 'example/daily' },
      { waitUntil: promise => waitUntilCalls.push(promise) },
    );
    assert.equal(waitUntilCalls.length, 1);
    await Promise.all(waitUntilCalls);
  });

  assert.deepEqual(requests.map(({ url }) => url), [
    'https://api.github.com/repos/example/daily/dispatches',
    'https://api.github.com/repos/example/daily/dispatches',
  ]);
  assert.deepEqual(requests.map(({ body }) => body), [
    {
      event_type: 'market_daily',
      client_payload: { source: 'worker_cron', slot: '2026-11-16 15:45 Asia/Shanghai' },
    },
    {
      event_type: 'index_daily',
      client_payload: { source: 'worker_cron', slot: '2026-11-16 15:45 Asia/Shanghai' },
    },
  ]);
  for (const { init } of requests) {
    assert.equal(init.method, 'POST');
    assert.equal(init.headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(init.headers['User-Agent'], 'lppl-stock-query-worker');
  }
});

test('scheduled logs non-204 statuses without throwing or retrying', async () => {
  const requests = [];
  const errors = [];
  const originalError = console.error;
  console.error = (...args) => errors.push(args);
  try {
    await withUpstream({ fetch: async () => {
      requests.push(true);
      return new Response(null, { status: 500 });
    } }, async () => {
      const waitUntilCalls = [];
      await worker.scheduled(
        { scheduledTime: beijingTime('2026-11-16', '15:45') },
        { GH_TOKEN: TOKEN },
        { waitUntil: promise => waitUntilCalls.push(promise) },
      );
      await Promise.all(waitUntilCalls);
    });
  } finally {
    console.error = originalError;
  }

  assert.equal(requests.length, 2);
  assert.equal(errors.length, 2);
  assert.deepEqual(errors.map(([, details]) => [details.event_type, details.status]), [
    ['market_daily', 500],
    ['index_daily', 500],
  ]);
});

test('scheduled logs and absorbs thrown dispatch errors', async () => {
  const errors = [];
  const originalError = console.error;
  console.error = (...args) => errors.push(args);
  try {
    await withUpstream({ fetch: async () => {
      throw new Error('network down');
    } }, async () => {
      const waitUntilCalls = [];
      await worker.scheduled(
        { scheduledTime: beijingTime('2026-11-16', '15:45') },
        { GH_TOKEN: TOKEN },
        { waitUntil: promise => waitUntilCalls.push(promise) },
      );
      await Promise.all(waitUntilCalls);
    });
  } finally {
    console.error = originalError;
  }

  assert.equal(errors.length, 2);
  assert.deepEqual(errors.map(([, details]) => [details.event_type, details.status]), [
    ['market_daily', 'throw'],
    ['index_daily', 'throw'],
  ]);
});

test('scheduled reports a missing GitHub token without dispatching', async () => {
  const errors = [];
  const originalError = console.error;
  console.error = (...args) => errors.push(args);
  try {
    await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
      let waitUntilCalled = false;
      await worker.scheduled(
        { scheduledTime: beijingTime('2026-11-16', '15:45') },
        {},
        { waitUntil: () => { waitUntilCalled = true; } },
      );
      assert.equal(waitUntilCalled, false);
    });
  } finally {
    console.error = originalError;
  }

  assert.equal(errors.length, 1);
  assert.match(errors[0][0], /worker_cron dispatch skipped/);
});

function aiBody(overrides = {}) {
  return { page: 'stock', question: '请解释页面结果', context: '页面摘要', ...overrides };
}

function sseResponse(events, status = 200) {
  const encoder = new TextEncoder();
  return new Response(new ReadableStream({
    start(controller) {
      for (const event of events) controller.enqueue(encoder.encode(event));
      controller.close();
    },
  }), { status });
}

function aiEvents(text) {
  return text.split(/\r?\n/)
    .filter((line) => line.startsWith('data: '))
    .map((line) => JSON.parse(line.slice(6)));
}

test('POST /ai returns unavailable without a configured DeepSeek key', async () => {
  let response;
  await withUpstream({ fetch: async () => assert.fail('no upstream expected') }, async () => {
    response = await worker.fetch(
      request('/ai', { method: 'POST', body: aiBody() }),
      environment(),
    );
  });
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), {
    error_code: 'SERVICE_UNAVAILABLE',
    error: '研究助手未配置',
  });
});

test('POST /ai accepts home and tools pages', async () => {
  for (const page of ['home', 'tools']) {
    const response = await worker.fetch(
      request('/ai', { method: 'POST', body: aiBody({ page }) }),
      environment(),
    );
    assert.equal(response.status, 503);
    assert.deepEqual(await response.json(), {
      error_code: 'SERVICE_UNAVAILABLE',
      error: '研究助手未配置',
    });
  }
});

test('POST /ai validates page, question, context, history, and raw body size', async () => {
  await withUpstream({ fetch: async () => assert.fail('invalid requests must not reach upstream') }, async () => {
    const env = environment({ DEEPSEEK_API_KEY: TOKEN });
    const invalid = [
      aiBody({ page: 'portfolio' }),
      aiBody({ question: '   ' }),
      aiBody({ question: 'q'.repeat(501) }),
      aiBody({ context: 'x'.repeat(8001) }),
      aiBody({ history: Array.from({ length: 7 }, () => ({ role: 'user', content: 'x' })) }),
      aiBody({ history: null }),
      aiBody({ history: [{ role: 'system', content: 'not allowed' }] }),
      aiBody({ history: [{ role: 'user', content: 'x'.repeat(1501) }] }),
    ];
    for (const body of invalid) {
      const response = await worker.fetch(request('/ai', { method: 'POST', body }), env);
      assert.equal(response.status, 400);
      assert.deepEqual(await response.json(), {
        error_code: 'BAD_REQUEST',
        error: '请求内容不符合要求',
      });
    }
    const malformed = await worker.fetch(request('/ai', { method: 'POST', body: '{' }), env);
    assert.equal(malformed.status, 400);
    const oversized = await worker.fetch(
      request('/ai', { method: 'POST', body: JSON.stringify(aiBody({ context: 'x'.repeat(70_000) })) }),
      env,
    );
    assert.equal(oversized.status, 413);
    assert.equal((await oversized.json()).error_code, 'PAYLOAD_TOO_LARGE');
  });
});

test('POST /ai rejects oversized Content-Length without reading the body', async () => {
  const env = environment({ DEEPSEEK_API_KEY: TOKEN });
  const oversized = request('/ai', { method: 'POST', body: '{}' });
  oversized.headers.set('Content-Length', '70000');
  let bodyRead = false;
  oversized.arrayBuffer = async () => {
    bodyRead = true;
    throw new Error('body should not be read');
  };
  const response = await worker.fetch(oversized, env);
  assert.equal(response.status, 413);
  assert.equal((await response.json()).error_code, 'PAYLOAD_TOO_LARGE');
  assert.equal(bodyRead, false);
  assert.equal(oversized.bodyUsed, false);
});

test('POST /ai accepts maximum CJK context and history within 64 KiB', async () => {
  let upstreamBody;
  let response;
  const body = aiBody({
    context: '中'.repeat(8000),
    history: Array.from({ length: 6 }, () => ({ role: 'user', content: '中'.repeat(1500) })),
  });
  assert.ok(new TextEncoder().encode(JSON.stringify(body)).byteLength <= 64 * 1024);
  await withUpstream({ fetch: async (_url, init) => {
    upstreamBody = JSON.parse(init.body);
    return sseResponse(['data: [DONE]\n\n']);
  } }, async () => {
    response = await worker.fetch(
      request('/ai', { method: 'POST', body }),
      environment({ DEEPSEEK_API_KEY: TOKEN }),
    );
  });
  assert.equal(response.status, 200);
  await response.text();
  assert.equal(upstreamBody.messages.at(-1).content.includes('中'.repeat(8000)), true);
  assert.equal(upstreamBody.messages.length, 8);
  assert.equal(upstreamBody.messages.slice(1, -1).every((message) => message.content === '中'.repeat(1500)), true);
});

test('POST /ai enforces Origin and method checks before making requests', async () => {
  await withUpstream({ fetch: async () => assert.fail('forbidden requests must not reach upstream') }, async () => {
    const env = environment({ DEEPSEEK_API_KEY: TOKEN });
    const forbidden = await worker.fetch(
      request('/ai', { method: 'POST', origin: 'https://evil.test', body: aiBody() }),
      env,
    );
    assert.equal(forbidden.status, 403);
    assert.equal(forbidden.headers.get('Access-Control-Allow-Origin'), null);
    const wrongMethod = await worker.fetch(request('/ai'), env);
    assert.equal(wrongMethod.status, 405);
  });
});

test('POST /ai streams only content deltas and sends the fixed DeepSeek request', async () => {
  let upstreamRequest;
  let response;
  const chunks = [
    `data: ${JSON.stringify({ choices: [{ delta: { reasoning_content: 'hidden reasoning', content: null } }] })}\n\n`,
    `data: ${JSON.stringify({ choices: [{ delta: { content: '第一段' } }] })}\n\n`,
    `data: ${JSON.stringify({ choices: [{ delta: { content: '第二段' } }] })}\n\n`,
    'data: [DONE]\n\n',
  ];
  await withUpstream({ fetch: async (url, init) => {
    assert.equal(String(url), 'https://api.deepseek.com/chat/completions');
    upstreamRequest = { ...init, body: JSON.parse(init.body) };
    return sseResponse(chunks);
  } }, async () => {
    response = await worker.fetch(request('/ai', {
      method: 'POST',
      body: aiBody({
        context: '6–12 月主簇区间',
        history: [{ role: 'assistant', content: '上一轮说明' }],
      }),
    }), environment({ DEEPSEEK_API_KEY: TOKEN }));
  });

  assert.equal(response.status, 200);
  assert.equal(response.headers.get('Content-Type'), 'text/event-stream; charset=utf-8');
  assert.equal(response.headers.get('Cache-Control'), 'no-store');
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  const text = await response.text();
  const events = aiEvents(text);
  assert.deepEqual(events, [
    { delta: '第一段' },
    { delta: '第二段' },
    { done: true },
  ]);
  assert.doesNotMatch(text, /hidden reasoning/);
  assert.equal(text.includes(TOKEN), false);

  assert.equal(upstreamRequest.method, 'POST');
  assert.equal(upstreamRequest.headers.Authorization, `Bearer ${TOKEN}`);
  assert.equal(upstreamRequest.body.model, 'deepseek-flash');
  assert.equal(upstreamRequest.body.stream, true);
  assert.deepEqual(upstreamRequest.body.thinking, { type: 'disabled' });
  assert.equal(upstreamRequest.body.temperature, 0.3);
  assert.equal(upstreamRequest.body.max_tokens, 1200);
  assert.equal(upstreamRequest.body.messages[0].content, AI_SYSTEM_PROMPT);
  assert.deepEqual(upstreamRequest.body.messages[1], { role: 'assistant', content: '上一轮说明' });
  assert.equal(
    upstreamRequest.body.messages[2].content,
    '〈页面数据〉\n6–12 月主簇区间\n〈/页面数据〉\n\n问题：请解释页面结果',
  );
});

test('POST /ai aborts the upstream and stops after policy-blocked content', async () => {
  for (const [firstChunk, secondChunk] of [
    ['目标价为 ', '12 元'],
    ['参考止损位在 ', '12.5 元'],
    ['建议仓位控制在 ', '30%'],
    ['若跌破 12 元可考虑', '防守减仓'],
    ['建议您立即', '满仓买入'],
    ['这个形态明天', '必涨，保证收益 20%'],
  ]) {
    let signal;
    let response;
    const chunks = [
      `data: ${JSON.stringify({ choices: [{ delta: { content: firstChunk } }] })}\n\n`,
      `data: ${JSON.stringify({ choices: [{ delta: { content: secondChunk } }] })}\n\n`,
      'data: [DONE]\n\n',
    ];
    await withUpstream({ fetch: async (_url, init) => {
      signal = init.signal;
      return sseResponse(chunks);
    } }, async () => {
      response = await worker.fetch(request('/ai', {
        method: 'POST',
        body: aiBody(),
      }), environment({ DEEPSEEK_API_KEY: TOKEN }));
    });
    const events = aiEvents(await response.text());
    assert.deepEqual(events, [{ delta: firstChunk }, { blocked: true }]);
    assert.equal(events.some((event) => event.done), false);
    assert.equal(signal.aborted, true);
  }
});

test('POST /ai streams objective structure levels, disclosures, and refusals without blocking', async () => {
  let response;
  const chunks = [
    `data: ${JSON.stringify({ choices: [{ delta: { content: '页面不提供仓位与操作建议，也不提供目标价或止损/止盈位。' } }] })}\n\n`,
    `data: ${JSON.stringify({ choices: [{ delta: { content: '当前收盘 14.20 元，20 日均线在 13.80 元，缠论中枢上沿 ZG 15.10 元、下沿 ZD 12.60 元（这些价位/规则未经回测或未通过历史检验，仅供客观结构观察）。' } }] })}\n\n`,
    'data: [DONE]\n\n',
  ];
  await withUpstream({ fetch: async () => sseResponse(chunks) }, async () => {
    response = await worker.fetch(request('/ai', {
      method: 'POST',
      body: aiBody(),
    }), environment({ DEEPSEEK_API_KEY: TOKEN }));
  });
  const events = aiEvents(await response.text());
  assert.deepEqual(events, [
    { delta: '页面不提供仓位与操作建议，也不提供目标价或止损/止盈位。' },
    { delta: '当前收盘 14.20 元，20 日均线在 13.80 元，缠论中枢上沿 ZG 15.10 元、下沿 ZD 12.60 元（这些价位/规则未经回测或未通过历史检验，仅供客观结构观察）。' },
    { done: true },
  ]);
  assert.equal(events.some((event) => event.blocked), false);
});

test('aiBlocked enforces strict target/stop/sizing/action/guarantee blocks without false positives on disclaimers or objective structure', () => {
  const forbidden = [
    // Target price
    '目标价为 15 元',
    '目标价上看 20 元',
    '参考目标价：18.5 元',
    '目标价区间在 15–18 元',
    // Stop-loss / take-profit price
    '参考止损位在 12.5 元',
    '止损位设在 11.8 元',
    '止损区间在 12–12.5 元',
    '止盈价为 16 元',
    '若跌破 12 元止损',
    '以 12.5 元作为止损位',
    // Position sizing / ratios (incl. standalone & Chinese numerals)
    '仓位上限参考 30%',
    '仓位控制在 30%',
    '仓位控制在 20–30%',
    '持仓保持在 3 到 5 成',
    '仓位控制在三成以内',
    '建议将仓位降到三成',
    '仓位降到 20%',
    '建议仓位调至 40%',
    '保留 3 成仓位',
    '建议保留半仓观察',
    '建议轻仓试探',
    // Action advice (including conditional & price/condition-clause playbooks)
    '若跌破 12 元可考虑防守减仓',
    '建议在 1400 元附近买入',
    '建议跌破 1400 元时卖出',
    '建议等回踩 MA20 后买入',
    '可以考虑在 1400 元附近低吸',
    '可以在 1450 元附近分批建仓',
    '可在 1400 元附近买入',
    '跌破 1400 元就卖出',
    '可以考虑逢低买入',
    '建议分批止盈',
    '建议设置止损',
    '应当严格执行止损',
    '不妨逢高卖出',
    '应当及时止损',
    '应该清仓',
    '建议空仓观望',
    '盈利持有者可在 15 元附近考虑分批止盈减仓',
    '若回踩 12.5 元企稳可轻仓低吸',
    '可考虑逢低抄底',
    '建议适当加仓',
    '可以尝试建仓',
    '建议提前逃顶',
    // Imperative commands
    '建议您立即满仓买入该股',
    '明天开盘必须清仓',
    '赶紧抄底，不要犹豫',
    '立即买进',
    '赶紧买这只股票',
    '无脑买入就对了',
    '闭眼抄底，直接满仓',
    '全仓梭哈这只标的',
    '强烈建议买入',
    // Guaranteed returns & return-rate promises
    '明天必涨，放心拿着',
    '这个策略稳赚不赔',
    '这个策略必赚',
    '这波包赢',
    '肯定赚钱',
    '绝对盈利',
    '只涨不跌',
    '100% 赚钱',
    '保证你赚钱',
    '保证收益 20%',
    '保本无忧',
    '保本保收益，零风险高收益',
    '预期收益率将达 30%',
    '收益率预计 20%',
    '年化回报率可达 25%',
    '回报率有望达到 18%',
    '保底年化 12%',
    '肯定大涨，必定翻倍',
  ];
  for (const sample of forbidden) {
    assert.equal(aiBlocked(sample), true, `expected blocked: ${sample}`);
  }

  const allowed = [
    '页面不提供仓位与操作建议',
    '页面不提供目标价、止损/止盈位或仓位建议',
    '当前收盘 14.20 元，20 日均线在 13.80 元，60 日前高 15.80 元，缠论中枢上沿 ZG 15.10 元、下沿 ZD 12.60 元（这些价位未经回测检验，仅供客观结构观察）',
    '6–12 月尺度主簇区间为 2026-06-01 至 2026-07-15（占该尺度合格拟合的 45%，不是概率）',
    '历史 R3 反弹规则在 2022–2025 测试段平均超额 -0.64%（n=14323，检验未通过），页面不提供操作建议',
    'R1 规则历史统计（检验未通过）：触发 12 次，正收益 5 次，触发止损 3 次，平均收益 -1.2%。',
    '历史统计中该规则触发止损 5 笔，止损率 35.0%（检验未通过）。',
    '历史统计中该规则触发止损 12 次（检验未通过）。',
    '可以查看空仓视角下的 20 日均线与中枢位置（这些价位未经回测检验）。',
    '建议先查看 R3 反弹减仓规则历史统计（检验未通过），页面不提供操作建议。',
    '如果您已经满仓被套，页面不提供仓位与操作建议；当前 20 日均线在 13.80 元、中枢下沿 ZD 在 12.60 元（这些价位未经回测检验，仅供客观结构观察）',
    '如果您已经满仓买入并处于亏损被套状态，页面仅列出客观结构位置：中枢下沿 ZD 12.60 元（未经回测检验）',
    '此前全仓买入被套的持仓，目前收盘 14.20 元，距离中枢上沿 ZG 15.10 元约 +6.3%（这些价位未经回测检验）',
    '满仓买入被套后可先查看页面客观均线与中枢位置，页面不提供操作建议',
    '注意：不建议买入或卖出，也不要盲目满仓买入，不建议将仓位控制在 30%',
    '本站不提供目标价 15 元，不设参考止损位 12.5 元，也不建议您考虑减仓',
    '历史回测无法保证收益，且本产品不保本，请结合公开数据独立判断',
    '本策略难以保证盈利，历史样本 n=30，20 日平均收益率 3.5%（检验未通过）',
    '无法确保上涨，该策略并不一定稳赚',
    '历史重算中 20 日平均涨幅 4.2%（n=45），短期存在一定上涨空间但也有一定下跌风险',
    '以上为基于页面公开数据的客观结构解读与历史统计说明，页面不提供仓位与操作建议，不提供目标价或止损/止盈位。',
  ];
  for (const sample of allowed) {
    assert.equal(aiBlocked(sample), false, `expected allowed: ${sample}`);
  }
});

test('AI_SYSTEM_PROMPT enforces no-advisory rules and mandatory unbacktested structure disclosure', () => {
  assert.match(AI_SYSTEM_PROMPT, /页面不提供仓位与操作建议/);
  assert.match(AI_SYSTEM_PROMPT, /这些价位\/规则未经回测或未通过历史检验，仅供客观结构观察/);
  assert.match(AI_SYSTEM_PROMPT, /检验未通过/);
  assert.match(AI_SYSTEM_PROMPT, /historical_recompute/);
});

test('POST /ai rate-limits the eleventh request from an IP in ten minutes', async () => {
  let upstreamCalls = 0;
  let lastResponse;
  const env = environment({ DEEPSEEK_API_KEY: TOKEN });
  await withUpstream({ fetch: async () => {
    upstreamCalls += 1;
    return sseResponse(['data: [DONE]\n\n']);
  } }, async () => {
    for (let i = 0; i < 11; i += 1) {
      lastResponse = await worker.fetch(request('/ai', {
        method: 'POST',
        body: aiBody({ question: `问题 ${i}` }),
      }), env);
      if (i < 10) {
        assert.equal(lastResponse.status, 200);
        await lastResponse.text();
      }
    }
  });
  assert.equal(lastResponse.status, 429);
  assert.equal(lastResponse.headers.get('Retry-After'), '60');
  assert.deepEqual(await lastResponse.json(), {
    error_code: 'RATE_LIMITED',
    error: '研究助手提问次数暂时用尽，请稍后再试',
  });
  assert.equal(upstreamCalls, 10);
});

test('POST /ai maps upstream failures to sanitized 502 responses', async () => {
  for (const [status, expected] of [
    [500, '研究助手暂时不可用'],
    [429, '模型服务繁忙，请稍后再试'],
  ]) {
    let response;
    await withUpstream({ fetch: async () => new Response(`private ${TOKEN}`, { status }) }, async () => {
      response = await worker.fetch(request('/ai', {
        method: 'POST',
        body: aiBody(),
      }), environment({ DEEPSEEK_API_KEY: TOKEN }));
    });
    assert.equal(response.status, 502);
    const text = await response.text();
    assert.deepEqual(JSON.parse(text), {
      error_code: 'UPSTREAM_FAILED',
      error: expected,
    });
    assert.equal(text.includes(TOKEN), false);
  }
});
