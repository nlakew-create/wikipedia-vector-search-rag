// Panel controls. Each returns {el, input, get(), set(v)}; `onInput` runs
// on every change (sliders while dragging), `onCommit` when a change ends.
import { el } from "../common.js";

let uid = 0;
const nextId = (name) => `c-${name}-${++uid}`;

export function slider({ name, label, min, max, step = 1, value, format = String, help, onInput, onCommit }) {
  const id = nextId(name);
  const out = el("output", { for: id }, format(value));
  const input = el("input", { type: "range", id, name, min, max, step, value });
  input.addEventListener("input", () => { out.textContent = format(Number(input.value)); onInput && onInput(Number(input.value)); });
  input.addEventListener("change", () => onCommit && onCommit(Number(input.value)));
  const node = el("div", { class: "control" },
    el("div", { class: "control-head" }, el("label", { for: id }, label), out),
    input, help ? el("p", { class: "help", id: `${id}-help` }, help) : null);
  if (help) input.setAttribute("aria-describedby", `${id}-help`);
  return {
    el: node, input,
    get: () => Number(input.value),
    set: (v) => { input.value = v; out.textContent = format(Number(input.value)); },
    setLabel: (text) => { out.textContent = text; },
    disable: (off) => { input.disabled = off; },
  };
}

export function segmented({ name, legend, options, value, onChange }) {
  const box = el("div", { class: "segmented", role: "radiogroup", "aria-label": legend });
  for (const [v, label, sub] of options) {
    const input = el("input", { type: "radio", name, value: v, checked: v === value });
    input.addEventListener("change", () => onChange && onChange(v));
    box.append(el("label", {}, input, el("span", {}, el("b", {}, label), sub ? el("small", {}, sub) : null)));
  }
  return {
    el: el("div", { class: "control" }, el("div", { class: "control-head" }, el("span", { class: "name" }, legend)), box),
    get: () => box.querySelector("input:checked")?.value,
    set: (v) => { for (const i of box.querySelectorAll("input")) i.checked = i.value === v; },
  };
}

export function toggle({ name, label, checked, onChange }) {
  const input = el("input", { type: "checkbox", name, role: "switch", checked });
  input.addEventListener("change", () => onChange && onChange(input.checked));
  return {
    el: el("div", { class: "control" }, el("label", { class: "toggle" }, el("span", {}, label), input)),
    input,
    get: () => input.checked,
    set: (v) => { input.checked = Boolean(v); },
  };
}

export function selectBox({ name, label, options, value, onChange }) {
  const id = nextId(name);
  const select = el("select", { id, name });
  for (const o of options) select.append(o instanceof Node ? o : el("option", { value: o[0] }, o[1]));
  select.value = value ?? "";
  select.addEventListener("change", () => onChange && onChange(select.value));
  return {
    el: el("div", { class: "control" }, el("div", { class: "control-head" }, el("label", { for: id }, label)), select),
    select,
    get: () => select.value,
    set: (v) => { select.value = v ?? ""; },
  };
}

export function textField({ name, label, value, list, placeholder, onChange }) {
  const id = nextId(name);
  const input = el("input", { class: "field-input", id, name, value: value ?? "", list, placeholder, autocomplete: "off" });
  input.addEventListener("change", () => onChange && onChange(input.value.trim()));
  return {
    el: el("div", { class: "control" }, el("div", { class: "control-head" }, el("label", { for: id }, label)), input),
    input,
    get: () => input.value.trim(),
    set: (v) => { input.value = v ?? ""; },
  };
}

export function group(title, ...children) {
  return el("fieldset", { class: "group" }, el("legend", {}, title), ...children);
}

export function debounce(fn, ms) {
  let t = null;
  const wrapped = (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
  wrapped.cancel = () => clearTimeout(t);
  return wrapped;
}

export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// A cancellable sequence of timed steps. Each run gets a token; starting
// again or cancel() makes older runs stop at their next step (F05).
export class Sequence {
  constructor() { this.token = 0; }
  cancel() { this.token += 1; }
  async run(steps) {
    const token = ++this.token;
    for (const [ms, fn] of steps) {
      if (token !== this.token) return false;
      fn();
      if (ms && !reducedMotion()) await new Promise((r) => setTimeout(r, ms));
    }
    return token === this.token;
  }
}

// A section that folds away the advanced controls ("Refine"). Closed by
// default; when closed it shows how many settings are active.
export function fold({ title, children = [], open = false }) {
  const id = nextId("fold");
  const count = el("span", { class: "fold-count" });
  const button = el("button", { type: "button", class: "fold-btn", "aria-expanded": String(open), "aria-controls": id },
    el("span", {}, title), count, el("span", { class: "fold-arrow", "aria-hidden": "true" }, "▾"));
  const body = el("div", { class: "fold-body", id, hidden: !open }, ...children);
  button.addEventListener("click", () => {
    const now = body.hidden;
    body.hidden = !now;
    button.setAttribute("aria-expanded", String(now));
  });
  return {
    el: el("section", { class: "fold" }, button, body),
    body,
    setCount: (n) => { count.textContent = n ? `${n} active` : ""; },
    open: () => { body.hidden = false; button.setAttribute("aria-expanded", "true"); },
  };
}

// The last step of every screen: where to go next, with the question.
// Pinned at the bottom of its panel, so it is visible without scrolling.
export function goFurther(links, { row = false } = {}) {
  return el("nav", { class: `further${row ? " is-row" : ""}`, "aria-label": "Go further" },
    el("h2", {}, "Go further"),
    el("ul", {}, ...links.filter(Boolean).map(([label, href, short]) =>
      el("li", {}, el("a", { href, "aria-label": label.replace(" →", "") },
        el("span", { class: "long" }, label.includes("→") ? label : `${label} →`),
        el("span", { class: "short", "aria-hidden": "true" }, `${short || label} →`))))));
}

export const withQ = (path, q) => (q ? `${path}?q=${encodeURIComponent(q)}` : path);

// Example questions, each with a one-word tag of what it shows.
export const EXAMPLES = [
  { q: "Which icy moon has salt from an ocean under its crust coating its surface?", tag: "meaning" },
  { q: "Which moon might have an ocean under its ice?", tag: "filters", category: "Moons of Jupiter" },
  { q: "Where is the tallest volcano on any planet, at about 22 km high?", tag: "hybrid wins", mode: "hybrid" },
  { q: "What is the capital of France?", tag: "not in our data" },
];

export function examplesList(onPick, items = EXAMPLES) {
  return el("ul", { class: "examples", "aria-label": "Example questions" },
    ...items.map((x) => el("li", {}, el("button", { type: "button", class: "example", onclick: () => onPick(x) },
      el("span", { class: "example-q" }, x.q), el("span", { class: "example-tag" }, x.tag)))));
}

// A passage that starts at a sentence boundary near the first word of the
// question it contains; never mid-word or mid-sentence. `cut` says whether
// text before it was left out (shown as a leading "…").
export function snippet(raw, question) {
  // Wiki section headings ("=== Presence of water ===") are not sentences.
  const text = raw.replace(/={2,}[^=]*={2,}/g, " ").replace(/\s+/g, " ").trim();
  const re = wordPattern(question);
  const hit = re ? re.exec(text) : null;
  const target = hit ? hit.index : 0;
  const starts = [];
  // The chunk's first characters count as a sentence start only if they
  // look like one: a capital and at least four words before the full stop.
  const first = text.match(/^[A-Z0-9"“(][^.!?]*[.!?]/);
  if (/^[A-Z0-9"“(]/.test(text) && (!first || first[0].split(" ").length >= 4)) starts.push(0);
  for (const m of text.matchAll(/[.!?]["”')\]]?\s+(?=[A-Z0-9"“(])/g)) starts.push(m.index + m[0].length);
  let start = starts.filter((i) => i <= target).pop();
  if (start === undefined) start = starts.length ? starts[0] : 0;
  const cut = start > 0 || starts[0] !== 0;
  return { text: text.slice(start), cut };
}

// Short text for the map tooltip: whole words only.
export function shortText(text, max = 140) {
  if (text.length <= max) return text;
  return `${text.slice(0, text.lastIndexOf(" ", max))}…`;
}

function wordPattern(question) {
  const words = [...new Set((question.toLowerCase().match(/[a-z0-9]{4,}/g) || []).filter((w) => !STOP.has(w)))]
    .map((w) => w.replace(/(es|s)$/, "")).filter((w) => w.length >= 3);
  return words.length ? new RegExp(`\\b(${words.join("|")})[a-z]*`, "i") : null;
}

// Mark the question's content words in a passage (prefix match, so "moon"
// also marks "moons"). Returns DOM nodes.
const STOP = new Set("which what where when does have from into that this there their about under with near might many much some than then them they were will would could should also only very most more over such each other just like your any".split(" "));
export function markWords(text, question) {
  const one = wordPattern(question);
  if (!one) return [text];
  const re = new RegExp(one.source, "gi");
  const out = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(el("mark", {}, m[0]));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
