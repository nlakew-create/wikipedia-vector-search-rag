"""Checks that the web app's database account can only read.

The app connects as `wikireader` (SELECT only; sql/init/reader_user.sh).
At startup it reads SHOW GRANTS FOR CURRENT_USER() and refuses to start
if the account can do more than read, unless APP_ALLOW_WRITE_ACCOUNT=1
(for a quick local try with the main account).
"""

import re

READ_ONLY = {"SELECT", "USAGE", "SHOW VIEW"}


def unsafe_privileges(grants):
    """Privileges in these GRANT lines that go beyond reading.

    A grant line we cannot read (for example a role grant, which has no
    ON clause) counts as unsafe: we cannot prove it is read-only.
    """
    unsafe = set()
    for grant in grants:
        match = re.match(r"GRANT (.+?) ON ", grant)
        if not match:
            unsafe.add(f"unrecognised grant: {grant[:60]}")
            continue
        for privilege in match.group(1).split(","):
            name = privilege.split("(")[0].strip().upper()
            if name not in READ_ONLY:
                unsafe.add(name)
        if "WITH GRANT OPTION" in grant.upper():
            unsafe.add("GRANT OPTION")
    return sorted(unsafe)


def account_grants(cursor):
    cursor.execute("SHOW GRANTS FOR CURRENT_USER()")
    return [next(iter(row.values())) for row in cursor.fetchall()]
