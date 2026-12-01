// Compare: the same question run by vector, hybrid and keyword search, as a
// race. Play reveals each lane rank by rank; lines join the same passage
// across lanes. Hybrid sits in the middle because it fuses the other two.
import { api, el, fmt, svg } from "../../common.js";
import { debounce, examplesList, fold, goFurther, group, reducedMotion, segmented, selectBox, slider, withQ } from "../ui.js";

const LANES = [["vector", "Vector"], ["hybrid", "Hybrid"], ["keyword", "Keyword"]];
const WHAT = { vector: "meaning", hybrid: "both", keyword: "exact words" };
const VALUE = { vector: "distance, lower = closer", hybrid: "RRF, higher = better", keyword: "score, higher = better" };
const LETTER = { vector: "V", hybrid: "H", keyword: "K" };
const SPEEDS = { slow: 900, normal: 500, fast: 220 };

export default {
  title: "Compare",
  mount(ctx) {
    const p = ctx.params;
    const s = { q: p.q || ctx.shared.question || "", data: null, rank: 0, timer: null, controller: null, token: 0, started: false };

    // ---------- stage ----------
    const input = el("input", { type: "search", name: "q", "data-question": "", value: s.q, maxlength: "300",
      placeholder: "One question for all three methods…", "aria-label": "Question", autocomplete: "off" });
    const button = el("button", { type: "submit" }, "Race");
    const note = el("p", { class: "note", role: "status", "aria-live": "polite" });
    const form = el("form", { role: "search" }, input, button);
    const lines = svg("svg", { class: "race-lines", "aria-hidden": "true" });
    const lanes = {};
    const laneEls = LANES.map(([id, name]) => {
      const meta = el("p", { class: "lane-meta" }, " ");
      const list = el("ol", { class: "lane-list" });
      lanes[id] = { meta, list, cards: [] };
      return el("section", { class: `lane lane-${id} m-${id}`, "aria-label": `${name} search` },
        el("header", { class: "lane-head" }, el("h2", {}, name, el("small", {}, WHAT[id])), meta), list);
    });
    const race = el("div", { class: "race" }, lines, ...laneEls);
    const rankLabel = el("p", { class: "race-rank", "aria-live": "polite" });
    const examples = el("div", { class: "examples-box" });
    const raceKey = el("p", { class: "race-key" }, el("span", { class: "found-in", "aria-hidden": "true" },
      el("span", { class: "f-vector on" }, "V"), el("span", { class: "f-hybrid on" }, "H"), el("span", { class: "f-keyword on" }, "K")),
      " = found by vector, hybrid, keyword. Lines join the same passage.");
    const raceFoot = el("div", { class: "further-box race-foot" });
    ctx.stage.append(el("div", { class: "compare" }, el("h1", { class: "visually-hidden" }, "Compare"),
      el("div", { class: "ask ask-inline" }, form, note, examples),
      el("div", { class: "race-wrap" }, el("div", { class: "race-top" }, rankLabel, raceKey), race), raceFoot));

    // ---------- panel ----------
    const k = slider({ name: "k", label: "Ranks", min: 3, max: 10, value: p.k, onInput: () => rerun() });
    const speed = segmented({ name: "speed", legend: "Race speed", value: "normal",
      options: [["slow", "Slow"], ["normal", "Normal"], ["fast", "Fast"]], onChange: () => { if (s.timer) { pause(); play(); } } });
    const category = selectBox({ name: "category", label: "Category", options: [["", "Any category"]], value: p.category || "", onChange: () => rerun() });
    const minWords = slider({ name: "min_words", label: "Min. words", min: 0, max: 18000, step: 500, value: p.min_words || 0,
      format: (v) => (v ? fmt.int(v) : "any"), onInput: () => rerun() });
    const tally = el("dl", { class: "tally" });
    const times = el("dl", { class: "times" });
    const refine = fold({ title: "Refine", children: [k.el, speed.el, category.el, minWords.el] });
    const refineCount = () => refine.setCount(Number(k.get() !== 8) + Number(speed.get() !== "normal") + Number(Boolean(category.get())) + Number(minWords.get() > 0));
    for (const c of [k.el, speed.el, category.el, minWords.el]) c.addEventListener("input", refineCount);
    ctx.panel.append(
      group("Passages found by", tally),
      group("Time in MariaDB", times),
      refine.el);
    refineCount();
    ctx.data.catalogue().then((cat) => {
      if (ctx.signal.aborted) return;
      for (const c of cat.categories.filter((x) => x.articles >= 3)) category.select.append(el("option", { value: c.name }, `${c.name} (${c.articles})`));
      category.set(p.category || "");
    }).catch(() => {});

    // ---------- player ----------
    ctx.player.show({ toggle: () => (s.timer ? pause() : play()), step: () => { pause(); reveal(s.rank + 1); } });
    ctx.player.setEnabled(false);

    function play() {
      if (!s.data) return;
      if (s.rank >= maxRank()) reveal(0);
      ctx.player.setPlaying(true);
      if (reducedMotion()) { reveal(maxRank()); pause(); return; }
      const token = s.token;
      s.timer = setInterval(() => {
        if (token !== s.token) { pause(); return; }
        reveal(s.rank + 1);
        if (s.rank >= maxRank()) pause();
      }, SPEEDS[speed.get()] || 500);
    }

    function pause() {
      clearInterval(s.timer);
      s.timer = null;
      ctx.player.setPlaying(false);
    }

    const maxRank = () => (s.data ? Math.max(...LANES.map(([id]) => s.data.runs[id].results.length), 0) : 0);

    // ---------- search ----------
    const rerun = debounce(() => { if (s.q) search(); }, 350);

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
      s.controller?.abort();
      const controller = new AbortController();
      ctx.signal.addEventListener("abort", () => controller.abort(), { once: true });
      s.controller = controller;
      const token = ++s.token;
      pause();
      const params = { q, k: k.get(), category: category.get() || undefined, min_words: minWords.get() || undefined };
      ctx.setParams(params);
      button.disabled = true;
      race.classList.add("is-pending");
      note.replaceChildren();
      try {
        const query = new URLSearchParams({ q, mode: "compare", limit: String(params.k) });
        if (params.category) query.set("category", params.category);
        if (params.min_words) query.set("min_words", String(params.min_words));
        const data = await api(`/api/search?${query}`, { signal: controller.signal });
        if (token !== s.token) return;
        s.data = data;
        ctx.shared.lastSearch = data;
        button.disabled = false;
        race.classList.remove("is-pending");
        ctx.player.setEnabled(true);
        build(data);
        // The next step is pinned at the bottom as soon as there are results.
        raceFoot.replaceChildren(goFurther([
          ["See how MariaDB found these", withQ("/lab", q), "Index Lab"],
          ["Show this question on the star map", withQ("/explore", q), "Star map"],
          ["Try an expedition", "/expeditions", "Expedition"],
        ], { row: true }));
        ctx.record({ type: "search", screen: "compare", data });
        reveal(0);
        play();
      } catch (error) {
        if (error.name === "AbortError" || token !== s.token) return;
        button.disabled = false;
        race.classList.remove("is-pending");
        note.replaceChildren(el("span", {}, `The search failed: ${error.message}`));
      }
    }

    function build(data) {
      const excluded = Array.isArray(data.filter_matches) && data.filter_matches.length === 0;
      for (const [id, name] of LANES) {
        const run = data.runs[id];
        const lane = lanes[id];
        lane.meta.textContent = `${fmt.ms(run.total_ms)} · ${VALUE[id]}`;
        lane.meta.title = run.path.label;
        lane.cards = run.results.map((r) => laneCard(r, id, data));
        lane.list.replaceChildren(...lane.cards.map((c) => c.node));
        if (!run.results.length) {
          lane.list.replaceChildren(el("li", { class: "empty" }, excluded ? "Filters exclude everything."
            : id === "keyword" ? "No passage has these words." : "Nothing found."));
        }
      }
      times.replaceChildren(
        ...LANES.flatMap(([id, name]) => [el("dt", {}, name), el("dd", {}, fmt.ms(data.runs[id].total_ms))]),
        el("dt", {}, "All three"), el("dd", {}, fmt.ms(data.timings.search_ms)),
        el("dt", {}, "Request"), el("dd", {}, fmt.ms(data.timings.request_ms)));
      if (data.language_hint?.likely_non_english) {
        note.replaceChildren(el("span", {}, "Not English? Matches may be weak."));
      }
    }

    function laneCard(r, lane, data) {
      const found = data.overlap[String(r.chunk_id)] || [lane];
      const passage = el("p", { class: "card-passage", hidden: true, id: `c-${lane}-${r.chunk_id}` }, r.content.replace(/\s*={2,}\s*/g, " ").trim());
      const expand = el("button", { type: "button", class: "card-expand", "aria-expanded": "false", "aria-controls": passage.id }, "Passage");
      expand.addEventListener("click", () => {
        passage.hidden = !passage.hidden;
        expand.setAttribute("aria-expanded", String(!passage.hidden));
        drawLines();
      });
      const value = lane === "vector" ? r.distance.toFixed(3) : lane === "keyword" ? r.score.toFixed(1) : r.rrf_score.toFixed(4);
      const valueName = VALUE[lane].split(",")[0];
      const node = el("li", { class: `lane-card m-${lane}`, "data-chunk": r.chunk_id },
        el("div", { class: "lane-card-head" },
          el("span", { class: "card-rank" }, String(r.rank).padStart(2, "0")),
          // F12: a real link, reachable with Tab.
          el("a", { class: "lane-title", href: r.url, target: "_blank", rel: "noopener" }, r.title),
          el("span", { class: "found-in", "aria-label": `found by ${found.join(", ")}` },
            ...LANES.map(([id]) => el("span", { class: `f-${id}${found.includes(id) ? " on" : ""}` }, LETTER[id])))),
        el("div", { class: "lane-card-foot" }, el("span", { class: "card-value", title: valueName, "aria-label": `${valueName} ${value}` }, value), expand),
        passage);
      const link = (on) => { for (const n of race.querySelectorAll(`[data-chunk="${r.chunk_id}"]`)) n.classList.toggle("is-linked", on); };
      node.addEventListener("mouseenter", () => link(true));
      node.addEventListener("mouseleave", () => link(false));
      node.addEventListener("focusin", () => link(true));
      node.addEventListener("focusout", () => link(false));
      return { node, rank: r.rank, chunk: r.chunk_id };
    }

    function reveal(rank) {
      if (!s.data) return;
      s.rank = Math.max(0, Math.min(rank, maxRank()));
      for (const [id] of LANES) {
        for (const c of lanes[id].cards) c.node.classList.toggle("is-in", c.rank <= s.rank);
      }
      rankLabel.textContent = s.rank ? `Rank ${s.rank} / ${maxRank()}` : "Ready";
      updateTally();
      drawLines();
      if (s.rank >= maxRank() && maxRank() > 0) ctx.record({ type: "badge", id: "race" });
    }

    function updateTally() {
      const shown = {};
      for (const [id] of LANES) shown[id] = new Set(lanes[id].cards.filter((c) => c.rank <= s.rank).map((c) => c.chunk));
      const both = (a, b) => [...shown[a]].filter((x) => shown[b].has(x));
      const all = both("vector", "keyword").filter((x) => shown.hybrid.has(x)).length;
      tally.replaceChildren(
        el("dt", {}, "All three"), el("dd", {}, String(all)),
        el("dt", {}, "Vector + hybrid"), el("dd", {}, String(both("vector", "hybrid").length)),
        el("dt", {}, "Keyword + hybrid"), el("dd", {}, String(both("keyword", "hybrid").length)),
        el("dt", {}, "Vector + keyword"), el("dd", {}, String(both("vector", "keyword").length)));
    }

    // Lines between neighbouring lanes for the same passage.
    function drawLines() {
      lines.replaceChildren();
      if (!s.data || race.clientWidth < 700) return;
      const box = race.getBoundingClientRect();
      lines.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
      for (const [a, b] of [["vector", "hybrid"], ["hybrid", "keyword"]]) {
        for (const ca of lanes[a].cards) {
          if (!ca.node.classList.contains("is-in")) continue;
          const cb = lanes[b].cards.find((c) => c.chunk === ca.chunk && c.node.classList.contains("is-in"));
          if (!cb) continue;
          const ra = ca.node.getBoundingClientRect();
          const rb = cb.node.getBoundingClientRect();
          const x1 = ra.right - box.left; const y1 = ra.top + 16 - box.top;
          const x2 = rb.left - box.left; const y2 = rb.top + 16 - box.top;
          const mid = (x1 + x2) / 2;
          lines.append(svg("path", { class: `race-line ${a[0]}${b[0]}`, "data-chunk": ca.chunk, d: `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}` }));
        }
      }
    }
    const resize = new ResizeObserver(() => drawLines());
    resize.observe(race);

    // ---------- start ----------
    form.addEventListener("submit", (e) => { e.preventDefault(); rerun.cancel(); search(); });
    input.addEventListener("input", () => input.removeAttribute("aria-invalid"));
    showEmpty();
    if (s.q && !s.started) search();

    function showEmpty() {
      rankLabel.textContent = "";
      raceFoot.replaceChildren();
      examples.replaceChildren(...(s.q ? [] : [el("p", { class: "examples-label" }, "Or try one:"),
        examplesList((x) => { input.value = x.q; examples.replaceChildren(); search(); })]));
      for (const [id] of LANES) {
        lanes[id].cards = [];
        lanes[id].meta.textContent = " ";
        lanes[id].list.replaceChildren(...Array.from({ length: k.get() }, () => el("li", { class: "slot", "aria-hidden": "true" })));
      }
      tally.replaceChildren(el("dt", {}, "–"), el("dd", {}, ""));
      times.replaceChildren(el("dt", {}, "–"), el("dd", {}, ""));
      lines.replaceChildren();
    }

    return {
      focus: input,
      unmount() { pause(); s.token += 1; rerun.cancel(); resize.disconnect(); },
      reset() {
        pause();
        s.controller?.abort();
        s.token += 1;
        s.data = null;
        s.started = false;
        input.value = "";
        s.q = "";
        ctx.shared.question = "";
        ctx.setParams({ q: undefined, category: undefined, min_words: undefined });
        ctx.player.setEnabled(false);
        button.disabled = false;
        race.classList.remove("is-pending");
        showEmpty();
      },
    };
  },
};
