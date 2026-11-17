// The star map: one dot per article (src/build_star_map.py: PCA of the
// article vectors). A search adds the question's point and draws a line
// to each result article, nearest first. SVG, no library. Every animation
// carries a token, so a newer search or a screen change cancels it (F05).
import { el, svg } from "../common.js";
import { reducedMotion } from "./ui.js";

const WORLD = 1000;
const ease = (t) => 1 - Math.pow(1 - t, 3);

export class StarMap {
  constructor(container, { onExplore, onPick } = {}) {
    this.box = container;
    this.onExplore = onExplore || (() => {});
    this.onPick = onPick || (() => {});
    this.articles = [];
    this.byId = new Map();
    this.view = { k: 1, tx: 0, ty: 0 };
    this.query = null;
    this.rays = [];
    this.labels = [];
    this.previews = new Map();
    this.token = 0;
    this.pointers = new Map();
    this.cursor = -1;

    this.svg = svg("svg", { class: "map-svg", "aria-hidden": "true" });
    this.gGrid = svg("g");
    this.gRays = svg("g");
    this.gStars = svg("g");
    this.gLabels = svg("g");
    this.gQuery = svg("g", { class: "qpoint" });
    this.svg.append(this.gGrid, this.gRays, this.gStars, this.gLabels, this.gQuery);
    this.tip = el("div", { class: "tooltip", hidden: true });
    this.box.append(this.svg, this.tip);
    this.listeners = [];
    this.bindInput();
    this.resize = new ResizeObserver(() => { if (this.articles.length) this.fitAll(false); });
    this.resize.observe(this.box);
  }

  destroy() {
    this.token += 1;
    this.resize.disconnect();
    for (const [target, type, fn, opts] of this.listeners) target.removeEventListener(type, fn, opts);
    cancelAnimationFrame(this.viewFrame);
  }

  on(target, type, fn, opts) {
    target.addEventListener(type, fn, opts);
    this.listeners.push([target, type, fn, opts]);
  }

  // ---------- data ----------

  load(articles) {
    const xs = articles.map((a) => a.x);
    const ys = articles.map((a) => a.y);
    const b = { minX: Math.min(...xs), maxX: Math.max(...xs), minY: Math.min(...ys), maxY: Math.max(...ys) };
    const span = Math.max(b.maxX - b.minX, b.maxY - b.minY);
    this.toWorld = (x, y) => [((x - b.minX) / span) * WORLD, ((b.maxY - y) / span) * WORLD];
    this.worldW = ((b.maxX - b.minX) / span) * WORLD;
    this.worldH = ((b.maxY - b.minY) / span) * WORLD;
    const maxWords = Math.max(...articles.map((a) => a.word_count || 1));
    this.gStars.replaceChildren();
    this.byId.clear();
    this.articles = articles.map((a) => {
      const [wx, wy] = this.toWorld(a.x, a.y);
      const r = 2.2 + 5.2 * Math.sqrt((a.word_count || 0) / maxWords);
      const node = svg("circle", { class: `star g-${a.group || "concepts"}`, r });
      this.gStars.append(node);
      const item = { ...a, wx, wy, r, node, sx: 0, sy: 0 };
      this.byId.set(a.id, item);
      return item;
    });
    this.gridLines = [];
    this.gGrid.replaceChildren();
    for (let i = 0; i <= 6; i++) {
      const t = i / 6;
      this.gridLines.push({ node: svg("line", { class: "grid-line" }), x1: t * this.worldW, y1: -60, x2: t * this.worldW, y2: this.worldH + 60 });
      this.gridLines.push({ node: svg("line", { class: "grid-line" }), x1: -60, y1: t * this.worldH, x2: this.worldW + 60, y2: t * this.worldH });
    }
    this.gGrid.append(...this.gridLines.map((g) => g.node));
    this.fitAll(false);
  }

  setDiscovered(titles) {
    const set = new Set(titles);
    for (const a of this.articles) a.node.classList.toggle("is-found", set.has(a.title));
  }

  setDim(ids) {
    const keep = ids ? new Set(ids) : null;
    for (const a of this.articles) a.node.classList.toggle("is-dim", Boolean(keep && !keep.has(a.id)));
  }

  setPreviews(map) { this.previews = map; }

  // Show one topic group; the others fade (null: all).
  focusGroup(group) {
    for (const a of this.articles) a.node.classList.toggle("is-muted", Boolean(group && a.group !== group));
  }

  // Articles whose best result is past the cut-off fade, with their lines.
  setWeak(ids) {
    for (const ray of this.rays) ray.node.classList.toggle("is-weak", ids.has(ray.id));
    for (const l of this.labels) l.node.classList.toggle("is-weak", ids.has(l.id));
    for (const a of this.articles) a.node.classList.toggle("is-weak", ids.has(a.id));
  }

  // ---------- view ----------

  size() { return [this.box.clientWidth || 600, this.box.clientHeight || 400]; }

  screen(wx, wy) { return [this.view.tx + wx * this.view.k, this.view.ty + wy * this.view.k]; }

  insets() {
    const [w, h] = this.size();
    const narrow = w < 600;
    return { l: narrow ? 16 : 28, r: narrow ? 16 : 28, t: narrow ? 20 : 28, b: narrow ? 44 : 52 };
  }

  fitBox(x0, y0, x1, y1, maxK = Infinity) {
    const [w, h] = this.size();
    const p = this.insets();
    const k = Math.min((w - p.l - p.r) / Math.max(1, x1 - x0), (h - p.t - p.b) / Math.max(1, y1 - y0), maxK);
    return {
      k,
      tx: p.l + (w - p.l - p.r - (x1 - x0) * k) / 2 - x0 * k,
      ty: p.t + (h - p.t - p.b - (y1 - y0) * k) / 2 - y0 * k,
    };
  }

  fitAll(animate = true) {
    if (!this.articles.length) return Promise.resolve();
    this.home = this.fitBox(0, 0, this.worldW, this.worldH);
    return this.animateTo(this.home, animate);
  }

  fitTo(points) {
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const pad = 60;
    const target = this.fitBox(Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad, this.home.k * 3.2);
    return this.animateTo(target.k < this.home.k ? this.home : target, true);
  }

  flyTo(id) {
    const a = this.byId.get(id);
    if (!a) return Promise.resolve();
    const [w, h] = this.size();
    const p = this.insets();
    const k = Math.max(this.view.k, this.home.k * 2.5);
    const cx = p.l + (w - p.l - p.r) / 2;
    const cy = p.t + (h - p.t - p.b) / 2;
    return this.animateTo({ k, tx: cx - a.wx * k, ty: cy - a.wy * k }, true).then(() => this.highlight(id));
  }

  animateTo(target, animate) {
    cancelAnimationFrame(this.viewFrame);
    if (!animate || reducedMotion()) {
      this.view = { ...target };
      this.render();
      return Promise.resolve();
    }
    const from = { ...this.view };
    const start = performance.now();
    return new Promise((resolve) => {
      const step = (now) => {
        const t = Math.min(1, (now - start) / 300);
        const e = ease(t);
        this.view = { k: from.k + (target.k - from.k) * e, tx: from.tx + (target.tx - from.tx) * e, ty: from.ty + (target.ty - from.ty) * e };
        this.render();
        if (t < 1) this.viewFrame = requestAnimationFrame(step); else resolve();
      };
      this.viewFrame = requestAnimationFrame(step);
    });
  }

  zoomAt(factor, sx, sy) {
    if (!this.home) return;
    const k = Math.max(this.home.k * 0.6, Math.min(this.home.k * 14, this.view.k * factor));
    const f = k / this.view.k;
    this.view = { k, tx: sx - (sx - this.view.tx) * f, ty: sy - (sy - this.view.ty) * f };
    this.render();
    this.onExplore();
  }

  panBy(dx, dy) {
    this.view.tx += dx;
    this.view.ty += dy;
    this.render();
    this.onExplore();
  }

  // ---------- drawing ----------

  render() {
    for (const g of this.gridLines || []) {
      const [x1, y1] = this.screen(g.x1, g.y1);
      const [x2, y2] = this.screen(g.x2, g.y2);
      g.node.setAttribute("x1", x1); g.node.setAttribute("y1", y1);
      g.node.setAttribute("x2", x2); g.node.setAttribute("y2", y2);
    }
    for (const a of this.articles) {
      [a.sx, a.sy] = this.screen(a.wx, a.wy);
      a.node.setAttribute("cx", a.sx.toFixed(1));
      a.node.setAttribute("cy", a.sy.toFixed(1));
    }
    if (this.query) {
      const [qx, qy] = this.screen(this.query.wx, this.query.wy);
      this.query.mark.setAttribute("d", `M${qx},${qy - 7} L${qx + 7},${qy} L${qx},${qy + 7} L${qx - 7},${qy} Z`);
      this.query.ring.setAttribute("cx", qx);
      this.query.ring.setAttribute("cy", qy);
      this.query.text.setAttribute("x", qx + 12);
      this.query.text.setAttribute("y", qy - 10);
      for (const ray of this.rays) {
        const a = ray.star;
        ray.node.setAttribute("x1", qx); ray.node.setAttribute("y1", qy);
        ray.node.setAttribute("x2", qx + (a.sx - qx) * ray.p); ray.node.setAttribute("y2", qy + (a.sy - qy) * ray.p);
      }
      this.placeLabels(qx, qy);
    }
    if (this.hot) this.showTip(this.hot);
  }

  placeLabels(qx, qy) {
    const [width, h] = this.size();
    const w = width;
    // Keep clear of the question label and the zoom buttons (bottom right).
    const placed = [{ x0: qx - 8, y0: qy - 24, x1: qx + 12 + this.query.textWidth, y1: qy + 8 },
      { x0: width - 130, y0: h - 50, x1: width, y1: h }];
    for (const ray of this.rays) {
      const a = ray.star;
      placed.push({ x0: a.sx - a.r - 1, y0: a.sy - a.r - 1, x1: a.sx + a.r + 1, y1: a.sy + a.r + 1 });
    }
    for (const label of this.labels) {
      const a = label.star;
      const lw = label.width;
      let spot = null;
      for (const [x, y, anchor] of [[a.sx + a.r + 6, a.sy + 4, "start"], [a.sx - a.r - 6, a.sy + 4, "end"],
        [a.sx, a.sy - a.r - 7, "middle"], [a.sx, a.sy + a.r + 15, "middle"]]) {
        const x0 = anchor === "start" ? x : anchor === "end" ? x - lw : x - lw / 2;
        const box = { x0, y0: y - 12, x1: x0 + lw, y1: y + 3 };
        const inside = box.x0 > 2 && box.x1 < w - 2 && box.y0 > 2 && box.y1 < h - 2;
        if (inside && !placed.some((b) => !(box.x1 < b.x0 || box.x0 > b.x1 || box.y1 < b.y0 || box.y0 > b.y1))) {
          spot = { x, y, anchor, box };
          break;
        }
      }
      if (spot) {
        placed.push(spot.box);
        label.node.setAttribute("x", spot.x);
        label.node.setAttribute("y", spot.y);
        label.node.setAttribute("text-anchor", spot.anchor);
        label.node.style.display = "";
      } else {
        label.node.style.display = "none";
      }
    }
  }

  clearSearch() {
    this.token += 1;
    this.gRays.replaceChildren();
    this.gLabels.replaceChildren();
    this.gQuery.replaceChildren();
    for (const a of this.articles) a.node.classList.remove("is-result", "is-hot", "is-weak");
    this.query = null;
    this.rays = [];
    this.labels = [];
    this.cursor = -1;
    this.box.removeAttribute("data-animating");
  }

  // point: {x, y} in PCA space, or null (keyword mode: placed among its
  // results). rays: [{id, kind, text}], nearest first. Resolves false if
  // a newer search or a screen change cancelled the animation.
  async showSearch({ point, rays, note }) {
    this.clearSearch();
    const token = this.token;
    const stars = rays.map((r) => this.byId.get(r.id)).filter(Boolean);
    let wx; let wy;
    if (point) [wx, wy] = this.toWorld(point.x, point.y);
    else if (stars.length) {
      wx = stars.reduce((s, a) => s + a.wx, 0) / stars.length;
      wy = stars.reduce((s, a) => s + a.wy, 0) / stars.length;
    } else return true;
    const mark = svg("path", { class: "q-mark" });
    const ring = svg("circle", { class: "ring", r: 16 });
    const text = svg("text", {}, svg("tspan", { text: "Your question" }));
    if (note) text.append(svg("tspan", { class: "note", text: `  ${note}` }));
    this.gQuery.append(ring, mark, text);
    this.query = { wx, wy, mark, ring, text, textWidth: 0 };
    const seen = new Set();
    for (const r of rays) {
      const star = this.byId.get(r.id);
      if (!star) continue;
      star.node.classList.add("is-result");
      const node = svg("line", { class: `ray is-${r.kind}` });
      this.gRays.append(node);
      this.rays.push({ node, star, p: 0, id: r.id });
      if (!seen.has(r.id) && this.labels.length < 7) {
        seen.add(r.id);
        const t = svg("text", { class: "ray-label is-waiting" },
          svg("tspan", { class: "t", text: star.title }), svg("tspan", { class: "d", text: `  ${r.text}` }));
        this.gLabels.append(t);
        this.labels.push({ node: t, star, id: r.id });
      }
    }
    // Measure while displayed (a hidden label measures 0), then place.
    this.query.textWidth = text.getComputedTextLength();
    for (const l of this.labels) l.width = l.node.getComputedTextLength() || l.star.title.length * 7 + 50;
    this.render();
    this.box.setAttribute("data-animating", "true");
    await this.fitTo([[wx, wy], ...stars.map((a) => [a.wx, a.wy])]);
    if (token !== this.token) return false;
    const done = await this.drawRays(token);
    if (token === this.token) this.box.removeAttribute("data-animating");
    return done;
  }

  drawRays(token) {
    const order = [...new Set(this.rays.map((r) => r.id))];
    const finish = () => {
      for (const ray of this.rays) ray.p = 1;
      for (const l of this.labels) l.node.classList.remove("is-waiting");
      this.render();
    };
    if (reducedMotion()) { finish(); return Promise.resolve(true); }
    const start = performance.now();
    return new Promise((resolve) => {
      const step = (now) => {
        if (token !== this.token) { resolve(false); return; }
        let done = true;
        for (const ray of this.rays) {
          const t = Math.max(0, Math.min(1, (now - start - order.indexOf(ray.id) * 70) / 260));
          ray.p = ease(t);
          if (t < 1) done = false;
          else this.labels.find((l) => l.id === ray.id)?.node.classList.remove("is-waiting");
        }
        this.render();
        if (done) resolve(true); else requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }

  pulse(ids) {
    if (reducedMotion()) return;
    ids.forEach((id, i) => {
      const a = this.byId.get(id);
      if (!a) return;
      setTimeout(() => {
        const halo = svg("circle", { class: `halo is-pulsing g-${a.group || "concepts"}`, cx: a.sx, cy: a.sy, r: a.r + 2 });
        this.gLabels.append(halo);
        halo.addEventListener("animationend", () => halo.remove());
      }, i * 70);
    });
  }

  highlight(id) {
    for (const a of this.articles) a.node.classList.toggle("is-hot", a.id === id);
    for (const ray of this.rays) ray.node.classList.toggle("is-hot", ray.id === id);
    const a = this.byId.get(id);
    if (a) this.showTip(a); else this.hideTip();
  }

  // ---------- tooltip ----------

  showTip(a) {
    this.hot = a;
    const preview = this.previews.get(a.id);
    this.tip.replaceChildren(el("strong", {}, a.title),
      el("span", {}, `${(a.word_count || 0).toLocaleString("en-US")} words${a.node.classList.contains("is-found") ? ", discovered" : ""}`),
      preview ? el("em", {}, preview) : null);
    const [w] = this.size();
    this.tip.style.left = `${Math.max(130, Math.min(w - 130, a.sx))}px`;
    this.tip.style.top = `${a.sy - a.r}px`;
    this.tip.hidden = false;
  }

  hideTip() {
    this.hot = null;
    this.tip.hidden = true;
  }

  nearest(sx, sy, within = 14) {
    let best = null;
    let bestD = within * within;
    for (const a of this.articles) {
      const d = (a.sx - sx) ** 2 + (a.sy - sy) ** 2;
      if (d < bestD) { best = a; bestD = d; }
    }
    return best;
  }

  // ---------- input ----------

  bindInput() {
    const box = this.box;
    const local = (e) => {
      const r = box.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    };
    let moved = 0;
    this.on(box, "pointerdown", (e) => {
      if (e.target.closest("button, a, input, select")) return;
      box.setPointerCapture(e.pointerId);
      this.pointers.set(e.pointerId, local(e));
      moved = 0;
      if (this.pointers.size === 1) box.classList.add("is-dragging");
    });
    this.on(box, "pointermove", (e) => {
      const p = local(e);
      if (!this.pointers.has(e.pointerId)) {
        const a = this.nearest(p[0], p[1]);
        if (a) this.showTip(a); else this.hideTip();
        return;
      }
      const prev = this.pointers.get(e.pointerId);
      if (this.pointers.size === 2) {
        const other = [...this.pointers.entries()].find(([id]) => id !== e.pointerId)[1];
        const before = Math.hypot(prev[0] - other[0], prev[1] - other[1]);
        const after = Math.hypot(p[0] - other[0], p[1] - other[1]);
        if (before > 0) this.zoomAt(after / before, (p[0] + other[0]) / 2, (p[1] + other[1]) / 2);
      } else {
        moved += Math.abs(p[0] - prev[0]) + Math.abs(p[1] - prev[1]);
        this.panBy(p[0] - prev[0], p[1] - prev[1]);
      }
      this.pointers.set(e.pointerId, p);
    });
    const end = (e) => {
      if (this.pointers.has(e.pointerId) && moved < 4 && e.type === "pointerup") {
        const [x, y] = local(e);
        const a = this.nearest(x, y);
        if (a) this.onPick(a.id);
      }
      this.pointers.delete(e.pointerId);
      if (!this.pointers.size) box.classList.remove("is-dragging");
    };
    this.on(box, "pointerup", end);
    this.on(box, "pointercancel", end);
    this.on(box, "pointerleave", () => { if (!this.pointers.size) this.hideTip(); });
    // Ctrl/Cmd + wheel and trackpad pinch zoom; a plain wheel does nothing,
    // so the panels keep their own scrolling.
    this.on(box, "wheel", (e) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const [x, y] = local(e);
      this.zoomAt(Math.exp(-e.deltaY * 0.0025), x, y);
    }, { passive: false });
    this.on(box, "dblclick", (e) => {
      const [x, y] = local(e);
      this.zoomAt(1.8, x, y);
    });
    this.on(box, "keydown", (e) => {
      const [w, h] = this.size();
      const keys = {
        ArrowLeft: () => this.panBy(60, 0), ArrowRight: () => this.panBy(-60, 0),
        ArrowUp: () => this.panBy(0, 60), ArrowDown: () => this.panBy(0, -60),
        "+": () => this.zoomAt(1.4, w / 2, h / 2), "=": () => this.zoomAt(1.4, w / 2, h / 2),
        "-": () => this.zoomAt(1 / 1.4, w / 2, h / 2), 0: () => this.fitAll(true),
        n: () => this.step(1), p: () => this.step(-1), Escape: () => this.highlight(null),
      };
      const action = keys[e.key];
      if (action) { e.preventDefault(); action(); }
    });
    this.on(box, "blur", () => this.highlight(null));
  }

  step(direction) {
    const ids = this.labels.length ? this.labels.map((l) => l.id) : this.articles.map((a) => a.id);
    this.cursor = (this.cursor + direction + ids.length) % ids.length;
    this.highlight(ids[this.cursor]);
  }
}
