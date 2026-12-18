import assert from "node:assert/strict";
import { absoluteViewUrl, formatViewUrl, parseViewUrl, viewAddress, KEYWORDS } from "../src/view-url.ts";
import type { ViewSelection } from "../src/view-url.ts";

let n = 0;
const ok = (label: string) => { n += 1; console.log("  ok", label); };

const CASES: Array<[ViewSelection, { depth?: number; viewpoint?: string }, string]> = [
  [{ kind: "all" }, {}, "#view"],
  [{ kind: "domains", domains: ["vinc/engineering"] }, {}, "#view/vinc%2Fengineering"],
  [{ kind: "domains", domains: ["a", "b"] }, { depth: 3 }, "#view/a,b/d3"],
  [{ kind: "node", id: "concept:x" }, { depth: 2 }, "#view/trace/concept%3Ax/d2"],
  [{ kind: "ids", ids: ["a", "b"] }, {}, "#view/ids/a,b"],
  [{ kind: "doc", id: "d4ab94561078498e3" }, {}, "#view/doc/d4ab94561078498e3"],
  [{ kind: "node", id: "concept:x" }, { depth: 2, viewpoint: "timeline" },
   "#view/trace/concept%3Ax/d2/as/timeline"],
  [{ kind: "node", id: "concept:x", domains: ["vinc/engineering"] }, { depth: 2 },
   "#view/vinc%2Fengineering/trace/concept%3Ax/d2"],
  [{ kind: "doc", id: "vinc.spec.dataplane", domains: ["한글"] }, {},
   "#view/%ED%95%9C%EA%B8%80/doc/vinc.spec.dataplane"],
  [{ kind: "read", id: "concept:x", doc: "vinc.spec.dataplane", domains: ["a", "b"] }, { depth: 1 },
   "#view/a,b/read/concept%3Ax/vinc.spec.dataplane/d1"],
  [{ kind: "read", id: "concept:x" }, {}, "#view/read/concept%3Ax"],
];
for (const [sel, opts, want] of CASES) {
  assert.equal(formatViewUrl(sel, opts), want, `format ${want}`);
}
ok(`포맷 ${CASES.length}종이 기대한 문자열과 같다`);

for (const [sel, opts] of CASES) {
  const back = parseViewUrl(formatViewUrl(sel, opts));
  assert.equal(back.sel.kind, sel.kind, `roundtrip kind ${sel.kind}`);
  assert.equal(back.depth, opts.depth ?? 0, `roundtrip depth ${sel.kind}`);
  if (sel.kind === "node") assert.equal((back.sel as any).id, sel.id);
  if (sel.kind === "doc") assert.equal((back.sel as any).id, sel.id);
  if (sel.kind === "read") {
    assert.equal((back.sel as any).id, sel.id);
    assert.equal((back.sel as any).doc, sel.doc);
  }
  if ("domains" in sel && sel.kind !== "domains") assert.deepEqual((back.sel as any).domains, sel.domains);
  if (sel.kind === "ids") assert.deepEqual((back.sel as any).ids, sel.ids);
  if (sel.kind === "domains") assert.deepEqual((back.sel as any).domains, sel.domains);
}
ok("왕복이 선택을 보존한다");

{
  const u = formatViewUrl({ kind: "node", id: "n" }, { depth: 4, viewpoint: "2d" });
  assert.ok(u.indexOf("/d4") < u.indexOf("/as/"), "깊이가 관점보다 앞이어야 한다");
  const back = parseViewUrl(u);
  assert.equal(back.depth, 4);
  assert.equal(back.viewpoint, "2d");
  ok("깊이가 관점보다 앞이고 둘 다 살아 돌아온다");
}

for (const [old, kind] of [
  ["#view", "all"], ["#view/vinc/design", "domains"],
  ["#view/trace/concept:a", "node"], ["#view/vinc/design/as/2d", "domains"],
  ["#view/trace/concept:a/as/timeline", "node"],
  ["#view/vinc/engineering/d2", "domains"], ["#view/vinc/engineering/trace", "domains"],
  ["#view/read/concept:a/doc-1", "read"], ["#view/vinc/trace/concept:a", "node"],
  ["#view/vinc/doc/design", "doc"],
] as const) {
  assert.equal(parseViewUrl(old).sel.kind, kind, `legacy ${old}`);
}
ok("기존 딥링크 5종과 새 딥링크 5종이 읽힌다");

for (const kw of KEYWORDS) {
  if (kw === "as") continue;
  const got = parseViewUrl(`#view/${kw}/x`).sel.kind;
  assert.notEqual(got, "domains", `${kw} 가 주제로 읽히면 안 된다`);
}
ok(`예약어 ${KEYWORDS.length - 1}종이 주제로 읽히지 않는다`);

{
  const back = parseViewUrl("#view/vinc/engineering,vinc/design");
  assert.deepEqual((back.sel as any).domains, ["vinc/engineering", "vinc/design"]);
  ok("슬래시가 든 주제 둘이 온전하다");
}

for (const junk of ["", "https://vincs.io/", "#search/x", "쓰레기"]) {
  assert.equal(parseViewUrl(junk).sel.kind, "all", `junk ${junk}`);
}
ok("못 읽는 입력은 조용히 전체 지도다");

{
  const team = "0198c0de-1111-7222-8333-444455556666";
  for (const [space, want] of [["personal", "?space=personal#"], [team, `?space=${team}#`],
                               ["local", "?space=local#"]] as const) {
    const u = viewAddress("https://vincs.io/app/", space,
                          { kind: "node", id: "concept:x" }, { depth: 1, viewpoint: "2d" });
    assert.ok(u.startsWith("https://vincs.io/app/" + want), `space ${space}: ${u}`);
    const back = parseViewUrl(u);
    assert.equal(back.sel.kind, "node");
    assert.equal((back.sel as any).id, "concept:x");
    assert.equal(back.depth, 1);
    assert.equal(back.viewpoint, "2d");
  }
  ok("스페이스 3종이 해시 앞에 실리고 선택은 그대로 읽힌다");
}

{
  for (const word of KEYWORDS) {
    assert.equal(formatViewUrl({ kind: "node", id: "n", domains: [word] }), "#view/trace/n", word);
    assert.equal(formatViewUrl({ kind: "doc", id: "n", domains: [word] }), "#view/doc/n", word);
    assert.equal(formatViewUrl({ kind: "read", id: "n", doc: "m", domains: [word] }), "#view/read/n/m", word);
  }
  ok("범위가 예약어와 같으면 범위를 빼고 대상만 쓴다");
}

{
  globalThis.location = { origin: "https://vincs.io", pathname: "/app/" } as unknown as Location;
  const got = absoluteViewUrl({ kind: "read", id: "n", doc: "m", domains: ["vinc/engineering"] }, { depth: 1 }, "personal");
  assert.equal(got, "https://vincs.io/app/?space=personal#view/read/n/m/d1");
  ok("어시스턴트에게 건넬 주소에는 범위가 없다");
}

console.log(`\nview-url: ${n}개 검사 통과`);
