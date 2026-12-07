"""Download the articles listed in data/article_titles.txt from the
MediaWiki API: plain text, metadata, categories and outgoing links.

Writes data/articles.json.

    python src/fetch_articles.py               # only titles not yet in the file
    python src/fetch_articles.py --latest      # everything, latest revisions
    python src/fetch_articles.py --links-only  # only refresh the links of the
                                               # revisions already in the file

Articles already in data/articles.json keep their revision (pinned), so
re-running it after adding titles does not change existing articles, and
their chunks, embeddings and evaluation labels stay valid.
"""

import argparse
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parent.parent
API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = (
    "WikipediaVectorSearchRAG/0.2 "
    "(https://github.com/nlakew-create/wikipedia-vector-search-rag; "
    "student project, contact through GitHub issues)"
)


def api_get(parameters):
    request = Request(
        API_URL + "?" + urlencode({"format": "json", "formatversion": "2",
                                   **parameters}),
        headers={"User-Agent": USER_AGENT},
    )
    with urlopen(request, timeout=60) as response:
        result = json.load(response)

    if "error" in result:
        raise RuntimeError(result["error"])
    return result


def fetch_list(title, prop, limit_key, extra):
    """Fetch a list property (e.g. categories), following the API's
    'continue' token until every page of results has been read."""
    items = []
    parameters = {"action": "query", "prop": prop, "titles": title,
                  "redirects": "1", limit_key: "max", **extra}

    while True:
        result = api_get(parameters)
        page = result["query"]["pages"][0]
        items.extend(entry["title"] for entry in page.get(prop, []))

        if "continue" not in result:
            return items
        parameters.update(result["continue"])


# [[Target]], [[Target|label]], [[Target#Section|label]]. The label may
# not contain brackets, so a File: caption with a link inside it does not
# swallow that inner link.
WIKILINK = re.compile(r"\[\[([^\[\]|]+?)(?:\|[^\[\]]*)?\]\]")

# Prefixes that mean "not an article" (namespace 0). Lower-case prefixes
# such as "wikt:" or "fr:" are interwiki or language links.
OTHER_NAMESPACES = {
    "talk", "user", "user talk", "wikipedia", "wp", "project", "file",
    "image", "media", "mediawiki", "template", "help", "category",
    "portal", "draft", "module", "special", "timedtext", "book",
    "education program", "gadget", "topic", "mos",
}


def wikitext_links(wikitext, own_title=None):
    """Article titles linked from the article's own wikitext.

    Links that come from templates ({{Solar System}} navigation boxes,
    {{Main|...}} hatnotes) are not in the wikitext as [[...]], so they
    are not included. Titles are normalised the way MediaWiki does:
    underscores become spaces and the first letter is upper case.
    """
    links = set()
    for match in WIKILINK.finditer(wikitext):
        target = match.group(1).split("#", 1)[0]
        target = " ".join(target.replace("_", " ").split()).lstrip(":")
        if not target:
            continue  # [[#Section]] links to the same page
        prefix, colon, _ = target.partition(":")
        if colon and (prefix.strip().lower() in OTHER_NAMESPACES
                      or prefix.islower()):
            continue
        target = target[0].upper() + target[1:]
        if target != own_title:
            links.add(target)
    return sorted(links)


def fetch_links(revision_id, title):
    result = api_get({"action": "parse", "oldid": revision_id,
                      "prop": "wikitext"})
    return wikitext_links(result["parse"]["wikitext"], title)


def resolve_titles(titles):
    """Map each title to its canonical article title, following
    normalisation and redirects ([[Ganymede]] -> "Ganymede (moon)").
    The API accepts 50 titles per request. Titles that are not redirects
    (or do not exist) map to themselves."""
    canonical = {}
    titles = sorted(set(titles))
    for start in range(0, len(titles), 50):
        batch = titles[start:start + 50]
        result = api_get({"action": "query", "titles": "|".join(batch),
                          "redirects": "1"})["query"]
        normalized = {n["from"]: n["to"]
                      for n in result.get("normalized", [])}
        redirects = {r["from"]: r["to"] for r in result.get("redirects", [])}
        for title in batch:
            name = normalized.get(title, title)
            canonical[title] = redirects.get(name, name)
        time.sleep(0.2)
    return canonical


def resolve_links(articles):
    """Replace every article's link targets with canonical titles."""
    canonical = resolve_titles(t for a in articles for t in a["links"])
    for article in articles:
        article["links"] = sorted({canonical[t] for t in article["links"]}
                                  - {article["title"]})
    changed = sum(source != target for source, target in canonical.items())
    print(f"Resolved {len(canonical)} link targets; {changed} were "
          "redirects or non-canonical spellings.")


def fetch_article(title):
    result = api_get({
        "action": "query",
        "prop": "extracts|info|revisions",
        "explaintext": "1",
        "inprop": "url",
        "rvprop": "ids|timestamp",
        "redirects": "1",
        "titles": title,
    })

    page = result["query"]["pages"][0]
    if "missing" in page or not page.get("extract", "").strip():
        raise ValueError(f"No article text found for: {title}")

    # Hidden categories are maintenance tags ("Articles with short
    # description"), not topics, so they are left out.
    categories = fetch_list(page["title"], "categories", "cllimit",
                            {"clshow": "!hidden"})
    # Links from the same revision's wikitext. prop=links would also
    # return every link in transcluded navigation boxes, which made
    # almost every article link to every other one.
    links = fetch_links(page["revisions"][0]["revid"], page["title"])

    return {
        "page_id": page["pageid"],
        "title": page["title"],
        "url": page["fullurl"],
        "revision_id": page["revisions"][0]["revid"],
        "last_edited": page["revisions"][0]["timestamp"],
        "content": page["extract"],
        "word_count": len(page["extract"].split()),
        "categories": [c.removeprefix("Category:") for c in categories],
        "links": links,
    }


def refresh_links(output):
    """Re-read the links of the revisions already in articles.json, so
    the text (and the chunks and embeddings made from it) stay the same."""
    articles = json.loads(output.read_text(encoding="utf-8"))
    for article in articles:
        article["links"] = fetch_links(article["revision_id"],
                                       article["title"])
        print(f"Links: {article['title']} ({len(article['links'])})")
        time.sleep(1)
    return articles


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--links-only", action="store_true",
                        help="only refresh links for the stored revisions")
    parser.add_argument("--latest", action="store_true",
                        help="download every article again (latest "
                             "revisions) instead of keeping pinned ones")
    args = parser.parse_args()
    output = PROJECT_ROOT / "data" / "articles.json"
    if args.links_only:
        articles = refresh_links(output)
        resolve_links(articles)
        output.write_text(json.dumps(articles, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        print(f"Updated links of {len(articles)} articles in {output.name}")
        return

    titles_file = PROJECT_ROOT / "data" / "article_titles.txt"
    titles = [t.strip() for t in
              titles_file.read_text(encoding="utf-8").splitlines()
              if t.strip()]
    pinned = {}
    if output.exists() and not args.latest:
        pinned = {a["title"]: a for a in
                  json.loads(output.read_text(encoding="utf-8"))}

    articles, new = [], []
    for title in titles:
        if title in pinned:
            articles.append(pinned[title])
            continue
        article = fetch_article(title)
        if article["title"] != title:
            print(f"Note: '{title}' redirects to '{article['title']}'. Put "
                  "the target title in article_titles.txt, or it is "
                  "downloaded again on every run.")
        if any(a["page_id"] == article["page_id"] for a in articles):
            print(f"Skipped: {title} (same page as another title)")
            continue
        articles.append(article)
        new.append(article)
        print(f"Downloaded {len(new)}: {article['title']} "
              f"({len(article['categories'])} categories, "
              f"{len(article['links'])} links)")
        time.sleep(1)  # be polite to the Wikipedia API

    print(f"Kept {len(articles) - len(new)} pinned articles, "
          f"downloaded {len(new)}.")
    if new:
        resolve_links(new)
    output.write_text(
        json.dumps(articles, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(articles)} articles to {output.name}")


if __name__ == "__main__":
    main()
