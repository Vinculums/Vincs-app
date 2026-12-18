type Josa = "은" | "이" | "을" | "과" | "으로";
const JOSA: Record<Exclude<Josa, "으로">, [string, string]> = {
  은: ["은", "는"], 이: ["이", "가"], 을: ["을", "를"], 과: ["과", "와"],
};
function coda(w: string): "none" | "rieul" | "other" {
  const t = w.replace(/[\s'"’”)\]}>.,·]+$/u, "");
  const c = t.slice(-1), code = c.charCodeAt(0);
  if (code >= 0xac00 && code <= 0xd7a3) {
    const jong = (code - 0xac00) % 28;
    return jong === 0 ? "none" : jong === 8 ? "rieul" : "other";
  }
  if (/\d/.test(c)) return "178".includes(c) ? "rieul" : "036".includes(c) ? "other" : "none";
  const word = (t.match(/[A-Za-z]+$/) || [""])[0];
  if (word.length > 1 && word === word.toUpperCase()) {
    const L = word.slice(-1);
    return L === "L" || L === "R" ? "rieul" : L === "M" || L === "N" ? "other" : "none";
  }
  const lw = word.toLowerCase();
  if (/(m|n|ng)$/.test(lw)) return "other";
  if (/le?$/.test(lw)) return "rieul";
  return "none";
}
export function j(w: string, p: Josa): string {
  const c = coda(w);
  if (p === "으로") return c === "other" ? "으로" : "로";
  return JOSA[p][c === "none" ? 1 : 0];
}
