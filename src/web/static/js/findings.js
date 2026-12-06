// The findings page. Every number comes from /api/findings, which reads
// the CSV and JSON files in results/. Nothing here is typed in by hand.
import { api, el, fmt, setupTheme, svg } from "./common.js";
import * as Store from "./app/store.js";

const REPO = "https://github.com/nlakew-create/mariadb-hackathon-2026/blob/main/";
const README = `${REPO}README.md`;
const GROUP_NAMES = {
  answerable: "All answerable", named: "Named", unnamed: "Unnamed", reworded: "Reworded",
  cross_article: "Cross-article", filtered: "Filtered",
};
const SERIES = [
  { key: "vector_hnsw", name: "Vector (HNSW)", cls: "m-vector", shape: "circle" },
  { key: "hybrid_rrf", name: "Hybrid (RRF)", cls: "m-hybrid", shape: "diamond" },
  { key: "fulltext", name: "FULLTEXT", cls: "m-keyword", shape: "circle" },
];

const fileLink = (path) => el("a", { href: REPO + path, rel: "noopener" }, path);
const source = (...paths) => el("p", { class: "source" }, "Source: ",
  ...paths.flatMap((p, i) => (i ? [", ", fileLink(p)] : [fileLink(p)])));
const pct = (v) => `${Math.round(v * 1000) / 10}%`;

// ---------- small chart kit ----------

function marker(shape, cls, x, y, r = 5) {
  if (shape === "diamond") {
    const d = r * 1.25;
    return svg("path", { class: cls, d: `M${x},${y - d} L${x + d},${y} L${x},${y + d} L${x - d},${y} Z` });
  }
  return svg("circle", { class: cls, cx: x, cy: y, r });
}

function legend(series) {
  return el("ul", { class: "legend" }, ...series.map((s) => el("li", {},
    svg("svg", { width: 14, height: 14, viewBox: "0 0 14 14", "aria-hidden": "true", class: "chart" }, marker(s.shape, s.cls, 7, 7, 5)),
    s.name)));
}

function dotPlot({ rows, series, width, domain = [0, 1], ticks = [0, 0.25, 0.5, 0.75, 1], label }) {
  const left = width < 420 ? 112 : 150;
  const right = 16;
  const top = 22;
  const rowH = 30;
  const height = top + rows.length * rowH + 8;
  const x = (v) => left + ((v - domain[0]) / (domain[1] - domain[0])) * (width - left - right);
  const parts = [];
  for (const t of ticks) {
    parts.push(svg("line", { class: "grid", x1: x(t), x2: x(t), y1: top - 4, y2: height - 4 }));
    parts.push(svg("text", { class: "t-mono", x: x(t), y: 12, "text-anchor": "middle", text: String(t) }));
  }
  rows.forEach((row, i) => {
    const y = top + i * rowH + rowH / 2;
    parts.push(svg("text", { x: 0, y: y + 4, text: row.label, class: row.strong ? "" : "t-small" }));
    const vals = series.map((s) => row.values[s.key]).filter((v) => v !== undefined && v !== null);
    if (vals.length > 1) parts.push(svg("line", { class: "link", x1: x(Math.min(...vals)), x2: x(Math.max(...vals)), y1: y, y2: y }));
    // Equal values would hide each other: stack them a little.
    const seen = new Map();
    for (const s of series) {
      const v = row.values[s.key];
      if (v === undefined || v === null) continue;
      const k = v.toFixed(4);
      seen.set(k, (seen.get(k) || []).concat(s.key));
    }
    for (const s of [...series].reverse()) {
      const v = row.values[s.key];
      if (v === undefined || v === null) continue;
      const same = seen.get(v.toFixed(4));
      const dy = same.length > 1 ? (same.indexOf(s.key) - (same.length - 1) / 2) * 7 : 0;
      const m = marker(s.shape, s.cls, x(v), y + dy);
      m.append(svg("title", { text: `${row.label}, ${s.name}: ${v.toFixed(2)}` }));
      parts.push(m);
    }
  });
  return svg("svg", { class: "chart", width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label }, ...parts);
}

function latencyChart(rows, width) {
  const left = width < 420 ? 150 : 210;
  const right = 110;
  const top = 8;
  const rowH = 30;
  const height = top + rows.length * rowH + 26;
  const max = Math.max(...rows.map((r) => r.p95_ms)) * 1.05;
  const x = (v) => left + (v / max) * (width - left - right);
  const parts = [];
  const step = max > 20 ? 5 : 2;
  for (let t = 0; t <= max; t += step) {
    parts.push(svg("line", { class: "grid", x1: x(t), x2: x(t), y1: top, y2: height - 22 }));
    parts.push(svg("text", { class: "t-mono", x: x(t), y: height - 6, "text-anchor": "middle", text: `${t}` }));
  }
  parts.push(svg("text", { class: "t-small", x: width - right + 8, y: height - 6, text: "ms" }));
  rows.forEach((r, i) => {
    const y = top + i * rowH + rowH / 2;
    parts.push(svg("text", { x: 0, y: y + 4, class: "t-small", text: r.stage.replace("database: ", "MariaDB, ") }));
    parts.push(svg("line", { class: "whisker", x1: x(r.median_ms), x2: x(r.p95_ms), y1: y, y2: y }));
    const [shape, cls] = /fulltext/.test(r.stage) ? ["circle", "m-keyword"] : /hybrid/.test(r.stage) ? ["diamond", "m-hybrid"]
      : /vector/.test(r.stage) ? ["circle", "m-vector"] : ["circle", "m-old"];
    parts.push(marker(shape, cls, x(r.median_ms), y, 5));
    parts.push(svg("text", { class: "t-mono", x: x(r.p95_ms) + 8, y: y + 4, text: `${fmt.dec(r.median_ms, 1)} / ${fmt.dec(r.p95_ms, 1)}` }));
  });
  return svg("svg", { class: "chart", width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": "Latency per stage: median dot, line to p95" }, ...parts);
}

function stripChart(u, width) {
  const left = width < 420 ? 110 : 150;
  const right = 16;
  const all = [...u.points.answerable, ...u.points.unanswerable].map((p) => p.distance);
  const lo = Math.floor(Math.min(...all) * 20) / 20;
  const hi = Math.ceil(Math.max(...all) * 20) / 20;
  const height = 120;
  const x = (v) => left + ((v - lo) / (hi - lo)) * (width - left - right);
  const parts = [];
  for (let t = lo; t <= hi + 1e-9; t += 0.05) {
    parts.push(svg("line", { class: "grid", x1: x(t), x2: x(t), y1: 18, y2: height - 22 }));
    parts.push(svg("text", { class: "t-mono", x: x(t), y: height - 6, "text-anchor": "middle", text: t.toFixed(2) }));
  }
  const rows = [["answerable", "m-vector", 46], ["unanswerable", "m-old", 80]];
  for (const [key, cls, y] of rows) {
    parts.push(svg("text", { x: 0, y: y + 4, class: "t-small", text: `${key} (${u.points[key].length})` }));
    u.points[key].forEach((p, j) => {
      const m = marker("circle", cls, x(p.distance), y + ((j % 5) - 2) * 3.2, 4);
      m.append(svg("title", { text: `${p.id}: ${p.distance.toFixed(3)}` }));
      parts.push(m);
    });
  }
  if (u.cutoff !== null) {
    parts.push(svg("line", { class: "guide", x1: x(u.cutoff), x2: x(u.cutoff), y1: 14, y2: height - 22 }));
    const onLeft = x(u.cutoff) > width * 0.6;
    parts.push(svg("text", { class: "t-small", x: x(u.cutoff) + (onLeft ? -6 : 6), y: 11, "text-anchor": onLeft ? "end" : "start",
      text: `cut-off ${u.cutoff.toFixed(3)}` }));
  }
  return svg("svg", { class: "chart", width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": "Distance of the best passage for answerable and unanswerable questions" }, ...parts);
}

function lineChart({ curves, chosenM, chosenEf, key, width, yLabel, log = false, yTicks }) {
  const left = 44;
  const right = 46;
  const top = 10;
  const height = 230;
  const bottom = 30;
  const efs = [...new Set(curves.map((c) => c.ef_search))].sort((a, b) => a - b);
  const vals = curves.flatMap((c) => [c[key], c.recall_min ?? c[key]]).filter((v) => key === "recall" || v > 0);
  const lo = log ? Math.min(...vals) * 0.9 : Math.floor(Math.min(...vals) * 20) / 20;
  const hi = log ? Math.max(...vals) * 1.1 : 1;
  const f = log ? Math.log : (v) => v;
  const x = (ef) => left + (Math.log2(ef) - Math.log2(efs[0])) / (Math.log2(efs[efs.length - 1]) - Math.log2(efs[0])) * (width - left - right);
  const y = (v) => top + (1 - (f(v) - f(lo)) / (f(hi) - f(lo))) * (height - top - bottom);
  const parts = [];
  const ticks = yTicks || [lo, (lo + hi) / 2, hi];
  for (const t of ticks) {
    if (t < lo || t > hi) continue;
    parts.push(svg("line", { class: "grid", x1: left, x2: width - right, y1: y(t), y2: y(t) }));
    parts.push(svg("text", { class: "t-mono", x: left - 6, y: y(t) + 3.5, "text-anchor": "end", text: log ? `${t}` : t.toFixed(2) }));
  }
  for (const ef of efs) {
    parts.push(svg("text", { class: "t-mono", x: x(ef), y: height - 12, "text-anchor": "middle", text: String(ef) }));
  }
  parts.push(svg("text", { class: "t-small", x: width - right, y: height, "text-anchor": "end", text: "mhnsw_ef_search" }));
  parts.push(svg("text", { class: "t-small", x: left, y: top - 2 + 0, text: "" }));
  const ms = [...new Set(curves.map((c) => c.M))].sort((a, b) => a - b);
  // End labels, pushed apart so they do not overlap.
  const labels = ms.map((m) => {
    const pts = curves.filter((c) => c.M === m).sort((a, b) => a.ef_search - b.ef_search);
    const last = pts[pts.length - 1];
    return { m, x: x(last.ef_search) + 6, y: y(last[key]) + 3.5 };
  }).sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + 12);
  for (const l of labels) {
    parts.push(svg("text", { class: `t-mono${l.m === chosenM ? " chosen-label" : ""}`, x: l.x, y: l.y, text: `M=${l.m}` }));
  }
  for (const m of ms) {
    const pts = curves.filter((c) => c.M === m).sort((a, b) => a.ef_search - b.ef_search);
    const chosen = m === chosenM ? " is-chosen" : "";
    if (key === "recall") {
      const band = pts.map((p) => `${x(p.ef_search)},${y(p.recall_max)}`).concat(
        pts.slice().reverse().map((p) => `${x(p.ef_search)},${y(p.recall_min)}`));
      parts.push(svg("polygon", { class: `band${chosen}`, points: band.join(" ") }));
    }
    parts.push(svg("polyline", { class: `line d-${m}${chosen}`, points: pts.map((p) => `${x(p.ef_search)},${y(p[key])}`).join(" ") }));
    if (m === chosenM) {
      const p = pts.find((q) => q.ef_search === chosenEf);
      if (p) parts.push(svg("circle", { class: "m-vector", cx: x(p.ef_search), cy: y(p[key]), r: 4.5 }));
    }
  }
  return svg("svg", { class: "chart", width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": yLabel }, ...parts);
}

// ---------- sections ----------

function plate(id, num, title, caption, ...body) {
  return el("section", { class: "plate", id, "aria-labelledby": `${id}-title` },
    el("header", { class: "plate-head" },
      el("span", { class: "plate-num" }, num),
      el("h2", { class: "plate-title", id: `${id}-title` }, title),
      caption ? el("p", { class: "plate-caption" }, caption) : null),
    el("div", { class: "plate-body" }, ...body));
}

function headlineTable(d) {
  const groups = Object.fromEntries(d.quality.groups.map((g) => [g.group, g]));
  const ans = groups.answerable;
  const ci = (method, metric) => (d.confidence || []).find((c) => c.method === method && c.metric === metric);
  const rows = [];
  const hit = (k) => ans[k]["chunk_hit@5"];
  const vci = ci("vector_hnsw", "chunk_hit@5");
  rows.push([`Answer passage in the top 5, ${ans.questions} answerable questions`,
    [el("span", {}, fmt.dec(hit("vector_hnsw"))), el("small", {}, ` vector`)],
    `Hybrid ${fmt.dec(hit("hybrid_rrf"))}, FULLTEXT alone ${fmt.dec(hit("fulltext"))}.` + (vci ? ` Vector 95% interval ${fmt.dec(vci.low)} to ${fmt.dec(vci.high)}.` : ""),
    "results/eval_summary.csv"]);
  const diff = ci("hybrid_rrf - vector_hnsw", "chunk_hit@5");
  if (diff) {
    rows.push(["Hybrid minus vector, top 5",
      [el("span", {}, `${diff.value >= 0 ? "+" : ""}${fmt.dec(diff.value, 3)}`)],
      `95% interval ${fmt.dec(diff.low, 3)} to +${fmt.dec(diff.high, 3)}: the difference is within the noise of ${ans.questions} questions.`,
      "results/eval_confidence.csv"]);
  }
  const env = d.environment;
  if (env["ann_recall@10_all_questions"]) {
    rows.push(["HNSW index vs exact search, recall@10",
      [el("span", {}, fmt.dec(env["ann_recall@10_all_questions"], 3))],
      `Over all questions, at mhnsw_ef_search ${env.mhnsw_variables?.mhnsw_ef_search}.`, "results/environment.json"]);
  }
  const lat = Object.fromEntries((d.latency || []).map((r) => [r.stage, r]));
  const hnsw = lat["database: vector_hnsw"];
  const exact = lat["database: vector_exact"];
  if (hnsw && exact) {
    rows.push(["Database time per vector search, median / p95",
      [el("span", {}, `${fmt.dec(hnsw.median_ms, 1)} / ${fmt.dec(hnsw.p95_ms, 1)}`), el("small", {}, " ms")],
      `Exact scan without the index: ${fmt.dec(exact.median_ms, 1)} / ${fmt.dec(exact.p95_ms, 1)} ms.`, "results/latency_summary.csv"]);
  }
  if (d.quality.filter_lift) {
    const f = d.quality.filter_lift;
    rows.push([`SQL filters, on the ${f.questions} filtered questions`,
      [el("span", {}, `${fmt.dec(f.without)} → ${fmt.dec(f.with)}`)],
      "Answer passage in the top 5, without and with the question's filter, in the same SQL statement.",
      "results/eval_summary.csv"]);
  }
  const model = (m, g) => (d.models || []).find((r) => r.model === m && r.group === g);
  if (model("minilm", "answerable") && model("bge", "answerable")) {
    rows.push(["Embedding model: all-MiniLM-L6-v2 → bge-small-en-v1.5",
      [el("span", {}, `${fmt.dec(model("minilm", "answerable")["chunk_hit@5"])} → ${fmt.dec(model("bge", "answerable")["chunk_hit@5"])}`)],
      `Same chunks, same index. Reworded questions: ${fmt.dec(model("minilm", "reworded")["chunk_hit@5"])} → ${fmt.dec(model("bge", "reworded")["chunk_hit@5"])}.`,
      "results/model_comparison.csv"]);
  }
  const fast = (list, form) => (list || []).find((r) => r.limit === 10 && r.form === form);
  if (fast(d.fast_path, "fast") && fast(d.fast_path_cache16, "fast")) {
    rows.push(["Vector index cache smaller than the index (16 MB)",
      [el("span", {}, `${fmt.dec(fast(d.fast_path_cache16, "fast").overlap, 3)}`), el("small", {}, " recall")],
      `With a 64 MB cache: ${fmt.dec(fast(d.fast_path, "fast").overlap, 3)}. Joined form median ${fmt.dec(fast(d.fast_path_cache16, "joined").median_ms, 1)} ms instead of ${fmt.dec(fast(d.fast_path, "joined").median_ms, 1)} ms.`,
      "results/fast_path_cache16.csv"]);
  }
  if (d.bugs) {
    const versions = [...new Set([...(d.bugs.cascade.versions || []), ...(d.bugs.alter_fk.versions || [])])];
    rows.push(["MariaDB bugs found, reproduced in pure SQL", [el("span", {}, "2")],
      `On ${versions.join(", ")}. Both are described below.`, "results/repro/"]);
  }
  return el("table", { class: "headline" }, el("tbody", {}, ...rows.map(([label, value, note, file]) => el("tr", {},
    el("th", { scope: "row" }, label, el("span", { class: "note" }, note)),
    el("td", { class: "value" }, ...value),
    el("td", { class: "file" }, fileLink(file))))));
}

function fastPathTable(d) {
  const names = {
    fast: "Fast path: vector search in a derived table",
    joined: "Joined: chunks STRAIGHT_JOIN articles",
    exact: "Exact: IGNORE INDEX",
    filtered_joined: "Filtered questions, normal path",
    filtered_exact: "Filtered questions, exact",
  };
  const c16 = Object.fromEntries((d.fast_path_cache16 || []).filter((r) => r.limit === 10).map((r) => [r.form, r]));
  const rows = d.fast_path.filter((r) => r.limit === 10);
  return el("div", { class: "data-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ...["Query form, LIMIT 10", "Questions", "Median ms", "p95 ms", "Overlap with exact", "Short results", "Median ms, 16 MB cache", "Overlap, 16 MB cache"].map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...rows.map((r) => el("tr", { class: r.form === "fast" ? "is-chosen" : "" },
      el("td", {}, names[r.form] || r.form), el("td", {}, String(r.questions)), el("td", {}, fmt.dec(r.median_ms)), el("td", {}, fmt.dec(r.p95_ms)),
      el("td", {}, fmt.dec(r.overlap, 3)), el("td", {}, String(r.short)),
      el("td", {}, c16[r.form] ? fmt.dec(c16[r.form].median_ms) : "–"), el("td", {}, c16[r.form] ? fmt.dec(c16[r.form].overlap, 3) : "–"))))));
}

function selectivityTable(d) {
  return el("div", { class: "data-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ...["Chunks matching the filter", "LIMIT", "Searches", "Normal query: uses the index", "Normal query: short", "Index forced: short", "Index forced: recall"].map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...d.selectivity.map((r) => el("tr", {},
      el("td", {}, r.matching_chunks), el("td", {}, String(r.limit)), el("td", {}, fmt.int(r.searches)),
      el("td", {}, pct(r.default_uses_index)), el("td", {}, pct(r.default_short)),
      el("td", {}, pct(r.forced_short)), el("td", {}, fmt.dec(r.forced_recall, 3)))))));
}

function bugsSection(d) {
  const c = d.bugs.cascade;
  const a = d.bugs.alter_fk;
  const ev = (pairs) => el("dl", { class: "evidence" }, ...pairs.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, String(v)))));
  return el("div", {},
    el("article", { class: "bug" },
      el("h3", {}, el("code", {}, "ON DELETE CASCADE"), " leaves stale entries in the vector index"),
      el("p", {}, "Delete a parent row and InnoDB removes the child rows through the foreign key, but the vector index keeps them. Searches through the index then return too few rows, and the deleted id cannot be inserted again. Already reported and confirmed as ",
        el("a", { href: "https://jira.mariadb.org/browse/MDEV-41227", rel: "noopener" }, "MDEV-41227"), "; we work around it with a RESTRICT foreign key."),
      c.evidence ? ev([["Rows left after the cascade", c.evidence.rows_left], ["Found by index search", c.evidence.index_search], ["Found by exact search", c.evidence.exact_search]]) : null,
      el("p", { class: "source" }, `Reproduced on ${c.versions.join(", ")}. `, fileLink("sql/repro_cascade_vector_index.sql"))),
    el("article", { class: "bug" },
      el("h3", {}, "Replacing a foreign key in one ", el("code", {}, "ALTER"), " is not atomic on a table with a vector index"),
      el("p", {}, "DROP FOREIGN KEY plus ADD CONSTRAINT in one ALTER TABLE fails, and leaves the table with no foreign key at all. The same ALTER works on the same table without the vector index. Our migration now uses two statements."),
      a.evidence ? ev([["Error", `errno ${a.evidence.errno}`], ["Foreign keys after the failed ALTER", a.evidence.foreign_keys_after_alter]]) : null,
      el("p", { class: "source" }, `Reproduced on ${a.versions.join(", ")}. `, fileLink("sql/repro_alter_fk_vector_index.sql"))));
}

function storageList(d) {
  const parts = d.db_size.filter((p) => p.part !== "total");
  const total = d.db_size.find((p) => p.part === "total");
  const max = Math.max(...parts.map((p) => p.mb));
  return el("ul", { class: "storage" },
    ...parts.sort((x, y) => y.mb - x.mb).map((p) => {
      const bar = el("span", { class: `bar${p.part.includes("vector") ? "" : " is-plain"}` });
      bar.style.width = `${(p.mb / max) * 100}%`;
      return el("li", {}, el("span", {}, p.part), bar, el("span", { class: "mb" }, `${fmt.dec(p.mb, 1)} MB`));
    }),
    total ? el("li", { class: "total" }, el("span", {}, "Total"), el("span", {}), el("span", { class: "mb" }, `${fmt.dec(total.mb, 1)} MB`)) : null);
}

const README_LINKS = [
  ["evaluation", "Evaluation: method and results"],
  ["the-fast-path-hnsw-vs-exact", "The fast path: HNSW vs exact"],
  ["filters-and-the-vector-index", "Filters and the vector index"],
  ["index-settings-m-ef_search-cache", "Index settings: M, ef_search, cache"],
  ["embedding-model-bge-small-vs-minilm", "Embedding model: bge-small vs MiniLM"],
  ["transactions-and-foreign-keys", "Transactions and foreign keys"],
  ["two-mariadb-bugs-we-found", "Two MariaDB bugs we found"],
  ["native-vectors-vs-a-separate-vector-store", "Native vectors vs a separate vector store"],
  ["what-these-measurements-do-not-show", "What these measurements do not show"],
  ["reproduce-every-number", "Reproduce every number"],
];

// ---------- page ----------

let data = null;
const charts = [];

function chartSlot(draw) {
  const slot = el("div", { class: "chart-slot" });
  charts.push({ slot, draw });
  return slot;
}

function drawCharts() {
  for (const { slot, draw } of charts) {
    const width = Math.max(280, Math.floor(slot.clientWidth));
    slot.replaceChildren(draw(width));
  }
}

function build(d) {
  const env = d.environment;
  const date = env.date ? env.date.slice(0, 10) : "";
  document.getElementById("env-meta").textContent =
    `${fmt.int(env.chunks)} chunks, MariaDB ${(env.mariadb_version || "").split("-")[0]}, ${env.cpu}`;
  document.getElementById("lede").replaceChildren(
    `We put ${fmt.int(env.chunks)} passages from Wikipedia's astronomy articles, with their ${env.embedding_model} vectors, into one MariaDB database and measured how well search works and where it breaks. `,
    `Every number below is read from the files in `, el("code", {}, "results/"),
    ` when this page opens (main run ${date}, ${env.cpu}, ${env.ram_gb} GB). The `,
    el("a", { href: README, rel: "noopener" }, "README"), " explains how each one was measured.");

  const groups = d.quality.groups;
  const sections = [];
  sections.push(["headline", "Table 1", "The headline numbers", null, headlineTable(d), null]);
  sections.push(["quality", "Fig. 1", "Search quality by question type",
    "Share of questions with the answer passage in the top 5, and the mean of 1 / rank of the first answer passage (MRR). The line spans the three methods.",
    el("div", {}, legend(SERIES),
      el("div", { class: "two-up" },
        el("div", {}, el("h3", {}, "Answer in the top 5"), chartSlot((w) => dotPlot({ width: w, series: SERIES, label: "Chunk hit at 5 by question type",
          rows: groups.map((g) => ({ label: `${GROUP_NAMES[g.group]} (${g.questions})`, strong: g.group === "answerable",
            values: Object.fromEntries(SERIES.map((s) => [s.key, g[s.key]?.["chunk_hit@5"]])) })) }))),
        el("div", {}, el("h3", {}, "MRR"), chartSlot((w) => dotPlot({ width: w, series: SERIES, label: "Chunk MRR by question type",
          rows: groups.map((g) => ({ label: `${GROUP_NAMES[g.group]} (${g.questions})`, strong: g.group === "answerable",
            values: Object.fromEntries(SERIES.map((s) => [s.key, g[s.key]?.["chunk_mrr@10"]])) })) }))))),
    source("results/eval_summary.csv")]);
  if (d.latency) {
    sections.push(["latency", "Fig. 2", "Time per search",
      `Median (dot) and p95 (end of the line) in milliseconds, ${d.latency[0].samples} timed searches per row.`,
      chartSlot((w) => latencyChart(d.latency, w)), source("results/latency_summary.csv")]);
  }
  if (d.unanswerable) {
    const u = d.unanswerable;
    sections.push(["unanswerable", "Fig. 3", "Can a distance say “not in the collection”?",
      `Cosine distance of the best passage, exact search. The dashed line is the smallest cut-off that keeps all ${u.points.answerable.length} unfiltered answerable questions; it rejects ${u.rejected} of ${u.points.unanswerable.length} unanswerable ones.`,
      chartSlot((w) => stripChart(u, w)), source("results/eval_per_question.csv", "results/environment.json")]);
  }
  if (d.fast_path) {
    sections.push(["fast-path", "Table 2", "The fast path, and a cache that is too small",
      "The production query runs the vector search alone in a derived table and joins only its top rows. The last two columns repeat the run with the vector index cache at 16 MB, smaller than the index.",
      fastPathTable(d), source("results/fast_path.csv", "results/fast_path_cache16.csv")]);
  }
  if (d.index_params) {
    const main = d.index_main || [];
    const chosenM = main.length ? main[0].M : null;
    const chosenEf = Number(env.mhnsw_variables?.mhnsw_ef_search);
    sections.push(["index", "Fig. 4", "Index settings: M and ef_search",
      `Mean of ${d.index_params[0].builds} index builds per M; the band spans the builds. Our setting, M=${chosenM} with ef_search ${chosenEf}, is marked.`,
      el("div", { class: "two-up" },
        el("div", {}, el("h3", {}, "Recall@10 vs exact search"), chartSlot((w) => lineChart({ curves: d.index_params, chosenM, chosenEf, key: "recall", width: w,
          yLabel: "Recall at 10 by ef_search, one line per M", yTicks: [0.6, 0.7, 0.8, 0.9, 1.0] }))),
        el("div", {}, el("h3", {}, "Median ms per search, log scale"), chartSlot((w) => lineChart({ curves: d.index_params, chosenM, chosenEf, key: "median_ms", width: w, log: true,
          yLabel: "Median milliseconds by ef_search, one line per M", yTicks: [0.25, 0.5, 1, 2, 4, 8] })))),
      source("results/index_params.csv")]);
  }
  if (d.models) {
    const mser = [
      { key: "minilm", name: "all-MiniLM-L6-v2", cls: "m-old", shape: "circle" },
      { key: "bge", name: "bge-small-en-v1.5", cls: "m-vector", shape: "circle" },
    ];
    const gs = ["answerable", "named", "unnamed", "reworded", "cross_article", "filtered"];
    sections.push(["model", "Fig. 5", "Embedding model: bge-small vs MiniLM",
      "Answer passage in the top 5. Same chunks, same 384-number column, same index; only the model changed.",
      el("div", {}, legend(mser), chartSlot((w) => dotPlot({ width: w, series: mser, label: "Chunk hit at 5 per model",
        rows: gs.map((g) => {
          const r = (m) => d.models.find((x) => x.model === m && x.group === g);
          return { label: `${GROUP_NAMES[g]} (${r("bge")?.questions ?? ""})`, strong: g === "answerable",
            values: { minilm: r("minilm")?.["chunk_hit@5"], bge: r("bge")?.["chunk_hit@5"] } };
        }) }))),
      source("results/model_comparison.csv")]);
  }
  if (d.selectivity) {
    sections.push(["filters", "Table 3", "Filters and the vector index",
      "Every category and article title as a filter. With a selective filter the optimizer never used the index, so normal searches were never short. Forcing the index shows what it would have cost.",
      selectivityTable(d), source("results/filter_selectivity_summary.csv")]);
  }
  if (d.bugs) {
    sections.push(["bugs", "Bugs", "Two MariaDB bugs we found",
      "Both reproduce in pure SQL with a few rows. The numbers are read from the saved output of the reproduction scripts.",
      bugsSection(d), source("results/repro/")]);
  }
  if (d.db_size) {
    sections.push(["storage", "Disk", "What the database holds on disk",
      "Size of each part, from information_schema. The vector index is solid; the other parts are hatched.",
      storageList(d), source("results/db_size.txt")]);
  }
  sections.push(["readme", "Notes", "Read more in the README", null,
    el("ul", { class: "readme-links" }, ...README_LINKS.map(([a, t]) => el("li", {}, el("a", { href: `${README}#${a}`, rel: "noopener" }, t)))), null]);

  const body = document.getElementById("findings-body");
  body.replaceChildren(...sections.map(([id, num, title, caption, content, src]) => plate(id, num, title, caption, content, src)));
  document.getElementById("toc").replaceChildren(...sections.map(([id, num, title]) =>
    el("li", {}, el("a", { href: `#${id}` }, el("span", {}, num), el("span", {}, title)))));
  drawCharts();
}

async function start() {
  setupTheme(document.getElementById("theme-toggle"));
  // Reading the findings earns a badge in the app (this browser only).
  const { progress } = Store.load();
  if (!progress.badges.findings) { progress.badges.findings = true; Store.save(progress); }
  try {
    data = await api("/api/findings");
    build(data);
  } catch (error) {
    document.getElementById("lede").replaceChildren(el("span", { class: "load-error" },
      `The findings did not load: ${error.message}`));
  }
  let lastWidth = window.innerWidth;
  let timer = null;
  window.addEventListener("resize", () => {
    if (window.innerWidth === lastWidth) return;
    lastWidth = window.innerWidth;
    clearTimeout(timer);
    timer = setTimeout(drawCharts, 120);
  });
}

start();
