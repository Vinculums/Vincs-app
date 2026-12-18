import { api, cfg, isWriteConflict, messageOf, type NodeContext } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { fillTopicList, forgetTopics, isWhen } from "./authoring";

type Kind = "concept" | "record" | "decision" | "episode";
type Basics = { title: string; oneLiner: string; topic: string; tags: string[]; when: string };
type BasicsSource = NodeContext & { domain?: string };

const lineField = (k: Kind): "one_liner" | "summary" | "note" =>
  k === "concept" ? "one_liner" : k === "episode" ? "summary" : "note";
const whenField = (k: Kind): "content_time" | "date" | null =>
  k === "episode" ? "date" : k === "decision" ? null : "content_time";

async function readExtras(id: string, k: Kind): Promise<{ ok: boolean; tags: string[]; when: string }> {
  try {
    const g: any = await api.graph(cfg.owner, { seed: id, depth: 1 });
    const n = (g?.nodes || []).find((x: any) => x.id === id);
    if (!n) return { ok: false, tags: [], when: "" };
    const tags = Array.isArray(n.tags) ? n.tags.map(String) : [];
    const when = k === "episode" ? (isWhen(String(n.ts || "")) ? String(n.ts) : "")
      : String(n.content_ts || "");
    return { ok: true, tags, when };
  } catch { return { ok: false, tags: [], when: "" }; }
}

export async function drawBasics(box: HTMLElement, id: string, src: BasicsSource,
                                 onSaved: (domain: string) => void, canEdit = true): Promise<void> {
  const k = src.node_kind as Kind;
  if ((k as string) === "entity") {
    const { drawEntityPanel } = await import("./entity-panel");
    await drawEntityPanel(box, id);
    return;
  }
  if (!["concept", "record", "decision", "episode"].includes(k)) { box.innerHTML = ""; return; }
  const A = COPY.author;
  const props = src.props || {};
  const extras = await readExtras(id, k);
  if (!box.isConnected) return;
  const cur: Basics = {
    title: src.title || "",
    oneLiner: lineField(k) === "note" ? String(props.note ?? "") : src.one_liner || "",
    topic: src.domain || "",
    tags: extras.tags,
    when: extras.when,
  };
  const none = `<span class="hint">${esc(COPY.ui.common.none)}</span>`;
  const unknown = `<span class="hint">${esc(A.extrasFail)}</span>`;
  const wf = whenField(k);
  const view = () => {
    box.innerHTML = `
      <section class="node-basics">
        <div class="props-head">
          <h3 class="hint rail-sec">${esc(A.basicsTitle)}</h3>
          ${canEdit ? `<button class="rail-x basics-edit-btn" type="button" aria-label="${esc(A.basicsEditTip)}"
                  data-tip="${esc(A.basicsEditTip)}">${esc(A.basicsEdit)}</button>` : ""}
        </div>
        <dl class="props-dl">
          <div class="props-row"><dt>${esc(A.fOneLiner)}</dt><dd>${cur.oneLiner ? esc(cur.oneLiner) : none}</dd></div>
          <div class="props-row"><dt>${esc(A.fTopic)}</dt><dd>${cur.topic ? esc(cur.topic) : none}</dd></div>
          <div class="props-row"><dt>${esc(A.fTags)}</dt><dd>${!extras.ok ? unknown
            : cur.tags.length ? esc(cur.tags.join(", ")) : none}</dd></div>
          ${wf ? `<div class="props-row"><dt>${esc(A.fWhen)}</dt><dd>${!extras.ok ? unknown
            : cur.when ? esc(cur.when) : none}</dd></div>` : ""}
        </dl>
      </section>`;
    box.querySelector(".basics-edit-btn")?.addEventListener("click", edit);
  };

  function edit() {
    const f = (idn: string, label: string, val: string, ph = "", hint = "", off = false) =>
      `<label class="ei-field"><span>${esc(label)}</span>
         <input id="${idn}" type="text" autocomplete="off" value="${esc(val)}" placeholder="${esc(ph)}"
                ${idn === "nb-topic" ? 'list="nb-topics" spellcheck="false"' : ""}${off ? " disabled" : ""}/>
         ${hint ? `<small class="hint">${esc(off ? A.extrasFail : hint)}</small>` : ""}</label>`;
    box.innerHTML = `
      <section class="node-basics props-editing">
        <div class="props-head"><h3 class="hint rail-sec">${esc(A.basicsTitle)}</h3></div>
        ${f("nb-title", A.fTitle, cur.title)}
        <label class="ei-field"><span>${esc(A.fOneLiner)}</span>
          <textarea id="nb-ol" rows="2">${esc(cur.oneLiner)}</textarea></label>
        ${f("nb-topic", A.fTopic, cur.topic, A.topicHint)}
        <datalist id="nb-topics"></datalist>
        ${f("nb-tags", A.fTags, cur.tags.join(", "), "", A.tagsHint, !extras.ok)}
        ${wf ? f("nb-when", A.fWhen, cur.when, A.datePh, A.whenHint, !extras.ok) : ""}
        <p class="hint props-status" role="status"></p>
        <div class="props-acts">
          <button class="btn" type="button" data-nb="cancel">${esc(COPY.ui.viewx.propsCancel)}</button>
          <button class="btn btn-primary" type="button" data-nb="save">${esc(COPY.ui.viewx.propsSave)}</button>
        </div>
      </section>`;
    void fillTopicList(box.querySelector<HTMLDataListElement>("#nb-topics")!);
    const q = <T extends HTMLElement>(s: string) => box.querySelector<T>(s);
    const status = (html: string) => { const s = q(".props-status"); if (s) s.innerHTML = html; };
    const read = (): Basics => ({
      title: q<HTMLInputElement>("#nb-title")!.value.trim(),
      oneLiner: q<HTMLTextAreaElement>("#nb-ol")!.value.trim(),
      topic: q<HTMLInputElement>("#nb-topic")!.value.trim(),
      tags: q<HTMLInputElement>("#nb-tags")!.value.split(",").map((t) => t.trim()).filter(Boolean),
      when: q<HTMLInputElement>("#nb-when")?.value.trim() || "",
    });

    async function save() {
      const next = read();
      if (!next.title) { status(esc(A.needTitle)); q<HTMLInputElement>("#nb-title")!.focus(); return; }
      if (next.when && !isWhen(next.when)) { status(esc(A.dateBad)); q<HTMLInputElement>("#nb-when")?.focus(); return; }
      const node: { id: string; type: string } & Record<string, unknown> = { id, type: k };
      if (next.title !== cur.title) node.title = next.title;
      if (next.topic !== cur.topic) node.domain = next.topic;
      if (extras.ok && next.tags.join("\u0000") !== cur.tags.join("\u0000")) node.tags = next.tags;
      if (extras.ok && wf && next.when !== cur.when) node[wf] = next.when;
      const lf = lineField(k);
      const lineChanged = next.oneLiner !== cur.oneLiner;
      if (lineChanged && lf !== "note") node[lf] = next.oneLiner;
      if (Object.keys(node).length === 2 && !lineChanged) { status(esc(A.basicsNoChange)); return; }
      const btns = [...box.querySelectorAll<HTMLButtonElement>(".props-acts button")];
      btns.forEach((b) => { b.disabled = true; });
      status(esc(COPY.ui.viewx.propsSaving));
      const conflict = () => {
        status(`${esc(COPY.ui.viewx.propsConflict)} <button class="rail-x nb-reload" type="button">${
          esc(COPY.ui.viewx.propsReload)}</button>`);
        q(".nb-reload")?.addEventListener("click", () => onSaved(cur.topic));
        q<HTMLButtonElement>('[data-nb="cancel"]')!.disabled = false;
      };
      try {
        if (lineChanged && lf === "note") node.props_patch = { note: next.oneLiner || null };
        const res: any = await api.editNode(node, src.rev ?? 0);
        if (isWriteConflict(res)) { conflict(); return; }
        if (res?.executed === false) throw new Error(res.error || "");
        const merged = (res?.merged?.nodes?.created || 0) + (res?.merged?.nodes?.matched || 0);
        if (!merged) throw new Error((res?.warnings || []).join(" · "));
        if (node.domain !== undefined) forgetTopics();
        void import("./lnb").then((m) => m.refreshLnb({ quiet: true }));
        onSaved(next.topic);
      } catch (err: any) {
        if (isWriteConflict(err)) { conflict(); return; }
        btns.forEach((b) => { b.disabled = false; });
        const why = messageOf(err, "").trim();
        status(`<span class="error-banner">${esc(A.basicsFail)}</span>${why ? ` <span class="hint">${esc(why)}</span>` : ""}`);
      }
    }

    q('[data-nb="cancel"]')!.addEventListener("click", view);
    q('[data-nb="save"]')!.addEventListener("click", () => void save());
    box.querySelector(".node-basics")!.addEventListener("keydown", (e) => {
      const ke = e as KeyboardEvent;
      if (ke.key === "Escape") { ke.stopPropagation(); view(); return; }
      if (ke.key !== "Enter" || ke.isComposing) return;
      const inArea = ke.target instanceof HTMLTextAreaElement;
      if (inArea && !(ke.ctrlKey || ke.metaKey)) return;
      if ((ke.target as HTMLElement).closest("button")) return;
      ke.preventDefault();
      void save();
    });
    q<HTMLInputElement>("#nb-title")!.focus();
  }

  view();
}
