"""The gate for the search: on a small set with known answers it must never get worse than it was.

The vectors are frozen, made once by text-embedding-3-small. `python -m scripts.eval_retrieval` shows the numbers.
"""

from pathlib import Path

import pytest

from app.eval.dataset import load_corpus, load_frozen, load_golden
from app.eval.metrics import reciprocal_rank
from app.eval.retrieval_eval import evaluate, frozen_embedder, rank, store
from app.services.chunks import split

EPSILON = 1e-9  # for the last digit of a sum, not for a search that got worse

SET = Path(__file__).parent / "eval"
CORPUS = load_corpus(SET / "corpus.json")
GOLDEN = load_golden(SET / "golden.json")
FROZEN = load_frozen(SET / "frozen_vectors.json")


@pytest.fixture
def embedder():
    return frozen_embedder(FROZEN, CORPUS)


@pytest.fixture
async def names(db, embedder):
    return await store(db, CORPUS, embedder)


def test_every_passage_and_question_has_a_frozen_vector():
    assert set(FROZEN["corpus"]) == set(CORPUS)
    assert set(FROZEN["queries"]) == {case.query for case in GOLDEN}
    assert FROZEN["synthetic"] is False


def test_the_vectors_belong_to_passages_as_podium_cuts_them():
    assert all(split(text) == [text] for text in CORPUS.values())


async def test_the_search_is_as_good_as_when_the_vectors_were_frozen(db, names, embedder):
    scores = await evaluate(db, names, GOLDEN, embedder)
    assert scores["mrr"] >= FROZEN["baseline"]["mrr"] - EPSILON
    assert scores["hit_rate_at_5"] >= FROZEN["baseline"]["hit_rate_at_5"] - EPSILON
    assert scores["hit_rate_at_3"] <= scores["hit_rate_at_5"]


async def test_words_alone_find_an_answer_to_every_question(db, names):
    assert (await evaluate(db, names, GOLDEN, None))["hit_rate_at_5"] == 1


async def test_vectors_that_belong_to_other_passages_fall_through_the_gate(db):
    first, *others = CORPUS
    mixed_up = dict(zip([*others, first], FROZEN["corpus"].values(), strict=True))
    wrong = frozen_embedder(FROZEN | {"corpus": mixed_up}, CORPUS)
    scores = await evaluate(db, await store(db, CORPUS, wrong), GOLDEN, wrong)
    assert scores["mrr"] < FROZEN["baseline"]["mrr"] - 0.05


async def test_a_ranking_turned_around_scores_lower(db, names, embedder):
    case = next(case for case in GOLDEN if len(case.relevant_ids) == 1)
    found = await rank(db, names, case.query, embedder)
    assert reciprocal_rank(found[::-1], case.relevant_ids) < reciprocal_rank(found, case.relevant_ids)
