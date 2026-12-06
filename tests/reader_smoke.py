"""Integration check for the provisioned Compose reader (used by CI)."""

import os

import pymysql


def main():
    with pymysql.connect(
        host="127.0.0.1",
        port=int(os.environ["DB_PORT"]),
        user="wikireader",
        password=os.environ["WIKIREADER_PASSWORD"].encode("utf-8"),
        database=os.environ["MARIADB_DATABASE"],
        connect_timeout=5,
    ) as connection, connection.cursor() as cursor:
        for query in (
            "SELECT COUNT(*) FROM articles",
            "SELECT COUNT(*) FROM article_categories",
            "SELECT COUNT(*) FROM article_links",
            "SELECT COUNT(*) FROM chunks",
        ):
            cursor.execute(query)
            assert cursor.fetchone() == (0,)
        for query in ("DELETE FROM articles WHERE 1=0", "SELECT User FROM mysql.global_priv"):
            try:
                cursor.execute(query)
            except pymysql.MySQLError as exc:
                assert exc.args[0] == 1142, exc.args[0]
            else:
                raise AssertionError("Reader could run a forbidden statement")


if __name__ == "__main__":
    main()
