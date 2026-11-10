"""Check that the embedding model loads and turns a sentence into a vector.

    python src/check_embedding.py
"""

from sentence_transformers import SentenceTransformer

from embedding_model import MODEL_NAME

model = SentenceTransformer(MODEL_NAME, device="cpu")

text = "Saturn is a planet with rings."

embedding = model.encode(text, normalize_embeddings=True)

print("Embedding created successfully!")
print("Number of dimensions:", len(embedding))
print("First five numbers:", embedding[:5])