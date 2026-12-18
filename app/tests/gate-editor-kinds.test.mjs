import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installDom, El } from "./mini-dom.mjs";
import { loadTs, COPY_STUB, COMPONENTS_STUB } from "./ts-load.mjs";

installDom();
const vocab = await loadTs("gate-vocabulary.ts");
const { mountGateEditor, gateKindsOf } = await loadTs("gate-editor.ts", {
  "./copy": COPY_STUB, "./components": COMPONENTS_STUB,
  "./gate-vocabulary": `export const vocabularyOptions = ${vocab.vocabularyOptions.toString()}; export const NEUTRAL_ACTIONS = ${JSON.stringify(vocab.NEUTRAL_ACTIONS)};`,
});

const served = JSON.parse(readFileSync(new URL("./fixtures/gate-kinds.json", import.meta.url), "utf8"));
const KINDS = gateKindsOf({ executed: true, gate_kinds: served });
const REQUIRED = [
  { id: "person_only", check: { type: "person_only" }, on_fail: "interrupt" },
  { id: "side_effect_evidence", check: { type: "side_effect_evidence" }, on_fail: "block" },
  { id: "handoff_manifest", check: { type: "handoff_manifest" }, on_fail: "block" },
];

function mount(value = REQUIRED, kinds = KINDS) {
  const host = new El("div");
  const ed = mountGateEditor(host, { kind: "gates", value, readOnly: false, onChange: () => {}, repos: ["Vinc"], kinds });
  return { host, ed };
}
const last = (host) => host.querySelectorAll(".ge-row").at(-1);
const pick = (host, value) => { const el = last(host).querySelector(".ge-type-pick"); el.value = value; el.fire("change"); };
const type = (host, arg, value) => { const el = last(host).querySelector(`.ge-arg[data-arg="${arg}"]`); el.value = value; el.fire(el.tagName === "SELECT" ? "change" : "input"); };

test("the kind picker offers every served kind that is not required, and only those", () => {
  const { host } = mount();
  host.querySelector(".ge-add").click();
  const offered = last(host).querySelectorAll(".ge-type-pick option").map((o) => o.getAttribute("value"));
  assert.deepEqual(offered, KINDS.filter((k) => !k.required).map((k) => k.type));
  for (const t of ["record_cited", "measurement_threshold", "approval_recorded"]) assert.ok(offered.includes(t), t);
  assert.ok(!offered.includes("korean_comment_allowed"));
});

test("the editor draws only the kinds it is given", () => {
  const only = KINDS.filter((k) => k.required || k.type === "approval_recorded");
  const { host } = mount(REQUIRED, only);
  host.querySelector(".ge-add").click();
  assert.deepEqual(last(host).querySelectorAll(".ge-type-pick option").map((o) => o.getAttribute("value")), ["approval_recorded"]);
  const none = mount(REQUIRED, []);
  assert.equal(none.host.querySelector(".ge-add"), null);
});

test("the three kinds the app lacked can be added and saved with their arguments", () => {
  const { host, ed } = mount();
  host.querySelector(".ge-add").click();
  pick(host, "record_cited");
  host.querySelector(".ge-add").click();
  pick(host, "measurement_threshold");
  assert.ok(ed.get().errors.length);
  type(host, "measure", "coverage");
  type(host, "op", ">=");
  type(host, "value", "0.8");
  host.querySelector(".ge-add").click();
  pick(host, "approval_recorded");
  type(host, "step", "Not A Key");
  assert.ok(ed.get().errors.length);
  type(host, "step", "deploy");
  const got = ed.get();
  assert.deepEqual(got.errors, []);
  assert.deepEqual(got.value.slice(3), [
    { id: "record_cited_4", check: { type: "record_cited" }, on_fail: "block" },
    { id: "measurement_threshold_5", check: { type: "measurement_threshold", measure: "coverage", op: ">=", value: 0.8 }, on_fail: "block" },
    { id: "approval_recorded_6", check: { type: "approval_recorded", step: "deploy" }, on_fail: "block" },
  ]);
  assert.deepEqual(got.value.slice(0, 3), REQUIRED);
});

test("a command check keeps its command and repositories", () => {
  const { host, ed } = mount();
  host.querySelector(".ge-add").click();
  pick(host, "command_success");
  type(host, "command", " npm test ");
  assert.deepEqual(ed.get().value[3], { id: "command_success_4", check: { type: "command_success", command: "npm test", repos: ["Vinc"] }, on_fail: "block" });
});
