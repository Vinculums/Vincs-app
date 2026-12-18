export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as { tagName?: string; isContentEditable?: boolean } | null;
  if (!el) return false;
  return el.tagName === "INPUT" || el.tagName === "TEXTAREA"
    || el.isContentEditable === true;
}

export type ShortcutKind = "surface" | "command";

export function shortcutsRest(
  kind: ShortcutKind,
  target: EventTarget | null,
  active: EventTarget | null,
  editorOpen = false,
): boolean {
  if (layerOnTop()) return true;
  if (kind === "command") return false;
  return editorOpen || isTypingTarget(target) || isTypingTarget(active);
}

export type LayerOpts = { alive: () => boolean; escape?: () => void; menu?: boolean };
const stack: LayerOpts[] = [];
export function pushLayer(opts: LayerOpts): () => void {
  const entry: LayerOpts = { ...opts };
  stack.push(entry);
  return () => { const i = stack.indexOf(entry); if (i >= 0) stack.splice(i, 1); };
}

function live(): LayerOpts[] {
  for (let i = stack.length - 1; i >= 0; i--) if (!stack[i].alive()) stack.splice(i, 1);
  return stack;
}

export function escapeTop(): boolean {
  const s = live();
  const top = s[s.length - 1];
  if (!top) return false;
  top.escape?.();
  return true;
}

export function closeMenuLayers(): void {
  for (const l of [...live()].reverse()) if (l.menu) l.escape?.();
}

const probes = new Set<() => boolean>();
export function restWhile(open: () => boolean): () => void {
  const entry = () => open();
  probes.add(entry);
  return () => { probes.delete(entry); };
}

function layerOnTop(): boolean {
  if (live().length > 0) return true;
  for (const open of probes) if (open()) return true;
  return false;
}
