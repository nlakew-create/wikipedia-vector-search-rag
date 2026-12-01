"""data_version: a short fingerprint of the data a search runs on.

It hashes the article revision ids, the chunk count, the embedding
model, the vector index definition and mhnsw_ef_search. Files built from
the database (the star map; the results) can store it, and the app
marks them stale when the live database no longer matches.
"""

import hashlib
import json
import re


def compute(cursor, model, ef_search):
    """The fingerprint and its parts. `cursor` is a DictCursor."""
    cursor.execute("SELECT id, revision_id FROM articles ORDER BY id")
    revisions = [f"{r['id']}:{r['revision_id']}" for r in cursor.fetchall()]
    cursor.execute("SELECT COUNT(*) AS chunks FROM chunks")
    chunks = int(cursor.fetchone()["chunks"])
    cursor.execute("SHOW CREATE TABLE chunks")
    create = next(v for k, v in cursor.fetchone().items() if k != "Table")
    match = re.search(r"VECTOR KEY `idx_embedding` \(`embedding`\)\s*([^,\n]*)",
                      create)
    index = match.group(1).strip() if match else None
    parts = {"articles": len(revisions), "chunks": chunks, "model": model,
             "index": index, "ef_search": ef_search}
    digest = hashlib.sha256(json.dumps(
        {**parts, "revisions": revisions}, sort_keys=True).encode()).hexdigest()
    return {"data_version": digest[:12], **parts}
