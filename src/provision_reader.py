"""Reconcile the dedicated web reader using the local MariaDB socket."""

import hashlib
import os

import pymysql


def provision(connection, password):
    if not password:
        raise ValueError("Set WIKIREADER_PASSWORD in .env before provisioning the web app.")
    # MariaDB 11.8's account DDL expects a hash literal. The driver binds
    # that value to fixed SQL and the plaintext never goes to the server.
    first = hashlib.sha1(password.encode("utf-8")).digest()
    password_hash = "*" + hashlib.sha1(first).hexdigest().upper()
    with connection.cursor() as cursor:
        cursor.execute("CREATE USER IF NOT EXISTS 'wikireader'@'%' ACCOUNT LOCK")
        cursor.execute("ALTER USER 'wikireader'@'%%' "
                       "IDENTIFIED VIA mysql_native_password USING %s ACCOUNT LOCK",
                       (password_hash,))
        # Remove legacy database grants, including any wildcard database
        # grants. Unqualified table names resolve in the selected database.
        cursor.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'wikireader'@'%'")
        cursor.execute("GRANT SELECT ON articles TO 'wikireader'@'%'")
        cursor.execute("GRANT SELECT ON article_categories TO 'wikireader'@'%'")
        cursor.execute("GRANT SELECT ON article_links TO 'wikireader'@'%'")
        cursor.execute("GRANT SELECT ON chunks TO 'wikireader'@'%'")
        cursor.execute("ALTER USER 'wikireader'@'%' ACCOUNT UNLOCK")


def main():
    password = os.environ.get("WIKIREADER_PASSWORD")
    if not password:
        raise SystemExit("Set WIKIREADER_PASSWORD in .env before starting the web app.")
    try:
        connection = pymysql.connect(
            unix_socket=os.environ.get("MARIADB_SOCKET", "/run/mysqld/mysqld.sock"),
            user="root",
            password=os.environ["MARIADB_ROOT_PASSWORD"].encode("utf-8"),
            database=os.environ["MARIADB_DATABASE"],
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=10,
        )
        with connection:
            provision(connection, password)
    except pymysql.MySQLError as exc:
        # Never print a server error message that might contain credentials.
        raise SystemExit(f"Could not provision the database reader (MariaDB error {exc.args[0]}).")
    print("Web database reader is ready (SELECT on four project tables).")


if __name__ == "__main__":
    main()
