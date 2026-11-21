from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from quollara.core.missing import EMPTY, NAN, Missing


class TestKind:
    def test_is_shown_as_the_constant_code_writes(self) -> None:
        assert (repr(NAN), repr(EMPTY)) == ("qa.NAN", "qa.EMPTY")


class TestMissing:
    def test_by_default_a_nan_is_missing_in_every_column(self) -> None:
        missing = Missing()

        assert missing.kinds == (NAN,)
        assert missing.of_column("price") == (NAN,)
        assert not missing.differs("price")

    def test_a_list_is_its_kinds(self) -> None:
        assert Missing.of([]) == Missing([])
        assert Missing.of([NAN, EMPTY]).kinds == (NAN, EMPTY)
        assert Missing.of(Missing([])) == Missing([])

    @pytest.mark.parametrize("value", [-999, "N/A", 0.0])
    def test_a_value_for_every_column_is_refused_as_data(self, value: object) -> None:
        with pytest.raises(TypeError, match="looks like data: name the columns"):
            Missing([value])  # type: ignore[list-item]

    def test_a_columns_own_list_replaces_the_general_one(self) -> None:
        missing = Missing([NAN, EMPTY], price=[NAN, -999], status=["N/A"])

        assert missing.of_column("price") == (NAN, -999)
        assert missing.of_column("status") == ("N/A",)
        assert missing.of_column("isin") == (NAN, EMPTY)
        assert missing.values("price") == (-999,)
        assert (missing.differs("price"), missing.differs("isin")) == (True, True)

    def test_a_column_named_by_text_that_is_not_a_python_name(self) -> None:
        assert Missing(**{"unit price": [-1]}).of_column("unit price") == (-1,)

    @pytest.mark.parametrize(
        ("columns", "error", "message"),
        [
            ({"price": [float("nan")]}, ValueError, "as qa.NAN"),
            ({"price": -999}, TypeError, "are a list"),
            ({"price": [object()]}, TypeError, "qa.NAN, qa.EMPTY or values"),
            ({"": [1]}, ValueError, "must not be empty"),
        ],
    )
    def test_refuses_what_is_not_a_kind_or_a_value(
        self, columns: dict[str, Any], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            Missing([NAN], **columns)

    def test_keeps_each_marker_once_and_a_bool_apart_from_a_number(self) -> None:
        assert Missing(flag=[True, 1, True, NAN, NAN]).of_column("flag") == (
            True,
            1,
            NAN,
        )

    def test_says_what_is_missing_in_words(self) -> None:
        missing = Missing([NAN], price=[NAN, -999], status=["N/A"], note=[])

        assert missing.words() == [
            ("", "no value, or not a number"),
            ("price", "no value, not a number, or -999"),
            ("status", "no value, or 'N/A'"),
            ("note", "no value"),
        ]

    def test_survives_its_record(self) -> None:
        missing = Missing(
            [NAN, EMPTY],
            price=[NAN, -999, Decimal("0.5")],
            day=[date(1900, 1, 1)],
            status=["N/A"],
        )

        recorded = missing.to_dict()

        assert recorded["kinds"] == ["not_a_number", "empty_text"]
        assert recorded["columns"]["price"] == [
            {"kind": "not_a_number"},
            {"value": "-999", "type": "integer"},
            {"value": "0.5", "type": "decimal"},
        ]
        assert Missing.from_dict(recorded) == missing
