import assert from 'node:assert/strict';
import { test, beforeEach } from 'node:test';
import { tsUrl } from './ts-load.mjs';

const names = (list) => list.split(' ').map((n) => `export const ${n} = () => {};`).join('\n');
const ID = '0f8fad5b-d9cb-469f-a165-70867728950e';
const TEAM = '00000000-0000-4000-8000-000000000003';

const errorUrl = await tsUrl('api-error.ts');
const receiptUrl = await tsUrl('write-receipt.ts', { './api-error': errorUrl });
const { receiptTimers, receiptId } = await import(receiptUrl);

globalThis.__cfg = { base: 'http://127.0.0.1:8787', token: 'tok', team: '', owner: 'o' };
const events = [];
globalThis.dispatchEvent = (e) => { events.push(e.type); return true; };
globalThis.document = { cookie: '' };

const transport = await import(await tsUrl('api-transport.ts', {
  './view-session-cache': 'export const viewSessionCache = { purge() {}, clear() {} };',
  './api-error': errorUrl,
  './api-config': `export const cfg = globalThis.__cfg; export const WEB = false; export const logError = () => {};
    export const dataMode = { get: () => 'account' }; export const accountMode = () => true;
    export const shellInvoke = async () => null; export const messageOf = (e) => String(e?.message ?? e);`,
  './credential-scope': `export class ScopedCredentials {
    async personal() { return 'personal-key'; } async forTeam(t) { return 'team-key:' + t; }
    async bind() {} forget() {} }`,
  './account-connect': 'export {};',
  './write-receipt': receiptUrl,
}));

let clock = 0;
const sleeps = [];
receiptTimers.now = () => clock;
receiptTimers.sleep = async (ms) => { sleeps.push(ms); clock += ms; };

const pendingBody = { error: 'graph_write_pending', applied: 'unknown', operation_id: ID,
  operation_status: `/api/graph/operation-status?operation_id=${ID}` };
const pending504 = () => ({ status: 504, body: pendingBody });
const found = (state, extra = {}) => ({ body: { executed: true, found: true, state, applied: state === 'committed' ? true : 'unknown', operation_id: ID, durability: 'not_checked', ...extra } });
const notFound = () => ({ body: { executed: true, found: false, state: 'unknown', applied: 'unknown', durability: 'not_checked' } });

function proxy({ writes, reads, other }) {
  const log = { writes: [], reads: [], other: [] };
  globalThis.fetch = async (url, init) => {
    const req = JSON.parse(init.body);
    assert.equal(String(url), 'http://127.0.0.1:8787/space/proxy');
    let step;
    if (req.path === '/operation-status') { log.reads.push(req); step = reads(log.reads.length); }
    else if (req.method === 'POST') { log.writes.push(req); step = writes(log.writes.length); }
    else { log.other.push(req); step = other ? other(req) : { body: {} }; }
    return new Response(JSON.stringify(step.body ?? {}), { status: step.status ?? 200, headers: { 'content-type': 'application/json' } });
  };
  return log;
}

beforeEach(() => { clock = 0; sleeps.length = 0; events.length = 0; globalThis.__cfg.team = ''; });

const deleteBody = (extra = {}) => ({ owner: 'o', node: 'n1', operation_id: ID, ...extra });

test('a write that outruns the account wait is read from its own receipt until committed', async () => {
  const states = [found('pending'), found('accepted'), found('committed', { result: { executed: true, found: true, deleted: { node: 1, edges: 3 }, verification_required: true } })];
  const log = proxy({ writes: () => pending504(), reads: (n) => states[n - 1] });
  const result = await transport.call('/delete', undefined, deleteBody(), { team: TEAM });
  assert.equal(result.executed, true);
  assert.deepEqual(result.deleted, { node: 1, edges: 3 });
  assert.equal(result.operation_id, ID);
  assert.equal(result.recovered, true);
  assert.equal(result.replayed, true);
  assert.equal(log.writes.length, 1);
  assert.equal(log.reads.length, 3);
  for (const read of log.reads) {
    assert.equal(read.method, 'GET');
    assert.equal(read.path, '/operation-status');
    assert.deepEqual(read.params, { operation_id: ID });
    assert.equal(read.team, TEAM);
    assert.equal(read.token, 'team-key:' + TEAM);
  }
  assert.equal(sleeps.length, 2);
  assert.ok(sleeps.every((ms) => ms >= 1000 && ms <= 2000));
  assert.ok(events.includes('vinc:write'));
});

test('the status read keeps the team the write started in when the open space changes meanwhile', async () => {
  globalThis.__cfg.team = TEAM;
  const log = proxy({ writes: () => pending504(), reads: (n) => {
    globalThis.__cfg.team = 'other-team';
    return n === 1 ? found('pending') : found('committed', { result: { executed: true } });
  } });
  await transport.call('/delete', undefined, deleteBody());
  assert.equal(log.writes[0].team, TEAM);
  assert.deepEqual(log.reads.map((r) => r.team), [TEAM, TEAM]);
});

test('a not_applied receipt is a failed write and nothing is sent again', async () => {
  const log = proxy({ writes: () => pending504(),
    reads: () => found('not_applied', { applied: false, result: { executed: false, error: 'preview_conflict', status: 'conflict' } }) });
  const result = await transport.call('/delete', undefined, deleteBody(), { team: null });
  assert.equal(result.executed, false);
  assert.equal(result.error, 'preview_conflict');
  assert.equal(result.status, 'conflict');
  assert.equal(log.writes.length, 1);
  assert.equal(log.reads.length, 1);
  assert.ok(!events.includes('vinc:write'));
});

test('a receipt that is never found is waited for a bounded time and then the same body is sent again', async () => {
  const log = proxy({
    writes: (n) => (n === 1 ? pending504() : { body: { executed: true, replayed: true, deleted: { node: 1 }, operation_id: ID } }),
    reads: () => notFound(),
  });
  const result = await transport.call('/delete', undefined, deleteBody(), { team: null });
  assert.equal(result.replayed, true);
  assert.equal(result.executed, true);
  assert.equal(log.writes.length, 2);
  assert.deepEqual(log.writes[1].body, log.writes[0].body);
  assert.equal(log.writes[1].body.operation_id, ID);
  assert.ok(log.reads.length >= 10 && log.reads.length <= 31, `reads ${log.reads.length}`);
  assert.ok(clock >= receiptTimers.windowMs - receiptTimers.pollMs && clock <= receiptTimers.windowMs);
  assert.ok(sleeps.every((ms) => ms >= 1000 && ms <= 2000));
  assert.ok(log.reads.length / (clock / 60000) <= 300);
});

test('a read that fails is treated as not found and the write is sent again', async () => {
  const log = proxy({
    writes: (n) => (n === 1 ? pending504() : { body: { executed: true, deleted: { node: 1 } } }),
    reads: () => ({ status: 502, body: { error: 'account_unreachable' } }),
    other: () => ({ status: 200, body: {} }),
  });
  const result = await transport.call('/delete', undefined, deleteBody(), { team: null });
  assert.equal(result.executed, true);
  assert.equal(log.writes.length, 2);
});

test('a write still pending after the second wait ends as an unknown outcome and is sent once more only', async () => {
  const log = proxy({ writes: () => pending504(), reads: () => notFound() });
  await assert.rejects(transport.call('/delete', undefined, deleteBody(), { team: null }),
    (e) => e.code === 'write_outcome_unknown' && e.status === 504 && e.body.applied === 'unknown' && e.body.operation_id === ID);
  assert.equal(log.writes.length, 2);
});

test('a write the hub still holds at the end of the wait is not sent again', async () => {
  const log = proxy({ writes: () => pending504(), reads: () => found('pending') });
  await assert.rejects(transport.call('/delete', undefined, deleteBody(), { team: null }),
    (e) => e.code === 'write_outcome_unknown');
  assert.equal(log.writes.length, 1);
});

test('a 502 for a write that was never sent is not read from a receipt and keeps its failure', async () => {
  const log = proxy({ writes: () => ({ status: 502, body: { error: 'account_unreachable', detail: 'URLError', sent: false } }), reads: () => notFound() });
  await assert.rejects(transport.call('/delete', undefined, deleteBody(), { team: null }),
    (e) => e.status === 502 && e.account === 'unreachable');
  assert.equal(log.writes.length, 1);
  assert.equal(log.reads.length, 0);
});

const sentNoAnswer = (operationId = ID) => ({ status: 504, body: {
  error: 'graph_write_pending', applied: 'unknown', sent: true, detail: 'sent, no answer: TimeoutError',
  ...(operationId ? { operation_id: operationId, operation_status: `/api/graph/operation-status?operation_id=${operationId}` } : {}) } });

test('a receipted write the proxy sent but timed out on is read from its receipt and ends recovered', async () => {
  const log = proxy({ writes: () => sentNoAnswer(),
    reads: (n) => (n === 1 ? found('pending') : found('committed', { result: { executed: true, deleted: { node: 1 } } })) });
  const result = await transport.call('/delete', undefined, deleteBody(), { team: null });
  assert.equal(result.recovered, true);
  assert.equal(result.executed, true);
  assert.equal(log.writes.length, 1, 'the write is not sent again');
  assert.equal(log.reads.length, 2);
});

test('a write without an operation_id whose outcome is unknown says it may have been saved', async () => {
  const log = proxy({ writes: () => sentNoAnswer(null), reads: () => found('committed') });
  await assert.rejects(transport.call('/doc/put', undefined, { owner: 'o', doc: 'x' }, { team: null }),
    (e) => e.status === 504 && /may have been saved, check before retrying/.test(e.message) && e.account !== 'unreachable');
  assert.equal(log.writes.length, 1);
  assert.equal(log.reads.length, 0);
});

for (const body of [{ error: 'not_found', detail: '<html>Not Found</html>' }, { error: 'account_unreachable', detail: '<html>' }]) {
  test(`a 404 (${body.error}) is not an outage: no probe and no account-reachable event`, async () => {
    const log = proxy({ writes: () => ({ status: 404, body }), reads: () => notFound(), other: () => ({ body: {} }) });
    await assert.rejects(transport.call('/delete', undefined, { owner: 'o', node: 'n' }, { team: null }),
      (e) => e.status === 404 && e.account === 'other');
    assert.equal(log.other.length, 0, 'no /changes probe');
    assert.ok(!events.includes('vinc:account-reachable'));
    assert.ok(!events.includes('vinc:account-unreachable'));
  });
}

test('a 429 keeps rate_limited and is not an outage', async () => {
  const log = proxy({ writes: () => ({ status: 429, body: { error: 'rate_limited', retry_after: 7 } }), reads: () => notFound() });
  await assert.rejects(transport.call('/delete', undefined, { owner: 'o', node: 'n' }, { team: null }),
    (e) => e.status === 429 && e.code === 'rate_limited' && e.account === 'other' && e.body?.retry_after === 7);
  assert.equal(log.other.length, 0);
});

test('a 503 is an outage even when its body names another code', async () => {
  proxy({ writes: () => ({ status: 503, body: { error: 'maintenance' } }), reads: () => notFound(), other: () => ({ status: 503, body: {} }) });
  await assert.rejects(transport.call('/delete', undefined, { owner: 'o', node: 'n' }, { team: null }),
    (e) => e.status === 503 && e.account === 'unreachable');
});

test('a 504 without graph_write_pending keeps the body and is not read from a receipt', async () => {
  const log = proxy({ writes: () => ({ status: 504, body: { error: 'gateway_timeout', hint: 'x' } }), reads: () => notFound() });
  await assert.rejects(transport.call('/delete', undefined, deleteBody(), { team: null }),
    (e) => e.status === 504 && e.account === 'unreachable' && e.body?.hint === 'x');
  assert.equal(log.reads.length, 0);
});

test('accountCall keeps the graph_write_pending body for the caller', async () => {
  proxy({ writes: () => pending504(), reads: () => notFound() });
  await assert.rejects(transport.accountCall('/delete', undefined, deleteBody(), { team: null }),
    (e) => e.status === 504 && e.code === 'graph_write_pending' && e.account === 'other' && e.body.operation_id === ID);
});

test('writes without a usable operation_id are never read from a receipt', async () => {
  for (const body of [{ owner: 'o', node: 'n' }, deleteBody({ operation_id: ID.toUpperCase() }),
                      deleteBody({ operation_id: 'not-a-uuid' }), deleteBody({ dry_run: true })]) {
    assert.equal(receiptId(body), null);
    const log = proxy({ writes: () => pending504(), reads: () => found('committed') });
    await assert.rejects(transport.call('/delete', undefined, body, { team: null }), (e) => e.status === 504);
    assert.equal(log.writes.length, 1);
    assert.equal(log.reads.length, 0);
  }
  assert.equal(receiptId(deleteBody()), ID);
});

test('reads and a write that succeeds first time pass through unchanged', async () => {
  const log = proxy({ writes: () => ({ body: { executed: true, deleted: { node: 1 } } }), reads: () => notFound(), other: () => ({ body: { rows: [] } }) });
  assert.deepEqual(await transport.call('/delete', undefined, deleteBody(), { team: null }), { executed: true, deleted: { node: 1 } });
  assert.deepEqual(await transport.call('/domains', { owner: 'o' }, undefined, { team: null }), { rows: [] });
  assert.equal(log.reads.length, 0);
});

const realApi = await import(await tsUrl('api.ts', {
  './view-session-cache': 'export const viewSessionCache = { clear() {} };',
  './packchunks': names('chunkPack'),
  './self-hosted': names('noteMe'),
  './api-error': errorUrl,
  './import-plan': names('addLanding addPreview chunkOperationId emptyLanding emptyPreview packNodeIds previewRequests splitForPreview'),
  './api-config': `export const cfg = { owner: 'o', team: '' }; ${names('WEB dataMode accountMode shellInvoke messageOf logError IN_SHELL remote accountTag bindSpaceToAccount onSpaceChangedElsewhere')}`,
  './api-space': names('isCommunitySpace canAdminHere canWriteHere teamsApi communitiesApi spaceName spaceKey writeSpaceToAddress adoptSpaceFromAddress'),
  './conversion-inventory': names('waitForInventory'),
  './api-transport': `export const CSRF_COOKIE = /x/; ${names('csrfToken webFetch sidecarOnly accountCall searchCall localCall hasTeamCredential bindTeamCredential forgetMemberKey')}
    export const call = (...a) => globalThis.__call(...a);`,
}));

function scripted(steps) {
  const sent = [];
  globalThis.__call = async (path, params, body, scope) => {
    sent.push({ path, body, scope });
    const step = steps[sent.length - 1];
    if (step instanceof Error) throw step;
    return step;
  };
  return sent;
}
const failure = (status, code) => Object.assign(new Error(`${status}`), { status, code });

test('a delete that fails with an ordinary 502 is sent once more with the same operation_id and no more', async () => {
  const sent = scripted([failure(502, 'account_unreachable'), failure(502, 'account_unreachable'), { executed: true }]);
  const guard = { operation_id: ID, preview_digest: 'd' };
  await assert.rejects(realApi.api.deleteNode('o', 'n1', guard), (e) => e.status === 502);
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1].body, sent[0].body);
  assert.equal(sent[0].body.operation_id, ID);
});

test('a delete that fails once with a 502 and then succeeds returns the second answer', async () => {
  const sent = scripted([failure(502, 'account_unreachable'), { executed: true, deleted: { node: 1, edges: 0 } }]);
  const result = await realApi.api.deleteNode('o', 'n1', { operation_id: ID });
  assert.equal(result.executed, true);
  assert.equal(sent.length, 2);
});

test('a delete whose outcome stayed unknown after the receipt wait is not sent a third time', async () => {
  const sent = scripted([failure(504, 'write_outcome_unknown'), { executed: true }]);
  await assert.rejects(realApi.api.deleteEdge('o', 'a', 'b', 'about', { operation_id: ID }), (e) => e.code === 'write_outcome_unknown');
  assert.equal(sent.length, 1);
});

test('a document delete carries its scope and operation_id into every send', async () => {
  const sent = scripted([failure(504, 'something_else'), { executed: true }]);
  await realApi.api.docDelete('o', 'doc:x', { team: TEAM }, { operation_id: ID });
  assert.equal(sent.length, 2);
  assert.deepEqual(sent.map((s) => s.scope), [{ team: TEAM }, { team: TEAM }]);
  assert.deepEqual(sent.map((s) => s.body.operation_id), [ID, ID]);
});
