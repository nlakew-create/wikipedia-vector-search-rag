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
  for (const [v, label] of options) {
    const input = el("input", { type: "radio", name, value: v, checked: v === value });
    input.addEventListener("change", () => onChange && onChange(v));
    box.append(el("label", {}, input, el("span", {}, label)));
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
