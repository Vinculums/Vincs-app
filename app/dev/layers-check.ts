import assert from "node:assert/strict";
import { menuOpenIn, MENU_SELECTOR, openLayerIn, topLayerOf } from "../src/layers.ts";

let n = 0;
const ok = (label: string) => { n += 1; console.log("  ok", label); };
type Fake = { name: string; scrim: boolean; inScrim: Fake | null;
  matches(s: string): boolean; closest(s: string): unknown };
const el = (name: string, scrim: boolean, inScrim: Fake | null = null): Fake => {
  const f: Fake = { name, scrim, inScrim,
    matches: (s) => s === ".sheet-scrim" && scrim,
    closest: (s) => s === ".sheet-scrim" ? (scrim ? f : inScrim) : null };
  return f;
};

const settings = el("settings-scrim", true);
const settingsBox = el("settings .sheet[aria-modal]", false, settings);
assert.equal(topLayerOf([settings, settingsBox])?.name, "settings-scrim");
ok("시트 상자의 aria-modal 은 따로 세지 않는다 — 그 딤이 맨 위다");

const signin = el("#signin-screen", false);
assert.equal(topLayerOf([settings, settingsBox, signin])?.name, "#signin-screen");
ok("시트 뒤에 붙은 로그인 화면이 맨 위다 — 아래 시트는 Tab 을 가져가지 않는다");

assert.equal(topLayerOf([settings, settingsBox])?.name, "settings-scrim");
ok("로그인 화면이 닫히면(목록에서 빠지면) 시트가 다시 맨 위다");

const confirm = el("confirm-scrim", true);
const confirmBox = el("confirm .sheet", false, confirm);
assert.equal(topLayerOf([settings, settingsBox, confirm, confirmBox])?.name, "confirm-scrim");
ok("시트 위의 확인 다이얼로그가 맨 위다");

const later = el("sheet opened over signin", true);
assert.equal(topLayerOf([signin, later, el("box", false, later)])?.name, "sheet opened over signin");
ok("로그인 화면 뒤에 연 시트는 그 위에 선다(문서 순서)");

assert.equal(topLayerOf([]), null);
ok("층이 없으면 null");

type Box = { sel: string; hiddenAbove?: boolean; boxes?: number; inScrim?: boolean };
const rootOf = (els: Box[]) => ({
  querySelectorAll: (s: string) => {
    const parts = s.split(",").map((t) => t.trim());
    return els.filter((e) => parts.includes(e.sel)).map((e) => ({
      closest: (q: string) => (q === "[hidden]" && e.hiddenAbove) || (q === ".sheet-scrim" && e.inScrim) ? {} : null,
      getClientRects: () => ({ length: e.boxes ?? 1 }),
    }));
  },
});

for (const sel of MENU_SELECTOR.split(",").map((t) => t.trim())) {
  assert.equal(menuOpenIn(rootOf([{ sel }])), true, sel);
  assert.equal(openLayerIn(rootOf([{ sel }])), true, sel);
}
ok("우클릭 · 공간 전환 · 검색 모드 메뉴와 시간 · 범례 창이 떠 있으면 층이다");

for (const sel of [".space-menu", "#tb-modemenu", ".cmp-pop"]) {
  assert.equal(openLayerIn(rootOf([{ sel, hiddenAbove: true }])), false, sel);
  assert.equal(openLayerIn(rootOf([{ sel, boxes: 0 }])), false, sel);
}
ok("숨긴 메뉴(숨긴 조상 · CSS 로 상자가 없음)는 층이 아니다: 숨겨 닫는 메뉴가 단축키를 붙들지 않는다");

assert.equal(openLayerIn(rootOf([{ sel: "#palette" }])), true);
assert.equal(openLayerIn(rootOf([{ sel: "#palette", hiddenAbove: true }])), false);
ok("팔레트는 열려 있을 때만 층이다");

assert.equal(openLayerIn(rootOf([{ sel: '[aria-modal="true"]' }])), true);
assert.equal(openLayerIn(rootOf([{ sel: '[aria-modal="true"]', inScrim: true }])), false);
assert.equal(menuOpenIn(rootOf([{ sel: '[aria-modal="true"]' }, { sel: "#palette" }])), false);
ok("딤 밖의 모달 화면은 층이고, 시트 상자의 aria-modal 은 여기서 세지 않는다(시트는 잡기로 센다)");

assert.equal(openLayerIn(rootOf([])), false);
ok("아무것도 없으면 층이 없다");

console.log(`\nlayers: ${n}개 검사 통과`);
