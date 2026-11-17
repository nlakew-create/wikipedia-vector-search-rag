// URL parameters per screen, checked against allowed values (F06). A value
// that does not fit is dropped and the default is used instead.

const text = (max) => ({ type: "text", max });
const Q = text(300);
const FILTERS = {
  category: text(512),
  min_words: { type: "int", min: 0, max: 100000 },
  edited_after: { type: "date" },
  linked_from: text(512),
};

export const SCHEMAS = {
  home: {},
  explore: {
    q: Q,
    mode: { type: "enum", values: ["vector", "keyword", "hybrid"], default: "vector" },
    k: { type: "int", min: 1, max: 20, default: 10 },
    cutoff: { type: "float", min: 0.15, max: 0.6 },
    group: { type: "bool", default: false },
    ...FILTERS,
  },
  compare: {
    q: Q,
    k: { type: "int", min: 3, max: 10, default: 8 },
    category: FILTERS.category,
    min_words: FILTERS.min_words,
  },
  lab: {
    q: Q,
    ef: { type: "int", min: 10, max: 400, default: 40 },
    k: { type: "int", min: 1, max: 50, default: 10 },
    min_words: { type: "int", min: 0, max: 20000, default: 0 },
    m: { type: "enum", values: ["4", "8", "16", "32"], default: "16" },
    replay: { type: "enum", values: ["pipeline", "transaction"], default: "pipeline" },
  },
  expeditions: {},
};

function parse(spec, raw) {
  if (raw === null || raw === undefined || raw === "") return undefined;
  switch (spec.type) {
    case "text": {
      const v = String(raw).trim();
      return v && v.length <= spec.max ? v : null;
    }
    case "enum": return spec.values.includes(raw) ? raw : null;
    case "int": {
      if (!/^-?\d+$/.test(raw)) return null;
      const v = Number(raw);
      return v >= spec.min && v <= spec.max ? v : null;
    }
    case "float": {
      if (!/^-?\d+(\.\d+)?$/.test(raw)) return null;
      const v = Number(raw);
      return v >= spec.min && v <= spec.max ? v : null;
    }
    case "bool": return raw === "1" || raw === "true" ? true : raw === "0" || raw === "false" ? false : null;
    case "date": {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
      const d = new Date(`${raw}T00:00:00Z`);
      return Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== raw ? null : raw;
    }
    default: return null;
  }
}

// Returns {values, invalid}: values has every key of the schema (default
// or undefined), invalid lists the parameters that were dropped.
export function readParams(screen, search) {
  const schema = SCHEMAS[screen] || {};
  const usp = new URLSearchParams(search);
  const values = {};
  const invalid = [];
  for (const [key, spec] of Object.entries(schema)) {
    const v = parse(spec, usp.get(key));
    if (v === null) invalid.push(key);
    values[key] = v === null || v === undefined ? spec.default : v;
  }
  for (const key of usp.keys()) if (!(key in schema)) invalid.push(key);
  return { values, invalid };
}

// The query string for these values, without defaults and empty values.
export function queryString(screen, values) {
  const schema = SCHEMAS[screen] || {};
  const usp = new URLSearchParams();
  for (const [key, spec] of Object.entries(schema)) {
    const v = values[key];
    if (v === undefined || v === null || v === "" || v === spec.default) continue;
    usp.set(key, spec.type === "bool" ? (v ? "1" : "0") : String(v));
  }
  const s = usp.toString();
  return s ? `?${s}` : "";
}
