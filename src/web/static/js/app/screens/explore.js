// Explore: ask a question, see it land on the star map next to the nearest
// articles, read the answers, then refine or go further. Two zones: the
// question, the method and the map on the left; the results on the right.
import { api, el, fmt } from "../../common.js";
import { StarMap } from "../map.js";
import { debounce, examplesList, fold, goFurther, markWords, segmented, selectBox, shortText, slider, snippet, textField, toggle, withQ } from "../ui.js";

const FAR = 0.55;
const NEAR = 0.15;
const closeness = (d) => Math.max(0, Math.min(1, (FAR - d) / (FAR - NEAR)));
const FILTERS = ["category", "min_words", "edited_after", "linked_from"];
const KEY = {
  vector: "Distance: lower = closer match",
  keyword: "Score: higher = more of your words",
  hybrid: "RRF score: higher = ranked high by both",
};

export default {
  title: "Explore",
  panel: false,
  mount(ctx) {
    const p = ctx.params;
    const s = {
      q: p.q || ctx.shared.question || "",
      total: 291,
      cutoff: p.cutoff ?? null,
      documented: null,
      data: null,
      groups: {},
      searchController: null,
      filterController: null,
      searchToken: 0,
      started: false,
      months: [],
    };

    // ---------- left: question, method, map ----------
    const input = el("input", { type: "search", name: "q", "data-question": "", value: s.q, maxlength: "300",
      placeholder: "Ask about planets, moons, missions…", "aria-label": "Question", autocomplete: "off" });
    const button = el("button", { type: "submit" }, "Search");
    const note = el("p", { class: "note", role: "status", "aria-live": "polite" });
    const form = el("form", { role: "search" }, input, button);
    const mode = segmented({ name: "mode", legend: "Method", value: p.mode,
      options: [["vector", "Vector", "meaning"], ["keyword", "Keyword", "exact words"], ["hybrid", "Hybrid", "both"]],
      onChange: () => changed() });
    mode.el.classList.add("method");
    const examples = el("div", { class: "examples-box" });
    const ask = el("div", { class: "ask" }, form, mode.el, note, examples);

    const mapBox = el("div", { class: "map", tabindex: "0", role: "application", "aria-roledescription": "star map",
      "aria-label": "Star map. Arrow keys pan, plus and minus zoom, 0 fits, N and P step through the results." });
    const tools = el("div", { class: "tools" },
      el("button", { type: "button", "aria-label": "Zoom in", onclick: () => zoom(1.4) }, "+"),
      el("button", { type: "button", "aria-label": "Zoom out", onclick: () => zoom(1 / 1.4) }, "−"),
      el("button", { type: "button", "aria-label": "Fit the whole map", onclick: () => map && map.showAll() }, "Fit"));
    const legend = el("div", { class: "legend", role: "group", "aria-label": "Show one topic on the map" });
    const progress = el("p", { class: "progress", "aria-live": "polite" });
    const caption = el("p", { class: "caption" });
    const mapZone = el("div", { class: "map-zone" }, mapBox, tools);
    const mapFoot = el("div", { class: "map-foot" }, legend, el("div", { class: "map-foot-row" }, caption, progress));

    // ---------- right: results ----------
    const resultsStatus = el("p", { class: "status", "data-state": "idle", "aria-live": "polite" });
    const keyLine = el("p", { class: "key-line" });
    const list = el("ol", { class: "cards" });
    const further = el("div", { class: "further-box" });

    const k = slider({ name: "k", label: "Results", min: 1, max: 20, value: p.k, onInput: () => changedSoon() });
    const grouped = toggle({ name: "group", label: "One result per article", checked: p.group, onChange: () => { refineCount(); changed(); } });
    const cutoff = slider({ name: "cutoff", label: "Weak-match cut-off (distance)", min: 0.15, max: 0.6, step: 0.005,
      value: s.cutoff ?? 0.37, format: (v) => v.toFixed(3),
      help: "Approximate. Results past it fade.",
      onInput: (v) => { s.cutoff = v; applyCutoff(); },
      onCommit: (v) => { ctx.setParams({ cutoff: Number(v.toFixed(3)) }); ctx.record({ type: "badge", id: "cutoff" }); } });
    const category = selectBox({ name: "category", label: "Category", options: [["", "Any category"]], value: p.category || "",
      onChange: () => filtersChanged() });
    const minWords = slider({ name: "min_words", label: "Article length, min. words", min: 0, max: 18000, step: 500, value: p.min_words || 0,
      format: (v) => (v ? fmt.int(v) : "any"), onInput: () => filtersChanged() });
    const edited = slider({ name: "edited_after", label: "Edited after", min: 0, max: 1, step: 1, value: 0,
      format: () => "any", onInput: (i) => { edited.setLabel(i ? s.months[i] : "any"); filtersChanged(); } });
    const linked = textField({ name: "linked_from", label: "Linked from article", value: p.linked_from, list: "explore-titles",
      placeholder: "e.g. Solar wind", onChange: () => filtersChanged() });
    const titles = el("datalist", { id: "explore-titles" });
    const filterStatus = el("p", { class: "status", "data-state": "idle", "aria-live": "polite" });
    const clear = el("button", { type: "button", class: "text-link", onclick: () => clearFilters() }, "Clear filters");
    const refine = fold({ title: "Refine", children: [
      el("div", { class: "fold-grid" },
        el("div", {}, category.el, minWords.el, edited.el, linked.el, titles, filterStatus, clear),
        el("div", {}, k.el, grouped.el, cutoff.el)),
    ] });

    const resultsBody = el("div", { class: "results-body" }, refine.el, keyLine, list);
    const results = el("section", { class: "results", "aria-labelledby": "results-title" },
      el("header", { class: "results-head" }, el("h2", { id: "results-title" }, "Results"), resultsStatus),
      resultsBody, further);

    ctx.stage.append(el("div", { class: "explore" },
      el("h1", { class: "visually-hidden" }, "Explore"),
      el("div", { class: "ex-left" }, ask, mapZone, mapFoot),
      results));

    let map = null;
    try {
      map = new StarMap(mapBox, { onPick: (id) => openCard(id, false), onHover: (id) => hotCard(id, true) });
    } catch (error) {
      mapFailed(error);
    }

    function buildLegend(m) {
      let focus = null;
      const counts = {};
      for (const a of m.articles) counts[a.group] = (counts[a.group] || 0) + 1;
      s.groups = Object.fromEntries((m.groups || []).map((g) => [g.id, g.name]));
      legend.replaceChildren(el("span", { class: "legend-label" }, "Topics"), ...(m.groups || []).filter((g) => counts[g.id]).map((g) => {
        const b = el("button", { type: "button", class: `g-${g.id}`, "aria-pressed": "false", title: `Show only ${g.name}` },
          g.name, el("span", {}, String(counts[g.id])));
        b.addEventListener("click", () => {
          focus = focus === g.id ? null : g.id;
          for (const x of legend.querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b && focus !== null));
          legend.classList.toggle("has-focus", focus !== null);
          map && map.focusGroup(focus);
        });
        return b;
      }));
      // The results may have been drawn before the topic names were known.
      for (const node of list.querySelectorAll(".card")) {
        const g = map?.byId.get(Number(node.dataset.article))?.group;
        const t = node.querySelector(".topic");
        if (g && t) { node.className = node.className.replace(/g-\S+/, `g-${g}`); t.lastChild.textContent = s.groups[g] || ""; }
      }
    }

    function zoom(f) { if (map) { const [w, h] = map.size(); map.zoomAt(f, w / 2, h / 2); } }
    function mapFailed(error) {
      // F08: the map is decoration for the results; its failure must not
      // stop the text results.
      map = null;
      mapBox.replaceChildren(el("p", { class: "map-error" }, `The star map did not load (${error.message}). The results still work.`));
    }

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
      updateProgress(false);
      refineCount();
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

    function refineCount() {
      const changedK = k.get() !== 10;
      const changedCut = s.cutoff !== null && s.documented !== null && Math.abs(s.cutoff - s.documented) > 1e-9;
      refine.setCount(Object.keys(filterValues()).length + Number(changedK) + Number(!grouped.get()) + Number(changedCut));
    }

    function currentParams() {
      return { q: s.q, mode: mode.get(), k: k.get(), group: grouped.get(), ...filterValues(),
        cutoff: s.cutoff !== null && s.documented !== null && Math.abs(s.cutoff - s.documented) > 1e-9 ? Number(s.cutoff.toFixed(3)) : undefined };
    }

    function setPending(on) {
      button.disabled = on;
      results.classList.toggle("is-pending", on);
      if (!on) results.classList.remove("is-stale");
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
      examples.replaceChildren();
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
        updateProgress(news.titles.length > 0);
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
          previews.set(r.article_id, shortText(snippet(r.content, s.q).text));
          rays.push({ id: r.article_id, kind: data.mode, text: valueText(r, data.mode), num: r.rank });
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
      if (m === "keyword") return r.score.toFixed(1);
      return r.rrf_score.toFixed(4);
    }

    function showResults(data) {
      const run = data.runs[data.mode];
      const excluded = Array.isArray(data.filter_matches) && data.filter_matches.length === 0;
      resultsStatus.dataset.state = "ok";
      resultsStatus.replaceChildren(el("span", { class: "num" }, String(run.rows_returned)),
        ` ${run.rows_returned === 1 ? "result" : "results"} in ${fmt.ms(data.timings.search_ms)}`);
      resultsStatus.title = `Data version ${data.data_version || "unknown"}`;
      keyLine.textContent = run.results.length ? KEY[data.mode] : "";
      if (data.language_hint?.likely_non_english) {
        note.replaceChildren(el("span", {}, "Not English? Matches may be weak."));
      }
      further.replaceChildren(goFurther([
        ["Would keyword or hybrid rank these differently? → Compare", withQ("/compare", s.q), "Compare"],
        ["See how MariaDB found these", withQ("/lab", s.q), "Index Lab"],
        ["Try an expedition", "/expeditions", "Expedition"],
      ]));
      if (!run.results.length) {
        // F15/F16: say why there is nothing.
        list.replaceChildren(el("li", { class: "empty" }, ...(excluded
          ? [el("strong", {}, "Filters exclude every article."), el("button", { type: "button", class: "text-link", onclick: () => clearFilters() }, "Clear filters")]
          : data.mode === "keyword"
            ? [el("strong", {}, "No passage has these words."), "Try Vector."]
            : [el("strong", {}, "Nothing found.")])));
        return;
      }
      list.replaceChildren(...run.results.map((r, i) => card(r, data, i)));
      applyCutoff();
    }

    function card(r, data, i) {
      const groupId = map?.byId.get(r.article_id)?.group || "concepts";
      const snip = snippet(r.content, s.q);
      const long = snip.text.length > 240;
      const passage = el("p", { class: `card-passage${long ? " is-clamped" : ""}`, id: `passage-${r.chunk_id}` },
        snip.cut ? "…" : "", ...markWords(snip.text, s.q));
      const more = long ? el("button", { type: "button", class: "text-link card-more", "aria-expanded": "false", "aria-controls": passage.id }, "More") : null;
      more?.addEventListener("click", () => {
        const open = passage.classList.toggle("is-clamped") === false;
        more.setAttribute("aria-expanded", String(open));
        more.textContent = open ? "Less" : "More";
      });
      const meter = data.mode === "vector"
        ? el("div", { class: "meter", "aria-hidden": "true" }, el("i", { style: `width:${(closeness(r.distance) * 100).toFixed(1)}%` }))
        : null;
      const title = el("button", { type: "button", class: "card-main", title: "Show on the map" },
        el("span", { class: "card-rank" }, String(r.rank).padStart(2, "0")),
        el("span", { class: "card-title" }, r.title),
        el("span", { class: "card-value", "aria-label": KEY[data.mode].split(":")[0] }, valueText(r, data.mode)));
      const node = el("li", { class: `card g-${groupId} m-${data.mode}`, "data-article": r.article_id, "data-distance": r.distance ?? "" },
        title, meter,
        el("p", { class: "card-meta" },
          el("span", { class: "topic" }, el("i", { "aria-hidden": "true" }), s.groups[groupId] || ""),
          r.last_edited ? el("span", {}, `edited ${r.last_edited.slice(0, 10)}`) : null,
          r.more_passages ? el("span", {}, `+${r.more_passages} more ${r.more_passages === 1 ? "passage" : "passages"}`) : null,
          el("span", { class: "weak-label" }, "weak match")),
        passage,
        el("p", { class: "card-actions" }, more,
          el("a", { class: "card-link", href: r.url, target: "_blank", rel: "noopener" }, "Wikipedia")));
      node.style.setProperty("--i", i);
      title.addEventListener("click", () => openCard(r.article_id, true, node));
      // Two-way link with the map: the result lights its star and line.
      const on = () => { hotCard(r.article_id, false); map && map.highlight(r.article_id, false); };
      const off = () => { hotCard(null, false); map && map.highlight(null); };
      node.addEventListener("mouseenter", on);
      node.addEventListener("mouseleave", off);
      node.addEventListener("focusin", on);
      node.addEventListener("focusout", (e) => { if (!node.contains(e.relatedTarget)) off(); });
      return node;
    }

    // The result(s) of one article light up; from the map, scroll into view.
    function hotCard(articleId, scroll) {
      let first = null;
      for (const c of list.querySelectorAll(".card")) {
        const on = articleId !== null && Number(c.dataset.article) === articleId;
        c.classList.toggle("is-hot", on);
        if (on && !first) first = c;
      }
      if (scroll && first) first.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }

    function openCard(articleId, fly, node) {
      const target = node || list.querySelector(`[data-article="${articleId}"]`);
      if (target) {
        for (const c of list.querySelectorAll(".card.is-open")) c.classList.remove("is-open");
        target.classList.add("is-open");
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
          `All past the cut-off (${s.cutoff.toFixed(3)}). Probably not in our data.`));
      }
      refineCount();
    }

    function markCutoff() {
      const pct = ((s.documented - 0.15) / (0.6 - 0.15)) * 100;
      cutoff.el.style.setProperty("--mark", `${pct}%`);
      cutoff.el.classList.add("has-mark");
    }

    function updateProgress(bump) {
      const n = ctx.progress().discovered.length;
      progress.replaceChildren(el("span", { class: "meter", "aria-hidden": "true" }, el("i", { style: `width:${(n / s.total) * 100}%` })),
        el("span", {}, el("b", {}, String(n)), ` / ${s.total} articles discovered`));
      if (bump) { progress.classList.remove("is-bumped"); void progress.offsetWidth; progress.classList.add("is-bumped"); }
    }

    // ---------- filters: live preview (F11) ----------
    const previewSoon = debounce(previewFilters, 150);
    const searchSoon = debounce(() => { if (s.q && input.value.trim()) search(); }, 350);
    function changedSoon() {
      refineCount();
      if (s.data) { results.classList.add("is-stale"); resultsStatus.dataset.state = "stale"; resultsStatus.textContent = "Updating…"; }
      searchSoon();
    }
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
      refineCount();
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
        filterStatus.replaceChildren(el("span", { class: "num" }, `${d.count} / ${s.total}`), " articles pass");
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
    function pickExample(x) {
      input.value = x.q;
      mode.set(x.mode || "vector");
      category.set(x.category || "");
      if (x.category) { refine.open(); previewFilters(); }
      search();
    }

    function showIntro() {
      resultsStatus.dataset.state = "idle";
      resultsStatus.textContent = "";
      keyLine.textContent = "";
      further.replaceChildren();
      list.replaceChildren(el("li", { class: "intro" }, "Answers appear here, closest first."));
      examples.replaceChildren(el("p", { class: "examples-label" }, "Or try one:"), examplesList(pickExample));
    }

    form.addEventListener("submit", (e) => { e.preventDefault(); searchSoon.cancel(); search(); });
    input.addEventListener("input", () => { input.removeAttribute("aria-invalid"); if (!input.value) note.replaceChildren(); });
    showIntro();
    refineCount();
    // F10: a question in the address runs once, right away, and never again
    // after the user has started a search of their own.
    if (s.q && !s.started) search();

    return {
      focus: input,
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
        mode.set("vector"); k.set(10); grouped.set(true);
        if (s.documented) { s.cutoff = s.documented; cutoff.set(s.documented); }
        ctx.setParams({ q: undefined, mode: "vector", k: 10, group: true, cutoff: undefined, category: undefined, min_words: undefined, edited_after: undefined, linked_from: undefined });
        ctx.shared.question = "";
        map?.clearSearch(); map?.setDim(null); map?.showAll();
        setPending(false);
        results.classList.remove("is-stale");
        note.replaceChildren();
        showIntro();
        refineCount();
        input.focus();
      },
    };
  },
};
