// The app shell: router, bottom bar, control panel / bottom sheet, player,
// progress and the data every screen shares.
import { api, el, setupTheme } from "../common.js";
import { CHALLENGES, record as recordEvent } from "./challenges.js";
import { queryString, readParams } from "./params.js";
import * as Store from "./store.js";
// Each screen loads when it is first opened.
const SCREENS = {
  home: () => import("./screens/home.js"),
  explore: () => import("./screens/explore.js"),
  compare: () => import("./screens/compare.js"),
  lab: () => import("./screens/lab.js"),
  expeditions: () => import("./screens/expeditions.js"),
};
const TITLES = { home: "Home", explore: "Explore", compare: "Compare", lab: "Index Lab", expeditions: "Expeditions" };
let renderToken = 0;
const PATHS = { "/": "home", "/explore": "explore", "/compare": "compare", "/lab": "lab", "/expeditions": "expeditions" };

const $ = (id) => document.getElementById(id);
const appEl = $("app");
const stage = $("stage");
const panelScroll = $("panel-scroll");
const panelFoot = $("panel-foot");

const loaded = Store.load();
const state = {
  current: null,          // {name, instance, controller}
  progress: loaded.progress,
  recovered: loaded.recovered,
  goal: null,             // the open expedition, if any
  shared: { question: "", lastSearch: null },
  cache: {},
};

// ---------- data shared by the screens (each loaded once) ----------

function once(key, path) {
  if (!state.cache[key]) {
    state.cache[key] = api(path).catch((error) => { delete state.cache[key]; throw error; });
  }
  return state.cache[key];
}

const data = {
  catalogue: () => once("catalogue", "/api/categories"),
  map: () => once("map", "/api/map"),
  findings: () => once("findings", "/api/findings"),
  questions: () => once("questions", "/api/questions"),
  ready: () => api("/api/ready"),
};

// ---------- announcements and progress ----------

function announce(text) {
  const node = $("announcer");
  node.textContent = "";
  setTimeout(() => { node.textContent = text; }, 30);
}

function record(event) {
  const news = recordEvent(state.progress, event);
  Store.save(state.progress);
  if (state.goal && news.done.some((c) => c.id === state.goal.id)) showGoal(true);
  if (news.done.length) announce(`Expedition complete: ${news.done.map((c) => c.name).join(", ")}`);
  return news;
}

// ---------- goal banner ----------

function showGoal(done = false) {
  stage.querySelector(".goal")?.remove();
  const c = state.goal;
  if (!c || state.current?.name !== c.screen) return;
  const finished = done || Boolean(state.progress.done[c.id]);
  stage.append(el("div", { class: `goal${done ? " is-done" : ""}`, role: "status" },
    el("span", { class: "goal-text" }, el("strong", {}, finished ? `Done: ${c.name}` : `${c.name}: `),
      finished ? "" : c.goal),
    el("button", { type: "button", onclick: () => { state.goal = null; showGoal(); } }, "Close")));
}

// ---------- player (Play / Pause / Step in the bar) ----------

const player = {
  handlers: null,
  show(handlers) {
    this.handlers = handlers;
    $("player").hidden = !handlers;
    this.setPlaying(false);
  },
  setPlaying(on) {
    $("play-btn").textContent = on ? "Pause" : "Play";
    $("play-btn").setAttribute("aria-pressed", String(on));
  },
  setEnabled(on) {
    $("play-btn").disabled = !on;
    $("step-btn").disabled = !on;
  },
};
$("play-btn").addEventListener("click", () => player.handlers?.toggle());
$("step-btn").addEventListener("click", () => player.handlers?.step());

// ---------- bottom sheet (phones) ----------

const sheet = {
  sizes: () => [42, Math.round(innerHeight * 0.5), Math.round(innerHeight * 0.82)],
  index: 0,
  set(i) {
    const sizes = this.sizes();
    this.index = Math.max(0, Math.min(sizes.length - 1, i));
    $("panel").style.setProperty("--sheet-h", `${sizes[this.index]}px`);
    $("sheet-handle").setAttribute("aria-expanded", String(this.index > 0));
    $("sheet-handle").lastElementChild.textContent = this.index > 0 ? "Drag down" : "Drag up";
  },
};
(() => {
  const handle = $("sheet-handle");
  const panel = $("panel");
  let startY = null;
  let startH = 0;
  let moved = false;
  handle.addEventListener("pointerdown", (e) => {
    startY = e.clientY;
    startH = panel.getBoundingClientRect().height;
    moved = false;
    handle.setPointerCapture(e.pointerId);
    panel.classList.add("is-dragging");
  });
  handle.addEventListener("pointermove", (e) => {
    if (startY === null) return;
    const h = Math.max(60, Math.min(innerHeight * 0.85, startH + (startY - e.clientY)));
    if (Math.abs(startY - e.clientY) > 4) moved = true;
    panel.style.setProperty("--sheet-h", `${h}px`);
  });
  handle.addEventListener("pointerup", (e) => {
    panel.classList.remove("is-dragging");
    if (startY === null) return;
    const h = panel.getBoundingClientRect().height;
    startY = null;
    if (!moved) { sheet.set(sheet.index === 0 ? 1 : 0); return; }
    const sizes = sheet.sizes();
    let best = 0;
    sizes.forEach((s, i) => { if (Math.abs(s - h) < Math.abs(sizes[best] - h)) best = i; });
    sheet.set(best);
  });
  handle.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp") { e.preventDefault(); sheet.set(sheet.index + 1); }
    if (e.key === "ArrowDown") { e.preventDefault(); sheet.set(sheet.index - 1); }
  });
  const barHeight = () => document.documentElement.style.setProperty("--bar-h", `${$("bar").offsetHeight}px`);
  new ResizeObserver(barHeight).observe($("bar"));
  barHeight();
  sheet.set(0);
})();

// ---------- router ----------

function screenFromPath(pathname) {
  return PATHS[pathname.replace(/\/+$/, "") || "/"] || "home";
}

export function navigate(path, { goal = null, replace = false } = {}) {
  if (goal !== undefined) state.goal = goal;
  history[replace ? "replaceState" : "pushState"]({}, "", path);
  render();
}

async function render() {
  // F09: stop everything the previous screen started (requests, timers,
  // animations) before the next one mounts.
  const token = ++renderToken;
  if (state.current) {
    state.current.controller.abort();
    try { state.current.instance?.unmount(); } catch (e) { console.error(e); }
    state.current = null;
  }
  const name = screenFromPath(location.pathname);
  let screen;
  try {
    screen = (await SCREENS[name]()).default;
  } catch (error) {
    stage.replaceChildren(el("p", { class: "empty", style: "margin:2rem" }, `This screen did not load: ${error.message}`));
    return;
  }
  if (token !== renderToken) return;   // a newer navigation won
  const { values, invalid } = readParams(name, location.search);
  if (invalid.length) {
    // F06: drop what does not fit and show the cleaned address.
    history.replaceState({}, "", `${location.pathname}${queryString(name, values)}`);
  }
  if (state.goal && state.goal.screen !== name) state.goal = null;
  stage.replaceChildren();
  panelScroll.replaceChildren();
  panelFoot.replaceChildren();
  player.show(null);
  appEl.classList.toggle("is-home", name === "home");
  appEl.classList.toggle("no-panel", screen.panel === false);
  for (const link of document.querySelectorAll("#screens a")) {
    if (link.dataset.screen === name) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  $("home-btn").setAttribute("aria-current", name === "home" ? "page" : "false");
  document.title = `${TITLES[name]} – Vector Search Lab`;
  $("sheet-title").textContent = TITLES[name];

  const controller = new AbortController();
  const ctx = {
    name,
    stage, panel: panelScroll, foot: panelFoot,
    signal: controller.signal,
    params: values,
    setParams(next) {
      Object.assign(this.params, next);
      history.replaceState({}, "", `${location.pathname}${queryString(name, this.params)}`);
    },
    navigate, data, shared: state.shared, player, announce, record,
    progress: () => state.progress,
    recovered: () => state.recovered,
    resetProgress() {
      state.progress = Store.reset();
      state.recovered = false;
      announce("Progress reset.");
    },
    openChallenge(c, question) {
      state.shared.question = question || state.shared.question;
      const q = question ? `?q=${encodeURIComponent(question)}` : "";
      navigate(`/${c.screen}${q}`, { goal: c });
    },
    challenges: CHALLENGES,
  };
  state.current = { name, controller, instance: null };
  state.current.instance = screen.mount(ctx);
  showGoal();
  // Each screen names its first action (usually the question box).
  (state.current.instance?.focus || stage).focus({ preventScroll: true });
}

// Links in the bar and inside screens use the router, not a page load.
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href]");
  if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank") return;
  const url = new URL(a.href, location.href);
  if (url.origin !== location.origin || !(url.pathname in PATHS)) return;
  e.preventDefault();
  const carry = url.search || (state.shared.question && url.pathname !== "/expeditions" && url.pathname !== "/"
    ? `?q=${encodeURIComponent(state.shared.question)}` : "");
  navigate(`${url.pathname}${carry}`, { goal: null });
});
$("home-btn").addEventListener("click", () => navigate("/", { goal: null }));
$("reset-btn").addEventListener("click", () => state.current?.instance?.reset?.());
window.addEventListener("popstate", () => render());

// Global keys: / focuses the question; Space plays or pauses.
document.addEventListener("keydown", (e) => {
  const tag = document.activeElement?.tagName;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || document.activeElement?.isContentEditable;
  if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey) {
    const q = stage.querySelector("[data-question]");
    if (q) { e.preventDefault(); q.focus(); q.select(); }
  }
  if (e.key === " " && !typing && tag !== "BUTTON" && tag !== "A" && player.handlers && !$("player").hidden) {
    e.preventDefault();
    player.handlers.toggle();
  }
});

setupTheme($("theme-toggle"));
render();
