export function rng(seed) {
  let s = seed | 0;
  const next = () => {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  next.int = (n) => Math.floor(next() * n);
  next.pick = (arr) => arr[next.int(arr.length)];
  next.chance = (p) => next() < p;
  next.many = (lo, hi, f) => Array.from({ length: lo + next.int(hi - lo + 1) }, f);
  return next;
}

export function shrink(parts, failing) {
  let cur = parts.slice();
  for (let changed = true; changed;) {
    changed = false;
    for (let k = 0; k < cur.length; k++) {
      const cand = cur.slice(0, k).concat(cur.slice(k + 1));
      if (cand.length && failing(cand)) { cur = cand; changed = true; k--; }
    }
  }
  return cur;
}
