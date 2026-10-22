from sentence_transformers import SentenceTransformer

model = SentenceTransformer(
    "sentence-transformers/all-MiniLM-L6-v2",
    device="cpu",
)

text = "Saturn is a planet with rings."

embedding = model.encode(text, normalize_embeddings=True)

print("Embedding created successfully!")
print("Number of dimensions:", len(embedding))
print("First five numbers:", embedding[:5])