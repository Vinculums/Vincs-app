// Vinc 로딩 모션 — 정본은 scripts/design/assets/motion/ 이고 앱·사이트 사본은 sync_out.py 가
// 복사한다(손으로 고치지 않는다). 스타일은 같은 자리의 vinc-loaders.css.
//
// 다섯 가지와 자리(근거: 그래프 `vinc.design.loading-motions`):
//   mark   — 앱 시작 · 로그인 넘김 · 큰 그래프 첫 열기 · 사이트 확인 카드(가운데, 글 한 줄)
//   branch — 그래프 읽기·배치 · 패널 · 커뮤니티 그래프(가운데, 글 한 줄)
//   link   — 글자 옆 · 단추 안 · 검색·Ask 대기 · 저장 중(인라인)
//   rows   — 곧 올 목록 자리(문서 홈 · 주제 트리 · 검색 결과 · 커뮤니티 목록)
// sync-sha256: ee2ac921b18165af2b118fd78e4df626c23385ce64d2e3aebe217d8dbc63dd89
//   track  — 개수가 있는 일(가져오기 · 재임베딩 · 이전 · 업데이트), total 0 이면 왕복
//
// 모두 문자열을 돌려준다(앱과 사이트가 innerHTML 로 그린다). 읽는 글은 role=status 로 말하고
// 그림은 aria-hidden 이다. 모션을 줄인 사람에게는 CSS 가 정지 화면을 보인다.

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function markSVG() {
  return '<span class="vl-mark" aria-hidden="true"><svg class="vl-mark-ring" viewBox="0 0 64 64" focusable="false">'
    + '<path style="--k:0" d="M30.03 2.18C24.86 2.76 19.41 5.23 16.39 9.62C15.06 11.57 14.16 13.98 13.45 16.23C13.18 17.11 12.31 19.84 12.77 20.6C13.28 21.44 15.86 22.5 16.81 23.04C17.6 23.48 19.33 24.64 20.24 24.31C20.65 24.16 22.05 22.44 22.5 22C23.25 21.27 24.03 20.76 24.94 20.27C25.7 19.91 26.44 19.56 27.24 19.28C27.86 19.06 28.52 18.89 29.17 18.76C30.81 18.43 32.75 18.32 34.39 18.66C35.26 18.85 36.46 19.34 37.32 19.28C37.77 19.25 38.1 19.04 38.37 18.69C39.03 17.87 39.65 16.09 40.11 15.09C41.14 12.81 42.27 10.58 43.33 8.31C43.92 7.05 44.71 6.27 43.2 5.37C39.32 3.06 34.53 1.83 30.03 2.18Z"/><path style="--k:3" d="M11.13 24.64C10.74 24.76 10.58 24.73 10.21 25C9.6 25.47 9.06 26.27 8.56 26.87C7.55 28.09 6.52 29.29 5.54 30.54C3.82 32.72 2.87 34.46 2.28 37.2C0.48 45.43 9.37 48.69 15.29 51.53C15.76 51.75 16.41 52.18 16.93 51.89C17.42 51.6 18.19 50.5 18.59 50.02C19.57 48.85 22.45 45.76 22.46 44.29C22.46 43.18 20.12 40.92 19.45 39.78C18.14 37.54 17.67 35.7 17.6 33.12C17.58 32.44 17.6 31.8 17.71 31.13C17.87 30.13 18.55 28.35 17.96 27.48C17.14 26.28 12.6 24.88 11.13 24.64Z"/><path style="--k:2" d="M58.62 27.49C56.79 27.59 47.74 29.74 46.72 30.93C46.19 31.55 46.33 35.15 46.04 36.33C45.65 37.97 44.82 39.97 43.81 41.33C41.55 44.35 36.83 46.88 33.04 47C31.94 47.04 30.67 46.76 29.58 46.53C28.93 46.4 26.36 45.58 25.95 45.74C25.03 46.1 21.08 53.02 20.73 54.2C20.22 55.9 22.34 57.31 23.57 58.17C25.69 59.66 28.68 61.25 31.26 61.67C38.7 62.86 46.73 59.03 52.61 54.76C54.91 53.08 57.29 51.1 58.87 48.71C61.62 44.58 62.63 39.17 61.53 34.34C61.07 32.3 59.89 29.1 58.62 27.49Z"/><path style="--k:1" d="M47.81 9.2C47.22 9.6 47.91 8.91 47.37 9.41C46.45 10.27 45.49 12.29 44.8 13.4C43.62 15.29 42.2 17.15 41.12 19.07C40.87 19.51 40.54 20.19 40.6 20.71C40.67 21.37 42.58 23.16 43.12 23.76C43.8 24.51 45.25 27.21 45.99 27.5C46.3 27.62 46.66 27.6 46.98 27.53C48.89 27.07 51.17 25.88 52.99 25.07C54 24.62 55.28 24.29 56.21 23.7C56.89 23.28 55.95 23.84 56.53 23.34C56.36 20.11 50.8 10.51 47.81 9.2Z"/>'
    + '</svg></span>';
}

// 주제(왼쪽 포인트 점)에서 두 갈래가 오른쪽으로 자란다. 위 갈래 넷, 아래 갈래 셋.
function branchSVG() {
  const items = [[44, 22], [80, 22], [116, 22], [152, 22], [62, 58], [98, 58], [134, 58]];
  const lines = ["M8 40 H22 V22 H44", "M44 22 H80", "M80 22 H116", "M116 22 H152",
    "M8 40 H22 V58 H62", "M62 58 H98", "M98 58 H134"];
  const step = [0, 1, 2, 3, 0, 1, 2];
  let s = '<svg class="vl-branch" viewBox="0 0 160 80" aria-hidden="true" focusable="false">';
  lines.forEach((d, i) => { s += `<path class="ln" pathLength="1" d="${d}" style="animation-delay:${step[i] * 0.18}s"/>`; });
  s += '<circle class="nd tp" cx="8" cy="40" r="5"/>';
  items.forEach(([x, y], i) => { s += `<circle class="nd" cx="${x}" cy="${y}" r="3.5" style="animation-delay:${step[i] * 0.18 + 0.14}s"/>`; });
  return s + "</svg>";
}

function linkSVG() {
  return '<svg class="vl-link" viewBox="0 0 44 12" aria-hidden="true" focusable="false">'
    + '<path pathLength="1" d="M6 6 H22"/><path pathLength="1" d="M22 6 H38"/>'
    + '<circle cx="6" cy="6" r="3"/><circle cx="22" cy="6" r="3"/><circle cx="38" cy="6" r="3"/></svg>';
}

/** 가운데 큰 대기(mark · branch). `fill` 이면 맡은 상자를 다 채운다. */
export function loaderBlock(kind, label, opts = {}) {
  const art = kind === "branch" ? branchSVG() : markSVG();
  const cls = `vl vl-block${opts.fill ? " vl-fill" : ""}${opts.className ? " " + opts.className : ""}`;
  return `<div class="${cls}" role="status" aria-live="polite">${art}`
    + (label ? `<span class="vl-label">${esc(label)}</span>` : "") + "</div>";
}

/** 글자 옆 · 단추 안. 단추 안에서는 단추 글자를 label 로 넘긴다. */
export function loaderInline(label, opts = {}) {
  const tag = opts.tag || "span";
  return `<${tag} class="vl vl-inline${opts.className ? " " + opts.className : ""}" role="status" aria-live="polite">`
    + linkSVG() + (label ? `<span class="vl-label">${esc(label)}</span>` : "") + `</${tag}>`;
}

/** 곧 올 목록 자리. 읽는 글은 화면에 안 보이고 화면 낭독기에만 간다. */
export function loaderRows(label, opts = {}) {
  const n = Math.max(1, Math.min(8, opts.count || 4));
  const widths = [62, 48, 74, 55, 66, 44, 70, 52];
  let s = `<div class="vl vl-rows${opts.compact ? " vl-compact" : ""}" role="status" aria-live="polite">`
    + `<span class="vl-sr">${esc(label)}</span>`;
  for (let i = 0; i < n; i++) {
    s += `<div class="r" aria-hidden="true" style="--i:${i}"><span class="dot"></span>`
      + `<span class="bar" style="width:${widths[i]}%"></span><span class="bar meta"></span></div>`;
  }
  return s + "</div>";
}

/** 개수가 있는 일. total 이 0 이면 개수를 모르는 동안이라 머리가 왕복한다.
 *  라벨은 한 번만 읽힌다: 보이는 글을 aria-labelledby 로 가리킨다(aria-label 을 또 달면 두 번 읽힌다).
 *  id 는 호출마다 새로 만든다 — 닫히는 중인 상자와 새 상자가 잠깐 함께 설 수 있다. */
let trackSeq = 0;
export function loaderTrack(label, done = 0, total = 0, opts = {}) {
  const steps = opts.steps || [0, 25, 50, 75, 100];
  const id = `vl-track-${++trackSeq}`;
  return `<div class="vl vl-track${total ? "" : " vl-indef"}" role="progressbar" aria-labelledby="${id}"`
    + ` aria-valuemin="0" aria-valuemax="${total || 100}"${total ? ` aria-valuenow="${done}"` : ""}`
    + ` data-steps="${steps.join(",")}">`
    + `<div class="rail" aria-hidden="true">${steps.map((p) => `<span class="ms" style="left:${p}%"></span>`).join("")}`
    + '<span class="fill"></span><span class="head"></span></div>'
    + `<div class="lab"><span class="vl-what" id="${id}">${esc(label)}</span><span class="vl-n">${total ? `${done} / ${total}` : ""}</span></div></div>`;
}

/** 그려 둔 track 을 진행에 맞춘다. total 0 이면 왕복으로 돌아간다. `text` 는 오른쪽 수치를 갈아 끼운다. */
export function setTrack(el, done, total, text) {
  if (!el) return;
  const track = el.classList.contains("vl-track") ? el : el.querySelector(".vl-track");
  if (!track) return;
  const p = total ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
  track.classList.toggle("vl-indef", !total);
  track.style.setProperty("--vl-p", `${p}%`);
  if (total) { track.setAttribute("aria-valuemax", String(total)); track.setAttribute("aria-valuenow", String(done)); }
  else track.removeAttribute("aria-valuenow");
  const steps = (track.dataset.steps || "").split(",").map(Number);
  track.querySelectorAll(".ms").forEach((m, i) => m.classList.toggle("on", total > 0 && p >= steps[i]));
  const n = track.querySelector(".vl-n");
  if (n) n.textContent = text ?? (total ? `${done} / ${total}` : "");
}
