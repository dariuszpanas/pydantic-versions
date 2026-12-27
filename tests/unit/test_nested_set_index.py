"""Parity of indexed duplicate detection with ordered Python equality."""

from typing import Any

import pytest

import pydantic_versions._runtime_nested as nested
from pydantic_versions._runtime_payload import _HashableCanonicalMapping


def test_large_json_payloads_use_the_index_and_check_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_scan(_payload: list[Any]) -> bool:
        raise AssertionError("plain JSON rows should use the index")

    monkeypatch.setattr(nested, "_has_duplicate_pair", unexpected_scan)
    rows: list[Any] = [{"value": i, "path": [False, {"n": None}]} for i in range(128)]
    assert not nested._has_duplicate_payload(rows)
    assert nested._has_duplicate_payload([*rows, {"path": [0.0, {"n": None}], "value": True}])
    assert not nested._has_duplicate_payload([*rows, {"value": 1, "path": [{"n": None}, 0]}])
    # CPython uses the same hash for -1 and -2. All three rows share a
    # fingerprint. Only the third one is equal to an earlier row.
    assert hash(-1) == hash(-2)
    rows.extend([{"value": -1}, {"value": -2}])
    assert not nested._has_duplicate_payload(rows)
    assert nested._has_duplicate_payload([*rows, {"value": -2.0}])


def test_index_preserves_nan_identity_and_numeric_equality() -> None:
    nan = float("nan")
    rows: list[Any] = list(range(64))
    assert nested._has_duplicate_payload([*rows, -0.0])
    assert nested._has_duplicate_payload([*rows, nan, nan])
    assert not nested._has_duplicate_payload([*rows, nan, float("nan")])
    assert nested._has_duplicate_payload([*rows, {"value": nan}, {"value": nan}])
    assert not nested._has_duplicate_payload([*rows, {"value": nan}, {"value": float("nan")}])


def test_custom_values_are_never_hashed_or_compared_out_of_order() -> None:
    calls: list[int] = []

    class Meta(type):
        def __hash__(cls) -> int:
            raise AssertionError("unexpected type hash")

        def __eq__(cls, other: object) -> bool:
            raise AssertionError("unexpected type comparison")

    class Custom(metaclass=Meta):
        def __hash__(self) -> int:
            raise AssertionError("unexpected value hash")

        def __eq__(self, other: object) -> bool:
            if isinstance(other, int):
                calls.append(other)
            if other == 3:
                raise ValueError("comparison stopped")
            return False

    rows = [{"value": i} for i in range(64)]
    custom = {"value": Custom()}
    assert nested._has_duplicate_payload([*rows, rows[0], custom])
    assert calls == []
    with pytest.raises(ValueError, match="comparison stopped"):
        nested._has_duplicate_payload([*rows, custom, rows[0]])
    assert calls == [0, 1, 2, 3]


def test_unsupported_values_compare_across_the_entire_payload() -> None:
    class One(int):
        def __hash__(self) -> int:
            raise AssertionError("never hash a subclass")

    rows: list[Any] = list(range(64))
    assert nested._has_duplicate_payload([*rows, One(1)])
    assert nested._has_duplicate_payload([*rows, {1: []}, {True: []}])
    private = _HashableCanonicalMapping({"value": 42})
    assert not nested._has_duplicate_payload([*rows, private, private.copy()])
    assert nested._has_duplicate_payload([*rows, private, private])
    loop: list[Any] = []
    loop.append(loop)
    assert nested._has_duplicate_payload([*rows, loop, loop])
    shared = [{"value": 1}]
    assert nested._has_duplicate_payload([*rows, [shared, shared], [shared, shared]])
    deep: Any = {}
    for _ in range(40):
        deep = [deep]
    assert nested._has_duplicate_payload([*rows, deep, deep])
