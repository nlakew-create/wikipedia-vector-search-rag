"""The embedding model, in one place for every script.

BAAI/bge-small-en-v1.5 gives 384 numbers per text, like the earlier
all-MiniLM-L6-v2, so the VECTOR(384) column did not change. On our 102
evaluation questions it found the answer chunk in the top 5 for 0.77 of
the answerable questions (MiniLM: 0.67); see src/compare_models.py and
results/model_comparison.csv.

bge wants this prefix on search questions only, not on the stored
passages. Forgetting it does not raise an error; it silently lowers the
quality, so every query path builds its text with query_text().

Both models use the same uncased BERT tokenizer (checked: identical
tokens for all 10,417 chunks), so the chunks did not change either.
"""

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def query_text(question):
    return QUERY_PREFIX + question
