// Progress: discovered stars, finished expeditions, badges. Kept only in
// this browser (localStorage), never sent to the server. The data has a
// version and is checked when read (F07): anything malformed is dropped,
// and unreadable data is replaced by a fresh start (and we say so).
import { BADGES, CHALLENGES } from "./challenges.js";

const KEY = "vector-lab-progress";
const OLD_KEY = "atlas-progress-v1";
export const VERSION = 2;
const FLAGS = ["usedIndex", "skippedIndex", "recallBelow", "recallFull", "raceFinished"];
const CHALLENGE_IDS = new Set(CHALLENGES.map((c) => c.id));
const BADGE_IDS = new Set(BADGES.map((b) => b.id));

export function fresh() {
  return { version: VERSION, discovered: [], done: {}, badges: {}, flags: {}, plain: {}, searches: 0 };
}

const isText = (v, max = 300) => typeof v === "string" && v.length > 0 && v.length <= max;

// A clean copy of `raw`, or null if it is not a progress object at all.
export function validate(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const out = fresh();
  if (Array.isArray(raw.discovered)) out.discovered = [...new Set(raw.discovered.filter((t) => isText(t)))].slice(0, 2000);
  if (raw.done && typeof raw.done === "object") {
    for (const [id, when] of Object.entries(raw.done)) {
      if (CHALLENGE_IDS.has(id) && Number.isFinite(when)) out.done[id] = when;
    }
  }
  if (raw.badges && typeof raw.badges === "object") {
    for (const [id, v] of Object.entries(raw.badges)) if (BADGE_IDS.has(id) && v === true) out.badges[id] = true;
  }
  if (raw.flags && typeof raw.flags === "object") {
    for (const f of FLAGS) if (raw.flags[f] === true) out.flags[f] = true;
  }
  if (raw.plain && typeof raw.plain === "object") {
    for (const [q, titles] of Object.entries(raw.plain).slice(-40)) {
      if (isText(q, 400) && Array.isArray(titles)) out.plain[q] = titles.filter((t) => isText(t)).slice(0, 20);
    }
  }
  if (Number.isInteger(raw.searches) && raw.searches >= 0) out.searches = raw.searches;
  return out;
}

function read(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}

// {progress, recovered}: recovered is true when stored data was unreadable.
export function load() {
  const raw = read(KEY);
  if (raw !== null) {
    try {
      const parsed = JSON.parse(raw);
      const clean = parsed && parsed.version === VERSION ? validate(parsed) : null;
      if (clean) return { progress: clean, recovered: false };
    } catch (e) { /* fall through */ }
    return { progress: fresh(), recovered: true };
  }
  const old = read(OLD_KEY);   // the first version of the page
  if (old !== null) {
    try {
      const parsed = JSON.parse(old);
      const clean = validate({ discovered: parsed.discovered });
      if (clean) return { progress: clean, recovered: false };
    } catch (e) { /* ignore */ }
  }
  return { progress: fresh(), recovered: false };
}

export function save(progress) {
  try { localStorage.setItem(KEY, JSON.stringify(progress)); } catch (e) { /* not saved */ }
}

export function reset() {
  try { localStorage.removeItem(KEY); localStorage.removeItem(OLD_KEY); } catch (e) { /* nothing */ }
  return fresh();
}
