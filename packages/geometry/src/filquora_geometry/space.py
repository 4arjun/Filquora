"""Physical points, continuous pixel edges, column-vector homogeneous matrices."""

from math import cos, isfinite, radians, sin
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Point = tuple[float, float]


def nondegenerate(vertices: tuple[Point, ...]) -> tuple[Point, ...]:
    area = sum(
        x * b - y * a for (x, y), (a, b) in zip(vertices, vertices[1:] + vertices[:1], strict=True)
    )
    if not isfinite(area) or area == 0:
        raise ValueError("polygon needs finite nonzero area")
    return vertices


Polygon = Annotated[tuple[Point, ...], Field(min_length=3), AfterValidator(nondegenerate)]
Box = tuple[float, float, float, float]
Matrix = tuple[float, float, float, float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def product(a: Matrix, b: Matrix) -> Matrix:
    values = [
        sum(a[3 * r + k] * b[3 * k + c] for k in range(3)) for r in range(3) for c in range(3)
    ]
    return (
        values[0],
        values[1],
        values[2],
        values[3],
        values[4],
        values[5],
        values[6],
        values[7],
        values[8],
    )


def inverse(m: Matrix) -> Matrix:
    a, b, c, d, e, f, g, h, i = m
    adj: Matrix = (
        e * i - f * h,
        c * h - b * i,
        b * f - c * e,
        f * g - d * i,
        a * i - c * g,
        c * d - a * f,
        d * h - e * g,
        b * g - a * h,
        a * e - b * d,
    )
    det = a * adj[0] + b * adj[3] + c * adj[6]
    terms = abs(a * adj[0]) + abs(b * adj[3]) + abs(c * adj[6])
    if not isfinite(det) or abs(det) <= 1e-14 * terms:
        raise ValueError("singular or unstable transform")
    return product((1 / det, 0, 0, 0, 1 / det, 0, 0, 0, 1 / det), adj)


def translate(x: float, y: float) -> Matrix:
    return (1, 0, x, 0, 1, y, 0, 0, 1)


def scale(x: float, y: float) -> Matrix:
    return (x, 0, 0, 0, y, 0, 0, 0, 1)


def rotate(degrees: float) -> Matrix:
    angle = radians(degrees)
    c, s = cos(angle), sin(angle)
    return (c, -s, 0, s, c, 0, 0, 0, 1)


def project(m: Matrix, p: Point) -> Point:
    x, y = p
    w = m[6] * x + m[7] * y + m[8]
    if abs(w) <= 1e-14 * (abs(m[6] * x) + abs(m[7] * y) + abs(m[8])):
        raise ValueError("projection at infinity")
    out = ((m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w)
    if not all(map(isfinite, out)):
        raise ValueError("nonfinite projection")
    return out


def corners(box: Box) -> tuple[Point, Point, Point, Point]:
    left, bottom, right, top = box
    if not all(map(isfinite, box)) or left >= right or bottom >= top:
        raise ValueError("invalid box")
    return ((left, bottom), (right, bottom), (right, top), (left, top))


class Transform(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    source: Annotated[str, Field(min_length=1)]
    target: Annotated[str, Field(min_length=1)]
    matrix: Matrix

    @model_validator(mode="after")
    def invertible(self) -> Self:
        inverse(self.matrix)
        return self

    def then(self, following: "Transform") -> "Transform":
        if self.target != following.source:
            raise ValueError("disconnected coordinate spaces")
        return Transform(
            source=self.source,
            target=following.target,
            matrix=product(following.matrix, self.matrix),
        )

    def reversed(self) -> "Transform":
        return Transform(source=self.target, target=self.source, matrix=inverse(self.matrix))

    def polygon(self, vertices: Polygon) -> Polygon:
        m = self.matrix
        weights = [m[6] * x + m[7] * y + m[8] for x, y in vertices]
        if len(vertices) < 3 or min(weights) <= 0 <= max(weights):
            raise ValueError("empty polygon or projection crosses infinity")
        return tuple(project(m, p) for p in vertices)


def pdf_to_canonical(media: Box, user_unit: float) -> Matrix:
    corners(media)
    if not isfinite(user_unit) or user_unit <= 0:
        raise ValueError("invalid UserUnit")
    return product(scale(user_unit, -user_unit), translate(-media[0], -media[3]))


def canonical_to_pixels(media: Box, crop: Box, unit: float, rotation: int, dpi: float) -> Matrix:
    if rotation % 90 or dpi <= 0 or not isfinite(dpi):
        raise ValueError("invalid display transform")
    crop = (
        max(crop[0], media[0]),
        max(crop[1], media[1]),
        min(crop[2], media[2]),
        min(crop[3], media[3]),
    )
    base = pdf_to_canonical(media, unit)
    turn = rotate(rotation % 360)
    points = [project(product(turn, base), p) for p in corners(crop)]
    offset = translate(-min(x for x, y in points), -min(y for x, y in points))
    return product(scale(dpi / 72, dpi / 72), product(offset, turn))
