from quollara.core.date_formats import layout
from quollara.runtimes._sql.dates import DateSql, like_shape, written_as

SQL = DateSql(
    length_is=lambda value, width: f"LEN({value}) = {width}",
    shape=lambda value, read: f"MATCH({value}, '{read.pattern}')",
    part=lambda value, start, width: f"PART({value}, {start}, {width})",
    text=lambda text: f"'{text}'",
    join=lambda parts: f"JOIN({', '.join(parts)})",
    calendar=lambda iso: f"DATE({iso})",
)


class TestWrittenAs:
    def test_checks_length_shape_year_then_the_rebuilt_date(self) -> None:
        assert written_as("v", layout("%d/%m/%Y"), SQL) == (
            "(LEN(v) = 10) AND "
            "(MATCH(v, '^(0[1-9]|[12][0-9]|3[01])/(0[1-9]|1[0-2])/[0-9]{4}$')) AND "
            "(PART(v, 6, 4) <> '0000') AND "
            "(DATE(JOIN(PART(v, 6, 4), '-', PART(v, 3, 2), '-', PART(v, 0, 2))))"
        )

    def test_a_format_without_a_day_has_no_calendar_check(self) -> None:
        assert "DATE(" not in written_as("v", layout("%Y-%m"), SQL)


class TestLikeShape:
    def test_digits_are_sets_and_ranges_are_numbers(self) -> None:
        shape = like_shape(
            "v",
            layout("%Y_%m_%d %H %%"),
            lambda value, start, width: f"PART({value}, {start}, {width})",
            lambda text: f"NUMBER({text})",
            lambda text: f"'{text}'",
        )

        assert shape == (
            "v LIKE '[0-9][0-9][0-9][0-9][_][0-9][0-9][_][0-9][0-9] "
            "[0-9][0-9] [%]' AND "
            "NUMBER(PART(v, 5, 2)) BETWEEN 1 AND 12 AND "
            "NUMBER(PART(v, 8, 2)) BETWEEN 1 AND 31 AND "
            "NUMBER(PART(v, 11, 2)) BETWEEN 0 AND 23"
        )
