import assert from "node:assert/strict";
import { closeMenuLayers, escapeTop, isTypingTarget, pushLayer, restWhile, shortcutsRest } from "../src/keys.ts";
const holdShortcuts = (alive: () => boolean = () => true) => pushLayer({ alive });

let n = 0;
const ok = (label: string) => { n += 1; console.log("  ok", label); };
const surface = (target: unknown = null, active: unknown = null, editor = false) =>
  shortcutsRest("surface", target as EventTarget, active as EventTarget, editor);
const command = (target: unknown = null, active: unknown = null) =>
  shortcutsRest("command", target as EventTarget, active as EventTarget);
const allLive = (label: string) => {
  assert.equal(surface(), false, `${label}: 1·2·3·? 이 쉰다`);
  assert.equal(command(), false, `${label}: ⌘/Ctrl 단축키가 쉰다`);
};

assert.equal(isTypingTarget({ tagName: "DIV", isContentEditable: true }), true);
ok("contenteditable 인 DIV 는 타이핑이다(CM6 편집면)");

assert.notEqual(isTypingTarget({ tagName: "DIV", isContentEditable: true }), false);
ok("tagName 만 보던 판정으로 되돌아가면 떨어진다");

for (const tag of ["INPUT", "TEXTAREA"]) {
  assert.equal(isTypingTarget({ tagName: tag }), true, tag);
}
ok("INPUT·TEXTAREA 는 그대로 타이핑이다");

for (const el of [{ tagName: "DIV" }, { tagName: "CANVAS" }, { tagName: "BUTTON" },
                  { tagName: "DIV", isContentEditable: false }]) {
  assert.equal(isTypingTarget(el), false, el.tagName);
}
ok("보통 요소는 단축키를 막지 않는다");

assert.equal(isTypingTarget(null), false);
assert.equal(isTypingTarget({} as EventTarget), false);
ok("target 이 없거나 요소가 아니면 단축키가 산다");

const cm = { tagName: "DIV", isContentEditable: true }, field = { tagName: "INPUT" };
assert.equal(surface(cm), true);
ok("타이핑 중이면 표면 단축키를 막는다");
assert.equal(surface(null, { tagName: "TEXTAREA" }), true);
ok("포커스가 입력에 있으면 target 이 비어도 막는다");
assert.equal(surface(null, null, true), true);
ok("문서 열이 떠 있으면 포커스가 어디 있든 막는다");
allLive("층도 입력도 없음");
ok("문서 열이 닫혀 있고 타이핑도 아니면 단축키가 산다");
assert.equal(command(cm), false);
assert.equal(command(field, field), false);
ok("⌘/Ctrl K · ⇧K · N · ⇧N 은 입력 칸 · 편집기 안에서도 돈다");

const outer = holdShortcuts();
assert.equal(surface(), true);
assert.equal(command(), true);
assert.equal(command(field, field), true);
ok("시트가 떠 있으면 포커스가 어디 있든 숫자 · ? · ⌘/Ctrl 키가 쉰다(시트 안 입력 칸에서도)");
const inner = holdShortcuts();
inner();
inner();
assert.equal(surface(), true);
ok("겹친 시트 하나를 (두 번) 닫아도 아래 시트가 남아 있으면 막는다");
outer();
allLive("마지막 시트가 닫힘");
ok("마지막 시트가 닫히면 단축키가 산다");

let attached = true;
const orphan = holdShortcuts(() => attached);
assert.equal(surface(), true);
attached = false;
allLive("딤이 지워짐");
ok("딤이 문서에서 빠지면 놓기를 부르지 않아도 단축키가 산다");
orphan();
allLive("늦은 놓기");
ok("늦게 온 놓기는 아무것도 바꾸지 않는다");
attached = true;
allLive("지워졌던 딤의 함수가 다시 참");
ok("한 번 풀린 잡기는 그 함수가 다시 참이 되어도 되살아나지 않는다");

let menuOpen = false;
const unprobe = restWhile(() => menuOpen);
allLive("메뉴 없음");
menuOpen = true;
assert.equal(surface(), true);
assert.equal(command(), true);
assert.equal(surface(field, field), true);
ok("메뉴가 떠 있으면 숫자 · ? · ⌘/Ctrl 키가 쉰다(메뉴의 찾기 칸에서도)");
menuOpen = false;
allLive("메뉴가 닫힘");
ok("메뉴가 어느 길로든 사라지면 다음 키에서 바로 산다(놓을 것이 없다)");

const order = [3, 0, 4, 1, 2];
for (let round = 0; round < 50; round++) {
  const alive = [true, true, true, true, true];
  const rel = alive.map((_, i) => holdShortcuts(() => alive[i]));
  menuOpen = round % 2 === 0;
  assert.equal(surface(), true);
  for (const i of order) {
    if ((i + round) % 3 === 0) alive[i] = false;
    else rel[i]();
    if (i % 2) rel[i]();
  }
  menuOpen = false;
  allLive(`섞어 닫기 ${round}`);
}
for (let i = 0; i < 200; i++) { const r = holdShortcuts(); r(); }
allLive("빠른 여닫기 200번");
ok("섞인 순서 · 두 번 닫기 · 닫기 없이 지움 · 빠른 여닫기 뒤에 아무것도 안 떠 있으면 단축키가 다 돈다");

const log: string[] = [];
const layer = (name: string, extra: { menu?: boolean; swallow?: boolean } = {}) => {
  let open = true;
  const rel = pushLayer({ alive: () => open, menu: extra.menu,
    escape: extra.swallow ? undefined : () => { log.push(name); open = false; rel(); } });
  return { close: () => { open = false; rel(); }, get open() { return open; } };
};
assert.equal(escapeTop(), false);
ok("층이 없으면 Esc 를 받지 않는다(화면의 처리기로 간다)");
const pal = layer("palette");
const note = layer("notice");
assert.equal(escapeTop(), true); assert.deepEqual(log, ["notice"]); assert.equal(pal.open, true);
assert.equal(escapeTop(), true); assert.deepEqual(log, ["notice", "palette"]);
assert.equal(escapeTop(), false);
ok("팔레트 위의 알림: 첫 Esc 는 알림만, 둘째는 팔레트, 그다음은 받지 않는다");
log.length = 0;
const settings = layer("settings");
const confirmL = layer("confirm");
const gone = layer("removed");
gone.close();
escapeTop(); escapeTop();
assert.deepEqual(log, ["confirm", "settings"]);
ok("설정 위의 확인: 확인 · 설정 순서, 빠진 층은 Esc 를 가져가지 않는다");
log.length = 0;
const sheet = layer("sheet");
const signin = layer("signin", { swallow: true });
assert.equal(escapeTop(), true); assert.deepEqual(log, []); assert.equal(sheet.open, true);
signin.close();
escapeTop(); assert.deepEqual(log, ["sheet"]);
ok("Esc 를 삼키는 층(로그인 · 고르기를 요구하는 시트)이 맨 위면 아무것도 닫히지 않고 키는 받힌 것으로 센다");
log.length = 0;
const under = layer("composer");
layer("ctx", { menu: true }); layer("mention", { menu: true });
closeMenuLayers();
assert.deepEqual(log, ["mention", "ctx"]); assert.equal(under.open, true);
under.close();
ok("시트가 열릴 때 메뉴 층만 위에서부터 닫힌다");
void settings; void confirmL;
allLive("Esc 검사 뒤");

unprobe();
unprobe();
menuOpen = true;
allLive("물음을 뗀 뒤");
ok("뗀 물음은 다시 묻지 않는다(두 번 떼도 같다)");

console.log(`\nkeys: ${n}개 검사 통과`);
