import { api, cfg, WEB } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { listHosts } from "./role-sync";
import { exportFile } from "./role-export";
import { enabledAdapters, hostLine } from "./agent-editor";
import type { Adapter } from "./hosts";

type Props = Record<string, unknown>;
type RuleLine = { label?: string; how?: string };
type Enforcement = { output_check?: boolean; hosts?: Record<string, string> };
export type CheckResult = { verdict?: string; failed_checks?: string[]; person_only_actions?: string[];
  evidence_sentences?: string[]; notes?: string[] };

const stateText = (s: string): string => {
  const E = COPY.ui.agentEditor;
  return E.states[s as keyof typeof E.states] || s;
};

const cannotReason = (s: string): string => COPY.ui.agentTest.cannotReasons[s] || stateText(s);

const capFirst = (text: string): string => text ? text[0].toUpperCase() + text.slice(1) : text;

export function cannotEnforce(a: Adapter, agentId: string, props: Props, rules: { rules?: RuleLine[]; enforcement?: Enforcement[] } | null): string[] {
  const T = COPY.ui.agentTest;
  const l = hostLine(a, agentId, props);
  const out: string[] = [];
  const field = (label: string, c: { value: string; state: string }) => {
    if (c.state !== "enforced") out.push(T.fieldRule(capFirst(label), cannotReason(c.state)));
  };
  field(T.fieldModel, l.model);
  field(T.fieldEffort, l.effort);
  field(T.fieldLimit, l.limit);
  const lines = rules?.rules || [], enf = rules?.enforcement || [];
  lines.forEach((line, i) => {
    const e = enf[i] || {};
    if (e.output_check) return;
    const s = (e.hosts || {})[a.id];
    if (s && s !== "enforced") out.push(T.fieldRule(capFirst(String(line.label || line.how || "")), cannotReason(s)));
  });
  return out;
}

export function checkHtml(r: CheckResult | null): string {
  const T = COPY.ui.agentTest;
  if (!r || typeof r.verdict !== "string") return `<p class="error-banner">${esc(T.checkFail)}</p>`;
  const list = (title: string, xs: string[] | undefined) => xs && xs.length
    ? `<p class="at-k">${esc(title)}</p><ul class="at-list">${xs.map((x) => `<li>${esc(String(x))}</li>`).join("")}</ul>` : "";
  return `<p class="at-verdict" data-verdict="${esc(r.verdict)}">${esc(T.verdict(r.verdict))}</p>
    ${list(T.failed, r.failed_checks)}${list(T.personOnly, r.person_only_actions)}${list(T.evidence, r.evidence_sentences)}
    ${(r.notes || []).map((n) => `<p class="hint">${esc(String(n))}</p>`).join("")}`;
}

export function previewHtml(a: Adapter, agentId: string, props: Props, exported: unknown, rules: { rules?: RuleLine[]; enforcement?: Enforcement[] } | null): string {
  const T = COPY.ui.agentTest, E = COPY.ui.agentEditor;
  const l = hostLine(a, agentId, props);
  const f = exportFile(exported);
  const file = !f ? `<p class="hint">${esc(T.hostFail)}</p>`
    : f.text == null ? `<p class="hint">${esc(T.fileBinary(f.filename))}</p>`
    : `<p class="at-k">${esc(T.file)} <code>${esc(f.filename)}</code></p><pre class="at-file">${esc(f.text)}</pre>`;
  const val = (label: string, c: { value: string; state: string }) =>
    `<dt>${esc(label)}</dt><dd><code>${esc(c.value || E.hostDecides)}</code> <span class="at-state" data-state="${esc(c.state)}">${esc(stateText(c.state))}</span></dd>`;
  const cannot = cannotEnforce(a, agentId, props, rules);
  return `${file}
    <p class="at-k">${esc(T.resolved)}</p><dl class="at-values">${val(T.fieldModel, l.model)}${val(T.fieldEffort, l.effort)}${val(T.fieldLimit, l.limit)}</dl>
    <p class="at-k">${esc(T.cannot)}</p>${cannot.length
      ? `<ul class="at-list at-cannot">${cannot.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`
      : `<p class="hint">${esc(T.cannotNone)}</p>`}`;
}

export function mountAgentTest(box: HTMLElement, agentId: string, props: Props, live: () => boolean): void {
  const T = COPY.ui.agentTest;
  box.innerHTML = `<h3 class="pe-group-h">${esc(T.title)}</h3>
    <form class="at-check"><label class="at-k" for="at-answer">${esc(T.checkLabel)}</label>
      <textarea id="at-answer" rows="5"></textarea>
      <div class="at-acts"><button type="submit" class="btn">${esc(T.checkRun)}</button><span class="hint">${esc(T.checkHint)}</span></div>
      <div class="at-result" role="status" aria-live="polite"></div></form>
    <div class="at-host"><label class="at-k" for="at-pick">${esc(T.hostLabel)}</label>
      <select id="at-pick" disabled><option value="">${esc(T.hostLoading)}</option></select>
      <div class="at-preview" aria-live="polite"></div></div>`;
  const form = box.querySelector<HTMLFormElement>(".at-check")!;
  const result = box.querySelector<HTMLElement>(".at-result")!;
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = box.querySelector<HTMLTextAreaElement>("#at-answer")!.value;
    if (!text.trim()) { result.innerHTML = `<p class="hint">${esc(T.checkEmpty)}</p>`; return; }
    result.innerHTML = `<p class="hint">${esc(T.checkRunning)}</p>`;
    void api.roleCheck(cfg.owner, agentId, text).catch(() => null).then((r) => {
      if (live()) result.innerHTML = checkHtml(r && r.executed ? r : null);
    });
  });
  const pick = box.querySelector<HTMLSelectElement>("#at-pick")!;
  const preview = box.querySelector<HTMLElement>(".at-preview")!;
  let adapters: Adapter[] = [];
  void Promise.all([api.roleHosts(cfg.owner).catch(() => null), WEB ? Promise.resolve(null) : listHosts().catch(() => null)])
    .then(([h, desk]) => {
      if (!live()) return;
      adapters = enabledAdapters(h?.executed ? (h.hosts || []).filter(Boolean) : [], desk);
      pick.innerHTML = adapters.length
        ? `<option value="">${esc(T.hostPick)}</option>${adapters.map((a) => `<option value="${esc(a.id)}">${esc(a.label)}</option>`).join("")}`
        : `<option value="">${esc(T.noHosts)}</option>`;
      pick.disabled = !adapters.length;
    });
  pick.addEventListener("change", () => {
    const a = adapters.find((x) => x.id === pick.value);
    if (!a) { preview.innerHTML = ""; return; }
    preview.innerHTML = `<p class="hint">${esc(T.hostLoading)}</p>`;
    const format = String((a as any).delivery?.format || "");
    void Promise.all([
      format ? api.roleExport(cfg.owner, agentId, format).catch(() => null) : Promise.resolve(null),
      api.roleRuleLines(cfg.owner, agentId, a.id).catch(() => null),
    ]).then(([exp, rules]) => {
      if (!live() || pick.value !== a.id) return;
      preview.innerHTML = previewHtml(a, agentId, props, exp, rules?.executed ? rules : null);
    });
  });
}
