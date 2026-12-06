from evaluate_search import SYSTEMS, timed_system_order
from reconstruct_archived_recall import reconstruct


def test_timing_order_gives_every_method_a_turn_at_each_position():
    orders = [timed_system_order(i, repeat) for i in range(len(SYSTEMS))
              for repeat in range(len(SYSTEMS))]
    for position in range(len(SYSTEMS)):
        assert sorted(order[position] for order in orders) == sorted(SYSTEMS * len(SYSTEMS))


def test_reconstruction_uses_all_labeled_chunks_as_denominator():
    questions = [{"id": "q", "expected_articles": ["A"], "answer_phrases": ["answer"],
                  "type": "named"}]
    chunks = [{"title": "A", "content": "Answer here"}] * 20
    archive = [{"id": "q", "type": "named", "system": method,
                "chunk_recall@10": "0.5"} for method in SYSTEMS]
    rows = list(reconstruct(archive, chunks, questions))
    assert len(rows) == len(SYSTEMS)
    assert all(r["relevant_in_top_10"] == 5 and r["chunk_recall@10"] == 0.25
               for r in rows)
