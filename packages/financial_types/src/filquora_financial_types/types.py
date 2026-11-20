"""Wire types shared by facts and the evaluator."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, WithJsonSchema, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


def decimal_input(value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value
    if not isinstance(value, str) or not re.fullmatch(
        r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", value
    ):
        raise ValueError("expected a finite decimal string")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("decimal exceeds supported exponent range") from exc


Amount = Annotated[
    Decimal,
    BeforeValidator(decimal_input),
    WithJsonSchema(
        {"type": "string", "pattern": r"^[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?$"}
    ),
]
Name = Annotated[str, Field(min_length=1, pattern=r"\S")]


class Reporting(StrEnum):
    REPORTED = "reported"
    ZERO = "reported_zero"
    NOT_EXTRACTED = "not_extracted"
    NOT_REPORTED = "not_reported"
    NOT_APPLICABLE = "not_applicable"
    BLANK = "blank"
    UNREADABLE = "unreadable"
    AMBIGUOUS = "ambiguous"
    CONFLICTING = "conflicting"


class Reading(StrictModel):
    state: Reporting
    raw: str | None
    value: Amount | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        numeric = self.state in (Reporting.REPORTED, Reporting.ZERO)
        if numeric != (self.value is not None):
            raise ValueError("reporting state and value disagree")
        if self.value is not None and (
            (self.value == 0) != (self.state == Reporting.ZERO) or not self.raw
        ):
            raise ValueError("numeric readings require original formatting and explicit zero state")
        return self


class Period(StrictModel):
    kind: Literal["instant", "duration", "unknown"]
    start: date | None
    end: date | None

    @model_validator(mode="after")
    def dates(self) -> Self:
        if self.kind == "duration" and (
            self.start is None or self.end is None or self.start > self.end
        ):
            raise ValueError("invalid inclusive period")
        if self.kind == "instant" and (self.end is None or self.start is not None):
            raise ValueError("instant requires a single end date")
        if self.kind == "unknown" and (self.start or self.end):
            raise ValueError("unresolved date observations belong on candidates")
        return self

    @property
    def duration_days(self) -> int | None:
        return (self.end - self.start).days + 1 if self.start and self.end else None
