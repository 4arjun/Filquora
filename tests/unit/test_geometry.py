import math

import pytest
from filquora_geometry.space import (
    IDENTITY,
    Transform,
    canonical_to_pixels,
    inverse,
    pdf_to_canonical,
    product,
    project,
    rotate,
    scale,
    translate,
)
from hypothesis import given
from hypothesis import strategies as st

finite = st.floats(min_value=-250, max_value=250, allow_nan=False, allow_infinity=False)


@given(finite, finite, finite, finite, st.floats(0.1, 5), st.floats(-0.0001, 0.0001))
def test_homography_chain(
    x: float, y: float, angle: float, offset: float, s: float, g: float
) -> None:
    affine = Transform(
        source="page",
        target="deskew",
        matrix=product(translate(offset, -offset), product(rotate(angle), scale(s, 1 / s))),
    )
    perspective = Transform(
        source="deskew", target="render", matrix=(1, 0.12, 2, 0.04, 1, -3, g, 0, 1)
    )
    chain = affine.then(perspective)
    p = (x, y)
    assert project(chain.matrix, p) == pytest.approx(
        project(perspective.matrix, project(affine.matrix, p))
    )
    assert project(chain.reversed().matrix, project(chain.matrix, p)) == pytest.approx(
        p, abs=1e-6, rel=1e-9
    )


@pytest.mark.parametrize(
    "angle,expected", [(0, (0, 0)), (90, (80, 0)), (180, (120, 80)), (270, (0, 120))]
)
def test_display_edges(angle: int, expected: tuple[int, int]) -> None:
    media = (-20.0, -10.0, 80.0, 90.0)
    crop = (0.0, 0.0, 60.0, 40.0)
    pt = project(pdf_to_canonical(media, 2), (0, 40))
    assert pt == (40, 100)
    assert project(canonical_to_pixels(media, crop, 2, angle, 72), pt) == pytest.approx(
        expected, abs=1e-9
    )


def test_invalid_transforms() -> None:
    with pytest.raises(ValueError):
        inverse((0, 0, 0, 0, 1, 0, 0, 0, 1))
    cross = Transform(source="a", target="b", matrix=(1, 0, 0, 0, 1, 0, 1, 0, 1))
    with pytest.raises(ValueError):
        cross.polygon(((-2, 0), (0, 1), (1, 0)))
    with pytest.raises(ValueError):
        cross.then(Transform(source="x", target="z", matrix=IDENTITY))
    with pytest.raises(ValueError):
        project(IDENTITY, (math.inf, 0))
