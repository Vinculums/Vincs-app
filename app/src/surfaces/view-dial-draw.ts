export type Pt = [number, number];
export interface End { x: number; y: number; r: number; c: string }
export interface Seg { x0: number; y0: number; x1: number; y1: number; svg: string }

export const f1 = (n: number): string => n.toFixed(1);
export const mix = (c: string, p: number): string => `color-mix(in srgb, ${c} ${p}%, var(--c-card))`;

export function shape(kind: string, x: number, y: number, r: number, fill: string, hollow = false): string {
  const st = hollow ? `fill="none" style="stroke:${fill}" stroke-width="1.6"` : `style="fill:${fill}"`;
  if (kind === "doc") return `<g><circle cx="${x}" cy="${y}" r="${r}" ${st}/><rect x="${f1(x - r * .42)}" y="${f1(y - r * .12)}" width="${f1(r * .84)}" height="${f1(r * .24)}" rx="${f1(r * .1)}" style="fill:${hollow ? fill : "var(--c-card)"}"/></g>`;
  if (kind === "decision") { const d = r * 1.25; return `<path d="M${x} ${f1(y - d)}L${f1(x + d)} ${y}L${x} ${f1(y + d)}L${f1(x - d)} ${y}Z" ${st}/>`; }
  if (kind === "record") { const s = r * .9; return `<rect x="${f1(x - s)}" y="${f1(y - s)}" width="${f1(2 * s)}" height="${f1(2 * s)}" rx="${f1(r * .25)}" ${st}/>`; }
  if (kind === "datum" || kind === "entity") { const s = r * .95; return `<rect x="${f1(x - s)}" y="${f1(y - s)}" width="${f1(2 * s)}" height="${f1(2 * s)}" rx="${f1(r * .45)}" ${st}/>`; }
  if (kind === "episode") { const h = r * 1.2; return `<path d="M${x} ${f1(y - h)}L${f1(x + h * 1.05)} ${f1(y + h * .75)}L${f1(x - h * 1.05)} ${f1(y + h * .75)}Z" ${st} stroke-linejoin="round"/>`; }
  if (kind === "bridge") {
    const k = r * .7, w = Math.max(1.6, r * .36).toFixed(2);
    return `<g><path d="M${f1(x - k)} ${f1(y - k)}A${r} ${r} 0 0 1 ${f1(x + k)} ${f1(y - k)}M${f1(x + k)} ${f1(y + k)}A${r} ${r} 0 0 1 ${f1(x - k)} ${f1(y + k)}" fill="none" style="stroke:${fill}" stroke-width="${w}" stroke-linecap="round"/><circle cx="${x}" cy="${y}" r="${(r * .33).toFixed(2)}" style="fill:${fill}"/></g>`;
  }
  return `<circle cx="${x}" cy="${y}" r="${r}" ${st}/>`;
}

function arcPts(cx: number, cy: number, r: number, mid: number, half: number, n = 6): Pt[] {
  const o: Pt[] = [];
  for (let q = 0; q <= n; q++) { const a = mid - half + (2 * half * q) / n; o.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]); }
  return o;
}

export function ray(id: string, a: End, b: End, w0 = 2.6, w1 = .6): Seg {
  const th = Math.atan2(b.y - a.y, b.x - a.x), ra = a.r + 4, rb = b.r + 4;
  const pts = [...arcPts(a.x, a.y, ra, th, Math.asin(Math.min(.95, w0 / ra))), ...arcPts(b.x, b.y, rb, th + Math.PI, Math.asin(Math.min(.95, w1 / rb))).reverse()];
  const x0 = a.x + Math.cos(th) * ra, y0 = a.y + Math.sin(th) * ra, x1 = b.x - Math.cos(th) * rb, y1 = b.y - Math.sin(th) * rb;
  return { x0, y0, x1, y1, svg: `<defs><linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${f1(x0)}" y1="${f1(y0)}" x2="${f1(x1)}" y2="${f1(y1)}"><stop offset="0" style="stop-color:${mix(a.c, 85)}"/><stop offset="1" style="stop-color:${mix(b.c, 35)}"/></linearGradient></defs><polygon points="${pts.map((p) => f1(p[0]) + "," + f1(p[1])).join(" ")}" style="fill:url(#${id})"/>` };
}

export function dline(a: End, b: End, c: string): Seg {
  const th = Math.atan2(b.y - a.y, b.x - a.x), x0 = a.x + Math.cos(th) * (a.r + 5), y0 = a.y + Math.sin(th) * (a.r + 5), x1 = b.x - Math.cos(th) * (b.r + 5), y1 = b.y - Math.sin(th) * (b.r + 5);
  return { x0, y0, x1, y1, svg: `<path d="M${f1(x0)} ${f1(y0)}L${f1(x1)} ${f1(y1)}" fill="none" style="stroke:${c}" stroke-width="1.4" stroke-dasharray="4 3"/>` };
}

export type BeadKind = "INHERITS" | "DERIVES" | "SUPERSEDES" | "REL";
export function bead(x: number, y: number, th: number, c: string, kind: BeadKind): string {
  const p = (dx: number, dy: number): Pt => [x + Math.cos(th) * dx - Math.sin(th) * dy, y + Math.sin(th) * dx + Math.cos(th) * dy], F = (q: Pt) => `${f1(q[0])} ${f1(q[1])}`;
  let d = `M${F(p(-1.5, -4))}L${F(p(2.5, 0))}L${F(p(-1.5, 4))}`, extra = "";
  if (kind === "INHERITS") d += `M${F(p(-6, -4))}L${F(p(-6, 4))}`;
  if (kind === "SUPERSEDES") d = `M${F(p(-4.5, -4))}L${F(p(-.5, 0))}L${F(p(-4.5, 4))}M${F(p(.5, -4))}L${F(p(4.5, 0))}L${F(p(.5, 4))}`;
  if (kind === "DERIVES") { const q = p(-6.5, 0); extra = `<circle cx="${f1(q[0])}" cy="${f1(q[1])}" r="2.2" style="fill:var(--c-card);stroke:${c}" stroke-width="1.4"/>`; }
  return `<path d="${d}" fill="none" style="stroke:${c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>${extra}`;
}

export function hubArcs(R: number, cols: readonly string[]): string {
  const k = cols.length, half = Math.min(Math.PI / k - .25, 1.1);
  return cols.map((c, i) => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / k, P2 = (t: number) => `${f1(Math.cos(t) * R)} ${f1(Math.sin(t) * R)}`;
    return `<path d="M${P2(a - half)}A${R} ${R} 0 0 1 ${P2(a + half)}" fill="none" style="stroke:${c}" stroke-width="2.4" stroke-linecap="round"/>`;
  }).join("");
}

export const short = (s: string, n: number): string => (s.length > n ? s.slice(0, n - 1) + "…" : s);
