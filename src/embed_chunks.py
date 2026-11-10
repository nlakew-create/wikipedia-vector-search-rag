"""Embed every chunk in data/chunks.json with the project's model (CPU).

Stops before embedding if any chunk is longer than the model can read.

    python src/embed_chunks.py
Writes data/embedded_chunks.json.
"""

import json
from pathlib import Path

from sentence_transformers import SentenceTransformer

from embedding_model import DIMENSIONS, MODEL_NAME

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main():
    input_file = PROJECT_ROOT / "data" / "chunks.json"
    chunks = json.loads(input_file.read_text(encoding="utf-8"))

    if not chunks:
        raise ValueError("No chunks found. Run chunk_articles.py first.")

    model = SentenceTransformer(MODEL_NAME, device="cpu")
    # Passages are embedded as they are: the query prefix is for
    # questions only (see embedding_model.py).
    texts = [chunk["content"] for chunk in chunks]

    # Check that the model can read each whole chunk.
    tokenized = model.tokenizer(
        texts,
        truncation=False,
        padding=False,
        return_length=True,
    )
    too_long = sum(
        length > model.max_seq_length
        for length in tokenized["length"]
    )

    if too_long:
        raise ValueError(
            f"{too_long} chunks exceed the model's "
            f"{model.max_seq_length}-token limit. "
            "Adjust chunking before generating embeddings."
        )

    embeddings = model.encode(
        texts,
        batch_size=16,
        show_progress_bar=True,
        normalize_embeddings=True,
    )

    if embeddings.shape != (len(chunks), DIMENSIONS):
        raise ValueError("Unexpected embedding dimensions.")

    for chunk, embedding in zip(chunks, embeddings):
        chunk["embedding"] = embedding.tolist()

    output_file = PROJECT_ROOT / "data" / "embedded_chunks.json"
    output_file.write_text(
        json.dumps(
            {"model": MODEL_NAME, "chunks": chunks},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print(f"Created embeddings for {len(chunks)} chunks with {MODEL_NAME}.")
    print(f"Each embedding contains {DIMENSIONS} numbers.")
    print(f"Saved to {output_file.name}")


if __name__ == "__main__":
    main()