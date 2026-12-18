export function pageTop(el: HTMLElement, html: string): HTMLElement {
  const host = el.querySelector<HTMLElement>(":scope > .home") ?? el;
  let top = host.querySelector<HTMLElement>(":scope > .page-top");
  if (!top) {
    top = document.createElement("div");
    top.className = "page-top";
    host.prepend(top);
  }
  top.innerHTML = html;
  return top;
}
