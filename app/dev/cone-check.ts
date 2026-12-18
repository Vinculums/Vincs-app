import assert from "node:assert/strict";
import { causalCone, edgeKey, spotOf } from "../src/spotlight.ts";

const P = "PREREQUISITE_OF";
const D = "DERIVES_FROM";
const ids = (es: { source: string; target: string }[]) =>
  [...new Set(es.flatMap((e) => [e.source, e.target]))].sort().join(",");

const chain = [
  { source: "a", target: "b", type: P },
  { source: "b", target: "c", type: P },
  { source: "c", target: "d", type: P },
];
assert.equal(ids(causalCone(chain, "c", "past")), "a,b,c",
             "과거 원뿔은 씨앗까지 거슬러 전부 담는다(전이적이다)");
assert.equal(ids(causalCone(chain, "c", "future")), "c,d",
             "미래 원뿔은 하류만");
assert.equal(causalCone(chain, "a", "past").length, 0,
             "맨 위의 과거는 비어 있다");

const rev = [{ source: "x", target: "y", type: D }];
assert.equal(ids(causalCone(rev, "x", "past")), "x,y",
             "파생의 상류는 화살표가 가리키는 쪽이다");
assert.equal(causalCone(rev, "x", "future").length, 0);
assert.equal(ids(causalCone(rev, "y", "future")), "x,y",
             "그 반대편에서 보면 미래다");

const cycle = [
  { source: "p", target: "q", type: P },
  { source: "q", target: "r", type: P },
  { source: "r", target: "p", type: P },
];
assert.equal(causalCone(cycle, "p", "future").length, 3,
             "순환에서도 각 선은 한 번만 실린다");
assert.equal(causalCone([{ source: "s", target: "s", type: P }], "s", "future").length, 1,
             "자기연결도 한 번만");

const spot = spotOf(chain.slice(0, 1), "z");
assert.deepEqual([...spot.nodes].sort(), ["a", "b", "z"], "씨앗은 선이 없어도 밝는다");
assert.deepEqual([...spot.edges], [edgeKey(chain[0])]);
assert.notEqual(edgeKey({ source: "a", target: "b", type: P }),
                edgeKey({ source: "a", target: "b", type: D }));

console.log("cone-check: ok");
