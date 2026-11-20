"""Versioned evaluator. Stable annotated slots are explicit inputs to these scorers."""

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Literal, Protocol, Self, TypeVar

from filquora_financial_types.types import Amount, Name, StrictModel
from pydantic import model_validator

T = TypeVar("T")


def edits(reference: Sequence[T], prediction: Sequence[T]) -> int:
    if len(prediction) > len(reference):
        return edits(prediction, reference)
    row = list(range(len(prediction) + 1))
    for i, a in enumerate(reference, 1):
        prev = row
        row = [i]
        for j, b in enumerate(prediction, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (a != b)))
    return row[-1]


class Metric(StrictModel):
    implementation: Literal["implemented", "NOT IMPLEMENTED"]
    run: Literal["measured", "insufficient_ground_truth", "not_run"]
    population: str
    numerator: int | None
    denominator: int | None
    score: float | None


def counted(n: int, d: int, population: str) -> Metric:
    return Metric(
        implementation="implemented",
        run="measured" if d else "insufficient_ground_truth",
        population=population,
        numerator=n,
        denominator=d,
        score=n / d if d else None,
    )


def inactive(name: str, implemented: bool = False) -> Metric:
    return Metric(
        implementation="implemented" if implemented else "NOT IMPLEMENTED",
        run="not_run",
        population=name,
        numerator=None,
        denominator=None,
        score=None,
    )


Reference = TypeVar("Reference", contravariant=True)
Prediction = TypeVar("Prediction", contravariant=True)


class MetricV1(Protocol[Reference, Prediction]):
    def evaluate(self, reference: Reference, prediction: Prediction) -> Metric: ...


def text_scores(reference: str, prediction: str) -> dict[str, Metric]:
    # PDF extraction can append a final line ending. Preserve internal spaces and case.
    r, p = (s.replace("\r\n", "\n").rstrip("\n") for s in (reference, prediction))
    return {
        "character_error_rate": counted(edits(r, p), len(r), "reference characters"),
        "word_error_rate": counted(
            edits(r.split(), p.split()), len(r.split()), "reference whitespace-delimited words"
        ),
    }


class Item(StrictModel):
    slot: Name
    value: Amount | None
    entity: str | None = None
    period: str | None = None
    currency: str | None = None
    unit: str | None = None
    abstained: bool = False

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.abstained == (self.value is not None):
            raise ValueError("each material slot needs a value or explicit abstention")
        return self


class Population(StrictModel):
    schema_version: Literal["1"] = "1"
    scope: tuple[Name, ...]
    items: tuple[Item, ...]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if (
            len(set(self.scope)) != len(self.scope)
            or len({a.slot for a in self.items}) != len(self.items)
            or not {i.slot for i in self.items} <= set(self.scope)
        ):
            raise ValueError("invalid annotation population")
        return self


class Predictions(StrictModel):
    schema_version: Literal["1"] = "1"
    items: tuple[Item, ...]


def digits(v: Decimal) -> tuple[int, tuple[int, ...], int]:
    # Represent zero runs by length, including for scientific notation.
    _, coefficient, exponent = v.as_tuple()
    if not isinstance(exponent, int):
        raise ValueError("finite digits required")
    if v.is_zero():
        return (1 + max(0, -exponent), (), 0)
    end = len(coefficient)
    while coefficient[end - 1] == 0:
        end -= 1
    return (
        max(0, 1 - len(coefficient) - exponent),
        coefficient[:end],
        len(coefficient) - end + max(0, exponent),
    )


def fact_scores(pop: Population, pred: Predictions) -> tuple[dict[str, Metric], dict[str, int]]:
    by_slot: dict[str, list[Item]] = defaultdict(list)
    scope = set(pop.scope)
    outside = 0
    for p in pred.items:
        if p.slot in scope:
            by_slot[p.slot].append(p)
        else:
            outside += 1
    keys = (
        "numeric_exact",
        "digit_sequence_exact",
        "sign_accuracy",
        "entity_accuracy",
        "period_accuracy",
        "unit_accuracy",
        "currency_accuracy",
        "missing_fact_rate",
        "correct_abstention",
    )
    counts = {key: [0, 0] for key in keys}

    def add(key: str, success: bool) -> None:
        counts[key][0] += int(success)
        counts[key][1] += 1

    for ref in pop.items:
        matches = by_slot.get(ref.slot, [])
        got = matches[0] if len(matches) == 1 else None
        val = got.value if got else None
        if ref.abstained:
            add("correct_abstention", bool(got and got.abstained))
            continue
        assert ref.value is not None
        add("missing_fact_rate", not matches or all(m.abstained for m in matches))
        add("numeric_exact", val == ref.value)
        add("digit_sequence_exact", val is not None and digits(val) == digits(ref.value))
        add("sign_accuracy", val is not None and val.is_signed() == ref.value.is_signed())
        for attr in ("entity", "period", "unit", "currency"):
            expected = getattr(ref, attr)
            if expected is not None:
                add(
                    attr + "_accuracy",
                    got is not None and not got.abstained and getattr(got, attr) == expected,
                )
    annotated = {i.slot for i in pop.items}
    return {k: counted(v[0], v[1], "eligible annotated slots") for k, v in counts.items()}, {
        "duplicates": sum(max(0, len(v) - 1) for v in by_slot.values()),
        "unmatched_in_scope": sum(len(v) for k, v in by_slot.items() if k not in annotated),
        "outside_scope": outside,
    }
