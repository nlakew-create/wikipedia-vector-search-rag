"""Recalculate standard chunk Recall@10 from the fixed archived search run.

After the README quick start has generated data/chunks.json:
    python src/reconstruct_archived_recall.py --output /tmp/archived-recall.csv
"""

import argparse
import csv
from hashlib import sha256
import io
import json
from collections import defaultdict
from pathlib import Path

from evaluate_search import K, PROJECT_ROOT, RESULTS_DIR, SYSTEMS, load_questions


ARCHIVE_SHA256 = "c7630f1dd8fe5c3611b1bb4670d120986e343800265475e77e6c051ed034653d"


def reconstruct(archive, chunks, questions):
    passages = defaultdict(list)
    for chunk in chunks:
        passages[chunk["title"]].append(chunk["content"].lower())

    relevant_counts = {}
    for question in questions:
        if question["type"] == "unanswerable":
            continue
        labels = {title: question["answer_phrases"]
                  for title in question["expected_articles"]}
        labels.update(question.get("also_relevant", {}))
        relevant_counts[question["id"]] = 0
        for title, phrases in labels.items():
            terms = [phrase.lower() for phrase in phrases]
            matched = sum(any(term in content for term in terms)
                          for content in passages[title])
            if not matched:
                raise ValueError(f"{question['id']}: no labeled chunks for {title}")
            relevant_counts[question["id"]] += matched

    seen = set()
    for row in archive:
        question_id, system = row["id"], row["system"]
        if question_id not in relevant_counts or system not in SYSTEMS:
            continue
        key = (question_id, system)
        if key in seen:
            raise ValueError(f"Duplicate archived row: {key}")
        seen.add(key)
        relevant = relevant_counts[question_id]
        capped = min(relevant, K)
        ratio = float(row[f"chunk_recall@{K}"])
        hits = round(ratio * capped)
        if not 0 <= hits <= capped or abs(ratio - hits / capped) > 1e-8:
            raise ValueError(f"Chunk labels do not match the archived ratio: {key}")
        yield {
            "id": question_id,
            "type": row["type"],
            "system": system,
            f"relevant_in_top_{K}": hits,
            "labeled_relevant_chunks": relevant,
            f"chunk_recall@{K}": hits / relevant,
        }

    if len(seen) != len(relevant_counts) * len(SYSTEMS):
        raise ValueError("Archived answerable question results are incomplete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    archived_path = RESULTS_DIR / "eval_per_question.csv"
    output = args.output.resolve()
    if output == archived_path.resolve():
        parser.error("Choose an output path other than the original archive")
    archive_text = archived_path.read_text(encoding="utf-8").replace("\n", "\r\n")
    if sha256(archive_text.encode("utf-8")).hexdigest() != ARCHIVE_SHA256:
        parser.error("Restore the committed evaluation archive before reconstructing")
    chunks_path = PROJECT_ROOT / "data/chunks.json"
    if not chunks_path.is_file():
        parser.error("Run the README quick start to generate data/chunks.json first")
    with chunks_path.open(encoding="utf-8") as file:
        chunks = json.load(file)
    rows = list(reconstruct(csv.DictReader(io.StringIO(archive_text)),
                            chunks, load_questions()))
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
