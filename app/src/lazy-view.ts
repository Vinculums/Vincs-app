type ViewModule = typeof import("./surfaces/view");

let loaded: ViewModule | undefined;

export function loadView(): Promise<ViewModule> {
  return import("./surfaces/view").then((m) => (loaded = m));
}

export function loadedView(): ViewModule | undefined {
  return loaded;
}
