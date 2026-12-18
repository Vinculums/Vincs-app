import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl } from './ts-load.mjs';

const SELF_HOSTED = 'export const SELF_HOSTED_BUILD = false; export const selfHosted = () => false;';
const CACHE = 'export const viewSessionCache = { clear() {}, purge() {} };';
const TRANSPORT = `export const call = (...a) => globalThis.__net.call(...a);
export const webFetch = (...a) => globalThis.__net.webFetch(...a);`;

function storage(map = new Map()) {
  return { map, getItem: (k) => map.has(k) ? map.get(k) : null, setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k) };
}

function browser({ search = '', saved = new Map() } = {}) {
  globalThis.localStorage = storage(saved);
  globalThis.sessionStorage = storage();
  globalThis.location = { protocol: 'https:', hostname: 'vincs.io', origin: 'https://vincs.io', pathname: '/app/', search, hash: '' };
  globalThis.history = { state: null, replaceState(_, __, u) { location.search = u.slice(u.indexOf('?'), u.indexOf('#') < 0 ? undefined : u.indexOf('#')); } };
  globalThis.window = new EventTarget();
  globalThis.addEventListener = window.addEventListener.bind(window);
  return saved;
}

function network({ teams = [], communities = [], fail = 0 } = {}) {
  const net = { teamCalls: 0, spaceCalls: 0 };
  let failing = fail;
  net.webFetch = async (path) => {
    assert.equal(path, '/api/teams');
    net.teamCalls++;
    if (failing === Infinity || failing-- > 0) return { ok: false, json: async () => ({}) };
    return { ok: true, json: async () => ({ teams }) };
  };
  net.call = async (path) => {
    assert.equal(path, '/spaces');
    net.spaceCalls++;
    if (failing === Infinity || failing-- > 0) throw new Error('offline');
    return { teams, communities };
  };
  globalThis.__net = net;
  return net;
}

async function tab() {
  const configUrl = await tsUrl('api-config.ts', { './view-session-cache': CACHE, './self-hosted': SELF_HOSTED });
  const pickerUrl = await tsUrl('space-picker.ts');
  const config = await import(configUrl);
  const space = await import(await tsUrl('api-space.ts',
    { './api-config': configUrl, './api-transport': TRANSPORT, './space-picker': pickerUrl, './self-hosted': SELF_HOSTED }));
  return { ...config, ...space };
}

const signIn = async (t, email) => t.bindSpaceToAccount?.(await t.accountTag?.({ user: { email, username: email.split('@')[0] } }));
const holds = (saved, text) => [...saved.values()].some((v) => v.includes(text));
const TEAMS = [{ id: 't-1', name: 'One', role: 'editor', status: 'active' }, { id: 't-2', name: 'Two', role: 'editor', status: 'active' }];

test('a space saved by another account opens the personal graph and leaves no trace of it', async () => {
  const saved = browser();
  network({ teams: TEAMS });
  const first = await tab();
  await signIn(first, 'ann@example.com');
  first.cfg.team = 't-ann'; first.cfg.teamName = 'Ann team';
  assert.ok(!holds(saved, 'ann@example.com'), 'the account is kept as a tag, not the address itself');

  const again = await tab();
  await signIn(again, 'Ann@Example.com');
  assert.equal(again.cfg.team, 't-ann', 'the same account keeps its space');
  assert.equal(again.cfg.teamName, 'Ann team');

  const other = await tab();
  await signIn(other, 'bob@example.com');
  assert.equal(other.cfg.team, '', 'another account opens its personal graph');
  assert.equal(other.cfg.teamName, '');
  assert.ok(!holds(saved, 't-ann') && !holds(saved, 'Ann team'), 'the stale id and name are cleared');
  assert.deepEqual(await other.adoptSpaceFromAddress(), { refused: '', name: '' }, 'no notice names the other account space');

  other.cfg.team = 't-1';
  const back = await tab();
  await signIn(back, 'ann@example.com');
  assert.equal(back.cfg.team, '', 'the space chosen by the second account is not opened for the first');
});

test('a space saved before accounts were recorded is adopted by the account that signs in', async () => {
  const saved = browser({ saved: new Map([['vinc.team', 't-1'], ['vinc.team.name', JSON.stringify({ id: 't-1', name: 'One' })]]) });
  network({ teams: TEAMS });
  const t = await tab();
  await signIn(t, 'ann@example.com');
  assert.equal(t.cfg.team, 't-1');
  const other = await tab();
  await signIn(other, 'bob@example.com');
  assert.equal(other.cfg.team, '');
  assert.ok(!holds(saved, 't-1'));
});

test('a saved team missing from the account list opens the personal graph with one notice naming it', async () => {
  browser({ saved: new Map([['vinc.team', 't-gone'], ['vinc.team.name', JSON.stringify({ id: 't-gone', name: 'Gone team' })]]) });
  const net = network({ teams: TEAMS });
  const t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: 'missing', name: 'Gone team' });
  assert.equal(t.cfg.team, '');
  assert.equal(net.teamCalls, 1);
  assert.match(location.search, /space=personal/);
  const reload = await tab();
  await signIn(reload, 'ann@example.com');
  assert.equal(reload.cfg.team, '', 'the missing team is forgotten');
});

test('a saved team that is listed stays open and a missing community is refused the same way', async () => {
  browser({ saved: new Map([['vinc.team', 't-2'], ['vinc.team.name', JSON.stringify({ id: 't-2', name: 'Old name' })]]) });
  network({ teams: TEAMS });
  const t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: '', name: '' });
  assert.equal(t.cfg.team, 't-2');
  assert.equal(t.cfg.teamName, 'Two', 'the listed name replaces the remembered one');

  browser({ saved: new Map([['vinc.team', 'community:c-9'], ['vinc.team.name', JSON.stringify({ id: 'community:c-9', name: 'Physics' })]]) });
  network({ teams: TEAMS, communities: [{ id: 'community:c-1', name: 'Biology', role: 'reader' }] });
  const c = await tab();
  await signIn(c, 'ann@example.com');
  assert.deepEqual(await c.adoptSpaceFromAddress(), { refused: 'missing', name: 'Physics' });
  assert.equal(c.cfg.team, '');
});

test('a failed list request is retried once and then shown as an error, not as a missing space', async () => {
  browser({ saved: new Map([['vinc.team', 't-1'], ['vinc.team.name', JSON.stringify({ id: 't-1', name: 'One' })]]) });
  let net = network({ teams: TEAMS, fail: 1 });
  let t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: '', name: '' });
  assert.equal(net.teamCalls, 2, 'one retry');
  assert.equal(t.cfg.team, 't-1');

  browser({ saved: new Map([['vinc.team', 't-1'], ['vinc.team.name', JSON.stringify({ id: 't-1', name: 'One' })]]) });
  net = network({ teams: TEAMS, fail: Infinity });
  t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: 'failed', name: 'One' });
  assert.equal(net.teamCalls, 2, 'retried once, not more');
  assert.equal(t.cfg.team, 't-1', 'a failure does not drop the space');

  browser({ search: '?space=t-2' });
  net = network({ teams: TEAMS, fail: Infinity });
  t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: 'failed', name: '' }, 'a link is not refused as not a member');
  assert.equal(net.teamCalls, 2);

  browser({ search: '?space=community:c-1' });
  net = network({ communities: [{ id: 'community:c-1', name: 'Biology' }], fail: 1 });
  t = await tab();
  await signIn(t, 'ann@example.com');
  assert.deepEqual(await t.adoptSpaceFromAddress(), { refused: '', name: '' });
  assert.equal(t.cfg.team, 'community:c-1');
  assert.equal(net.spaceCalls, 2);
});

test('a space change in another tab does not move this tab, and this tab is told once', async () => {
  const saved = browser({ saved: new Map([['vinc.team', 't-1'], ['vinc.team.name', JSON.stringify({ id: 't-1', name: 'One' })]]) });
  network({ teams: TEAMS });
  const here = await tab();
  await signIn(here, 'ann@example.com');
  const told = [];
  here.onSpaceChangedElsewhere?.(() => told.push(here.cfg.team));
  const there = await tab();
  await signIn(there, 'ann@example.com');
  there.cfg.team = 't-2'; there.cfg.teamName = 'Two';

  assert.equal(here.cfg.team, 't-1', 'requests in this tab keep their space');
  assert.equal(here.cfg.teamName, 'One');
  here.cfg.teamName = 'One';
  window.dispatchEvent(Object.assign(new Event('storage'), { key: 'vinc.team', newValue: 't-2' }));
  window.dispatchEvent(Object.assign(new Event('storage'), { key: 'vinc.team.name', newValue: '{}' }));
  assert.deepEqual(told, ['t-1']);

  const next = await tab();
  await signIn(next, 'ann@example.com');
  assert.equal(next.cfg.team, 't-2', 'a new tab opens the space chosen last');
  assert.equal(next.cfg.teamName, 'Two', 'this tab did not overwrite the other tab name');
  assert.ok(holds(saved, 'Two'));

  window.dispatchEvent(Object.assign(new Event('storage'), { key: 'vinc.team', newValue: 't-1' }));
  assert.deepEqual(told, ['t-1'], 'a change back to this tab space needs no notice');
});

const signInAs = async (t, user) => t.bindSpaceToAccount?.(await t.accountTag?.({ user }));

test('the account public id keeps the saved space when the email changes and another id clears it', async () => {
  const saved = browser();
  network({ teams: TEAMS });
  const first = await tab();
  await signInAs(first, { public_id: 'u-ann', email: 'ann@example.com', username: 'ann' });
  first.cfg.team = 't-ann'; first.cfg.teamName = 'Ann team';

  const renamed = await tab();
  await signInAs(renamed, { public_id: 'u-ann', email: 'ann.new@example.org', username: 'ann2' });
  assert.equal(renamed.cfg.team, 't-ann', 'a new email on the same account keeps its space');
  assert.equal(renamed.cfg.teamName, 'Ann team');

  const other = await tab();
  await signInAs(other, { public_id: 'u-bob', email: 'ann.new@example.org', username: 'ann2' });
  assert.equal(other.cfg.team, '', 'another account id opens its personal graph');
  assert.ok(!holds(saved, 't-ann') && !holds(saved, 'Ann team'));
});

test('without a public id the tag falls back to the email, then the username', async () => {
  browser();
  network({ teams: TEAMS });
  const first = await tab();
  await signInAs(first, { email: 'ann@example.com', username: 'ann' });
  first.cfg.team = 't-1';
  const same = await tab();
  await signInAs(same, { email: 'ANN@example.com ', username: 'someone' });
  assert.equal(same.cfg.team, 't-1', 'the email decides when there is no id');
  const other = await tab();
  await signInAs(other, { email: 'bob@example.com', username: 'ann' });
  assert.equal(other.cfg.team, '');

  browser();
  network({ teams: TEAMS });
  const byName = await tab();
  await signInAs(byName, { username: 'ann' });
  byName.cfg.team = 't-2';
  const sameName = await tab();
  await signInAs(sameName, { email: '', username: 'ann' });
  assert.equal(sameName.cfg.team, 't-2', 'the username decides when there is no id or email');
  const otherName = await tab();
  await signInAs(otherName, { username: 'bob' });
  assert.equal(otherName.cfg.team, '');
});

test('a space saved under the email tag is accepted once and moved to the id tag', async () => {
  const saved = browser();
  network({ teams: TEAMS });
  const before = await tab();
  await signInAs(before, { email: 'ann@example.com', username: 'ann' });
  before.cfg.team = 't-ann'; before.cfg.teamName = 'Ann team';

  const upgraded = await tab();
  await signInAs(upgraded, { public_id: 'u-ann', email: 'ann@example.com', username: 'ann' });
  assert.equal(upgraded.cfg.team, 't-ann', 'the switch to the id tag keeps the saved space');
  assert.equal(upgraded.cfg.teamName, 'Ann team');

  const byIdOnly = await tab();
  await signInAs(byIdOnly, { public_id: 'u-ann' });
  assert.equal(byIdOnly.cfg.team, 't-ann', 'the saved tag is now the id form');

  const emailAgain = await tab();
  await signInAs(emailAgain, { email: 'ann@example.com', username: 'ann' });
  assert.equal(emailAgain.cfg.team, '', 'the email form is not accepted again once the id form is saved');
  assert.ok(!holds(saved, 't-ann'));
});

test('a space saved under one account email tag is cleared for another account id', async () => {
  const saved = browser();
  network({ teams: TEAMS });
  const ann = await tab();
  await signInAs(ann, { email: 'ann@example.com', username: 'ann' });
  ann.cfg.team = 't-ann'; ann.cfg.teamName = 'Ann team';

  const bob = await tab();
  await signInAs(bob, { public_id: 'u-bob', email: 'bob@example.com', username: 'bob' });
  assert.equal(bob.cfg.team, '');
  assert.equal(bob.cfg.teamName, '');
  assert.ok(!holds(saved, 't-ann') && !holds(saved, 'Ann team'));

  const annLater = await tab();
  await signInAs(annLater, { public_id: 'u-ann', email: 'ann@example.com', username: 'ann' });
  assert.equal(annLater.cfg.team, '');
});
