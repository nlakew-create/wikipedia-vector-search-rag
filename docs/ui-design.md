# Web interface: design notes

The web interface lets people use the search without Python or a terminal. We wanted it
to show more than the answers. It also shows how MariaDB found them: the path the query
took, the time of each stage, the SQL and the query plan.

## The idea

The page is an observatory logbook. You "observe" the Wikipedia astronomy articles
through MariaDB, and each search is one observation in the log (`OBS 0001`,
`OBS 0002`, ...). The results are catalogue entries (`§ 1` to `§ 10`), like the
numbered objects in a star atlas. We took every design choice from this idea, or from
the job of showing how the database answered.

## Two themes

Day mode is a printed star atlas: warm off-white paper (`#f1eee4`), near-black ink
(`#1c1b18`) and one accent colour, ultramarine (`#23398c`). Old atlases also use red,
but a red or clay accent on cream paper is now the look of many generated web pages,
so we chose blue.

Night mode copies what astronomers do at a telescope. They use a red torch, because
red light does not spoil their dark-adapted eyes. So the background is almost black
with a little red in it (`#0f0706`), the text is dim red (`#e39a84`) and the accent is
amber (`#e8a23f`). There is no blue in night mode.

Both themes pass WCAG AA. Body text is 8.8:1 (night) and 14.8:1 (day). Secondary text
is at least 5:1. Input borders are at least 3:1. We checked every pair with a script.
The toggle in the corner remembers your choice in this browser. Without a choice, the
page follows the system setting.

## Type

- **Newsreader** for headings, passages and labels. It is a serif made for reading on
  screens, with optical sizes, so large headings and small labels both look right.
  The labels use small capitals, the way an atlas names its plates.
- **IBM Plex Mono** for data: distances, milliseconds, SQL, row counts, file names.
  All numbers use tabular figures, so columns of numbers line up.

Both fonts are in `src/web/static/fonts/` (Open Font License). The app needs no
internet connection.

## Layout

On a wide screen there are three columns, like an instrument with a control panel and
a readout:

```text
+----------------+-----------------------------+----------------------+
| observation    | OBS 0004                    | How MariaDB found    |
| form           | "question"                  | this                 |
|  question      |                             |  path taken          |
|  method        | § 1  Title         0.311    |  pipeline strip      |
|  filters       |      passage ...   [====▾ ] |  counts              |
|                | § 2  ...                    |  SQL + copy          |
| observation    |                             |  EXPLAIN             |
| log            |                             |                      |
+----------------+-----------------------------+----------------------+
```

Compare mode needs the width for three result lists, so the instrument panel moves
under the results. Below 1,240 px the panel always goes under the results. Below 760 px
everything is one column, and after a search the page scrolls to the results.

## The details that carry the information

- **Distance scale.** Each vector result has its cosine distance as a number and as a
  small ruler. A longer bar means a closer passage. The ruler always runs from 0.55 to
  0.15, so you can compare bars across searches. A small mark shows the distance below
  which every answerable evaluation question found its best passage (read from
  `results/environment.json`).
- **Pipeline strip.** This is the one bold element on the page. It is a bar with one
  segment per stage, and each segment is as wide as its measured time: embedding the
  question, the vector index lookup (or exact scan, or FULLTEXT lookup), filters and
  join, and network/row transfer. The split inside MariaDB comes from
  `ANALYZE FORMAT=JSON`, which is a second run of the same statement. The note under
  the strip says so. The segments grow in order once per search. This is the only
  animation, and it shows the order of the stages. It is turned off when the system
  asks for reduced motion.
- **Path taken.** The panel lists the paths from the README (fast path, filtered with
  the vector index, filtered exact scan, exact fallback) and marks the one this search
  took. It decides from the real `EXPLAIN` output.
- **EXPLAIN.** The row that reads `chunks` through `idx_embedding` is marked. When no
  row uses it, the panel says that MariaDB computed every distance itself.
- **Compare mode.** Each passage shows `V K H`. A filled letter means that list also
  found the passage. Hover over or focus a passage, and the same passage is highlighted
  in the other lists. The line above the lists counts the overlaps. This shows the
  evaluation finding live: the methods often find different passages.
- **Findings page.** All numbers and charts are read from `results/` when the page
  opens. The charts are drawn in the browser in the same palette, so they switch with
  the theme. Fig. 1 is a dot plot (circle, diamond, open circle), so it still works
  without colour.

## What we left out on purpose

No gradients, no glass effects, no glowing cards, no hero banner, no pill buttons, no
emoji and no icon set. Corners are 1 to 2 px. Rules are 1 px hairlines. Spacing follows
one type scale (11, 12, 14, 17, 21, 28, 36 px). If a detail did not carry information,
we removed it.

## Keyboard and accessibility

`/` focuses the question, `Enter` searches and `Shift+Enter` adds a new line. Every
control has a visible focus ring in the accent colour. The method switch is a group of
radio buttons, so arrow keys work. The results area is a live region, so screen
readers announce new results. Charts and strips have text labels.
