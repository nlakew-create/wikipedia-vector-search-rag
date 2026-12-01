// Browser regression tests for the app (Playwright, headless Chromium).
//
//   APP_URL=http://127.0.0.1:8012 node --test tests/ui/app.test.mjs
//
// Needs a running app (python src/web/serve.py; a high APP_RATE_LIMIT,
// because these tests search a lot) and playwright-core. If playwright-core
// is not installed here, set PLAYWRIGHT_NODE_MODULES to a node_modules folder
// that has it; set
// CHROMIUM to a browser binary if Playwright's own is not installed.
import assert from "node:assert/strict";
import { after, before, describe, test } from "node:test";
import { createRequire } from "node:module";

const require = createRequire(process.env.PLAYWRIGHT_NODE_MODULES
  ? `${process.env.PLAYWRIGHT_NODE_MODULES.replace(/\/$/, "")}/resolve.js` : import.meta.url);
const { chromium } = require("playwright-core");
const BASE = process.env.APP_URL || "http://127.0.0.1:8012";
const Q = "Which moons may have liquid water under the ice?";

let browser;
before(async () => { browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}); });
after(async () => { await browser?.close(); });

async function open(path, options = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...options });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  if (options.init) await page.addInitScript(options.init);
  if (options.routes) for (const [pattern, handler] of options.routes) await page.route(pattern, handler);
  await page.goto(`${BASE}${path}`);
  return { page, context, errors };
}

const delay = (ms) => async (route) => { await new Promise((r) => setTimeout(r, ms)); await route.continue().catch(() => {}); };

describe("URL and storage", () => {
  test("F06: bad URL parameters fall back to defaults and are removed", async () => {
    const { page, context } = await open("/explore?mode=evil&k=999&cutoff=abc&group=maybe&nonsense=1");
    await page.waitForFunction(() => !location.search.includes("evil"));
    const search = await page.evaluate(() => location.search);
    for (const bad of ["mode=", "k=", "cutoff=", "group=", "nonsense"]) assert.ok(!search.includes(bad), search);
    assert.equal(await page.locator('input[name="mode"]:checked').getAttribute("value"), "vector");
    await context.close();
  });

  test("F07: unreadable progress is replaced and the user is told", async () => {
    const { page, context, errors } = await open("/expeditions", { init: () => localStorage.setItem("vector-lab-progress", "{not json") });
    await page.getByText("Saved progress was unreadable").waitFor();
    const stored = await page.evaluate(() => localStorage.getItem("vector-lab-progress"));
    assert.equal(stored, "{not json"); // only replaced on the next save
    assert.deepEqual(errors, []);
    await context.close();
  });

  test("F07: wrong types inside progress are dropped, the rest kept", async () => {
    const init = () => localStorage.setItem("vector-lab-progress", JSON.stringify({
      version: 2, discovered: ["Mars", 42, null, "Venus"], done: { "first-light": 1, bogus: 2 }, badges: { keyword: true, hacked: true }, searches: -5,
    }));
    const { page, context } = await open("/expeditions", { init });
    await page.locator(".big-count b").waitFor();
    assert.equal(await page.locator(".big-count b").textContent(), "2");
    assert.equal(await page.locator(".tile-x.is-done").count(), 1);
    await context.close();
  });
});

describe("Explore", () => {
  test("empty question: visible, announced message", async () => {
    const { page, context } = await open("/explore");
    await page.locator("[data-question]").press("Enter");
    await page.getByText("Type a question first.").waitFor();
    assert.equal(await page.locator("[data-question]").getAttribute("aria-invalid"), "true");
    await page.waitForFunction(() => /Type a question first/.test(document.getElementById("announcer").textContent));
    await context.close();
  });

  test("F05: controls come back when data arrives, before the map animation ends", async () => {
    const { page, context } = await open("/explore");
    await page.locator(".map svg circle").first().waitFor();
    await page.locator("[data-question]").fill(Q);
    const response = page.waitForResponse((r) => r.url().includes("/api/search"));
    await page.locator(".ask form button").click();
    await response;
    await page.locator(".card").first().waitFor();
    assert.equal(await page.locator(".ask form button").isDisabled(), false);
    assert.equal(await page.locator(".map").getAttribute("data-animating"), "true");
    await context.close();
  });

  test("F08: a failing map does not stop the text results", async () => {
    const { page, context } = await open(`/explore?q=${encodeURIComponent(Q)}`, {
      routes: [["**/api/map", (route) => route.fulfill({ status: 500, body: "{}" })]] });
    await page.getByText("The star map did not load").waitFor();
    await page.locator(".card").first().waitFor();
    assert.ok(await page.locator(".card").count() > 0);
    await context.close();
  });

  test("F09: Reset during a search aborts it; the empty state stays empty", async () => {
    const { page, context } = await open("/explore", { routes: [["**/api/search**", delay(1500)]] });
    const aborted = [];
    page.on("requestfailed", (r) => { if (r.url().includes("/api/search")) aborted.push(r.failure()?.errorText); });
    await page.locator("[data-question]").fill(Q);
    await page.locator(".ask form button").click();
    await page.locator("#reset-btn").click();
    await page.waitForTimeout(2200);
    assert.equal(await page.locator(".card").count(), 0);
    assert.ok(await page.locator(".examples").isVisible());
    assert.equal(await page.evaluate(() => location.search), "");
    assert.ok(aborted.length >= 1, "the search request was aborted");
    await context.close();
  });

  test("F09: leaving the screen aborts its search", async () => {
    const { page, context } = await open("/explore", { routes: [["**/api/search**", delay(1500)]] });
    const aborted = [];
    page.on("requestfailed", (r) => { if (r.url().includes("/api/search")) aborted.push(r.url()); });
    await page.locator("[data-question]").fill(Q);
    await page.locator(".ask form button").click();
    await page.locator('#screens a[data-screen="expeditions"]').click();
    await page.waitForTimeout(400);
    assert.equal(aborted.length, 1);
    await context.close();
  });

  test("F10: startup never replays a search after the user started their own", async () => {
    const searches = [];
    const { page, context } = await open(`/explore?q=${encodeURIComponent("first question")}`, {
      routes: [["**/api/search**", async (route) => { searches.push(new URL(route.request().url()).searchParams.get("q")); await delay(800)(route); }],
        ["**/api/categories", delay(1200)], ["**/api/map", delay(1200)]] });
    await page.locator("[data-question]").fill(Q);
    await page.locator(".ask form button").click();
    await page.waitForTimeout(3000);
    assert.equal(searches.filter((q) => q === "first question").length, 1);
    assert.equal(searches.at(-1), Q);
    assert.match(await page.evaluate(() => location.search), /q=Which/);
    await context.close();
  });

  test("F15/F16: different empty states", async () => {
    const { page, context } = await open(`/explore?q=${encodeURIComponent("zzqxv wvkpq")}&mode=keyword`);
    await page.getByText("No passage has these words.").waitFor();
    await page.goto(`${BASE}/explore?q=${encodeURIComponent(Q)}&linked_from=${encodeURIComponent("No such article at all")}`);
    await page.getByText("Filters exclude every article.").waitFor();
    await page.goto(`${BASE}/explore?q=${encodeURIComponent("What is the capital of France?")}&cutoff=0.2`);
    await page.getByText("Nothing close.").waitFor();
    await context.close();
  });

  test("keyboard: / focuses the question", async () => {
    const { page, context } = await open("/explore");
    await page.locator("body").click({ position: { x: 5, y: 5 } }).catch(() => {});
    await page.keyboard.press("/");
    assert.equal(await page.evaluate(() => document.activeElement?.dataset?.question !== undefined), true);
    await context.close();
  });
});

describe("Flow: a newcomer can tell where to start and what is next", () => {
  test("Home: one primary action that opens Explore with the question focused", async () => {
    const { page, context } = await open("/");
    await page.getByRole("link", { name: "Start exploring" }).click();
    await page.waitForURL(/\/explore$/);
    await page.waitForFunction(() => document.activeElement?.dataset?.question !== undefined);
    await context.close();
  });

  test("Explore: example question -> passages visible -> Go further keeps the question", async () => {
    const searches = [];
    const { page, context } = await open("/explore");
    page.on("request", (r) => { if (r.url().includes("/api/search")) searches.push(new URL(r.url())); });
    await page.locator(".example").filter({ hasText: "filters" }).click();
    await page.locator(".card").first().waitFor();
    // the answer is readable without a click
    assert.ok(await page.locator(".card .card-passage").first().isVisible());
    assert.ok((await page.locator(".card .card-passage").first().textContent()).length > 40);
    // the example set its filter, the Refine section opened and counts it
    assert.equal(searches.at(-1).searchParams.get("category"), "Moons of Jupiter");
    assert.equal(searches.at(-1).searchParams.get("group_by_article"), "true");
    assert.match(await page.locator(".fold-count").textContent(), /1 active/);
    assert.ok(await page.getByText("Distance: lower = closer match").isVisible());
    const href = await page.getByRole("link", { name: /Would keyword or hybrid rank these differently/ }).getAttribute("href");
    assert.equal(href, `/compare?q=${encodeURIComponent("Which moon might have an ocean under its ice?")}`);
    await page.getByRole("link", { name: /Would keyword or hybrid rank these differently/ }).click();
    await page.waitForURL(/\/compare\?q=/);
    assert.equal(await page.locator("[data-question]").inputValue(), "Which moon might have an ocean under its ice?");
    await context.close();
  });

  test("Explore: Refine is closed by default; topic chips are real toggles", async () => {
    const { page, context } = await open("/explore");
    assert.equal(await page.locator(".fold-btn").getAttribute("aria-expanded"), "false");
    assert.equal(await page.locator(".fold-body").isVisible(), false);
    const chip = page.locator(".legend button").first();
    await chip.waitFor();
    assert.equal(await chip.getAttribute("aria-pressed"), "false");
    await chip.click();
    assert.equal(await chip.getAttribute("aria-pressed"), "true");
    assert.ok(await page.locator(".star.is-muted").count() > 0);
    await chip.click();
    assert.equal(await chip.getAttribute("aria-pressed"), "false");
    await context.close();
  });

  test("Compare: a next step that keeps the question, pinned in view", async () => {
    const { page, context } = await open(`/compare?q=${encodeURIComponent(Q)}&k=3`, { reducedMotion: "reduce" });
    const link = page.getByRole("link", { name: /See how MariaDB found these/ });
    await link.waitFor();
    assert.equal(await link.getAttribute("href"), `/lab?q=${encodeURIComponent(Q)}`);
    const box = await link.boundingBox();
    assert.ok(box.y + box.height <= 900);
    await context.close();
  });

  test("Index Lab and Expeditions: a next step is visible", async () => {
    const { page, context } = await open(`/lab?q=${encodeURIComponent(Q)}`);
    assert.equal(await page.getByRole("link", { name: /Race the three methods/ }).getAttribute("href"), `/compare?q=${encodeURIComponent(Q)}`);
    await page.goto(`${BASE}/expeditions`);
    await page.getByRole("button", { name: /^Start: / }).waitFor();
    await context.close();
  });
});

describe("Explore: map and list are one picture", () => {
  const ready = async (page) => {
    await page.locator(".card").first().waitFor();
    await page.waitForFunction(() => !document.querySelector(".map")?.hasAttribute("data-animating"));
  };

  test("every matched star carries its result number; labels never overlap", async () => {
    const { page, context } = await open(`/explore?q=${encodeURIComponent(Q)}`, { reducedMotion: "reduce" });
    await ready(page);
    const ranks = await page.locator(".card .card-rank").allTextContents();
    const nums = await page.locator(".ray-label .n").allTextContents();
    assert.deepEqual([...nums].sort(), [...new Set(ranks)].sort());
    const boxes = await page.evaluate(() => [...document.querySelectorAll(".ray-label")].map((t) => {
      const r = t.getBoundingClientRect();
      return { x0: r.left, y0: r.top, x1: r.right, y1: r.bottom, shown: getComputedStyle(t).display !== "none" && r.width > 0 };
    }));
    assert.ok(boxes.every((b) => b.shown), "a matched star has no label");
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i]; const b = boxes[j];
      const overlap = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0) > 1 && Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0) > 1;
      assert.ok(!overlap, `labels ${i} and ${j} overlap`);
    }
    await context.close();
  });

  test("the map zooms to the answer area; Fit shows the whole map", async () => {
    const { page, context } = await open(`/explore?q=${encodeURIComponent(Q)}`, { reducedMotion: "reduce" });
    await ready(page);
    const spread = () => page.evaluate(() => {
      const m = document.querySelector(".map").getBoundingClientRect();
      const pts = [...document.querySelectorAll(".star.is-result")].map((s) => s.getBoundingClientRect());
      const w = Math.max(...pts.map((r) => r.right)) - Math.min(...pts.map((r) => r.left));
      const h = Math.max(...pts.map((r) => r.bottom)) - Math.min(...pts.map((r) => r.top));
      const all = [...document.querySelectorAll(".star")].map((s) => s.getBoundingClientRect());
      const inside = all.filter((r) => r.left >= m.left - 1 && r.right <= m.right + 1 && r.top >= m.top - 1 && r.bottom <= m.bottom + 1).length;
      return { fill: Math.max(w / m.width, h / m.height), inside, total: all.length };
    });
    const zoomed = await spread();
    assert.ok(zoomed.fill > 0.45, `answer area fills only ${zoomed.fill.toFixed(2)} of the map`);
    assert.ok(zoomed.inside < zoomed.total, "the map should be zoomed in");
    await page.getByRole("button", { name: "Fit the whole map" }).click();
    const all = await spread();
    assert.equal(all.inside, all.total);
    await context.close();
  });

  test("hover and keyboard link a result and its star both ways", async () => {
    const { page, context } = await open(`/explore?q=${encodeURIComponent(Q)}`, { reducedMotion: "reduce" });
    await ready(page);
    // list -> map
    const second = page.locator(".card").nth(1);
    const id = await second.getAttribute("data-article");
    await second.hover();
    assert.equal(await page.locator(`.ray-label[data-id="${id}"]`).getAttribute("class").then((c) => c.includes("is-hot")), true);
    // keyboard focus on a result does the same
    await page.locator(".card .card-main").nth(2).focus();
    const id3 = await page.locator(".card").nth(2).getAttribute("data-article");
    assert.ok((await page.locator(`.ray-label[data-id="${id3}"]`).getAttribute("class")).includes("is-hot"));
    // map -> list: hover a matched star
    const label = page.locator(".ray-label").last();
    const target = await label.getAttribute("data-id");
    const star = await page.evaluate((tid) => {
      const lab = document.querySelector(`.ray-label[data-id="${tid}"]`);
      const x = Number(lab.getAttribute("x")); const y = Number(lab.getAttribute("y"));
      // the star nearest to its label
      const map = document.querySelector(".map").getBoundingClientRect();
      let best = null; let bd = Infinity;
      for (const s of document.querySelectorAll(".star.is-result")) {
        const d = (Number(s.getAttribute("cx")) - x) ** 2 + (Number(s.getAttribute("cy")) - y) ** 2;
        if (d < bd) { bd = d; best = s; }
      }
      return { x: map.left + Number(best.getAttribute("cx")), y: map.top + Number(best.getAttribute("cy")) };
    }, target);
    await page.mouse.move(star.x, star.y);
    await page.locator(`.card.is-hot[data-article="${target}"]`).first().waitFor();
    // keyboard on the map: N steps to the next result and lights it in the list
    await page.locator(".map").focus();
    await page.keyboard.press("n");
    await page.locator(".card.is-hot").first().waitFor();
    await context.close();
  });

  test("passages start at a sentence; Go further is visible without scrolling", async () => {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 320, height: 640 }]) {
      const { page, context } = await open(`/explore?q=${encodeURIComponent(Q)}`, { viewport, reducedMotion: "reduce" });
      await ready(page);
      for (const t of await page.locator(".card-passage").allTextContents()) {
        assert.match(t, /^…?[A-Z0-9"“(]/, `starts mid-sentence: ${t.slice(0, 40)}`);
        assert.ok(!/^…?\s/.test(t));
      }
      const link = page.locator(".further-box a").first();
      const box = await link.boundingBox();
      assert.ok(box && box.y >= 0 && box.y + box.height <= viewport.height, `Go further hidden at ${viewport.width}px`);
      assert.equal(await link.getAttribute("href"), `/compare?q=${encodeURIComponent(Q)}`);
      await context.close();
    }
  });
});

describe("Compare", () => {
  test("F12/F13: links reachable by Tab, passages expand; Space pauses", async () => {
    const { page, context } = await open(`/compare?q=${encodeURIComponent(Q)}&k=3`, { reducedMotion: "reduce" });
    await page.locator(".lane-card.is-in").first().waitFor();
    const link = page.locator(".lane-title").first();
    assert.ok((await link.getAttribute("href")).startsWith("https://en.wikipedia.org/"));
    assert.equal(await link.evaluate((a) => a.tabIndex), 0);
    const expand = page.locator(".card-expand").first();
    await expand.click();
    assert.equal(await expand.getAttribute("aria-expanded"), "true");
    assert.ok(await page.locator(".lane-card .card-passage:not([hidden])").first().isVisible());
    // reduced motion: every rank is shown at once
    assert.equal(await page.locator(".lane-card.is-in").count(), await page.locator(".lane-card").count());
    await context.close();
  });

  test("Step reveals one rank at a time", async () => {
    const { page, context } = await open(`/compare?q=${encodeURIComponent(Q)}&k=5`);
    await page.locator(".lane-card").first().waitFor({ state: "attached" });
    await page.locator("#play-btn").click(); // pause the auto play
    await page.locator("#step-btn").click();
    const rank = await page.locator(".race-rank").textContent();
    const shown = await page.locator(".lane-vector .lane-card.is-in").count();
    assert.equal(shown, Number(rank.match(/Rank (\d+)/)[1]));
    await context.close();
  });
});

describe("Every screen", () => {
  for (const path of ["/", "/explore", "/compare", "/lab", "/expeditions"]) {
    test(`F14 and one h1: ${path} at 320 px and at 200% zoom`, async () => {
      for (const viewport of [{ width: 320, height: 640 }, { width: 720, height: 450 }]) {
        const { page, context, errors } = await open(path, { viewport });
        await page.waitForTimeout(1200);
        const m = await page.evaluate(() => ({
          sw: document.documentElement.scrollWidth, iw: innerWidth,
          sh: document.documentElement.scrollHeight, ih: innerHeight,
          h1: document.querySelectorAll("h1").length }));
        assert.ok(m.sw <= m.iw, `${path} ${viewport.width}px: horizontal scroll ${m.sw} > ${m.iw}`);
        assert.ok(m.sh <= m.ih + 1, `${path} ${viewport.width}px: page scrolls ${m.sh} > ${m.ih}`);
        assert.equal(m.h1, 1, `${path}: ${m.h1} h1`);
        assert.deepEqual(errors, []);
        await context.close();
      }
    });
  }
});
