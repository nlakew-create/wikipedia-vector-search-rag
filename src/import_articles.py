import json
import os
from datetime import datetime
from pathlib import Path

import pymysql
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def main():
    articles_file = PROJECT_ROOT / "data" / "articles.json"
    articles = json.loads(articles_file.read_text(encoding="utf-8"))

    connection = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="wikiuser",
        password=os.environ["MARIADB_PASSWORD"],
        database="wikipedia",
        charset="utf8mb4",
        connect_timeout=10,
    )

    imported = 0

    try:
        with connection.cursor() as cursor:
            for article in articles:
                cursor.execute(
                    "SELECT id FROM articles WHERE page_id = %s",
                    (article["page_id"],),
                )
                row = cursor.fetchone()

                if row:
                    article_id = row[0]
                    print(f"Already stored: {article['title']}")
                else:
                    last_edited = datetime.fromisoformat(
                        article["last_edited"].replace("Z", "+00:00")
                    ).replace(tzinfo=None)

                    cursor.execute(
                        """
                        INSERT INTO articles
                            (page_id, title, url, content,
                             word_count, last_edited)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            article["page_id"],
                            article["title"],
                            article["url"],
                            article["content"],
                            article["word_count"],
                            last_edited,
                        ),
                    )
                    article_id = cursor.lastrowid
                    imported += 1

                for category in article.get("categories", []):
                    cursor.execute(
                        """
                        INSERT IGNORE INTO article_categories
                            (article_id, category)
                        VALUES (%s, %s)
                        """,
                        (article_id, category),
                    )

        connection.commit()
        print(f"Successfully imported {imported} new articles.")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    main()