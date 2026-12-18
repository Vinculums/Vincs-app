export type ViewHooks = {
  share: () => void;
  openNode: (id: string, domain?: string) => void;
  openDoc: (docId: string, nodeId?: string, domain?: string, chunkIndex?: number) => void;
  newDoc?: (topic?: string) => void;
  reveal?: (id: string, domain?: string, label?: string) => Promise<void>;
  openNodePane?: (id: string, domain?: string, label?: string) => Promise<void>;
  context?: () => { topic: string; nodeId: string };
  pickNode?: (cb: ((id: string, title: string) => void) | null) => void;
};

let hooks: ViewHooks | null = null;

export function setViewHooks(h: ViewHooks | null) {
  hooks = h;
  if (!h) setGraphTools(null);
}

export function viewHooks(): ViewHooks | null {
  return hooks;
}

let graphTools: HTMLElement | null = null;

export function setGraphTools(el: HTMLElement | null) {
  if (graphTools && graphTools !== el) graphTools.remove();
  graphTools = el;
  const slot = document.getElementById("view-tools");
  if (slot && el && el.parentElement !== slot) slot.append(el);
}

export function refreshGraphTools() {
  if (!hooks) setGraphTools(null);
}
