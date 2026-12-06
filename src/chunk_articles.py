"""Split every article in the database into overlapping chunks.

Windows of CHUNK_SIZE words overlap by OVERLAP words, and a window is
shortened until it fits MAX_TOKENS of the embedding model's tokenizer.

    python src/chunk_articles.py
Writes data/chunks.json.
"""

import json
from functools import lru_cache
from hashlib import sha256

from db import PROJECT_ROOT, connect
from embedding_model import MODEL_NAME

CHUNK_SIZE = 120
OVERLAP = 25
# bge-small reads up to 512 tokens; 256 is kept (the old model's limit)
# so the chunks stay the same as in every earlier measurement.
MAX_TOKENS = 256


@lru_cache(maxsize=1)
def tokenizer():
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(MODEL_NAME)


def model_token_count(text):
    return len(tokenizer().encode(text, truncation=False))


def split_text(text, count_tokens=model_token_count):
    """Split text into windows of CHUNK_SIZE words that overlap by OVERLAP
    words. A window is shortened, word by word, until count_tokens says
    it fits MAX_TOKENS (the tests pass a simple word counter)."""
    words = text.split()
    chunks = []
    start = 0

    while start < len(words):
        end = min(start + CHUNK_SIZE, len(words))

        # Shorten this chunk until it fits the model.
        while end > start:
            piece = " ".join(words[start:end])
            if count_tokens(piece) <= MAX_TOKENS:
                break

            end -= 1

        if end == start:
            raise ValueError("A single word exceeds the token limit.")

        chunks.append(piece)

        if end == len(words):
            break

        start = max(start + 1, end - OVERLAP)

    return chunks


def main():
    connection = connect()

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, title, content FROM articles ORDER BY id"
            )
            articles = cursor.fetchall()
    finally:
        connection.close()

    all_chunks = []

    for article_id, title, content in articles:
        source_sha256 = sha256(content.encode("utf-8")).hexdigest()
        pieces = split_text(content)

        for index, piece in enumerate(pieces):
            all_chunks.append({
                "article_id": article_id,
                "title": title,
                "source_sha256": source_sha256,
                "chunk_index": index,
                "content": piece,
            })

        print(f"{title}: {len(pieces)} chunks")

    output = PROJECT_ROOT / "data" / "chunks.json"
    output.write_text(
        json.dumps(all_chunks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Saved {len(all_chunks)} chunks to {output.name}")


if __name__ == "__main__":
    main()