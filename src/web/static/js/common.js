// Shared by both pages: DOM helper, API calls, number formats, theme.

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    // Through the CSSOM: the page's CSP blocks style="..." attributes.
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";
export function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined) continue;
    if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function api(path, { signal } = {}) {
  let response;
  try {
    response = await fetch(path, { signal, headers: { Accept: "application/json" } });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0, "offline", "The app server did not answer. Is it still running?");
  }
  let body = null;
  try { body = await response.json(); } catch (e) { /* not JSON */ }
  if (!response.ok) {
    const err = (body && body.error) || {};
    throw new ApiError(response.status, err.code || `http_${response.status}`,
      err.message || `The server answered ${response.status}.`);
  }
  return body;
}

export const fmt = {
  ms(v) {
    if (v === null || v === undefined) return "–";
    if (v < 1) return `${v.toFixed(2)} ms`;
    if (v < 10) return `${v.toFixed(1)} ms`;
    return `${Math.round(v)} ms`;
  },
  int(v) { return v === null || v === undefined ? "–" : Math.round(v).toLocaleString("en-US"); },
  dec(v, d = 2) { return v === null || v === undefined ? "–" : Number(v).toFixed(d); },
  obs(n) { return `OBS ${String(n).padStart(4, "0")}`; },
};

// ---------- theme ----------

function currentTheme() {
  const set = document.documentElement.getAttribute("data-theme");
  if (set) return set;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function setupTheme(button) {
  const label = () => {
    const dark = currentTheme() === "dark";
    button.textContent = dark ? "Light" : "Dark";
    button.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
  };
  button.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("theme", next); } catch (e) { /* not saved */ }
    label();
    document.dispatchEvent(new CustomEvent("themechange"));
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", label);
  label();
}

// ---------- SQL highlighting (keywords, functions, placeholders) ----------

const KEYWORDS = new Set(("select from where and or not exists in join straight_join on as order by limit " +
  "with union all group over row_number desc asc null is ignore index force natural language mode " +
  "against match left inner true sum max min coalesce").split(" "));
const FUNCTIONS = new Set(["vec_distance_cosine", "match", "row_number", "sum", "max", "coalesce"]);

export function highlightSql(sql) {
  const out = document.createDocumentFragment();
  const re = /('(?:[^'\\]|\\.)*')|(%s)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z_0-9]*)|(\s+|.)/g;
  let m;
  let placeholder = 0;
  while ((m = re.exec(sql))) {
    if (m[1]) out.append(el("span", { class: "s" }, m[1]));
    else if (m[2]) out.append(el("span", { class: "p", title: `parameter ${++placeholder}` }, "%s"));
    else if (m[3]) out.append(el("span", { class: "n" }, m[3]));
    else if (m[4]) {
      const word = m[4].toLowerCase();
      const next = sql[re.lastIndex] === "(";
      if (FUNCTIONS.has(word) && next) out.append(el("span", { class: "f" }, m[4]));
      else if (KEYWORDS.has(word) && m[4] === m[4].toUpperCase()) out.append(el("span", { class: "k" }, m[4]));
      else out.append(m[4]);
    } else out.append(m[5]);
  }
  return out;
}

export async function copyText(text, button) {
  const before = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch (e) {
    button.textContent = "Select and copy";
  }
  setTimeout(() => { button.textContent = before; }, 1600);
}

export function readCssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
