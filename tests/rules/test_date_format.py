import pytest

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules import DateFormat


class TestDateFormat:
    def test_a_row_fails_where_its_value_is_not_a_date_in_the_format(self) -> None:
        rule = DateFormat("order_date", "%d/%m/%Y")
        written = ir.col("order_date").is_valid_date(format="%d/%m/%Y")

        assert rule.failing_rows() == ~written
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("order_date")),
            "failing": ir.count_where(~written),
            "invalid": ir.count_invalid(),
        }

    def test_the_format_is_iso_by_default(self) -> None:
        assert DateFormat("d").failing_rows() == ~ir.col("d").is_valid_date()

    def test_says_how_the_dates_are_written(self) -> None:
        rule = DateFormat("order_date", "%d/%m/%Y")
        outcome = rule.evaluate({"rows": 12, "values": 10, "failing": 2})

        assert (
            rule.describe() == "order_date is a date written DD/MM/YYYY. "
            "Rows missing order_date are skipped."
        )
        assert outcome.message == "2 of 10 values are not dates written DD/MM/YYYY"
        assert (outcome.skipped, outcome.missing_columns) == (2, ("order_date",))

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = DateFormat("d").evaluate({"rows": 2, "values": 0, "failing": 0})

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=2, missing_columns=["d"]
        )

    @pytest.mark.parametrize(
        ("format", "error", "message"),
        [
            ("%d/%m/%y", ValueError, "%y is not a date format directive"),
            (20260101, TypeError, "a date format is text"),
        ],
    )
    def test_unsupported_formats_fail_when_created(
        self, format: object, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            DateFormat("d", format)  # type: ignore[arg-type]

    def test_check_id(self) -> None:
        assert DateFormat("order_date", "%d/%m/%Y").check_id == "date_format:order_date"
