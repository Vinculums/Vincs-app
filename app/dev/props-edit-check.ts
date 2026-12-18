import assert from "node:assert/strict";
import {
  kindOf, rowsFrom, propsFrom, convertText, sameProps, propsEditable, propsPatchOf,
} from "../src/props-edit.ts";

assert.equal(kindOf("x"), "text");
assert.equal(kindOf(["a", "b"]), "list");
assert.equal(kindOf([]), "list");
assert.equal(kindOf([1, "b"]), "json");
assert.equal(kindOf(3), "number");
assert.equal(kindOf(false), "bool");
assert.equal(kindOf({ a: 1 }), "json");
assert.equal(kindOf(null), "json");

const role = {
  isolation: "worktree", gates: ["scripts/gate_contrast.py", "scripts/gate_forbidden.py"],
  job_title: "Frontend Engineer", mission: "Package discipline.", rung: 2, writes_graph: true,
  extra: { nested: [1, 2] },
};
const rows = rowsFrom(role, ["mission", "job_title", "gates"]);
assert.deepEqual(rows.map((r) => r.key),
  ["mission", "job_title", "gates", "isolation", "rung", "writes_graph", "extra"]);
assert.equal(rows[2].text, "scripts/gate_contrast.py\nscripts/gate_forbidden.py");
const back = propsFrom(rows);
assert.deepEqual(back.errors, []);
assert.deepEqual(back.props, role);
assert.ok(sameProps(back.props, role));

assert.deepEqual(
  propsFrom([{ key: "never", kind: "list", text: " merge \n\nwiden scope\r\n" }]).props,
  { never: ["merge", "widen scope"] });

const without = propsFrom(rows.filter((r) => r.key !== "isolation")).props;
assert.ok(!("isolation" in without));

assert.deepEqual(propsFrom([{ key: " ", kind: "text", text: "" }]), { props: {}, errors: [] });
assert.deepEqual(propsFrom([{ key: "", kind: "text", text: "v" }]).errors,
  [{ index: 0, code: "key-empty" }]);
const dup = propsFrom([{ key: "a", kind: "text", text: "1" }, { key: " a", kind: "text", text: "2" }]);
assert.deepEqual(dup.errors, [{ index: 1, code: "key-dup" }]);
assert.deepEqual(dup.props, { a: "1" });
assert.deepEqual(propsFrom([{ key: "n", kind: "number", text: "12x" }]).errors, [{ index: 0, code: "number" }]);
assert.deepEqual(propsFrom([{ key: "n", kind: "number", text: " " }]).errors, [{ index: 0, code: "number" }]);
assert.deepEqual(propsFrom([{ key: "j", kind: "json", text: "{bad" }]).errors, [{ index: 0, code: "json" }]);
assert.deepEqual(propsFrom([{ key: "b", kind: "bool", text: "yes" }]).errors, [{ index: 0, code: "bool" }]);
assert.deepEqual(propsFrom([{ key: "t", kind: "text", text: "42" }]).props, { t: "42" });

assert.equal(convertText("a\nb", "list", "text"), "a\nb");
assert.equal(convertText("a\nb", "list", "json"), JSON.stringify(["a", "b"], null, 2));
assert.equal(convertText('["a","b"]', "json", "list"), "a\nb");
assert.equal(convertText("7", "text", "number"), "7");
assert.equal(convertText("true", "text", "bool"), "true");
assert.equal(convertText("nope", "text", "bool"), "false");
assert.equal(convertText("{bad", "json", "list"), "{bad");

assert.ok(sameProps({ a: 1, b: [1, { x: 1, y: 2 }] }, { b: [1, { y: 2, x: 1 }], a: 1 }));
assert.ok(!sameProps({ a: ["x"] }, { a: ["x", "y"] }));

const mergePatch = (cur: unknown, patch: unknown): unknown => {
  if (typeof patch !== "object" || patch === null || Array.isArray(patch)) return structuredClone(patch);
  const out: Record<string, unknown> = typeof cur === "object" && cur !== null && !Array.isArray(cur)
    ? structuredClone(cur as Record<string, unknown>) : {};
  for (const [k, v] of Object.entries(patch)) {
    if (v === null) delete out[k]; else out[k] = mergePatch(out[k], v);
  }
  return out;
};
const edited: Record<string, unknown> = { ...role, mission: "New mission.",
  gates: ["scripts/gate_forbidden.py"], extra: { nested: [1, 2], more: true }, added: "x" };
delete edited.rung;
const patch = propsPatchOf(role, edited)!;
assert.deepEqual(patch, { rung: null, mission: "New mission.", gates: ["scripts/gate_forbidden.py"],
                          extra: { more: true }, added: "x" });
assert.deepEqual(mergePatch(role, patch), edited);
const shrunk = { ...role, extra: {} };
assert.deepEqual(propsPatchOf(role, shrunk), { extra: { nested: null } });
assert.deepEqual(mergePatch(role, propsPatchOf(role, shrunk)), shrunk);
assert.deepEqual(propsPatchOf(role, structuredClone(role)), {});
assert.equal(propsPatchOf(role, { ...role, extra: { nested: null } }), null);
assert.equal(propsPatchOf(role, { ...role, added: null }), null);
assert.deepEqual(propsPatchOf({ a: [1] }, { a: [null] }), { a: [null] });

assert.ok(propsEditable("concept") && propsEditable("decision") && propsEditable("record"));
assert.ok(!propsEditable("episode") && !propsEditable("entity") && !propsEditable(undefined));

console.log("props-edit-check: ok");
