// The search page: query band, star map, results, instrument band,
// expeditions, badges and the observation log.
import { api, ApiError, copyText, el, fmt, highlightSql, setupTheme } from "./common.js";
import { StarMap } from "./map.js";
import * as Progress from "./progress.js";

const MODE_NOTES = {
  vector: "Vector: ranks passages by cosine distance, using the HNSW vector index.",
  keyword: "Keyword: InnoDB FULLTEXT only. Matches words; no embedding, so the question has no exact place on the map.",
  hybrid: "Hybrid: vector and FULLTEXT rankings fused in one SQL statement (Reciprocal Rank Fusion).",
  compare: "Compare: runs vector, keyword and hybrid for the same question and shows where they agree.",
};
const MODE_NAMES = { vector: "Vector", keyword: "Keyword", hybrid: "Hybrid" };
const MODE_LONG = { vector: "vector search", keyword: "keyword (FULLTEXT) search", hybrid: "hybrid search" };
const MODE_LETTER = { vector: "V", keyword: "K", hybrid: "H" };
const VECTOR_PATHS = [
  ["fast", "Fast path"],
  ["filtered_index", "Filtered, vector index"],
  ["filtered_exact", "Filtered, exact scan"],
  ["fallback", "Exact fallback"],
];
const EXAMPLES = [
  { q: "Which moons may have liquid water under the ice?", params: { mode: "vector", category: "Moons of Jupiter" },
    why: "A category filter in the same SQL statement. The map dims every article outside the category first." },
  { q: "Which satellite sprays water vapour into space from cracks near its bottom?", params: { mode: "hybrid" },
    why: "Reworded on purpose. Hybrid adds FULLTEXT to the vector ranking; the results show both ranks." },
  { q: "Where is the tallest volcano on any planet, at about 22 km high?", params: { mode: "compare", min_words: "5000" },
    why: "Vector, keyword and hybrid side by side, long articles only. Solid, dashed and dotted lines on the map." },
];
const FILTER_FIELDS = ["category", "min_words", "edited_after", "linked_from"];
const STOP = new Set(("the a an and or of to in on at by for from with without into onto under over is are was were be been " +
  "being has have had do does did which what who whom whose where when why how that this these those it its as " +
  "than then there their them they can could may might will would should about any some most more very only also " +
  "our your his her one two first").split(" "));
// The distance meter runs from FAR (empty) to NEAR (full).
const FAR = 0.55;
const NEAR = 0.15;
const closeness = (d) => Math.max(0, Math.min(1, (FAR - d) / (FAR - NEAR)));
const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const wait = (ms) => new Promise((r) => setTimeout(r, reduced() ? 0 : ms));

const $ = (id) => document.getElementById(id);
const form = $("search-form");
const results = $("results");
const instrument = $("instrument-body");
const observatory = $("observatory");

const state = { count: 0, log: [], controller: null, cutoff: null, chunks: null, total: 0, progress: Progress.load() };
let map;

// ---------- form ----------

function formParams() {
  const data = new FormData(form);
  const params = { q: (data.get("q") || "").trim(), mode: data.get("mode") || "vector" };
  for (const name of [...FILTER_FIELDS, "limit"]) {
    const value = (data.get(name) || "").trim();
    if (value) params[name] = value;
  }
  return params;
}

function fillForm(params) {
  form.q.value = params.q || "";
  growQuestion();
  const mode = params.mode || "vector";
  for (const radio of form.querySelectorAll('input[name="mode"]')) radio.checked = radio.value === mode;
  for (const name of FILTER_FIELDS) form[name].value = params[name] || "";
  form.limit.value = params.limit || "10";
  showModeNote();
  markFilters();
}

function showModeNote() {
  $("method-note").textContent = MODE_NOTES[form.querySelector('input[name="mode"]:checked').value];
}

function growQuestion() {
  form.q.style.height = "auto";
  form.q.style.height = `${Math.min(form.q.scrollHeight + 4, 160)}px`;
}

function query(params) {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") usp.set(k, v);
  return usp.toString();
}

function describeSettings(params) {
  const parts = [params.mode || "vector"];
  if (params.category) parts.push(`category = ${params.category}`);
  if (params.min_words) parts.push(`min. words = ${params.min_words}`);
  if (params.edited_after) parts.push(`edited after ${params.edited_after}`);
  if (params.linked_from) parts.push(`linked from ${params.linked_from}`);
  return parts.join(", ");
}

// ---------- filter preview on the map ----------

let previewTimer = null;
let previewController = null;

function filterValues() {
  const out = {};
  for (const f of FILTER_FIELDS) {
    const v = form[f].value.trim();
    if (v) out[f] = v;
  }
  return out;
}

function markFilters() {
  for (const f of FILTER_FIELDS) form[f].classList.toggle("is-set", Boolean(form[f].value.trim()));
}

function previewFilters() {
  markFilters();
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    const filters = filterValues();
    if (previewController) previewController.abort();
    if (!Object.keys(filters).length) {
      map.setDim(null);
      $("filter-count").replaceChildren();
      return;
    }
    previewController = new AbortController();
    try {
      const data = await api(`/api/filter?${query(filters)}`, { signal: previewController.signal });
      map.setDim(data.articles);
      showFilterCount(data.count);
    } catch (e) { /* the search itself reports problems */ }
  }, 250);
}

function showFilterCount(n) {
  $("filter-count").replaceChildren(el("span", {}, `${n} of ${state.total} articles pass the filters`));
}

// ---------- key terms ----------

function keyTerms(question) {
  const words = question.toLowerCase().match(/[a-z0-9][a-z0-9'-]*/g) || [];
  const terms = new Set();
  for (let w of words) {
    w = w.replace(/'s$/, "");
    if (w.length < 3 || STOP.has(w)) continue;
    if (w.length > 4 && w.endsWith("s")) w = w.slice(0, -1);
    terms.add(w);
  }
  return [...terms];
}

function markedText(text, terms) {
  const fragment = document.createDocumentFragment();
  if (!terms.length) { fragment.append(text); return fragment; }
  const re = new RegExp(`\\b(?:${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})[a-z]*`, "gi");
  let last = 0;
  let m;
  while ((m = re.exec(text))) {
    fragment.append(text.slice(last, m.index), el("mark", {}, m[0]));
    last = m.index + m[0].length;
  }
  fragment.append(text.slice(last));
  return fragment;
}

// ---------- measures ----------

function measure(result, mode, top) {
  if (mode === "vector") {
    return { value: result.distance.toFixed(3), fraction: closeness(result.distance), label: "cosine distance",
      short: result.distance.toFixed(3) };
  }
  if (mode === "keyword") {
    return { value: result.score.toFixed(1), fraction: top ? result.score / top : 0, label: "FULLTEXT score",
      short: `score ${result.score.toFixed(1)}` };
  }
  const rank = (r) => (r ? `#${r}` : "none");
  return { value: result.rrf_score.toFixed(4), fraction: result.rrf_score / (2 / 61),
    label: `RRF; vector ${rank(result.vector_rank)}, keyword ${rank(result.keyword_rank)}`,
    short: `RRF ${result.rrf_score.toFixed(4)}` };
}

function meter(m, withCutoff) {
  const fill = el("span", { class: "meter-fill" });
  const track = el("span", { class: "meter-track", role: "img", "aria-label": `${m.label} ${m.value}` }, fill);
  if (withCutoff && state.cutoff) {
    const mark = el("span", { class: "meter-mark", title: `cut-off ${state.cutoff.toFixed(3)}` });
    mark.style.left = `${closeness(state.cutoff) * 100}%`;
    track.append(mark);
  }
  fill.dataset.width = `${Math.max(1, m.fraction * 100)}%`;
  return el("div", { class: "meter" }, track, el("span", { class: "meter-label" }, m.label));
}

function growMeters(root) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    for (const fill of root.querySelectorAll(".meter-fill")) fill.style.width = fill.dataset.width;
  }));
}

// ---------- states ----------

function setLayout(compare) {
  observatory.classList.toggle("is-compare", Boolean(compare));
  renderLegend(compare);
}

function renderLegend(compare) {
  const items = [
    el("span", {}, el("i", { class: "key key-found" }), "discovered"),
    el("span", {}, el("i", { class: "key key-unknown" }), "not yet"),
    el("span", {}, el("i", { class: "key key-query" }), "your question"),
  ];
  if (compare) {
    items.push(el("span", {}, el("i", { class: "key key-line" }), "vector"),
      el("span", {}, el("i", { class: "key key-line dash" }), "keyword"),
      el("span", {}, el("i", { class: "key key-line dot" }), "hybrid"));
  }
  items.push(el("span", { class: "map-help" }, "Drag to pan. Pinch or Ctrl + scroll to zoom."));
  $("map-legend").replaceChildren(...items);
}

function renderEmpty() {
  setLayout(false);
  const list = el("ol", { class: "examples" });
  EXAMPLES.forEach((ex, i) => {
    const params = { q: ex.q, ...ex.params };
    list.append(el("li", {},
      el("button", { class: "example", type: "button", onclick: () => { fillForm(params); submit(); } },
        el("span", { class: "entry-num" }, String(i + 1).padStart(2, "0")),
        el("span", { class: "example-q" }, ex.q),
        el("span", { class: "example-why" }, ex.why),
        el("span", { class: "example-set" }, describeSettings(params)))));
  });
  results.replaceChildren(el("div", { class: "state" },
    el("p", { class: "obs-id" }, "No observation yet"),
    el("h2", {}, "Ask a question. Watch where it lands."),
    el("p", {}, `Each dot on the map is one Wikipedia article. A search turns your question into 384 numbers, places it on the map, and MariaDB ranks ${state.chunks ? fmt.int(state.chunks) : "all"} passages in one SQL statement. Try one of these:`),
    list));
}

function renderLoading(params, id) {
  setLayout(params.mode === "compare");
  results.setAttribute("aria-busy", "true");
  results.replaceChildren(el("header", { class: "obs-head" },
    el("p", { class: "obs-id" }, fmt.obs(id)),
    el("h2", { class: "obs-question" }, params.q),
    el("p", { class: "obs-summary" }, params.mode === "keyword" ? "Sending one FULLTEXT query to MariaDB."
      : "Embedding the question, then asking MariaDB."),
    el("div", { class: "loading", role: "progressbar", "aria-label": "Searching" })));
}

const ERROR_TITLES = {
  rate_limited: "Too many searches at once.",
  invalid_input: "This search cannot run.",
  timeout: "The search took too long.",
  database_unavailable: "MariaDB did not answer.",
  offline: "The app server did not answer.",
};
const ERROR_HELP = {
  timeout: "Ask for fewer results, or use a filter that matches fewer articles.",
  database_unavailable: "Check that the database container is running: docker compose ps",
  offline: "Check the terminal where the app runs, then search again.",
};

function renderError(error, params, id) {
  results.setAttribute("aria-busy", "false");
  results.replaceChildren(el("div", { class: "state", role: "alert" },
    el("p", { class: "obs-id" }, `${fmt.obs(id)}, not completed`),
    el("h2", {}, ERROR_TITLES[error.code] || "The search failed."),
    el("p", { class: "error-code" }, `${error.status || "–"} ${error.code}`),
    el("p", {}, error.message),
    ERROR_HELP[error.code] ? el("p", {}, ERROR_HELP[error.code]) : null,
    el("p", {}, el("button", { class: "ghost", type: "button", onclick: () => { fillForm(params); submit(); } }, "Search again"))));
  instrument.replaceChildren(el("p", { class: "quiet" }, "Nothing was measured for this search."));
}

// ---------- results ----------

function obsCard(data, news) {
  const runs = Object.values(data.runs);
  const stages = runs.flatMap((r) => pipelineStages(r, false)).filter((s) => s.ms > 0);
  const fastest = stages.reduce((a, b) => (b.ms < a.ms ? b : a), stages[0]);
  const run = runs[0];
  const card = el("dl", { class: "obs-card is-entering" },
    el("div", {}, el("dt", {}, "Discovered"),
      el("dd", {}, news.newTitles.length ? `+${news.newTitles.length} new` : "nothing new",
        el("small", {}, `${state.progress.discovered.length} of ${state.total} in all`))),
    el("div", {}, el("dt", {}, "Fastest stage"),
      el("dd", {}, fastest ? fmt.ms(fastest.ms) : "–", el("small", {}, fastest ? fastest.name : ""))),
    el("div", {}, el("dt", {}, data.mode === "compare" ? "Paths" : "Path"),
      el("dd", {}, data.mode === "compare" ? `${runs.length} methods` : run.path.label,
        el("small", {}, data.mode === "compare" ? runs.map((r) => r.path.label).join(", ") : `${fmt.int(run.chunk_rows_read)} chunk rows read`))));
  for (const ex of news.newExpeditions) card.append(el("div", { class: "done" }, `Expedition complete: ${ex.name}`));
  return card;
}

function summary(data, run) {
  const n = run.rows_returned;
  return el("p", { class: "obs-summary" },
    el("strong", {}, `${n} ${n === 1 ? "passage" : "passages"}`), ` by ${MODE_LONG[run.mode]}, ${fmt.ms(run.total_ms)} in all.`,
    n < data.limit ? ` Fewer than the ${data.limit} asked for: no more passages pass the filters.` : "");
}

function passageBlock(text, terms) {
  const p = el("p", { class: "passage is-clamped" }, markedText(text, terms));
  const button = el("button", { class: "text-button expand", type: "button", "aria-expanded": "false" }, "Show the whole passage");
  button.addEventListener("click", () => {
    const open = !p.classList.toggle("is-clamped");
    button.setAttribute("aria-expanded", String(open));
    button.textContent = open ? "Show less" : "Show the whole passage";
  });
  return [p, button];
}

function hoverLinks(node, articleId) {
  node.addEventListener("mouseenter", () => map.highlight(articleId));
  node.addEventListener("mouseleave", () => map.highlight(null));
  node.addEventListener("focusin", () => map.highlight(articleId));
  node.addEventListener("focusout", () => map.highlight(null));
}

function renderSingle(data, id, news) {
  const run = data.runs[data.mode];
  const terms = keyTerms(data.question);
  const fresh = new Set(news.newTitles);
  const tagged = new Set();
  const head = el("header", { class: "obs-head" },
    el("p", { class: "obs-id" }, fmt.obs(id)),
    el("h2", { class: "obs-question" }, data.question),
    summary(data, run),
    obsCard(data, news));
  if (data.mode === "vector" && state.cutoff) {
    head.append(el("p", { class: "scale-key" },
      `The bar fills as the distance shrinks from ${FAR} to ${NEAR}. The tick is ${state.cutoff.toFixed(3)}: in our evaluation, every answerable question's best passage was closer than that.`));
  }
  if (!run.results.length) {
    results.replaceChildren(head, el("div", { class: "state" },
      el("h2", {}, "No passage passes these filters."),
      el("p", {}, "Check the spelling of the article title, or remove a filter.")));
    return;
  }
  const top = run.results[0].score;
  const list = el("ol", { class: "catalogue" });
  run.results.forEach((r, i) => {
    const m = measure(r, data.mode, top);
    const item = el("li", { class: "entry is-entering", "data-article": r.article_id },
      el("div", { class: "entry-num" }, String(r.rank).padStart(2, "0")),
      el("div", {},
        el("div", { class: "entry-head" },
          el("h3", { class: "entry-title" }, el("a", { href: r.url, rel: "noopener", target: "_blank" }, r.title),
            fresh.has(r.title) && !tagged.has(r.title) && tagged.add(r.title) ? el("span", { class: "entry-new" }, "new") : null),
          el("span", { class: "value" }, m.value)),
        meter(m, data.mode === "vector"),
        ...passageBlock(r.content, terms)));
    item.style.animationDelay = `${i * 45}ms`;
    hoverLinks(item, r.article_id);
    list.append(item);
  });
  results.replaceChildren(head, list);
  growMeters(list);
}

function renderCompare(data, id, news) {
  const terms = keyTerms(data.question);
  const sets = Object.values(data.overlap);
  const key = (modes) => modes.slice().sort().join("+");
  const count = (...modes) => sets.filter((m) => key(m) === key(modes)).length;
  // Shared passages enter at the same moment in every column.
  const delay = new Map();
  for (const mode of ["vector", "keyword", "hybrid"]) {
    for (const r of data.runs[mode].results) {
      const k = String(r.chunk_id);
      delay.set(k, Math.min(delay.get(k) ?? Infinity, r.rank));
    }
  }
  const cols = el("div", { class: "compare" });
  for (const mode of ["vector", "keyword", "hybrid"]) {
    const run = data.runs[mode];
    const top = run.results.length ? run.results[0].score : 0;
    const list = el("ol", {});
    for (const r of run.results) {
      const found = data.overlap[String(r.chunk_id)] || [mode];
      const m = measure(r, mode, top);
      const item = el("li", { class: "c-entry is-entering", "data-chunk": r.chunk_id, tabindex: "0",
        "aria-label": `${r.title}, found by ${found.join(", ")}` },
        el("div", { class: "c-head" },
          el("span", { class: "entry-num" }, String(r.rank).padStart(2, "0")),
          el("span", { class: "c-title" }, el("a", { href: r.url, rel: "noopener", target: "_blank", tabindex: "-1" }, r.title)),
          el("span", { class: "found-in", title: `Found by: ${found.join(", ")}` },
            ...["vector", "keyword", "hybrid"].map((f) => el("span", { class: found.includes(f) ? "on" : "" }, MODE_LETTER[f])))),
        el("p", { class: "c-passage" }, markedText(r.content, terms)),
        el("p", { class: "c-value" }, m.short));
      item.style.animationDelay = `${(delay.get(String(r.chunk_id)) - 1) * 60}ms`;
      const link = (on) => {
        for (const n of results.querySelectorAll(`[data-chunk="${r.chunk_id}"]`)) n.classList.toggle("is-linked", on);
        map.highlight(on ? r.article_id : null);
      };
      item.addEventListener("mouseenter", () => link(true));
      item.addEventListener("mouseleave", () => link(false));
      item.addEventListener("focus", () => link(true));
      item.addEventListener("blur", () => link(false));
      list.append(item);
    }
    cols.append(el("section", { class: "compare-col", "aria-label": MODE_NAMES[mode] },
      el("h3", {}, MODE_NAMES[mode]),
      el("p", { class: "compare-meta" }, `${run.path.label.toLowerCase()}, ${fmt.ms(run.total_ms)}, ${run.rows_returned} rows`),
      run.results.length ? list : el("p", { class: "quiet" }, "No passage.")));
  }
  const tally = el("dl", { class: "compare-summary" },
    ...[["In all three", count("vector", "keyword", "hybrid")], ["Vector + hybrid", count("vector", "hybrid")],
      ["Keyword + hybrid", count("keyword", "hybrid")], ["Vector + keyword", count("vector", "keyword")]]
      .map(([label, n]) => el("div", {}, el("dt", {}, label), el("dd", {}, String(n)))));
  results.replaceChildren(
    el("header", { class: "obs-head" },
      el("p", { class: "obs-id" }, fmt.obs(id)),
      el("h2", { class: "obs-question" }, data.question),
      el("p", { class: "obs-summary" }, "Three methods, one question. Hover or focus a passage to see it in the other lists. ",
        el("span", { class: "found-in", "aria-hidden": "true" }, el("span", { class: "on" }, "V"), el("span", { class: "on" }, "K"), el("span", { class: "on" }, "H")),
        " marks the lists that contain it."),
      obsCard(data, news)),
    tally, cols);
}

// ---------- instrument band ----------

function pipelineStages(run, shared) {
  const out = [];
  if (run.embed_ms > 0) out.push({ cls: "seg-embed", name: shared ? "Embed question (shared)" : "Embed question", ms: run.embed_ms });
  for (const s of run.statements) {
    if (s.role === "fallback") { out.push({ cls: "seg-fallback", name: "Exact fallback", ms: s.ms }); continue; }
    if (s.server) {
      out.push({ cls: "seg-lookup", name: run.path.lookup_label, ms: s.server.lookup_ms });
      out.push({ cls: "seg-join", name: "Filters and join", ms: s.server.filters_join_ms });
      out.push({ cls: "seg-rest", name: "Network and rows", ms: Math.max(0, s.ms - s.server.total_ms) });
    } else {
      out.push({ cls: "seg-lookup", name: "SQL statement", ms: s.ms });
    }
  }
  return out;
}

function pipeline(run, shared) {
  const stages = pipelineStages(run, shared);
  const sum = stages.reduce((a, s) => a + s.ms, 0) || 1;
  const strip = el("div", { class: "strip", role: "img", "aria-label": stages.map((s) => `${s.name} ${fmt.ms(s.ms)}`).join("; ") });
  const dl = el("dl", { class: "stages" });
  const pairs = stages.map((s) => {
    const seg = el("div", { class: `seg ${s.cls}`, title: `${s.name}: ${fmt.ms(s.ms)}` });
    // Real proportions; at least 3 px so a 0.02 ms stage is still visible.
    seg.dataset.width = `max(3px, ${((s.ms / sum) * 100).toFixed(3)}%)`;
    strip.append(seg);
    const box = el("div", { class: "stage" },
      el("dt", {}, el("span", { class: `stage-key ${s.cls}`, "aria-hidden": "true" }), s.name),
      el("dd", {}, fmt.ms(s.ms)));
    dl.append(box);
    return { seg, box, ms: s.ms };
  });
  const totalBox = el("div", { class: "stage total" }, el("dt", {}, "Total"), el("dd", {}, fmt.ms(run.total_ms)));
  dl.append(totalBox);
  const analysed = run.statements.some((s) => s.server);
  const node = el("div", { class: "pipeline" }, strip, dl,
    el("p", { class: "strip-note" }, analysed
      ? "Segment widths are the measured times. The split inside MariaDB comes from ANALYZE FORMAT=JSON, a second run of the same statement; the total is the run that produced the results."
      : "Segment widths are the measured times."));
  node.play = () => fillStrip(pairs, sum).then(() => totalBox.classList.add("is-lit"));
  return node;
}

// Fill the strip stage by stage. Each stage takes time in proportion to
// its real share, scaled so the whole fill lasts about 1.2 s.
async function fillStrip(pairs, sum) {
  for (const p of pairs) {
    const duration = reduced() ? 0 : Math.max(90, (p.ms / sum) * 1200);
    p.seg.style.transitionDuration = `${duration}ms`;
    p.seg.style.width = p.seg.dataset.width;
    p.box.classList.add("is-lit");
    await wait(duration);
  }
}

function pathFacts(run, data) {
  const items = run.mode === "vector" ? VECTOR_PATHS : [[run.path.key, run.path.label]];
  const usesIndex = run.statements.some((s) => s.explain.some((r) => r.vector_index));
  const counts = [
    [fmt.int(run.chunk_rows_read), "chunk rows read"],
    [fmt.int(run.rows_returned), "rows returned"],
    [String(run.statements.length), run.statements.length === 1 ? "SQL statement" : "SQL statements"],
  ];
  if (usesIndex) counts.push([String(data.ef_search), "mhnsw_ef_search"]);
  return el("div", { class: "facts" },
    el("div", {},
      el("span", { class: "label" }, run.mode === "vector" ? "Path taken" : "Path"),
      el("ul", { class: "paths" }, ...items.map(([k, label]) => el("li", { class: k === run.path.key ? "is-active" : "" }, label))),
      el("p", { class: "path-note" }, run.path.note)),
    el("div", {},
      el("span", { class: "label" }, "Counts"),
      el("div", { class: "counts" }, ...counts.map(([v, l]) => el("div", { class: "count" },
        el("div", { class: "count-value" }, v), el("div", { class: "count-label" }, l))))));
}

function sqlBlock(statement) {
  const copy = el("button", { class: "ghost", type: "button" }, "Copy SQL");
  copy.addEventListener("click", () => copyText(statement.sql, copy));
  const title = statement.role === "fallback" ? "Fallback SQL" : "SQL that ran";
  return el("div", {},
    el("div", { class: "sql-head" }, el("span", { class: "label" }, `${title}, ${fmt.ms(statement.ms)}`), copy),
    el("pre", { class: "sql", tabindex: "0", "aria-label": title }, el("code", {}, highlightSql(statement.sql))),
    el("ol", { class: "params", "aria-label": "Parameters" }, ...statement.params.map((p) => el("li", {}, String(p)))));
}

function explainTable(statement) {
  const body = statement.explain.flatMap((r) => {
    const cls = r.vector_index ? "is-vector" : "";
    return [
      el("tr", { class: cls },
        el("td", {}, r.table || ""), el("td", {}, r.type || ""),
        el("td", {}, r.key || "–", r.vector_index ? "  (vector index)" : ""),
        el("td", {}, r.rows === null ? "" : String(r.rows))),
      el("tr", { class: `sub ${cls}` }, el("td", { colspan: "4" }, `id ${r.id ?? "–"} ${r.select_type || ""}${r.extra ? `; ${r.extra}` : ""}`)),
    ];
  });
  const usesIndex = statement.explain.some((r) => r.vector_index);
  return el("div", {},
    el("span", { class: "label" }, statement.role === "fallback" ? "EXPLAIN, fallback" : "EXPLAIN"),
    el("div", { class: "explain-wrap", tabindex: "0", role: "region", "aria-label": "Query plan" },
      el("table", { class: "explain" },
        el("thead", {}, el("tr", {}, ...["table", "type", "key", "rows"].map((h) => el("th", { scope: "col" }, h)))),
        el("tbody", {}, ...body))),
    el("p", { class: "explain-note" }, usesIndex
      ? "The inverted row reads chunks through idx_embedding, the HNSW vector index."
      : "No row uses idx_embedding: MariaDB computed the distance for each chunk it read."));
}

function planSection(run) {
  const plan = el("div", { class: "plan", hidden: true },
    ...run.statements.flatMap((s) => [sqlBlock(s), explainTable(s)]));
  const toggle = el("button", { class: "ghost plan-toggle", type: "button", "aria-expanded": "false" }, "Show the SQL and query plan");
  toggle.addEventListener("click", () => {
    const open = plan.hidden;
    plan.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Hide the SQL and query plan" : "Show the SQL and query plan";
    if (open && Progress.earnBadge(state.progress, "plan")) renderBadges(["plan"]);
  });
  return [toggle, plan];
}

function renderInstrument(data) {
  const compare = data.mode === "compare";
  const runs = compare ? ["vector", "keyword", "hybrid"].map((m) => data.runs[m]) : [data.runs[data.mode]];
  const pipes = [];
  const sections = runs.map((run) => {
    const pipe = pipeline(run, compare && run.mode !== "keyword");
    pipes.push(pipe);
    return el("section", { class: "run", "aria-label": MODE_NAMES[run.mode] },
      compare ? el("h3", { class: "run-title" }, MODE_NAMES[run.mode]) : null,
      pipe, pathFacts(run, data), ...planSection(run));
  });
  instrument.replaceChildren(el("div", { class: compare ? "compare-runs" : "runs" }, ...sections));
  return () => Promise.all(pipes.map((p) => p.play()));
}

// ---------- map ----------

function raysFor(data) {
  const modes = data.mode === "compare" ? ["vector", "keyword", "hybrid"] : [data.mode];
  const rays = [];
  for (const mode of modes) {
    const run = data.runs[mode];
    const top = run.results.length ? run.results[0].score : 0;
    const seen = new Set();
    for (const r of run.results) {
      if (seen.has(r.article_id)) continue;
      seen.add(r.article_id);
      rays.push({ id: r.article_id, kind: mode, text: measure(r, mode, top).short });
    }
  }
  return rays;
}

// ---------- progress ----------

function renderDiscovered(bump) {
  $("discovered-count").textContent = String(state.progress.discovered.length);
  const box = $("discovered-count").parentElement;
  if (bump && !reduced()) {
    box.classList.remove("is-bumped");
    void box.offsetWidth;
    box.classList.add("is-bumped");
  }
}

function renderExpeditions(justDone = []) {
  const done = Progress.EXPEDITIONS.filter((e) => state.progress.expeditions[e.id]).length;
  $("progress-sum").textContent = `${done} / ${Progress.EXPEDITIONS.length}`;
  $("expeditions").replaceChildren(...Progress.EXPEDITIONS.map((ex, i) => {
    const isDone = Boolean(state.progress.expeditions[ex.id]);
    let status = isDone ? "Done" : "Open";
    if (!isDone && ex.progress) {
      const [a, b] = ex.progress(state.progress);
      status = `${a} / ${b}`;
    }
    return el("li", { class: `expedition${isDone ? " is-done" : ""}${justDone.includes(ex.id) ? " just-done" : ""}` },
      el("span", { class: "num" }, String(i + 1).padStart(2, "0")),
      el("div", {}, el("h3", {}, ex.name), el("p", {}, ex.hint)),
      el("span", { class: "status" }, status));
  }));
}

function renderBadges(just = []) {
  $("badges").replaceChildren(...Progress.BADGES.map((b) => {
    const earned = Boolean(state.progress.badges[b.id]);
    return el("li", { class: `badge${earned ? " is-earned" : ""}${just.includes(b.id) ? " just-earned" : ""}`,
      title: earned ? `${b.name}: earned` : `${b.name}: not yet` },
      el("span", { class: "badge-mark", "aria-hidden": "true" }, b.mark),
      el("span", { class: "badge-name" }, b.name, el("span", { class: "visually-hidden" }, earned ? ", earned" : ", not yet")));
  }));
}

function announce(text) {
  $("announcer").textContent = "";
  setTimeout(() => { $("announcer").textContent = text; }, 50);
}

// ---------- log ----------

function renderLog() {
  $("log-empty").hidden = state.log.length > 0;
  $("log-list").replaceChildren(...state.log.map((entry) => el("li", {},
    el("button", { type: "button", title: "Run this search again", onclick: () => { fillForm(entry.params); submit(); } },
      el("span", { class: "log-id" }, String(entry.id).padStart(4, "0")),
      el("span", { class: "log-q" }, entry.params.q),
      el("span", { class: "log-meta" }, entry.meta)))));
}

function addLog(id, params, data) {
  let meta = `${params.mode}, failed`;
  if (data) {
    const runs = Object.values(data.runs);
    const ms = Math.max(...runs.map((r) => r.total_ms));
    meta = data.mode === "compare" ? `compare, ${fmt.ms(ms)}` : `${data.mode}, ${runs[0].rows_returned} rows, ${fmt.ms(ms)}`;
    if (FILTER_FIELDS.some((f) => params[f])) meta += ", filtered";
  }
  state.log.unshift({ id, params, meta });
  state.log.length = Math.min(state.log.length, 10);
  renderLog();
}

// ---------- run ----------

async function run(params, { push = true } = {}) {
  if (!params.q) {
    form.q.focus();
    form.q.setAttribute("aria-invalid", "true");
    return;
  }
  form.q.removeAttribute("aria-invalid");
  if (state.controller) state.controller.abort();
  const controller = new AbortController();
  state.controller = controller;
  const id = ++state.count;
  if (push) history.pushState(params, "", `/?${query(params)}`);
  renderLoading(params, id);
  $("submit").disabled = true;
  try {
    const data = await api(`/api/search?${query(params)}`, { signal: controller.signal });
    if (controller !== state.controller) return;
    await show(data, id, params);
  } catch (error) {
    if (error.name === "AbortError") return;
    const err = error instanceof ApiError ? error : new ApiError(0, "client_error", error.message);
    renderError(err, params, id);
    addLog(id, params, null);
  } finally {
    if (controller === state.controller) {
      $("submit").disabled = false;
      results.setAttribute("aria-busy", "false");
    }
  }
}

async function show(data, id, params) {
  const news = Progress.record(state.progress, data, { cutoff: state.cutoff });
  setLayout(data.mode === "compare");
  if (data.mode === "compare") renderCompare(data, id, news); else renderSingle(data, id, news);
  const playStrip = renderInstrument(data);
  addLog(id, params, data);
  if (matchMedia("(max-width: 1100px)").matches) $("map").scrollIntoView({ block: "start", behavior: reduced() ? "auto" : "smooth" });

  // 1. The filter dims the excluded articles. 2. The question lands and the
  // lines draw, nearest first. 3. New stars light up and pulse once.
  map.setDim(data.filter_matches);
  if (data.filter_matches) showFilterCount(data.filter_matches.length); else $("filter-count").replaceChildren();
  playStrip();
  await wait(data.filter_matches ? 220 : 0);
  const note = data.map_point ? "" : "(no vector: placed among its results)";
  await map.showSearch({ point: data.map_point, rays: raysFor(data), note });
  map.setDiscovered(state.progress.discovered);
  const fresh = new Set(news.newTitles);
  map.pulse(map.articles.filter((a) => fresh.has(a.title)).map((a) => a.id));
  renderDiscovered(news.newTitles.length > 0);
  renderExpeditions(news.newExpeditions.map((e) => e.id));
  renderBadges(news.newBadges);
  if (news.newExpeditions.length) announce(`Expedition complete: ${news.newExpeditions.map((e) => e.name).join(", ")}`);
}

function submit() {
  run(formParams());
}

// ---------- start ----------

async function loadCatalogue() {
  try {
    const [catalogue, health] = await Promise.all([api("/api/categories"), api("/api/health").catch(() => null)]);
    const s = catalogue.stats;
    state.chunks = s.chunks;
    $("corpus-meta").textContent = `${fmt.int(s.articles)} articles, ${fmt.int(s.chunks)} passages`
      + (health && health.database ? `, MariaDB ${health.database.split("-")[0]}` : "");
    const select = form.category;
    const selected = select.value;
    for (const [label, test] of [["10 or more articles", (n) => n >= 10], ["2 to 9 articles", (n) => n >= 2 && n < 10], ["One article", (n) => n < 2]]) {
      const group = el("optgroup", { label });
      for (const c of catalogue.categories.filter((c) => test(c.articles))) group.append(el("option", { value: c.name }, `${c.name} (${c.articles})`));
      select.append(group);
    }
    select.value = selected;
    $("titles").append(...catalogue.titles.map((t) => el("option", { value: t })));
    form.edited_after.min = s.first_edit.slice(0, 10);
    form.edited_after.max = s.last_edit.slice(0, 10);
  } catch (error) {
    $("corpus-meta").textContent = "Catalogue not loaded: the database did not answer.";
  }
}

async function loadMap() {
  try {
    const data = await api("/api/map");
    map.load(data.articles);
    state.total = data.articles.length;
    $("discovered-total").textContent = String(state.total);
    map.setDiscovered(state.progress.discovered);
  } catch (error) {
    $("map").append(el("p", { class: "quiet", style: "padding: 6rem 2rem 0" }, `The star map did not load: ${error.message}`));
  }
}

async function loadCutoff() {
  try {
    const findings = await api("/api/findings");
    const c = findings.unanswerable && findings.unanswerable.cutoff;
    state.cutoff = typeof c === "number" ? c : null;
  } catch (e) { state.cutoff = null; }
}

function paramsFromUrl() {
  const usp = new URLSearchParams(location.search);
  const params = {};
  for (const k of ["q", "mode", "limit", ...FILTER_FIELDS]) if (usp.get(k)) params[k] = usp.get(k);
  return params;
}

async function start() {
  setupTheme($("theme-toggle"));
  map = new StarMap($("map"), {
    onExplore: () => { if (Progress.earnBadge(state.progress, "map")) renderBadges(["map"]); },
  });
  $("zoom-in").addEventListener("click", () => { const [w, h] = map.size(); map.zoomAt(1.4, w / 2, h / 2); });
  $("zoom-out").addEventListener("click", () => { const [w, h] = map.size(); map.zoomAt(1 / 1.4, w / 2, h / 2); });
  $("zoom-reset").addEventListener("click", () => map.fitAll(true));
  renderLegend(false);
  renderDiscovered(false);
  renderExpeditions();
  renderBadges();
  renderLog();
  showModeNote();

  for (const radio of form.querySelectorAll('input[name="mode"]')) radio.addEventListener("change", showModeNote);
  for (const f of FILTER_FIELDS) {
    form[f].addEventListener("input", previewFilters);
    form[f].addEventListener("change", previewFilters);
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  form.q.addEventListener("input", growQuestion);
  form.q.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  });
  $("clear-filters").addEventListener("click", () => {
    for (const name of FILTER_FIELDS) form[name].value = "";
    form.limit.value = "10";
    previewFilters();
  });
  $("reset-progress").addEventListener("click", () => {
    if (!confirm("Reset all discoveries, expeditions and badges in this browser?")) return;
    state.progress = Progress.reset();
    map.setDiscovered([]);
    renderDiscovered(false);
    renderExpeditions();
    renderBadges();
    announce("Progress reset.");
  });
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      form.q.focus();
      form.q.select();
    }
  });
  window.addEventListener("popstate", () => {
    const params = paramsFromUrl();
    fillForm(params);
    if (params.q) run(params, { push: false }); else { map.clearSearch(); renderEmpty(); }
  });

  await Promise.all([loadMap(), loadCatalogue(), loadCutoff()]);
  const params = paramsFromUrl();
  if (params.q) {
    fillForm(params);
    run(params, { push: false });
  } else {
    renderEmpty();
  }
}

start();
