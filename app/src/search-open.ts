import { go, modeOf, navMode } from "./nav-state";
import { hitAct, nodeAct, type Act, type Hit, type Here } from "./search-results";

export const hereOf = (hash: string): Here | null => modeOf(hash);

export function runAct(act: Act): void {
  if ("entry" in act) { void go(act.entry); return; }
  if (location.hash !== act.hash) location.hash = act.hash;
}

export const openHit = (hit: Hit): void => runAct(hitAct(hit, hereOf(location.hash), navMode()));

export const openNodeHere = (id: string, domain?: string): void =>
  runAct(nodeAct(id, hereOf(location.hash), navMode(), domain));
