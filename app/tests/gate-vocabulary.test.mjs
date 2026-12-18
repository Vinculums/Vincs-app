import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadTs } from "./ts-load.mjs";

const { vocabularyOptions, spaceVocabularyOf, SPACE_VOCABULARY_ID } = await loadTs("gate-vocabulary.ts");

test("the gate editor offers only the effective vocabulary, so it cannot make a gate that blocks every answer", () => {
  const plain = vocabularyOptions();
  assert.ok(!plain.actions.includes("english_value"));
  assert.deepEqual(plain.rules, []);
  const own = vocabularyOptions({ actions: { ship_it: "\\bship\\b" }, copy_rules: { em_dash: {} } }, ["malformed"]);
  assert.ok(own.actions.includes("ship_it") && own.actions.includes("merge"));
  assert.deepEqual(own.rules, ["em_dash"]);
  const src = readFileSync(new URL("../src/gate-editor.ts", import.meta.url), "utf8");
  assert.ok(!/english_value|variable_particle|object_honorific/.test(src));
});

test("the gate editor also offers the space vocabulary that the role read merges in", () => {
  assert.equal(SPACE_VOCABULARY_ID, "concept:action-vocabulary");
  const space = spaceVocabularyOf({ executed: true, props: { vocabulary: { actions: { cut_release: "\\bcut\\b" }, copy_rules: { no_jargon: {} } } } });
  assert.ok(space && "cut_release" in space.actions);
  for (const none of [null, undefined, { executed: false, props: { vocabulary: {} } }, { executed: true }, { executed: true, props: { vocabulary: ["x"] } }])
    assert.equal(spaceVocabularyOf(none), undefined);
  const both = vocabularyOptions(space, { actions: { ship_it: "\\bship\\b" } });
  assert.ok(both.actions.includes("cut_release") && both.actions.includes("ship_it") && both.actions.includes("merge"));
  assert.deepEqual(both.rules, ["no_jargon"]);
  assert.deepEqual(vocabularyOptions(undefined, {}).actions, vocabularyOptions().actions);
  const panel = readFileSync(new URL("../src/procedure-panel.ts", import.meta.url), "utf8");
  assert.match(panel, /vocabulary: \[ctx\.spaceVocabulary, props\.vocabulary\]/);
  const map = readFileSync(new URL("../src/surfaces/agent-map.ts", import.meta.url), "utf8");
  assert.match(map, /nodeContext\(cfg\.owner, SPACE_VOCABULARY_ID/);
  assert.equal((map.match(/spaceVocabulary,/g) || []).length, 2, "both the agent panel and the procedure panel get the space vocabulary");
});
