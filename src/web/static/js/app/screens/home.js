// Home: pick one of the four screens.
import { el, svg } from "../../common.js";

function drawing(kind) {
  const s = svg("svg", { viewBox: "0 0 160 120", "aria-hidden": "true" });
  const dots = [[30, 30], [52, 22], [44, 48], [70, 40], [96, 30], [120, 44], [108, 70], [82, 78], [58, 86], [130, 92], [36, 76], [140, 24]];
  if (kind === "explore") {
    dots.forEach(([x, y], i) => s.append(svg("circle", { class: `c${(i % 6) + 1}`, cx: x, cy: y, r: 3.2 })));
    for (const [x, y] of [[70, 40], [96, 30], [58, 86]]) s.append(svg("line", { class: "line", x1: 80, y1: 60, x2: x, y2: y }));
    s.append(svg("path", { class: "ink", d: "M80,52 L88,60 L80,68 L72,60 Z" }));
    s.append(svg("circle", { class: "faint", cx: 80, cy: 60, r: 14 }));
  } else if (kind === "compare") {
    for (const [i, x] of [[0, 22], [1, 66], [2, 110]]) {
      for (let r = 0; r < 4; r++) {
        const filled = (i + r) % 3 !== 2;
        s.append(svg("rect", { class: filled ? ["cv", "ch", "ck"][i] : "faint", x, y: 18 + r * 22, width: 30, height: 14 }));
      }
    }
    s.append(svg("line", { class: "line", x1: 52, y1: 25, x2: 66, y2: 47 }));
    s.append(svg("line", { class: "line", x1: 96, y1: 47, x2: 110, y2: 25 }));
  } else if (kind === "lab") {
    s.append(svg("path", { class: "line lv", d: "M20,100 C40,40 70,28 140,22" }));
    s.append(svg("path", { class: "line lk", d: "M20,100 C50,70 90,50 140,40" }));
    s.append(svg("path", { class: "faint", d: "M20,100 L140,100 M20,100 L20,15" }));
    s.append(svg("circle", { class: "cv", cx: 62, cy: 42, r: 5 }));
    s.append(svg("rect", { class: "cv", x: 100, y: 70, width: 12, height: 30 }));
    s.append(svg("rect", { class: "faint", x: 118, y: 52, width: 12, height: 48 }));
  } else {
    for (let r = 0; r < 3; r++) {
      for (let c = 0; c < 4; c++) {
        const done = r === 0 || (r === 1 && c < 2);
        s.append(svg("rect", { class: done ? ["ch", "cv", "c6"][r] : "faint", x: 22 + c * 30, y: 18 + r * 30, width: 22, height: 22 }));
      }
    }
  }
  return s;
}

const TILES = [
  ["explore", "Explore", "Ask a question and see which articles answer it."],
  ["compare", "Compare", "Watch three search methods rank the same question."],
  ["lab", "Index Lab", "Turn the index settings; see speed and recall move."],
  ["expeditions", "Expeditions", "Twelve challenges that check themselves."],
];

export default {
  title: "Home",
  mount(ctx) {
    const done = Object.keys(ctx.progress().done).length;
    ctx.stage.append(el("div", { class: "home" },
      el("header", {},
        el("h1", {}, "Vector Search Lab"),
        el("p", { class: "sub" }, done ? `${done} / 12 expeditions done` : "Vector search in MariaDB, on 291 Wikipedia articles about space"),
        el("a", { class: "primary", href: "/explore" }, "Start exploring")),
      el("nav", { class: "tiles", "aria-label": "Screens" },
        ...TILES.map(([id, name, text]) => el("a", { class: "tile", href: `/${id}` },
          drawing(id), el("span", {}, name), el("small", {}, text))))));
    return { focus: ctx.stage.querySelector(".primary"), unmount() {}, reset() {} };
  },
};
