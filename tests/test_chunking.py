"""split_text: word windows with overlap, shortened to fit the token limit.

A whitespace token counter replaces the model's tokenizer, so these tests
need no download.
"""

import pytest

from chunk_articles import CHUNK_SIZE, OVERLAP, split_text


def words(n):
    return " ".join(f"w{i}" for i in range(n))


def count_words(text):
    return len(text.split())


def test_short_text_is_one_chunk():
    assert split_text(words(10), count_words) == [words(10)]


def test_empty_text_has_no_chunks():
    assert split_text("", count_words) == []


def test_windows_have_chunk_size_and_overlap():
    chunks = split_text(words(300), count_words)
    first, second = chunks[0].split(), chunks[1].split()
    assert len(first) == CHUNK_SIZE
    # The next chunk starts OVERLAP words before the end of the previous one.
    assert second[:OVERLAP] == first[-OVERLAP:]


def test_every_word_is_covered_in_order():
    text = words(1000)
    chunks = split_text(text, count_words)
    assert chunks[0].split()[0] == "w0"
    assert chunks[-1].split()[-1] == "w999"
    seen = []
    for chunk in chunks:
        for word in chunk.split():
            if word not in seen:
                seen.append(word)
    assert seen == text.split()


def test_chunk_is_shortened_to_fit_the_token_limit():
    # Each word counts as 3 tokens: 120 words = 360 tokens > 256.
    def count_three(text):
        return 3 * len(text.split())

    chunks = split_text(words(200), count_three)
    assert all(count_three(c) <= 256 for c in chunks)
    assert len(chunks[0].split()) == 256 // 3


def test_a_word_longer_than_the_limit_is_an_error():
    with pytest.raises(ValueError, match="token limit"):
        split_text("x", lambda text: 10_000)
