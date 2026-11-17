# Web interface: design notes

The web interface is a small simulation app, in the spirit of the PhET simulations. It is
not a page you scroll. You change something, and the screen answers at once. We wanted
people to see how vector search in MariaDB behaves, not only read the results.

## The shell

- The app fills the window: 100% of the height, no page scroll.
- The stage, the big area in the middle, shows the screen. Compare, Index Lab and
  Expeditions have a control panel on the right. Below 900 px wide (phones, tablets held
  upright) it becomes a bottom sheet that you drag up. Explore has no side panel: it has
  two zones (see below).
- The bar at the bottom switches screens and holds Play, Step and Reset when a screen
  animates. It also has the Findings page and the light/dark switch.
- Panels that need more room scroll inside themselves.

There are four screens, each with its own address, and a home screen with four tiles:

| Screen | Address | What you do |
|---|---|---|
| Explore | `/explore` | Ask a question. It lands on a star map of the 291 articles, and lines draw to the nearest ones. |
| Compare | `/compare` | Vector, hybrid and keyword search race on the same question, rank by rank. |
| Index Lab | `/lab` | Drag `ef_search`, k and a word-count filter, and watch recall, time and the query plan change. |
| Expeditions | `/expeditions` | Twelve challenges in three levels. |

`/findings` stays a normal page to read: all measured results, read from `results/`.

## The flow

The app explains itself without a tour, help pop-ups or onboarding. Four rules, on every
screen:

1. **One obvious first action**, focused when the screen opens. The layout follows the
   task: ask, see the answers, refine, go deeper.
2. **Basic controls visible, advanced ones folded away.** "Refine ▾" is closed by default
   and says how many settings are active ("2 active").
3. **Every screen ends with "Go further"**: two or three next steps that carry the
   current question along (`/compare?q=…`, `/lab?q=…`).
4. **Every number says what it is** ("10 results in 4 ms", "distance, lower = closer",
   "recall@10 (vs exact)"), and anything that looks clickable is clickable.

Explore has two zones. Left: the question bar (the largest element), the method switch
right under it (Vector "meaning", Keyword "exact words", Hybrid "both"), then the map with
its topic toggles. Right: the results. Each result shows its passage, 2 to 3 lines with
the question's words marked, and a "More" button. The coloured edge of a result is
named next to it ("Moons"). One result per article is on by default. Before the first
search, four example questions sit under the question bar, each with a one-word tag:
"meaning", "filters", "hybrid wins", "not in our data". On phones the order is
question, map, answers, legend.

### Checked like a newcomer

| Screen | Where am I? | What can I do? | What happens next? |
|---|---|---|---|
| Home | The title "Vector Search Lab" and one line: vector search in MariaDB on 291 space articles. | "Start exploring", or one of four tiles, each with one line on what you do there. | Explore opens with the question box focused. |
| Explore | The Explore tab is marked; the question bar says "Ask about planets, moons, missions…". | Type a question or pick one of the four examples; switch the method; open "Refine". | The answers appear on the right and on the map; "Go further" offers Compare, Index Lab and an expedition with the same question. |
| Compare | The Compare tab; three lanes named Vector "meaning", Hybrid "both", Keyword "exact words". | Press "Race" (the question from Explore is already there), or pick an example; Play, Step. | When the race ends, "Go further" offers Index Lab and the star map with the same question. |
| Index Lab | The Index Lab tab; four boxes: ef_search, index or exact scan, M, replay. | Drag ef_search (focused on open) or the word filter; change the question and press "Measure". | "Go further" in the panel: race the three methods on this question, or see it on the map. |
| Expeditions | The Expeditions tab; three levels of four challenges. | "Start: <next challenge> →" at the top opens the right screen with its goal. | The goal banner on that screen turns to "Done" when the challenge checks itself. |

## Style

- **Black and white is the base.** We use the system font, with the system monospace
  font for numbers and SQL. There are no web fonts. Emphasis comes from weight, size,
  inversion and thick rules.
- **Colour only where it carries meaning:**
  - the three search methods: vector blue, keyword orange, hybrid green. They colour the
    race lanes, the result chips and the timing meters.
  - the topic of each article: planets, moons, small bodies, missions, deep sky, stars,
    other. These colour the stars on the map, the result cards and the map legend. The
    topic comes from the article's Wikipedia categories (`src/web/groups.py`).
  - the expedition levels and the earned badges.
- **Charts stay black and white**, in the app, on the findings page and in the README
  images. Methods differ by marker shape (filled circle, filled diamond, ring), lines by
  dash, and each series has a direct label where there is room.
- Every colour reaches at least 3:1 contrast against the background, in both themes. Dark
  mode uses lighter versions of the same colours.
- **Few words.** Labels are short. There are no explanations on screen where the control
  explains itself. The longer story is in the README and on the findings page.

## The star map

`src/build_star_map.py` takes each article's mean chunk vector and projects it to 2D with
PCA. The file `src/web/static/data/star_map.json` keeps the positions and the transform.
The API uses the same transform to place each question on the map.

The two shown dimensions hold only about 22% of the variation. The map says so in its
caption, and adds that ranking uses all 384 dimensions. That is why a line can reach a
star that does not look closest.

Map and list are one picture:
- Every matched star carries its result number (01–10). The full label is "01 Moon 0.298";
  where it would overlap another label, only the number shows.
- Hovering or focusing a result lights its star, line and label; hovering a star (or
  pressing N/P on the map) lights its result and scrolls it into view.
- After a search the map zooms to the question and its results; Fit shows the whole map.
- A passage starts at the sentence with the first word of the question in it, never
  mid-word or mid-sentence; a leading "…" says that text before it was left out.
- "Go further" is pinned at the bottom of the results (and of Compare and Index Lab).

What happens on the map:
- A filter dims the articles it excludes, live, while you move it.
- The lines draw nearest first.
- New discoveries pulse once.
- The legend can show one topic group at a time.

## Honest numbers

- The Index Lab measures for real. It sets `ef_search` for that one request only
  (10 to 400). It runs the index search and the exact search 3 times each and shows the
  median. It asks MariaDB for the real `EXPLAIN`.
- The M curves come from `results/index_params.csv`. The transaction replay comes from the
  recorded `results/demo_transactions.txt`. The web app never writes to the database: it
  connects as `wikireader`, a user that can only read.
- The pipeline shows two separate times. `search_ms` is the embedding plus the search
  SQL. `request_ms` is the whole request. The `ANALYZE` split is labelled as a separate
  run. A cached embedding says "cached" instead of showing 0 ms as if it were real.
- The weak-match cut-off is a hint from our evaluation, not a classifier. The slider is
  labelled "Approximate".

## Robustness

The audit findings guided the code. The browser tests in `tests/ui/app.test.mjs` check
them:
- One request at a time per screen. A new search, Reset or leaving the screen aborts the
  old request, and its answer is ignored (F09, F10).
- Animations can be cancelled. The controls come back as soon as the data arrives, not
  when the animation ends (F05).
- If the map fails, the text results still work (F08).
- Address parameters are checked against allowed values (F06). Saved progress has a
  version and is validated; unreadable data starts fresh, and the app says so (F07).
- Separate empty states for three cases: no keyword match, filters that exclude
  everything, and nothing close (F15, F16).
- It works at 320 px wide and at 200% zoom without page scroll (F14).
- Keyboard: `/` focuses the question, Space plays and pauses, the arrow keys move the map
  and the Lab marker, and every control is reachable with Tab.
- `prefers-reduced-motion` turns every animation into an instant change.

## Progress

Discovered stars, expeditions and badges stay in this browser (`localStorage`). They are
never sent to the server. The Expeditions panel has a reset button.
