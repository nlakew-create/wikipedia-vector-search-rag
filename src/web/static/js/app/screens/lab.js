// Index Lab: how the vector index works, with live measurements (ef_search,
// the plan switch) and recorded ones (M curves, the pipeline, a transaction).
import { api, el, fmt, svg } from "../../common.js";
import { debounce, goFurther, group, reducedMotion, segmented, slider, Sequence, withQ } from "../ui.js";

const EF_STOPS = [10, 15, 20, 30, 40, 60, 80, 120, 160, 240, 320, 400];
const DEFAULT_Q = "Which planet has a giant long-lived storm?";
let W = 420;   // chart width in user units: follows the box, so text stays readable
const H = 220;
const fit = (chart) => {
  W = Math.round(Math.max(280, Math.min(560, chart.parentElement.clientWidth - 32)));
  chart.setAttribute("viewBox", `0 0 ${W} ${chart.viewBox.baseVal.height || H}`);
};

const box = (title, id, ...body) => el("section", { class: "inst", id, "aria-labelledby": `${id}-t` },
  el("h2", { id: `${id}-t` }, title), ...body);
const status = () => el("p", { class: "status", "data-state": "idle", "aria-live": "polite" });
const logScale = (lo, hi, a, b) => (v) => a + ((Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))) * (b - a);
const linScale = (lo, hi, a, b) => (v) => a + ((v - lo) / (hi - lo)) * (b - a);

function axes(chart, { xTicks, yTicks, x, y, xLabel, yLabel, xFmt = String, yFmt = String }) {
  for (const t of yTicks) {
    chart.append(svg("line", { class: "grid-line", x1: 44, x2: W - 10, y1: y(t), y2: y(t) }),
      svg("text", { class: "tick", x: 40, y: y(t) + 4, "text-anchor": "end", text: yFmt(t) }));
  }
  for (const t of xTicks) chart.append(svg("text", { class: "tick", x: x(t), y: H - 18, "text-anchor": "middle", text: xFmt(t) }));
  chart.append(svg("text", { class: "axis-label", x: W - 10, y: H - 2, "text-anchor": "end", text: xLabel }),
    svg("text", { class: "axis-label", x: 44, y: 12, text: yLabel }));
}

export default {
  title: "Index Lab",
  mount(ctx) {
    const p = ctx.params;
    const s = {
      q: p.q || ctx.shared.question || DEFAULT_Q,
      efPoints: new Map(),     // ef -> result, for the current question and k
      planPoints: [],          // measured plan settings
      efController: null, planController: null,
      efData: null, planData: null,
      curves: null, mIndex: 4,
      replay: p.replay, tx: null, txStep: 0, seq: new Sequence(), timer: null,
    };

    // ---------- stage ----------
    const efChart = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Recall against ef_search" });
    const efBig = el("div", { class: "bignums" });
    const efMissed = el("p", { class: "inst-note" });
    const efStatus = status();
    const planBig = el("p", { class: "verdict" }, "–");
    const planText = el("p", { class: "inst-note" });
    const planChart = svg("svg", { class: "chart chart-short", viewBox: `0 0 ${W} 120`, role: "img", "aria-label": "Plan by number of matching chunks" });
    const planTable = el("div", { class: "mini-explain" });
    const planStatus = status();
    const mChart = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Recorded recall against time for M 4, 8, 16 and 32" });
    const mReadout = el("p", { class: "inst-note" });
    const replayBody = el("div", { class: "replay" });
    const replayTabs = segmented({ name: "replay", legend: "Replay", value: s.replay,
      options: [["pipeline", "Search pipeline"], ["transaction", "Transaction"]], onChange: (v) => { s.replay = v; ctx.setParams({ replay: v }); showReplay(); } });
    const further = el("div", { class: "further-box" });
    ctx.stage.append(el("div", { class: "lab" }, el("div", { class: "lab-grid" },
      box("ef_search: recall and time", "ef", efStatus, efBig, efChart, efMissed),
      box("Vector index or exact scan?", "plan", planStatus, planBig, planText, planChart, planTable),
      box("M and ef_search, recorded", "mcurves", mChart, mReadout),
      box("Replay", "replay", replayTabs.el, replayBody)), further));
    replayTabs.el.querySelector(".control-head").classList.add("visually-hidden");

    // ---------- panel ----------
    const qInput = el("input", { class: "field-input", id: "lab-q", "data-question": "", value: s.q, maxlength: "300", autocomplete: "off" });
    const qForm = el("form", { class: "control lab-ask" }, el("div", { class: "control-head" }, el("label", { for: "lab-q", class: "visually-hidden" }, "Question")),
      el("div", { class: "lab-ask-row" }, qInput, el("button", { type: "submit" }, "Measure")));
    const efIndex = Math.max(0, EF_STOPS.indexOf(EF_STOPS.reduce((a, b) => (Math.abs(b - p.ef) < Math.abs(a - p.ef) ? b : a))));
    const ef = slider({ name: "ef", label: "ef_search (candidates checked)", min: 0, max: EF_STOPS.length - 1, value: efIndex, format: (i) => String(EF_STOPS[i]),
      help: "Drag it: higher = better recall, slower. This request only.",
      onInput: () => efSoon() });
    const k = slider({ name: "k", label: "k (results)", min: 1, max: 50, value: p.k, onInput: () => { s.efPoints.clear(); efSoon(); planSoon(); } });
    const minWords = slider({ name: "min_words", label: "Filter: article min. words", min: 0, max: 18000, step: 500, value: p.min_words,
      format: (v) => (v ? fmt.int(v) : "0"),
      onInput: () => planSoon() });
    const mPick = segmented({ name: "m", legend: "Index setting M (links per node)", value: p.m,
      options: [["4", "4"], ["8", "8"], ["16", "16"], ["32", "32"]], onChange: (v) => { ctx.setParams({ m: v }); drawCurves(); } });
    const drawFurther = () => further.replaceChildren(goFurther([
      ["Race the three methods on this question", withQ("/compare", qInput.value.trim()), "Compare"],
      ["Show it on the star map", withQ("/explore", qInput.value.trim()), "Star map"],
      ["Try an expedition", "/expeditions", "Expedition"],
    ], { row: true }));
    ctx.panel.append(
      el("h1", { class: "visually-hidden" }, "Index Lab"),
      group("Question", qForm),
      group("Live: measured now", ef.el, k.el, minWords.el),
      group("Recorded runs", mPick.el));
    drawFurther();

    // ---------- ef_search: live ----------
    const efSoon = debounce(measureEf, 200);
    async function measureEf() {
      const q = qInput.value.trim();
      if (!q) return;
      s.efController?.abort();
      const controller = new AbortController();
      ctx.signal.addEventListener("abort", () => controller.abort(), { once: true });
      s.efController = controller;
      const efValue = EF_STOPS[ef.get()];
      ctx.setParams({ q, ef: efValue, k: k.get() });
      efStatus.dataset.state = "pending";
      efStatus.textContent = "Measuring…";
      try {
        const d = await api(`/api/lab/ef?${new URLSearchParams({ q, ef: efValue, k: k.get() })}`, { signal: controller.signal });
        if (controller !== s.efController) return;
        s.efData = d;
        s.efPoints.set(d.ef_search, d);
        efStatus.dataset.state = "ok";
        efStatus.textContent = "Median of 3";
        ctx.foot.textContent = `data ${d.data_version || "unknown"}`;
        drawEf();
        ctx.record({ type: "lab-ef", data: d });
      } catch (error) {
        if (error.name === "AbortError") return;
        efStatus.dataset.state = "error";
        efStatus.textContent = error.message;
      }
    }

    function drawEf() {
      const d = s.efData;
      if (!d) return;
      efBig.replaceChildren(
        el("div", {}, el("b", {}, d.recall.toFixed(2)), el("span", {}, `recall@${d.k} (vs exact)`)),
        el("div", { class: "is-index" }, el("b", {}, fmt.ms(d.hnsw_ms)), el("span", {}, "with the index")),
        el("div", { class: "is-exact" }, el("b", {}, fmt.ms(d.exact_ms)), el("span", {}, "exact scan")));
      efMissed.textContent = d.missed.length ? `Missed: ${d.missed.map((m) => m.title).slice(0, 3).join(", ")}` : "";
      fit(efChart);
      efChart.replaceChildren();
      const x = logScale(10, 400, 52, W - 16);
      const y = linScale(0.5, 1, H - 34, 22);
      axes(efChart, { xTicks: [10, 20, 40, 80, 160, 400], yTicks: [0.5, 0.75, 1], x, y, xLabel: "ef_search", yLabel: "recall", yFmt: (t) => t.toFixed(2) });
      const pts = [...s.efPoints.values()].sort((a, b) => a.ef_search - b.ef_search);
      if (pts.length > 1) efChart.append(svg("polyline", { class: "plot-line", points: pts.map((q) => `${x(q.ef_search)},${y(Math.max(0.5, q.recall))}`).join(" ") }));
      for (const q of pts) {
        const current = q.ef_search === d.ef_search;
        efChart.append(svg("circle", { class: current ? "dot is-current" : "dot", cx: x(q.ef_search), cy: y(Math.max(0.5, q.recall)), r: current ? 6 : 4 }));
      }
      // Direct label on the current measurement.
      const cx = x(d.ef_search);
      const right = cx < W - 150;
      efChart.append(svg("text", { class: "tick is-chosen", x: cx + (right ? 10 : -10), y: y(Math.max(0.5, d.recall)) + (d.recall > 0.9 ? 16 : -10),
        "text-anchor": right ? "start" : "end", text: `ef ${d.ef_search}: recall ${d.recall.toFixed(2)}` }));
    }

    // ---------- plan switch: live ----------
    const planSoon = debounce(measurePlan, 200);
    async function measurePlan() {
      const q = qInput.value.trim();
      if (!q) return;
      s.planController?.abort();
      const controller = new AbortController();
      ctx.signal.addEventListener("abort", () => controller.abort(), { once: true });
      s.planController = controller;
      ctx.setParams({ min_words: minWords.get(), k: k.get() });
      planStatus.dataset.state = "pending";
      planStatus.textContent = "Explaining…";
      try {
        const d = await api(`/api/lab/plan?${new URLSearchParams({ q, k: k.get(), min_words: minWords.get() })}`, { signal: controller.signal });
        if (controller !== s.planController) return;
        s.planData = d;
        s.planPoints = s.planPoints.filter((x) => !(x.chunks === d.chunks && x.k === d.k)).concat([d]).slice(-40);
        planStatus.dataset.state = "ok";
        planStatus.textContent = `EXPLAIN, ${fmt.ms(d.ms)}`;
        drawPlan();
        ctx.record({ type: "lab-plan", data: d });
      } catch (error) {
        if (error.name === "AbortError") return;
        planStatus.dataset.state = "error";
        planStatus.textContent = error.message;
      }
    }

    function drawPlan() {
      const d = s.planData;
      planBig.textContent = d.uses_index ? "Vector index" : "Exact scan";
      planBig.classList.toggle("is-exact", !d.uses_index);
      planText.textContent = `${d.articles} articles (${fmt.int(d.chunks)} chunks) pass the filter`;
      fit(planChart);
      planChart.replaceChildren();
      const x = logScale(50, 12000, 52, W - 16);
      planChart.append(svg("line", { class: "axis", x1: 52, x2: W - 16, y1: 70, y2: 70 }));
      for (const t of [100, 1000, 10000]) planChart.append(svg("text", { class: "tick", x: x(t), y: 92, "text-anchor": "middle", text: fmt.int(t) }));
      planChart.append(svg("text", { class: "axis-label", x: W - 16, y: 112, "text-anchor": "end", text: "chunks passing" }));
      for (const q of s.planPoints.filter((z) => z.k === d.k)) {
        const cx = x(Math.max(50, Math.min(12000, q.chunks)));
        const current = q === d;
        planChart.append(q.uses_index
          ? svg("rect", { class: current ? "dot plan is-current" : "dot plan", x: cx - 5, y: 45, width: 10, height: 10 })
          : svg("rect", { class: current ? "dot-open is-current" : "dot-open", x: cx - 5, y: 45, width: 10, height: 10 }));
        if (current) planChart.append(svg("text", { class: "tick is-chosen", x: cx, y: 40, "text-anchor": "middle", text: "now" }));
      }
      planChart.append(svg("rect", { class: "dot plan", x: 52, y: 22, width: 9, height: 9 }), svg("text", { class: "tick", x: 66, y: 30, text: "index" }),
        svg("rect", { class: "dot-open", x: 110, y: 22, width: 9, height: 9 }), svg("text", { class: "tick", x: 124, y: 30, text: "exact" }));
      planTable.replaceChildren(el("table", {}, el("thead", {}, el("tr", {}, ...["table", "type", "key", "rows"].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...d.explain.map((r) => el("tr", { class: r.vector_index ? "is-vector" : "" },
          el("td", {}, r.table || ""), el("td", {}, r.type || ""), el("td", {}, r.key || "–"), el("td", {}, String(r.rows ?? "")))))));
    }

    // ---------- M curves: recorded ----------
    ctx.data.findings().then((f) => {
      if (ctx.signal.aborted || !f.index_params) return;
      s.curves = f.index_params;
      drawCurves();
    }).catch(() => { mReadout.textContent = "Not available."; });

    function drawCurves() {
      if (!s.curves) return;
      fit(mChart);
      const m = Number(mPick.get());
      const all = s.curves;
      const msLo = Math.min(...all.map((c) => c.median_ms)) * 0.85;
      const msHi = Math.max(...all.map((c) => c.median_ms)) * 1.15;
      const x = logScale(msLo, msHi, 52, W - 52);
      // Recall near 1 matters most, so the y axis is the share of misses on
      // a log scale (1 - recall), labelled as recall. 1.0 sits at 0.999.
      const miss = (r) => Math.max(0.001, 1 - r);
      const ly = logScale(0.5, 0.001, H - 34, 22);
      const y = (r) => ly(miss(r));
      const X = (c) => x(c.median_ms);
      mChart.replaceChildren();
      axes(mChart, { xTicks: [0.25, 0.5, 1, 2].filter((t) => t >= msLo && t <= msHi), yTicks: [0.5, 0.9, 0.99, 0.999], x, y,
        xLabel: "ms (log)", yLabel: "recall@10", xFmt: (t) => `${t}`, yFmt: (t) => String(t) });
      const ends = [];
      for (const mm of [4, 8, 16, 32]) {
        const pts = all.filter((c) => c.M === mm).sort((a, b) => a.ef_search - b.ef_search);
        const chosen = mm === m;
        mChart.append(svg("polyline", { class: `plot-line m${mm}${chosen ? " is-chosen" : " is-other"}`, points: pts.map((c) => `${X(c)},${y(c.recall)}`).join(" ") }));
        const last = pts[pts.length - 1];
        if (last) ends.push({ mm, chosen, x: X(last) + 6, y: y(last.recall) + 4 });
      }
      ends.sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 11);
      for (const e of ends) mChart.append(svg("text", { class: `tick m${e.mm}${e.chosen ? " is-chosen" : ""}`, x: e.x, y: e.y, text: `M=${e.mm}` }));
      const pts = all.filter((c) => c.M === m).sort((a, b) => a.ef_search - b.ef_search);
      s.mIndex = Math.min(s.mIndex, pts.length - 1);
      const handle = svg("circle", { class: "handle", r: 9, tabindex: "0", role: "slider", "aria-label": `ef_search on the M=${m} curve`,
        "aria-valuemin": pts[0].ef_search, "aria-valuemax": pts[pts.length - 1].ef_search });
      const handleLabel = svg("text", { class: "tick is-chosen", "text-anchor": "middle" });
      mChart.append(handle, handleLabel);
      const place = () => {
        const c = pts[s.mIndex];
        handle.setAttribute("cx", X(c));
        handle.setAttribute("cy", y(c.recall));
        handle.setAttribute("aria-valuenow", c.ef_search);
        handle.setAttribute("aria-valuetext", `ef_search ${c.ef_search}, recall ${c.recall.toFixed(3)}, ${c.median_ms} ms`);
        handleLabel.setAttribute("x", X(c));
        handleLabel.setAttribute("y", y(c.recall) + 22);
        handleLabel.textContent = `ef ${c.ef_search}`;
        mReadout.textContent = `M=${m}, ef ${c.ef_search}: recall ${c.recall.toFixed(3)}, ${c.median_ms} ms`;
      };
      place();
      handle.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowUp") { e.preventDefault(); s.mIndex = Math.min(pts.length - 1, s.mIndex + 1); place(); }
        if (e.key === "ArrowLeft" || e.key === "ArrowDown") { e.preventDefault(); s.mIndex = Math.max(0, s.mIndex - 1); place(); }
      });
      handle.addEventListener("pointerdown", (e) => {
        handle.setPointerCapture(e.pointerId);
        const move = (ev) => {
          const r = mChart.getBoundingClientRect();
          const px = ((ev.clientX - r.left) / r.width) * W;
          let best = 0;
          pts.forEach((c, i) => { if (Math.abs(X(c) - px) < Math.abs(X(pts[best]) - px)) best = i; });
          s.mIndex = best;
          place();
        };
        const up = () => { handle.removeEventListener("pointermove", move); handle.removeEventListener("pointerup", up); };
        handle.addEventListener("pointermove", move);
        handle.addEventListener("pointerup", up);
      });
    }

    // ---------- replay: pipeline or transaction ----------
    ctx.player.show({ toggle: () => (s.timer ? stop() : play()), step: () => { stop(); step(); } });

    function stop() { clearInterval(s.timer); s.timer = null; s.seq.cancel(); ctx.player.setPlaying(false); }
    function play() {
      if (s.replay === "pipeline") { playPipeline(); return; }
      if (!s.tx) return;
      if (s.txStep >= s.tx.steps.length) s.txStep = 0;
      ctx.player.setPlaying(true);
      if (reducedMotion()) { s.txStep = s.tx.steps.length; drawTx(); stop(); return; }
      s.timer = setInterval(() => { step(); if (s.txStep >= s.tx.steps.length) stop(); }, 900);
    }
    function step() {
      if (s.replay === "pipeline") { playPipeline(true); return; }
      if (!s.tx) return;
      s.txStep = Math.min(s.tx.steps.length, s.txStep + 1);
      drawTx();
    }

    function showReplay() {
      stop();
      if (s.replay === "pipeline") drawPipeline(99);
      else {
        replayBody.replaceChildren(el("p", { class: "status", "data-state": "pending" }, "Loading…"));
        api("/api/lab/transactions", { signal: ctx.signal }).then((d) => { s.tx = d; s.txStep = 0; drawTx(); })
          .catch((error) => { if (error.name !== "AbortError") replayBody.replaceChildren(el("p", { class: "status", "data-state": "error" }, error.message)); });
      }
    }

    function drawTx() {
      const steps = s.tx.steps;
      const list = el("ol", { class: "tx" }, ...steps.map((st, i) => el("li", {
        class: `${i < s.txStep ? "is-shown" : ""}${i === s.txStep - 1 ? " is-current" : ""}`, "aria-hidden": String(i >= s.txStep) },
        el("span", { class: "tx-part" }, st.part.split(" ")[0]),
        el("strong", {}, st.title), ...st.lines.slice(0, 3).map((line) => el("span", { class: "tx-line" }, line)))));
      replayBody.replaceChildren(
        el("p", { class: "inst-note" }, `Recorded run, no writes. ${s.txStep} / ${steps.length}`),
        list);
      list.querySelector(".is-current")?.scrollIntoView({ block: "nearest" });
      if (s.txStep >= steps.length && steps.length) ctx.record({ type: "tx-done" });
    }

    // The last real search (from any screen), or one vector search here.
    async function pipelineData() {
      if (ctx.shared.lastSearch) return ctx.shared.lastSearch;
      const q = qInput.value.trim() || DEFAULT_Q;
      const d = await api(`/api/search?${new URLSearchParams({ q, limit: "10" })}`, { signal: ctx.signal });
      ctx.shared.lastSearch = d;
      return d;
    }

    function pipelineStages(d) {
      const runs = Object.values(d.runs);
      const stages = [{ name: "Embed", ms: d.timings.embed_ms, cls: "seg-embed",
        label: d.timings.embed_cached ? "cached" : null }];
      for (const run of runs) {
        for (const st of run.statements) {
          stages.push({ name: `${run.mode} SQL${st.role === "fallback" ? " (exact fallback)" : ""}`, ms: st.ms, cls: "seg-sql",
            detail: st.analyze ? `ANALYZE (separate run): lookup ${fmt.ms(st.analyze.lookup_ms)}, join ${fmt.ms(st.analyze.filters_join_ms)}` : null });
        }
      }
      stages.push({ name: "EXPLAIN + ANALYZE (separate)", ms: d.timings.diagnostics_ms, cls: "seg-diag" });
      return stages;
    }

    async function drawPipeline(upTo) {
      let d;
      try { d = await pipelineData(); } catch (error) {
        if (error.name !== "AbortError") replayBody.replaceChildren(el("p", { class: "status", "data-state": "error" }, error.message));
        return null;
      }
      if (s.replay !== "pipeline" || ctx.signal.aborted) return null;
      const stages = pipelineStages(d);
      const total = d.timings.request_ms;
      const scale = (ms) => `${Math.max(0.6, (ms / total) * 100).toFixed(2)}%`;
      const rows = stages.map((st, i) => el("li", { class: `pipe-row${i < upTo ? " is-lit" : ""}` },
        el("span", { class: "pipe-name" }, st.name),
        el("span", { class: "pipe-track" }, el("i", { class: st.cls, style: `width:${i < upTo ? scale(st.ms) : "0%"}` })),
        el("span", { class: "pipe-ms" }, st.label || fmt.ms(st.ms)),
        st.detail ? el("span", { class: "pipe-detail" }, st.detail) : null));
      replayBody.replaceChildren(
        el("div", { class: "pipe-totals" },
          el("div", {}, el("b", {}, fmt.ms(d.timings.search_ms)), el("span", {}, "search")),
          el("div", {}, el("b", {}, fmt.ms(d.timings.request_ms)), el("span", {}, "request"))),
        el("ol", { class: "pipe" }, ...rows));
      return stages.length;
    }

    async function playPipeline(single = false) {
      const n = await drawPipeline(single ? (s.pipeStep || 0) : 0);
      if (!n) return;
      if (single) {
        s.pipeStep = ((s.pipeStep || 0) % n) + 1;
        await drawPipeline(s.pipeStep);
        return;
      }
      ctx.player.setPlaying(true);
      const steps = Array.from({ length: n }, (_, i) => [350, () => { s.pipeStep = i + 1; drawPipeline(i + 1); }]);
      await s.seq.run(steps);
      ctx.player.setPlaying(false);
    }

    const redraw = debounce(() => { drawEf(); if (s.planData) drawPlan(); drawCurves(); }, 120);
    const resize = new ResizeObserver(redraw);
    resize.observe(ctx.stage);

    // ---------- start ----------
    qForm.addEventListener("submit", (e) => { e.preventDefault(); ctx.shared.question = qInput.value.trim(); ctx.shared.lastSearch = null; drawFurther(); s.efPoints.clear(); s.planPoints = []; measureEf(); measurePlan(); showReplay(); });
    qInput.addEventListener("change", () => { ctx.shared.question = qInput.value.trim(); drawFurther(); });
    measureEf();
    measurePlan();
    showReplay();

    return {
      focus: ef.input,
      unmount() { stop(); efSoon.cancel(); planSoon.cancel(); resize.disconnect(); },
      reset() {
        stop();
        s.efPoints.clear();
        s.planPoints = [];
        qInput.value = DEFAULT_Q;
        ef.set(EF_STOPS.indexOf(40));
        k.set(10);
        minWords.set(0);
        s.txStep = 0;
        s.pipeStep = 0;
        ctx.setParams({ q: undefined, ef: 40, k: 10, min_words: 0 });
        measureEf();
        measurePlan();
        showReplay();
      },
    };
  },
};
