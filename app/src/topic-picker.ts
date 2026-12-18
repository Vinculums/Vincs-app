export function placePopover(el: HTMLElement, anchor: HTMLElement, minRem = 22): void {
  const a = anchor.getBoundingClientRect();
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
  const gap = rem / 4, edge = rem / 2;
  const width = Math.min(Math.max(minRem * rem, a.width), innerWidth - edge * 2);
  const left = Math.max(edge, Math.min(a.left, innerWidth - edge - width));
  const below = innerHeight - a.bottom - gap - edge, above = a.top - gap - edge;
  const up = below < innerHeight * .4 && above > below;
  const room = Math.round(Math.min(innerHeight * .6, up ? above : below));
  el.style.left = `${Math.round(left)}px`;
  el.style.width = `${Math.round(width)}px`;
  el.style.maxHeight = `${Math.max(room, 8 * rem)}px`;
  if (up) { el.style.top = ""; el.style.bottom = `${Math.round(innerHeight - a.top + gap)}px`; }
  else { el.style.bottom = ""; el.style.top = `${Math.round(a.bottom + gap)}px`; }
}
