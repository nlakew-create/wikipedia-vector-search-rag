// Expeditions: 3 levels of 4 challenges. Each one opens a screen with a
// goal and is checked automatically from the events the screens send.
// Suggested questions come from data/evaluation_questions.json (by id).

export const PLANETS = ["Mercury (planet)", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"];
const OCEAN_MOONS = ["Europa (moon)", "Enceladus", "Ganymede (moon)", "Titan (moon)", "Callisto (moon)"];

export const LEVELS = [
  { n: 1, name: "Explorer", text: "Use the star map." },
  { n: 2, name: "Analyst", text: "Compare the three methods." },
  { n: 3, name: "Engineer", text: "Look inside the vector index." },
];

const first = (run) => (run && run.results[0]) || null;
const runsOf = (d) => Object.values(d.runs || {});

export const CHALLENGES = [
  { id: "first-light", level: 1, screen: "explore", name: "First light",
    goal: "Ask any question.",
    check: (e) => e.type === "search" && e.screen === "explore" },
  { id: "hidden-ocean", level: 1, screen: "explore", question: "eur-ocean-unnamed", name: "A hidden ocean",
    goal: "A moon with a hidden ocean, ranked first.",
    check: (e) => e.type === "search" && runsOf(e.data).some((r) => OCEAN_MOONS.includes(first(r)?.title)) },
  { id: "narrow-sky", level: 1, screen: "explore", question: "filt-cat-jupiter-ocean", name: "Narrow the sky",
    goal: "Filter out half the sky. Still find answers.",
    check: (e) => e.type === "search" && e.screen === "explore" && Array.isArray(e.data.filter_matches)
      && e.total > 0 && e.data.filter_matches.length <= e.total / 2 && runsOf(e.data).some((r) => r.results.length) },
  { id: "planets", level: 1, screen: "explore", name: "Every planet",
    goal: "Discover all eight planets.",
    progress: (p) => [PLANETS.filter((t) => p.discovered.includes(t)).length, PLANETS.length],
    check: (e, p) => PLANETS.every((t) => p.discovered.includes(t)) },

  { id: "words-win", level: 2, screen: "compare", question: "mar-volcano-unnamed", name: "Words beat vectors",
    goal: "Keyword's #1 is missing from vector.",
    check: (e) => e.type === "search" && e.data.mode === "compare" && first(e.data.runs.keyword)
      && !(e.data.overlap[String(first(e.data.runs.keyword).chunk_id)] || []).includes("vector") },
  { id: "agree", level: 2, screen: "compare", question: "sat-rings-named", name: "Three agree",
    goal: "All three methods pick the same #1.",
    check: (e) => e.type === "search" && e.data.mode === "compare"
      && ["vector", "keyword", "hybrid"].every((m) => first(e.data.runs[m]))
      && new Set(["vector", "keyword", "hybrid"].map((m) => first(e.data.runs[m]).chunk_id)).size === 1 },
  { id: "rescue", level: 2, screen: "compare", question: "enc-jets-reworded", name: "Hybrid to the rescue",
    goal: "Hybrid's #1 is not in vector's top 3.",
    check: (e) => e.type === "search" && first(e.data.runs?.hybrid)
      && (first(e.data.runs.hybrid).vector_rank === null || first(e.data.runs.hybrid).vector_rank > 3) },
  { id: "off-map", level: 2, screen: "explore", question: "una-france", name: "Off the map",
    goal: "Ask something with no answer here.",
    check: (e) => e.type === "search" && e.data.relevance && e.data.relevance.weak_match === true },

  { id: "index-or-not", level: 3, screen: "lab", name: "Index or not",
    goal: "See the plan switch: index, then exact.",
    progress: (p) => [Number(Boolean(p.flags.usedIndex)) + Number(Boolean(p.flags.skippedIndex)), 2],
    check: (e, p) => Boolean(p.flags.usedIndex && p.flags.skippedIndex) },
  { id: "recall-price", level: 3, screen: "lab", name: "Recall has a price",
    goal: "Find recall below 1, then exactly 1.",
    progress: (p) => [Number(Boolean(p.flags.recallBelow)) + Number(Boolean(p.flags.recallFull)), 2],
    check: (e, p) => Boolean(p.flags.recallBelow && p.flags.recallFull) },
  { id: "fast", level: 3, screen: "explore", name: "Under 3 ms",
    goal: "A search under 3 ms in MariaDB.",
    check: (e) => e.type === "search" && runsOf(e.data).some((r) => r.statements.some((s) => s.role === "search" && s.ms < 3)) },
  { id: "rollback", level: 3, screen: "lab", name: "Roll it back",
    goal: "Replay the transaction to the end.",
    check: (e) => e.type === "tx-done" },
];

export const BADGES = [
  { id: "category", mark: "Ca", name: "Category filter" },
  { id: "min_words", mark: "Wd", name: "Length filter" },
  { id: "edited_after", mark: "Dt", name: "Date filter" },
  { id: "linked_from", mark: "Ln", name: "Link filter" },
  { id: "keyword", mark: "Kw", name: "Keyword search" },
  { id: "hybrid", mark: "Hy", name: "Hybrid search" },
  { id: "group", mark: "Al", name: "All passages" },
  { id: "cutoff", mark: "Cu", name: "Cut-off moved" },
  { id: "race", mark: "Rc", name: "Race finished" },
  { id: "ef", mark: "Ef", name: "ef_search tried" },
  { id: "plan", mark: "Pl", name: "Query plan read" },
  { id: "findings", mark: "Fi", name: "Findings read" },
];

export const unlocked = (level, progress) => level === 1
  || CHALLENGES.filter((c) => c.level === level - 1 && progress.done[c.id]).length >= 3;

// Record one event: discoveries, flags, badges, challenges. Mutates
// progress and returns what is new.
export function record(progress, event) {
  const news = { titles: [], badges: [], done: [] };
  const earn = (id) => { if (!progress.badges[id]) { progress.badges[id] = true; news.badges.push(id); } };
  if (event.type === "search") {
    const known = new Set(progress.discovered);
    for (const run of runsOf(event.data)) {
      for (const r of run.results) {
        if (!known.has(r.title)) { known.add(r.title); news.titles.push(r.title); }
      }
    }
    progress.discovered = [...known];
    progress.searches += 1;
    const f = event.data.filters || {};
    for (const key of ["category", "min_words", "edited_after", "linked_from"]) {
      if (f[key] !== null && f[key] !== undefined && f[key] !== "") earn(key);
    }
    if (event.data.mode === "keyword" || event.data.mode === "hybrid") earn(event.data.mode);
    if (event.screen === "explore" && event.data.group_by_article === false) earn("group");
  }
  if (event.type === "badge") earn(event.id);
  if (event.type === "lab-plan") {
    if (event.data.uses_index) progress.flags.usedIndex = true; else progress.flags.skippedIndex = true;
    earn("plan");
  }
  if (event.type === "lab-ef") {
    if (event.data.recall < 1) progress.flags.recallBelow = true; else progress.flags.recallFull = true;
    earn("ef");
  }
  for (const c of CHALLENGES) {
    if (progress.done[c.id] || !unlocked(c.level, progress)) continue;
    let ok = false;
    try { ok = Boolean(c.check(event, progress)); } catch (err) { ok = false; }
    if (ok) { progress.done[c.id] = Date.now(); news.done.push(c); }
  }
  return news;
}
