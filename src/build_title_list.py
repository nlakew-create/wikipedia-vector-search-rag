"""Build data/article_titles.txt from Wikipedia categories.

For each category below, the longest articles (by page length) are taken,
up to the category's quota, so substantial articles win over one-line
stubs. Titles already in the file are kept first, duplicates are removed
and the list is capped at MAX_ARTICLES.

Category membership changes over time, so the committed
data/article_titles.txt (and data/articles.json, which pins each article
to a revision id) is what makes results reproducible, not this script.

    python src/build_title_list.py
"""

import time

from db import PROJECT_ROOT
from fetch_articles import api_get

MAX_ARTICLES = 300

# (category, how many of its longest articles to take)
CATEGORIES = [
    ("Planets of the Solar System", 10),
    ("Dwarf planets", 13),
    ("Moons of Jupiter", 15),
    ("Moons of Saturn", 12),
    ("Moons of Uranus", 10),
    ("Moons of Neptune", 6),
    ("Moons of Mars", 6),
    ("Moons of Pluto", 6),
    ("Missions to the Moon", 15),
    ("Missions to Mars", 12),
    ("Missions to Jupiter", 10),
    ("Missions to Saturn", 8),
    ("Missions to Mercury", 5),
    ("Voyager program", 6),
    ("Pioneer program", 6),
    ("Space telescopes", 20),
    ("Messier objects", 20),
    ("Local Group", 15),
    ("Galaxies", 12),
    ("Stars", 15),
    ("Stars with proper names", 15),
    ("Variable stars", 8),
    ("Comets", 10),
    ("Asteroids", 10),
    ("Near-Earth asteroids", 6),
    ("Black holes", 10),
    ("Nebulae", 10),
    ("Star clusters", 8),
    ("Exoplanets", 10),
    ("Meteor showers", 5),
]

SKIP_PREFIXES = ("List of", "Lists of", "Timeline of", "Outline of",
                 "Glossary of", "Fictional")


def longest_members(category, count):
    """The `count` longest articles (namespace 0) directly in a category."""
    pages = []
    parameters = {"action": "query", "generator": "categorymembers",
                  "gcmtitle": f"Category:{category}", "gcmnamespace": "0",
                  "gcmtype": "page", "gcmlimit": "max", "prop": "info"}
    while True:
        result = api_get(parameters)
        pages += result.get("query", {}).get("pages", [])
        if "continue" not in result:
            break
        parameters.update(result["continue"])
    # Skip redirects: a category can list a redirect to a list page.
    pages = [p for p in pages if not p.get("redirect")
             and not p["title"].startswith(SKIP_PREFIXES)]
    pages.sort(key=lambda p: p["length"], reverse=True)
    return [p["title"] for p in pages[:count]]


def main():
    path = PROJECT_ROOT / "data" / "article_titles.txt"
    titles = [t.strip() for t in path.read_text(encoding="utf-8").splitlines()
              if t.strip()]
    seen = set(titles)

    for category, count in CATEGORIES:
        added = 0
        for title in longest_members(category, count):
            if title not in seen and len(titles) < MAX_ARTICLES:
                titles.append(title)
                seen.add(title)
                added += 1
        print(f"{category:30} +{added}")
        time.sleep(0.5)

    path.write_text("\n".join(titles) + "\n", encoding="utf-8")
    print(f"Wrote {len(titles)} titles to {path.name}")


if __name__ == "__main__":
    main()
