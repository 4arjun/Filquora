from decimal import Decimal

import pytest
from filquora_evaluation.metrics import Item, Population, Predictions, fact_scores, text_scores


def test_duplicates_and_coverage() -> None:
    ref = Item(slot="a", value=Decimal("0"))
    missing = Item(slot="b", value=Decimal("3"))
    rows = Population(scope=("a", "b", "c"), items=(ref, missing))
    output = Predictions(
        items=(
            ref,
            ref,
            Item(slot="c", value=Decimal("10")),
            Item(slot="unreviewed", value=None, abstained=True),
        )
    )
    scores, counts = fact_scores(rows, output)
    assert counts == {"duplicates": 1, "unmatched_in_scope": 1, "outside_scope": 1}
    assert scores["numeric_exact"].score == 0
    assert scores["missing_fact_rate"].score == 0.5
    assert scores["currency_accuracy"].score is None
    assert scores["correct_abstention"].run == "insufficient_ground_truth"


def test_text_errors() -> None:
    scores = text_scores("one two", "one six")
    assert scores["word_error_rate"].score == 0.5
    assert scores["character_error_rate"].score == pytest.approx(3 / 7)
    assert text_scores("zero", "")["character_error_rate"].score == 1
    assert text_scores("", "")["word_error_rate"].score is None


def test_exponent_digits_stay_compact() -> None:
    from filquora_evaluation.metrics import digits

    assert digits(Decimal("1E+100000000")) == (0, (1,), 100000000)
    assert digits(Decimal("1.00")) == digits(Decimal("100"))
    assert digits(Decimal("0.0010")) != digits(Decimal("0.010"))
