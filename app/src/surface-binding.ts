import { setViewHooks, setGraphTools } from "./view-hooks";
import { setLiveRefresher } from "./live";
import { setNavHost } from "./nav-state";

type Hook<F extends (v: never) => void> = NonNullable<Parameters<F>[0]>;

export type SurfaceBinding = {
  viewHooks?: Hook<typeof setViewHooks>;
  liveRefresher?: Hook<typeof setLiveRefresher>;
  graphTools?: Hook<typeof setGraphTools>;
  navHost?: Hook<typeof setNavHost>;
};
type Key = keyof SurfaceBinding;

const SETTERS: { [K in Key]-?: (v: NonNullable<SurfaceBinding[K]> | null) => void } = {
  viewHooks: setViewHooks,
  liveRefresher: setLiveRefresher,
  graphTools: setGraphTools,
  navHost: setNavHost,
};
const KEYS = Object.keys(SETTERS) as Key[];

const bound: SurfaceBinding = {};

function set<K extends Key>(k: K, v: SurfaceBinding[K] | undefined): void {
  if (v === undefined) delete bound[k]; else bound[k] = v;
  (SETTERS[k] as (v: unknown) => void)(v ?? null);
}

export function bindSurface(binding: SurfaceBinding): () => void {
  const keys = Object.keys(binding) as Key[];
  for (const k of keys) set(k, binding[k]);
  return () => {
    for (const k of keys) if (bound[k] !== undefined && bound[k] === binding[k]) set(k, undefined);
  };
}

export function unbindSurface(): void {
  for (const k of KEYS) if (bound[k] !== undefined) set(k, undefined);
}

export function boundSurfaceKeys(): Key[] {
  return KEYS.filter((k) => bound[k] !== undefined);
}
