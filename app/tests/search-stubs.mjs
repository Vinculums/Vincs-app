import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

export const NAV_URL = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const ids = await tsUrl('agent-ids.ts');
export const RESULTS_URL = await tsUrl('search-results.ts', {
  './agent-ids': ids,
  './agent-deeplink': await tsUrl('agent-deeplink.ts', { './agent-ids': ids }),
  './nav-state': NAV_URL,
});
export const searchViewUrl = (copy = COPY_STUB, components = COMPONENTS_STUB) =>
  tsUrl('search-view.ts', { './copy': copy, './components': components, './search-results': RESULTS_URL });
export const OPEN_STUB = `
export const hereOf = () => null;
export const runAct = (a) => { (globalThis.__opened ||= []).push(a); };
export const openHit = (h) => { (globalThis.__opened ||= []).push(h); };
export const openNodeHere = (id, d) => { (globalThis.__opened ||= []).push({ node: id, domain: d }); };`;
