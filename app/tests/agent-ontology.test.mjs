import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { loadTs, tsUrl } from './ts-load.mjs';

const idsUrl = await tsUrl('agent-ids.ts');
const ids = await import(idsUrl);
const { compose, repeats, repeatedInField, layoutMap, bentPoint, listsOf, mapHeight, narrowAt, policySlug, idSlugOf, readAgents, isPolicyId, agentLinks, policyLinks,
  agentOverlaps, isUnusedRole, labelBox, wrapLabel, fitLabel, textWidth, DOT_R, LINE_H, foldsAt, FOLD_AT, SOFT_AT } = await loadTs('agent-ontology.ts',
  { './agent-ids': idsUrl });

const maker = { disallowed_tools: ['vinc_delete', 'vinc_merge_nodes'], capabilities: { deny: [] },
  person_only: [{ action: 'merge', reason: 'merge' }], never: ['widen scope'],
  gates: [{ id: 'person_only', check: { type: 'person_only' }, on_fail: 'interrupt' }] };
const research = { disallowed_tools: [], capabilities: { deny: [] }, never: ['decide for the owner'],
  person_only: [{ action: 'scope', reason: 'scope' }], gates: [] };
const readOnly = { id: 'decision:policy-read-only-procedures',
  rule: { disallowed_tools: ['Edit', 'Write', 'NotebookEdit'], capabilities: { deny: ['fs.write'] } } };

test('the composed list names where each item comes from: agent, procedure, policy', () => {
  const got = compose(maker, research, [readOnly]);
  const of = (kind, item) => got.find((x) => x.kind === kind && x.item === item)?.origin;
  assert.equal(of('tool', 'vinc_delete'), 'agent');
  assert.equal(of('never', 'decide for the owner'), 'procedure');
  assert.equal(of('person_only', 'scope'), 'procedure');
  assert.equal(of('tool', 'Edit'), 'decision:policy-read-only-procedures');
  assert.equal(of('capability', 'fs.write'), 'decision:policy-read-only-procedures');
  assert.equal(of('gate', 'person_only'), 'agent');
});

test('a policy never widens the agent and an item is counted once, at its first origin', () => {
  const widening = { id: 'decision:policy-x', rule: { disallowed_tools: ['vinc_delete'] } };
  const got = compose(maker, research, [widening]);
  assert.equal(got.filter((x) => x.item === 'vinc_delete').length, 1);
  assert.equal(got.find((x) => x.item === 'vinc_delete').origin, 'agent');
  assert.equal(compose(maker, research, []).some((x) => x.item === 'Edit'), false);
  assert.deepEqual(compose(maker, null, [readOnly]).map((x) => x.origin).filter((o) => o !== 'agent'), []);
});

test('a procedure that repeats its agent is caught, field by field and while typing', () => {
  assert.deepEqual(repeats(maker, research), []);
  const copied = { ...research, disallowed_tools: ['vinc_delete', 'Bash'], person_only: [{ action: 'merge', reason: 'x' }] };
  assert.deepEqual(repeats(maker, copied), [{ kind: 'tool', item: 'vinc_delete' }, { kind: 'person_only', item: 'merge' }]);
  assert.deepEqual(repeatedInField(maker, 'tool', [' vinc_delete ', 'Bash', '']), ['vinc_delete']);
});

test('legacy shapes read without crashing: string person_only, missing lists', () => {
  assert.deepEqual(listsOf({ person_only: ['merge'], capabilities: 'bad' }).person_only, ['merge']);
  assert.deepEqual(listsOf({}).tool, []);
});

test('two roles: the execute role sits above the verify role in one column, linked only by their relation, the same every time', () => {
  const agents = [{ id: 'concept:agent-checker', title: 'Checker', tier: 'verify' }, { id: 'concept:agent-maker', title: 'Maker', tier: 'execute' }];
  const procs = [
    { id: 'concept:procedure-a', title: 'A', agent: 'concept:agent-maker', policies: [readOnly.id] },
    { id: 'concept:procedure-b', title: 'B', agent: 'concept:agent-maker', policies: [] },
    { id: 'concept:procedure-c', title: 'C', agent: 'concept:agent-checker', policies: [] }];
  const pols = [{ id: readOnly.id, title: 'Read-only' }];
  const back = [{ from: 'concept:agent-checker', to: 'concept:agent-maker', type: 'RETURNS_TO' }];
  const one = layoutMap(agents, procs, pols, 760, undefined, back), two = layoutMap(agents, procs, pols, 760, undefined, back);
  assert.deepEqual(one, two);
  const node = (id) => one.nodes.find((n) => n.id === id);
  assert.ok(node('concept:agent-maker').y < node('concept:agent-checker').y);
  assert.equal(node('concept:agent-maker').x, node('concept:agent-checker').x);
  assert.ok(one.nodes.filter((n) => n.kind === 'procedure').every((n) => n.r >= 12), 'procedure dots are big enough to press');
  assert.deepEqual(one.links.filter((l) => l.type === 'ABOUT'), [{ from: readOnly.id, to: 'concept:procedure-a', type: 'ABOUT' }]);
  assert.deepEqual(one.links.filter((l) => l.from.startsWith('concept:agent-')).map(({ bend, ...l }) => l), back);
  assert.ok(one.links.some((l) => l.from === 'concept:procedure-b' && l.to === 'concept:agent-maker' && l.type === 'RELATED_TO'));
  const orphan = layoutMap(agents, [{ ...procs[0], policies: ['decision:policy-gone'] }], []);
  assert.equal(orphan.links.some((l) => l.from === 'decision:policy-gone'), false);
});

test('fifteen procedures on one side never put two labels closer than 26px, and stay inside the graph', () => {
  const agents = [{ id: 'concept:agent-maker', title: 'Maker', tier: 'execute' }, { id: 'concept:agent-checker', title: 'Checker', tier: 'verify' }];
  const procs = [...Array(15)].map((_, i) => ({ id: `concept:procedure-m${i}`, title: `Maker procedure ${i}`, agent: 'concept:agent-maker', policies: [] }))
    .concat([...Array(5)].map((_, i) => ({ id: `concept:procedure-c${i}`, title: `Checker procedure ${i}`, agent: 'concept:agent-checker', policies: [] })));
  for (const width of [560, 640, 760, 960]) {
    const height = mapHeight(procs, agents);
    const { nodes } = layoutMap(agents, procs, [], width, height);
    for (const side of ['end', 'start']) {
      const ys = nodes.filter((n) => n.kind === 'procedure' && n.anchor === side).map((n) => n.y).sort((a, b) => a - b);
      ys.slice(1).forEach((y, i) => assert.ok(y - ys[i] >= 26, `${width}px ${side}: ${ys[i]} and ${y}`));
    }
    for (const n of nodes.filter((n) => n.kind === 'procedure')) {
      const b = labelBox(n);
      assert.ok(b.x0 >= 0, `${width}px: ${n.id} label leaves on the left (${b.x0})`);
      assert.ok(b.x1 <= width, `${width}px: ${n.id} label leaves on the right (${b.x1})`);
      assert.ok(n.y >= 60 && n.y <= height - 20, `${n.id} y ${n.y}`);
    }
    const [m, c] = ['concept:agent-maker', 'concept:agent-checker'].map((id) => nodes.find((n) => n.id === id));
    assert.ok(Math.hypot(c.x - m.x, c.y - m.y) >= 130, `${width}px: agents (${m.x}, ${m.y}) and (${c.x}, ${c.y})`);
  }
});

const crowd = (n) => {
  const agents = [...Array(n)].map((_, i) => ({ id: `concept:agent-a${i}`, title: `Agent number ${i}`, tier: i === n - 1 && n > 1 ? 'verify' : 'execute' }));
  const procs = agents.flatMap((a, i) => [...Array([3, 6, 1, 0, 9, 2, 4, 5][i])].map((_, k) =>
    ({ id: `${a.id}-p${k}`, title: `Procedure ${i}.${k} with a long name`, agent: a.id, policies: [] })));
  return { agents, procs };
};

test('one to eight agents: no agent touches another agent or a procedure, and no two procedures touch', () => {
  for (let n = 1; n <= 8; n++) for (const width of [560, 760, 960, 1200]) {
    const { agents, procs } = crowd(n);
    const height = mapHeight(procs, agents);
    const nodes = layoutMap(agents, procs, [], width, height).nodes.filter((m) => m.kind !== 'policy');
    assert.equal(nodes.filter((m) => m.kind === 'agent').length, n);
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j], d = Math.hypot(a.x - b.x, a.y - b.y);
      assert.ok(d >= a.r + b.r + 4, `${n} agents at ${width}px: ${a.id} and ${b.id} are ${d.toFixed(1)}px apart`);
    }
    for (const side of ['end', 'start']) {
      const col = nodes.filter((m) => m.kind === 'procedure' && m.anchor === side);
      for (const a of col) for (const b of col) if (a !== b && Math.abs(a.x - b.x) < 160) assert.ok(Math.abs(a.y - b.y) >= 26,
        `${n} agents at ${width}px: labels of ${a.id} and ${b.id} share a line`);
    }
  }
});

test('every label stays inside the drawing and the height grows with the number of agents', () => {
  let last = 0;
  for (let n = 1; n <= 8; n++) {
    const { agents, procs } = crowd(n);
    const height = mapHeight(procs, agents);
    if (n >= 3) assert.ok(height > last || height === 560, `${n} agents: height ${height} after ${last}`);
    last = height;
    for (const width of [560, 760, 960]) for (const m of layoutMap(agents, procs, [], width, mapHeight(procs, agents, width)).nodes) {
      if (m.kind === 'policy') continue;
      const b = labelBox(m), h = mapHeight(procs, agents, width);
      assert.ok(b.x0 >= 0, `${n}@${width}: ${m.id} label leaves on the left (${b.x0})`);
      assert.ok(b.x1 <= width, `${n}@${width}: ${m.id} label leaves on the right (${b.x1})`);
      assert.ok(b.y0 >= 0 && b.y1 <= h, `${n}@${width}: ${m.id} label y ${b.y0}..${b.y1} in ${h}`);
      assert.ok(m.y >= 60 && m.y + 40 <= h, `${n}@${width}: ${m.id} y ${m.y} in ${h}`);
    }
  }
});

const ids6 = ['concept:agent-maker', 'concept:agent-curator', 'concept:agent-reader', 'concept:agent-scout', 'concept:agent-writer', 'concept:agent-planner'];
const roster = (n, verify) => {
  const agents = ids6.slice(0, n).map((id, i) => ({ id, title: id.slice(14), tier: verify && i === n - 1 ? 'verify' : 'execute' }));
  const procs = agents.flatMap((a, i) => [...Array([4, 2, 1, 0, 3, 2][i])].map((_, k) => ({ id: `concept:procedure-${a.id.slice(14)}-${k}`, title: `P${i}.${k}`, agent: a.id, policies: [] })));
  return { agents, procs };
};
const rowsOf = (nodes) => {
  const rows = new Map();
  for (const m of nodes) { const k = Math.round(m.y); rows.set(k, [...(rows.get(k) || []), m]); }
  return [...rows.entries()].sort((a, b) => a[0] - b[0]).map(([, row]) => row.sort((a, b) => a.x - b.x));
};
const centreAt = (width) => {
  const { agents, procs } = roster(2, false);
  const [l, r] = layoutMap(agents, procs, [], width).nodes.filter((m) => m.kind === 'agent');
  return (l.x + r.x) / 2;
};

test('one to six roles, with and without a verify role: rows of two around one centre column, a lone last row at that centre', () => {
  for (const width of [600, 760, 960]) for (let n = 1; n <= 6; n++) for (const verify of [false, true]) {
    const at = `${n} roles${verify ? ' with a verify role' : ''} at ${width}px`;
    const { agents, procs } = roster(n, verify);
    const placed = layoutMap(agents, procs, [], width).nodes.filter((m) => m.kind === 'agent');
    const hub = verify ? placed.find((m) => m.id === agents[n - 1].id) : null;
    const grid = placed.filter((m) => m !== hub);
    const rows = rowsOf(grid), mid = centreAt(width);
    assert.equal(rows.length, Math.ceil(grid.length / 2), `${at}: rows ${rows.map((r) => r.length)}`);
    rows.forEach((row, i) => {
      const last = i === rows.length - 1;
      assert.equal(row.length, last && grid.length % 2 ? 1 : 2, `${at}: row ${i} holds ${row.length}`);
      const centre = row.length === 2 ? (row[0].x + row[1].x) / 2 : row[0].x;
      assert.ok(Math.abs(centre - mid) <= 0.5, `${at}: row ${i} is centred on ${centre}, not ${mid}`);
    });
    if (hub) {
      assert.ok(Math.abs(hub.x - mid) <= 0.5, `${at}: the hub sits at ${hub.x}, not the centre ${mid}`);
      assert.ok(grid.every((m) => m.y < hub.y), `${at}: the hub is the lowest role`);
    }
  }
});

test('the hub is a verify role, the one with the most procedures and then the first id; with no verify role there is none', () => {
  const agents = [{ id: 'concept:agent-maker', title: 'Maker', tier: 'execute' }, { id: 'concept:agent-check-b', title: 'Check B', tier: 'verify' },
    { id: 'concept:agent-check-a', title: 'Check A', tier: 'verify' }, { id: 'concept:agent-curator', title: 'Curator', tier: 'knowledge' }];
  const count = { 'concept:agent-maker': 3, 'concept:agent-check-b': 1, 'concept:agent-check-a': 2, 'concept:agent-curator': 1 };
  const procs = agents.flatMap((a) => [...Array(count[a.id])].map((_, k) => ({ id: `${a.id}-p${k}`, title: `P${k}`, agent: a.id, policies: [] })));
  const lowest = (as, ps) => { const ns = layoutMap(as, ps, [], 760).nodes.filter((m) => m.kind === 'agent'); const y = Math.max(...ns.map((m) => m.y)); return ns.filter((m) => m.y === y).map((m) => m.id); };
  assert.deepEqual(lowest(agents, procs), ['concept:agent-check-a']);
  const even = procs.filter((p) => p.id !== 'concept:agent-check-a-p1');
  assert.deepEqual(lowest(agents, even), ['concept:agent-check-a']);
  assert.deepEqual(lowest([...agents].reverse(), even), ['concept:agent-check-a']);
  const plain = agents.map((a) => ({ ...a, tier: 'execute' }));
  assert.equal(lowest(plain, procs).length, 2, 'four roles with no verify role fill two rows of two');
  for (let n = 2; n <= 6; n += 2) {
    const { agents: as, procs: ps } = roster(n, false);
    assert.ok(rowsOf(layoutMap(as, ps, [], 760).nodes.filter((m) => m.kind === 'agent')).every((r) => r.length === 2), `${n} roles with no verify role`);
  }
});

test('a line between two roles is drawn only for a relation the role read gives, and only between roles on the map', () => {
  for (let n = 1; n <= 6; n++) for (const verify of [false, true]) {
    const { agents, procs } = roster(n, verify);
    const on = new Set(agents.map((a) => a.id));
    assert.deepEqual(layoutMap(agents, procs, [], 760).links.filter((l) => on.has(l.from) && on.has(l.to)), [], `${n}${verify ? ' with verify' : ''}`);
  }
  const { agents, procs } = roster(4, true);
  const rel = [{ from: 'concept:agent-scout', to: 'concept:agent-maker', type: 'RETURNS_TO' },
    { from: 'concept:agent-maker', to: 'concept:agent-curator', type: 'PREREQUISITE_OF' },
    { from: 'concept:agent-scout', to: 'concept:agent-gone', type: 'RELATED_TO' }];
  const { links } = layoutMap(agents, procs, [], 760, undefined, rel);
  const on = new Set(agents.map((a) => a.id));
  assert.deepEqual(links.filter((l) => on.has(l.from) && on.has(l.to)).map(({ bend, ...l }) => l), rel.slice(0, 2));
});

test('with a verify hub, the line of a relation from it to each role does not run through another role or procedure', () => {
  for (const width of [760, 960, 1200]) for (let n = 2; n <= 8; n++) {
    const { agents, procs } = crowd(n);
    const hubId = `concept:agent-a${n - 1}`;
    const rel = agents.filter((a) => a.id !== hubId).map((a) => ({ from: hubId, to: a.id, type: 'RETURNS_TO' }));
    const { nodes, links } = layoutMap(agents, procs, [], width, undefined, rel);
    const hub = nodes.find((m) => m.id === hubId), rest = nodes.filter((m) => m.kind === 'agent' && m !== hub);
    assert.ok(rest.every((m) => m.y < hub.y), `${n}: the verify agent is the lowest`);
    const between = links.filter((l) => l.from === hub.id && rest.some((m) => m.id === l.to));
    assert.deepEqual(between.map((l) => l.to).sort(), rest.map((m) => m.id).sort());
    for (const l of between) {
      const to = nodes.find((m) => m.id === l.to);
      const line = [...Array(201)].map((_, i) => bentPoint(hub, to, l.bend || 0, i / 200));
      for (const m of nodes.filter((x) => x.kind !== 'policy' && x !== hub && x !== to)) {
        const d = Math.min(...line.map((p) => Math.hypot(p.x - m.x, p.y - m.y)));
        assert.ok(d >= m.r + 2, `${n}@${width}: the link to ${to.id} runs through ${m.id} (${d.toFixed(1)}px)`);
      }
    }
  }
});

const ROLE_SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

test('a title that is cut on a hyphen gives an id tail that does not end in one', () => {
  const cases = [
    ['Release engineering and deployments coordinator for the platform', 'release-engineering-and-deployments-coordinator'],
    ['x'.repeat(47) + ' y', 'x'.repeat(47)],
    ['a'.repeat(47) + ' !!! b', 'a'.repeat(47)],
    ['a'.repeat(47) + '  / - bcd', 'a'.repeat(47)],
  ];
  for (const [title, want] of cases) {
    const got = idSlugOf(title);
    assert.equal(got, want, title);
    assert.ok(ROLE_SLUG.test(`${got}`), `${title} -> ${got}`);
    assert.ok(got.length <= 48);
  }
});

test('ordinary titles keep their id tail', () => {
  const same = [
    ['Maker', 'maker'],
    ['Release Manager', 'release-manager'],
    ['  Backend   Engineer, Core  ', 'backend-engineer-core'],
    ['QA / Test (Web)', 'qa-test-web'],
    ['Café Manager', 'cafe-manager'],
    ['v2 reviewer', 'v2-reviewer'],
    ['a'.repeat(48), 'a'.repeat(48)],
    ['a'.repeat(60), 'a'.repeat(48)],
    ['a'.repeat(46) + ' b', 'a'.repeat(46) + '-b'],
    ['지식 그래프', ''],
    ['!!! ???', ''],
  ];
  for (const [title, want] of same) assert.equal(idSlugOf(title), want, title);
});

test('over many titles the tail is valid, and equals the plain 48-character cut unless that cut ends in a hyphen', () => {
  const cut = (t) => t.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48);
  const words = ['a', 'ab', 'release', 'engineering', 'and', 'deployments', 'coordinator', 'Café', 'QA', 'v2', 'platform', 'customer', 'support'];
  const seps = [' ', '  ', '-', ' / ', ', ', '!'];
  let seed = 20261114, onHyphen = 0, total = 0;
  const next = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  for (let i = 0; i < 4000; i++) {
    let title = '';
    for (let w = 2 + next(9); w > 0; w--) title += words[next(words.length)] + seps[next(seps.length)];
    const plain = cut(title), got = idSlugOf(title);
    total++;
    if (plain.endsWith('-')) { onHyphen++; assert.equal(got, plain.replace(/-+$/, ''), title); }
    else assert.equal(got, plain, title);
    assert.ok(ROLE_SLUG.test(got), `${title} -> ${got}`);
  }
  assert.ok(onHyphen > 50 && onHyphen < total, `the sweep must hit both branches (${onHyphen}/${total})`);
});

test('id prefixes are the hub values and a slug takes only a leading prefix off', () => {
  assert.equal(ids.AGENT_ID_PREFIX, 'concept:agent-');
  assert.equal(ids.PROCEDURE_ID_PREFIX, 'concept:procedure-');
  assert.equal(ids.POLICY_ID_PREFIX, 'decision:policy-');
  assert.equal(policySlug('decision:policy-read-only-procedures'), 'read-only-procedures');
  assert.equal(policySlug('x-decision:policy-y'), 'x-decision:policy-y');
  assert.equal(ids.withoutPrefix('concept:agent-dev-core', ids.AGENT_ID_PREFIX), 'dev-core');
  assert.equal(ids.withoutPrefix('concept:procedure-a', ids.AGENT_ID_PREFIX), 'concept:procedure-a');
});

const buildView = JSON.parse(readFileSync(new URL('./fixtures/agent-view-build-procedure.json', import.meta.url), 'utf8'));
const builtView = () => readAgents(buildView.roles, buildView.reads);

test('the agent view lists every decision about a procedure or an agent, apart from its policies', () => {
  const got = builtView();
  const build = got.procedures.find((p) => p.id === 'concept:procedure-build-a-package');
  assert.deepEqual(build.policies, ['decision:policy-route-work-by-size-and-risk']);
  assert.equal(build.decisions.length, 8);
  assert.ok(build.decisions.every((id) => got.decisions.get(id)?.title && !isPolicyId(id)));
  assert.equal(got.agents.find((a) => a.id === 'concept:agent-maker').decisions.length, 4);
  assert.deepEqual(got.agents.find((a) => a.id === 'concept:agent-checker').decisions, []);
  assert.deepEqual([...got.policies.keys()], ['decision:policy-route-work-by-size-and-risk']);
  assert.ok([...got.decisions.values()].every((d) => Object.keys(d).sort().join() === 'domain,id,title'));
});

test('a decision adds nothing to what a run enforces: the composed list is the one its policies give', () => {
  const got = builtView();
  const maker = got.agents.find((a) => a.id === 'concept:agent-maker');
  const build = got.procedures.find((p) => p.id === 'concept:procedure-build-a-package');
  const rules = build.policies.map((id) => ({ id, rule: got.policies.get(id).rule }));
  const before = compose(maker.props, build.props, rules);
  const bare = JSON.parse(JSON.stringify(buildView));
  for (const r of bare.reads) { delete r.decisions; delete r.agent_decisions; for (const p of r.procedures) delete p.decisions; }
  const plain = readAgents(bare.roles, bare.reads);
  const plainBuild = plain.procedures.find((p) => p.id === build.id);
  assert.deepEqual(plainBuild.decisions, []);
  assert.deepEqual(compose(plain.agents[0].props, plainBuild.props, plainBuild.policies.map((id) => ({ id, rule: plain.policies.get(id).rule }))), before);
  assert.ok(before.some((x) => x.item === 'WebSearch' && x.origin === 'decision:policy-route-work-by-size-and-risk'));
  assert.ok(!before.some((x) => build.decisions.includes(x.origin)));
});

test('an agent reaches its own procedures and every policy on them or on itself, once each', () => {
  const procs = [
    { id: 'concept:procedure-build', title: 'Build', agent: 'concept:agent-maker', policies: [`${ids.POLICY_ID_PREFIX}merge`, `${ids.POLICY_ID_PREFIX}scope`] },
    { id: 'concept:procedure-sandbox', title: 'Sandbox', agent: 'concept:agent-maker', policies: [`${ids.POLICY_ID_PREFIX}merge`] },
    { id: 'concept:procedure-check', title: 'Check', agent: 'concept:agent-checker', policies: [`${ids.POLICY_ID_PREFIX}verdict`] },
  ];
  const maker = { id: 'concept:agent-maker', decisions: [`${ids.POLICY_ID_PREFIX}own`, 'decision:not-a-policy'] };
  assert.deepEqual(agentLinks(maker, procs), {
    procedures: ['concept:procedure-build', 'concept:procedure-sandbox'],
    policies: [`${ids.POLICY_ID_PREFIX}own`, `${ids.POLICY_ID_PREFIX}merge`, `${ids.POLICY_ID_PREFIX}scope`],
  });
  assert.deepEqual(agentLinks({ id: 'concept:agent-reader' }, procs), { procedures: [], policies: [] });
  assert.deepEqual(policyLinks(`${ids.POLICY_ID_PREFIX}merge`, procs),
    { procedures: ['concept:procedure-build', 'concept:procedure-sandbox'], agents: ['concept:agent-maker'] });
});

const mixedRoles = [{ id: 'concept:agent-maker', title: 'Maker' }, { id: 'concept:agent-checker', title: 'Checker' },
  { id: 'concept:agent-reader', title: 'Reader', mission: 'Answers one question.' }, { id: 'concept:agent-lost', title: 'Lost' }];
const mixedReads = () => [
  { executed: true, node: { title: 'Maker', props: { tier: 'execute', procedures: ['concept:procedure-build'] } },
    procedures: [{ id: 'concept:procedure-build', title: 'Build', policies: [] }],
    relations: [{ from: 'concept:agent-checker', to: 'concept:agent-maker', type: 'RETURNS_TO', evidence: 'x' }] },
  { executed: true, node: { title: 'Checker', props: { tier: 'verify', procedures: [] } },
    relations: [{ from: 'concept:agent-checker', to: 'concept:agent-maker', type: 'RETURNS_TO' },
      { from: 'concept:agent-checker', to: 'concept:agent-elsewhere', type: 'RELATED_TO' },
      { from: 'decision:policy-x', to: 'concept:agent-checker', type: 'ABOUT' }] },
  { executed: true, node: { title: 'Reader', props: { tier: 'execute' } } },
  null];

test('once any role has procedures, every role is on the map: a role without them is a plain role with no procedures', () => {
  const got = readAgents(mixedRoles, mixedReads());
  assert.deepEqual(got.agents.map((a) => a.id), mixedRoles.map((r) => r.id));
  assert.deepEqual(got.procedures.map((p) => [p.id, p.agent]), [['concept:procedure-build', 'concept:agent-maker']]);
  const reader = got.agents.find((a) => a.id === 'concept:agent-reader'), lost = got.agents.find((a) => a.id === 'concept:agent-lost');
  assert.equal(reader.mission, 'Answers one question.');
  assert.equal(lost.title, 'Lost');
  const { nodes } = layoutMap(got.agents, got.procedures, [], 760, undefined, got.relations);
  assert.deepEqual(nodes.filter((m) => m.kind === 'agent').map((m) => m.id).sort(), mixedRoles.map((r) => r.id).sort());
  assert.equal(nodes.filter((m) => m.kind === 'procedure').length, 1);
});

test('a space where no role has procedures still puts every Agent on the map', () => {
  const reads = mixedReads().map((r) => r && { ...r, procedures: undefined, node: { ...r.node, props: { tier: r.node.props.tier } } });
  const got = readAgents(mixedRoles, reads);
  assert.deepEqual(got.agents.map((a) => a.id), mixedRoles.map((r) => r.id));
  assert.deepEqual(got.procedures, []);
  const laid = layoutMap(got.agents, [], [], 760);
  for (const a of got.agents) {
    const n = laid.nodes.find((x) => x.id === a.id);
    assert.ok(n && Number.isFinite(n.x) && Number.isFinite(n.y), a.id);
  }
});

test('the role relations on the map are the role read relations between two roles on it, once each', () => {
  assert.deepEqual(readAgents(mixedRoles, mixedReads()).relations,
    [{ from: 'concept:agent-checker', to: 'concept:agent-maker', type: 'RETURNS_TO' }]);
});

test('a procedure title on the map drops its trailing role suffix for every role, and keeps any other parenthesis', () => {
  const roles = [{ id: 'concept:agent-maker', title: 'Maker' }, { id: 'concept:agent-checker', title: 'Checker' },
    { id: 'concept:agent-curator', title: 'Curator' }, { id: 'concept:agent-owner', title: 'Product Owner' }];
  const reads = [
    ['Research from measurement (Maker procedure)', 'Build a package'],
    ['Review claims (Checker procedure)'],
    ['Record in the graph (Curator procedure)', 'Keep the graph honest (Curator procedure)'],
    ['Decide scope (Product Owner procedure)', 'Handle the old flow (legacy procedure)', 'Close (Maker procedure) early', 'Run (Curator procedure) (Curator procedure)'],
  ].map((titles, i) => ({ executed: true, node: { title: roles[i].title, props: { tier: 'execute', procedures: titles.map((_, j) => `concept:procedure-${i}-${j}`) } },
    procedures: titles.map((title, j) => ({ id: `concept:procedure-${i}-${j}`, title, policies: [] })) }));
  const got = readAgents(roles, reads);
  assert.deepEqual(got.procedures.map((p) => p.title), [
    'Research from measurement', 'Build a package',
    'Review claims',
    'Record in the graph', 'Keep the graph honest',
    'Decide scope', 'Handle the old flow (legacy procedure)', 'Close (Maker procedure) early', 'Run (Curator procedure)',
  ]);
});

const boxesOf = (nodes) => nodes.filter((m) => m.kind !== 'policy').flatMap((m) => {
  const r = DOT_R[m.kind];
  return [{ id: m.id, what: 'dot', x0: m.x - r, x1: m.x + r, y0: m.y - r, y1: m.y + r }, { id: m.id, what: 'label', ...labelBox(m) }];
});
const clash = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
const narrowRoster = (n, verify) => {
  const agents = ids6.slice(0, n).map((id, i) => ({ id, title: `The ${id.slice(14)} role with a long title`, tier: verify && i === n - 1 ? 'verify' : 'execute' }));
  const procs = agents.flatMap((a, i) => [...Array([4, 6, 1, 0, 9, 3][i])].map((_, k) =>
    ({ id: `${a.id}-p${k}`, title: `Procedure ${i}.${k} with a long name`, agent: a.id, policies: [] })));
  return { agents, procs };
};
const findingsAt = (width, n, verify) => {
  const { agents, procs } = narrowRoster(n, verify);
  const height = mapHeight(procs, agents, width);
  const { nodes } = layoutMap(agents, procs, [], width, height);
  const out = [], boxes = boxesOf(nodes);
  if (nodes.filter((m) => m.kind !== 'policy').length !== agents.length + procs.length) out.push('a role or procedure is missing');
  for (const b of boxes) if (b.x0 < 0 || b.x1 > width || b.y0 < 0 || b.y1 > height)
    out.push(`${b.id} ${b.what} leaves the ${width}x${height} canvas (${b.x0}..${b.x1}, ${b.y0}..${b.y1})`);
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.id === b.id || (a.what === 'dot' && b.what === 'dot')) continue;
    if (clash(a, b)) out.push(`${a.id} ${a.what} overlaps ${b.id} ${b.what}`);
  }
  const dots = nodes.filter((m) => m.kind !== 'policy');
  for (let i = 0; i < dots.length; i++) for (let j = i + 1; j < dots.length; j++) {
    const a = dots[i], b = dots[j];
    if (Math.hypot(a.x - b.x, a.y - b.y) < a.r + b.r + 4) out.push(`${a.id} and ${b.id} touch`);
  }
  return out;
};

test('at 300 to 600px, one to six roles with and without a verify role: no role, procedure or label overlaps another or leaves the map', () => {
  const failed = [];
  for (let width = 300; width <= 600; width += 4) for (let n = 1; n <= 6; n++) for (const verify of [false, true]) {
    const got = findingsAt(width, n, verify);
    if (got.length) failed.push(`${n} roles${verify ? ' with a verify role' : ''} at ${width}px: ${got.length} findings, first ${got[0]}`);
  }
  assert.deepEqual(failed.slice(0, 5), [], `${failed.length} layouts fail`);
});

test('below about 510px every role takes a row of its own, a verify role last, with its procedures in one column to its right', () => {
  assert.equal(narrowAt(500), true);
  assert.equal(narrowAt(560), false);
  for (const width of [300, 375, 480, 500]) for (let n = 1; n <= 6; n++) for (const verify of [false, true]) {
    const at = `${n} roles${verify ? ' with a verify role' : ''} at ${width}px`;
    const { agents, procs } = narrowRoster(n, verify);
    const { nodes } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width));
    const roles = nodes.filter((m) => m.kind === 'agent');
    assert.equal(new Set(roles.map((m) => m.x)).size, 1, `${at}: roles share one x`);
    assert.equal(new Set(roles.map((m) => m.y)).size, n, `${at}: one role per row`);
    if (verify) assert.equal(roles.reduce((a, b) => (b.y > a.y ? b : a)).id, agents[n - 1].id, `${at}: the verify role is lowest`);
    for (const p of nodes.filter((m) => m.kind === 'procedure')) {
      const owner = roles.find((m) => m.id === procs.find((q) => q.id === p.id).agent);
      assert.ok(p.anchor === 'start' && p.x > owner.x, `${at}: ${p.id} stands right of its role`);
    }
  }
});

const relationsOf = (agents) => {
  const hub = agents[agents.length - 1];
  const toHub = agents.slice(0, -1).map((a) => ({ from: hub.id, to: a.id, type: 'RETURNS_TO' }));
  const chain = agents.slice(0, -1).slice(1).map((a, i) => ({ from: agents[i].id, to: a.id, type: 'PREREQUISITE_OF' }));
  return [...toHub, ...chain];
};
const traced = (nodes, links) => {
  const at = new Map(nodes.map((n) => [n.id, n]));
  return links.filter((l) => at.has(l.from) && at.has(l.to) && l.type !== 'ABOUT').flatMap((l) => {
    const a = at.get(l.from), b = at.get(l.to), steps = Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / 2);
    return [...Array(steps + 1)].map((_, i) => ({ ...bentPoint(a, b, l.bend || 0, i / steps), from: l.from, to: l.to }));
  });
};
const inside = (p, b, m) => p.x > b.x0 - m && p.x < b.x1 + m && p.y > b.y0 - m && p.y < b.y1 + m;
const realRoster = (n, verify, titles) => {
  const agents = ids6.slice(0, n).map((id, i) => ({ id, title: titles ? titles(i) : id.slice(14)[0].toUpperCase() + id.slice(15), tier: verify && i === n - 1 ? 'verify' : 'execute' }));
  const procs = agents.flatMap((a, i) => [...Array([4, 2, 5, 3, 1, 3][i])].map((_, k) => ({ id: `${a.id}-p${k}`, title: `Step ${i}.${k} of the work`, agent: a.id, policies: [] })));
  return { agents, procs };
};
const longTitle = (i) => `The ${ids6[i].slice(14)} role with a long title`;

test('a hub label never sits on a line or on another hub label, at 560, 760 and 960px and in the phone column', () => {
  const findings = [];
  for (const width of [300, 390, 500, 560, 760, 960]) for (let n = 1; n <= 6; n++) for (const verify of [false, true]) for (const titles of [undefined, longTitle]) {
    const { agents, procs } = realRoster(n, verify, titles);
    const { nodes, links } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width), relationsOf(agents));
    const hubs = nodes.filter((m) => m.kind === 'agent'), lines = traced(nodes, links), at = `${n} roles${verify ? ' with a verify role' : ''} at ${width}px${titles ? ' long titles' : ''}`;
    for (const h of hubs) {
      const box = labelBox(h);
      const hit = lines.find((p) => inside(p, box, 2));
      if (hit) findings.push(`${at}: the label of ${h.id} is crossed by the line ${hit.from} to ${hit.to}`);
      if (!titles && h.text.lines[0] !== h.label) findings.push(`${at}: ${h.id} label is cut to "${h.text.lines[0]}"`);
      if (h.text.lines[0].length < 2) findings.push(`${at}: ${h.id} label is empty`);
    }
    for (let i = 0; i < hubs.length; i++) for (let j = i + 1; j < hubs.length; j++) if (clash(labelBox(hubs[i]), labelBox(hubs[j])))
      findings.push(`${at}: labels of ${hubs[i].id} and ${hubs[j].id} overlap`);
  }
  assert.deepEqual(findings.slice(0, 6), [], `${findings.length} findings`);
});

test('a hub label sits above its dot in the upper rows, below the lowest hub, and left of the dot in the phone column', () => {
  for (const width of [560, 760, 960]) {
    const { agents, procs } = realRoster(3, true);
    const { nodes } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width));
    const hubs = nodes.filter((m) => m.kind === 'agent'), low = Math.max(...hubs.map((m) => m.y));
    for (const h of hubs) {
      const box = labelBox(h);
      assert.ok(box.x0 <= h.x + 12 && box.x1 >= h.x - 12, `${width}px: ${h.id} label stays over its own dot`);
      if (h.y === low) assert.ok(h.text.y > h.y + DOT_R.agent, `${width}px: ${h.id} label is below its dot`);
      else assert.ok(h.text.y < h.y - DOT_R.agent, `${width}px: ${h.id} label is above its dot`);
    }
  }
  for (const width of [300, 390, 480]) {
    const { agents, procs } = realRoster(4, true);
    const { nodes } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width), relationsOf(agents));
    for (const h of nodes.filter((m) => m.kind === 'agent')) {
      assert.equal(h.text.anchor, 'end', `${width}px: ${h.id}`);
      assert.ok(h.text.x < h.x - DOT_R.agent && Math.abs(h.text.y - h.y) < 8, `${width}px: ${h.id} label is beside its dot, away from the procedures on the right`);
      assert.ok(nodes.filter((m) => m.kind === 'procedure').every((p) => p.x > h.x), `${width}px: procedures stand on the other side`);
    }
  }
});

test('the spacing constants are wider than before: hub spacing, row spacing and the minimum height', () => {
  const was = { 760: { across: 269.2, down: 120 }, 960: { across: 393.2, down: 120 } };
  const agents = [{ id: 'concept:agent-curator', title: 'Curator', tier: 'knowledge' }, { id: 'concept:agent-maker', title: 'Maker', tier: 'execute' },
    { id: 'concept:agent-checker', title: 'Checker', tier: 'verify' }];
  const count = { 'concept:agent-curator': 4, 'concept:agent-maker': 5, 'concept:agent-checker': 3 };
  const procs = agents.flatMap((a) => [...Array(count[a.id])].map((_, k) => ({ id: `${a.id}-p${k}`, title: `P${k}`, agent: a.id, policies: [] })));
  for (const width of [760, 960]) {
    const { nodes } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width));
    const [a, b, c] = ['curator', 'maker', 'checker'].map((k) => nodes.find((m) => m.id === `concept:agent-${k}`));
    assert.ok(b.x - a.x > was[width].across, `${width}px: the two roles stand ${b.x - a.x}px apart`);
    assert.ok(c.y - a.y > was[width].down, `${width}px: the hub stands ${c.y - a.y}px below the row`);
  }
  assert.equal(mapHeight([], [], 760), 560);
  assert.equal(mapHeight(procs.slice(0, 2), agents.slice(0, 2), 760), 560);
});

test('a procedure label too long for one line wraps to two lines and is not cut', () => {
  const title = 'Hand the package to the checker';
  assert.ok(textWidth(title) > 120);
  const lines = wrapLabel(title, 120);
  assert.equal(lines.length, 2);
  assert.equal(lines.join(' '), title);
  assert.ok(lines.every((l) => textWidth(l) <= 120 && !l.includes('…')));
  assert.deepEqual(wrapLabel('Short', 120), ['Short']);
  const korean = '합격 기준 줄을 번호로 읽기';
  assert.ok(textWidth(korean) > 120);
  assert.deepEqual(wrapLabel(korean, 120), ['합격 기준 줄을', '번호로 읽기']);
  assert.ok(wrapLabel('A'.repeat(60), 120).every((l) => textWidth(l) <= 120), 'a word with no space is broken, not left wide');
  const tooLong = wrapLabel(`${title} and then write down what it found in the record`, 120);
  assert.equal(tooLong.length, 2);
  assert.ok(tooLong[1].endsWith('…'), 'only what does not fit in two lines is cut');
  assert.equal(fitLabel('Maker', 100, true), 'Maker');
  assert.ok(fitLabel('The maker role with a long title', 100, true).endsWith('…'));
  assert.ok(textWidth(fitLabel('The maker role with a long title', 100, true), true) <= 100);
});

test('on the map a long procedure title takes two lines with every word, and a short one stays on one line', () => {
  const agents = [{ id: 'concept:agent-maker', title: 'Maker', tier: 'execute' }];
  const procs = ['Short', 'Hand the package to the checker', 'Keep the graph honest'].map((title, k) =>
    ({ id: `concept:procedure-${k}`, title, agent: 'concept:agent-maker', policies: [] }));
  for (const width of [300, 390, 560, 760, 960]) {
    const { nodes } = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width));
    const lines = (t) => nodes.find((m) => m.label === t).text.lines;
    assert.deepEqual(lines('Short'), ['Short'], `${width}px`);
    assert.equal(lines('Hand the package to the checker').join(' '), 'Hand the package to the checker', `${width}px: nothing is cut`);
    assert.ok(lines('Hand the package to the checker').length <= 2, `${width}px`);
    assert.ok(nodes.filter((m) => m.kind === 'procedure').every((m) => labelBox(m).x0 >= 0 && labelBox(m).x1 <= width), `${width}px: labels stay inside`);
  }
  const wide = layoutMap(agents, procs, [], 960, mapHeight(procs, agents, 960)).nodes.find((m) => m.label.startsWith('Hand'));
  assert.equal(wide.text.lines.length, 2);
  assert.equal(LINE_H, 15);
});

test('above the fold threshold procedures start folded, the picked agent opens, names wrap whole and shared lines bundle', () => {
  const n = 27, agents = [...Array(n)].map((_, i) => ({ id: `concept:agent-s${String(i).padStart(2, '0')}`, title: `Structural reviewer with a long name ${i + 1}`, tier: i === 1 ? 'verify' : 'execute' }));
  const procs = agents.flatMap((a) => [0, 1, 2].map((k) => ({ id: `concept:procedure-${a.id.slice(14)}-${k}`, title: `Step ${k + 1}`, agent: a.id, policies: [] })));
  const rel = agents.slice(1).map((a) => ({ from: a.id, to: agents[0].id, type: 'RETURNS_TO' }));
  assert.equal(FOLD_AT, 8);
  assert.ok(foldsAt(agents) && !foldsAt(agents.slice(0, FOLD_AT)));
  for (const [width, limit] of [[860, 1000], [358, 1800]]) {
    const folded = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width, null, rel), rel);
    assert.equal(folded.nodes.filter((x) => x.kind === 'procedure').length, 0);
    assert.ok(mapHeight(procs, agents, width, null, rel) <= limit, `${width}: ${mapHeight(procs, agents, width, null, rel)}`);
    for (const a of folded.nodes) {
      assert.equal(a.text.lines.join(' '), a.label);
      const b = labelBox(a);
      assert.ok(b.x0 >= 0 && b.x1 <= width, `${a.id} label stays inside ${width}`);
    }
    const lines = folded.links.filter((l) => l.type === 'RETURNS_TO');
    assert.equal(lines.length, n - 1);
    assert.ok(lines.every((l) => l.soft && l.via && l.via.x >= 0 && l.via.x <= width));
    const open = layoutMap(agents, procs, [], width, mapHeight(procs, agents, width, agents[5].id, rel), rel, agents[5].id);
    assert.deepEqual(open.nodes.filter((x) => x.kind === 'procedure').map((x) => x.id), procs.filter((p) => p.agent === agents[5].id).map((p) => p.id));
    assert.ok(mapHeight(procs, agents, width, agents[5].id, rel) > mapHeight(procs, agents, width, null, rel));
  }
  const few = agents.slice(0, 3), fewRel = rel.slice(0, 2).map((r) => ({ ...r, from: few[1].id }));
  assert.ok(SOFT_AT > 1 && layoutMap(few, procs.filter((p) => few.some((a) => a.id === p.agent)), [], 760).nodes.some((x) => x.kind === 'procedure'));
  assert.equal(layoutMap(few, [], [], 760, undefined, fewRel).links.some((l) => l.soft), false);
});

test('agentOverlaps detects identical tier/rung/deny profiles and >= 50% shared procedures', () => {
  const a = { id: 'concept:agent-a', title: 'Alpha', tier: 'execute', mission: '', domain: 'agent', decisions: [],
    props: { tier: 'execute', rung: 'strong', capabilities: { deny: ['fs.delete', 'net.write'] } } };
  const b = { id: 'concept:agent-b', title: 'Beta', tier: 'execute', mission: '', domain: 'agent', decisions: [],
    props: { tier: 'execute', rung: 'strong', capabilities: { deny: ['net.write', 'fs.delete'] } } };
  const c = { id: 'concept:agent-c', title: 'Gamma', tier: 'verify', mission: '', domain: 'agent', decisions: [],
    props: { tier: 'verify', rung: 'fast', capabilities: { deny: [] } } };
  const procs = [
    { id: 'concept:procedure-p1', title: 'P1', agent: a.id, policies: [], one_liner: '', props: {}, domain: 'agent', rev: 1, decisions: [] },
    { id: 'concept:procedure-p2', title: 'P2', agent: a.id, policies: [], one_liner: '', props: {}, domain: 'agent', rev: 1, decisions: [] },
    { id: 'concept:procedure-p1', title: 'P1', agent: c.id, policies: [], one_liner: '', props: {}, domain: 'agent', rev: 1, decisions: [] },
  ];
  const got = agentOverlaps([a, b, c], procs);
  assert.ok(got.get(a.id).some((o) => o.peerId === b.id && o.sameProfile));
  assert.ok(got.get(b.id).some((o) => o.peerId === a.id && o.sameProfile));
  assert.ok(got.get(a.id).some((o) => o.peerId === c.id && !o.sameProfile && o.sharedProcedures === 1 && o.totalProcedures === 2));
  assert.ok(got.get(c.id).some((o) => o.peerId === a.id && !o.sameProfile && o.sharedProcedures === 1 && o.totalProcedures === 1));
  assert.equal(got.get(b.id).some((o) => o.peerId === c.id), false);
});

test('isUnusedRole enforces 14-day grace period and requires explicit zero run_stats', () => {
  assert.equal(isUnusedRole({ createdAt: '2026-11-27T00:00:00Z', recentRuns30d: 0 }, '2026-12-11'), true);
  assert.equal(isUnusedRole({ createdAt: '2026-11-28', recentRuns30d: 0 }, '2026-12-11'), false);
  assert.equal(isUnusedRole({ createdAt: '2026-11-01', recentRuns30d: 2 }, '2026-12-11'), false);
  assert.equal(isUnusedRole({ createdAt: '2026-11-01', recentRuns30d: null }, '2026-12-11'), false);
  assert.equal(isUnusedRole({ createdAt: '', recentRuns30d: 0 }, '2026-12-11'), false);
});

test('readAgents propagates createdAt, rev, recentRuns30d and lastRunAt', () => {
  const roles = [{ id: 'concept:agent-maker', title: 'Maker', domain: 'agent' }];
  const reads = [{
    executed: true,
    node: { id: 'concept:agent-maker', title: 'Maker', domain: 'agent', rev: 4, temporal: { created_at: '2026-11-01T10:00:00Z' }, props: { tier: 'execute', rung: 'strong' } },
    run_stats: { recent_runs_30d: 3, last_run_at: '2026-12-10' },
  }];
  const got = readAgents(roles, reads);
  assert.equal(got.agents[0].createdAt, '2026-11-01T10:00:00Z');
  assert.equal(got.agents[0].rev, 4);
  assert.equal(got.agents[0].recentRuns30d, 3);
  assert.equal(got.agents[0].lastRunAt, '2026-12-10');
});
