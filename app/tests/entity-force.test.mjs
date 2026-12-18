import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const source = async (entry) => {
  const result = await build({ entryPoints: [fileURLToPath(new URL(entry, import.meta.url))],
    bundle: true, platform: "node", format: "esm", write: false, loader: { ".json": "json" } });
  return import(`data:text/javascript;base64,${Buffer.from(result.outputFiles[0].text).toString("base64")}`);
};
const { entityPanel, entityPanelHTML, ancestorsOf } = await source("../src/entity-force.ts");

const T = (n) => `concept:type.${n}`;
const C = {
  types: "Types", inheritedTypes: "Inherited", noTypes: "No type", force: "In force", none: "None",
  thisOnly: "This item only", fromType: (t) => `From ${t}`, since: (d) => `Since ${d}`,
  replacedBy: (t) => `Replaced by ${t}`, conflicts: "Conflicts", conflictReason: (r) => `reason:${r}`,
  possible: (n) => `possible:${n}`, partial: "PARTIAL", openType: (t) => `Open ${t}`,
};
const rows = [{ id: T("customer"), name: "customer" },
  { id: T("enterprise_customer"), name: "enterprise_customer", parents: ["customer"] },
  { id: T("party"), name: "party" }];
rows[0].parents = ["party"];
const brief = {
  node: { id: "entity:hanbit" },
  type_context: { typed: [{ id: T("enterprise_customer"), title: "Enterprise customer", dir: "out" }] },
  decisions_in_force: {
    types: [T("enterprise_customer")],
    decisions: [
      { id: "decision:own", title: "Net 60", via: "entity:hanbit", inherited: false, valid_from: "2026-11-02" },
      { id: "decision:renew", title: "Review yearly", via: T("enterprise_customer"), inherited: false },
    ],
    overridden: [{ id: "decision:net30", title: "Net 30", via: T("customer"), rule: "terms", by: ["decision:own"] }],
    conflicts: [{ reason: "incomparable_types", rule: "x", sides: [
      { id: "decision:c1", title: "Ship by air", via: T("customer") },
      { id: "decision:c2", title: "Ship by sea", via: T("party") }] }],
    possible_conflicts: [{ subjects: ["concept:x"], sides: [] }],
  },
};

test("ancestors come from the type rows, transitively, without the own types", () => {
  assert.deepEqual(ancestorsOf([T("enterprise_customer")], rows), [T("customer"), T("party")]);
});

test("own, inherited and overridden decisions render with their source", () => {
  const m = entityPanel(brief, rows);
  assert.deepEqual(m.types.map((t) => t.title), ["Enterprise customer"]);
  assert.deepEqual(m.ancestors.map((t) => t.title), ["customer", "party"]);
  const own = m.rows.find((r) => r.id === "decision:own");
  assert.equal(own.own, true);
  const over = m.rows.find((r) => r.id === "decision:net30");
  assert.equal(over.struck, true);
  assert.deepEqual(over.by, ["Net 60"]);
  const html = entityPanelHTML(m, C, (id) => `#t/${id}`);
  assert.match(html, /This item only/);
  assert.match(html, /From Enterprise customer/);
  assert.match(html, /<s class="ef-title">Net 30<\/s>/);
  assert.match(html, /Replaced by Net 60/);
  assert.match(html, /ef-chip-up[^>]*>customer</);
  assert.match(html, /href="#t\/concept:type.enterprise_customer"/);
});

test("conflicts come first with the danger block, possible conflicts as a note", () => {
  const html = entityPanelHTML(entityPanel(brief, rows), C, (id) => id);
  assert.ok(html.indexOf("ef-conflicts") < html.indexOf("ef-dec"));
  assert.match(html, /Ship by air · Ship by sea/);
  assert.match(html, /reason:incomparable_types/);
  assert.match(html, /possible:1/);
  assert.doesNotMatch(html, /PARTIAL/);
});

test("a partial brief says so in one line", () => {
  const html = entityPanelHTML(entityPanel({ ...brief,
    decisions_in_force: { ...brief.decisions_in_force, partial: true } }, rows), C, (id) => id);
  assert.equal(html.match(/PARTIAL/g).length, 1);
});

test("an Entity with no types and no decisions says so; titles are escaped", () => {
  const html = entityPanelHTML(entityPanel({ node: { id: "entity:x" } }, []), C, (id) => id);
  assert.match(html, /No type/);
  assert.match(html, /None/);
  const m = entityPanel({ node: { id: "entity:x" }, decisions_in_force: { types: [],
    decisions: [{ id: "decision:z", title: "<b>", via: "entity:x" }] } });
  assert.match(entityPanelHTML(m, C, (id) => id), /&lt;b&gt;/);
});
