from datetime import UTC, datetime

import pytest
from support.records import document
from support.text_report import section

import quollara as qa
from quollara.core.result import Requirement, RunResult, SourceInfo, Status, Step

from .html_tree import Element, parse
from .results import RUN_ID, STARTED, check, errored, not_run, problem, run_result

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


SKU_FAILED = check(
    "matches:sku",
    Status.FAILED,
    description="sku matches '^[A-Z]{3}-[0-9]{4}$'",
    observed=9976 / 9988,
    failing=12,
    message="12 of 9988 values do not match",
)


def page(result: RunResult) -> Element:
    root, _ = parse(qa.report.to_html(result))
    return root


def rows(root: Element) -> list[Element]:
    return root.one("tbody").all("tr")


def titles(root: Element) -> list[str]:
    return [found.one("h2").text for found in root.all("section")]


def fields(root: Element, title: str) -> dict[str, Element]:
    """Returns a section's values by label, as their ``<dd>`` elements."""
    found = next(s for s in root.all("section") if s.one("h2").text == title)
    listing = found.one("dl", "qa-fields")
    labels = [term.text for term in listing.all("dt")]
    return dict(zip(labels, listing.all("dd"), strict=True))


def texts(root: Element, title: str) -> dict[str, str]:
    return {label: value.text for label, value in fields(root, title).items()}


HOSTILE = "<script>alert('x')</script> & \"quoted\""


class TestToHtml:
    def test_a_saved_document_preserves_counts_and_escapes_its_description(
        self,
    ) -> None:
        saved = document()
        saved["checks"][0]["description"] = HOSTILE
        markup = qa.report.to_html(saved)
        root, _ = parse(markup)
        assert root.all("script") == []
        assert root.one("div", "qa-description").text == HOSTILE
        assert rows(root)[0].all("td", "qa-num")[0].text == "25%"

    def test_a_saved_document_with_inconsistent_status_is_rejected(self) -> None:
        saved = document()
        saved["run"]["status"] = "passed"
        with pytest.raises(ValueError, match="run/status"):
            qa.report.to_html(saved)

    def test_the_page_is_a_complete_self_contained_document(self) -> None:
        markup = qa.report.to_html(run_result(SKU_FAILED, source=SNAPSHOT))

        root, declarations = parse(markup)

        assert declarations == ["DOCTYPE html"]
        assert root.one("html").attrs["lang"] == "en"
        assert {"charset": "utf-8"} in [meta.attrs for meta in root.all("meta")]
        assert root.one("title").text == "orders: FAILED · Quollara report"
        assert root.one("head").one("style").text.strip()
        assert root.all("script") == []
        assert root.all("link") == []
        sources = [e.attrs["src"] for e in root.all() if "src" in e.attrs]
        assert sources == []
        assert "url(" not in markup
        assert "@import" not in markup

    def test_the_header_names_the_suite_and_status(self) -> None:
        result = run_result(check(), SKU_FAILED, errored())

        header = page(result).one("header")

        assert header.one("h1").text == "orders ERROR"
        assert header.one("h1").one("span", "qa-badge").classes == {
            "qa-badge",
            "qa-error",
        }

    def test_sections_label_every_fact_and_read_top_to_bottom(self) -> None:
        result = run_result(
            check(),
            SKU_FAILED,
            source=SNAPSHOT,
        )

        root = page(result)

        assert titles(root) == ["Summary", "Data", "Checks", "Run"]
        assert texts(root, "Summary") == {
            "Checks": "1 passed, 0 warned, 1 failed, 0 errors (2 checks)",
            "Suite version": "4c1da8cc5433",
            "Rows read": "10000",
        }
        assert texts(root, "Data") == {
            "Dataset": "orders",
            "Source": "https://example.org/orders.csv",
            "Modified at": "2026-10-17T06:11:21+00:00",
            "Source kind": "file",
            "Data as of": "2026-10-19T14:03:07+00:00",
            "Fingerprint": "sha256 3f9a1c2b4d5e" + "7" * 52 + " (file)",
            "Consistency": "copy",
            "Missing": "no value, or not a number",
        }
        assert texts(root, "Run") == {
            "Run ID": RUN_ID,
            "Started at": "2026-10-19T14:03:07+00:00",
            "Duration": "0.42 s",
            "Runtime": "polars",
            "Quollara version": "0.1.0",
        }

    def test_one_row_per_check_in_suite_order_with_a_status_badge(self) -> None:
        result = run_result(errored(), check(), SKU_FAILED)

        found = rows(page(result))

        assert [row.classes for row in found] == [
            {"qa-error"},
            {"qa-passed"},
            {"qa-failed"},
        ]
        assert [row.one("span", "qa-badge").text for row in found] == [
            "ERROR",
            "PASSED",
            "FAILED",
        ]
        assert [row.one("div", "qa-id").text for row in found] == [
            "in_set:state",
            "not_null:order_id",
            "matches:sku",
        ]

    def test_a_long_check_id_may_break_only_after_a_colon_or_comma(self) -> None:
        shown = qa.report.to_html(run_result(check("sum_equals:fare,extra,total")))

        assert (
            '<div class="qa-id">sum_equals:<wbr>fare,<wbr>extra,<wbr>total</div>'
            in shown
        )
        row = rows(page(run_result(check("sum_equals:fare,extra,total"))))[0]
        assert row.one("div", "qa-id").text == "sum_equals:fare,extra,total"

    def test_a_row_shows_the_description_detail_and_numbers(self) -> None:
        row = rows(page(run_result(SKU_FAILED)))[0]

        assert (
            row.one("div", "qa-description").text == "sku matches '^[A-Z]{3}-[0-9]{4}$'"
        )
        assert (
            row.one("div", "qa-detail-message").text == "12 of 9988 values do not match"
        )
        assert row.one("div", "qa-detail-message").classes == {
            "qa-detail",
            "qa-detail-message",
        }
        assert [cell.text for cell in row.all("td", "qa-num")] == [
            "99.88%",
            "100%",
            "12",
        ]

    def test_the_columns_are_observed_required_and_failing(self) -> None:
        root = page(run_result(check()))

        assert [th.text for th in root.all("th")] == [
            "Status",
            "Check",
            "Observed",
            "Required",
            "Failing",
        ]

    def test_a_note_says_how_many_rows_a_check_skipped_and_why(self) -> None:
        skipping = check("in_set:status", skipped=177, missing_columns=("status",))

        row = rows(page(run_result(skipping)))[0]

        assert row.all("div", "qa-detail-note")[0].text == (
            "177 rows skipped: status is missing"
        )

    def test_a_check_with_where_says_how_many_rows_it_applied_to(self) -> None:
        scoped = check("not_null:amount", applies_to=4)

        row = rows(page(run_result(scoped, row_count=8)))[0]

        assert row.all("div", "qa-detail-note")[0].text == "applies to 4 of 8 rows"

    def test_an_error_every_check_has_is_a_banner_shown_once(self) -> None:
        error = "column 'x' not found"
        result = run_result(errored("a:x", error), errored("b:x", error))

        root = page(result)

        assert root.one("p", "qa-banner").text == error
        assert root.all("div", "qa-detail-error") == []
        assert error not in " ".join(d.text for d in root.all("div", "qa-detail"))

    def test_checks_that_did_not_run_have_a_badge_and_one_note(self) -> None:
        result = run_result(
            not_run("a:x"),
            not_run("b:y"),
            row_count=None,
            error=problem(Step.READ),
        )

        root = page(result)

        assert root.one("p", "qa-checks-note").text == (
            "Not run: the data could not be read (see Data)."
        )
        assert [row.one("span", "qa-badge").text for row in rows(root)] == [
            "NOT RUN",
            "NOT RUN",
        ]
        assert [row.classes for row in rows(root)] == [{"qa-not_run"}] * 2
        assert texts(root, "Data")["Error"] == (
            "Could not read dataset 'orders': no such file. No check ran."
        )

    def test_a_run_without_checks_has_no_table(self) -> None:
        root = page(run_result())

        assert root.all("table") == []
        assert "Checks" not in titles(root)
        assert texts(root, "Summary") == {
            "Checks": "none",
            "Rows read": "10000",
            "Suite version": "4f53cda18c2b",
        }

    @pytest.mark.parametrize(
        "result",
        [
            run_result(SKU_FAILED, check(), errored(), source=SNAPSHOT),
            run_result(
                check(
                    "no_observation",
                    observed=None,
                    unit=None,
                    required=None,
                    failing=None,
                    message="none",
                ),
                check(
                    "tolerated_failure",
                    observed=0.99,
                    required=Requirement(minimum=0.98),
                    failing=1,
                    message="1 of 100",
                ),
                check(failing=0, message="0 of 100 rows are missing order_id"),
            ),
        ],
        ids=["mixed statuses", "passing notes"],
    )
    def test_html_and_text_reports_show_the_same_facts(self, result: RunResult) -> None:
        root = page(result)
        text = qa.report.to_text(result, width=300)

        for title in ("Summary", "Data", "Run"):
            assert texts(root, title) == section(text, title)
        for checked, row in zip(result.checks, rows(root), strict=True):
            # A check's error or message is shown by both reports, or by neither.
            error = None if checked.error is None else checked.error.message
            detail = error or checked.message or ""
            in_html = detail in [shown.text for shown in row.all("div", "qa-detail")]
            assert in_html == (bool(detail) and detail in text)

    def test_every_value_from_the_result_is_shown_as_text(self) -> None:
        result = RunResult(
            run_id=HOSTILE,
            suite=HOSTILE,
            dataset=HOSTILE,
            runtime=HOSTILE,
            quollara_version=HOSTILE,
            started_at=STARTED,
            finished_at=STARTED,
            row_count=1,
            checks=(
                check(
                    HOSTILE,
                    Status.FAILED,
                    description=HOSTILE,
                    observed=HOSTILE,
                    unit=None,
                    required=Requirement(HOSTILE, HOSTILE),
                    failing=1,
                    applies_to=1,
                    message=HOSTILE,
                ),
            ),
            source=SourceInfo(name=HOSTILE, taken_at=STARTED),
        )

        root = page(result)

        assert root.all("script") == []
        row = rows(root)[0]
        assert row.one("div", "qa-id").text == HOSTILE
        assert row.one("div", "qa-description").text == HOSTILE
        assert row.one("div", "qa-detail-message").text == HOSTILE
        assert [cell.text for cell in row.all("td", "qa-num")][:2] == [HOSTILE, HOSTILE]
        assert root.one("h1").text.startswith(HOSTILE)
        assert HOSTILE in root.one("title").text

    @pytest.mark.parametrize(
        ("location", "href", "code"),
        [
            ("https://example.org/a.csv", "https://example.org/a.csv", False),
            (
                "/data/failures/a b.parquet",
                "file:///data/failures/a%20b.parquet",
                False,
            ),
            ("s3://lake/quality/run_id=r1", None, True),
            ("javascript://comment%0Aalert(1)", None, True),
            ("javascript:alert(1)", None, False),
            ("memory", None, False),
        ],
        ids=["https", "local path", "s3", "javascript uri", "javascript", "memory"],
    )
    def test_only_http_https_and_file_locations_become_links(
        self, location: str, href: str | None, code: bool
    ) -> None:
        root = page(
            run_result(check(), source=SourceInfo(name=location, taken_at=STARTED))
        )

        source = fields(root, "Data")["Source"]

        assert source.text == location
        assert [a.attrs["href"] for a in source.all("a")] == ([href] if href else [])
        assert bool(source.all("code")) is code
        assert all(
            not e.attrs["href"].lower().startswith("javascript")
            for e in root.all()
            if "href" in e.attrs
        )
