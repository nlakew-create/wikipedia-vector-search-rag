"""Check that Python can reach MariaDB with the settings in .env."""

from db import connect

connection = connect()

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