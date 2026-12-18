import assert from "node:assert/strict";
import { j } from "../src/josa.ts";

let n = 0;
const ok = (label: string) => { n += 1; console.log("  ok", label); };

assert.equal(j("문서", "이"), "가");
assert.equal(j("토큰", "이"), "이");
assert.equal(j("파일", "으로"), "로");
assert.equal(j("책", "으로"), "으로");
assert.equal(j("모드", "과"), "와");
assert.equal(j("'토큰'", "을"), "을");
ok("한글 끝은 받침으로 고른다(ㄹ 받침은 '로')");

assert.equal(j("v0.9.6", "은"), "은");
assert.equal(j("2", "을"), "를");
assert.equal(j("7", "으로"), "로");
ok("숫자는 읽는 소리로 고른다");

assert.equal(j("MCP", "을"), "를");
assert.equal(j("URL", "으로"), "로");
assert.equal(j("PDF", "은"), "는");
assert.equal(j("Design token", "과"), "과");
assert.equal(j("Dark mode", "을"), "를");
assert.equal(j("Semantic layer", "은"), "는");
assert.equal(j("Table", "을"), "을");
assert.equal(j("report.pdf", "을"), "를");
assert.equal(j("Graph steward", "이"), "가");
ok("영문은 약어면 글자 이름, 낱말이면 끝 글자로 어림한다");

assert.equal(j("chat", "이"), "가");
ok("파열음 끝 영단어는 틀린다(ponytail 주석의 한계)");

console.log(`josa-check: ${n} passed`);
