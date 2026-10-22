import json
from pathlib import Path

from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


def main():
    input_file = PROJECT_ROOT / "data" / "chunks.json"
    chunks = json.loads(input_file.read_text(encoding="utf-8"))

    if not chunks:
        raise ValueError("No chunks found. Run chunk_articles.py first.")

    model = SentenceTransformer(MODEL_NAME, device="cpu")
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

    if embeddings.shape != (len(chunks), 384):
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

    print(f"Created embeddings for {len(chunks)} chunks.")
    print("Each embedding contains 384 numbers.")
    print(f"Saved to {output_file.name}")


if __name__ == "__main__":
    main()