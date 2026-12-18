import { tsUrl } from '../ts-load.mjs';

export async function dialUrls() {
  const vts = await tsUrl('view-time-state.ts');
  const time = await tsUrl('surfaces/view-dial-time.ts', { '../view-time-state': vts });
  const model = await tsUrl('surfaces/view-dial-model.ts', { './view-dial-time': time });
  const wing = await tsUrl('surfaces/view-dial-wing.ts', { './view-dial-model': model, './view-dial-time': time });
  const follow = await tsUrl('surfaces/view-dial-follow.ts', { './view-dial-model': model, './view-dial-wing': wing });
  const lines = await tsUrl('surfaces/view-dial-lines.ts');
  const scene = await tsUrl('surfaces/view-dial-scene.ts', { './view-dial-model': model, './view-dial-time': time });
  const seed = await tsUrl('surfaces/view-dial-seed.ts', { './view-dial-model': model, './view-dial-time': time, './view-dial-lines': lines, './view-dial-wing': wing, './view-dial-follow': follow });
  const layer = await tsUrl('graph-layer.ts');
  const data = await tsUrl('surfaces/view-dial-data.ts', { '../graph-layer': layer });
  const visit = await tsUrl('surfaces/view-dial-visit.ts', { './view-dial-model': model, './view-dial-wing': wing, './view-dial-follow': follow, './view-dial-time': time, './view-dial-lines': lines });
  return { time, model, wing, follow, lines, seed, data, visit, scene };
}

export async function loadDial() {
  const u = await dialUrls();
  const [T, M, W, F, L, S, D, N] = await Promise.all([u.time, u.model, u.wing, u.follow, u.lines, u.seed, u.data, u.scene].map((x) => import(x)));
  return { T, M, W, F, L, S, D, N };
}

const cls = (name, extra = {}) => ({ id: `concept:type.${name}`, k: 'concept', t: name, dl: true, ...extra });
const ent = (id, ty, extra = {}) => ({ id, k: 'entity', t: id, ty, dl: true, ...extra });
export const DIAL_DATA = {
  nodes: [
    cls('party'), cls('customer'), cls('supplier'), cls('reseller', { vu: '2026-11-30' }),
    cls('software'), cls('model'), cls('library'), cls('place'), cls('city'),
    ent('acme', ['customer']), ent('initech', ['customer', 'supplier']), ent('globex', ['customer'], { vu: '2026-06-30' }), ent('hooli', ['supplier']),
    ent('bge-m3', ['model']), ent('bge-m3-ko', ['model']), ent('onnx', ['library']), ent('seoul', ['city']), ent('crm-12', []),
    ...Array.from({ length: 10 }, (_, i) => ent(`m${i}`, ['model'])),
    { id: 'x6', k: 'decision', t: 'pay api uses onnx', ct: '2026-12-08' },
    { id: 'x1', k: 'decision', t: 'customer rule', ct: '2026-12-01' },
    { id: 'x5', k: 'decision', t: 'encoder', ct: '2026-11-01', vu: '2026-12-01' },
    { id: 'x9', k: 'decision', t: 'next plan', vf: '2026-12-20' },
    { id: 'x2', k: 'decision', t: 'pay in pounds', ct: '2026-11-20' },
    { id: 'q1', k: 'record', t: 'p95', ct: '2026-12-02' }, { id: 'q2', k: 'record', t: 'bench', ct: '2026-12-03' },
    { id: 'p2', k: 'episode', t: 'cve', ts: '2026-12-04' },
    { id: 'c1', k: 'concept', t: 'billing' },
  ],
  edges: [
    ...['customer', 'supplier', 'reseller'].map((k) => [`concept:type.${k}`, 'concept:type.party', 'INHERITS_FROM']),
    ...['model', 'library'].map((k) => [`concept:type.${k}`, 'concept:type.software', 'INHERITS_FROM']),
    ['concept:type.city', 'concept:type.place', 'INHERITS_FROM'],
    ['concept:type.supplier', 'concept:type.reseller', 'SUPERSEDES'],
    ['x6', 'onnx', 'ABOUT'], ['x1', 'concept:type.customer', 'ABOUT'], ['x2', 'acme', 'ABOUT'], ['p2', 'acme', 'ABOUT'], ['q1', 'x6', 'ATTACHES_TO'],
    ['x6', 'bge-m3-ko', 'RELATED_TO'], ['bge-m3-ko', 'bge-m3', 'DERIVES_FROM'], ['acme', 'hooli', 'RELATED_TO'],
  ],
};
