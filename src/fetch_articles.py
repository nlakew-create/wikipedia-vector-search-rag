import json
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parent.parent
API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = (
    "MariaDBHackathon2026/0.1 "
    "(https://github.com/nlakew-create/mariadb-hackathon-2026)"
)


def fetch_article(title):
    parameters = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "prop": "extracts|info|revisions|categories",
        "cllimit": "max",
        "clshow": "!hidden",
        "explaintext": "1",
        "inprop": "url",
        "rvprop": "ids|timestamp",
        "redirects": "1",
        "titles": title,
    }

    request = Request(
        API_URL + "?" + urlencode(parameters),
        headers={"User-Agent": USER_AGENT},
    )

    with urlopen(request, timeout=60) as response:
        result = json.load(response)

    if "error" in result:
        raise RuntimeError(result["error"])

    page = result["query"]["pages"][0]
    if "missing" in page or not page.get("extract", "").strip():
        raise ValueError(f"No article text found for: {title}")

    return {
        "page_id": page["pageid"],
        "title": page["title"],
        "url": page["fullurl"],
        "revision_id": page["revisions"][0]["revid"],
        "last_edited": page["revisions"][0]["timestamp"],
        "content": page["extract"],
        "word_count": len(page["extract"].split()),
        "categories": [
            c["title"].removeprefix("Category:")
            for c in page.get("categories", [])
        ],
    }


def main():
    titles_file = PROJECT_ROOT / "data" / "article_titles.txt"
    titles = titles_file.read_text(encoding="utf-8").splitlines()
    articles = []

    for title in titles:
        if not title.strip():
            continue
        article = fetch_article(title.strip())
        articles.append(article)
        print(f"Downloaded: {article['title']}")
        time.sleep(1)

    output = PROJECT_ROOT / "data" / "articles.json"
    output.write_text(
        json.dumps(articles, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(articles)} articles to {output.name}")


if __name__ == "__main__":
    main()