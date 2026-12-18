import { tsUrl, COPY_STUB, COMPONENTS_STUB } from '../ts-load.mjs';
import { El } from '../mini-dom.mjs';

const names = (list) => list.split(' ').map((n) => `export const ${n} = () => {};`).join('\n');

let apiUrl;
export function realApi() {
  apiUrl ??= tsUrl('api.ts', {
    './view-session-cache': 'export const viewSessionCache = { clear() {} };',
    './packchunks': names('chunkPack'),
    './self-hosted': names('noteMe'),
    './api-error': 'export class ApiError extends Error {}',
    './import-plan': names('addLanding addPreview chunkOperationId emptyLanding emptyPreview packNodeIds previewRequests splitForPreview'),
    './api-config': `export const cfg = {}; ${names('WEB dataMode accountMode shellInvoke messageOf logError IN_SHELL remote accountTag bindSpaceToAccount onSpaceChangedElsewhere')}`,
    './api-space': names('isCommunitySpace canAdminHere canWriteHere teamsApi communitiesApi spaceName spaceKey writeSpaceToAddress adoptSpaceFromAddress'),
    './conversion-inventory': names('waitForInventory'),
    './api-transport': names('CSRF_COOKIE csrfToken webFetch sidecarOnly accountCall call searchCall localCall hasTeamCredential bindTeamCredential forgetMemberKey'),
  });
  return apiUrl;
}

const apiStub = async () => `
export { docMidWrite, storeDownReason } from ${JSON.stringify(await realApi())};
export const api = {
  docGet: (...a) => globalThis.__doc.docGet(...a),
  docPut: (...a) => globalThis.__doc.docPut(...a),
  docHighlights: async () => ({ executed: false }),
  docContext: (...a) => (globalThis.__doc.docContext || (async () => ({ executed: false })))(...a),
};
export const cfg = { owner: 'u', team: '' };
export const logError = () => {};
export const viewScope = () => ({ key: 'k' });
export const isCommunitySpace = () => false;
export const canWriteHere = async () => globalThis.__doc.canWrite ?? true;
export const shellInvoke = async () => null;`;

const EDITOR_STUB = `
export const renderMarkdown = (s) => String(s);
export const mountDocEditor = (...a) => globalThis.__doc.mountEditor(...a);
export const openDocSheet = (...a) => { (globalThis.__doc.sheets ||= []).push(a); };
export const disposeEditorsIn = (...a) => (globalThis.__doc.disposeEditorsIn || (() => Promise.resolve()))(...a);`;

export async function loadReader(body) {
  const rail = await tsUrl('surfaces/view-rail.ts', {
    '../copy': COPY_STUB,
    '../doc-editor': EDITOR_STUB,
    '../float-panel': 'export const closeFloatPanel = () => {};',
    '../view-prefs': 'export const RAIL_MIN = 16, RAIL_MAX = 120; export const loadPrefs = () => ({ railW: 24 }); export const savePrefs = () => {};',
  });
  const reader = await tsUrl('surfaces/view-reader.ts', {
    '../api': await apiStub(),
    '../copy': COPY_STUB,
    '../doc-title': await tsUrl('doc-title.ts', { './copy': COPY_STUB }),
    '../components': COMPONENTS_STUB,
    '../doc-editor': EDITOR_STUB,
    '../rich-blocks': 'export const hydrateRich = () => {};',
    '../vinc-loaders.js': 'export const loaderInline = (s) => String(s);',
    '../topic-detail': 'export const detailState = () => "ready"; export const detailFailure = () => "failed";',
    './view-ask': 'export const wireAsk = () => () => {}; export const askRowHTML = () => ""; export const docAskItems = () => [];',
    './view-cards': 'export const detailErrorHTML = () => "";',
    '../node-basics': 'export const drawBasics = () => {};',
  });
  const { createRail } = await import(rail);
  const { createReader } = await import(reader);

  const detail = new El('div');
  body.append(detail);
  const el = new El('div');
  el.style.setProperty = () => {};
  const railGrip = new El('div');
  const host = { detail, isLive: () => true, dropPick() {}, lastNode: () => null, noteTitle() {} };
  const r = createRail(host, { el, shell: null, docpane: null, railGrip });
  Object.assign(host, {
    openRail: () => r.openRail(), closeRail: () => r.closeRail(), closePanel: () => r.closeRail(),
    railHeadHTML: (c) => r.railHeadHTML(c), wireRailHead: () => r.wireRailHead(),
    railRevision: () => r.revision, railFull: () => r.full,
    dropRailAskCounts() {}, railAskCounts: () => null, canBack: () => false, back() {}, openPanel() {}, openDoc() {},
    go: async (e) => { (globalThis.__doc.panes ||= []).push([e.via, e.id, e.domain, e.open]); return true; },
  });
  const rd = createReader(host, {});
  return { reader: rd, detail, rail: r };
}

export async function loadDocEditor() {
  return import(await tsUrl('doc-editor.ts', {
    './api': await apiStub(),
    './copy': COPY_STUB,
    './doc-title': await tsUrl('doc-title.ts', { './copy': COPY_STUB }),
    './rich-blocks': 'export const hydrateRich = () => {};',
    './components': COMPONENTS_STUB,
    './vinc-loaders.js': 'export const loaderRows = () => "";',
    './cm-insert': names('tableCaret tableMarkdown'),
    './codemirror-editor': 'export const mountEditor = (...a) => globalThis.__doc.mountCm(...a);',
    './authoring': 'export {};',
    './extract-list': names('offerExtraction'),
    './node-composer': 'export {};',
    './doc-delete': 'export {};',
    './lnb': 'export {};',
  }));
}

export async function loadDocMidWrite() {
  return (await import(await realApi())).docMidWrite;
}

export const MID_WRITE = { executed: false, error: 'document is incomplete: 0 of 27 chunks are present', chunks: 0, chunk_count: 27 };
export const FAILED = { executed: false, error: 'unknown document' };
export const GOOD = { executed: true, text: '# T\n\nbody\n', title: 'T', content_hash: 'h1', verified: true };

export function watchTimers() {
  const { setTimeout: st, setInterval: si } = globalThis;
  const seen = [];
  globalThis.setTimeout = (f, ms, ...a) => { seen.push(['timeout', ms]); return st(f, ms, ...a); };
  globalThis.setInterval = (f, ms, ...a) => { seen.push(['interval', ms]); return si(f, ms, ...a); };
  return { stop() { globalThis.setTimeout = st; globalThis.setInterval = si; return seen; } };
}
