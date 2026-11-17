// The search page: observation form, catalogue of results, instrument panel.
import { api, ApiError, copyText, el, fmt, highlightSql, setupTheme, svg } from "./common.js";

const MODE_NOTES = {
  vector: "Ranks passages by cosine distance, using the HNSW vector index.",
  keyword: "InnoDB FULLTEXT only: matches words, no embeddings.",
  hybrid: "Vector and FULLTEXT rankings fused in one SQL statement (Reciprocal Rank Fusion).",
  compare: "Runs vector, keyword and hybrid for the same question and shows where they agree.",
};
const MODE_NAMES = { vector: "Vector", keyword: "Keyword (FULLTEXT)", hybrid: "Hybrid (RRF)" };
const MODE_LETTER = { vector: "V", keyword: "K", hybrid: "H" };
const VECTOR_PATHS = [
  ["fast", "Fast path"],
  ["filtered_index", "Filtered, vector index"],
  ["filtered_exact", "Filtered, exact scan"],
  ["fallback", "Exact fallback"],
];
const EXAMPLES = [
  {
    q: "Which moons may have liquid water under the ice?",
    params: { mode: "vector", category: "Moons of Jupiter" },
    why: "A category filter inside the same SQL statement. Watch which path the optimizer picks.",
  },
  {
    q: "Which satellite sprays water vapour into space from cracks near its bottom?",
    params: { mode: "hybrid" },
    why: "Reworded on purpose. Hybrid adds FULLTEXT to the vector ranking; compare the ranks it reports.",
  },
  {
    q: "Where is the tallest volcano on any planet, at about 22 km high?",
    params: { mode: "compare", min_words: "5000" },
    why: "All three methods side by side, on long articles only. Shared passages are marked.",
  },
];
const FILTER_FIELDS = ["category", "min_words", "edited_after", "linked_from"];
const STOP = new Set(("the a an and or of to in on at by for from with without into onto under over is are was were be been " +
  "being has have had do does did which what who whom whose where when why how that this these those it its as " +
  "than then there their them they can could may might will would should about any some most more very only also " +
  "our your his her one two first").split(" "));
// The distance scale runs from FAR (left) to NEAR (right): almost every
// best passage in our evaluation lies in between, so differences show.
const FAR = 0.55;
const NEAR = 0.15;
const closeness = (d) => (FAR - d) / (FAR - NEAR);

const state = {
  count: 0,
  log: [],
  controller: null,
  cutoff: null,
  current: null,
};

const $ = (id) => document.getElementById(id);
const form = $("search-form");
const results = $("results");
const panelBody = $("panel-body");
const observatory = $("observatory");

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
  const mode = params.mode || "vector";
  for (const radio of form.querySelectorAll('input[name="mode"]')) radio.checked = radio.value === mode;
  for (const name of FILTER_FIELDS) form[name].value = params[name] || "";
  form.limit.value = params.limit || "10";
  showModeNote();
}

function showModeNote() {
  $("method-note").textContent = MODE_NOTES[form.querySelector('input[name="mode"]:checked').value];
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
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`\\b(?:${escaped.join("|")})[a-z]*`, "gi");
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

function scaleSvg(fraction, { width = 132, cutoff = null, label } = {}) {
  const h = 16;
  const x = Math.max(0, Math.min(1, fraction)) * width;
  const ticks = [];
  const steps = Math.round((FAR - NEAR) / 0.05);
  for (let i = 0; i <= steps; i++) {
    const tx = Math.round((i / steps) * (width - 1)) + 0.5;
    ticks.push(svg("line", { class: "scale-tick", x1: tx, x2: tx, y1: i % 2 === 1 ? 9 : 11, y2: 14 }));
  }
  const parts = [
    svg("line", { class: "scale-track", x1: 0, x2: width, y1: 14.5, y2: 14.5 }),
    ...ticks,
    svg("rect", { class: "scale-bar", x: 0, y: 4, width: Math.max(1, x), height: 4 }),
  ];
  if (cutoff !== null) {
    const cx = closeness(cutoff) * width;
    parts.push(svg("path", { class: "scale-cutoff", d: `M${cx - 3.5},0 L${cx + 3.5},0 L${cx},4.5 Z` }));
  }
  return svg("svg", { width, height: h, viewBox: `0 0 ${width} ${h}`, role: "img", "aria-label": label }, ...parts);
}

function measureFor(result, mode, top) {
  if (mode === "vector") {
    const d = result.distance;
    return {
      value: d.toFixed(4),
      label: "cosine distance",
      graphic: scaleSvg(closeness(d), { cutoff: state.cutoff, label: `distance ${d.toFixed(3)}; a longer bar is closer` }),
    };
  }
  if (mode === "keyword") {
    const s = result.score;
    return {
      value: s.toFixed(2),
      label: "FULLTEXT score, bar relative to § 1",
      graphic: scaleSvg(top ? s / top : 0, { label: `score ${s.toFixed(2)}` }),
    };
  }
  const rank = (r) => (r ? `#${r}` : "none");
  return {
    value: result.rrf_score.toFixed(4),
    label: `RRF; vector ${rank(result.vector_rank)}, keyword ${rank(result.keyword_rank)}`,
    graphic: scaleSvg(result.rrf_score / (2 / 61), { label: `RRF score ${result.rrf_score.toFixed(4)} of at most ${(2 / 61).toFixed(4)}` }),
  };
}

// ---------- states ----------

function setLayout(compare) {
  observatory.classList.toggle("is-compare", Boolean(compare));
}

function renderEmpty() {
  setLayout(false);
  const list = el("ol", { class: "examples" });
  EXAMPLES.forEach((ex, i) => {
    const params = { q: ex.q, ...ex.params };
    list.append(el("li", {},
      el("button", { class: "example", type: "button", onclick: () => { fillForm(params); submit(); } },
        el("span", { class: "entry-num" }, `§ ${i + 1}`),
        el("span", { class: "example-q" }, ex.q),
        el("span", { class: "example-why" }, ex.why),
        el("span", { class: "example-set" }, describeSettings(params)))));
  });
  results.replaceChildren(el("div", { class: "state" },
    el("p", { class: "obs-id" }, "No observation yet"),
    el("h2", {}, "Ask the catalogue a question."),
    el("p", {}, "Each search embeds your question, then MariaDB ranks 10,417 passages from Wikipedia's astronomy articles in a single SQL statement. Start with one of these:"
      .replace("10,417", state.chunks ? fmt.int(state.chunks) : "the")),
    list));
}

function renderLoading(params, id) {
  setLayout(params.mode === "compare");
  results.setAttribute("aria-busy", "true");
  const steps = params.mode === "keyword"
    ? "Sending one FULLTEXT query to MariaDB."
    : params.mode === "compare"
      ? "Embedding the question, then running vector, keyword and hybrid SQL."
      : "Embedding the question, then running one SQL statement.";
  results.replaceChildren(el("header", { class: "obs-head" },
    el("p", { class: "obs-id" }, fmt.obs(id)),
    el("h2", { class: "obs-question" }, params.q),
    el("p", { class: "obs-summary" }, steps),
    el("div", { class: "loading-line", role: "progressbar", "aria-label": "Searching" })));
  panelBody.replaceChildren(el("p", { class: "panel-empty" }, "Measuring…"));
}

const ERROR_TITLES = {
  rate_limited: "Too many searches in a short time.",
  invalid_input: "This search cannot run.",
  timeout: "The search took too long.",
  database_unavailable: "MariaDB did not answer.",
  offline: "The app server did not answer.",
};
const ERROR_HELP = {
  timeout: "Try fewer results, or a filter that matches fewer articles.",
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
    el("p", {}, el("button", { class: "text-button", type: "button", onclick: () => { fillForm(params); submit(); } }, "Search again"))));
  panelBody.replaceChildren(el("p", { class: "panel-empty" }, "Nothing was measured for this search."));
}

// ---------- results ----------

function summaryLine(data, run) {
  const n = run.rows_returned;
  const rows = `${n} ${n === 1 ? "passage" : "passages"}`;
  return [
    el("strong", {}, rows), ` by ${MODE_NAMES[run.mode].toLowerCase()} search, `,
    el("strong", {}, run.path.label.toLowerCase()), `, ${fmt.ms(run.total_ms)} in all.`,
    n < data.limit ? ` Fewer than the ${data.limit} asked for: no more passages match the filters.` : "",
  ];
}

function renderSingle(data, id) {
  const run = data.runs[data.mode];
  const terms = keyTerms(data.question);
  const head = el("header", { class: "obs-head" },
    el("p", { class: "obs-id" }, fmt.obs(id)),
    el("h2", { class: "obs-question" }, data.question),
    el("p", { class: "obs-summary" }, ...summaryLine(data, run)));

  if (data.mode === "vector" && state.cutoff !== null) {
    head.append(el("p", { class: "scale-key" },
      scaleSvg(closeness(state.cutoff), { cutoff: state.cutoff, label: "scale key" }),
      el("span", {}, `Longer bar = closer passage. The scale runs from distance ${FAR} at the left to ${NEAR} at the right, in steps of 0.05. `
        + `In our evaluation, every answerable question's best passage was closer than the mark (${state.cutoff.toFixed(3)}).`)));
  }

  if (!run.results.length) {
    results.replaceChildren(head, el("div", { class: "state" },
      el("h2", {}, "No passage matches these filters."),
      el("p", {}, "The filters left no article to search. Check the spelling of the article title, or remove a filter.")));
    return;
  }
  const top = run.results[0].score;
  const list = el("ol", { class: "catalogue" });
  for (const r of run.results) {
    const m = measureFor(r, data.mode, top);
    list.append(el("li", { class: "entry" },
      el("div", { class: "entry-num" }, `§ ${r.rank}`),
      el("div", {},
        el("h3", { class: "entry-title" }, el("a", { href: r.url, rel: "noopener", target: "_blank" }, r.title)),
        el("p", { class: "entry-loc" }, `chunk ${r.chunk_index}, row id ${r.chunk_id}`),
        passageWithToggle(r.content, terms)),
      el("div", { class: "measure" },
        el("div", { class: "measure-value" }, m.value),
        m.graphic,
        el("div", { class: "measure-label" }, m.label))));
  }
  results.replaceChildren(head, list);
}

function passageWithToggle(text, terms) {
  const p = el("p", { class: "passage is-clamped" }, markedText(text, terms));
  const button = el("button", { class: "text-button expand", type: "button", "aria-expanded": "false" }, "Show the whole passage");
  button.addEventListener("click", () => {
    const open = p.classList.toggle("is-clamped") === false;
    button.setAttribute("aria-expanded", String(open));
    button.textContent = open ? "Show less" : "Show the whole passage";
  });
  return [p, button];
}

function overlapSummary(data) {
  const sets = Object.values(data.overlap);
  const key = (modes) => modes.slice().sort().join("+");
  const count = (...modes) => sets.filter((m) => key(m) === key(modes)).length;
  return `Same passage in all three lists: ${count("vector", "keyword", "hybrid")}. `
    + `Vector and hybrid only: ${count("vector", "hybrid")}. `
    + `Keyword and hybrid only: ${count("keyword", "hybrid")}. `
    + `Vector and keyword only: ${count("vector", "keyword")}.`;
}

function linkChunks(chunkId, on) {
  for (const node of results.querySelectorAll(`[data-chunk="${chunkId}"]`)) node.classList.toggle("is-linked", on);
}

function renderCompare(data, id) {
  const terms = keyTerms(data.question);
  const cols = el("div", { class: "compare" });
  for (const mode of ["vector", "keyword", "hybrid"]) {
    const run = data.runs[mode];
    const top = run.results.length ? run.results[0].score : 0;
    const list = el("ol", {});
    for (const r of run.results) {
      const found = data.overlap[String(r.chunk_id)] || [mode];
      const m = measureFor(r, mode, top);
      const item = el("li", { class: "c-entry", "data-chunk": r.chunk_id, tabindex: "0",
        "aria-label": `${r.title}, found by ${found.join(", ")}` },
        el("div", { class: "c-entry-head" },
          el("span", { class: "entry-num" }, `§ ${r.rank}`),
          el("span", { class: "c-entry-title" }, el("a", { href: r.url, rel: "noopener", target: "_blank", tabindex: "-1" }, r.title)),
          el("span", { class: "found-in", title: `Found by: ${found.join(", ")}` },
            ...["vector", "keyword", "hybrid"].map((f) => el("span", { class: found.includes(f) ? "on" : "" }, MODE_LETTER[f])))),
        el("p", { class: "c-passage" }, markedText(r.content, terms)),
        el("div", { class: "c-foot" }, el("span", { class: "c-value" }, `${m.value} ${m.label.split(",")[0].split(";")[0]}`), m.graphic));
      for (const [type, on] of [["mouseenter", true], ["mouseleave", false], ["focus", true], ["blur", false]]) {
        item.addEventListener(type, () => linkChunks(r.chunk_id, on));
      }
      list.append(item);
    }
    cols.append(el("section", { class: "compare-col", "aria-label": MODE_NAMES[mode] },
      el("h3", {}, MODE_NAMES[mode]),
      el("p", { class: "compare-meta" }, `${run.path.label.toLowerCase()}, ${fmt.ms(run.total_ms)}, ${run.rows_returned} rows`),
      run.results.length ? list : el("p", { class: "panel-empty" }, "No passage.")));
  }
  results.replaceChildren(
    el("header", { class: "obs-head" },
      el("p", { class: "obs-id" }, fmt.obs(id)),
      el("h2", { class: "obs-question" }, data.question),
      el("p", { class: "obs-summary" }, "Three methods, one question. Hover or focus a passage to find it in the other lists. ",
        el("span", { class: "found-in", "aria-hidden": "true" }, el("span", { class: "on" }, "V"), el("span", { class: "on" }, "K"), el("span", { class: "on" }, "H")),
        " marks the lists that contain it.")),
    el("p", { class: "compare-summary" }, overlapSummary(data)),
    cols);
}

// ---------- instrument panel ----------

function pathList(run) {
  const list = el("ul", { class: "paths" });
  const items = run.mode === "vector" ? VECTOR_PATHS : [[run.path.key, run.path.label]];
  for (const [key, label] of items) {
    list.append(el("li", { class: key === run.path.key ? "is-active" : "", "aria-current": key === run.path.key ? "true" : null }, label));
  }
  return el("div", { class: "panel-section" },
    el("span", { class: "label" }, run.mode === "vector" ? "Path taken" : "Path"),
    list,
    el("p", { class: "path-note" }, run.path.note));
}

function stages(run, shared) {
  const out = [];
  if (run.embed_ms > 0) {
    out.push({ cls: "seg-embed", name: shared ? "Embed question (shared by vector and hybrid)" : "Embed question (bge-small, CPU)", ms: run.embed_ms });
  }
  for (const s of run.statements) {
    if (s.role === "fallback") {
      out.push({ cls: "seg-fallback", name: "Exact fallback (IGNORE INDEX)", ms: s.ms });
      continue;
    }
    if (s.server) {
      out.push({ cls: "seg-lookup", name: run.path.lookup_label, ms: s.server.lookup_ms });
      out.push({ cls: "seg-join", name: "Filters and join", ms: s.server.filters_join_ms });
      out.push({ cls: "seg-rest", name: "Network and row transfer", ms: Math.max(0, s.ms - s.server.total_ms) });
    } else {
      out.push({ cls: "seg-lookup", name: "SQL statement", ms: s.ms });
    }
  }
  return out;
}

function pipeline(run, shared, animate) {
  const parts = stages(run, shared);
  const sum = parts.reduce((a, p) => a + p.ms, 0) || 1;
  const strip = el("div", { class: `strip${animate ? " is-new" : ""}`, role: "img",
    "aria-label": parts.map((p) => `${p.name} ${fmt.ms(p.ms)}`).join("; ") });
  parts.forEach((p, i) => {
    const seg = el("div", { class: `strip-seg ${p.cls}`, title: `${p.name}: ${fmt.ms(p.ms)}` });
    seg.style.width = `${(p.ms / sum) * 100}%`;
    seg.style.animationDelay = `${i * 110}ms`;
    strip.append(seg);
  });
  const dl = el("dl", { class: "stages" });
  for (const p of parts) {
    dl.append(el("dt", {}, el("span", { class: `stage-key ${p.cls}`, "aria-hidden": "true" }), el("span", { class: "stage-name" }, p.name)),
      el("dd", {}, fmt.ms(p.ms)));
  }
  dl.append(el("dt", {}, el("span", {}), el("span", { class: "stage-name total" }, "Total, embed + SQL")),
    el("dd", { class: "total" }, fmt.ms(run.total_ms)));
  const analysed = run.statements.some((s) => s.server);
  return el("div", { class: "panel-section" },
    el("span", { class: "label" }, "Pipeline, measured"),
    strip, dl,
    el("p", { class: "strip-note" }, analysed
      ? "The split inside MariaDB comes from ANALYZE FORMAT=JSON, a second run of the same statement. The total is the run that produced the results."
      : "Times are measured around each statement."));
}

function counts(run, data) {
  const usesIndex = run.statements.some((s) => s.explain.some((r) => r.vector_index));
  const items = [
    [fmt.int(run.chunk_rows_read), "chunk rows read"],
    [fmt.int(run.rows_returned), "rows returned"],
    [String(run.statements.length), run.statements.length === 1 ? "statement" : "statements"],
  ];
  if (usesIndex) items.push([String(data.ef_search), "mhnsw_ef_search"]);
  return el("div", { class: "panel-section" },
    el("span", { class: "label" }, "Counts"),
    el("div", { class: "counts" }, ...items.map(([v, l]) => el("div", { class: "count" },
      el("div", { class: "count-value" }, v), el("div", { class: "count-label" }, l)))));
}

function sqlBlock(statement) {
  const copy = el("button", { class: "copy", type: "button" }, "Copy SQL");
  copy.addEventListener("click", () => copyText(statement.sql, copy));
  const title = statement.role === "fallback" ? "Fallback SQL" : "SQL that ran";
  return el("div", { class: "panel-section" },
    el("div", { class: "sql-head" }, el("span", { class: "label" }, `${title}, ${fmt.ms(statement.ms)}`), copy),
    el("pre", { class: "sql", tabindex: "0", "aria-label": title }, el("code", {}, highlightSql(statement.sql))),
    el("ol", { class: "params", "aria-label": "Parameters" }, ...statement.params.map((p) => el("li", {}, String(p)))));
}

function explainTable(statement) {
  const head = ["table", "type", "key", "rows"];
  const body = statement.explain.flatMap((r) => {
    const cls = r.vector_index ? "is-vector" : "";
    return [
      el("tr", { class: `main ${cls}` },
        el("td", {}, r.table || ""), el("td", {}, r.type || ""),
        el("td", {}, r.key || "–", r.vector_index ? el("span", { class: "tag" }, "  vector index") : null),
        el("td", {}, r.rows === null ? "" : String(r.rows))),
      el("tr", { class: `sub ${cls}` },
        el("td", { colspan: "4" }, `id ${r.id ?? "–"} ${r.select_type || ""}${r.extra ? `; ${r.extra}` : ""}`)),
    ];
  });
  const usesIndex = statement.explain.some((r) => r.vector_index);
  return el("div", { class: "panel-section" },
    el("span", { class: "label" }, statement.role === "fallback" ? "EXPLAIN, fallback" : "EXPLAIN"),
    el("div", { class: "explain-wrap", tabindex: "0", role: "region", "aria-label": "Query plan" },
      el("table", { class: "explain" },
        el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { scope: "col" }, h)))),
        el("tbody", {}, ...body))),
    el("p", { class: "strip-note" }, usesIndex
      ? "The marked row reads chunks through idx_embedding, the HNSW vector index."
      : "No row uses idx_embedding: MariaDB computed the distance for each chunk it read."));
}

function renderRun(run, data, { compare, animate }) {
  const section = el("section", { class: "run", "aria-label": MODE_NAMES[run.mode] });
  if (compare) section.append(el("h3", { class: "run-title" }, MODE_NAMES[run.mode]));
  section.append(pathList(run), pipeline(run, compare && run.mode !== "keyword", animate), counts(run, data));
  const detail = run.statements.flatMap((s) => [sqlBlock(s), explainTable(s)]);
  if (compare) {
    section.append(el("details", { class: "more" }, el("summary", {}, "SQL and EXPLAIN"), ...detail));
  } else {
    section.append(...detail);
  }
  return section;
}

function renderPanel(data) {
  const compare = data.mode === "compare";
  const runs = compare ? ["vector", "keyword", "hybrid"].map((m) => data.runs[m]) : [data.runs[data.mode]];
  const wrap = el("div", { class: compare ? "runs-compare" : "" });
  for (const run of runs) wrap.append(renderRun(run, data, { compare, animate: true }));
  panelBody.replaceChildren(wrap);
}

// ---------- log ----------

function renderLog() {
  const list = $("log-list");
  $("log-empty").hidden = state.log.length > 0;
  list.replaceChildren(...state.log.map((entry) => el("li", {},
    el("button", { type: "button", title: "Run this search again", onclick: () => { fillForm(entry.params); submit(); } },
      el("span", { class: "log-id" }, fmt.obs(entry.id).replace("OBS ", "")),
      el("span", { class: "log-q" }, entry.params.q),
      el("span", { class: "log-meta" }, entry.meta)))));
}

function addLog(id, params, data) {
  let meta;
  if (data) {
    const runs = Object.values(data.runs);
    const ms = Math.max(...runs.map((r) => r.total_ms));
    meta = data.mode === "compare" ? `compare, ${fmt.ms(ms)}` : `${data.mode}, ${runs[0].rows_returned} rows, ${fmt.ms(ms)}`;
    if (FILTER_FIELDS.some((f) => params[f])) meta += ", filtered";
  } else {
    meta = `${params.mode}, failed`;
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
    state.current = data;
    setLayout(data.mode === "compare");
    if (data.mode === "compare") renderCompare(data, id); else renderSingle(data, id);
    renderPanel(data);
    addLog(id, params, data);
    if (matchMedia("(max-width: 760px)").matches) results.scrollIntoView({ block: "start" });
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

function submit() {
  run(formParams());
}

// ---------- start ----------

async function loadCatalogue() {
  try {
    const [catalogue, health] = await Promise.all([api("/api/categories"), api("/api/health").catch(() => null)]);
    const s = catalogue.stats;
    state.chunks = s.chunks;
    $("corpus-meta").textContent = `${fmt.int(s.articles)} articles and ${fmt.int(s.chunks)} chunks`
      + (health && health.database ? ` in MariaDB ${health.database.split("-")[0]}` : "");
    const select = form.category;
    const selected = select.value;
    const groups = [["Broad, 10 or more articles", (n) => n >= 10], ["2 to 9 articles", (n) => n >= 2 && n < 10], ["One article", (n) => n < 2]];
    for (const [label, test] of groups) {
      const group = el("optgroup", { label });
      for (const c of catalogue.categories.filter((c) => test(c.articles))) {
        group.append(el("option", { value: c.name }, `${c.name} (${c.articles})`));
      }
      select.append(group);
    }
    select.value = selected;
    $("titles").append(...catalogue.titles.map((t) => el("option", { value: t })));
    form.edited_after.min = s.first_edit.slice(0, 10);
    form.edited_after.max = s.last_edit.slice(0, 10);
    form.min_words.max = String(s.max_words);
  } catch (error) {
    $("corpus-meta").textContent = "Catalogue not loaded: the database did not answer.";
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
  showModeNote();
  for (const radio of form.querySelectorAll('input[name="mode"]')) radio.addEventListener("change", showModeNote);
  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  form.q.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  });
  $("clear-filters").addEventListener("click", () => {
    for (const name of FILTER_FIELDS) form[name].value = "";
    form.limit.value = "10";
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
    if (params.q) run(params, { push: false }); else renderEmpty();
  });

  await Promise.all([loadCatalogue(), loadCutoff()]);
  const params = paramsFromUrl();
  if (params.q) {
    fillForm(params);
    run(params, { push: false });
  } else {
    renderEmpty();
  }
}

start();
