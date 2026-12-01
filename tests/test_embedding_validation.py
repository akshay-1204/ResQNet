import math

import pytest

from app.services.embedding_service import (
    EMBEDDING_DIMENSION,
    validate_embedding,
)


def test_embedding_accepts_finite_nonzero_vector():
    vector = [0.0] * (EMBEDDING_DIMENSION - 1) + [1.0]
    assert validate_embedding(vector) == vector


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf, True, "1"])
def test_embedding_rejects_invalid_values(bad_value):
    vector = [1.0] * (EMBEDDING_DIMENSION - 1) + [bad_value]
    with pytest.raises(ValueError, match="finite numbers"):
        validate_embedding(vector)


def test_embedding_rejects_zero_vector_and_wrong_length():
    with pytest.raises(ValueError, match="zero vector"):
        validate_embedding([0.0] * EMBEDDING_DIMENSION)
    with pytest.raises(ValueError, match="dimensions"):
        validate_embedding([1.0])
