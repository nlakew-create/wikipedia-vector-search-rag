// Discoveries, expeditions and badges. Everything is kept in this
// browser's localStorage and never sent to the server. If storage is
// blocked, progress simply lasts for this page view.

const KEY = "atlas-progress-v1";
const PLANETS = ["Mercury (planet)", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"];
const OCEAN_MOONS = ["Europa (moon)", "Enceladus", "Ganymede (moon)", "Titan (moon)", "Callisto (moon)"];

function fresh() {
  return { discovered: [], expeditions: {}, badges: {}, plain: {}, flags: {}, searches: 0 };
}

export function load() {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) return { ...fresh(), ...JSON.parse(raw) };
  } catch (e) { /* blocked or corrupt: start fresh */ }
  return fresh();
}

export function save(progress) {
  try { localStorage.setItem(KEY, JSON.stringify(progress)); } catch (e) { /* not saved */ }
}

export function reset() {
  try { localStorage.removeItem(KEY); } catch (e) { /* nothing to remove */ }
  return fresh();
}

const normalise = (q) => q.toLowerCase().replace(/[^a-z0-9 ]+/g, "").replace(/\s+/g, " ").trim();
const firstTitle = (run) => (run && run.results[0] ? run.results[0].title : null);
const titlesOf = (run) => (run ? run.results.map((r) => r.title) : []);
const hasFilter = (filters) => Object.values(filters).some((v) => v !== null && v !== undefined && v !== "");

// Each expedition checks one search response. `progress` lets a check keep
// state between searches (flags, plain-search memory, discoveries).
export const EXPEDITIONS = [
  {
    id: "ocean",
    name: "A hidden ocean",
    hint: "Find a moon with an ocean under its ice. It must be the first result.",
    check: (d) => Object.values(d.runs).some((run) => OCEAN_MOONS.includes(firstTitle(run))),
  },
  {
    id: "planets",
    name: "Every planet",
    hint: "Discover all eight planets of the Solar System.",
    progress: (p) => [PLANETS.filter((t) => p.discovered.includes(t)).length, PLANETS.length],
    check: (d, p) => PLANETS.every((t) => p.discovered.includes(t)),
  },
  {
    id: "filter-finds",
    name: "A filter finds more",
    hint: "Ask a question, then ask it again with a filter. Done when the filter brings up a first result the plain search did not show.",
    check: (d, p) => {
      const run = d.runs.vector || d.runs.hybrid;
      if (!run || !hasFilter(d.filters)) return false;
      const before = p.plain[normalise(d.question)];
      return Boolean(before && firstTitle(run) && !before.includes(firstTitle(run)));
    },
  },
  {
    id: "keyword-wins",
    name: "Words beat vectors",
    hint: "In compare mode, find a question where keyword search's first passage is missing from the vector list.",
    check: (d) => d.mode === "compare" && d.runs.keyword.results.length > 0
      && !(d.overlap[String(d.runs.keyword.results[0].chunk_id)] || []).includes("vector"),
  },
  {
    id: "agree",
    name: "Three agree",
    hint: "In compare mode, all three methods put the same passage first.",
    check: (d) => d.mode === "compare" && ["vector", "keyword", "hybrid"].every((m) => d.runs[m].results.length)
      && new Set(["vector", "keyword", "hybrid"].map((m) => d.runs[m].results[0].chunk_id)).size === 1,
  },
  {
    id: "rescue",
    name: "Hybrid to the rescue",
    hint: "A hybrid search whose first passage was not in the vector top 3. FULLTEXT pulled it up.",
    check: (d) => Boolean(d.runs.hybrid && d.runs.hybrid.results[0]
      && (d.runs.hybrid.results[0].vector_rank === null || d.runs.hybrid.results[0].vector_rank > 3)),
  },
  {
    id: "fallback",
    name: "Fewer than you asked",
    hint: "Use a filter so narrow that fewer passages match than you asked for. MariaDB re-runs the search exactly.",
    check: (d) => Boolean(d.runs.vector && d.runs.vector.path.key === "fallback"),
  },
  {
    id: "index-or-not",
    name: "Index or not",
    hint: "See one vector search that reads the vector index and one where the optimizer skips it.",
    progress: (p) => [Number(Boolean(p.flags.usedIndex)) + Number(Boolean(p.flags.skippedIndex)), 2],
    check: (d, p) => Boolean(p.flags.usedIndex && p.flags.skippedIndex),
  },
  {
    id: "off-map",
    name: "Off the map",
    hint: "Ask something the collection cannot answer: the best passage is farther than our evaluation's cut-off.",
    check: (d, p, ctx) => Boolean(ctx.cutoff && d.runs.vector && d.runs.vector.results[0]
      && d.runs.vector.results[0].distance > ctx.cutoff),
  },
  {
    id: "fast",
    name: "Under 3 ms",
    hint: "Get a search where MariaDB answers in under 3 milliseconds.",
    check: (d) => Object.values(d.runs).some((run) => run.statements.some((s) => s.role === "search" && s.ms < 3)),
  },
  {
    id: "deep-field",
    name: "Deep field",
    hint: "Discover 100 articles.",
    progress: (p) => [Math.min(p.discovered.length, 100), 100],
    check: (d, p) => p.discovered.length >= 100,
  },
];

export const BADGES = [
  { id: "category", mark: "Ca", name: "Category filter" },
  { id: "min_words", mark: "Wd", name: "Length filter" },
  { id: "edited_after", mark: "Dt", name: "Date filter" },
  { id: "linked_from", mark: "Ln", name: "Link filter" },
  { id: "keyword", mark: "Kw", name: "Keyword search" },
  { id: "hybrid", mark: "Hy", name: "Hybrid search" },
  { id: "compare", mark: "Cp", name: "Compare mode" },
  { id: "plan", mark: "Pl", name: "Query plan opened" },
  { id: "map", mark: "Mp", name: "Map explored" },
  { id: "findings", mark: "Fi", name: "Findings read" },
];

export function earnBadge(progress, id) {
  if (progress.badges[id]) return false;
  progress.badges[id] = true;
  save(progress);
  return true;
}

// Record one search: discoveries, flags, badges, expeditions. Returns what
// is new, for the observation card and the animations.
export function record(progress, data, ctx) {
  const before = new Set(progress.discovered);
  const found = new Set(progress.discovered);
  for (const run of Object.values(data.runs)) for (const t of titlesOf(run)) found.add(t);
  progress.discovered = [...found];
  const newTitles = progress.discovered.filter((t) => !before.has(t));
  progress.searches += 1;

  const vector = data.runs.vector;
  if (vector) {
    const usesIndex = vector.statements[0].explain.some((r) => r.vector_index);
    if (usesIndex) progress.flags.usedIndex = true; else progress.flags.skippedIndex = true;
  }

  const newBadges = [];
  for (const f of ["category", "min_words", "edited_after", "linked_from"]) {
    if (data.filters[f] !== null && data.filters[f] !== undefined && data.filters[f] !== "" && earnBadge(progress, f)) newBadges.push(f);
  }
  if (["keyword", "hybrid", "compare"].includes(data.mode) && earnBadge(progress, data.mode)) newBadges.push(data.mode);

  const newExpeditions = [];
  for (const ex of EXPEDITIONS) {
    if (progress.expeditions[ex.id]) continue;
    let ok = false;
    try { ok = ex.check(data, progress, ctx); } catch (e) { ok = false; }
    if (ok) {
      progress.expeditions[ex.id] = true;
      newExpeditions.push(ex);
    }
  }

  // Remember plain searches for "A filter finds more" (after the checks,
  // so a plain search cannot complete it by itself).
  const run = data.runs.vector || data.runs.hybrid;
  if (run && !hasFilter(data.filters)) {
    progress.plain[normalise(data.question)] = titlesOf(run).slice(0, 10);
    const keys = Object.keys(progress.plain);
    if (keys.length > 40) delete progress.plain[keys[0]];
  }
  save(progress);
  return { newTitles, newBadges, newExpeditions };
}
