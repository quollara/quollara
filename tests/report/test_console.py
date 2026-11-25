import io
import re
import sys
import types
from datetime import UTC, datetime

import pytest
from support.records import document
from support.text_report import section

import quollara as qa
import quollara.report
from quollara.core.result import (
    CheckResult,
    Requirement,
    SourceInfo,
    Status,
    Step,
    Unit,
)

from .results import (
    RESULT,
    RUN_ID,
    STARTED,
    check,
    errored,
    not_run,
    problem,
    run_result,
)

SKU_FAILED = check(
    "matches:sku",
    Status.FAILED,
    description="sku matches '^[A-Z]{3}-[0-9]{4}$'",
    observed=9976 / 9988,
    failing=12,
    message="12 of 9988 values do not match",
)


def lines_of(text: str) -> list[str]:
    return text.splitlines()


SNAPSHOT = SourceInfo(
    name="https://example.org/orders.csv",
    taken_at=STARTED,
    modified_at=datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC),
    kind=qa.SourceKind.FILE,
    data_as_of=STARTED,
    fingerprint_kind=qa.FingerprintKind.SHA256,
    fingerprint="3f9a1c2b4d5e" + "7" * 52,
    fingerprint_covers=qa.FingerprintCovers.FILE,
    consistency=qa.Consistency.COPY,
)


TITLES = ("Summary", "Data", "Checks", "Run")


def check_column(text: str, first: str) -> list[str]:
    """The check column's lines of the row whose ID starts with ``first``."""
    lines = lines_of(text)
    top = next(i for i, line in enumerate(lines) if line[9:].startswith(first))
    cell = [lines[top][9:].split("  ")[0]]
    for line in lines[top + 1 :]:
        if not line.startswith(" " * 9):
            break
        cell.append(line[9:].strip())
    return cell


def row_line(text: str, check_id: str) -> str:
    return next(line for line in lines_of(text) if line.split()[1:2] == [check_id])


def link(target: str) -> str:
    # The opening of a terminal hyperlink (OSC 8), as rich writes it.
    return f";{target}\x1b\\"


@pytest.fixture
def notebook(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A notebook session: what show() displays there is collected."""
    displayed: list[str] = []
    display = types.ModuleType("IPython.display")
    display.HTML = lambda markup: markup  # type: ignore[attr-defined]
    display.display = displayed.append  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "IPython.display", display)
    monkeypatch.setattr(
        "quollara.report._notebook.in_notebook", lambda: True, raising=True
    )
    return displayed


def color_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    # Forced color shows only on a terminal that can show it, whatever the
    # terminal the tests run in.
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)


@pytest.fixture
def no_forced_color(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("FORCE_COLOR", "TTY_COMPATIBLE"):
        monkeypatch.delenv(variable, raising=False)


class TestShow:
    @pytest.mark.usefixtures("no_forced_color")
    def test_a_saved_document_prints_without_a_live_result(self) -> None:
        file = io.StringIO()
        qa.report.show(document(), file=file, width=200)
        assert file.getvalue().splitlines()[0] == "orders: FAILED"
        assert "2 rows invalid: quantity is not a valid int64" in file.getvalue()

    def test_a_saved_document_displays_in_a_notebook(self, notebook: list[str]) -> None:
        qa.report.show(document())
        assert len(notebook) == 1
        assert "Order quantities are in range" in notebook[0]

    @pytest.mark.usefixtures("no_forced_color")
    def test_writes_the_text_report_to_a_file(self) -> None:
        result = run_result(SKU_FAILED, errored())
        file = io.StringIO()

        qa.report.show(result, file=file)

        # Exactly the text report: a log keeps no padding at the ends of lines.
        assert file.getvalue() == qa.report.to_text(result)
        assert all(line == line.rstrip() for line in file.getvalue().splitlines())

    @pytest.mark.usefixtures("no_forced_color")
    def test_writes_the_text_report_to_standard_output_by_default(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = run_result(SKU_FAILED, errored())

        qa.report.show(result)

        assert capsys.readouterr().out == qa.report.to_text(result)

    def test_honours_force_color(self, monkeypatch: pytest.MonkeyPatch) -> None:
        color_terminal(monkeypatch)
        file = io.StringIO()

        qa.report.show(run_result(SKU_FAILED), file=file)

        assert "\x1b[" in file.getvalue()

    @pytest.mark.usefixtures("no_forced_color")
    def test_uses_100_columns_without_a_terminal(self) -> None:
        location = "s3://lake/q/run_date=2026-10-19/run_id=" + RUN_ID
        result = run_result(
            check(),
            SKU_FAILED,
            source=SourceInfo(name=location, taken_at=STARTED),
        )
        line = f"  {'Source':16}  {location}"
        assert 80 < len(line) <= 100
        wide, narrow = io.StringIO(), io.StringIO()

        qa.report.show(result, file=wide)
        qa.report.show(result, file=narrow, width=60)

        assert line in [shown.rstrip() for shown in lines_of(wide.getvalue())]
        assert max(len(line) for line in lines_of(wide.getvalue())) <= 100
        assert max(len(line) for line in lines_of(narrow.getvalue())) <= 60
        assert section(narrow.getvalue(), "Data")["Source"] == location

    @pytest.mark.parametrize(
        ("location", "target"),
        [
            ("/data/failures/orders.parquet", "file:///data/failures/orders.parquet"),
            (
                "/data/failures/new orders.parquet",
                "file:///data/failures/new%20orders.parquet",
            ),
            ("s3://lake/quality/run_id=r1", "s3://lake/quality/run_id=r1"),
        ],
        ids=["local path", "local path with a space", "object storage"],
    )
    def test_locations_are_links_in_a_terminal(
        self, monkeypatch: pytest.MonkeyPatch, location: str, target: str
    ) -> None:
        color_terminal(monkeypatch)
        snapshot = SourceInfo(name=location, taken_at=STARTED)
        result = run_result(check(), source=snapshot)
        file = io.StringIO()

        qa.report.show(result, file=file, width=200)

        assert link(target) in file.getvalue()

    def test_a_source_that_is_not_a_place_is_not_a_link(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        color_terminal(monkeypatch)
        snapshot = SourceInfo(name="in-memory dict", taken_at=STARTED)
        file = io.StringIO()

        qa.report.show(run_result(check(), source=snapshot), file=file)

        assert "\x1b]8;" not in file.getvalue()

    def test_displays_the_html_report_in_a_notebook(
        self, notebook: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        quollara.report.show(RESULT)

        assert len(notebook) == 1
        assert '<div class="quollara-report">' in notebook[0]
        assert capsys.readouterr().out == ""

    def test_writes_text_to_a_file_even_in_a_notebook(
        self, notebook: list[str]
    ) -> None:
        file = io.StringIO()

        quollara.report.show(RESULT, file=file)

        assert notebook == []
        assert "not_null:order_id" in file.getvalue()


class TestToText:
    def test_a_saved_document_restores_the_measurement_for_formatting(self) -> None:
        text = qa.report.to_text(document(), width=200)
        assert "25%" in text
        assert "100%" in text
        assert section(text, "Summary")["Rows read"] == "5"

    def test_an_unsupported_saved_version_is_rejected(self) -> None:
        saved = document()
        saved["schema_version"] = 8
        with pytest.raises(ValueError, match="unsupported record version"):
            qa.report.to_text(saved)

    def test_the_report_reads_top_to_bottom(self) -> None:
        result = run_result(check(), SKU_FAILED, source=SNAPSHOT)

        lines = lines_of(qa.report.to_text(result))

        assert lines[0] == "orders: FAILED"
        assert [line for line in lines if line in TITLES] == list(TITLES)
        assert lines[-1].split() == ["Quollara", "version", "0.1.0"]

    def test_the_summary_counts_the_checks_and_the_rows_read(self) -> None:
        result = run_result(
            check(),
            SKU_FAILED,
            check("between:quantity", Status.WARNED, observed=0.9997, failing=3),
            errored(),
        )

        summary = section(qa.report.to_text(result), "Summary")

        assert summary == {
            "Checks": "1 passed, 1 warned, 1 failed, 1 error (4 checks)",
            "Suite version": "6da3f917252f",
            "Rows read": "10000",
        }

    @pytest.mark.parametrize(
        ("checks", "shown"),
        [
            ((check(),), "1 passed, 0 warned, 0 failed, 0 errors (1 check)"),
            ((errored(),), "0 passed, 0 warned, 0 failed, 1 error (1 check)"),
            (
                (errored("a"), errored("b", "other")),
                "0 passed, 0 warned, 0 failed, 2 errors (2 checks)",
            ),
            ((), "none"),
        ],
        ids=["one pass", "one error", "two errors", "none"],
    )
    def test_counts_show_every_status_and_agree_in_number(
        self, checks: tuple[CheckResult, ...], shown: str
    ) -> None:
        text = qa.report.to_text(run_result(*checks))

        assert section(text, "Summary")["Checks"] == shown

    def test_the_data_section_says_what_was_checked_and_when(self) -> None:
        text = qa.report.to_text(run_result(check(), source=SNAPSHOT), width=200)

        assert section(text, "Data") == {
            "Dataset": "orders",
            "Source": "https://example.org/orders.csv",
            "Modified at": "2026-10-17T06:11:21+00:00",
            "Source kind": "file",
            "Data as of": "2026-10-19T14:03:07+00:00",
            "Fingerprint": "sha256 3f9a1c2b4d5e" + "7" * 52 + " (file)",
            "Consistency": "copy",
            "Missing": "no value, or not a number",
        }

    def test_the_data_section_identifies_unknown_provenance(self) -> None:
        snapshot = SourceInfo(name="in-memory DataFrame", taken_at=STARTED)

        text = qa.report.to_text(run_result(check(), source=snapshot))

        assert section(text, "Data") == {
            "Dataset": "orders",
            "Source": "in-memory DataFrame",
            "Source kind": "unknown",
            "Data as of": "unknown",
            "Read completed": "2026-10-19T14:03:07+00:00",
            "Fingerprint": "unavailable",
            "Consistency": "unknown",
            "Missing": "no value, or not a number",
        }

    def test_without_a_snapshot_the_data_section_names_the_dataset(self) -> None:
        text = qa.report.to_text(run_result(errored(), row_count=None))

        assert section(text, "Data") == {
            "Dataset": "orders",
            "Missing": "no value, or not a number",
        }
        assert section(text, "Summary")["Rows read"] == "unknown"

    def test_numbers_are_not_grouped(self) -> None:
        text = qa.report.to_text(run_result(check(), row_count=1234567))

        assert section(text, "Summary")["Rows read"] == "1234567"

    def test_the_run_section_names_every_fact(self) -> None:
        text = qa.report.to_text(run_result(check()))

        assert section(text, "Run") == {
            "Run ID": RUN_ID,
            "Started at": "2026-10-19T14:03:07+00:00",
            "Duration": "0.42 s",
            "Runtime": "polars",
            "Quollara version": "0.1.0",
        }

    def test_values_start_in_one_column_across_sections(self) -> None:
        result = run_result(check(), source=SNAPSHOT)

        lines = lines_of(qa.report.to_text(result, width=200))

        labeled = [line for line in lines if line.startswith("  ") and line[2] != " "]
        values = [re.split(r" {2,}", line.strip(), maxsplit=1)[1] for line in labeled]
        starts = {
            len(line) - len(value) for line, value in zip(labeled, values, strict=True)
        }
        assert len(labeled) == 16
        assert len(starts) == 1

    def test_a_run_without_checks_has_no_table(self) -> None:
        lines = lines_of(qa.report.to_text(run_result()))

        assert "Checks" not in lines
        assert not any(line.startswith("Status") for line in lines)

    def test_checks_are_listed_in_suite_order_with_status_words(self) -> None:
        result = run_result(
            errored("in_set:state"),
            check("not_null:order_id"),
            SKU_FAILED,
            check("between:quantity", Status.WARNED, observed=0.5, failing=1),
        )

        lines = lines_of(qa.report.to_text(result))

        table = lines[lines.index("Checks") : lines.index("Run")]
        rows = [line.split()[:2] for line in table if line[:1].isupper()]
        assert rows[-4:] == [
            ["ERROR", "in_set:state"],
            ["PASSED", "not_null:order_id"],
            ["FAILED", "matches:sku"],
            ["WARNED", "between:quantity"],
        ]

    def test_a_row_shows_the_description_and_numbers(self) -> None:
        text = qa.report.to_text(run_result(SKU_FAILED))

        assert row_line(text, "matches:sku").split()[2:] == ["99.88%", "100%", "12"]
        assert "sku matches '^[A-Z]{3}-[0-9]{4}$'" in text

    @pytest.mark.parametrize(
        ("result", "detail", "shown"),
        [
            (SKU_FAILED, "12 of 9988 values do not match", True),
            (
                check(
                    "between:quantity",
                    Status.WARNED,
                    observed=0.9997,
                    failing=3,
                    message="3 of 9996 values are outside [1, 100]",
                ),
                "3 of 9996 values are outside [1, 100]",
                True,
            ),
            (
                check(failing=0, message="0 of 10000 rows are missing order_id"),
                "0 of 10000 rows are missing order_id",
                False,
            ),
            (
                check(
                    observed=0.99,
                    required=Requirement(minimum=0.98),
                    failing=100,
                    message="100 of 10000 rows are missing order_id",
                ),
                "100 of 10000 rows are missing order_id",
                True,
            ),
            (
                check(
                    observed=None,
                    unit=None,
                    required=None,
                    failing=None,
                    message="no values to check",
                ),
                "no values to check",
                True,
            ),
            (
                check(
                    "present_skus:sku",
                    description="sku has at least one present value",
                    observed=10000,
                    unit=Unit.COUNT,
                    required=Requirement(minimum=1),
                    failing=None,
                    message="sku has 10000 present values",
                ),
                "sku has 10000 present values",
                False,
            ),
            (errored(), "column 'state' not found", True),
        ],
        ids=[
            "failed",
            "warned",
            "passed",
            "passed with tolerated failures",
            "passed vacuously",
            "passed without a failing count",
            "error",
        ],
    )
    def test_detail_line_shows_what_is_worth_reading(
        self, result: CheckResult, detail: str, shown: bool
    ) -> None:
        # A second check keeps the error from being shown as shared.
        text = qa.report.to_text(run_result(result, check("other")))

        assert (detail in text) is shown

    def test_an_error_every_check_has_is_shown_once_under_the_heading(self) -> None:
        error = "column 'order_id' not found"
        result = run_result(
            errored("not_null:order_id", error), errored("unique:order_id", error)
        )

        text = qa.report.to_text(result)

        lines = lines_of(text)
        assert text.count(error) == 1
        assert lines.index(error) == lines.index("Checks") + 1

    @pytest.mark.parametrize(
        ("step", "where", "cause"),
        [
            (Step.READ, "Data", "the data could not be read (see Data)"),
            (Step.COMPUTE, "Run", "the checks could not be computed (see Run)"),
        ],
        ids=["read", "compute"],
    )
    def test_checks_that_did_not_run_say_why_once(
        self, step: Step, where: str, cause: str
    ) -> None:
        error = "Could not read dataset 'orders': no such file. No check ran."
        result = run_result(
            not_run("not_null:order_id"),
            not_run("unique:order_id", description="order_id is unique"),
            row_count=None,
            error=problem(step, error),
        )

        text = qa.report.to_text(result, width=200)

        lines = lines_of(text)
        assert text.count(error) == 1
        assert section(text, where)["Error"] == error
        assert section(text, "Summary")["Checks"] == (
            "0 passed, 0 warned, 0 failed, 0 errors, 2 not run (2 checks)"
        )
        assert lines[lines.index("Checks") + 1] == f"Not run: {cause}."
        assert [line.split()[:3] for line in lines if line.startswith("NOT RUN")] == [
            ["NOT", "RUN", "not_null:order_id"],
            ["NOT", "RUN", "unique:order_id"],
        ]

    def test_different_errors_are_shown_on_their_rows(self) -> None:
        result = run_result(
            errored("in_set:state", "column 'state' not found"),
            errored("matches:sku", "column 'sku' not found"),
        )

        text = qa.report.to_text(result)

        assert text.count("column 'state' not found") == 1
        assert text.count("column 'sku' not found") == 1
        assert "column 'state' not found" not in lines_of(text)

    def test_the_columns_are_observed_required_and_failing(self) -> None:
        result = run_result(
            check("matches:sku", Status.FAILED, failing=12),
            check(
                "present_skus:sku",
                description="sku has at least one present value",
                observed=10000,
                unit=Unit.COUNT,
                required=Requirement(minimum=1),
                failing=None,
            ),
        )

        lines = lines_of(qa.report.to_text(result))

        header = next(line for line in lines if line.startswith("Status"))
        assert header.split() == ["Status", "Check", "Observed", "Required", "Failing"]
        assert row_line("\n".join(lines), "present_skus:sku").split()[2:] == [
            "10000",
            "≥",
            "1",
            "—",
        ]

    @pytest.mark.parametrize(
        ("result", "note"),
        [
            (
                check("in_set:status", skipped=177, missing_columns=("status",)),
                "177 rows skipped: status is missing",
            ),
            (
                check(
                    "matches:sku",
                    Status.WARNED,
                    observed=0.5,
                    failing=1,
                    message="1 of 2 values does not match",
                    skipped=1,
                    missing_columns=("sku",),
                ),
                "1 row skipped: sku is missing",
            ),
            (
                check(
                    "unique:order_id,sku",
                    Status.FAILED,
                    observed=0.9,
                    failing=2,
                    skipped=40,
                    missing_columns=("order_id", "sku"),
                ),
                "40 rows skipped: order_id or sku is missing",
            ),
            (
                check(
                    "unique:a,b,c",
                    skipped=3,
                    missing_columns=("a", "b", "c"),
                ),
                "3 rows skipped: a, b or c is missing",
            ),
        ],
        ids=["passed", "warned, one row", "failed, two columns", "three columns"],
    )
    def test_a_note_says_how_many_rows_a_check_skipped_and_why(
        self, result: CheckResult, note: str
    ) -> None:
        text = " ".join(
            line.strip() for line in qa.report.to_text(run_result(result)).splitlines()
        )

        assert note in text

    @pytest.mark.parametrize(
        ("result", "note"),
        [
            (
                check("satisfies", Status.FAILED, observed=0.5, invalid=2),
                "2 rows invalid: arithmetic fails on them (a result does not fit "
                "signed Int64, a divisor is zero, or an integer is too large to "
                "convert to a float exactly)",
            ),
            (
                check("not_null:a", Status.FAILED, invalid=1, invalid_columns=("a",)),
                "1 row invalid: a is invalid",
            ),
        ],
        ids=["an expression failed", "a column's value"],
    )
    def test_a_note_says_how_many_rows_were_invalid_and_why(
        self, result: CheckResult, note: str
    ) -> None:
        text = " ".join(
            line.strip() for line in qa.report.to_text(run_result(result)).splitlines()
        )

        assert note in text

    @pytest.mark.parametrize(
        "result",
        [check(skipped=0), check(failing=None, skipped=None), errored()],
        ids=["none skipped", "not a row check", "error"],
    )
    def test_no_skipped_note_without_skipped_rows_or_for_an_error(
        self,
        result: CheckResult,
    ) -> None:
        text = qa.report.to_text(run_result(result, check("other")))

        assert "skipped" not in text

    def test_a_check_with_where_says_how_many_rows_it_applied_to(self) -> None:
        scoped = check(
            "not_null:amount",
            Status.FAILED,
            observed=0.75,
            failing=1,
            message="1 of 4 rows is missing amount",
            skipped=0,
            applies_to=4,
        )

        lines = qa.report.to_text(run_result(scoped, row_count=8)).splitlines()

        detail = lines.index("         1 of 4 rows is missing amount")
        assert lines[detail + 1] == "         applies to 4 of 8 rows"

    def test_the_applies_note_follows_the_skipped_note(self) -> None:
        scoped = check(
            "between:amount", skipped=1, missing_columns=("amount",), applies_to=1
        )

        lines = qa.report.to_text(run_result(scoped, row_count=2)).splitlines()

        skipped = lines.index("         1 row skipped: amount is missing")
        assert lines[skipped + 1] == "         applies to 1 of 2 rows"

    def test_the_applies_note_counts_one_row(self) -> None:
        scoped = check("not_null:amount", applies_to=0)

        lines = qa.report.to_text(run_result(scoped, row_count=1)).splitlines()

        assert "         applies to 0 of 1 row" in lines

    @pytest.mark.parametrize(
        "result",
        [check(), errored()],
        ids=["every row read", "error"],
    )
    def test_no_applies_note_for_every_row_read_or_for_an_error(
        self, result: CheckResult
    ) -> None:
        text = qa.report.to_text(run_result(result, check("other")))

        assert "applies to" not in text

    def test_text_from_results_is_shown_literally(self) -> None:
        result = run_result(
            check(
                "matches:code",
                Status.FAILED,
                description="code matches '^[a-z]+$' [bold]x[/bold] :smile:",
                failing=1,
                message="[red]1 of 2[/red] values do not match",
            )
        )

        text = qa.report.to_text(result)

        assert "code matches '^[a-z]+$' [bold]x[/bold] :smile:" in text
        assert "[red]1 of 2[/red] values do not match" in text

    def test_long_text_wraps_and_is_never_truncated(self) -> None:
        pattern = "^" + "".join(f"[a-z]{{{n}}}-" for n in range(30)) + "$"
        assert len(pattern) > 150
        result = run_result(check("matches:code", description=pattern))

        text = qa.report.to_text(result, width=60)

        assert all(len(line) <= 60 for line in lines_of(text))
        assert "…" not in text
        assert pattern in "".join(line.strip() for line in lines_of(text))

    def test_a_long_check_id_breaks_after_a_comma_never_inside_a_name(
        self,
    ) -> None:
        check_id = "sum_equals:" + ",".join(f"column_number_{n}" for n in range(8))
        result = run_result(check(check_id))

        text = qa.report.to_text(result, width=80)

        assert check_column(text, "sum_equals:") == [
            "sum_equals:column_number_0,",
            "column_number_1,column_number_2,",
            "column_number_3,column_number_4,",
            "column_number_5,column_number_6,",
            "column_number_7",
            "order_id has no missing values",
        ]

    def test_an_id_piece_wider_than_the_column_is_cut_not_lost(self) -> None:
        check_id = "not_null:" + "x" * 120
        result = run_result(check(check_id))

        text = qa.report.to_text(result, width=60)

        cell = check_column(text, "not_null:")
        assert all(len(line) <= 60 for line in lines_of(text))
        assert cell[0] == "not_null:"
        assert "".join(cell[:-2]) == check_id

    def test_never_has_color_codes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        color_terminal(monkeypatch)

        assert "\x1b" not in qa.report.to_text(run_result(SKU_FAILED, errored()))

    def test_text_reports_have_no_links(self) -> None:
        snapshot = SourceInfo(name="/data/orders.parquet", taken_at=STARTED)
        result = run_result(check(), source=snapshot)

        assert "\x1b]8;" not in qa.report.to_text(result)
