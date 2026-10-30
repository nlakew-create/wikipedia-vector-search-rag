import json

from transformers import AutoTokenizer

from db import PROJECT_ROOT, connect
from embedding_model import MODEL_NAME

CHUNK_SIZE = 120
OVERLAP = 25

TOKENIZER = AutoTokenizer.from_pretrained(MODEL_NAME)
# bge-small reads up to 512 tokens; 256 is kept (the old model's limit)
# so the chunks stay the same as in every earlier measurement.
MAX_TOKENS = 256


def split_text(text):
    words = text.split()
    chunks = []
    start = 0

    while start < len(words):
        end = min(start + CHUNK_SIZE, len(words))

        # Shorten this chunk until it fits the model.
        while end > start:
            piece = " ".join(words[start:end])
            token_count = len(
                TOKENIZER.encode(piece, truncation=False)
            )

            if token_count <= MAX_TOKENS:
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
        pieces = split_text(content)

        for index, piece in enumerate(pieces):
            all_chunks.append({
                "article_id": article_id,
                "title": title,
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