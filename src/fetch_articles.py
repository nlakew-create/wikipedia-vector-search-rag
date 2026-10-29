"""Download the articles listed in data/article_titles.txt from the
MediaWiki API: plain text, metadata, categories and outgoing links.

Writes data/articles.json.
"""

import json
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parent.parent
API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = (
    "MariaDBHackathon2026/0.2 "
    "(https://github.com/nlakew-create/mariadb-hackathon-2026)"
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
    """Fetch a list property (categories or links), following the API's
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
    # Namespace 0 = articles only (no Talk:, File:, Template: pages).
    links = fetch_list(page["title"], "links", "pllimit",
                       {"plnamespace": "0"})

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


def main():
    titles_file = PROJECT_ROOT / "data" / "article_titles.txt"
    titles = [t.strip() for t in
              titles_file.read_text(encoding="utf-8").splitlines()
              if t.strip()]
    articles = []

    for title in titles:
        article = fetch_article(title)
        articles.append(article)
        print(f"Downloaded: {article['title']} "
              f"({len(article['categories'])} categories, "
              f"{len(article['links'])} links)")
        time.sleep(1)  # be polite to the Wikipedia API

    output = PROJECT_ROOT / "data" / "articles.json"
    output.write_text(
        json.dumps(articles, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(articles)} articles to {output.name}")


if __name__ == "__main__":
    main()
