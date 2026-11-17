// Explore: the star map. Ask a question; it lands on the map and lines draw
// to the nearest articles. Results are a drawer of cards; the controls
// change the search live.
import { api, el, fmt } from "../../common.js";
import { StarMap } from "../map.js";
import { debounce, group, segmented, selectBox, slider, textField, toggle } from "../ui.js";

const FAR = 0.55;
const NEAR = 0.15;
const closeness = (d) => Math.max(0, Math.min(1, (FAR - d) / (FAR - NEAR)));
const EXAMPLES = ["eur-ocean-unnamed", "enc-jets-reworded", "una-france"];
const FILTERS = ["category", "min_words", "edited_after", "linked_from"];

export default {
  title: "Explore",
  mount(ctx) {
    const p = ctx.params;
    const s = {
      q: p.q || ctx.shared.question || "",
      total: 291,
      cutoff: p.cutoff ?? null,
      documented: null,
      data: null,
      searchController: null,
      filterController: null,
      searchToken: 0,
      started: false,
      months: [],
    };

    // ---------- stage ----------
    const mapBox = el("div", { class: "map", tabindex: "0", role: "application", "aria-roledescription": "star map",
      "aria-label": "Star map. Arrow keys pan, plus and minus zoom, 0 fits, N and P step through the results." });
    const counter = el("p", { class: "counter", "aria-live": "polite" });
    const input = el("input", { type: "search", name: "q", "data-question": "", value: s.q, maxlength: "300",
      placeholder: "Ask anything about space…", "aria-label": "Question", autocomplete: "off" });
    const button = el("button", { type: "submit" }, "Search");
    const note = el("p", { class: "note", role: "status", "aria-live": "polite" });
    const form = el("form", { role: "search" }, input, button);
    const ask = el("div", { class: "ask" }, form, note);
    const list = el("ol", { class: "cards" });
    const resultsStatus = el("p", { class: "status", "data-state": "idle", "aria-live": "polite" });
    const drawerBody = el("div", { class: "drawer-body" }, list);
    const drawer = el("aside", { class: "drawer", "aria-label": "Results" },
      el("div", { class: "drawer-head" }, el("h2", {}, "Results"), resultsStatus), drawerBody);
    const caption = el("p", { class: "caption" });
    const legend = el("div", { class: "legend", role: "group", "aria-label": "Topics" });
    const tools = el("div", { class: "tools" },
      el("button", { type: "button", "aria-label": "Zoom in", onclick: () => zoom(1.4) }, "+"),
      el("button", { type: "button", "aria-label": "Zoom out", onclick: () => zoom(1 / 1.4) }, "−"),
      el("button", { type: "button", "aria-label": "Fit the whole map", onclick: () => map && map.fitAll(true) }, "Fit"));
    ctx.stage.append(mapBox, counter, ask, drawer, legend, caption, tools);

    let map = null;
    try {
      map = new StarMap(mapBox, {
        onPick: (id) => openCard(id, false),
      });
    } catch (error) {
      mapFailed(error);
    }
    function buildLegend(m) {
      let focus = null;
      const counts = {};
      for (const a of m.articles) counts[a.group] = (counts[a.group] || 0) + 1;
      legend.replaceChildren(...(m.groups || []).filter((g) => counts[g.id]).map((g) => {
        const b = el("button", { type: "button", class: `g-${g.id}`, "aria-pressed": "false" }, g.name, el("span", {}, String(counts[g.id])));
        b.addEventListener("click", () => {
          focus = focus === g.id ? null : g.id;
          for (const x of legend.children) x.setAttribute("aria-pressed", String(x === b && focus !== null));
          map && map.focusGroup(focus);
        });
        return b;
      }));
    }

    function zoom(f) { if (map) { const [w, h] = map.size(); map.zoomAt(f, w / 2, h / 2); } }
    function mapFailed(error) {
      // F08: the map is decoration for the results; its failure must not
      // stop the text results.
      map = null;
      mapBox.replaceChildren(el("p", { class: "map-error" }, `The star map did not load (${error.message}). The results still work.`));
    }

    // ---------- panel ----------
    const mode = segmented({ name: "mode", legend: "Method", value: p.mode,
      options: [["vector", "Vector"], ["keyword", "Keyword"], ["hybrid", "Hybrid"]], onChange: () => changed() });
    const k = slider({ name: "k", label: "Results", min: 1, max: 20, value: p.k, onInput: () => changedSoon() });
    const cutoff = slider({ name: "cutoff", label: "Cut-off distance", min: 0.15, max: 0.6, step: 0.005,
      value: s.cutoff ?? 0.37, format: (v) => v.toFixed(3),
      help: "Approximate.",
      onInput: (v) => { s.cutoff = v; applyCutoff(); },
      onCommit: (v) => { ctx.setParams({ cutoff: Number(v.toFixed(3)) }); ctx.record({ type: "badge", id: "cutoff" }); } });
    const grouped = toggle({ name: "group", label: "One result per article", checked: p.group, onChange: () => changed() });
    const category = selectBox({ name: "category", label: "Category", options: [["", "Any category"]], value: p.category || "",
      onChange: () => filtersChanged() });
    const minWords = slider({ name: "min_words", label: "Min. words", min: 0, max: 18000, step: 500, value: p.min_words || 0,
      format: (v) => (v ? fmt.int(v) : "any"), onInput: () => filtersChanged() });
    const edited = slider({ name: "edited_after", label: "Edited after", min: 0, max: 1, step: 1, value: 0,
      format: () => "any", onInput: (i) => { edited.setLabel(i ? s.months[i] : "any"); filtersChanged(); } });
    const linked = textField({ name: "linked_from", label: "Linked from article", value: p.linked_from, list: "explore-titles",
      placeholder: "e.g. Solar wind", onChange: () => filtersChanged() });
    const titles = el("datalist", { id: "explore-titles" });
    const filterStatus = el("p", { class: "status", "data-state": "idle", "aria-live": "polite" });
    const clear = el("button", { type: "button", class: "text-link", onclick: () => clearFilters() }, "Clear filters");

    ctx.panel.append(
      el("h1", {}, "Explore"),
      group("Search", mode.el, k.el, grouped.el),
      group("Weak matches", cutoff.el),
      group("Filters", category.el, minWords.el, edited.el, linked.el, titles, filterStatus, clear));

    // ---------- data ----------
    ctx.data.catalogue().then((cat) => {
      if (ctx.signal.aborted) return;
      const groups = [["10 or more articles", (n) => n >= 10], ["2 to 9 articles", (n) => n >= 2 && n < 10], ["One article", (n) => n < 2]];
      for (const [label, test] of groups) {
        const g = el("optgroup", { label });
        for (const c of cat.categories.filter((x) => test(x.articles))) g.append(el("option", { value: c.name }, `${c.name} (${c.articles})`));
        category.select.append(g);
      }
      category.set(p.category || "");
      titles.append(...cat.titles.map((t) => el("option", { value: t })));
      s.total = cat.stats.articles;
      minWords.input.max = String(Math.ceil(cat.stats.max_words / 500) * 500);
      // Edited-after slider: one stop per month from the oldest edit.
      const first = new Date(cat.stats.first_edit);
      const last = new Date(cat.stats.last_edit);
      s.months = [null];
      for (let d = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), 1)); d <= last; d.setUTCMonth(d.getUTCMonth() + 1)) {
        s.months.push(d.toISOString().slice(0, 10));
      }
      edited.input.max = String(s.months.length - 1);
      const at = p.edited_after ? Math.max(0, s.months.findIndex((m) => m >= p.edited_after)) : 0;
      edited.set(at);
      edited.setLabel(at ? s.months[at] : "any");
      updateCounter(false);
      ctx.foot.replaceChildren(el("span", {}, "Edited up to ", el("strong", {}, cat.stats.last_edit.slice(0, 10))),
        el("span", { id: "data-version" }));
      if (FILTERS.some((f) => p[f])) previewFilters();
    }).catch(() => { filterStatus.dataset.state = "error"; filterStatus.textContent = "Categories did not load."; });

    ctx.data.findings().then((f) => {
      if (ctx.signal.aborted) return;
      s.documented = f.unanswerable?.cutoff ?? null;
      if (s.cutoff === null && s.documented) { s.cutoff = s.documented; cutoff.set(s.documented); }
      if (s.documented) markCutoff();
      applyCutoff();
    }).catch(() => {});

    ctx.data.map().then((m) => {
      if (ctx.signal.aborted || !map) return;
      map.load(m.articles);
      map.setDiscovered(ctx.progress().discovered);
      const shown = Math.round((m.explained_variance || []).reduce((a, b) => a + b, 0) * 100);
      // F21: say what the 2D picture can and cannot show.
      caption.textContent = `2D view of 384-D vectors (${shown}% of the variation). Ranking uses all dimensions.`
        + (m.stale ? " Map is from older data." : "");
      buildLegend(m);
      if (s.data) { showResults(s.data); drawMap(s.data); }
    }).catch((error) => mapFailed(error));

    // ---------- search ----------
    function filterValues() {
      const out = {};
      if (category.get()) out.category = category.get();
      if (minWords.get()) out.min_words = minWords.get();
      const m = s.months[edited.get()];
      if (m) out.edited_after = m;
      if (linked.get()) out.linked_from = linked.get();
      return out;
    }

    function currentParams() {
      return { q: s.q, mode: mode.get(), k: k.get(), group: grouped.get(), ...filterValues(),
        cutoff: s.cutoff !== null && s.documented !== null && Math.abs(s.cutoff - s.documented) > 1e-9 ? Number(s.cutoff.toFixed(3)) : undefined };
    }

    function setPending(on) {
      button.disabled = on;
      drawer.classList.toggle("is-pending", on);
      if (!on) drawer.classList.remove("is-stale");
      if (on) { resultsStatus.dataset.state = "pending"; resultsStatus.textContent = "Searching…"; }
    }

    async function search() {
      const q = input.value.trim();
      if (!q) {
        note.replaceChildren(el("span", {}, "Type a question first."));
        input.setAttribute("aria-invalid", "true");
        ctx.announce("Type a question first.");
        input.focus();
        return;
      }
      input.removeAttribute("aria-invalid");
      s.q = q;
      s.started = true;
      ctx.shared.question = q;
      // F09: one request at a time; a newer search or leaving the screen
      // aborts the older one, and its answer is ignored.
      s.searchController?.abort();
      const controller = new AbortController();
      ctx.signal.addEventListener("abort", () => controller.abort(), { once: true });
      s.searchController = controller;
      const token = ++s.searchToken;
      const params = currentParams();
      ctx.setParams(params);
      setPending(true);
      note.replaceChildren();
      try {
        const query = new URLSearchParams({ q, mode: params.mode, limit: String(params.k) });
        if (params.group) query.set("group_by_article", "true");
        for (const f of FILTERS) if (params[f]) query.set(f, params[f]);
        const data = await api(`/api/search?${query}`, { signal: controller.signal });
        if (token !== s.searchToken) return;
        s.data = data;
        ctx.shared.lastSearch = data;
        // F05: the controls come back as soon as the data is here; the
        // map animation below runs on its own and can be cancelled.
        setPending(false);
        showResults(data);
        const news = ctx.record({ type: "search", screen: "explore", data, total: s.total });
        updateCounter(news.titles.length > 0);
        drawMap(data, news.titles);
      } catch (error) {
        if (error.name === "AbortError" || token !== s.searchToken) return;
        setPending(false);
        resultsStatus.dataset.state = "error";
        resultsStatus.textContent = error.message;
        list.replaceChildren(el("li", { class: "empty" }, el("strong", {}, "The search failed."), error.message));
      }
    }

    function drawMap(data, fresh = []) {
      if (!map || !map.articles.length) return;
      try {
        const run = data.runs[data.mode];
        const rays = [];
        const seen = new Set();
        const previews = new Map();
        for (const r of run.results) {
          if (seen.has(r.article_id)) continue;
          seen.add(r.article_id);
          previews.set(r.article_id, `${r.content.slice(0, 140)}…`);
          rays.push({ id: r.article_id, kind: data.mode, text: valueText(r, data.mode) });
        }
        map.setPreviews(previews);
        map.setDim(data.filter_matches);
        map.showSearch({ point: data.map_point, rays, note: data.map_point ? "" : "(keyword search has no vector: placed among its results)" })
          .then((done) => {
            if (!done || ctx.signal.aborted) return;
            map.setDiscovered(ctx.progress().discovered);
            const ids = map.articles.filter((a) => fresh.includes(a.title)).map((a) => a.id);
            map.pulse(ids);
            applyCutoff();
          });
        applyCutoff();
      } catch (error) {
        mapFailed(error);
      }
    }

    function valueText(r, m) {
      if (m === "vector") return r.distance.toFixed(3);
      if (m === "keyword") return `score ${r.score.toFixed(1)}`;
      return `RRF ${r.rrf_score.toFixed(4)}`;
    }

    function showResults(data) {
      const run = data.runs[data.mode];
      const excluded = Array.isArray(data.filter_matches) && data.filter_matches.length === 0;
      resultsStatus.dataset.state = "ok";
      resultsStatus.replaceChildren(el("span", { class: "num" }, String(run.rows_returned)),
        ` ${fmt.ms(data.timings.search_ms)}`);
      const footVersion = document.getElementById("data-version");
      if (footVersion) footVersion.textContent = `  data ${data.data_version || "unknown"}`;
      if (data.language_hint?.likely_non_english) {
        note.replaceChildren(el("span", {}, "Not English? Matches may be weak."));
      }
      if (!run.results.length) {
        // F15/F16: say why there is nothing.
        list.replaceChildren(el("li", { class: "empty" }, ...(excluded
          ? [el("strong", {}, "Filters exclude every article."), el("button", { type: "button", class: "text-link", onclick: () => clearFilters() }, "Clear filters")]
          : data.mode === "keyword"
            ? [el("strong", {}, "No passage has these words."), "Try vector search."]
            : [el("strong", {}, "Nothing found.")])));
        return;
      }
      const cards = run.results.map((r, i) => card(r, data, i));
      list.replaceChildren(...cards);
      applyCutoff();
    }

    function card(r, data, i) {
      const passage = el("p", { class: "card-passage", hidden: true }, r.content);
      const meter = data.mode === "vector"
        ? el("div", { class: "meter", "aria-hidden": "true" }, el("i", { style: `width:${(closeness(r.distance) * 100).toFixed(1)}%` }))
        : null;
      const open = el("button", { type: "button", class: "card-main", "aria-expanded": "false", "aria-controls": `passage-${r.chunk_id}` },
        el("span", { class: "card-rank" }, String(r.rank).padStart(2, "0")),
        el("span", { class: "card-title" }, r.title),
        el("span", { class: "card-value" }, valueText(r, data.mode)));
      passage.id = `passage-${r.chunk_id}`;
      const group = map?.byId.get(r.article_id)?.group || "concepts";
      const node = el("li", { class: `card g-${group} m-${data.mode}`, "data-article": r.article_id, "data-distance": r.distance ?? "" },
        open, meter,
        el("p", { class: "card-meta" },
          r.last_edited ? r.last_edited.slice(0, 10) : "",
          r.more_passages ? `  +${r.more_passages}` : "",
          el("span", { class: "weak-label" }, "weak")),
        passage,
        el("a", { class: "card-link", href: r.url, target: "_blank", rel: "noopener" }, "Wikipedia"));
      node.style.setProperty("--i", i);
      open.addEventListener("click", () => openCard(r.article_id, true, node));
      node.addEventListener("mouseenter", () => map && map.highlight(r.article_id));
      node.addEventListener("mouseleave", () => map && map.highlight(null));
      return node;
    }

    function openCard(articleId, fly, node) {
      const target = node || list.querySelector(`[data-article="${articleId}"]`);
      if (target) {
        const button = target.querySelector(".card-main");
        const passage = target.querySelector(".card-passage");
        const open = passage.hidden;
        passage.hidden = !open;
        button.setAttribute("aria-expanded", String(open));
        target.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      if (map && fly) map.flyTo(articleId); else if (map) map.highlight(articleId);
    }

    function applyCutoff() {
      if (!s.data) return;
      const vector = s.data.mode === "vector";
      cutoff.disable(!vector);
      const weak = new Set();
      let strong = 0;
      for (const node of list.querySelectorAll(".card")) {
        const d = Number(node.dataset.distance);
        const isWeak = vector && s.cutoff !== null && node.dataset.distance !== "" && d > s.cutoff;
        node.classList.toggle("is-weak", isWeak);
        if (isWeak) weak.add(Number(node.dataset.article)); else strong += 1;
      }
      // An article is weak only if all its passages are.
      for (const node of list.querySelectorAll(".card:not(.is-weak)")) weak.delete(Number(node.dataset.article));
      if (map) map.setWeak(weak);
      list.querySelector(".all-weak")?.remove();
      if (vector && !strong && list.querySelector(".card")) {
        list.prepend(el("li", { class: "empty all-weak" }, el("strong", {}, "Nothing close."),
          `All past the cut-off (${s.cutoff.toFixed(3)}).`));
      }
    }

    function markCutoff() {
      const pct = ((s.documented - 0.15) / (0.6 - 0.15)) * 100;
      cutoff.el.style.setProperty("--mark", `${pct}%`);
      cutoff.el.classList.add("has-mark");
    }

    function updateCounter(bump) {
      counter.replaceChildren(el("b", {}, String(ctx.progress().discovered.length)), el("span", {}, `/ ${s.total} discovered`));
      if (bump) { counter.classList.remove("is-bumped"); void counter.offsetWidth; counter.classList.add("is-bumped"); }
    }

    // ---------- filters: live preview (F11) ----------
    const previewSoon = debounce(previewFilters, 150);
    const searchSoon = debounce(() => { if (s.q && input.value.trim()) search(); }, 350);
    function changedSoon() { if (s.data) { drawer.classList.add("is-stale"); resultsStatus.dataset.state = "stale"; resultsStatus.textContent = "Updating…"; } searchSoon(); }
    function changed() { changedSoon(); }

    function filtersChanged() {
      filterStatus.dataset.state = "pending";
      filterStatus.textContent = "Checking…";
      previewSoon();
      changedSoon();
    }

    async function previewFilters() {
      const filters = filterValues();
      s.filterController?.abort();
      if (!Object.keys(filters).length) {
        filterStatus.dataset.state = "idle";
        filterStatus.textContent = "";
        if (map) map.setDim(null);
        return;
      }
      const controller = new AbortController();
      ctx.signal.addEventListener("abort", () => controller.abort(), { once: true });
      s.filterController = controller;
      try {
        const d = await api(`/api/filter?${new URLSearchParams(filters)}`, { signal: controller.signal });
        if (controller !== s.filterController) return;
        filterStatus.dataset.state = "ok";
        filterStatus.replaceChildren(el("span", { class: "num" }, `${d.count} / ${s.total}`), " articles");
        if (map) map.setDim(d.articles);
      } catch (error) {
        if (error.name === "AbortError") return;
        filterStatus.dataset.state = "error";
        filterStatus.textContent = error.message;
      }
    }

    function clearFilters() {
      category.set("");
      minWords.set(0);
      edited.set(0);
      edited.setLabel("any");
      linked.set("");
      filtersChanged();
    }

    // ---------- start ----------
    form.addEventListener("submit", (e) => { e.preventDefault(); searchSoon.cancel(); search(); });
    input.addEventListener("input", () => { input.removeAttribute("aria-invalid"); if (!input.value) note.replaceChildren(); });
    showIntro();
    // F10: a question in the address runs once, right away, and never again
    // after the user has started a search of their own.
    if (s.q && !s.started) search();

    function showIntro() {
      resultsStatus.dataset.state = "idle";
      resultsStatus.textContent = "No search yet.";
      const items = el("ul", { class: "examples" });
      list.replaceChildren(el("li", { class: "intro" }, el("strong", {}, "Ask a question."), items));
      ctx.data.questions().then((d) => {
        if (ctx.signal.aborted || s.started) return;
        for (const id of EXAMPLES) {
          const q = d.questions.find((x) => x.id === id);
          if (q) items.append(el("li", {}, el("button", { type: "button", class: "example", onclick: () => { input.value = q.question; search(); } }, q.question)));
        }
      }).catch(() => {});
    }

    return {
      unmount() {
        searchSoon.cancel();
        previewSoon.cancel();
        s.searchToken += 1;
        map?.destroy();
      },
      reset() {
        s.searchController?.abort();
        s.searchToken += 1;
        s.data = null;
        s.started = false;
        input.value = "";
        clearFilters();
        filterStatus.dataset.state = "idle";
        filterStatus.textContent = "";
        mode.set("vector"); k.set(10); grouped.set(false);
        if (s.documented) { s.cutoff = s.documented; cutoff.set(s.documented); }
        ctx.setParams({ q: undefined, mode: "vector", k: 10, group: false, cutoff: undefined, category: undefined, min_words: undefined, edited_after: undefined, linked_from: undefined });
        ctx.shared.question = "";
        map?.clearSearch(); map?.setDim(null); map?.fitAll(true);
        setPending(false);
        drawer.classList.remove("is-stale");
        note.replaceChildren();
        showIntro();
      },
    };
  },
};
