import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv

project_root = Path(__file__).resolve().parent.parent
load_dotenv(project_root / ".env")

connection = pymysql.connect(
    host="127.0.0.1",
    port=3306,
    user="wikiuser",
    password=os.environ["MARIADB_PASSWORD"],
    database="wikipedia",
    connect_timeout=10,
)

try:
    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION(), DATABASE(), CURRENT_USER();")
        version, database, user = cursor.fetchone()

    print("Connected successfully!")
    print("MariaDB version:", version)
    print("Database:", database)
    print("User:", user)
finally:
    connection.close()