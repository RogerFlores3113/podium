"""Scores for one ranking: the ids a search found, best first, against the ids it should have found."""


def hit_rate_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """1.0 when at least one of the right passages is among the first k, else 0.0."""
    return 1.0 if relevant_ids & set(ranked_ids[:k]) else 0.0


def recall_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """How many of the right passages are among the first k. 0.0 when there is nothing to find."""
    if not relevant_ids:
        return 0.0
    return len(relevant_ids & set(ranked_ids[:k])) / len(relevant_ids)


def reciprocal_rank(ranked_ids: list[str], relevant_ids: set[str]) -> float:
    """1.0 when the first right passage is in place one, 0.5 for place two, and so on. 0.0 when none was found."""
    for rank, candidate_id in enumerate(ranked_ids, start=1):
        if candidate_id in relevant_ids:
            return 1.0 / rank
    return 0.0
