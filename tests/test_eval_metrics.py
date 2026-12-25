"""The scores for a ranking, worked out by hand on tiny examples."""

from app.eval.metrics import hit_rate_at_k, recall_at_k, reciprocal_rank

# ---- hit rate ----


def test_hit_rate_is_one_when_a_relevant_id_is_in_top_k():
    assert hit_rate_at_k(["a", "b", "c"], {"b"}, k=2) == 1.0


def test_hit_rate_is_zero_when_no_relevant_id_is_in_top_k():
    assert hit_rate_at_k(["a", "b", "c"], {"z"}, k=2) == 0.0


def test_hit_rate_ignores_relevant_ids_ranked_below_k():
    assert hit_rate_at_k(["a", "b", "c"], {"c"}, k=2) == 0.0


def test_hit_rate_handles_k_larger_than_the_ranked_list():
    assert hit_rate_at_k(["a", "b"], {"b"}, k=5) == 1.0


def test_hit_rate_is_zero_when_relevant_ids_is_empty():
    assert hit_rate_at_k(["a", "b", "c"], set(), k=2) == 0.0


# ---- recall ----


def test_recall_is_one_when_the_only_relevant_id_is_in_top_k():
    assert recall_at_k(["a", "b", "c"], {"b"}, k=2) == 1.0


def test_recall_counts_fraction_of_relevant_in_top_k():
    assert recall_at_k(["a", "b", "c"], {"b", "c"}, k=2) == 0.5


def test_recall_is_zero_when_relevant_ids_is_empty():
    assert recall_at_k(["a", "b", "c"], set(), k=2) == 0.0


def test_recall_at_k_equals_three_captures_more_than_at_two():
    ranked, relevant = ["a", "b", "c", "d"], {"b", "c"}
    assert recall_at_k(ranked, relevant, k=2) == 0.5
    assert recall_at_k(ranked, relevant, k=3) == 1.0


def test_recall_handles_k_larger_than_the_ranked_list():
    assert recall_at_k(["a", "b"], {"a", "b"}, k=5) == 1.0


# ---- reciprocal rank ----


def test_reciprocal_rank_is_half_when_first_relevant_is_at_rank_two():
    assert reciprocal_rank(["x", "b"], {"b"}) == 0.5


def test_reciprocal_rank_is_one_when_first_relevant_is_at_rank_one():
    assert reciprocal_rank(["b", "x"], {"b"}) == 1.0


def test_reciprocal_rank_is_zero_when_no_relevant_id_is_present():
    assert reciprocal_rank(["x", "y"], {"b"}) == 0.0


def test_reciprocal_rank_uses_the_first_relevant_id_only():
    assert reciprocal_rank(["x", "b", "c"], {"b", "c"}) == 0.5


def test_reciprocal_rank_is_zero_when_relevant_ids_is_empty():
    assert reciprocal_rank(["a", "b", "c"], set()) == 0.0


# ---- odd rankings ----


def test_metrics_do_not_error_on_empty_ranked_list():
    assert hit_rate_at_k([], {"b"}, k=3) == 0.0
    assert recall_at_k([], {"b"}, k=3) == 0.0
    assert reciprocal_rank([], {"b"}) == 0.0


def test_metrics_handle_duplicate_ids_in_ranked_list_without_error():
    assert hit_rate_at_k(["a", "a", "b"], {"b"}, k=3) == 1.0
    assert reciprocal_rank(["a", "a", "b"], {"b"}) == 1.0 / 3


def test_a_reversed_ranking_scores_strictly_lower_than_the_correct_ranking():
    relevant, correct, turned = {"d"}, ["d", "c", "b", "a"], ["a", "b", "c", "d"]
    assert reciprocal_rank(turned, relevant) < reciprocal_rank(correct, relevant)
    assert hit_rate_at_k(turned, relevant, k=2) < hit_rate_at_k(correct, relevant, k=2)
    assert recall_at_k(turned, relevant, k=2) < recall_at_k(correct, relevant, k=2)
