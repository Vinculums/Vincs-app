export const LAYER_SELECTOR = '.sheet-scrim, [aria-modal="true"]';

type LayerLike = { matches(selector: string): boolean; closest(selector: string): unknown };

export function topLayerOf<T extends LayerLike>(candidates: ArrayLike<T>): T | null {
  for (let i = candidates.length - 1; i >= 0; i--) {
    const el = candidates[i];
    if (el.matches(".sheet-scrim") || !el.closest(".sheet-scrim")) return el;
  }
  return null;
}

export const MENU_SELECTOR = ".ctx-menu, .space-menu, .topic-pop, #tb-modemenu, .cmp-pop, .card-menu, .cm-insert, .cm-assist-menu";
export const MENU_OPENER_SELECTOR = '.space-switch[aria-expanded="true"], button[data-pop][aria-expanded="true"]';
const SCREEN_SELECTOR = '#palette, [aria-modal="true"]';

type Probe = { closest(selector: string): unknown; getClientRects(): { length: number } };
type Root = { querySelectorAll(selector: string): ArrayLike<Probe> };

const shown = (el: Probe): boolean => !el.closest("[hidden]") && el.getClientRects().length > 0;

export function menuOpenIn(root: Root): boolean {
  return Array.from(root.querySelectorAll(MENU_SELECTOR)).some(shown);
}

export function openLayerIn(root: Root): boolean {
  return menuOpenIn(root)
    || Array.from(root.querySelectorAll(SCREEN_SELECTOR)).some((el) => !el.closest(".sheet-scrim") && shown(el));
}
