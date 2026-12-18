import assert from "node:assert/strict";
import { test, before, after } from "node:test";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";
import { bundle } from "./fixtures/build-type-review.mjs";

let browser, css, js;
const ROWS = [
  { name: "partner", kind: "node", created_by_path: "sync", first_seen: "2026-12-01", count: 4, similar_to: ["person"] },
  { name: "works_with", kind: "edge", paths: [], entities: 2, nearest: [] },
  { name: "client", kind: "node", paths: ["person"], first_seen: "2026-12-02", count: 1, similar_to: [],
    merge_decision: "decision:type-merge-client-into-customer" },
];

before(async () => {
  const out = await mkdtemp(join(tmpdir(), "type-review-"));
  await bundle(out);
  css = await readFile(join(out, "type-review-entry.css"), "utf8");
  js = await readFile(join(out, "type-review-entry.js"), "utf8");
  browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
});
after(async () => { await browser?.close(); });

export async function openReview({ lang = "en", width = 1440, fail = [] } = {}) {
  const page = await browser.newPage({ viewport: { width, height: 700 } });
  await page.setContent(`<!doctype html><html lang="${lang}"><body><main class="types-review" style="padding:1rem"><div id="host"></div></main></body></html>`);
  await page.addStyleTag({ content: css });
  await page.evaluate(({ lang, rows, fail }) => {
    globalThis.__lang = lang;
    globalThis.__calls = [];
    let list = rows.slice();
    globalThis.__call = async (op, args) => {
      globalThis.__calls.push([op, args]);
      if (fail.includes(op)) throw new Error("server said no");
      if (op === "typeReview") return { rows: list };
      if (op === "typeReject") { list = list.filter((t) => t.name !== args[0]); return { executed: true }; }
      if (op === "typeUnmerge") { list = list.filter((t) => t.merge_decision !== args[0]); return { executed: true }; }
      if (op === "typeMerge") { list = list.filter((t) => t.name !== args[0]); return { executed: true, decision: "decision:m" }; }
      return { executed: true };
    };
  }, { lang, rows: ROWS, fail });
  await page.addScriptTag({ content: js });
  await page.evaluate(() => globalThis.mountTypeReview(document.getElementById("host"), { admin: true }));
  return page;
}

const calls = (page, op) => page.evaluate((op) => globalThis.__calls.filter((c) => c[0] === op).map((c) => c[1]), op);

test("a new type row has its facts and only the more button, with no approve step", async () => {
  const page = await openReview();
  const row = page.locator('.conv-row[data-name="partner"]');
  assert.match(await row.locator(".conv-facts").textContent(), /Came from sync · first seen 2026-12-01 · 4 items use it · Close to: person/);
  assert.deepEqual(await row.locator("[data-act]").evaluateAll((b) => b.map((x) => x.dataset.act)), ["more"]);
  assert.equal(await page.locator("text=Approve").count(), 0);
  assert.match(await page.locator("summary").textContent(), /New types · 3/);
  await page.close();
});

test("retire asks once, and a failure is shown inline in the row with the buttons still usable", async () => {
  const page = await openReview({ fail: ["typeReject"] });
  const row = page.locator('.conv-row[data-name="partner"]');
  await row.locator('[data-act="more"]').click();
  await page.locator(".choice-menu .choice-row", { hasText: "Retire" }).click();
  assert.match(await row.locator(".conv-ask").textContent(), /Retire partner\?/);
  await row.locator('[data-form="save"]').click();
  const err = row.locator(".conv-err");
  await err.waitFor({ state: "visible" });
  assert.match(await err.textContent(), /did not go through.*server said no/);
  assert.equal(await row.locator('[data-form="save"]').isEnabled(), true);
  assert.deepEqual(await calls(page, "typeReject"), [["partner"]]);
  await page.close();
});

test("undo merge asks for a reason and sends it", async () => {
  const page = await openReview({ lang: "ko" });
  const row = page.locator('.conv-row[data-name="client"]');
  await row.locator('[data-act="more"]').click();
  assert.deepEqual(await page.locator(".choice-menu .choice-name").allTextContents(), ["이름 바꾸기", "합치기", "합치기 되돌리기", "폐기"]);
  await page.locator(".choice-menu .choice-row").nth(2).click();
  await row.locator('[data-form="save"]').click();
  assert.match(await row.locator(".conv-err").textContent(), /이 칸을 채워 주세요/);
  await row.locator(".conv-why").fill("다른 뜻이었어요");
  await row.locator('[data-form="save"]').click();
  await page.waitForSelector('.conv-row[data-name="client"]', { state: "detached" });
  assert.deepEqual(await calls(page, "typeUnmerge"), [["decision:type-merge-client-into-customer", "다른 뜻이었어요"]]);
  await page.close();
});

test("the more menu offers rename and merge, and merge runs with Save and stops with Cancel", async () => {
  const page = await openReview();
  const row = page.locator('.conv-row[data-name="partner"]');
  await row.locator('[data-act="more"]').click();
  const items = page.locator(".choice-menu .choice-row");
  assert.deepEqual(await items.locator(".choice-name").allTextContents(), ["Rename", "Merge", "Retire"]);
  await items.nth(1).click();
  assert.equal(await row.locator(".conv-into").inputValue(), "person");
  await row.locator('[data-form="cancel"]').click();
  assert.equal(await row.locator(".conv-form").isHidden(), true);
  assert.equal(await row.locator('[data-act="more"]').isVisible(), true);
  assert.deepEqual(await calls(page, "typeMerge"), []);
  await row.locator('[data-act="more"]').click();
  await page.locator(".choice-menu .choice-row").nth(1).click();
  await row.locator(".conv-why").fill("same thing");
  await row.locator('[data-form="save"]').click();
  await page.locator(".conv-merged").waitFor();
  assert.deepEqual(await calls(page, "typeMerge"), [["partner", "person", "same thing"]]);
  await page.close();
});

test("a relation type has no merge in its menu", async () => {
  const page = await openReview();
  await page.locator('.conv-row[data-name="works_with"] [data-act="more"]').click();
  assert.deepEqual(await page.locator(".choice-menu .choice-name").allTextContents(), ["Rename", "Retire"]);
  await page.close();
});

test("the more button sits on the name line at desktop width and nothing overflows at phone width", async () => {
  const page = await openReview();
  const row = page.locator('.conv-row[data-name="partner"]');
  const name = await row.locator(".conv-name").boundingBox(), more = await row.locator('[data-act="more"]').boundingBox();
  assert.ok(more.y <= name.y + name.height && more.y + more.height >= name.y);
  const phone = await openReview({ width: 390 });
  assert.equal(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await phone.close();
  const shots = process.env.TYPE_REVIEW_SHOTS;
  if (shots) {
    for (const lang of ["en", "ko"]) for (const width of [1440, 390]) {
      const p = await openReview({ lang, width });
      await p.locator("#host").screenshot({ path: join(shots, `type-review-${lang}-${width}.png`) });
      await p.locator('.conv-row[data-name="partner"] [data-act="more"]').click();
      await p.waitForTimeout(400);
      await p.screenshot({ path: join(shots, `type-review-${lang}-${width}-menu.png`) });
      await p.locator(".choice-menu .choice-row").nth(1).click();
      await p.locator("#host").screenshot({ path: join(shots, `type-review-${lang}-${width}-merge.png`) });
      await p.close();
    }
  }
  await page.close();
});
