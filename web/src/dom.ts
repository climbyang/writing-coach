// Tiny DOM helper. All text goes through textContent: nothing from the server or the
// model is ever parsed as HTML.

type Child = Node | string | null | undefined | false;

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, any> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = String(v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") (el as any)[k] = v;
    else el.setAttribute(k, String(v));
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    el.append(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return el;
}

export function mount(...nodes: Node[]): void {
  const root = document.getElementById("app")!;
  root.replaceChildren(...nodes);
  window.scrollTo(0, 0);
}

/** Show text with [start, end) spans highlighted. */
export function highlighted(text: string, spans: Array<[number, number]>): HTMLElement {
  const box = h("div", { class: "essay-text" });
  const sorted = [...spans].sort((a, b) => a[0] - b[0]);
  let pos = 0;
  for (const [s, e] of sorted) {
    if (s < pos) continue;
    box.append(text.slice(pos, s), h("mark", {}, text.slice(s, e)));
    pos = e;
  }
  box.append(text.slice(pos));
  return box;
}

export const GENRE_LABEL: Record<string, string> = {
  narrative: "Narrative",
  persuasive: "Persuasive",
  information: "Information",
};

export function fmtClock(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
