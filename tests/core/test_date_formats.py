import pytest

from quollara.core.date_formats import is_written_as, layout


class TestLayout:
    def test_reads_where_each_part_is(self) -> None:
        read = layout("%d/%m/%Y %H:%M")

        assert read.positions == {"d": 0, "m": 3, "Y": 6, "H": 11, "M": 14}
        assert (read.width, read.written, read.has_date) == (
            16,
            "DD/MM/YYYY hh:mm",
            True,
        )
        assert read.literals == {2: "/", 5: "/", 10: " ", 13: ":"}

    def test_the_pattern_holds_each_parts_range(self) -> None:
        assert layout("%Y-%m-%d").pattern == (
            "^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"
        )

    def test_a_literal_dot_is_written_as_a_set(self) -> None:
        assert layout("%d.%m.%Y").pattern.count("[.]") == 2

    def test_a_percent_sign_is_written_twice(self) -> None:
        read = layout("%Y %%")

        assert (read.width, read.written, read.literals) == (
            6,
            "YYYY %",
            {4: " ", 5: "%"},
        )

    def test_a_month_without_a_day_has_no_calendar_date(self) -> None:
        assert not layout("%Y-%m").has_date

    @pytest.mark.parametrize(
        ("format", "message"),
        [
            ("%d/%m/%y", "%y is not a date format directive"),
            ("%b %Y", "%b is not a date format directive"),
            ("%Y-%m-%d %", "a % at the end is not a date format directive"),
            ("%Y-%m-%d %Y", "%Y appears more than once"),
            ("%Y1%m", "'1' cannot be written in a date format"),
            ("%Y'%m", '"\'" cannot be written in a date format'),
            ("%m/%d", "needs a four-digit year"),
            ("%Y-%d", "%d needs %m"),
        ],
    )
    def test_refuses_what_it_cannot_check_alike_everywhere(
        self, format: str, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            layout(format)

    def test_refuses_a_format_that_is_not_text(self) -> None:
        with pytest.raises(TypeError, match="a date format is text"):
            layout(20260101)  # type: ignore[arg-type]


class TestIsWrittenAs:
    @pytest.mark.parametrize(
        ("text", "valid"),
        [
            ("29/02/2024", True),
            ("29/02/2023", False),
            ("31/09/2026", False),
            ("00/09/2026", False),
            ("01/00/2026", False),
            ("01/09/0000", False),
            ("01/09/0001", True),
            ("1/09/2026", False),
            ("01/09/2026 ", False),
            ("01-09-2026", False),
            ("０１/09/2026", False),  # noqa: RUF001 - non-ASCII digits are not digits
            ("", False),
        ],
    )
    def test_shape_ranges_and_calendar_decide(self, text: str, valid: bool) -> None:
        assert is_written_as(text, layout("%d/%m/%Y")) is valid

    @pytest.mark.parametrize(
        ("text", "valid"),
        [
            ("2026-12-31T23:59:59", True),
            ("2026-12-31T24:00:00", False),
            ("2026-12-31T23:60:00", False),
            ("2026-12-31T23:59:60", False),
        ],
    )
    def test_times_are_checked_by_their_ranges(self, text: str, valid: bool) -> None:
        assert is_written_as(text, layout("%Y-%m-%dT%H:%M:%S")) is valid
