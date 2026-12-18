import { tsUrl, copyStub, COMPONENTS_STUB } from '../ts-load.mjs';
import { dialUrls } from './dial-fixture.mjs';

export const THEME_STUB = `export const topicJewels = {
  light: [0xb3261e, 0x1a5fb4, 0x2e7d32, 0xb26a00, 0x6a3fa0],
  dark: [0xff8a80, 0x82b1ff, 0x69f0ae, 0xffd180, 0xce93d8] };
export const palette = { light: { background: 0xf2f2f0, surface: 0xe9e9e6, card: 0xfbfbfa, text: 0x17171a, ring: 0x4a4f8c },
  dark: { background: 0x0a0a0a, surface: 0x121212, card: 0x1a1a1a, text: 0xededeb, ring: 0x8f96d9 } };`;

let built;
export function tintModules() {
  built ??= (async () => {
    const tint = await tsUrl('view-tint.ts', { './theme': THEME_STUB, './area-key': await tsUrl('area-key.ts') });
    return { tint, table: await tsUrl('topic-tint-table.ts', { './view-tint': tint }) };
  })();
  return built;
}

export const ICONS_STUB = `export const icon = (n) => '<svg data-icon="' + n + '"></svg>';`;
export const CHOICE_STUB = `export const toggleChoiceMenu = (anchor, o) => { globalThis.__choice = o; };`;

export async function loadDialMount(copy = '{}') {
  const t = await tintModules(), u = await dialUrls();
  const vts = await tsUrl('view-time-state.ts');
  const copyU = copyStub(copy);
  const shapes = await tsUrl('surfaces/view-compass-shapes.ts');
  const pop = await tsUrl('surfaces/view-dial-pop.ts', { '../copy': copyU, '../components': COMPONENTS_STUB, '../theme': THEME_STUB, '../topic-tint-table': t.table, '../view-tint': t.tint,
    './view-compass-shapes': shapes, './view-compass-pop': await tsUrl('surfaces/view-compass-pop.ts'), './view-dial-time': u.time });
  return import(await tsUrl('surfaces/view-dial.ts', {
    '../copy': copyU, '../components': COMPONENTS_STUB, '../icons': ICONS_STUB, '../choice-menu': CHOICE_STUB, '../topic-tint-table': t.table, '../view-tint': t.tint, '../view-time-state': vts,
    './view-dial-model': u.model, './view-dial-wing': u.wing, './view-dial-follow': u.follow, './view-dial-time': u.time, './view-dial-input': await tsUrl('surfaces/view-dial-input.ts'),
    './view-dial-lines': u.lines, './view-dial-seed': u.seed, './view-dial-data': u.data, './view-dial-visit': u.visit, './view-dial-ontology': await tsUrl('surfaces/view-dial-ontology.ts'),
    './view-dial-draw': await tsUrl('surfaces/view-dial-draw.ts'), './view-dial-scene': u.scene, './view-dial-pop': pop,
  }));
}
